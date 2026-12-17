//! The `goat-pull-agent` binary as its systemd timer runs it: what it prints,
//! where, and the exit code the unit sees.

use std::path::Path;
use std::process::{Command, Output};

fn run(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_goat-pull-agent"))
        .args(args)
        .output()
        .unwrap()
}

/// Exit code, standard output and standard error of one tick over `config`.
fn tick(config: &Path) -> (Option<i32>, String, String) {
    let o = run(&["tick", "--config", config.to_str().unwrap()]);
    (
        o.status.code(),
        String::from_utf8(o.stdout).unwrap(),
        String::from_utf8(o.stderr).unwrap(),
    )
}

/// Machine core1 of goatnet zagros, with an intent waiting in its source.
fn machine() -> (tempfile::TempDir, std::path::PathBuf) {
    let t = tempfile::tempdir().unwrap();
    let p = t.path();
    for d in ["source", "state", "ansible"] {
        std::fs::create_dir(p.join(d)).unwrap();
    }
    std::fs::write(
        p.join("ca.pem"),
        "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n",
    )
    .unwrap();
    std::fs::write(p.join("source/intent.json"), "{}").unwrap();
    std::fs::write(p.join("source/intent.json.sig"), "c2ln").unwrap();
    let config = p.join("pull-agent.yaml");
    std::fs::write(
        &config,
        format!(
            "goatnet: zagros\nmember: core\nmachine: core1\nca_key: {p}/ca.pem\nsource: {p}/source\nstate_dir: {p}/state\nansible: {{dir: {p}/ansible, inventory: {p}/ansible/inventory.yml, playbook: /bin/false}}\n",
            p = p.display()
        ),
    )
    .unwrap();
    (t, config)
}

#[test]
fn any_other_command_line_is_refused_with_the_usage() {
    for args in [
        &[][..],
        &["tick"],
        &["tick", "--config"],
        &["tock", "--config", "x"],
        &["tick", "--file", "x"],
    ] {
        let o = run(args);
        assert_eq!(o.status.code(), Some(2), "{args:?}");
        assert!(o.stdout.is_empty(), "{args:?}");
        assert_eq!(
            String::from_utf8(o.stderr).unwrap(),
            "usage: goat-pull-agent tick --config <file>\n"
        );
    }
}

#[test]
fn a_configuration_that_cannot_be_read_fails_the_unit_and_is_named() {
    let t = tempfile::tempdir().unwrap();
    let missing = t.path().join("pull-agent.yaml");
    let (code, out, err) = tick(&missing);
    assert_eq!((code, out.as_str()), (Some(1), ""));
    assert!(err.starts_with("GB-667: "), "{err}");
    assert!(err.contains(missing.to_str().unwrap()), "{err}");
}

#[test]
fn a_source_that_cannot_be_read_fails_the_unit_and_is_named() {
    let (t, config) = machine();
    std::fs::remove_file(t.path().join("source/intent.json")).unwrap();
    let (code, out, err) = tick(&config);
    assert_eq!((code, out.as_str()), (Some(1), ""));
    assert!(err.starts_with("GB-668: "), "{err}");
    assert!(err.contains("source/intent.json"), "{err}");
}

#[test]
fn an_intent_the_binary_cannot_check_is_refused_and_written_once() {
    let (t, config) = machine();
    let (code, out, err) = tick(&config);
    assert_eq!((code, err.as_str()), (Some(0), ""));
    assert!(out.starts_with("refused: "), "{out}");
    assert!(out.contains("carries no signature check"), "{out}");
    let status = t.path().join("state/status.jsonl");
    let written = std::fs::read_to_string(&status).unwrap();
    assert_eq!(written.lines().count(), 1);
    assert!(written.contains("GB-661"), "{written}");

    let (code, out, _) = tick(&config);
    assert_eq!(code, Some(0));
    assert!(out.starts_with("refused as before: "), "{out}");
    assert_eq!(std::fs::read_to_string(&status).unwrap(), written);
}

#[test]
fn a_tick_that_waits_says_for_what_and_reads_nothing() {
    let (t, config) = machine();
    let state = t.path().join("state");
    let lock = std::fs::File::create(state.join("lock")).unwrap();
    lock.lock().unwrap();
    let (code, out, _) = tick(&config);
    assert_eq!(code, Some(0));
    assert_eq!(out, "another tick is running; nothing read\n");
    lock.unlock().unwrap();

    std::fs::write(
        state.join("failures.json"),
        r#"{"count":1,"last":"2999-01-01T00:00:00Z"}"#,
    )
    .unwrap();
    let (code, out, _) = tick(&config);
    assert_eq!(code, Some(0));
    assert_eq!(
        out,
        "backing off after failed ticks until 2999-01-01T00:10:00Z; nothing read\n"
    );
    assert!(!state.join("status.jsonl").exists());
}
