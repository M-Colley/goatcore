//! Each adapter on recorded sensor lines (tests/fixtures/): what it emits, and
//! that every event it emits validates against goat.edr.event/v1.

use jsonschema::{Draft, JSONSchema};
use serde_json::Value;

use goat_edr::adapter::{Adapter, Ctx};
use goat_edr::event::{Host, SensorName};
use goat_edr::{adapter_for, SCHEMA};

fn host() -> Host {
    Host {
        id: "zagros-core-01".into(),
        site: "zagros-a".into(),
        peer: "zagros-core-01".into(),
        mesh_address: "100.127.0.10".into(),
        kernel: "6.8.0-generic".into(),
    }
}

pub fn assert_valid(events: &[Value]) {
    let schema: Value = serde_json::from_str(SCHEMA).expect("schema is JSON");
    let compiled = JSONSchema::options()
        .with_draft(Draft::Draft7)
        .compile(&schema)
        .expect("schema compiles");
    for e in events {
        if let Err(errors) = compiled.validate(e) {
            let why: Vec<String> = errors
                .map(|x| format!("{} at {}", x, x.instance_path))
                .collect();
            panic!("event does not validate: {why:?}\n{e}");
        }
    }
}

/// Every line of a fixture through one adapter, then a flush.
fn run(sensor: SensorName, fixture: &str) -> (Vec<Value>, Ctx) {
    let text = std::fs::read_to_string(format!(
        "{}/tests/fixtures/{fixture}",
        env!("CARGO_MANIFEST_DIR")
    ))
    .unwrap();
    let mut adapter: Box<dyn Adapter> = adapter_for(sensor).unwrap();
    let mut ctx = Ctx::new(sensor, "9.9.9", host());
    let mut events = Vec::new();
    for line in text.lines() {
        events.extend(adapter.translate_line(line, &mut ctx));
    }
    events.extend(adapter.flush(&mut ctx));
    let values: Vec<Value> = events
        .iter()
        .map(|e| serde_json::from_str(&e.to_line()).unwrap())
        .collect();
    assert_valid(&values);
    (values, ctx)
}

fn kinds(events: &[Value]) -> Vec<String> {
    events
        .iter()
        .map(|e| match e["kind"].as_str().unwrap() {
            "event" => format!(
                "{}/{}",
                e["area"].as_str().unwrap(),
                e["action"].as_str().unwrap()
            ),
            k => k.to_string(),
        })
        .collect()
}

#[test]
fn the_design_example_validates() {
    let doc = std::fs::read_to_string(format!(
        "{}/../../docs/design/endpoint-detection.md",
        env!("CARGO_MANIFEST_DIR")
    ))
    .unwrap();
    let start = doc
        .find("```json\n{\n  \"schema\": \"goat.edr.event/v1\"")
        .expect("example in the design");
    let body = &doc[start + 8..];
    let example: Value = serde_json::from_str(&body[..body.find("```").unwrap()]).unwrap();
    assert_valid(&[example]);
}

