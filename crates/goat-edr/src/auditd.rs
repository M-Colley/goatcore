//! auditd: the kernel audit log as auditd writes it (`/var/log/audit/audit.log`,
//! RAW or ENRICHED format; the ENRICHED part after `\x1d` is ignored).
//!
//! One audit event is several records sharing `msg=audit(<time>:<serial>)`,
//! and auditd may interleave the records of several events. The adapter holds
//! each serial's records apart until its `EOE` record, until 64 lines have
//! passed without another record of that serial (an event with no `EOE`, such
//! as a single user-space record), or until a flush, then emits one goat event
//! for the group. Past 64 groups or 1024 held lines it emits the oldest group:
//!
//! - a `SYSCALL` record whose call is mapped becomes a `process` or `file`
//!   event (arguments from `EXECVE`, the path from `PATH` and `CWD`);
//! - any other `SYSCALL` whose rule key is one of goat-auditd's
//!   (`ops/ansible/roles/goat-auditd`) becomes an `audit` event;
//! - a group whose `SYSCALL` neither maps nor carries a known key, or that
//!   has none, becomes an `audit` event from its first record of a mapped
//!   type: the login records (`USER_LOGIN`, `USER_AUTH`, `LOGIN` and PAM's
//!   `USER_ACCT`, `USER_START`, `USER_END`, `CRED_*`), `USER_CMD`,
//!   `CONFIG_CHANGE` and auditd's own `DAEMON_*` records, and the account
//!   management records; a `BPF` record with `op=LOAD` or `op=UNLOAD`
//!   (`bpf_load`, `bpf_unload`, with `audit.bpf_prog_id`); `SERVICE_START`
//!   and `SERVICE_STOP` (`service_start`, `service_stop`, with `audit.unit`);
//!   and `TRUSTED_APP` (`app_report`, with `audit.message`);
//! - everything else, such as a `BPF` record with another `op`, is
//!   untranslated.
//!
//! Every event from this adapter carries `audit.type` and `audit.key`, and
//! `audit.result` when the record has a `res` or `success` field.
//! System call numbers are embedded only for the calls the adapter maps, on
//! x86_64 (`arch=c000003e`) and aarch64 (`arch=c00000b7`).

use serde_json::json;

use crate::adapter::{Adapter, Ctx};
use crate::clock;
use crate::event::{self, Area, Audit, Event, File, FileFlag, Parent, Process};

/// Lines after a group's last record before it is taken as complete.
const EXPIRE_LINES: u64 = 64;
/// The most groups, and lines, held at once.
const MAX_GROUPS: usize = 64;
const MAX_HELD_LINES: usize = 1024;

/// One record: its type and its fields in order. A field's flag says whether
/// its value was quoted (an unquoted untrusted string is hex).
#[derive(Debug, Clone, PartialEq)]
pub struct Record {
    pub record_type: String,
    pub fields: Vec<(String, String, bool)>,
}

impl Record {
    pub fn get(&self, key: &str) -> Option<&str> {
        self.fields
            .iter()
            .find(|(k, _, _)| k == key)
            .map(|(_, v, _)| v.as_str())
    }

    /// An untrusted string (exe, comm, name, aN, cwd, key, proctitle): quoted
    /// text as it is, unquoted hex decoded, `(null)` absent.
    pub fn text(&self, key: &str) -> Option<String> {
        let (_, v, quoted) = self.fields.iter().find(|(k, _, _)| k == key)?;
        field_text(v, *quoted)
    }

    fn number(&self, key: &str) -> Option<u64> {
        self.get(key)?.parse().ok()
    }
}

/// An untrusted string field's value: quoted text as it is, unquoted hex
/// decoded, `(null)` and `?` absent.
fn field_text(v: &str, quoted: bool) -> Option<String> {
    if quoted {
        return Some(v.to_string());
    }
    if v == "(null)" || v == "?" {
        return None;
    }
    Some(decode_hex(v).unwrap_or_else(|| v.to_string()))
}

/// Hex text as a string; NUL separators (proctitle) read as spaces.
fn decode_hex(v: &str) -> Option<String> {
    if v.is_empty() || !v.len().is_multiple_of(2) || !v.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let bytes: Vec<u8> = (0..v.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&v[i..i + 2], 16).unwrap_or(b'?'))
        .map(|b| if b == 0 { b' ' } else { b })
        .collect();
    Some(String::from_utf8_lossy(&bytes).trim_end().to_string())
}

