//! Falco: one JSON object per line (`json_output: true`), as Falco writes
//! `/var/log/falco/events.json`.
//!
//! The adapter reads `time`, `priority` and these `output_fields`, so the
//! rules' output strings must name them (the fields Falco puts in
//! `output_fields` are the ones the rule's `output` uses):
//!
//! | Field | Read for |
//! |---|---|
//! | `evt.type` | area and action; a record without it is untranslated |
//! | `evt.time` | the time, in nanoseconds, when `time` is not RFC 3339 UTC |
//! | `evt.arg.flags` | `file.flags` of an open |
//! | `proc.pid`, `proc.exepath` (else `proc.exe`), `proc.args` | `process.pid`, `.exe`, `.args` |
//! | `user.uid` | `process.uid` |
//! | `proc.ppid`, `proc.pexepath` (else `proc.pexe`) | `process.parent` |
//! | `fs.path.name` (else `fd.name`, `evt.arg.name`, `evt.arg.path`, `evt.arg.pathname`) | `file.path` |
//! | `fd.l4proto`, `fd.lip`, `fd.lport`, `fd.rip`, `fd.rport` | `network` |
//! | `container.id` | `workload.container_id` (not when `host`) |

use serde_json::{Map, Value};

use crate::adapter::{Adapter, Ctx};
use crate::clock;
use crate::event::{
    self, Area, Direction, Endpoint, Event, File, FileFlag, Network, Parent, Process, Protocol,
    Severity,
};

#[derive(Debug, Default)]
pub struct Falco;

/// The sensor's priority as the schema's severity.
pub fn severity(priority: &str) -> Option<Severity> {
    match priority.to_ascii_lowercase().as_str() {
        "emergency" | "alert" | "critical" => Some(Severity::Critical),
        "error" => Some(Severity::High),
        "warning" => Some(Severity::Medium),
        "notice" => Some(Severity::Low),
        "informational" | "info" | "debug" => Some(Severity::Info),
        _ => None,
    }
}

/// Area and action for a system call name.
pub fn classify(evt_type: &str) -> Option<(Area, &'static str)> {
    let t = evt_type;
    let m = match t {
        "execve" | "execveat" => (Area::Process, "exec"),
        "procexit" => (Area::Process, "exit"),
        "setuid" | "setreuid" | "setresuid" => (Area::Process, "setuid"),
        "ptrace" => (Area::Process, "ptrace"),
        "init_module" | "finit_module" => (Area::Process, "module_load"),
        "open" | "openat" | "openat2" | "creat" => (Area::File, "open"),
        "rename" | "renameat" | "renameat2" => (Area::File, "rename"),
        "unlink" | "unlinkat" | "rmdir" => (Area::File, "unlink"),
        "chmod" | "fchmod" | "fchmodat" | "fchmodat2" => (Area::File, "chmod"),
        "chown" | "fchown" | "fchownat" | "lchown" => (Area::File, "chown"),
        "connect" => (Area::Network, "connect"),
        "accept" | "accept4" => (Area::Network, "accept"),
        "listen" => (Area::Network, "listen"),
        _ => return None,
    };
    Some(m)
}

