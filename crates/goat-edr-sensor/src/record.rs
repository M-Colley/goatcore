//! A kernel record as one JSON line of goat-edr-sensor's own output, which
//! `goat-edr`'s goat-sensor adapter translates into a goat event.
//!
//! | Field | Present for | Meaning |
//! |---|---|---|
//! | `time_ns` | every record | Unix time in nanoseconds when the hook ran |
//! | `kind` | every record | `exec`, `exit`, `connect`, `accept`, `open` |
//! | `pid`, `uid`, `comm`, `cgroup_id` | every record | the process, its real user id, command name and cgroup v2 id |
//! | `ppid` | when the kernel half read it | the parent's process id |
//! | `spiffe_id` | when the cgroup has an entry in `SPIFFE_BY_CGROUP` | the workload's SPIFFE ID, stamped in the kernel |
//! | `exe` | `exec` | the file the process executed |
//! | `exec_id` | `exec`, `exit`, when the kernel half read it | the low 32 bits of the process's exec count (`self_exec_id`): an `exit` whose `exec_id` differs from its process's last `exec` followed an exec whose record was lost |
//! | `path`, `flags` | `open` | the watched file, and `read`/`write` from its access mode |
//! | `local`, `remote` | `connect`, `accept` | `{address, port}` of each end |

use std::collections::HashMap;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

use serde_json::{json, Map, Value};

use goat_edr_sensor_common::{InodeKey, Kind, Record, AF_INET, AF_INET6};

/// Reads a record from the ring buffer's bytes; `None` when it is short.
pub fn from_bytes(b: &[u8]) -> Option<Record> {
    if b.len() < std::mem::size_of::<Record>() {
        return None;
    }
    // SAFETY: the length is checked, Record is plain old data, and the read
    // tolerates any alignment.
    Some(unsafe { std::ptr::read_unaligned(b.as_ptr().cast::<Record>()) })
}

fn c_str(b: &[u8]) -> String {
    let end = b.iter().position(|&c| c == 0).unwrap_or(b.len());
    String::from_utf8_lossy(&b[..end]).into_owned()
}

fn address(family: u16, raw: &[u8; 16]) -> Option<String> {
    let ip = match family {
        AF_INET => IpAddr::V4(Ipv4Addr::new(raw[0], raw[1], raw[2], raw[3])),
        AF_INET6 => {
            let v6 = Ipv6Addr::from(*raw);
            match v6.to_ipv4_mapped() {
                Some(v4) => IpAddr::V4(v4),
                None => IpAddr::V6(v6),
            }
        }
        _ => return None,
    };
    Some(ip.to_string())
}

/// `read`/`write` from a file's `f_flags` access mode.
pub fn access_flags(f_flags: u32) -> Vec<&'static str> {
    match f_flags & 0o3 {
        0 => vec!["read"],
        1 => vec!["write"],
        _ => vec!["read", "write"],
    }
}