/// `key=value` fields; a single-quoted value (`msg='...'`) is read as fields too.
pub fn parse_fields(s: &str) -> Vec<(String, String, bool)> {
    let mut out = Vec::new();
    let b = s.as_bytes();
    let mut i = 0;
    while i < b.len() {
        while i < b.len() && b[i] == b' ' {
            i += 1;
        }
        let k0 = i;
        while i < b.len() && b[i] != b'=' && b[i] != b' ' {
            i += 1;
        }
        if i >= b.len() || b[i] != b'=' {
            continue;
        }
        let key = s[k0..i].to_string();
        i += 1;
        let quote = b.get(i).copied().filter(|c| *c == b'"' || *c == b'\'');
        let (v0, end) = match quote {
            Some(q) => {
                let v0 = i + 1;
                let end = s[v0..].find(q as char).map_or(b.len(), |p| v0 + p);
                (v0, end)
            }
            None => (i, s[i..].find(' ').map_or(b.len(), |p| i + p)),
        };
        let value = s[v0..end].to_string();
        i = (end + usize::from(quote.is_some())).min(b.len());
        if quote == Some(b'\'') {
            out.extend(parse_fields(&value));
        } else {
            out.push((key, value, quote.is_some()));
        }
    }
    out
}

/// The header of a record line: type, seconds, milliseconds, and the group key.
fn header(line: &str) -> Option<(String, i64, u32, String, &str)> {
    let t = line.find("type=")?;
    let rest = &line[t + 5..];
    let sp = rest.find(' ')?;
    let record_type = rest[..sp].to_string();
    let rest = rest[sp..].trim_start().strip_prefix("msg=audit(")?;
    let close = rest.find("):")?;
    let stamp = &rest[..close];
    let (time, _serial) = stamp.split_once(':')?;
    let (secs, frac) = time.split_once('.').unwrap_or((time, "0"));
    let millis: u32 = frac.parse().ok()?;
    Some((
        record_type,
        secs.parse().ok()?,
        millis,
        stamp.to_string(),
        &rest[close + 2..],
    ))
}

/// A mapped system call's name, by architecture and number.
pub fn syscall_name(arch: &str, nr: u32) -> Option<&'static str> {
    let name = match (arch, nr) {
        ("c000003e", 2) => "open",
        ("c000003e", 59) => "execve",
        ("c000003e", 82) => "rename",
        ("c000003e", 84) => "rmdir",
        ("c000003e", 85) => "creat",
        ("c000003e", 87) => "unlink",
        ("c000003e", 90) => "chmod",
        ("c000003e", 91) => "fchmod",
        ("c000003e", 92) => "chown",
        ("c000003e", 93) => "fchown",
        ("c000003e", 94) => "lchown",
        ("c000003e", 101) => "ptrace",
        ("c000003e", 105) => "setuid",
        ("c000003e", 113) => "setreuid",
        ("c000003e", 117) => "setresuid",
        ("c000003e", 175) => "init_module",
        ("c000003e", 257) => "openat",
        ("c000003e", 260) => "fchownat",
        ("c000003e", 263) => "unlinkat",
        ("c000003e", 264) => "renameat",
        ("c000003e", 268) => "fchmodat",
        ("c000003e", 313) => "finit_module",
        ("c000003e", 316) => "renameat2",
        ("c000003e", 322) => "execveat",
        ("c000003e", 437) => "openat2",
        ("c000003e", 452) => "fchmodat2",
        ("c00000b7", 35) => "unlinkat",
        ("c00000b7", 38) => "renameat",
        ("c00000b7", 52) => "fchmod",
        ("c00000b7", 53) => "fchmodat",
        ("c00000b7", 54) => "fchownat",
        ("c00000b7", 55) => "fchown",
        ("c00000b7", 56) => "openat",
        ("c00000b7", 105) => "init_module",
        ("c00000b7", 117) => "ptrace",
        ("c00000b7", 145) => "setreuid",
        ("c00000b7", 146) => "setuid",
        ("c00000b7", 147) => "setresuid",
        ("c00000b7", 221) => "execve",
        ("c00000b7", 273) => "finit_module",
        ("c00000b7", 276) => "renameat2",
        ("c00000b7", 281) => "execveat",
        ("c00000b7", 437) => "openat2",
        _ => return None,
    };
    Some(name)
}

