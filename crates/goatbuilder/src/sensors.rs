//! A Billie node's sensors (gate J17; docs/design/goatbuilder-build-targets.md
//! section 3.4). A machine of a type that `declares: [sensors]` lists, in its
//! host_vars, each sensor wired to it and the kid that decodes it:
//!
//! ```yaml
//! billie_sensors:
//!   - kid: weather-station-bite     # a kid the type installs (its sensor_kid phase)
//!     listener: wx-udp              # optional: the kid's declared input
//!     transport: udp                # udp | tcp
//!     port: 40100                   # the host port on the node
//!     bind_address: 192.0.2.20      # the node's address on the sensor link
//!     source_cidr: 192.0.2.0/24     # where the sensor sends from
//!     interface: eth1               # optional, with address: the sensor link,
//!     address: 192.0.2.20/24        #   addressed by `billie network configure`
//! ```
//!
//! None, or an empty list, is a node with no sensor: it runs no kid. Only the
//! checkout is read; nothing here looks at the machine.

use std::net::Ipv4Addr;
use std::path::Path;

use anyhow::Result;
use serde_yaml::Value;

/// The host_vars key the sensors are declared under.
pub(crate) const KEY: &str = "billie_sensors";

/// The declaration kind a type names in `declares:`.
pub(crate) const DECLARES: &str = "sensors";

const CODE: &str = "GB-470";

const KEYS: [&str; 8] = [
    "kid",
    "listener",
    "transport",
    "port",
    "bind_address",
    "source_cidr",
    "interface",
    "address",
];

/// One declared sensor, read and checked.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct Sensor {
    pub kid: String,
    pub listener: Option<String>,
    pub transport: String,
    pub port: u16,
    pub bind_address: String,
    pub source_cidr: String,
    /// The sensor link and the node's address on it, both or neither.
    pub link: Option<(String, String)>,
}

impl Sensor {
    /// The line join-node and doctor --target print for the sensor.
    pub(crate) fn line(&self) -> String {
        let listener = self
            .listener
            .as_deref()
            .map(|l| format!("; listener {l}"))
            .unwrap_or_default();
        let link = self
            .link
            .as_ref()
            .map(|(i, a)| format!("; {i} at {a}"))
            .unwrap_or_default();
        format!(
            "sensor {}: {} {}:{} from {}{listener}{link}",
            self.kid, self.transport, self.bind_address, self.port, self.source_cidr
        )
    }
}

/// The line for a machine's sensors as a whole.
pub(crate) fn line(sensors: &[Sensor]) -> String {
    if sensors.is_empty() {
        return format!("{KEY}: none, so no kid runs on it");
    }
    sensors
        .iter()
        .map(Sensor::line)
        .collect::<Vec<_>>()
        .join("; ")
}

fn refused(node: &str, at: &str, why: String) -> anyhow::Error {
    goat_errors::coded(
        CODE,
        format!("{node}'s {KEY} ({at}) is not valid: {why}. Nothing on the machine was changed"),
    )
    .into()
}

/// The machine's sensors and the file they are in, from its host_vars file and
/// the files of its host_vars directory. Exactly one file may set the key: a
/// second is refused (GB-470) rather than guessed at. An empty list and no
/// declaration are both no sensor.
pub(crate) fn declared(repo: &Path, node: &str) -> Result<(Vec<Sensor>, String)> {
    let dir = repo.join("ops/ansible/host_vars");
    let mut paths: Vec<std::path::PathBuf> = ["yml", "yaml"]
        .iter()
        .map(|x| dir.join(format!("{node}.{x}")))
        .collect();
    let mut inside: Vec<std::path::PathBuf> = std::fs::read_dir(dir.join(node))
        .map(|d| {
            d.flatten()
                .map(|e| e.path())
                .filter(|p| p.extension().is_some_and(|x| x == "yml" || x == "yaml"))
                .collect()
        })
        .unwrap_or_default();
    inside.sort();
    paths.extend(inside);
    let mut hits: Vec<(Value, String)> = Vec::new();
    for p in paths.iter().filter(|p| p.is_file()) {
        let at = format!(
            "ops/ansible/host_vars/{}",
            p.strip_prefix(&dir).unwrap_or(p).display()
        );
        let text = std::fs::read_to_string(p)
            .map_err(|e| refused(node, &at, format!("it cannot be read: {e}")))?;
        if !text.contains(KEY) {
            continue;
        }
        let doc: Value = serde_yaml::from_str(&text)
            .map_err(|e| refused(node, &at, format!("it is not readable YAML: {e}")))?;
        if let Some(v) = doc.get(KEY) {
            hits.push((v.clone(), at));
        }
    }
    if hits.len() > 1 {
        let files: Vec<&str> = hits.iter().map(|(_, at)| at.as_str()).collect();
        return Err(refused(
            node,
            files[0],
            format!(
                "{KEY} is declared in {} files ({}); declare it in one",
                files.len(),
                files.join(", ")
            ),
        ));
    }
    match hits.pop() {
        None => Ok((Vec::new(), format!("ops/ansible/host_vars/{node}.yml"))),
        Some((v, at)) => check(node, &at, &v).map(|s| (s, at)),
    }
}

