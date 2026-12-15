//! goat-sensor: the JSON lines of goat's own kernel sensor, `goat-edr-sensor`
//! (crates/goat-edr-sensor/src/record.rs lists the fields).
//!
//! | Record `kind` | Event |
//! |---|---|
//! | `exec` | `process`/`exec` |
//! | `exit` | `process`/`exit`, with the file its `exec` named |
//! | `open` | `file`/`open` (a watched file) |
//! | `connect` | `network`/`connect`, outbound TCP |
//! | `accept` | `network`/`accept`, inbound TCP |
//!
//! A record with `spiffe_id` carries `workload.identity_source: kernel`: the
//! kernel half stamped the identity when the hook ran. Without one the event
//! carries `none` and the cgroup id, for the resolver (designed, not built).
//! An `exit` of a process whose `exec` this adapter has not read (it started
//! before the sensor, or its record was dropped) has no file to name, which
//! the schema requires, so it is untranslated. So is an `exit` whose
//! `exec_id` differs from that of the process's last `exec` read: an exec
//! between them was dropped, and the remembered file is no longer the
//! process's.

use std::collections::HashMap;

use serde_json::{Map, Value};

use crate::adapter::{Adapter, Ctx};
use crate::clock;
use crate::event::{
    Area, Direction, Endpoint, Event, File, FileFlag, IdentitySource, Network, Parent, Process,
    Protocol,
};

/// The most processes whose executable the adapter remembers for their exit.
/// Past it, the oldest half is forgotten.
pub const EXE_MEMORY: usize = 65_536;

#[derive(Debug, Default)]
pub struct GoatSensor {
    /// pid -> (executable, the exec's `exec_id` when the record had one,
    /// order of the exec), for `exit`.
    exe_by_pid: HashMap<u64, (String, Option<u64>, u64)>,
    execs: u64,
}

impl GoatSensor {
    fn remember(&mut self, pid: u64, exe: &str, exec_id: Option<u64>) {
        if self.exe_by_pid.len() >= EXE_MEMORY && !self.exe_by_pid.contains_key(&pid) {
            let cut = self.execs.saturating_sub(EXE_MEMORY as u64 / 2);
            self.exe_by_pid.retain(|_, (_, _, n)| *n >= cut);
        }
        self.execs += 1;
        self.exe_by_pid
            .insert(pid, (exe.to_string(), exec_id, self.execs));
    }

    /// The file the process's last `exec` named, unless the exit's
    /// `exec_id` shows a later exec whose record was lost.
    fn exe_at_exit(&self, pid: u64, exec_id: Option<u64>) -> Option<&String> {
        let (exe, at_exec, _) = self.exe_by_pid.get(&pid)?;
        match (at_exec, exec_id) {
            (Some(a), Some(b)) if *a != b => None,
            _ => Some(exe),
        }
    }
}

fn number(rec: &Map<String, Value>, key: &str) -> Option<u64> {
    rec.get(key)?.as_u64()
}

fn text<'a>(rec: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    rec.get(key)?.as_str().filter(|s| !s.is_empty())
}

/// `spiffe://<trust domain>` with an optional path; the trust domain is not empty.
fn is_spiffe_id(id: &str) -> bool {
    id.strip_prefix("spiffe://")
        .and_then(|rest| rest.split('/').next())
        .is_some_and(|domain| !domain.is_empty())
}

fn time_of(rec: &Map<String, Value>) -> Option<String> {
    let ns = number(rec, "time_ns")?;
    Some(clock::rfc3339(
        (ns / 1_000_000_000) as i64,
        (ns % 1_000_000_000) as u32,
    ))
}

fn endpoint(rec: &Map<String, Value>, key: &str) -> Option<Endpoint> {
    let e = rec.get(key)?.as_object()?;
    Some(Endpoint {
        address: text(e, "address")?.to_string(),
        port: u16::try_from(number(e, "port")?).ok()?,
    })
}

fn flags(rec: &Map<String, Value>) -> Option<Vec<FileFlag>> {
    let mut out = Vec::new();
    for f in rec.get("flags")?.as_array()? {
        out.push(match f.as_str()? {
            "read" => FileFlag::Read,
            "write" => FileFlag::Write,
            _ => return None,
        });
    }
    Some(out)
}