/// The `audit` action for a goat-auditd rule key.
pub fn key_action(key: &str) -> Option<&'static str> {
    match key {
        "logins" => Some("login"),
        "execpriv" | "privilege_modification" | "maintenance" | "container_cli" => {
            Some("privilege")
        }
        k if k.starts_with("privileged-") => Some("privilege"),
        "usergroup_modification"
        | "perm_chng"
        | "perm_mod"
        | "perm_access"
        | "delete"
        | "modules"
        | "module_chng"
        | "fdisk"
        | "container_engine"
        | "container_config"
        | "container_storage" => Some("config_change"),
        _ => None,
    }
}

/// The `audit` action for a record type that is not `SYSCALL`.
pub fn type_action(record_type: &str) -> Option<&'static str> {
    match record_type {
        "USER_LOGIN" | "USER_LOGOUT" | "USER_AUTH" | "USER_ERR" | "LOGIN" => Some("login"),
        // PAM's account check, session and credential steps of a login, su or sudo.
        "USER_ACCT" | "USER_START" | "USER_END" | "CRED_ACQ" | "CRED_REFR" | "CRED_DISP" => {
            Some("login")
        }
        "USER_CMD" => Some("privilege"),
        "CONFIG_CHANGE" | "DAEMON_START" | "DAEMON_END" | "DAEMON_ABORT" | "DAEMON_CONFIG"
        | "DAEMON_ROTATE" | "DAEMON_RESUME" => Some("audit_config"),
        "ADD_USER" | "DEL_USER" | "ADD_GROUP" | "DEL_GROUP" | "USER_MGMT" | "GRP_MGMT"
        | "USER_CHAUTHTOK" | "GRP_CHAUTHTOK" | "CHUSER_ID" | "CHGRP_ID" => Some("config_change"),
        _ => None,
    }
}

/// The `audit` action for a record, by its type and, for `BPF`, its `op`.
pub fn record_action(r: &Record) -> Option<&'static str> {
    match r.record_type.as_str() {
        "BPF" => match r.get("op") {
            Some("LOAD") => Some("bpf_load"),
            Some("UNLOAD") => Some("bpf_unload"),
            _ => None,
        },
        "SERVICE_START" => Some("service_start"),
        "SERVICE_STOP" => Some("service_stop"),
        "TRUSTED_APP" => Some("app_report"),
        t => type_action(t),
    }
}

/// `success` or `failed` from a record's `res` (user space) or `success`
/// (`SYSCALL`) field.
fn result_of(r: &Record) -> Option<String> {
    let v = r.get("res").or_else(|| r.get("success"))?;
    match v {
        "success" | "yes" | "1" => Some("success".into()),
        "failed" | "no" | "0" => Some("failed".into()),
        _ => None,
    }
}

/// The text of a record's `msg='...'`, cut to `AUDIT_MESSAGE_MAX_BYTES` on a
/// character boundary.
fn message_of(line: &str) -> Option<String> {
    let start = line.find("msg='")? + 5;
    let rest = &line[start..];
    let text = &rest[..rest.rfind('\'').unwrap_or(rest.len())];
    let mut end = text.len().min(event::AUDIT_MESSAGE_MAX_BYTES);
    while !text.is_char_boundary(end) {
        end -= 1;
    }
    Some(text[..end].to_string())
}

/// `file.flags` from an open's flags argument (hex, as the SYSCALL record has it).
fn open_flags_hex(hex: &str) -> Vec<FileFlag> {
    let f = u64::from_str_radix(hex, 16).unwrap_or(0);
    let mut flags = match f & 3 {
        1 => vec![FileFlag::Write],
        2 => vec![FileFlag::Read, FileFlag::Write],
        _ => vec![FileFlag::Read],
    };
    if f & 0o100 != 0 {
        flags.push(FileFlag::Create);
    }
    if f & 0o1000 != 0 {
        flags.push(FileFlag::Truncate);
    }
    flags
}

struct Group {
    key: String,
    secs: i64,
    millis: u32,
    lines: Vec<String>,
    records: Vec<Record>,
    /// The number of each of its lines (`Adapter::held`).
    seqs: Vec<u64>,
}

impl Group {
    fn find(&self, t: &str) -> Option<&Record> {
        self.records.iter().find(|r| r.record_type == t)
    }

    fn time(&self) -> String {
        clock::rfc3339(self.secs, self.millis.min(999) * 1_000_000)
    }