fn ipv4(s: &str) -> bool {
    s.parse::<Ipv4Addr>().is_ok()
}

/// `a.b.c.d/n`, n from 0 to 32.
fn ipv4_prefix(s: &str) -> bool {
    match s.split_once('/') {
        Some((a, n)) => ipv4(a) && n.parse::<u8>().is_ok_and(|n| n <= 32) && !n.starts_with('+'),
        None => false,
    }
}

/// A word a kid's id, a listener's name or an interface may be.
fn word(s: &str, max: usize) -> bool {
    !s.is_empty()
        && s.len() <= max
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || "_.-".contains(c))
        && !s.starts_with(['-', '.'])
}

fn check(node: &str, at: &str, v: &Value) -> Result<Vec<Sensor>> {
    let bad = |why: String| refused(node, at, why);
    let items = match v {
        Value::Null => return Ok(Vec::new()),
        Value::Sequence(s) => s,
        _ => {
            return Err(bad(format!(
                "{KEY} is a list of sensors, each a mapping with {}",
                KEYS.join(", ")
            )))
        }
    };
    let mut out: Vec<Sensor> = Vec::new();
    for (i, item) in items.iter().enumerate() {
        let n = i + 1;
        let Value::Mapping(m) = item else {
            return Err(bad(format!("sensor {n} is not a mapping")));
        };
        for k in m.keys() {
            match k.as_str() {
                Some(k) if KEYS.contains(&k) => {}
                Some(k) => {
                    return Err(bad(format!(
                        "sensor {n} has an unknown key '{k}' (known: {})",
                        KEYS.join(", ")
                    )))
                }
                None => return Err(bad(format!("sensor {n}'s keys are words"))),
            }
        }
        let text = |k: &str| -> Result<Option<String>> {
            match m.get(k) {
                None => Ok(None),
                Some(Value::String(s)) if s.contains("{{") => Err(bad(format!("sensor {n}'s {k} is templated; the checkout is read as it is, so write the value out"))),
                Some(Value::String(s)) => Ok(Some(s.clone())),
                Some(_) => Err(bad(format!("sensor {n}'s {k} is one word"))),
            }
        };
        let need = |k: &str| -> Result<String> {
            text(k)?.ok_or_else(|| bad(format!("sensor {n} has no {k}")))
        };
        let kid = need("kid")?;
        if !word(&kid, 63) {
            return Err(bad(format!("sensor {n}'s kid '{kid}' is not a kid's id")));
        }
        if out.iter().any(|s| s.kid == kid) {
            return Err(bad(format!(
                "the kid {kid} is declared twice; a kid has one listener at a time"
            )));
        }
        let listener = text("listener")?;
        if let Some(l) = &listener {
            if !word(l, 63) {
                return Err(bad(format!(
                    "sensor {n}'s listener '{l}' is not a listener's name"
                )));
            }
        }
        let transport = need("transport")?;
        if transport != "udp" && transport != "tcp" {
            return Err(bad(format!(
                "sensor {n}'s transport is '{transport}': udp or tcp"
            )));
        }
        let port = match m.get("port") {
            Some(Value::Number(p)) => p.as_u64().filter(|p| (1..=65535).contains(p)).ok_or_else(|| bad(format!("sensor {n}'s port is {p}: 1 to 65535")))? as u16,
            Some(Value::String(s)) if s.contains("{{") => return Err(bad(format!("sensor {n}'s port is templated; the checkout is read as it is, so write the value out"))),
            Some(_) => return Err(bad(format!("sensor {n}'s port is a number, 1 to 65535"))),
            None => return Err(bad(format!("sensor {n} has no port"))),
        };
        let bind_address = need("bind_address")?;
        if !ipv4(&bind_address) {
            return Err(bad(format!(
                "sensor {n}'s bind_address '{bind_address}' is not an IPv4 address"
            )));
        }
        let source_cidr = need("source_cidr")?;
        if !ipv4_prefix(&source_cidr) {
            return Err(bad(format!(
                "sensor {n}'s source_cidr '{source_cidr}' is not an IPv4 network (a.b.c.d/n)"
            )));
        }
        let link = match (text("interface")?, text("address")?) {
            (None, None) => None,
            (Some(i), Some(a)) => {
                if !word(&i, 15) {
                    return Err(bad(format!(
                        "sensor {n}'s interface '{i}' is not an interface name"
                    )));
                }
                if !ipv4_prefix(&a) {
                    return Err(bad(format!("sensor {n}'s address '{a}' is not an IPv4 address with its prefix (a.b.c.d/n)")));
                }
                if a.split('/').next() != Some(bind_address.as_str()) {
                    return Err(bad(format!("sensor {n}'s address {a} is not its bind_address {bind_address}: the kid listens on the address the link is given")));
                }
                Some((i, a))
            }
            _ => {
                return Err(bad(format!(
                    "sensor {n} names an interface or an address alone: give both, or neither"
                )))
            }
        };
        out.push(Sensor {
            kid,
            listener,
            transport,
            port,
            bind_address,
            source_cidr,
            link,
        });
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(text: &str) -> Result<Vec<Sensor>> {
        let t = tempfile::tempdir().unwrap();
        let dir = t.path().join("ops/ansible/host_vars");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("b-1.yml"), text).unwrap();
        declared(t.path(), "b-1").map(|(s, _)| s)
    }

    const ONE: &str = "billie_sensors:\n  - {kid: weather-station-bite, listener: wx-udp, transport: udp, port: 40100, bind_address: 192.0.2.20, source_cidr: 192.0.2.0/24, interface: eth1, address: 192.0.2.20/24}\n";

    #[test]
    fn a_declared_sensor_is_read_with_every_value() {
        let s = read(ONE).unwrap();
        assert_eq!(s.len(), 1);
        assert_eq!(s[0].line(), "sensor weather-station-bite: udp 192.0.2.20:40100 from 192.0.2.0/24; listener wx-udp; eth1 at 192.0.2.20/24");
    }

    #[test]
    fn none_and_an_empty_list_are_no_sensor() {
        assert!(read("platform_family: host-class\n").unwrap().is_empty());
        assert!(read("billie_sensors: []\n").unwrap().is_empty());
        assert!(read("billie_sensors:\n").unwrap().is_empty());
        assert_eq!(line(&[]), "billie_sensors: none, so no kid runs on it");
    }

    #[test]
    fn each_bad_declaration_is_refused_and_says_why() {
        let base = "kid: weather-station-bite, transport: udp, port: 40100, bind_address: 192.0.2.20, source_cidr: 192.0.2.0/24";
        for (extra, why) in [
            ("billie_sensors: {kid: x}\n", "is a list of sensors"),
            ("billie_sensors: [x]\n", "sensor 1 is not a mapping"),
            (&format!("billie_sensors: [{{{base}, colour: red}}]\n")[..], "unknown key 'colour'"),
            ("billie_sensors: [{transport: udp, port: 1, bind_address: 192.0.2.20, source_cidr: 192.0.2.0/24}]\n", "has no kid"),
            (&format!("billie_sensors: [{{{base}}}, {{{base}}}]\n")[..], "declared twice"),
            (&base.replace("transport: udp", "transport: sctp").pipe(|b| format!("billie_sensors: [{{{b}}}]\n"))[..], "udp or tcp"),
            (&base.replace("port: 40100", "port: 70000").pipe(|b| format!("billie_sensors: [{{{b}}}]\n"))[..], "1 to 65535"),
            (&base.replace("port: 40100", "port: '40100'").pipe(|b| format!("billie_sensors: [{{{b}}}]\n"))[..], "is a number"),
            (&base.replace("bind_address: 192.0.2.20", "bind_address: 192.0.2.300").pipe(|b| format!("billie_sensors: [{{{b}}}]\n"))[..], "not an IPv4 address"),
            (&base.replace("source_cidr: 192.0.2.0/24", "source_cidr: 192.0.2.0").pipe(|b| format!("billie_sensors: [{{{b}}}]\n"))[..], "not an IPv4 network"),
            (&base.replace("source_cidr: 192.0.2.0/24", "source_cidr: '{{ net }}'").pipe(|b| format!("billie_sensors: [{{{b}}}]\n"))[..], "templated"),
            (&format!("billie_sensors: [{{{base}, interface: eth1}}]\n")[..], "give both, or neither"),
            (&format!("billie_sensors: [{{{base}, interface: eth1, address: 192.0.2.21/24}}]\n")[..], "is not its bind_address"),
            (&format!("billie_sensors: [{{{base}, interface: 'eth 1', address: 192.0.2.20/24}}]\n")[..], "not an interface name"),
            (&base.replace("kid: weather-station-bite", "kid: '../x'").pipe(|b| format!("billie_sensors: [{{{b}}}]\n"))[..], "is not a kid's id"),
        ] {
            let err = read(extra).unwrap_err();
            let e = format!("{err:#}");
            assert_eq!(err.downcast_ref::<goat_errors::Coded>().map(|c| c.code.as_str()), Some("GB-470"), "{why}: {e}");
            assert!(e.contains(why) && e.contains("ops/ansible/host_vars/b-1.yml"), "{why}: {e}");
        }
    }

    trait Pipe: Sized {
        fn pipe<T>(self, f: impl FnOnce(Self) -> T) -> T {
            f(self)
        }
    }
    impl Pipe for String {}

    #[test]
    fn a_second_file_that_declares_them_is_refused() {
        let t = tempfile::tempdir().unwrap();
        let dir = t.path().join("ops/ansible/host_vars");
        std::fs::create_dir_all(dir.join("b-1")).unwrap();
        std::fs::write(dir.join("b-1.yml"), ONE).unwrap();
        std::fs::write(dir.join("b-1/more.yml"), "billie_sensors: []\n").unwrap();
        let e = format!("{:#}", declared(t.path(), "b-1").unwrap_err());
        assert!(e.contains("declared in 2 files"), "{e}");
    }
}