#[test]
fn falco_lines_become_events() {
    let (ev, ctx) = run(SensorName::Falco, "falco.jsonl");
    assert_eq!(
        kinds(&ev),
        [
            "process/exec",
            "file/open",
            "network/connect",
            "network/listen",
            "process/exit",
            "untranslated",
            "untranslated",
            "untranslated"
        ]
    );
    assert_eq!(ctx.untranslated, 3);
    let exec = &ev[0];
    assert_eq!(exec["time"], "2026-01-01T00:00:00.123456789Z");
    assert_eq!(exec["severity"], "low");
    assert_eq!(exec["sensor"]["name"], "falco");
    assert_eq!(exec["sensor"]["version"], "9.9.9");
    assert_eq!(exec["sensor"]["adapter"], "1");
    assert_eq!(exec["process"]["exe"], "/usr/bin/curl");
    assert_eq!(
        exec["process"]["args"],
        serde_json::json!(["-s", "http://192.0.2.9/"])
    );
    assert_eq!(exec["process"]["parent"]["exe"], "/usr/bin/bash");
    assert_eq!(
        exec["workload"],
        serde_json::json!({"identity_source": "none"})
    );
    let open = &ev[1];
    assert_eq!(
        open["file"],
        serde_json::json!({"path": "/run/spire/agent.sock", "flags": ["read", "write", "create"]})
    );
    assert_eq!(open["workload"]["container_id"], "3f2a9c1d0b7e");
    assert_eq!(open["severity"], "medium");
    assert_eq!(
        ev[2]["network"],
        serde_json::json!({"direction": "outbound", "protocol": "tcp",
            "local": {"address": "100.127.0.10", "port": 51000}, "remote": {"address": "192.0.2.9", "port": 443}})
    );
    assert_eq!(
        ev[3]["network"],
        serde_json::json!({"direction": "listen", "protocol": "udp", "local": {"address": "0.0.0.0", "port": 5353}})
    );
    assert_eq!(ev[3]["severity"], "critical");
    assert_eq!(
        ev[4]["time"], "2026-01-01T00:00:04.000000007Z",
        "evt.time when time is not UTC"
    );
    assert_eq!(ev[5]["raw"]["source"], "k8s_audit");
    assert_eq!(ev[5]["time"], "2026-01-01T00:00:05Z");
    assert_eq!(
        ev[7]["raw"],
        serde_json::json!({"line": "not a falco record"})
    );
    let ids: std::collections::BTreeSet<_> = ev
        .iter()
        .map(|e| e["id"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(ids.len(), ev.len(), "ids are unique");
}

#[test]
fn osquery_differential_results_become_state_events() {
    let (ev, ctx) = run(SensorName::Osquery, "osquery.jsonl");
    assert_eq!(
        kinds(&ev),
        [
            "state/changed",
            "state/changed",
            "state/changed",
            "state/changed",
            "untranslated"
        ]
    );
    assert_eq!(ctx.untranslated, 1);
    assert_eq!(ev[0]["time"], "2026-01-01T00:00:00.000000000Z");
    assert_eq!(ev[0]["state"]["table"], "listening_ports");
    assert_eq!(ev[0]["state"]["change"], "added");
    assert_eq!(ev[0]["state"]["row"]["port"], "22");
    assert_eq!(ev[1]["state"]["change"], "removed");
    assert_eq!(ev[1]["time"], "2026-01-01T00:01:00.000000000Z");
    let batch: Vec<(&str, &str)> = ev[2..4]
        .iter()
        .map(|e| {
            (
                e["state"]["change"].as_str().unwrap(),
                e["state"]["row"]["username"].as_str().unwrap(),
            )
        })
        .collect();
    assert_eq!(batch, [("added", "mallory"), ("removed", "ada")]);
    assert_eq!(ev[4]["raw"]["action"], "snapshot");
}

#[test]
fn auditd_records_group_into_events() {
    let (ev, ctx) = run(SensorName::Auditd, "audit.log");
    assert_eq!(
        kinds(&ev),
        [
            "process/exec",
            "file/open",
            "audit/privilege",
            "untranslated",
            "untranslated",
            // Events with no EOE, held until the flush, in the order they began.
            "audit/login",
            "audit/audit_config",
            "untranslated",
            "file/rename"
        ]
    );
    assert_eq!(ctx.untranslated, 3);
    let exec = &ev[0];
    assert_eq!(exec["time"], "2026-01-01T00:00:00.250000000Z");
    assert_eq!(
        exec["process"]["args"],
        serde_json::json!(["sudo", "ls", "-la"])
    );
    assert_eq!(exec["process"]["uid"], 1000);
    assert_eq!(exec["process"]["euid"], 0);
    assert_eq!(exec["process"]["parent"]["pid"], 4200);
    assert_eq!(
        exec["audit"],
        serde_json::json!({"type": "SYSCALL", "key": "privileged-priv_change"})
    );
    let open = &ev[1];
    assert_eq!(
        open["file"],
        serde_json::json!({"path": "/etc/shadow", "flags": ["write", "create", "truncate"]})
    );
    assert_eq!(
        open["process"]["exe"], "/usr/sbin/useradd",
        "the ENRICHED part is ignored"
    );
    assert_eq!(ev[5]["audit"], serde_json::json!({"type": "USER_LOGIN"}));
    assert_eq!(ev[5]["process"]["exe"], "/usr/sbin/sshd");
    assert!(ev[6].get("process").is_none());
    assert_eq!(ev[2]["audit"]["key"], "privileged-mount");
    assert_eq!(ev[3]["raw"]["records"].as_array().unwrap().len(), 1);
    assert_eq!(
        ev[4]["raw"],
        serde_json::json!({"line": "garbage that is not an audit record"})
    );
    assert!(ev[7]["raw"]["records"][0]
        .as_str()
        .unwrap()
        .starts_with("type=CRED_ACQ"));
    assert_eq!(
        ev[8]["file"],
        serde_json::json!({"path": "/etc/passwd.new"})
    );
    assert_eq!(ev[8]["audit"], serde_json::json!({"type": "SYSCALL"}));
}

#[test]
fn auditd_holds_a_record_until_its_event_ends() {
    let mut a = adapter_for(SensorName::Auditd).unwrap();
    let mut ctx = Ctx::new(SensorName::Auditd, "4.0", host());
    let login =
        "type=USER_LOGIN msg=audit(1767225602.500:102): pid=812 uid=0 msg='op=login res=success'";
    assert!(a.translate_line(login, &mut ctx).is_empty());
    assert_eq!(a.held(), vec![0]);
    let flushed = a.flush(&mut ctx);
    assert_eq!(flushed.len(), 1);
    assert!(a.held().is_empty());
    assert!(a.flush(&mut ctx).is_empty());
    assert!(a.translate_line("", &mut ctx).is_empty());
}

#[test]
fn an_oversized_record_keeps_raw_as_a_size_note() {
    let mut a = adapter_for(SensorName::Falco).unwrap();
    let mut ctx = Ctx::new(SensorName::Falco, "0.45.0", host());
    let line = format!("{{\"output\": \"{}\"}}", "x".repeat(9000));
    let ev = a.translate_line(&line, &mut ctx);
    let v: Value = serde_json::from_str(&ev[0].to_line()).unwrap();
    assert_valid(std::slice::from_ref(&v));
    assert_eq!(v["raw"], serde_json::json!({"dropped_bytes": 9013}));
}