    /// The event's `EXECVE` records, in order: the kernel writes `argc` in
    /// the first, and spreads the arguments over as many as they need.
    fn execve(&self) -> impl Iterator<Item = &Record> {
        self.records.iter().filter(|r| r.record_type == "EXECVE")
    }

    /// The arguments, when the event's `EXECVE` records hold every argument
    /// the first one's `argc` counts: each `aN`, or a long one the kernel cut
    /// into `aN[0]`, `aN[1]`, ... (after `aN_len`), its parts joined in field
    /// order, possibly across records. One pass over the fields indexes them by
    /// N, so the cost is linear in the fields; assembly stops once the
    /// arguments pass `ARGS_MAX_BYTES`, where `bounded_args` cuts them.
    fn argv(&self) -> Option<Vec<String>> {
        let argc: u64 = self.execve().next()?.get("argc")?.parse().ok()?;
        let fields: usize = self.execve().map(|r| r.fields.len()).sum();
        if argc > fields as u64 {
            return None;
        }
        let n = argc as usize;
        let mut whole: Vec<Option<(&str, bool)>> = vec![None; n];
        let mut parts: Vec<Vec<(&str, bool)>> = vec![Vec::new(); n];
        for (k, v, quoted) in self.execve().flat_map(|r| r.fields.iter()) {
            let Some(rest) = k.strip_prefix('a') else {
                continue;
            };
            let (num, part) = match rest.split_once('[') {
                Some((num, tail)) if tail.ends_with(']') => (num, true),
                Some(_) => continue,
                None => (rest, false),
            };
            if num.is_empty() || !num.bytes().all(|b| b.is_ascii_digit()) {
                continue;
            }
            let Ok(i) = num.parse::<usize>() else {
                continue;
            };
            if i >= n {
                continue;
            }
            if part {
                parts[i].push((v.as_str(), *quoted));
            } else if whole[i].is_none() {
                whole[i] = Some((v.as_str(), *quoted));
            }
        }
        if (0..n).any(|i| whole[i].is_none() && parts[i].is_empty()) {
            return None;
        }
        let mut out = Vec::new();
        let mut used = 0usize;
        for i in 0..n {
            let a = match whole[i] {
                Some((v, quoted)) => field_text(v, quoted),
                None => {
                    let joined: String = parts[i].iter().map(|(v, _)| *v).collect();
                    if parts[i].iter().all(|(_, quoted)| *quoted) {
                        Some(joined)
                    } else {
                        Some(decode_hex(&joined).unwrap_or(joined))
                    }
                }
            };
            if let Some(a) = a {
                used += a.len();
                out.push(a);
            }
            if used > event::ARGS_MAX_BYTES {
                break;
            }
        }
        Some(event::bounded_args(out))
    }

    fn args(&self) -> Option<Vec<String>> {
        self.argv()
    }

    /// `EXECVE` records with no `argc` in the first, or fewer arguments than
    /// it counts: the group is kept untranslated.
    fn malformed(&self) -> bool {
        self.execve().next().is_some() && self.argv().is_none()
    }

    fn path(&self) -> Option<String> {
        let p = self
            .records
            .iter()
            .filter(|r| r.record_type == "PATH")
            .find(|r| r.get("nametype") != Some("PARENT"))?;
        let name = p.text("name")?;
        if name.starts_with('/') {
            return Some(name);
        }
        let cwd = self.find("CWD").and_then(|c| c.text("cwd"));
        Some(match cwd {
            Some(c) => format!("{}/{name}", c.trim_end_matches('/')),
            None => name,
        })
    }
}

fn process_of(r: &Record) -> Process {
    let ppid = r.number("ppid");
    Process {
        pid: r.number("pid"),
        exe: r.text("exe"),
        uid: r.number("uid"),
        euid: r.number("euid"),
        parent: ppid.map(|pid| Parent {
            pid: Some(pid),
            exe: None,
        }),
        ..Process::default()
    }
}

/// The SYSCALL group as a process or file event, when its call is mapped and
/// the fields its area requires are present.
fn syscall_event(g: &Group, sc: &Record, call: &str, ctx: &mut Ctx) -> Option<Event> {
    let (area, action) = crate::falco::classify(call)?;
    let mut process = process_of(sc);
    process.pid?;
    let file = match area {
        Area::Process => {
            process.exe.as_ref()?;
            if action == "exec" {
                process.args = g.args();
            }
            None
        }
        Area::File => {
            let flags = match call {
                "open" => sc.get("a1").map(open_flags_hex),
                "openat" => sc.get("a2").map(open_flags_hex),
                "creat" => Some(vec![FileFlag::Write, FileFlag::Create, FileFlag::Truncate]),
                _ => None,
            };
            Some(File {
                path: g.path()?,
                flags,
            })
        }
        _ => return None,
    };
    let mut e = ctx.event(g.time(), area, action);
    e.process = Some(process);
    e.file = file;
    Some(e)
}

