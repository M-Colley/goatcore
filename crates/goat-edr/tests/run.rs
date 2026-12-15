//! `goat-edr run --once` on sensor files in a temporary directory: events
//! written, offsets kept across runs, a truncated file read again, metrics
//! written, and a bad configuration refused with X-EDR-001.

use std::fs;
use std::io::Write;
use std::path::Path;
use std::process::Command;

use serde_json::Value;

const FIXTURES: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures");

fn goat_edr(config: &Path) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_goat-edr"))
        .args(["run", "--config"])
        .arg(config)
        .arg("--once")
        .output()
        .unwrap()
}

fn events(path: &Path) -> Vec<Value> {
    fs::read_to_string(path)
        .unwrap_or_default()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

fn count(events: &[Value], sensor: &str) -> usize {
    events
        .iter()
        .filter(|e| e["sensor"]["name"] == sensor)
        .count()
}

#[test]
fn run_once_writes_events_and_resumes_from_its_offsets() {
    let dir = tempfile::tempdir().unwrap();
    let d = dir.path();
    for f in ["falco.jsonl", "osquery.jsonl", "audit.log"] {
        fs::copy(format!("{FIXTURES}/{f}"), d.join(f)).unwrap();
    }
    fs::create_dir(d.join("textfile")).unwrap();
    let config = d.join("goat-edr.json");
    let cfg = serde_json::json!({
        "host": {"id": "zagros-core-01", "site": "zagros-a", "peer": "zagros-core-01",
                 "mesh_address": "100.127.0.10", "kernel": "6.8.0-generic"},
        "sensors": [
            {"name": "falco", "version": "0.45.0", "path": d.join("falco.jsonl")},
            {"name": "osquery", "version": "5.20.0", "path": d.join("osquery.jsonl")},
            {"name": "auditd", "version": "4.0.2", "path": d.join("audit.log")}
        ],
        "output": d.join("out/events.jsonl"),
        "state_dir": d.join("state"),
        "textfile_dir": d.join("textfile")
    });
    fs::write(&config, cfg.to_string()).unwrap();

    let out = goat_edr(&config);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let first = events(&d.join("out/events.jsonl"));
    assert_eq!(
        (
            count(&first, "falco"),
            count(&first, "osquery"),
            count(&first, "auditd")
        ),
        (8, 5, 9)
    );

    let prom = fs::read_to_string(d.join("textfile/goat_edr.prom")).unwrap();
    assert!(
        prom.contains("goat_edr_adapter_untranslated_total{sensor=\"falco\"} 3\n"),
        "{prom}"
    );
    assert!(
        prom.contains("goat_edr_adapter_untranslated_total{sensor=\"auditd\"} 1\n"),
        "{prom}"
    );
    assert!(
        prom.contains("goat_edr_sensor_last_event_timestamp_seconds{sensor=\"osquery\"} "),
        "{prom}"
    );

    // Nothing new: nothing written.
    assert!(goat_edr(&config).status.success());
    assert_eq!(events(&d.join("out/events.jsonl")).len(), first.len());

    // One new Falco line: one new event.
    let line = fs::read_to_string(d.join("falco.jsonl"))
        .unwrap()
        .lines()
        .next()
        .unwrap()
        .to_string();
    let mut f = fs::OpenOptions::new()
        .append(true)
        .open(d.join("falco.jsonl"))
        .unwrap();
    writeln!(f, "{line}").unwrap();
    assert!(goat_edr(&config).status.success());
    let second = events(&d.join("out/events.jsonl"));
    assert_eq!(second.len(), first.len() + 1);
    assert_eq!(second.last().unwrap()["area"], "process");

    // A truncated file is read from its start.
    fs::write(
        d.join("osquery.jsonl"),
        format!(
            "{}\n",
            fs::read_to_string(d.join("osquery.jsonl"))
                .unwrap()
                .lines()
                .next()
                .unwrap()
        ),
    )
    .unwrap();
    assert!(goat_edr(&config).status.success());
    assert_eq!(count(&events(&d.join("out/events.jsonl")), "osquery"), 6);
}

#[test]
fn a_partial_line_waits_for_its_newline() {
    let dir = tempfile::tempdir().unwrap();
    let d = dir.path();
    let config = d.join("c.json");
    let cfg = serde_json::json!({
        "host": {"id": "h", "site": "s", "peer": "p", "mesh_address": "100.127.0.10", "kernel": "k"},
        "sensors": [{"name": "osquery", "version": "5", "path": d.join("r.log")}],
        "output": d.join("events.jsonl"),
        "state_dir": d.join("state")
    });
    fs::write(&config, cfg.to_string()).unwrap();
    let full = fs::read_to_string(format!("{FIXTURES}/osquery.jsonl")).unwrap();
    let first = full.lines().next().unwrap();
    fs::write(d.join("r.log"), &first[..first.len() / 2]).unwrap();
    assert!(goat_edr(&config).status.success());
    assert!(events(&d.join("events.jsonl")).is_empty());
    fs::write(d.join("r.log"), format!("{first}\n")).unwrap();
    assert!(goat_edr(&config).status.success());
    let ev = events(&d.join("events.jsonl"));
    assert_eq!(ev.len(), 1);
    assert_eq!(ev[0]["kind"], "event");
    assert!(!d.join("textfile").exists());
}

#[test]
fn a_bad_configuration_is_refused_with_its_code() {
    let dir = tempfile::tempdir().unwrap();
    let config = dir.path().join("c.json");
    fs::write(
        &config,
        r#"{"host": {"id": "h", "site": "", "peer": "p", "mesh_address": "m"}, "sensors": []}"#,
    )
    .unwrap();
    let out = goat_edr(&config);
    assert_eq!(out.status.code(), Some(2));
    let err = String::from_utf8_lossy(&out.stderr);
    assert!(err.contains("X-EDR-001: host.site is empty"), "{err}");
    let missing = Command::new(env!("CARGO_BIN_EXE_goat-edr"))
        .arg("run")
        .output()
        .unwrap();
    assert_eq!(missing.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&missing.stderr).contains("--config is required"));
}