/// `file.flags` from Falco's rendering of open flags, e.g. `O_RDWR|O_CREAT`
/// or `65(O_WRONLY|O_CREAT)`. No access flag named means read-only.
pub fn open_flags(text: &str) -> Vec<FileFlag> {
    let has = |name: &str| {
        text.split(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
            .any(|tok| tok == name)
    };
    let mut flags = Vec::new();
    if has("O_RDWR") {
        flags.extend([FileFlag::Read, FileFlag::Write]);
    } else if has("O_WRONLY") {
        flags.push(FileFlag::Write);
    } else {
        flags.push(FileFlag::Read);
    }
    if has("O_CREAT") {
        flags.push(FileFlag::Create);
    }
    if has("O_TRUNC") {
        flags.push(FileFlag::Truncate);
    }
    flags
}

fn text(of: &Map<String, Value>, key: &str) -> Option<String> {
    match of.get(key)? {
        Value::String(s) if !s.is_empty() && s != "<NA>" => Some(s.clone()),
        Value::Number(n) => Some(n.to_string()),
        _ => None,
    }
}

fn number(of: &Map<String, Value>, key: &str) -> Option<u64> {
    match of.get(key)? {
        Value::Number(n) => n.as_u64(),
        Value::String(s) => s.parse().ok(),
        _ => None,
    }
}

fn first_text(of: &Map<String, Value>, keys: &[&str]) -> Option<String> {
    keys.iter().find_map(|k| text(of, k))
}

fn time_of(rec: &Map<String, Value>, of: &Map<String, Value>) -> Option<String> {
    if let Some(Value::String(t)) = rec.get("time") {
        if clock::is_rfc3339_utc(t) {
            return Some(t.clone());
        }
    }
    let ns = number(of, "evt.time")?;
    Some(clock::rfc3339(
        (ns / 1_000_000_000) as i64,
        (ns % 1_000_000_000) as u32,
    ))
}

fn process_of(of: &Map<String, Value>) -> Process {
    let parent = Parent {
        pid: number(of, "proc.ppid"),
        exe: first_text(of, &["proc.pexepath", "proc.pexe"]),
    };
    Process {
        pid: number(of, "proc.pid"),
        exe: first_text(of, &["proc.exepath", "proc.exe"]),
        args: text(of, "proc.args")
            .map(|a| event::bounded_args(a.split_whitespace().map(String::from).collect())),
        uid: number(of, "user.uid"),
        parent: (parent.pid.is_some() || parent.exe.is_some()).then_some(parent),
        ..Process::default()
    }
}

fn endpoint(of: &Map<String, Value>, ip: &str, port: &str) -> Option<Endpoint> {
    let address = text(of, ip)?;
    let port = u16::try_from(number(of, port)?).ok()?;
    Some(Endpoint { address, port })
}

fn network_of(of: &Map<String, Value>, action: &str) -> Option<Network> {
    let protocol = match text(of, "fd.l4proto")?.as_str() {
        "tcp" => Protocol::Tcp,
        "udp" => Protocol::Udp,
        _ => return None,
    };
    let direction = match action {
        "connect" => Direction::Outbound,
        "accept" => Direction::Inbound,
        _ => Direction::Listen,
    };
    let remote = match direction {
        Direction::Listen => None,
        _ => endpoint(of, "fd.rip", "fd.rport"),
    };
    Some(Network {
        direction,
        protocol,
        local: endpoint(of, "fd.lip", "fd.lport"),
        remote,
    })
}

/// The translated event, or None when a field the schema requires for its
/// area is missing.
fn translate(rec: &Map<String, Value>, ctx: &mut Ctx) -> Option<Event> {
    let empty = Map::new();
    let of = match rec.get("output_fields") {
        Some(Value::Object(m)) => m,
        _ => &empty,
    };
    let (area, action) = classify(&text(of, "evt.type")?)?;
    let time = time_of(rec, of)?;
    let process = process_of(of);
    process.pid?;
    let mut e = ctx.event(time, area, action);
    match area {
        Area::Process => {
            process.exe.as_ref()?;
        }
        Area::File => {
            let path = first_text(
                of,
                &[
                    "fs.path.name",
                    "fd.name",
                    "evt.arg.name",
                    "evt.arg.path",
                    "evt.arg.pathname",
                ],
            )?;
            let flags = (action == "open")
                .then(|| open_flags(&text(of, "evt.arg.flags").unwrap_or_default()));
            e.file = Some(File { path, flags });
        }
        Area::Network => e.network = Some(network_of(of, action)?),
        Area::State | Area::Audit => return None,
    }
    e.process = Some(process);
    e.severity = rec
        .get("priority")
        .and_then(Value::as_str)
        .and_then(severity);
    e.workload.container_id = text(of, "container.id").filter(|c| c != "host");
    Some(e)
}

impl Adapter for Falco {
    fn translate_line(&mut self, line: &str, ctx: &mut Ctx) -> Vec<Event> {
        let rec = match serde_json::from_str::<Value>(line) {
            Ok(Value::Object(m)) => m,
            _ => return vec![ctx.untranslated_line(line)],
        };
        if let Some(e) = translate(&rec, ctx) {
            return vec![e];
        }
        let empty = Map::new();
        let of = match rec.get("output_fields") {
            Some(Value::Object(m)) => m,
            _ => &empty,
        };
        let time = time_of(&rec, of);
        vec![ctx.untranslated(time, Value::Object(rec))]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn priorities_map_to_severities() {
        assert_eq!(severity("Emergency"), Some(Severity::Critical));
        assert_eq!(severity("ALERT"), Some(Severity::Critical));
        assert_eq!(severity("Critical"), Some(Severity::Critical));
        assert_eq!(severity("Error"), Some(Severity::High));
        assert_eq!(severity("Warning"), Some(Severity::Medium));
        assert_eq!(severity("Notice"), Some(Severity::Low));
        assert_eq!(severity("Informational"), Some(Severity::Info));
        assert_eq!(severity("Debug"), Some(Severity::Info));
        assert_eq!(severity("loud"), None);
    }

    #[test]
    fn open_flags_read_falco_rendering() {
        use FileFlag::*;
        assert_eq!(open_flags("O_RDONLY|O_CLOEXEC"), vec![Read]);
        assert_eq!(open_flags(""), vec![Read]);
        assert_eq!(open_flags("O_RDWR|O_CREAT"), vec![Read, Write, Create]);
        assert_eq!(
            open_flags("577(O_TRUNC|O_CREAT|O_WRONLY)"),
            vec![Write, Create, Truncate]
        );
        assert_eq!(open_flags("O_WRONLY_NOT"), vec![Read]);
    }

    #[test]
    fn every_mapped_call_has_an_area() {
        for t in [
            "execve",
            "execveat",
            "procexit",
            "setuid",
            "setreuid",
            "setresuid",
            "ptrace",
            "init_module",
            "finit_module",
            "open",
            "openat",
            "openat2",
            "creat",
            "rename",
            "renameat",
            "renameat2",
            "unlink",
            "unlinkat",
            "chmod",
            "fchmod",
            "fchmodat",
            "fchmodat2",
            "chown",
            "fchown",
            "fchownat",
            "lchown",
            "connect",
            "accept",
            "accept4",
            "listen",
        ] {
            assert!(classify(t).is_some(), "{t}");
        }
        assert_eq!(classify("read"), None);
    }
}