/// An `audit` event: the process from `r`, `audit.type` and its details from
/// `detail`.
fn audit_event(
    g: &Group,
    r: &Record,
    detail: &Record,
    action: &'static str,
    key: Option<String>,
    ctx: &mut Ctx,
) -> Event {
    let mut e = ctx.event(g.time(), Area::Audit, action);
    let p = process_of(r);
    if p.pid.is_some() || p.exe.is_some() || p.uid.is_some() {
        e.process = Some(Process { parent: None, ..p });
    }
    let line = g
        .records
        .iter()
        .position(|x| std::ptr::eq(x, detail))
        .and_then(|i| g.lines.get(i));
    e.audit = Some(Audit {
        record_type: detail.record_type.clone(),
        key,
        result: result_of(detail),
        bpf_prog_id: (detail.record_type == "BPF")
            .then(|| detail.number("prog-id"))
            .flatten(),
        unit: detail
            .record_type
            .starts_with("SERVICE_")
            // As written: a unit name made of hex digits (`cafe`) is a name.
            .then(|| detail.get("unit").map(str::to_string))
            .flatten(),
        message: (action == "app_report")
            .then(|| line.and_then(|l| message_of(l)))
            .flatten(),
    });
    e
}

fn translate(g: &Group, ctx: &mut Ctx) -> Option<Event> {
    if g.malformed() {
        return None;
    }
    // The first record whose type maps, wherever it is in the group: a
    // `CONFIG_CHANGE` or `LOGIN` record comes with the `SYSCALL` that made it.
    let typed = g
        .records
        .iter()
        .find_map(|r| record_action(r).map(|a| (r, a)));
    if let Some(sc) = g.find("SYSCALL") {
        let key = sc.text("key");
        let call = sc
            .get("syscall")
            .and_then(|n| n.parse().ok())
            .and_then(|n| syscall_name(sc.get("arch").unwrap_or(""), n));
        if let Some(mut e) = call.and_then(|c| syscall_event(g, sc, c, ctx)) {
            e.audit = Some(Audit {
                record_type: "SYSCALL".into(),
                key,
                result: result_of(sc),
                ..Audit::default()
            });
            return Some(e);
        }
        if let Some(action) = key.as_deref().and_then(key_action) {
            return Some(audit_event(g, sc, sc, action, key, ctx));
        }
        let (r, action) = typed?;
        return Some(audit_event(g, sc, r, action, key, ctx));
    }
    let (r, action) = typed?;
    Some(audit_event(g, r, r, action, None, ctx))
}

/// The auditd adapter: holds each event's records until the event is complete.
#[derive(Default)]
pub struct Auditd {
    /// Oldest first.
    pending: Vec<Group>,
    /// Lines handed to `translate_line` so far.
    seen: u64,
}

impl Auditd {
    fn emit(g: Group, ctx: &mut Ctx) -> Event {
        translate(&g, ctx)
            .unwrap_or_else(|| ctx.untranslated(Some(g.time()), json!({"records": g.lines})))
    }

    /// Emits, oldest first, the groups with no record in the last
    /// `EXPIRE_LINES` lines, then the oldest while too much is held. `joining`
    /// is the key of the line being read: its group is not expired.
    fn expire(&mut self, joining: Option<&str>, ctx: &mut Ctx) -> Vec<Event> {
        let now = self.seen;
        let mut out = Vec::new();
        let mut i = 0;
        while i < self.pending.len() {
            let last = self.pending[i].seqs.last().copied().unwrap_or(0);
            if now - last > EXPIRE_LINES && joining != Some(self.pending[i].key.as_str()) {
                out.push(Self::emit(self.pending.remove(i), ctx));
            } else {
                i += 1;
            }
        }
        while self.pending.len() > MAX_GROUPS
            || self.pending.iter().map(|g| g.lines.len()).sum::<usize>() > MAX_HELD_LINES
        {
            out.push(Self::emit(self.pending.remove(0), ctx));
        }
        out
    }
}