impl GoatSensor {
    fn translate(&mut self, rec: &Map<String, Value>, ctx: &mut Ctx) -> Option<Event> {
        let kind = text(rec, "kind")?;
        let time = time_of(rec)?;
        let pid = number(rec, "pid")?;
        let mut process = Process {
            pid: Some(pid),
            uid: number(rec, "uid"),
            parent: number(rec, "ppid").map(|p| Parent {
                pid: Some(p),
                exe: None,
            }),
            ..Process::default()
        };
        let (area, action) = match kind {
            "exec" => {
                let exe = text(rec, "exe")?;
                self.remember(pid, exe, number(rec, "exec_id"));
                process.exe = Some(exe.to_string());
                (Area::Process, "exec")
            }
            "exit" => {
                let exe = self.exe_at_exit(pid, number(rec, "exec_id"))?;
                process.exe = Some(exe.clone());
                (Area::Process, "exit")
            }
            "open" => (Area::File, "open"),
            "connect" => (Area::Network, "connect"),
            "accept" => (Area::Network, "accept"),
            _ => return None,
        };
        let mut e = ctx.event(time, area, action);
        match area {
            Area::File => {
                e.file = Some(File {
                    path: text(rec, "path")?.to_string(),
                    flags: flags(rec),
                });
            }
            Area::Network => {
                e.network = Some(Network {
                    direction: if action == "connect" {
                        Direction::Outbound
                    } else {
                        Direction::Inbound
                    },
                    protocol: Protocol::Tcp,
                    local: endpoint(rec, "local"),
                    remote: endpoint(rec, "remote"),
                });
            }
            _ => {}
        }
        e.process = Some(process);
        e.workload.cgroup_id = number(rec, "cgroup_id");
        if let Some(id) = text(rec, "spiffe_id").filter(|s| is_spiffe_id(s)) {
            e.workload.spiffe_id = Some(id.to_string());
            e.workload.identity_source = IdentitySource::Kernel;
        }
        if action == "exit" {
            self.exe_by_pid.remove(&pid);
        }
        Some(e)
    }
}

impl Adapter for GoatSensor {
    fn translate_line(&mut self, line: &str, ctx: &mut Ctx) -> Vec<Event> {
        let rec = match serde_json::from_str::<Value>(line) {
            Ok(Value::Object(m)) => m,
            _ => return vec![ctx.untranslated_line(line)],
        };
        if let Some(e) = self.translate(&rec, ctx) {
            return vec![e];
        }
        if text(&rec, "kind") == Some("exit") {
            if let Some(pid) = number(&rec, "pid") {
                self.exe_by_pid.remove(&pid);
            }
        }
        let time = time_of(&rec);
        vec![ctx.untranslated(time, Value::Object(rec))]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_exe_memory_forgets_the_oldest_half_when_full() {
        let mut s = GoatSensor::default();
        for pid in 0..EXE_MEMORY as u64 {
            s.remember(pid, "/bin/x", None);
        }
        assert_eq!(s.exe_by_pid.len(), EXE_MEMORY);
        s.remember(EXE_MEMORY as u64, "/bin/y", None);
        assert!(s.exe_by_pid.len() <= EXE_MEMORY / 2 + 2);
        assert!(s.exe_by_pid.contains_key(&(EXE_MEMORY as u64)));
        assert!(!s.exe_by_pid.contains_key(&0));
        assert!(s.exe_by_pid.contains_key(&(EXE_MEMORY as u64 - 1)));
    }

    #[test]
    fn an_exit_after_a_lost_exec_names_no_file() {
        let mut s = GoatSensor::default();
        s.remember(7, "/bin/sh", Some(4));
        assert_eq!(
            s.exe_at_exit(7, Some(4)).map(String::as_str),
            Some("/bin/sh")
        );
        assert_eq!(
            s.exe_at_exit(7, Some(5)),
            None,
            "an exec in between was lost"
        );
        assert_eq!(s.exe_at_exit(7, None).map(String::as_str), Some("/bin/sh"));
        s.remember(8, "/bin/true", None);
        assert_eq!(
            s.exe_at_exit(8, Some(9)).map(String::as_str),
            Some("/bin/true")
        );
    }

    #[test]
    fn a_spiffe_id_needs_a_trust_domain() {
        assert!(is_spiffe_id("spiffe://zagros.example/portal"));
        assert!(!is_spiffe_id("spiffe:///portal"));
        assert!(!is_spiffe_id("spiffe://"));
    }
}