/// The record as a JSON object; `None` for a kind this version does not know.
/// `boot_to_unix_ns` turns the record's boot-clock time into Unix time;
/// `watched` names each watched inode's path.
pub fn to_json(
    r: &Record,
    boot_to_unix_ns: i128,
    watched: &HashMap<(u32, u64), String>,
) -> Option<Value> {
    let kind = Kind::from_u32(r.kind)?;
    let mut m = Map::new();
    let t = i128::from(r.boot_ns) + boot_to_unix_ns;
    m.insert(
        "time_ns".into(),
        json!(u64::try_from(t.max(0)).unwrap_or(u64::MAX)),
    );
    m.insert(
        "kind".into(),
        json!(match kind {
            Kind::Exec => "exec",
            Kind::Exit => "exit",
            Kind::Connect => "connect",
            Kind::Accept => "accept",
            Kind::Open => "open",
        }),
    );
    m.insert("pid".into(), json!(r.pid));
    if r.ppid != 0 {
        m.insert("ppid".into(), json!(r.ppid));
    }
    m.insert("uid".into(), json!(r.uid));
    m.insert("comm".into(), json!(c_str(&r.comm)));
    m.insert("cgroup_id".into(), json!(r.cgroup_id));
    let id = r.spiffe.as_bytes();
    if !id.is_empty() {
        m.insert("spiffe_id".into(), json!(String::from_utf8_lossy(id)));
    }
    if matches!(kind, Kind::Exec | Kind::Exit) && r.exec_id != 0 {
        m.insert("exec_id".into(), json!(r.exec_id));
    }
    match kind {
        Kind::Exec => {
            m.insert("exe".into(), json!(c_str(&r.path)));
        }
        Kind::Exit => {}
        Kind::Open => {
            let InodeKey { dev, ino, .. } = r.inode;
            if let Some(p) = watched.get(&(dev, ino)) {
                m.insert("path".into(), json!(p));
            }
            m.insert("flags".into(), json!(access_flags(r.flags)));
        }
        Kind::Connect | Kind::Accept => {
            if let Some(a) = address(r.family, &r.local_addr) {
                m.insert("local".into(), json!({"address": a, "port": r.local_port}));
            }
            if let Some(a) = address(r.family, &r.remote_addr) {
                m.insert(
                    "remote".into(),
                    json!({"address": a, "port": r.remote_port}),
                );
            }
        }
    }
    Some(Value::Object(m))
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use goat_edr_sensor_common::{SpiffeId, COMM_LEN, PATH_MAX_KEPT};

    pub fn record(kind: Kind) -> Record {
        let mut comm = [0u8; COMM_LEN];
        comm[..4].copy_from_slice(b"true");
        let mut path = [0u8; PATH_MAX_KEPT];
        path[..13].copy_from_slice(b"/usr/bin/true");
        Record {
            kind: kind as u32,
            uid: 1000,
            boot_ns: 5_000_000_000,
            cgroup_id: 4242,
            pid: 77,
            ppid: 1,
            flags: 0o2 | 0o100,
            family: AF_INET,
            _pad: 0,
            local_port: 40000,
            remote_port: 443,
            exec_id: 3,
            inode: InodeKey {
                dev: (8 << 20) | 1,
                _pad: 0,
                ino: 99,
            },
            local_addr: [192, 0, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
            remote_addr: [198, 51, 100, 7, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
            comm,
            spiffe: SpiffeId::new("spiffe://zagros.example/portal").unwrap(),
            path,
        }
    }

    fn bytes(r: &Record) -> Vec<u8> {
        // SAFETY: Record is plain old data.
        unsafe {
            std::slice::from_raw_parts(
                (r as *const Record).cast::<u8>(),
                std::mem::size_of::<Record>(),
            )
        }
        .to_vec()
    }

    #[test]
    fn an_exec_record_carries_the_kernel_stamped_spiffe_id_and_unix_time() {
        let r = from_bytes(&bytes(&record(Kind::Exec))).unwrap();
        let v = to_json(&r, 1_767_225_600_000_000_000, &HashMap::new()).unwrap();
        assert_eq!(v["kind"], "exec");
        assert_eq!(v["time_ns"], 1_767_225_605_000_000_000u64);
        assert_eq!(v["exe"], "/usr/bin/true");
        assert_eq!(v["comm"], "true");
        assert_eq!(v["spiffe_id"], "spiffe://zagros.example/portal");
        assert_eq!(v["cgroup_id"], 4242);
        assert_eq!(v["ppid"], 1);
        assert_eq!(v["exec_id"], 3);
        assert!(v.get("path").is_none());
    }

    #[test]
    fn a_record_with_no_map_entry_has_no_spiffe_id() {
        let mut r = record(Kind::Exit);
        r.spiffe.len = 0;
        r.ppid = 0;
        r.exec_id = 0;
        let v = to_json(&r, 0, &HashMap::new()).unwrap();
        assert!(v.get("exec_id").is_none(), "0: not read on this kernel");
        assert!(v.get("spiffe_id").is_none());
        assert!(v.get("ppid").is_none());
        assert!(v.get("exe").is_none());
    }

    #[test]
    fn an_open_names_the_watched_path_and_its_access_mode() {
        let watched = HashMap::from([(((8 << 20) | 1, 99), "/etc/goat/goatnet.toml".to_string())]);
        let v = to_json(&record(Kind::Open), 0, &watched).unwrap();
        assert_eq!(v["path"], "/etc/goat/goatnet.toml");
        assert_eq!(v["flags"], json!(["read", "write"]));
        assert_eq!(access_flags(0), vec!["read"]);
        assert_eq!(access_flags(1), vec!["write"]);
    }

    #[test]
    fn a_connect_has_both_ends_and_a_v4_mapped_v6_address_reads_as_v4() {
        let v = to_json(&record(Kind::Connect), 0, &HashMap::new()).unwrap();
        assert!(v.get("exec_id").is_none(), "only exec and exit carry it");
        assert_eq!(v["local"], json!({"address": "192.0.2.1", "port": 40000}));
        assert_eq!(v["remote"], json!({"address": "198.51.100.7", "port": 443}));
        let mut r = record(Kind::Accept);
        r.family = AF_INET6;
        r.remote_addr = Ipv4Addr::new(203, 0, 113, 9).to_ipv6_mapped().octets();
        r.local_addr = "2001:db8::1".parse::<Ipv6Addr>().unwrap().octets();
        let v = to_json(&r, 0, &HashMap::new()).unwrap();
        assert_eq!(v["remote"]["address"], "203.0.113.9");
        assert_eq!(v["local"]["address"], "2001:db8::1");
    }

    #[test]
    fn a_short_buffer_or_an_unknown_kind_is_no_record() {
        assert!(from_bytes(&[0u8; 16]).is_none());
        let mut r = record(Kind::Exec);
        r.kind = 9;
        assert!(to_json(&r, 0, &HashMap::new()).is_none());
    }
}