impl Adapter for Auditd {
    fn translate_line(&mut self, line: &str, ctx: &mut Ctx) -> Vec<Event> {
        let seq = self.seen;
        self.seen += 1;
        let line = line.split('\x1d').next().unwrap_or("").trim_end();
        let parsed = if line.is_empty() { None } else { header(line) };
        let mut out = self.expire(parsed.as_ref().map(|h| h.3.as_str()), ctx);
        if line.is_empty() {
            return out;
        }
        let Some((record_type, secs, millis, key, rest)) = parsed else {
            out.push(ctx.untranslated_line(line));
            return out;
        };
        let at = self.pending.iter().position(|g| g.key == key);
        if record_type == "EOE" {
            if let Some(i) = at {
                out.push(Self::emit(self.pending.remove(i), ctx));
            }
            return out;
        }
        let i = at.unwrap_or_else(|| {
            self.pending.push(Group {
                key,
                secs,
                millis,
                lines: Vec::new(),
                records: Vec::new(),
                seqs: Vec::new(),
            });
            self.pending.len() - 1
        });
        let g = &mut self.pending[i];
        g.lines.push(line.to_string());
        g.records.push(Record {
            record_type,
            fields: parse_fields(rest),
        });
        g.seqs.push(seq);
        out.extend(self.expire(None, ctx));
        out
    }

    fn skip_line(&mut self, ctx: &mut Ctx) -> Vec<Event> {
        self.seen += 1;
        self.expire(None, ctx)
    }

    fn flush(&mut self, ctx: &mut Ctx) -> Vec<Event> {
        self.pending.drain(..).map(|g| Self::emit(g, ctx)).collect()
    }

