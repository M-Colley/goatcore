//! `goatbuilder -o json federate`: stdout is exactly one JSON document, from
//! every phase. What a phase's command or verb prints goes to stderr, as
//! phase 3's halves already do, so a driver (or the edge driver's hand-off)
//! can read the run's report from stdout.

mod federate_world;

use federate_world::{says, world};

/// The `goat` stand-in prints on stdout, as `goat federate lint` and
/// `compose` do: a phase that spawns its command leaves stdout to the report
/// (the command's output goes to its own log).
#[test]
fn a_phase_commands_output_does_not_reach_the_json_report() {
    let w = world();
    std::fs::write(w.work.join("keys.txt"), "xaa=QUJD\nxab=QUJE\n").unwrap();
    let stub = w.root.path().join("bin/goat");
    let body = std::fs::read_to_string(&stub).unwrap();
    std::fs::write(
        &stub,
        body.replacen("#!/bin/sh\n", "#!/bin/sh\necho \"goat says $2\"\n", 1),
    )
    .unwrap();
    let (out, v) = w.run(&["hello-ally", "--to", "9"]);
    assert!(out.status.success(), "{}", says(&out));
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(
        !stdout.contains("goat says"),
        "a phase's command printed into the report: {stdout}"
    );
    assert!(v.is_object(), "stdout is not one JSON document: {stdout}");
}

/// The verbs in process (the default): phase 4's lint report goes to stderr.
#[test]
fn an_in_process_verbs_report_does_not_reach_the_json_report() {
    let w = world();
    let (out, _) = w.run(&["hello-ally", "--to", "3"]);
    assert!(out.status.success(), "{}", says(&out));
    let out = w
        .command(&["hello-ally", "--from", "4", "--to", "4"])
        .env_remove("FED_VERBS")
        .output()
        .unwrap();
    let stdout = String::from_utf8_lossy(&out.stdout);
    let v: Result<serde_json::Value, _> = serde_json::from_str(&stdout);
    assert!(v.is_ok(), "stdout is not one JSON document: {stdout}");
}
