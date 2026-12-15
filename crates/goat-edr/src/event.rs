//! The goat event, `goat.edr.event/v1` (docs/design/endpoint-detection.md, Contract 1).
//! `schema/goat.edr.event-v1.schema.json` is the authority on shape; these types
//! serialise to it, and every adapter's tests validate their output against it.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

/// The value of the `schema` field.
pub const SCHEMA_ID: &str = "goat.edr.event/v1";

/// The largest `raw` record kept, serialised. A larger one is replaced by a
/// note of its size, so a `kind: untranslated` event still carries `raw`.
pub const RAW_MAX_BYTES: usize = 8 * 1024;

/// The most bytes of process arguments kept, in total.
pub const ARGS_MAX_BYTES: usize = 4096;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Event,
    Untranslated,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Area {
    Process,
    File,
    Network,
    State,
    Audit,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Severity {
    Info,
    Low,
    Medium,
    High,
    Critical,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum SensorName {
    Falco,
    Auditd,
    Osquery,
    GoatSensor,
}

impl SensorName {
    pub fn as_str(self) -> &'static str {
        match self {
            SensorName::Falco => "falco",
            SensorName::Auditd => "auditd",
            SensorName::Osquery => "osquery",
            SensorName::GoatSensor => "goat-sensor",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Sensor {
    pub name: SensorName,
    pub version: String,
    pub adapter: String,
}

/// The host, from the deployment's configuration (and `uname -r`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Host {
    pub id: String,
    pub site: String,
    pub peer: String,
    pub mesh_address: String,
    pub kernel: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum IdentitySource {
    Kernel,
    Resolver,
    None,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Workload {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub spiffe_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub service: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub container_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unit: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cgroup_id: Option<u64>,
    pub identity_source: IdentitySource,
}

impl Default for Workload {
    fn default() -> Self {
        Workload {
            spiffe_id: None,
            service: None,
            container_id: None,
            unit: None,
            cgroup_id: None,
            identity_source: IdentitySource::None,
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Parent {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pid: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub exe: Option<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Process {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pid: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub start_time: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub exe: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub args: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub uid: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub euid: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub parent: Option<Parent>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum FileFlag {
    Read,
    Write,
    Create,
    Truncate,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct File {
    pub path: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub flags: Option<Vec<FileFlag>>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Direction {
    Outbound,
    Inbound,
    Listen,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Protocol {
    Tcp,
    Udp,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Endpoint {
    pub address: String,
    pub port: u16,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Network {
    pub direction: Direction,
    pub protocol: Protocol,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub local: Option<Endpoint>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub remote: Option<Endpoint>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Change {
    Added,
    Removed,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct State {
    pub table: String,
    pub change: Change,
    pub row: Map<String, Value>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Audit {
    #[serde(rename = "type")]
    pub record_type: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub key: Option<String>,
    /// `success` or `failed`, where the record says.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub result: Option<String>,
    /// `bpf_load`, `bpf_unload`: the program's id.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bpf_prog_id: Option<u64>,
    /// `service_start`, `service_stop`: the systemd unit.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unit: Option<String>,
    /// `app_report`: the application's message, at most `AUDIT_MESSAGE_MAX_BYTES`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub message: Option<String>,
}

/// The most bytes of an application's message an `audit` event keeps.
pub const AUDIT_MESSAGE_MAX_BYTES: usize = 1024;

/// One goat event.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Event {
    pub schema: &'static str,
    pub id: String,
    pub time: String,
    pub kind: Kind,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub area: Option<Area>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub action: Option<&'static str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub severity: Option<Severity>,
    pub sensor: Sensor,
    pub host: Host,
    pub workload: Workload,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub process: Option<Process>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub file: Option<File>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub network: Option<Network>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub state: Option<State>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub audit: Option<Audit>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub raw: Option<Value>,
}

impl Event {
    /// One JSON line, without the newline.
    pub fn to_line(&self) -> String {
        // Serialising these types cannot fail: every map key is a string.
        serde_json::to_string(self).unwrap_or_default()
    }
}

/// `raw` as kept: the record itself when it serialises to at most
/// [`RAW_MAX_BYTES`], otherwise a note of how large it was.
pub fn bounded_raw(record: Value) -> Value {
    let len = serde_json::to_string(&record).map(|s| s.len()).unwrap_or(0);
    if len <= RAW_MAX_BYTES {
        return record;
    }
    let mut note = Map::new();
    note.insert("dropped_bytes".into(), Value::from(len as u64));
    Value::Object(note)
}

/// Arguments cut to [`ARGS_MAX_BYTES`] in total; the argument that crosses the
/// limit is cut at a character boundary, and the rest are dropped.
pub fn bounded_args(args: Vec<String>) -> Vec<String> {
    let mut out = Vec::with_capacity(args.len());
    let mut left = ARGS_MAX_BYTES;
    for a in args {
        if a.len() <= left {
            left -= a.len();
            out.push(a);
            continue;
        }
        let mut cut = left;
        while !a.is_char_boundary(cut) {
            cut -= 1;
        }
        out.push(a[..cut].to_string());
        break;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn raw_within_the_limit_is_kept() {
        let v = serde_json::json!({"a": "b"});
        assert_eq!(bounded_raw(v.clone()), v);
    }

    #[test]
    fn raw_over_the_limit_becomes_a_size_note() {
        let v = serde_json::json!({"a": "x".repeat(RAW_MAX_BYTES)});
        let got = bounded_raw(v);
        assert_eq!(got["dropped_bytes"], RAW_MAX_BYTES + 8);
    }

    #[test]
    fn args_are_cut_at_the_total_limit() {
        let args = vec!["a".repeat(4000), "é".repeat(100), "tail".into()];
        let got = bounded_args(args);
        assert_eq!(got.len(), 2);
        assert_eq!(got.iter().map(String::len).sum::<usize>(), ARGS_MAX_BYTES);
        let short = bounded_args(vec!["ls".into(), "-l".into()]);
        assert_eq!(short, vec!["ls".to_string(), "-l".to_string()]);
    }

    #[test]
    fn an_odd_cut_lands_on_a_character_boundary() {
        let got = bounded_args(vec!["a".repeat(4095), "é".into()]);
        assert_eq!(got[1], "");
    }
}