    fn held(&self) -> Vec<u64> {
        let mut h: Vec<u64> = self
            .pending
            .iter()
            .flat_map(|g| g.seqs.iter().copied())
            .collect();
        h.sort_unstable();
        h
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fields_read_quotes_hex_and_nested_messages() {
        let f = parse_fields(
            r#" pid=7 exe="/usr/bin/sudo" a1=2F746D70 msg='op=login acct="ada" res=success'"#,
        );
        let r = Record {
            record_type: "X".into(),
            fields: f,
        };
        assert_eq!(r.get("pid"), Some("7"));
        assert_eq!(r.text("exe").as_deref(), Some("/usr/bin/sudo"));
        assert_eq!(r.text("a1").as_deref(), Some("/tmp"));
        assert_eq!(r.text("acct").as_deref(), Some("ada"));
        assert_eq!(r.get("res"), Some("success"));
        assert_eq!(r.get("msg"), None);
    }

    #[test]
    fn null_key_and_unterminated_quote() {
        let r = Record {
            record_type: "X".into(),
            fields: parse_fields(r#"key=(null) comm="ab"#),
        };
        assert_eq!(r.text("key"), None);
        assert_eq!(r.text("comm").as_deref(), Some("ab"));
        assert!(parse_fields("noequals another").is_empty());
    }

    #[test]
    fn proctitle_hex_reads_with_spaces() {
        assert_eq!(decode_hex("6C73002D6C").as_deref(), Some("ls -l"));
        assert_eq!(decode_hex("abc"), None);
        assert_eq!(decode_hex("zz"), None);
    }

    #[test]
    fn header_reads_time_and_serial() {
        let (t, s, ms, k, rest) =
            header("node=a type=SYSCALL msg=audit(1767225600.250:42): arch=c000003e").unwrap();
        assert_eq!(
            (t.as_str(), s, ms, k.as_str()),
            ("SYSCALL", 1_767_225_600, 250, "1767225600.250:42")
        );
        assert_eq!(rest.trim(), "arch=c000003e");
        assert!(header("type=SYSCALL nothing").is_none());
    }

    #[test]
    fn open_flags_from_the_argument() {
        use FileFlag::*;
        assert_eq!(open_flags_hex("0"), vec![Read]);
        assert_eq!(open_flags_hex("241"), vec![Write, Create, Truncate]);
        assert_eq!(open_flags_hex("42"), vec![Read, Write, Create]);
    }

    fn ctx() -> Ctx {
        let host = crate::event::Host {
            id: "h".into(),
            site: "s".into(),
            peer: "h".into(),
            mesh_address: "100.127.0.1".into(),
            kernel: "6.8".into(),
        };
        Ctx::new(crate::event::SensorName::Auditd, "4.0", host)
    }

    fn feed(a: &mut Auditd, c: &mut Ctx, lines: &[&str]) -> Vec<Event> {
        lines.iter().flat_map(|l| a.translate_line(l, c)).collect()
    }

    #[test]
    fn interleaved_events_are_held_apart_until_each_ends() {
        let (mut a, mut c) = (Auditd::default(), ctx());
        let ev = feed(
            &mut a,
            &mut c,
            &[
                r#"type=SYSCALL msg=audit(1.0:7): arch=c000003e syscall=59 pid=5 ppid=1 uid=0 euid=0 exe="/bin/ls""#,
                r#"type=USER_LOGIN msg=audit(1.1:8): pid=6 uid=0 msg='op=login exe="/usr/sbin/sshd" res=success'"#,
                r#"type=EXECVE msg=audit(1.0:7): argc=2 a0="ls" a1="-l""#,
                "type=EOE msg=audit(1.0:7): ",
            ],
        );
        assert_eq!(ev.len(), 1);
        assert_eq!(
            ev[0].process.as_ref().unwrap().args,
            Some(vec!["ls".to_string(), "-l".to_string()])
        );
        assert_eq!(a.held(), vec![1]);
        let rest = a.flush(&mut c);
        assert_eq!(rest.len(), 1);
        assert_eq!(rest[0].action, Some("login"));
        assert!(a.held().is_empty());
    }

    #[test]
    fn a_group_with_no_eoe_is_emitted_after_64_lines() {
        let (mut a, mut c) = (Auditd::default(), ctx());
        let login = r#"type=USER_LOGIN msg=audit(1.1:8): pid=6 uid=0 msg='op=login res=success'"#;
        assert!(a.translate_line(login, &mut c).is_empty());
        for _ in 0..EXPIRE_LINES - 1 {
            assert!(a.translate_line("", &mut c).is_empty());
        }
        // The 64th line after the record gives the event up as complete.
        assert_eq!(a.translate_line("", &mut c).len(), 1);
        assert!(a.held().is_empty());
    }

    #[test]
    fn an_argc_past_the_record_is_bounded_and_untranslated() {
        let (mut a, mut c) = (Auditd::default(), ctx());
        let ev = feed(
            &mut a,
            &mut c,
            &[
                r#"type=SYSCALL msg=audit(1.0:7): arch=c000003e syscall=59 pid=5 ppid=1 uid=0 euid=0 exe="/bin/ls""#,
                r#"type=EXECVE msg=audit(1.0:7): argc=18446744073709551615 a0="x""#,
                "type=EOE msg=audit(1.0:7): ",
            ],
        );
        assert_eq!(ev.len(), 1);
        assert_eq!(ev[0].kind, crate::event::Kind::Untranslated);
    }

    const EXEC: &str = r#"type=SYSCALL msg=audit(1.0:7): arch=c000003e syscall=59 pid=5 ppid=1 uid=0 euid=0 exe="/bin/ls""#;
    const EOE: &str = "type=EOE msg=audit(1.0:7): ";

    fn exec_args(lines: &[&str]) -> Option<Vec<String>> {
        let (mut a, mut c) = (Auditd::default(), ctx());
        let ev = feed(&mut a, &mut c, lines);
        assert_eq!(ev.len(), 1);
        if ev[0].kind == crate::event::Kind::Untranslated {
            return None;
        }
        ev[0].process.as_ref().unwrap().args.clone()
    }

    #[test]
    fn an_execve_with_no_argc_or_fewer_arguments_than_it_counts_is_untranslated() {
        let no_argc = r#"type=EXECVE msg=audit(1.0:7): a0="ls""#;
        assert_eq!(exec_args(&[EXEC, no_argc, EOE]), None);
        // Two fields, but only one argument of the two it counts.
        let short = r#"type=EXECVE msg=audit(1.0:7): argc=2 a0="ls""#;
        assert_eq!(exec_args(&[EXEC, short, EOE]), None);
    }

    #[test]
    fn arguments_spread_over_execve_records_and_cut_ones_are_joined() {
        let first = r#"type=EXECVE msg=audit(1.0:7): argc=3 a0="ls" a1="-l""#;
        let more = r#"type=EXECVE msg=audit(1.0:7): a2="/tmp""#;
        assert_eq!(
            exec_args(&[EXEC, first, more, EOE]),
            Some(vec!["ls".into(), "-l".into(), "/tmp".into()])
        );
        let cut = r#"type=EXECVE msg=audit(1.0:7): argc=2 a0="cat" a1_len=6 a1[0]=616263"#;
        let rest = r#"type=EXECVE msg=audit(1.0:7): a1[1]=646566"#;
        assert_eq!(
            exec_args(&[EXEC, cut, rest, EOE]),
            Some(vec!["cat".into(), "abcdef".into()])
        );
    }

    #[test]
    fn tens_of_thousands_of_arguments_translate_in_bounded_time() {
        let argc = 40_000;
        let mut lines = vec![EXEC.to_string()];
        for chunk in 0..argc / 1000 {
            let mut l = String::from("type=EXECVE msg=audit(1.0:7):");
            if chunk == 0 {
                l.push_str(&format!(" argc={argc}"));
            }
            for i in chunk * 1000..(chunk + 1) * 1000 {
                l.push_str(&format!(" a{i}=\"x\""));
            }
            lines.push(l);
        }
        lines.push(EOE.to_string());
        let (mut a, mut c) = (Auditd::default(), ctx());
        let start = std::time::Instant::now();
        let ev: Vec<Event> = lines
            .iter()
            .flat_map(|l| a.translate_line(l, &mut c))
            .collect();
        assert!(
            start.elapsed() < std::time::Duration::from_secs(2),
            "{:?}",
            start.elapsed()
        );
        assert_eq!(ev.len(), 1);
        let args = ev[0].process.as_ref().unwrap().args.clone().unwrap();
        assert_eq!(
            args.iter().map(String::len).sum::<usize>(),
            crate::event::ARGS_MAX_BYTES
        );
    }

    #[test]
    fn a_record_on_the_64th_line_joins_its_group_before_expiry() {
        let (mut a, mut c) = (Auditd::default(), ctx());
        assert!(a.translate_line(EXEC, &mut c).is_empty());
        for _ in 0..EXPIRE_LINES - 1 {
            assert_eq!(a.translate_line("garbage", &mut c).len(), 1);
        }
        let execve = r#"type=EXECVE msg=audit(1.0:7): argc=1 a0="ls""#;
        assert!(a.translate_line(execve, &mut c).is_empty());
        let ev = a.translate_line(EOE, &mut c);
        assert_eq!(ev.len(), 1);
        assert_eq!(
            ev[0].process.as_ref().unwrap().args,
            Some(vec!["ls".to_string()])
        );
    }

    #[test]
    fn a_service_unit_is_kept_as_written() {
        let mut a = Auditd::default();
        let mut ctx = ctx();
        let line = "type=SERVICE_START msg=audit(1797331363.404:125): pid=1 uid=0 auid=4294967295 ses=4294967295 subj=unconfined msg='unit=cafe comm=\"systemd\" exe=\"/usr/lib/systemd/systemd\" hostname=? addr=? terminal=? res=success'";
        assert!(a.translate_line(line, &mut ctx).is_empty());
        let ev = a.flush(&mut ctx);
        let audit = ev[0].audit.as_ref().unwrap();
        assert_eq!(audit.unit.as_deref(), Some("cafe"));
        assert_eq!(audit.result.as_deref(), Some("success"));
    }

    #[test]
    fn keys_and_types_map_to_actions() {
        assert_eq!(key_action("logins"), Some("login"));
        assert_eq!(key_action("privileged-passwd"), Some("privilege"));
        assert_eq!(key_action("usergroup_modification"), Some("config_change"));
        assert_eq!(key_action("perm_access"), Some("config_change"));
        assert_eq!(key_action("delete"), Some("config_change"));
        assert_eq!(key_action("container_cli"), Some("privilege"));
        assert_eq!(key_action("container_storage"), Some("config_change"));
        assert_eq!(key_action("time-change"), None);
        assert_eq!(type_action("USER_CMD"), Some("privilege"));
        assert_eq!(type_action("CONFIG_CHANGE"), Some("audit_config"));
        assert_eq!(type_action("ADD_USER"), Some("config_change"));
        assert_eq!(type_action("CRED_ACQ"), Some("login"));
        assert_eq!(type_action("DAEMON_START"), Some("audit_config"));
        assert_eq!(type_action("BPF"), None);
        assert_eq!(syscall_name("c000003e", 84), Some("rmdir"));
        assert_eq!(syscall_name("c00000b7", 221), Some("execve"));
        assert_eq!(syscall_name("40000003", 11), None);
    }
}
