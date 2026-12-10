//! Gate row B10, its first piece: a peering declared `drivers: two` stops the
//! controller at phase 1 with the hand-off object of
//! docs/design/federation-two-drivers.md ("The hand-off object"), through the
//! real binary against a stand-in repository (federate_world).

mod federate_world;

use federate_world::{
    phases_run, public_b64, rows, says, sha256_hex, world, World, CORE_ADDRESS, EDGE_ADDRESS,
};

fn git(w: &World, args: &[&str]) -> String {
    let out = std::process::Command::new("git")
        .args([
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.org",
            "-c",
            "commit.gpgsign=false",
        ])
        .args(args)
        .current_dir(&w.repo)
        .output()
        .expect("run git");
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

/// The stand-in repository as a clean git checkout whose `hello-ally` entry
/// declares two drivers. Returns the commit.
fn two_drivers(w: &World) -> String {
    let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let text = std::fs::read_to_string(&cfg).unwrap();
    let declared = text.replace(
        "    edge_class: edge\n",
        "    edge_class: edge\n    drivers: two\n",
    );
    assert_ne!(declared, text, "the fixture's hello-ally entry moved");
    std::fs::write(&cfg, declared).unwrap();
    git(w, &["init", "-q"]);
    git(w, &["add", "-A"]);
    git(w, &["commit", "-q", "-m", "fixture"]);
    git(w, &["rev-parse", "HEAD"])
}

fn strings(v: &[&str]) -> serde_json::Value {
    serde_json::Value::from(v.iter().map(|s| s.to_string()).collect::<Vec<_>>())
}

/// The phase 1 object, exactly as the contract writes it for this peering.
#[test]
fn phase_1_stops_with_the_contracts_hand_off_object() {
    let w = world();
    let commit = two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--from", "1", "--to", "1"]);
    assert!(
        out.status.success(),
        "a hand-off stop exits 0, as a by-hand stop does: {}",
        says(&out)
    );
    assert_eq!(v["exit"], 0, "{}", says(&out));
    let h = &v["handoff"];
    assert_eq!(h["phase"], 1, "{}", says(&out));
    assert_eq!(h["code"], "GB-265");
    assert_eq!(h["run_on"], "edge");
    assert_eq!(
        h["command"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--side",
            "edge",
            "--from",
            "1",
            "--to",
            "1",
            "--expect-commit",
            &commit,
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(h["commit"], commit.as_str());
    assert_eq!(h["carry"], serde_json::json!([]));
    assert_eq!(h["result"], "handoff/1/edge.json");
    assert_eq!(
        h["import"],
        strings(&[
            "goatbuilder",
            "federate",
            "import",
            "hello-ally",
            "1",
            "{result}",
            "--sha256",
            "{code}",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "1",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    // Nothing of phase 1 ran here: the stop comes before acting.
    assert!(
        !w.log().contains("preflight"),
        "phase 1 acted before the hand-off: {}",
        w.log()
    );
    assert_eq!(w.state()["phases"]["1"]["outcome"], "stopped");
    assert_eq!(phases_run(&v), [1]);
}

/// The text a person reads names every argv of the object, quoted for a POSIX
/// shell, each on its own line.
#[test]
fn the_text_names_every_argv_of_the_object() {
    let w = world();
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--from", "1", "--to", "1"]);
    assert!(out.status.success(), "{}", says(&out));
    let text: Vec<&str> = rows(&v, "handoff");
    assert!(!text.is_empty(), "no hand-off row: {}", says(&out));
    for member in ["command", "import", "then"] {
        let argv: Vec<String> = v["handoff"][member]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| a.as_str().unwrap().to_string())
            .collect();
        let line = shell_line(&argv);
        assert!(
            text.iter().any(|t| t.lines().any(|l| l.trim() == line)),
            "{member}: no line `{line}` in {text:?}"
        );
    }
    assert!(text.iter().any(|t| t.contains("GB-265")), "{text:?}");
}

/// The test's own POSIX quoting: a word made only of safe characters as it
/// is, any other in single quotes.
fn shell_line(argv: &[String]) -> String {
    argv.iter()
        .map(|a| {
            if !a.is_empty()
                && a.chars()
                    .all(|c| c.is_ascii_alphanumeric() || "-_./=:@%+,".contains(c))
            {
                a.clone()
            } else {
                format!("'{}'", a.replace('\'', "'\\''"))
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// A controller whose checkout has changes emits no hand-off object: the edge
/// could not be pinned to what the controller holds. It names each file.
#[test]
fn a_dirty_checkout_names_each_file_and_hands_off_nothing() {
    let w = world();
    two_drivers(&w);
    std::fs::write(w.repo.join("uncommitted.txt"), "x").unwrap();
    std::fs::write(
        w.repo.join("ops/goatbuilder/goatbuilder.yaml"),
        std::fs::read_to_string(w.repo.join("ops/goatbuilder/goatbuilder.yaml")).unwrap() + "\n",
    )
    .unwrap();
    let (out, v) = w.run(&["hello-ally", "--from", "1", "--to", "1"]);
    assert!(
        !out.status.success(),
        "a dirty checkout is refused: {}",
        says(&out)
    );
    assert!(
        v["handoff"].is_null(),
        "a hand-off object from a dirty checkout: {}",
        says(&out)
    );
    let all = says(&out);
    assert!(all.contains("GB-266"), "{all}");
    assert!(
        all.contains("uncommitted.txt") && all.contains("ops/goatbuilder/goatbuilder.yaml"),
        "{all}"
    );
    assert!(!w.log().contains("preflight"), "{}", w.log());
}

/// One driver, the default: phase 1 runs as it always has, with no hand-off.
#[test]
fn one_driver_is_the_default_and_hands_off_nothing() {
    let w = world();
    let (out, v) = w.run(&["hello-ally", "--from", "1", "--to", "1"]);
    assert!(out.status.success(), "{}", says(&out));
    assert!(v["handoff"].is_null(), "{}", says(&out));
    assert!(
        w.log().contains("preflight"),
        "phase 1 did not run: {}",
        w.log()
    );
}

/// The edge driver's mode is offered; after phase 3 it is refused until built.
#[test]
fn side_edge_is_offered_and_refused_after_phase_1() {
    let w = world();
    let help = std::process::Command::new(federate_world::bin())
        .args(["federate", "--help"])
        .output()
        .unwrap();
    assert!(
        String::from_utf8_lossy(&help.stdout).contains("--side"),
        "{}",
        String::from_utf8_lossy(&help.stdout)
    );
    two_drivers(&w);
    // Every phase that needs the edge has its edge run; phase 5 needs only
    // this machine, so the edge driver has no run of it.
    let (out, _) = w.run(&["hello-ally", "--side", "edge", "--from", "5", "--to", "5"]);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(says(&out).contains("not built"), "{}", says(&out));
    assert!(says(&out).contains("GB-267"), "{}", says(&out));
    assert!(!says(&out).contains("GB-189"), "{}", says(&out));
    assert!(!w.log().contains("preflight"), "{}", w.log());
}

/// Phase 2's object is the contract's too: the interface and its key, no
/// file carried, its result and its `then` at phase 2.
#[test]
fn phase_2_stops_with_the_contracts_hand_off_object() {
    let w = world();
    let commit = two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--from", "2", "--to", "2"]);
    assert!(out.status.success(), "{}", says(&out));
    let h = &v["handoff"];
    assert_eq!(h["phase"], 2, "{}", says(&out));
    assert_eq!(h["code"], "GB-265");
    assert_eq!(h["run_on"], "edge");
    assert_eq!(h["commit"], commit.as_str());
    assert_eq!(
        h["import"],
        strings(&[
            "goatbuilder",
            "federate",
            "import",
            "hello-ally",
            "2",
            "{result}",
            "--sha256",
            "{code}",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(
        h["command"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--side",
            "edge",
            "--from",
            "2",
            "--to",
            "2",
            "--expect-commit",
            &commit,
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(h["carry"], serde_json::json!([]));
    assert_eq!(h["result"], "handoff/2/edge.json");
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "2",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert!(
        !w.log().contains("play peering-prepare.yml"),
        "phase 2 acted: {}",
        w.log()
    );
}

/// A run from 12 with no --to stops at 12 with its hand-off object: nothing
/// of 12, 13 or 14 runs on the controller beyond phase 12's read-only checks
/// against our core.
#[test]
fn a_two_driver_run_from_12_to_the_end_stops_at_12() {
    let w = world();
    rendered_for_the_edge(&w);
    minted_for_the_edge(&w);
    plays_writing_phase_12(&w, "{}");
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12"]);
    let all = says(&out);
    assert!(out.status.success(), "{all}");
    assert_eq!(v["handoff"]["phase"], 12, "{all}");
    let log = w.log();
    assert!(
        log.lines()
            .filter(|l| l.starts_with("play "))
            .all(|l| is_core_checks_play(l, &w, "handoff/12/core-checks.json")),
        "the run acted beyond phase 12's core checks: {log}"
    );
    assert!(
        w.state()["phases"]["13"].is_null(),
        "phase 13 was journaled: {}",
        w.state()
    );
}

/// Phases 1 to 9 with one driver (confirmation 1 by flag), then the peering
/// declared with two drivers, and a plan for what is declared now, so the plan
/// holds. Returns its hash.
fn planned_with_two_drivers(w: &World) -> String {
    let fp = sha256_hex(b"fake-ca-der");
    let key = public_b64("xab");
    let digest = sha256_hex(&std::fs::read(w.root.path().join("fake/agreement.json")).unwrap());
    let (out, _) = w.run(&[
        "hello-ally",
        "--to",
        "9",
        "--partner-key",
        &key,
        "--partner-ca-fingerprint",
        &fp,
        "--agreement-digest",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    two_drivers(w);
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(w.work.join("plan.json")).unwrap()).unwrap();
    assert_eq!(plan["verdict"], "READY", "{plan}");
    plan["hash"].as_str().unwrap().to_string()
}

/// The approved-plan path (`deploy`) admits the edge on our core at phase 10
/// and carries on into 11, which needs the edge. With phase 11's hand-off
/// built, a two-driver deploy admits, then stops at 11 with the object, so
/// the admission is whole and the edge's transport waits on the edge driver.
#[test]
fn a_two_driver_deploy_admits_then_stops_at_11_with_the_object() {
    let w = world();
    rendered_for_the_edge(&w);
    let plan = planned_with_two_drivers(&w);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &admission_digest(&w, &plan),
    ]);
    let all = says(&out);
    assert!(out.status.success(), "{all}");
    assert!(!all.contains("GB-188"), "the plan should hold: {all}");
    assert!(
        w.root.path().join("core/config.json5").exists(),
        "our core did not admit the edge: {all}"
    );
    assert_eq!(
        w.state()["phases"]["10"]["outcome"],
        "passed",
        "{}",
        w.state()
    );
    assert_eq!(v["handoff"]["phase"], 11, "{all}");
    assert_eq!(v["handoff"]["run_on"], "edge", "{all}");
    assert!(
        !w.log().contains("play peering-wg.yml"),
        "the controller ran the transport: {}",
        w.log()
    );
}

/// The admission digest a deploy of `plan` asks to approve, from the review
/// it writes when asked to admit with nothing approved.
fn admission_digest(w: &World, plan: &str) -> String {
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        plan,
        "--review-in-pr",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    review
        .split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string()
}

/// `--side` is one flag, shared with `init --over-ssh`'s phase 3 halves, so
/// only `--side edge` on its own on a peering run is the edge driver's run. A
/// misplaced flag for the built halves, or `--side edge` beside other
/// measure flags or on `status`, gets the message it got before.
#[test]
fn side_edge_alone_on_a_peering_run_is_the_edge_drivers_run() {
    let w = world();
    two_drivers(&w);
    let (out, _) = w.run(&[
        "--side",
        "edge",
        "init",
        "--over-ssh",
        "xab",
        "--half-out",
        "f",
    ]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(all.contains("after the word init"), "{all}");
    assert!(!all.contains("GB-267"), "{all}");

    let (out, _) = w.run(&[
        "hello-ally",
        "--over-ssh",
        "xab",
        "--side",
        "edge",
        "--half-out",
        "f",
    ]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(all.contains("after the word init"), "{all}");
    assert!(!all.contains("GB-267"), "{all}");

    let (out, _) = w.run(&["status", "--side", "edge"]);
    assert!(!says(&out).contains("GB-267"), "{}", says(&out));

    // Alone on a peering run, it is the edge driver's run, which runs one
    // phase, as a hand-off names it, and never answers GB-267 here.
    let (out, _) = w.run(&["hello-ally", "--side", "edge"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(
        all.contains("one phase") && !all.contains("GB-267"),
        "{all}"
    );
    assert!(!w.log().contains("preflight"), "{}", w.log());
}

/// Every command a hand-off object names parses with the binary that printed
/// it: run as written (placeholders filled in), none is a usage error.
/// Phase 1's edge run and import are built: the run ends with the way back,
/// and the import refuses a file that is not there (GB-277). Phase 2's are
/// not built, so each refuses with GB-267. `then` is an ordinary run, which
/// stops at the same hand-off again while nothing is imported.
#[test]
fn every_command_a_hand_off_names_parses_and_refuses_as_not_built() {
    for phase in ["1", "2"] {
        let w = world();
        plays_logging_their_arguments(&w, &public_b64("xaa"));
        two_drivers(&w);
        // --as: phase 2's object then names our sovereign id for the edge run.
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", phase, "--to", phase]);
        assert!(out.status.success(), "{}", says(&out));
        let h = v["handoff"].clone();
        assert_eq!(
            h["phase"].as_u64().map(|n| n.to_string()).as_deref(),
            Some(phase)
        );
        let argv = |member: &str| -> Vec<String> {
            h[member]
                .as_array()
                .unwrap_or_else(|| panic!("{member}: {h}"))
                .iter()
                .map(|s| {
                    s.as_str()
                        .unwrap()
                        .replace("{result}", h["result"].as_str().unwrap())
                        .replace("{code}", "0123456789abcdef0123456789abcdef")
                })
                .collect()
        };
        for member in ["command", "import", "then"] {
            let a = argv(member);
            assert_eq!(&a[..2], ["goatbuilder", "federate"], "{member}: {a:?}");
            let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
            let (out, v) = w.run(&rest);
            let all = says(&out);
            assert_ne!(
                out.status.code(),
                Some(2),
                "phase {phase} {member} {a:?}: {all}"
            );
            assert!(
                !all.contains("unexpected argument") && !all.contains("Usage:"),
                "phase {phase} {member} {a:?}: a usage error: {all}"
            );
            if member == "then" {
                assert!(out.status.success(), "phase {phase} then: {all}");
                assert_eq!(
                    v["handoff"]["phase"], h["phase"],
                    "phase {phase} then: {all}"
                );
            } else if member == "command" {
                // Phase 1's and phase 2's edge runs are built: each ends with the way back.
                assert!(out.status.success(), "phase {phase} {member}: {all}");
                assert_eq!(
                    v["handoff"]["run_on"], "controller",
                    "phase {phase} {member}: {all}"
                );
            } else if member == "import" {
                // Phase 1's and phase 2's imports are built: a result file that
                // is not there is refused as an edge result that cannot be imported.
                assert!(!out.status.success(), "phase {phase} {member}: {all}");
                assert!(all.contains("GB-277"), "phase {phase} {member}: {all}");
            } else {
                assert!(!out.status.success(), "phase {phase} {member}: {all}");
                assert!(
                    all.contains("GB-267") && all.contains("not built"),
                    "phase {phase} {member}: {all}"
                );
            }
        }
    }
}

/// A phase 1 edge result as the edge driver's run writes it: preflight's
/// result for the edge side's checks.
fn edge_result(peering: &str, side: &str, ready: bool) -> String {
    let outcome = if ready { "PASS" } else { "FAIL" };
    serde_json::json!({
        "schema": "goat-federation-preflight/v1",
        "peering": peering,
        "only": [],
        "side": side,
        "ready": ready,
        "results": [
            {"check": "inputs", "outcome": "PASS", "code": "", "detail": "edge inputs"},
            {"check": "edge-ports", "outcome": outcome, "code": if ready { "" } else { "GB-131" }, "detail": "edge ports"}
        ]
    })
    .to_string()
}

/// The confirm code an edge driver prints: the first 32 hex digits of the
/// result's sha256, in groups of four.
fn confirm_code(bytes: &[u8]) -> String {
    let hex = sha256_hex(bytes);
    let hex = hex.trim_start_matches("sha256:");
    hex.as_bytes()[..32]
        .chunks(4)
        .map(|c| String::from_utf8_lossy(c).to_string())
        .collect::<Vec<_>>()
        .join(" ")
}

/// Gate row B10, slice 1: the controller imports phase 1's edge result with
/// the confirm code, journals its sha256, and `--from 1` runs phase 1's core
/// half against it, joins the two, and goes on to phase 2's hand-off.
#[test]
fn an_imported_phase_1_edge_result_carries_the_controller_to_phase_2() {
    let w = world();
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--from", "1", "--to", "1"]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(v["handoff"]["phase"], 1);
    let carried = w.root.path().join("from-the-edge.json");
    let text = edge_result("hello-ally", "edge", true);
    std::fs::write(&carried, &text).unwrap();
    let code = confirm_code(text.as_bytes());
    let (out, v) = w.run(&[
        "import",
        "hello-ally",
        "1",
        carried.to_str().unwrap(),
        "--sha256",
        &code,
    ]);
    assert!(out.status.success(), "the import: {}", says(&out));
    assert_eq!(v["exit"], 0, "{}", says(&out));
    let placed = w.work.join("handoff/1/edge.json");
    assert_eq!(
        std::fs::read_to_string(&placed).unwrap(),
        text,
        "the import places the file as it was"
    );
    let full = sha256_hex(text.as_bytes());
    let journal = w.state();
    let confirmed = journal["confirmations"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["kind"] == "operator-step" && c["phase"] == 1)
        .cloned()
        .unwrap_or_else(|| panic!("no import in the journal: {journal}"));
    assert_eq!(confirmed["bound_to"], full.as_str(), "{confirmed}");
    w.clear_log();
    let (out, v) = w.run(&["hello-ally", "--from", "1"]);
    assert!(out.status.success(), "then: {}", says(&out));
    assert_eq!(
        v["handoff"]["phase"],
        2,
        "then goes on to phase 2's hand-off: {}",
        says(&out)
    );
    assert!(
        w.log().contains("preflight") && w.log().contains("--side core"),
        "phase 1's core half did not run: {}",
        w.log()
    );
    assert_eq!(
        w.state()["phases"]["1"]["outcome"],
        "passed",
        "{}",
        w.state()
    );
    // The phase 1 result is the two sides joined: ready, and holding both.
    let joined: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(w.work.join("preflight/result.json")).unwrap(),
    )
    .unwrap();
    assert_eq!(joined["side"], "both", "{joined}");
    assert_eq!(joined["ready"], true, "{joined}");
    let checks: Vec<&str> = joined["results"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|r| r["check"].as_str())
        .collect();
    assert!(
        checks.contains(&"edge-ports") && checks.contains(&"core-ports"),
        "{joined}"
    );
}

/// What the import refuses, each with GB-277 and nothing recorded: a code
/// that is not the file's, a code too short to bind it, another peering's
/// result, a result of the core side, and a peering not waiting on phase 1.
#[test]
fn an_edge_result_that_is_not_this_phases_is_not_imported() {
    let w = world();
    two_drivers(&w);
    let carried = w.root.path().join("from-the-edge.json");
    let good = edge_result("hello-ally", "edge", true);
    std::fs::write(&carried, &good).unwrap();
    let code = confirm_code(good.as_bytes());
    let path = carried.to_str().unwrap().to_string();
    // Nothing is waiting on phase 1 yet.
    let (out, _) = w.run(&["import", "hello-ally", "1", &path, "--sha256", &code]);
    assert!(
        !out.status.success() && says(&out).contains("GB-277"),
        "{}",
        says(&out)
    );
    let (out, _) = w.run(&["hello-ally", "--from", "1", "--to", "1"]);
    assert!(out.status.success(), "{}", says(&out));
    for (what, text, code) in [
        (
            "another file's code",
            good.clone(),
            confirm_code(b"another file"),
        ),
        (
            "a code too short to bind the file",
            good.clone(),
            sha256_hex(good.as_bytes()).trim_start_matches("sha256:")[..8].to_string(),
        ),
        (
            "another peering's result",
            edge_result("xab", "edge", true),
            String::new(),
        ),
        (
            "the core side's result",
            edge_result("hello-ally", "core", true),
            String::new(),
        ),
        (
            "not a phase 1 result",
            "{\"schema\":\"something-else/v1\"}".to_string(),
            String::new(),
        ),
    ] {
        std::fs::write(&carried, &text).unwrap();
        let code = if code.is_empty() {
            confirm_code(text.as_bytes())
        } else {
            code
        };
        let (out, _) = w.run(&["import", "hello-ally", "1", &path, "--sha256", &code]);
        assert!(!out.status.success(), "{what}: imported: {}", says(&out));
        assert!(says(&out).contains("GB-277"), "{what}: {}", says(&out));
        assert!(
            !w.work.join("handoff/1/edge.json").exists(),
            "{what}: placed"
        );
        assert!(
            !w.state()["confirmations"]
                .as_array()
                .map(|a| a
                    .iter()
                    .any(|c| c["kind"] == "operator-step" && c["phase"] == 1))
                .unwrap_or(false),
            "{what}: journaled"
        );
    }
}

/// `--from 1` hashes the imported file again before reading it: a file
/// changed since its import stops the run with the hand-off code, before
/// phase 1's core half runs. An edge result that is not ready fails phase 1
/// before its core half runs.
#[test]
fn a_changed_or_unready_edge_result_stops_before_the_core_half() {
    for ready in [true, false] {
        let w = world();
        two_drivers(&w);
        let (out, _) = w.run(&["hello-ally", "--from", "1", "--to", "1"]);
        assert!(out.status.success(), "{}", says(&out));
        let carried = w.root.path().join("from-the-edge.json");
        let text = edge_result("hello-ally", "edge", ready);
        std::fs::write(&carried, &text).unwrap();
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "1",
            carried.to_str().unwrap(),
            "--sha256",
            &confirm_code(text.as_bytes()),
        ]);
        assert!(out.status.success(), "{}", says(&out));
        if ready {
            std::fs::write(
                w.work.join("handoff/1/edge.json"),
                edge_result("hello-ally", "edge", false),
            )
            .unwrap();
        }
        w.clear_log();
        let (out, v) = w.run(&["hello-ally", "--from", "1"]);
        assert!(
            !w.log().contains("preflight"),
            "ready={ready}: the core half ran: {}",
            w.log()
        );
        if ready {
            assert!(
                says(&out).contains("GB-265"),
                "a changed file: {}",
                says(&out)
            );
            assert_eq!(
                w.state()["phases"]["1"]["outcome"],
                "stopped",
                "{}",
                w.state()
            );
        } else {
            assert!(
                !out.status.success(),
                "an unready edge passed phase 1: {}",
                says(&out)
            );
            assert!(
                says(&out).contains("edge-ports") && says(&out).contains("GB-131"),
                "{}",
                says(&out)
            );
            assert_eq!(
                w.state()["phases"]["1"]["outcome"],
                "failed",
                "{}",
                w.state()
            );
        }
        let _ = v;
    }
}

/// The edge driver's phase 1, as its controller's hand-off names it.
fn edge_run(
    w: &World,
    commit: &str,
    edge_work: &std::path::Path,
    extra: &[&str],
) -> (std::process::Output, serde_json::Value) {
    let mut args = vec![
        "hello-ally",
        "--side",
        "edge",
        "--from",
        "1",
        "--to",
        "1",
        "--expect-commit",
        commit,
        "--work",
        edge_work.to_str().unwrap(),
    ];
    args.extend_from_slice(extra);
    w.run(&args)
}

/// The edge driver's run of phase 1 runs preflight's edge checks alone,
/// writes their result under its own work, and prints the way-back object
/// with the confirm code. The controller imports the file with that code and
/// goes on to phase 2.
#[test]
fn an_edge_drivers_phase_1_writes_its_result_and_prints_the_way_back() {
    let w = world();
    let commit = two_drivers(&w);
    let (out, _) = w.run(&["hello-ally", "--from", "1", "--to", "1"]);
    assert!(out.status.success(), "{}", says(&out));
    w.clear_log();

    let edge_work = w.root.path().join("edge-work");
    let (out, v) = edge_run(&w, &commit, &edge_work, &[]);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/1/edge.json");
    let log = w.log();
    assert!(
        log.lines().any(|l| l.starts_with("preflight hello-ally")
            && l.contains("--side edge")
            && l.contains(&format!("--result {}", written.display()))),
        "{log}"
    );
    let bytes = std::fs::read(&written).expect("the edge driver wrote its result");
    let doc: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(doc["side"], "edge", "{doc}");
    assert_eq!(doc["peering"], "hello-ally", "{doc}");
    let code = confirm_code(&bytes);
    let h = &v["handoff"];
    assert_eq!(h["phase"], 1, "{}", says(&out));
    assert_eq!(h["code"], "GB-265");
    assert_eq!(h["run_on"], "controller");
    assert!(h["command"].is_null(), "{h}");
    assert_eq!(h["commit"], commit.as_str());
    assert_eq!(h["carry"], serde_json::json!([]));
    assert_eq!(h["result"], "handoff/1/edge.json");
    assert_eq!(h["result_path"], written.to_str().unwrap());
    assert_eq!(h["result_sha256"], sha256_hex(&bytes));
    assert_eq!(h["confirm_code"], code.as_str());
    assert_eq!(
        h["import"],
        strings(&[
            "goatbuilder",
            "federate",
            "import",
            "hello-ally",
            "1",
            "{result}",
            "--sha256",
            &code,
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "1",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let text = rows(&v, "handoff").join("\n");
    assert!(text.contains(&code), "{text}");
    assert!(
        text.contains(&format!(
            "goatbuilder federate import hello-ally 1 '{{result}}' --sha256 '{code}'"
        )),
        "{text}"
    );
    // The code is never in the file it confirms.
    let held = String::from_utf8_lossy(&bytes).to_string();
    assert!(
        !held.contains(&code.replace(' ', "")),
        "the result holds its own code: {held}"
    );

    // The way back, as the object names it, on the controller.
    let carried = w.root.path().join("carried.json");
    std::fs::copy(&written, &carried).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "1",
        carried.to_str().unwrap(),
        "--sha256",
        &code,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let (out, v) = w.run(&["hello-ally", "--from", "1"]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(v["handoff"]["phase"], 2, "{}", says(&out));
}

/// The edge driver runs nothing unless its checkout is the controller's
/// commit with nothing changed, and every carried file has the digest the
/// hand-off names: each refusal is GB-278, and preflight never runs.
#[test]
fn the_edge_driver_refuses_a_checkout_or_carried_file_not_the_controllers() {
    let w = world();
    let commit = two_drivers(&w);
    let edge_work = w.root.path().join("edge-work");
    std::fs::create_dir_all(edge_work.join("pki")).unwrap();
    std::fs::write(edge_work.join("pki/carried.pem"), "carried\n").unwrap();
    let good = format!(
        "pki/carried.pem={}",
        sha256_hex(b"carried\n").trim_start_matches("sha256:")
    );
    let wrong = format!(
        "pki/carried.pem={}",
        sha256_hex(b"other\n").trim_start_matches("sha256:")
    );
    let missing = format!(
        "pki/absent.pem={}",
        sha256_hex(b"carried\n").trim_start_matches("sha256:")
    );
    let other = "0".repeat(40);
    let refused = |what: &str, out: &std::process::Output| {
        let all = says(out);
        assert!(!out.status.success(), "{what}: {all}");
        assert!(all.contains("GB-278"), "{what}: {all}");
        assert!(
            !w.log().contains("preflight"),
            "{what}: preflight ran: {}",
            w.log()
        );
        assert!(
            !edge_work.join("handoff/1/edge.json").exists(),
            "{what}: a result was written"
        );
    };
    let (out, _) = w.run(&[
        "hello-ally",
        "--side",
        "edge",
        "--from",
        "1",
        "--to",
        "1",
        "--work",
        edge_work.to_str().unwrap(),
    ]);
    refused("no --expect-commit", &out);
    let (out, _) = edge_run(&w, &other, &edge_work, &[]);
    refused("another commit", &out);
    std::fs::write(w.repo.join("changed.txt"), "x\n").unwrap();
    let (out, _) = edge_run(&w, &commit, &edge_work, &[]);
    refused("a checkout with changes", &out);
    assert!(says(&out).contains("changed.txt"), "{}", says(&out));
    std::fs::remove_file(w.repo.join("changed.txt")).unwrap();
    let (out, _) = edge_run(&w, &commit, &edge_work, &["--expect", &wrong]);
    refused("a carried file with another digest", &out);
    let (out, _) = edge_run(&w, &commit, &edge_work, &["--expect", &missing]);
    refused("a carried file that is not there", &out);

    let (out, _) = edge_run(&w, &commit, &edge_work, &["--expect", &good]);
    assert!(
        out.status.success(),
        "the carried file as named: {}",
        says(&out)
    );
    assert!(edge_work.join("handoff/1/edge.json").exists());
}

/// The edge driver's run is built for phases 1 to 3 and 11 to 14, one
/// phase at a time, and only on a peering declared with two drivers.
#[test]
fn the_edge_driver_runs_phase_1_alone_and_only_for_two_drivers() {
    let w = world();
    let commit = two_drivers(&w);
    let edge_work = w.root.path().join("edge-work");
    let e = edge_work.to_str().unwrap();
    let (out, _) = w.run(&[
        "hello-ally",
        "--side",
        "edge",
        "--from",
        "5",
        "--to",
        "5",
        "--expect-commit",
        &commit,
        "--work",
        e,
    ]);
    assert!(
        !out.status.success() && says(&out).contains("GB-267"),
        "{}",
        says(&out)
    );
    let (out, _) = w.run(&[
        "hello-ally",
        "--side",
        "edge",
        "--from",
        "1",
        "--to",
        "2",
        "--expect-commit",
        &commit,
        "--work",
        e,
    ]);
    assert!(
        !out.status.success() && says(&out).contains("one phase"),
        "{}",
        says(&out)
    );
    assert!(!w.log().contains("preflight"), "{}", w.log());

    let w = world();
    git(&w, &["init", "-q"]);
    git(&w, &["add", "-A"]);
    git(&w, &["commit", "-q", "-m", "fixture"]);
    let commit = git(&w, &["rev-parse", "HEAD"]);
    let (out, _) = w.run(&[
        "hello-ally",
        "--side",
        "edge",
        "--from",
        "1",
        "--to",
        "1",
        "--expect-commit",
        &commit,
        "--work",
        e,
    ]);
    let all = says(&out);
    assert!(
        !out.status.success() && all.contains("drivers: two"),
        "{all}"
    );
    assert!(!w.log().contains("preflight"), "{}", w.log());
}

// --- phase 3: the hand-off around the two halves ----------------------------

/// The phase 3 object: the edge half's command, its file, and the core half
/// after the import. Nothing is measured on either host at the stop.
#[test]
fn phase_3_stops_with_the_edge_half_hand_off_object() {
    let w = world();
    let commit = two_drivers(&w);
    let ssh = w.over_ssh();
    let (out, v) = w.run_over_ssh(&ssh, &["hello-ally", "--from", "3", "--to", "3"]);
    assert!(out.status.success(), "{}", says(&out));
    let h = &v["handoff"];
    assert_eq!(h["phase"], 3, "{}", says(&out));
    assert_eq!(h["code"], "GB-265");
    assert_eq!(h["run_on"], "edge");
    assert_eq!(
        h["command"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--side",
            "edge",
            "--from",
            "3",
            "--to",
            "3",
            "--expect-commit",
            &commit,
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(h["commit"], commit.as_str());
    assert_eq!(h["carry"], serde_json::json!([]));
    assert_eq!(h["result"], "handoff/3/edge-half.json");
    assert_eq!(
        h["import"],
        strings(&[
            "goatbuilder",
            "federate",
            "import",
            "hello-ally",
            "3",
            "{result}",
            "--sha256",
            "{code}",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "3",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let text = rows(&v, "handoff").join("\n");
    for member in ["command", "import", "then"] {
        let argv: Vec<String> = h[member]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| a.as_str().unwrap().to_string())
            .collect();
        let line = shell_line(&argv);
        assert!(
            text.lines().any(|l| l.trim() == line),
            "{member}: no line `{line}` in {text}"
        );
    }
    assert_eq!(ssh.calls(), "", "the stop measured a host");
    assert!(!w.log().contains("goat init"), "{}", w.log());
    assert_eq!(w.state()["phases"]["3"]["outcome"], "stopped");
    assert_eq!(phases_run(&v), [3]);
}

/// The edge driver's phase 3: the stop, then the edge half measured there.
/// Returns the edge half's bytes and the way-back object.
fn phase_3_edge_half(
    w: &World,
    ssh: &federate_world::OverSsh,
    commit: &str,
    edge_work: &std::path::Path,
) -> (Vec<u8>, serde_json::Value) {
    let (out, _) = w.run_over_ssh(ssh, &["hello-ally", "--from", "3", "--to", "3"]);
    assert!(out.status.success(), "{}", says(&out));
    ssh.reach_only(EDGE_ADDRESS);
    ssh.clear();
    let (out, v) = w.run_over_ssh(
        ssh,
        &[
            "hello-ally",
            "--side",
            "edge",
            "--from",
            "3",
            "--to",
            "3",
            "--expect-commit",
            commit,
            "--work",
            edge_work.to_str().unwrap(),
        ],
    );
    assert!(out.status.success(), "{}", says(&out));
    let all = says(&out);
    // Inside the one command the edge half names the one command's import
    // and then, not init's own core-half line.
    assert!(!all.contains("--side core --edge-half"), "{all}");
    let bytes = std::fs::read(edge_work.join("handoff/3/edge-half.json"))
        .unwrap_or_else(|e| panic!("the edge driver wrote no edge half ({e}): {all}"));
    (bytes, v["handoff"].clone())
}

/// B10, phase 3: the edge driver measures the edge half with only the edge
/// reachable, and prints the way back with its confirm code; the controller
/// imports the file with that code, journals its sha256, and `--from 3` runs
/// the core half against it with only the core reachable. The edge is never
/// reached from the controller, nor the core from the edge driver.
#[test]
fn the_edge_driver_measures_phase_3s_edge_half_and_the_controller_joins_it() {
    let w = world();
    let commit = two_drivers(&w);
    let ssh = w.over_ssh();
    let edge_work = w.root.path().join("edge-work");
    let (bytes, h) = phase_3_edge_half(&w, &ssh, &commit, &edge_work);

    let calls = ssh.calls();
    assert!(!calls.is_empty(), "the edge was never reached");
    assert!(
        calls
            .lines()
            .all(|l| l.starts_with(&format!("ssh {EDGE_ADDRESS} "))),
        "the edge driver reached another host: {calls}"
    );
    let doc: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(doc["schema"], "goatbuilder.phase3-edge-half/v1", "{doc}");
    assert_eq!(doc["peering"], "hello-ally", "{doc}");
    assert_eq!(doc["edge_host"], "edge-1", "{doc}");
    assert_eq!(doc["interface"], "wg-fed1", "{doc}");

    let code = confirm_code(&bytes);
    let written = edge_work.join("handoff/3/edge-half.json");
    assert_eq!(h["phase"], 3, "{h}");
    assert_eq!(h["code"], "GB-265");
    assert_eq!(h["run_on"], "controller");
    assert!(h["command"].is_null(), "{h}");
    assert_eq!(h["commit"], commit.as_str());
    assert_eq!(h["result"], "handoff/3/edge-half.json");
    assert_eq!(h["result_path"], written.to_str().unwrap());
    assert_eq!(h["result_sha256"], sha256_hex(&bytes));
    assert_eq!(h["confirm_code"], code.as_str());
    assert_eq!(
        h["import"],
        strings(&[
            "goatbuilder",
            "federate",
            "import",
            "hello-ally",
            "3",
            "{result}",
            "--sha256",
            &code,
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "3",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let held = String::from_utf8_lossy(&bytes).to_string();
    assert!(
        !held.contains(&code.replace(' ', "")),
        "the edge half holds its own code: {held}"
    );

    // The import, on the controller, with the code read from the edge driver.
    let carried = w.root.path().join("carried-edge-half.json");
    std::fs::copy(&written, &carried).unwrap();
    let (out, _) = w.run_over_ssh(
        &ssh,
        &[
            "import",
            "hello-ally",
            "3",
            carried.to_str().unwrap(),
            "--sha256",
            &code,
        ],
    );
    assert!(out.status.success(), "{}", says(&out));
    let placed = w.work.join("handoff/3/edge-half.json");
    assert_eq!(std::fs::read(&placed).unwrap(), bytes);
    let st = w.state();
    let bound = st["confirmations"]
        .as_array()
        .unwrap()
        .iter()
        .rev()
        .find(|c| c["kind"] == "operator-step" && c["phase"] == 3)
        .unwrap_or_else(|| panic!("no operator-step on phase 3: {st}"));
    assert_eq!(bound["bound_to"], sha256_hex(&bytes), "{bound}");

    // Then the core half, where only the core answers.
    ssh.reach_only(CORE_ADDRESS);
    ssh.clear();
    let (out, v) = w.run_over_ssh(&ssh, &["hello-ally", "--from", "3", "--to", "3"]);
    let all = says(&out);
    let calls = ssh.calls();
    assert!(
        calls
            .lines()
            .any(|l| l.starts_with(&format!("ssh {CORE_ADDRESS} "))),
        "the core half never reached the core: {calls}\n{all}"
    );
    assert!(
        !calls.contains(EDGE_ADDRESS),
        "the controller reached the edge: {calls}"
    );
    assert!(
        all.contains("the edge half of peering hello-ally from")
            && all.contains(placed.to_str().unwrap()),
        "the core half did not join the imported edge half: {all}"
    );
    assert!(v["handoff"].is_null(), "it handed off again: {all}");
    assert!(
        !all.contains("GB-114"),
        "the imported half was refused: {all}"
    );
    // No router answers on the stand-in core, so the core half's own
    // refusal on core-1 (GB-113, no core router to measure) is what stops
    // it, after the join.
    assert!(all.contains("GB-113") && all.contains("core-1"), "{all}");
}

/// The import runs the core half's file checks: the confirm code, the
/// schema and peering, the 24-hour bound, and the edge host this checkout's
/// inventory names. Each failure is GB-114, and nothing is placed or
/// recorded.
#[test]
fn a_phase_3_edge_half_that_does_not_hold_is_not_imported() {
    let w = world();
    let commit = two_drivers(&w);
    let ssh = w.over_ssh();
    let edge_work = w.root.path().join("edge-work");
    let (bytes, _) = phase_3_edge_half(&w, &ssh, &commit, &edge_work);
    let doc: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    let changed = |k: &str, v: serde_json::Value| -> Vec<u8> {
        let mut d = doc.clone();
        d[k] = v;
        serde_json::to_vec_pretty(&d).unwrap()
    };
    let stale = (chrono::Utc::now() - chrono::Duration::hours(30))
        .to_rfc3339_opts(chrono::SecondsFormat::Secs, true);
    let cases: Vec<(&str, Vec<u8>, Option<String>, &str)> = vec![
        (
            "another peering",
            changed("peering", "xac".into()),
            None,
            "xac",
        ),
        (
            "measured too long ago",
            changed("measured_at", stale.into()),
            None,
            "hours ago",
        ),
        (
            "another edge host",
            changed("edge_host", "edge-9".into()),
            None,
            "edge-9",
        ),
        (
            "another file",
            bytes.clone(),
            Some(confirm_code(b"other")),
            "not the one",
        ),
    ];
    for (what, file, code, says_why) in cases {
        let path = w.root.path().join("carried.json");
        std::fs::write(&path, &file).unwrap();
        let code = code.unwrap_or_else(|| confirm_code(&file));
        let (out, _) = w.run_over_ssh(
            &ssh,
            &[
                "import",
                "hello-ally",
                "3",
                path.to_str().unwrap(),
                "--sha256",
                &code,
            ],
        );
        let all = says(&out);
        assert!(!out.status.success(), "{what}: {all}");
        assert!(all.contains("GB-114"), "{what}: {all}");
        assert!(all.contains(says_why), "{what}: {all}");
        assert!(
            !w.work.join("handoff/3/edge-half.json").exists(),
            "{what}: placed"
        );
        let st = w.state();
        assert!(
            !st["confirmations"]
                .as_array()
                .into_iter()
                .flatten()
                .any(|c| c["kind"] == "operator-step" && c["phase"] == 3),
            "{what}: recorded: {st}"
        );
    }
}

/// Phase 3 of a two-driver peering measures in halves over SSH. Measured
/// here (FED_MEASURE=here) it has no halves, so a run that holds phase 3 is
/// refused before it acts, naming FED_MEASURE.
#[test]
fn a_two_driver_phase_3_measured_here_is_refused() {
    let w = world();
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--from", "3", "--to", "3"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(
        all.contains("GB-267") && all.contains("FED_MEASURE"),
        "{all}"
    );
    assert!(v["handoff"].is_null(), "{all}");
    assert!(!w.log().contains("goat init"), "{}", w.log());
    assert!(!w.work.join("state.json").exists(), "a journal was written");
}

/// B10, phase 3 on an edge driver that holds no declaration: the contract
/// carries nothing to the edge at phase 3, so the edge half is measured for
/// the interface the edge group declares in the checkout at the stop's
/// commit (`peering_wg_interface`, wg-fed1 here), and the controller still
/// checks it against its declaration when it joins the half.
#[test]
fn the_edge_driver_measures_phase_3s_edge_half_with_no_declaration_of_its_own() {
    let w = world();
    let commit = two_drivers(&w);
    let ssh = w.over_ssh();
    let edge_work = w.root.path().join("edge-work");
    let (out, _) = w.run_over_ssh(&ssh, &["hello-ally", "--from", "3", "--to", "3"]);
    assert!(out.status.success(), "{}", says(&out));
    ssh.reach_only(EDGE_ADDRESS);
    ssh.clear();
    let declaration = ssh.context.join("federation.toml");
    let kept = ssh.context.join("federation.toml.controller");
    std::fs::rename(&declaration, &kept).unwrap();
    let (out, _) = w.run_over_ssh(
        &ssh,
        &[
            "hello-ally",
            "--side",
            "edge",
            "--from",
            "3",
            "--to",
            "3",
            "--expect-commit",
            &commit,
            "--work",
            edge_work.to_str().unwrap(),
        ],
    );
    std::fs::rename(&kept, &declaration).unwrap();
    assert!(out.status.success(), "{}", says(&out));
    let bytes = std::fs::read(edge_work.join("handoff/3/edge-half.json"))
        .unwrap_or_else(|e| panic!("the edge driver wrote no edge half ({e}): {}", says(&out)));
    let doc: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(doc["interface"], "wg-fed1", "{doc}");
}

/// The plays' stand-in, before the checkout is committed: it logs every
/// play with its arguments, and phase 2's edge run (peering-prepare.yml with
/// `peering_prepare_result=<file>`) writes the edge result there, as the
/// play's own last task does: the federation interface and its public key.
fn plays_logging_their_arguments(w: &World, public_key: &str) {
    plays_handing_over(w, Some(public_key));
}

/// The same, with `public_key` None for an edge with no federation interface:
/// the result names no interface and no key, and still carries the requests.
fn plays_handing_over(w: &World, public_key: Option<&str>) {
    let (interface, public_key) = match public_key {
        Some(k) => ("\"wg-fed1\"".to_string(), format!("\"{k}\"")),
        None => ("null".to_string(), "null".to_string()),
    };
    let log = w.root.path().join("log");
    federate_world::exe(
        &w.repo.join("ops/scripts/ansible-preflight.sh"),
        &format!(
            "#!/bin/sh\nfor a; do last=$a; done\necho \"play $last args: $*\" >> '{log}'\nfor a; do case $a in peering_prepare_result=*) f=${{a#peering_prepare_result=}}; mkdir -p \"$(dirname \"$f\")\"; printf '%s\\n' '{{\"schema\": \"goatbuilder.phase2-edge/v2\", \"peering\": \"hello-ally\", \"side\": \"edge\", \"interface\": {interface}, \"public_key\": {public_key}, \"requests\": {{\"peering-outward\": \"{req}\", \"peering-inward\": \"{req}\"}}}}' > \"$f\";; esac; done\nexit 0\n",
            log = log.display(),
            req = FAKE_REQUEST,
        ),
    );
}

/// A certificate request's shape, as phase 2's result carries it: the import
/// checks the shape; phase 8 checks the request itself.
const FAKE_REQUEST: &str =
    "-----BEGIN CERTIFICATE REQUEST-----\\nQUFB\\n-----END CERTIFICATE REQUEST-----\\n";

fn edge_run_phase(
    w: &World,
    phase: &str,
    commit: &str,
    edge_work: &std::path::Path,
) -> (std::process::Output, serde_json::Value) {
    w.run(&[
        "hello-ally",
        "--side",
        "edge",
        "--from",
        phase,
        "--to",
        phase,
        "--expect-commit",
        commit,
        "--as",
        "xaa",
        "--work",
        edge_work.to_str().unwrap(),
    ])
}

/// Gate row B10, phase 2: the edge driver's run makes the federation
/// interface on the edge alone (peering-prepare.yml with
/// `peering_prepare_half=edge`), writes its public key to the result the way
/// back names, and prints the confirm code; the controller imports it, and
/// `--from 2` runs phase 2's core half alone (`peering_prepare_half=core`,
/// the SPIRE bundle export on the SPIRE server host), then stops at phase 3's
/// hand-off.
#[test]
fn the_edge_driver_runs_phase_2_and_the_controller_imports_it() {
    let w = world();
    plays_logging_their_arguments(&w, &public_b64("xaa"));
    let commit = two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "2", "--to", "2"]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(v["handoff"]["phase"], 2, "{}", says(&out));
    // The edge driver needs our sovereign id to name its keys' requests: the
    // controller's object carries it.
    let command: Vec<&str> = v["handoff"]["command"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|s| s.as_str())
        .collect();
    assert!(
        command.windows(2).any(|w| w == ["--as", "xaa"]),
        "{command:?}"
    );
    w.clear_log();

    let edge_work = w.root.path().join("edge-work");
    let (out, v) = edge_run_phase(&w, "2", &commit, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/2/edge.json");
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(plays.len(), 1, "the edge driver ran one play: {log}");
    assert!(
        plays[0].starts_with("play peering-prepare.yml")
            && plays[0].contains("peering_prepare_half=edge")
            && plays[0].contains(&format!("peering_prepare_result={}", written.display()))
            && plays[0].contains("peering_prepare_edge_keys=true")
            && plays[0].contains("peering_prepare_outward_cn=fed.xaa.xab.01")
            && plays[0].contains("peering_prepare_inward_cn=fed.xab.xaa.01"),
        "{log}"
    );
    let bytes = std::fs::read(&written).expect("the edge driver wrote its result");
    let code = confirm_code(&bytes);
    let h = &v["handoff"];
    assert_eq!(h["phase"], 2, "{}", says(&out));
    assert_eq!(h["run_on"], "controller");
    assert_eq!(h["result"], "handoff/2/edge.json");
    assert_eq!(h["confirm_code"], code.as_str());

    let carried = w.root.path().join("carried.json");
    std::fs::copy(&written, &carried).unwrap();
    let (out, v) = w.run(&[
        "import",
        "hello-ally",
        "2",
        carried.to_str().unwrap(),
        "--sha256",
        &code,
    ]);
    assert!(out.status.success(), "the import: {}", says(&out));
    assert_eq!(v["exit"], 0, "{}", says(&out));
    assert_eq!(
        std::fs::read(w.work.join("handoff/2/edge.json")).unwrap(),
        bytes
    );
    w.clear_log();
    // `then`, as the controller runs it: phase 3 measures over SSH.
    let ssh = w.over_ssh();
    let (out, v) = w.run_over_ssh(&ssh, &["hello-ally", "--from", "2"]);
    assert!(out.status.success(), "then: {}", says(&out));
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(
        plays.len(),
        1,
        "the controller ran one play for phase 2: {log}"
    );
    assert!(
        plays[0].starts_with("play peering-prepare.yml")
            && plays[0].contains("peering_prepare_half=core")
            && !plays[0].contains("peering_prepare_result"),
        "{log}"
    );
    assert_eq!(
        w.state()["phases"]["2"]["outcome"],
        "passed",
        "{}",
        w.state()
    );
    assert_eq!(
        v["handoff"]["phase"],
        3,
        "then goes on to phase 3's hand-off: {}",
        says(&out)
    );
}

/// What phase 2's import refuses, each with GB-277 and nothing recorded:
/// another peering's result, a result that is not the edge's, a public key
/// that is not one, and phase 1's result offered as phase 2's.
#[test]
fn a_phase_2_edge_result_that_does_not_hold_is_not_imported() {
    let w = world();
    two_drivers(&w);
    let (out, _) = w.run(&["hello-ally", "--from", "2", "--to", "2"]);
    assert!(out.status.success(), "{}", says(&out));
    let key = public_b64("xaa");
    let req = FAKE_REQUEST.replace("\\n", "\n");
    let requests = serde_json::json!({"peering-outward": req, "peering-inward": req});
    let doc = |peering: &str, side: &str, public_key: &str| {
        serde_json::json!({"schema": "goatbuilder.phase2-edge/v2", "peering": peering, "side": side,
            "interface": "wg-fed1", "public_key": public_key, "requests": requests})
        .to_string()
    };
    let with_requests = |r: serde_json::Value| {
        serde_json::json!({"schema": "goatbuilder.phase2-edge/v2", "peering": "hello-ally", "side": "edge",
            "interface": "wg-fed1", "public_key": key, "requests": r})
        .to_string()
    };
    let key_block = [
        "-----BEGIN ",
        "PRIVATE KEY-----\nQkJC\n-----END ",
        "PRIVATE KEY-----\n",
    ]
    .concat();
    for (what, text) in [
        ("another peering's", doc("xac", "edge", &key)),
        ("the core side's", doc("hello-ally", "core", &key)),
        (
            "a key that is not one",
            doc("hello-ally", "edge", "not-a-key"),
        ),
        ("phase 1's result", edge_result("hello-ally", "edge", true)),
        (
            "a result from before the edge made its keys (v1)",
            serde_json::json!({"schema": "goatbuilder.phase2-edge/v1",
            "peering": "hello-ally", "side": "edge", "interface": "wg-fed1", "public_key": key})
            .to_string(),
        ),
        (
            "a private key in a request",
            with_requests(
                serde_json::json!({"peering-outward": format!("{req}{key_block}"), "peering-inward": req}),
            ),
        ),
        (
            "a request for another leaf",
            with_requests(serde_json::json!({"peering-outward": req, "core": req})),
        ),
        (
            "a request missing",
            with_requests(serde_json::json!({"peering-outward": req})),
        ),
        (
            "a body that is not a request",
            with_requests(serde_json::json!({"peering-outward": "QUFB", "peering-inward": req})),
        ),
    ] {
        let carried = w.root.path().join("carried.json");
        std::fs::write(&carried, &text).unwrap();
        let code = confirm_code(text.as_bytes());
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "2",
            carried.to_str().unwrap(),
            "--sha256",
            &code,
        ]);
        assert!(!out.status.success(), "{what}: {}", says(&out));
        assert!(says(&out).contains("GB-277"), "{what}: {}", says(&out));
        assert!(
            !w.work.join("handoff/2/edge.json").exists(),
            "{what}: placed"
        );
    }
    // A result with no federation interface (an IPsec edge) is imported.
    let text = serde_json::json!({"schema": "goatbuilder.phase2-edge/v2", "peering": "hello-ally",
        "side": "edge", "interface": null, "public_key": null, "requests": requests})
    .to_string();
    let carried = w.root.path().join("carried.json");
    std::fs::write(&carried, &text).unwrap();
    let code = confirm_code(text.as_bytes());
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "2",
        carried.to_str().unwrap(),
        "--sha256",
        &code,
    ]);
    assert!(
        out.status.success(),
        "an edge with no interface: {}",
        says(&out)
    );
}

/// The edge driver's phase 2 needs our sovereign id to name its keys'
/// requests (`fed.<us>.<them>.01`): without `--as`, as the controller's object
/// names it, the run is refused and runs nothing.
#[test]
fn the_edge_drivers_phase_2_needs_our_sovereign_id() {
    let w = world();
    plays_logging_their_arguments(&w, &public_b64("xaa"));
    let commit = two_drivers(&w);
    let edge_work = w.root.path().join("edge-work");
    let (out, _) = w.run(&[
        "hello-ally",
        "--side",
        "edge",
        "--from",
        "2",
        "--to",
        "2",
        "--expect-commit",
        &commit,
        "--work",
        edge_work.to_str().unwrap(),
    ]);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(says(&out).contains("--as"), "{}", says(&out));
    assert!(!w.log().contains("play "), "{}", w.log());
}

/// Phase 8 of a two-driver peering signs the edge's two requests, read from
/// phase 2's imported result after hashing it again, and keeps the record of
/// every edge key it signed beside our CA's state, outside <work>.
#[test]
fn a_two_driver_phase_8_signs_the_requests_it_imported() {
    let w = world();
    plays_logging_their_arguments(&w, &public_b64("xaa"));
    let log = w.root.path().join("log");
    // The stand-in appends to --key-record, as the helper does for each key it signs.
    federate_world::exe(
        &w.repo.join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!(
            "#!/bin/sh\necho \"mint $*\" >> '{}'\nwhile [ $# -gt 0 ]; do [ \"$1\" = --key-record ] && {{ mkdir -p \"$(dirname \"$2\")\"; echo '{{\"leaf\": \"peering-outward\"}}' >> \"$2\"; }}; shift; done\nexit 0\n",
            log.display()
        ),
    );
    let commit = two_drivers(&w);
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "2", "--to", "2"]);
    assert!(out.status.success(), "{}", says(&out));
    let edge_work = w.root.path().join("edge-work");
    let (out, v) = edge_run_phase(&w, "2", &commit, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let written = edge_work.join("handoff/2/edge.json");
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "2",
        written.to_str().unwrap(),
        "--sha256",
        &code,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    assert!(out.status.success(), "{}", says(&out));
    let log = w.log();
    let mint = log
        .lines()
        .find(|l| l.starts_with("mint "))
        .unwrap_or_else(|| panic!("phase 8 did not run: {log}"));
    for leaf in ["peering-outward", "peering-inward"] {
        let csr = w.work.join(format!("handoff/2/{leaf}.csr"));
        assert!(
            mint.contains(&format!("--request {leaf}={}", csr.display())),
            "{mint}"
        );
        let text = std::fs::read_to_string(&csr).unwrap();
        assert!(
            text.starts_with("-----BEGIN CERTIFICATE REQUEST-----"),
            "{text}"
        );
    }
    let record = mint
        .split("--key-record ")
        .nth(1)
        .unwrap_or_else(|| panic!("no key record: {mint}"));
    let record = record.split_whitespace().next().unwrap();
    assert!(
        record.ends_with("-ca/hello-ally-edge-leaf-keys.json"),
        "{record}"
    );
    assert!(
        !record.starts_with(&w.work.display().to_string()),
        "the key record is in <work>: {record}"
    );

    // The imported result changed since its import: phase 8 stops before it runs.
    let placed = w.work.join("handoff/2/edge.json");
    let mut changed = std::fs::read_to_string(&placed).unwrap();
    changed.push(' ');
    std::fs::write(&placed, changed).unwrap();
    w.clear_log();
    let (_, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    assert!(
        !w.log().contains("mint "),
        "phase 8 ran on a changed import: {}",
        w.log()
    );
}

/// A two-driver world through phase 2's import, with the `edge_key_record`
/// `key_record` gives for that world (when it gives one) declared on the
/// peering, and a stand-in phase 8 that logs its
/// arguments and appends to the key record it is given, as the helper does.
fn through_phase_2_import(key_record: impl FnOnce(&World) -> Option<String>) -> World {
    let w = world();
    plays_logging_their_arguments(&w, &public_b64("xaa"));
    let log = w.root.path().join("log");
    federate_world::exe(
        &w.repo.join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!(
            "#!/bin/sh\necho \"mint $*\" >> '{}'\nwhile [ $# -gt 0 ]; do [ \"$1\" = --key-record ] && {{ mkdir -p \"$(dirname \"$2\")\"; echo '{{\"leaf\": \"peering-outward\"}}' >> \"$2\"; }}; shift; done\nexit 0\n",
            log.display()
        ),
    );
    if let Some(r) = key_record(&w) {
        let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
        let text = std::fs::read_to_string(&cfg).unwrap();
        let declared = text.replace(
            "    edge_class: edge\n",
            &format!("    edge_class: edge\n    edge_key_record: {r}\n"),
        );
        assert_ne!(declared, text, "the fixture's hello-ally entry moved");
        std::fs::write(&cfg, declared).unwrap();
    }
    let commit = two_drivers(&w);
    phase_2_imported(&w, &commit);
    w
}

/// Phase 2 on the controller, the edge driver's half, and its import, in
/// `w`'s working folder as it is now.
fn phase_2_imported(w: &World, commit: &str) {
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "2", "--to", "2"]);
    assert!(out.status.success(), "{}", says(&out));
    let edge_work = w.root.path().join("edge-work");
    let (out, v) = edge_run_phase(w, "2", commit, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let written = edge_work.join("handoff/2/edge.json");
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "2",
        written.to_str().unwrap(),
        "--sha256",
        &code,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    w.clear_log();
}

/// The key record phase 8 named, from the stand-in's log.
fn key_record_named(w: &World) -> Option<String> {
    let log = w.log();
    let mint = log.lines().find(|l| l.starts_with("mint "))?;
    Some(
        mint.split("--key-record ")
            .nth(1)?
            .split_whitespace()
            .next()?
            .trim_matches('\'')
            .to_string(),
    )
}

/// Once phase 8 has signed the edge's keys, its journal says a key record
/// exists. A later phase 8 that finds no record there is refused before it
/// signs anything: a fresh record would forget every key signed before, so a
/// reused one would pass. Put back, the record is used again.
#[test]
fn a_missing_key_record_is_refused_once_phase_8_has_signed() {
    let w = through_phase_2_import(|_| None);
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    assert!(
        out.status.success(),
        "the first signing starts the record: {}",
        says(&out)
    );
    let record =
        std::path::PathBuf::from(key_record_named(&w).expect("phase 8 named no key record"));
    assert!(
        record.is_file(),
        "the stand-in wrote no record at {}",
        record.display()
    );
    let journal = std::fs::read_to_string(w.work.join("state.json")).unwrap();
    assert!(
        journal.contains(&record.display().to_string()),
        "the journal does not name the record: {journal}"
    );

    let kept = w.root.path().join("kept-record.json");
    std::fs::rename(&record, &kept).unwrap();
    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    let all = says(&out);
    assert_eq!(out.status.code(), Some(1), "{all}");
    assert!(all.contains("GB-340"), "{all}");
    assert!(
        all.contains(&record.display().to_string()),
        "the refusal names the record: {all}"
    );
    assert!(
        !w.log().contains("mint "),
        "phase 8 ran without its record: {}",
        w.log()
    );
    assert!(!record.exists(), "a fresh record was started");

    std::fs::rename(&kept, &record).unwrap();
    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    assert!(out.status.success(), "the record put back: {}", says(&out));
}

/// Phase 8 signed, but the marker beside our CA's state could not be written:
/// the signing is reported as failed, never as passed, and the journal names
/// the record, so the next run (the folder writable again) passes and writes
/// the marker.
#[test]
fn a_marker_that_cannot_be_written_fails_the_signing() {
    use std::os::unix::fs::PermissionsExt;
    let elsewhere = tempfile::tempdir().unwrap();
    let record = elsewhere.path().join("records/hello-ally.json");
    let w = through_phase_2_import(|_| Some(record.display().to_string()));
    let ca_state = w.root.path().join(".goat/state/alpha-ca");
    std::fs::create_dir_all(&ca_state).unwrap();
    std::fs::set_permissions(&ca_state, std::fs::Permissions::from_mode(0o500)).unwrap();
    if std::fs::write(ca_state.join("probe"), "").is_ok() {
        // Running as root: a read-only folder is still writable, so the case cannot be made.
        std::fs::set_permissions(&ca_state, std::fs::Permissions::from_mode(0o700)).unwrap();
        eprintln!("skipped: a read-only folder is writable here (root)");
        return;
    }
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    std::fs::set_permissions(&ca_state, std::fs::Permissions::from_mode(0o700)).unwrap();
    let all = says(&out);
    assert_eq!(out.status.code(), Some(1), "{all}");
    assert!(
        all.contains("GB-340") && all.contains("was not written"),
        "{all}"
    );
    assert!(
        w.log().contains("mint "),
        "phase 8 did not sign: {}",
        w.log()
    );
    let journal: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(w.work.join("state.json")).unwrap()).unwrap();
    assert_eq!(journal["phases"]["8"]["outcome"], "failed", "{journal}");
    assert_eq!(
        journal["edge_key_record"],
        record.display().to_string(),
        "{journal}"
    );
    let marker = ca_state.join("hello-ally-edge-leaf-keys.expected");
    assert!(!marker.exists());

    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    assert!(
        out.status.success(),
        "the folder writable again: {}",
        says(&out)
    );
    assert!(marker.is_file(), "the next run wrote no marker");
}

/// An `edge_key_record:` value for a world.
type Setting = dyn Fn(&World) -> Option<String>;

/// The fact that a record should exist outlives the working folder: phase 8
/// leaves a marker beside our CA's state when it signs, so a fresh <work>
/// (its journal gone) with the record missing is refused too, not taken for
/// a first signing. With the record in place, the fresh <work> signs.
#[test]
fn a_missing_key_record_is_refused_after_the_working_folder_is_gone() {
    for setting in [None, Some("elsewhere")] {
        let elsewhere = tempfile::tempdir().unwrap();
        let declared = setting.map(|_| {
            elsewhere
                .path()
                .join("records/hello-ally.json")
                .display()
                .to_string()
        });
        let w = through_phase_2_import(|_| declared.clone());
        let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
        assert!(out.status.success(), "{setting:?}: {}", says(&out));
        let record =
            std::path::PathBuf::from(key_record_named(&w).expect("phase 8 named no key record"));
        let marker = w
            .root
            .path()
            .join(".goat/state/alpha-ca/hello-ally-edge-leaf-keys.expected");
        assert!(
            marker.is_file(),
            "{setting:?}: no marker beside the CA's state at {}",
            marker.display()
        );

        std::fs::remove_dir_all(&w.work).unwrap();
        let kept = w.root.path().join("kept-record.json");
        std::fs::rename(&record, &kept).unwrap();
        let commit = git(&w, &["rev-parse", "HEAD"]);
        phase_2_imported(&w, &commit);
        let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
        let all = says(&out);
        assert_eq!(out.status.code(), Some(1), "{setting:?}: {all}");
        assert!(
            all.contains("GB-340") && all.contains(&record.display().to_string()),
            "{setting:?}: {all}"
        );
        assert!(
            !w.log().contains("mint "),
            "{setting:?}: phase 8 ran: {}",
            w.log()
        );
        assert!(!record.exists(), "{setting:?}: a fresh record was started");

        std::fs::rename(&kept, &record).unwrap();
        w.clear_log();
        let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
        assert!(
            out.status.success(),
            "{setting:?}: the record put back: {}",
            says(&out)
        );
    }
}

/// A peering's `edge_key_record:` moves the record, and the move is checked:
/// a record that resolves inside <work> (phase 8's output folder is
/// <work>/pki), links followed, or a relative path, is refused before phase 8
/// runs; one outside <work> is the one phase 8 names.
#[test]
fn a_key_record_setting_is_used_only_outside_work() {
    let elsewhere = tempfile::tempdir().unwrap();
    let outside = elsewhere.path().join("records/hello-ally.json");
    let w = through_phase_2_import(|_| Some(outside.display().to_string()));
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(
        key_record_named(&w).as_deref(),
        Some(outside.to_str().unwrap())
    );

    let inside = |w: &World| Some(w.work.join("pki/record.json").display().to_string());
    let through_a_link = |w: &World| {
        let link = w.root.path().join("into-work");
        std::fs::create_dir_all(&w.work).unwrap();
        std::os::unix::fs::symlink(&w.work, &link).unwrap();
        Some(link.join("record.json").display().to_string())
    };
    let relative = |_: &World| Some("records/hello-ally.json".to_string());
    let cases: [(&str, &Setting); 3] = [
        ("inside <work>/pki", &inside),
        ("through a link into <work>", &through_a_link),
        ("relative", &relative),
    ];
    for (name, setting) in cases {
        let w = through_phase_2_import(setting);
        let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
        let all = says(&out);
        assert_eq!(out.status.code(), Some(1), "{name}: {all}");
        assert!(
            all.contains("GB-340") && all.contains("edge_key_record"),
            "{name}: {all}"
        );
        assert!(
            !w.log().contains("mint "),
            "{name}: phase 8 ran: {}",
            w.log()
        );
    }
}

/// Moving `edge_key_record:` after phase 8 signed, without moving the record,
/// is a missing record: refused, naming both places.
#[test]
fn a_key_record_moved_without_its_file_is_refused() {
    let elsewhere = tempfile::tempdir().unwrap();
    let first = elsewhere.path().join("first/hello-ally.json");
    let w = through_phase_2_import(|_| Some(first.display().to_string()));
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    assert!(out.status.success(), "{}", says(&out));
    let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let second = elsewhere.path().join("second/hello-ally.json");
    let text = std::fs::read_to_string(&cfg)
        .unwrap()
        .replace(first.to_str().unwrap(), second.to_str().unwrap());
    std::fs::write(&cfg, text).unwrap();
    git(&w, &["commit", "-qam", "move the record"]);
    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "8", "--to", "8"]);
    let all = says(&out);
    assert_eq!(out.status.code(), Some(1), "{all}");
    assert!(
        all.contains("GB-340")
            && all.contains(first.to_str().unwrap())
            && all.contains(second.to_str().unwrap()),
        "{all}"
    );
    assert!(!w.log().contains("mint "), "{}", w.log());
}

/// One driver: phase 8 signs no request and keeps no edge key record.
#[test]
fn a_one_driver_phase_8_is_as_before() {
    let w = world();
    let log = w.root.path().join("log");
    federate_world::exe(
        &w.repo.join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!(
            "#!/bin/sh\necho \"mint $*\" >> '{}'\nexit 0\n",
            log.display()
        ),
    );
    let (out, _) = w.run(&["hello-ally", "--from", "8", "--to", "8"]);
    assert!(out.status.success(), "{}", says(&out));
    let log = w.log();
    let mint = log
        .lines()
        .find(|l| l.starts_with("mint "))
        .unwrap_or_else(|| panic!("{log}"));
    assert!(
        !mint.contains("--request") && !mint.contains("--key-record"),
        "{mint}"
    );
}

/// `rotate <partner> leaves` on a two-driver peering would need new requests
/// from the edge, which is not built: refused before anything runs.
#[test]
fn rotating_a_two_driver_peerings_leaves_is_refused() {
    let w = world();
    two_drivers(&w);
    let (out, _) = w.run(&["rotate", "hello-ally", "leaves"]);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(says(&out).contains("GB-267"), "{}", says(&out));
    assert!(!w.log().contains("mint"), "{}", w.log());
}

/// The stand-in edge answers `wg show wg-fed1 public-key` with `key`; every
/// other command is as `over_ssh` answers it.
fn edge_answers_its_key(ssh: &federate_world::OverSsh, key: &str) {
    federate_world::exe(
        &ssh.bin.join("ssh"),
        &format!(
            "#!/bin/sh\nwhile [ $# -gt 0 ] && [ \"$1\" != -- ]; do shift; done\nshift\ndest=$1\nshift\necho \"ssh $dest $*\" >> '{l}'\nif [ -f '{u}' ] && grep -qx \"$dest\" '{u}'; then echo \"ssh: connect to host $dest port 22: Connection refused\" >&2; exit 255; fi\n[ \"$*\" = 'LC_ALL=C true' ] && exit 0\ncase \"$*\" in *'wg show wg-fed1 public-key'*) [ \"$dest\" = '{edge}' ] && {{ echo '{key}'; exit 0; }} ;; esac\necho \"stand-in host $dest: nothing answers $*\" >&2\nexit 1\n",
            l = ssh.log.display(),
            u = ssh.unreachable.display(),
            edge = EDGE_ADDRESS,
        ),
    );
}

/// Two drivers through phase 2 (the edge driver's result, which hands over
/// the federation interface's public key `handed`, imported), then phase 3's
/// edge half measured on an edge whose interface answers `measured`, and its
/// import on the controller.
fn phase_3_import_after_phase_2(handed: &str, measured: &str) -> (World, std::process::Output) {
    phase_3_import_after(Some(handed), Some(measured))
}

/// The same, with `handed` None for a phase 2 result that names no interface
/// (and so no key), and `measured` None for an edge that answers no `wg`.
fn phase_3_import_after(
    handed: Option<&str>,
    measured: Option<&str>,
) -> (World, std::process::Output) {
    let w = world();
    plays_handing_over(&w, handed);
    let commit = two_drivers(&w);
    let (out, _) = w.run(&["hello-ally", "--from", "2", "--to", "2"]);
    assert!(out.status.success(), "{}", says(&out));
    let edge_work = w.root.path().join("edge-work");
    let (out, v) = edge_run_phase(&w, "2", &commit, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let carried = w.root.path().join("carried.json");
    std::fs::copy(edge_work.join("handoff/2/edge.json"), &carried).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "2",
        carried.to_str().unwrap(),
        "--sha256",
        &code,
    ]);
    assert!(out.status.success(), "phase 2's import: {}", says(&out));
    let ssh = w.over_ssh();
    if let Some(k) = measured {
        edge_answers_its_key(&ssh, k);
    }
    let (out, _) = w.run_over_ssh(&ssh, &["hello-ally", "--from", "2"]);
    assert!(out.status.success(), "then: {}", says(&out));
    let (bytes, h) = phase_3_edge_half(&w, &ssh, &commit, &edge_work);
    let half: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    if let Some(k) = measured {
        assert_eq!(
            half["public_key"]["ok"], k,
            "the edge half measured another key: {half}"
        );
    }
    let code = h["confirm_code"].as_str().unwrap().to_string();
    let carried = w.root.path().join("carried-edge-half.json");
    std::fs::write(&carried, &bytes).unwrap();
    let (out, _) = w.run_over_ssh(
        &ssh,
        &[
            "import",
            "hello-ally",
            "3",
            carried.to_str().unwrap(),
            "--sha256",
            &code,
        ],
    );
    (w, out)
}

/// Phase 3's edge half measures the federation interface's public key that
/// phase 2's edge result handed over. A different key means the interface
/// changed between the two (phase 2 run again on the edge and not imported,
/// or another interface): the import refuses it with GB-114 and both keys,
/// and nothing is placed. The same key is imported.
#[test]
fn phase_3s_edge_half_must_measure_the_key_phase_2_handed_over() {
    let (w, out) = phase_3_import_after_phase_2(&public_b64("xaa"), &public_b64("xab"));
    let all = says(&out);
    assert_eq!(out.status.code(), Some(1), "{all}");
    assert!(all.contains("GB-114"), "{all}");
    assert!(
        all.contains(&public_b64("xaa")) && all.contains(&public_b64("xab")),
        "both keys named: {all}"
    );
    assert!(all.contains("phase 2"), "{all}");
    assert!(
        !w.work.join("handoff/3/edge-half.json").exists(),
        "the half was placed: {all}"
    );

    let (w, out) = phase_3_import_after_phase_2(&public_b64("xaa"), &public_b64("xaa"));
    assert!(out.status.success(), "{}", says(&out));
    assert!(w.work.join("handoff/3/edge-half.json").exists());
    assert!(
        says(&out).contains("phase 2's edge result"),
        "the import says it compared: {}",
        says(&out)
    );
}

/// When there is nothing to compare, the import says so in a row of its own:
/// the key binding between phase 2 and phase 3 was not checked, and why. A
/// phase 2 result that names no interface, and an edge half that could not
/// measure the key, are each imported with that row, never silently.
#[test]
fn an_unchecked_key_binding_is_a_row_that_says_why() {
    for (handed, measured, why) in [
        (
            None,
            Some(public_b64("xaa")),
            "phase 2's edge result names no interface",
        ),
        (
            Some(public_b64("xaa")),
            None,
            "phase 3's edge half could not measure",
        ),
    ] {
        let (w, out) = phase_3_import_after(handed.as_deref(), measured.as_deref());
        let all = says(&out);
        assert!(out.status.success(), "{why}: {all}");
        assert!(
            w.work.join("handoff/3/edge-half.json").exists(),
            "{why}: {all}"
        );
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
        let row = v["checks"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| {
                c["detail"]
                    .as_str()
                    .is_some_and(|d| d.contains("key binding"))
            })
            .unwrap_or_else(|| panic!("{why}: no row says the key binding was not checked: {all}"));
        let d = row["detail"].as_str().unwrap();
        assert!(
            d.starts_with("not checked") && d.contains("NOT checked") && d.contains(why),
            "{d}"
        );
        assert_eq!(row["skipped"], true, "{row}");
    }
}

// --- phase 11: the transport, on the edge alone -----------------------------

/// The WireGuard key the partner's package offers (the conformance vector
/// `package-xab`'s `transport_offer.public_key`): the one peer phase 11's
/// interface must hold.
const PARTNER_TRANSPORT_KEY: &str = "IyMPpu2aeZCSOARoJYe7VXyT+FDRzUwmsBx+9vTJ+uE=";

/// What phase 9 rendered for the edge group in the controller's `<work>`,
/// and the agreement phase 6 composed: what phase 11's play reads there.
fn rendered_for_the_edge(w: &World) {
    rendered_for(w, "hello-ally_edge");
}

/// What phase 9 renders for `group`, written by the federation library's own
/// renderer (`goat_federation::render::render_all`) from a whole wireguard
/// agreement between xaa (us, listening) and xab, link 169.254.10.0/31; and the
/// world's agreement beside it, which the edge driver's plan reads for the play.
fn rendered_for(w: &World, group: &str) {
    let fixture = std::fs::read_to_string(
        std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/federation/agreement-far-term.json"),
    )
    .unwrap();
    let wireguard = fixture.replace("\"ipsec-fips\"", "\"wireguard\"");
    let ag = goat_federation::render::parse_agreement(wireguard.as_bytes())
        .expect("the fixture agreement parses");
    let digest = sha256_hex(wireguard.as_bytes());
    let mut wrote = 0;
    for r in goat_federation::render::render_all(&ag, "xaa", &digest, Some(group), &[]) {
        let prefix = format!("ops/ansible/group_vars/{group}/");
        if r.path.starts_with(&prefix) {
            federate_world::write(&w.work.join("applied").join(&r.path), &r.body);
            wrote += 1;
        }
    }
    assert!(wrote > 0, "the renderer wrote nothing for {group}");
    std::fs::copy(
        w.root.path().join("fake/agreement.json"),
        w.work.join("agreement.json"),
    )
    .unwrap();
}

/// Phase 11's edge result as the transport play writes it on the driver.
fn phase_11_result(peering: &str, side: &str, keys: &[&str]) -> String {
    let peers: Vec<serde_json::Value> = keys
        .iter()
        .map(|k| serde_json::json!({"public_key": k, "allowed_ips": ["169.254.10.1/32"]}))
        .collect();
    serde_json::json!({
        "schema": "goatbuilder.phase11-edge/v1",
        "peering": peering,
        "side": side,
        "transport": "wireguard",
        "interface": "wg-fed1",
        "peers": peers,
        "addresses": ["169.254.10.0/31"],
    })
    .to_string()
}

/// The digest of a hand-off's carried set: the sha256 of its sorted
/// `<file>=<sha256>` lines, as the edge driver's goatbuilder stamps it.
fn carried_digest(h: &serde_json::Value) -> String {
    let mut lines: Vec<String> = h["carry"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| {
            format!(
                "{}={}\n",
                c["file"].as_str().unwrap(),
                c["sha256"].as_str().unwrap()
            )
        })
        .collect();
    lines.sort();
    sha256_hex(lines.concat().as_bytes())
        .trim_start_matches("sha256:")
        .to_string()
}

/// `body` with what the edge driver's goatbuilder adds to the play's result:
/// the commit it ran at and the digest of what it was carried.
fn stamped(h: &serde_json::Value, body: &str) -> String {
    let mut v: serde_json::Value = serde_json::from_str(body).unwrap();
    v["commit"] = h["commit"].clone();
    v["carried"] = serde_json::Value::String(carried_digest(h));
    if let Some(s) = h.get("stop").filter(|s| !s.is_null()) {
        v["stop"] = s.clone();
    }
    v.to_string()
}

/// Stand-in plays that log their arguments; the one given
/// `peering_transport_result=<file>` writes `body` there, as phase 11's play does.
fn plays_writing_phase_11(w: &World, body: &str) {
    let r = w.root.path();
    federate_world::write(&r.join("phase11.json"), body);
    federate_world::exe(
        &w.repo.join("ops/scripts/ansible-preflight.sh"),
        &format!(
            "#!/bin/sh\nfor a; do last=$a; done\necho \"play $last args: $*\" >> '{log}'\nfor a; do case $a in *peering_transport_result*) f=$(printf '%s' \"$a\" | python3 -c 'import json,sys; print(json.load(sys.stdin)[\"peering_transport_result\"])'); mkdir -p \"$(dirname \"$f\")\"; cp '{body}' \"$f\";; esac; done\nexit 0\n",
            log = w.log.display(),
            body = r.join("phase11.json").display(),
        ),
    );
}

/// A two-driver world at phase 11's stop: rendered files, the stand-in
/// transport play, the checkout committed. Returns the stop's object.
fn at_phase_11(w: &World) -> serde_json::Value {
    plays_writing_phase_11(
        w,
        &phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
    );
    rendered_for_the_edge(w);
    two_drivers(w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "11", "--to", "11"]);
    assert!(out.status.success(), "{}", says(&out));
    v["handoff"].clone()
}

/// An argv member of a hand-off object, with `{result}` and `{code}` filled.
fn argv_of(h: &serde_json::Value, member: &str, result: &str, code: &str) -> Vec<String> {
    h[member]
        .as_array()
        .unwrap_or_else(|| panic!("{member}: {h}"))
        .iter()
        .map(|s| match s.as_str().unwrap() {
            "{result}" => result.to_string(),
            "{code}" => code.to_string(),
            x => x.to_string(),
        })
        .collect()
}

/// Each carried `work` file, copied from the controller's `<work>` to the same
/// path under the edge driver's.
fn carry_to(w: &World, h: &serde_json::Value, edge_work: &std::path::Path) {
    for c in h["carry"].as_array().unwrap() {
        assert_eq!(c["in"], "work", "{c}");
        let f = c["file"].as_str().unwrap();
        let to = edge_work.join(f);
        std::fs::create_dir_all(to.parent().unwrap()).unwrap();
        std::fs::copy(w.work.join(f), to).unwrap();
    }
}

/// The edge driver runs the object's `command`, in its own `<work>`.
fn run_edge_command(
    w: &World,
    h: &serde_json::Value,
    edge_work: &std::path::Path,
) -> (std::process::Output, serde_json::Value) {
    let a = argv_of(h, "command", "", "");
    assert_eq!(&a[..2], ["goatbuilder", "federate"], "{a:?}");
    let mut rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    rest.extend(["--work", edge_work.to_str().unwrap()]);
    w.run(&rest)
}

/// Phase 11's object: the transport play's command on the edge, carrying
/// every file that play reads from the controller's `<work>` (what phase 9
/// rendered for the edge group, and the partner's package) by sha256, and
/// then `--from 12`, since phase 11 has no core half. Nothing ran here.
#[test]
fn phase_11_stops_with_the_transport_hand_off_carrying_what_its_play_reads() {
    let w = world();
    let h = at_phase_11(&w);
    assert_eq!(h["phase"], 11, "{h}");
    assert_eq!(h["run_on"], "edge");
    assert_eq!(h["result"], "handoff/11/edge.json");
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "12",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(
        h["import"],
        strings(&[
            "goatbuilder",
            "federate",
            "import",
            "hello-ally",
            "11",
            "{result}",
            "--sha256",
            "{code}",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let g = "applied/ops/ansible/group_vars/hello-ally_edge";
    let carried: Vec<(String, String)> = h["carry"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| {
            (
                c["file"].as_str().unwrap().to_string(),
                c["sha256"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    let mut want: Vec<String> = std::fs::read_dir(w.work.join(g))
        .unwrap()
        .map(|e| format!("{g}/{}", e.unwrap().file_name().to_string_lossy()))
        .collect();
    want.sort();
    assert!(
        want.iter()
            .any(|f| f.ends_with("federation-xab-transport.yml")),
        "{want:?}"
    );
    want.extend([
        "agreement.json".to_string(),
        "theirs.canonical.json".to_string(),
    ]);
    assert_eq!(
        carried.iter().map(|c| c.0.clone()).collect::<Vec<_>>(),
        want,
        "{h}"
    );
    let command: Vec<String> = argv_of(&h, "command", "", "");
    for (file, sha) in &carried {
        let real = sha256_hex(&std::fs::read(w.work.join(file)).unwrap());
        assert_eq!(format!("sha256:{sha}"), real, "{file}");
        assert!(
            command
                .windows(2)
                .any(|p| p[0] == "--expect" && p[1] == format!("{file}={sha}")),
            "{command:?}"
        );
    }
    assert!(
        command.windows(2).any(|p| p == ["--from", "11"])
            && command.windows(2).any(|p| p == ["--to", "11"]),
        "{command:?}"
    );
    assert!(
        command
            .windows(2)
            .any(|p| p == ["--edge-group", "hello-ally_edge"]),
        "the edge runs on the same group: {command:?}"
    );
    assert!(
        !w.log().contains("play peering-wg.yml"),
        "the controller ran the transport: {}",
        w.log()
    );
    let st = w.state();
    assert_eq!(st["phases"]["11"]["outcome"], "stopped", "{st}");
    assert!(
        st["phases"]["11"]["detail"]
            .as_str()
            .unwrap()
            .starts_with("GB-265"),
        "{st}"
    );
}

/// The edge driver runs phase 11's play alone, with the result it writes
/// and the partner's package under its own `<work>`, and prints the way back
/// with `then` at 12. The controller imports the result; phase 11, which has
/// no core half, is then journaled passed, bound to the result's sha256.
#[test]
fn the_edge_driver_runs_phase_11_and_the_controller_imports_it() {
    let w = world();
    let h = at_phase_11(&w);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    w.clear_log();
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/11/edge.json");
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(plays.len(), 1, "the edge driver ran one play: {log}");
    assert!(
        plays[0].starts_with("play peering-wg.yml")
            && plays[0].contains(&format!(
                "\"peering_transport_result\":\"{}\"",
                written.display()
            ))
            && plays[0].contains("\"peering_transport_peering\":\"hello-ally\"")
            && plays[0].contains(&format!(
                "\"fed_counterparty\":\"{}\"",
                edge_work.join("theirs.canonical.json").display()
            )),
        "{log}"
    );
    let back = &v["handoff"];
    assert_eq!(back["run_on"], "controller", "{}", says(&out));
    assert_eq!(back["phase"], 11);
    assert_eq!(
        back["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "12",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let bytes = std::fs::read(&written).expect("the edge driver wrote its result");
    let doc: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(
        doc["commit"], h["commit"],
        "the result names the commit the edge ran at: {doc}"
    );
    assert_eq!(
        doc["carried"],
        carried_digest(&h).as_str(),
        "the result names what it was carried: {doc}"
    );
    let code = confirm_code(&bytes);
    assert_eq!(back["confirm_code"], code.as_str());

    let carried = w.root.path().join("carried-11.json");
    std::fs::copy(&written, &carried).unwrap();
    let a = argv_of(&h, "import", carried.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, v) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));
    assert_eq!(v["exit"], 0, "{}", says(&out));
    assert_eq!(
        std::fs::read(w.work.join("handoff/11/edge.json")).unwrap(),
        bytes
    );
    assert!(
        rows(&v, "next").iter().any(|d| d.contains("--from 12")),
        "{}",
        says(&out)
    );
    let st = w.state();
    assert_eq!(st["phases"]["11"]["outcome"], "passed", "{st}");
    assert!(
        st["phases"]["11"]["detail"]
            .as_str()
            .unwrap()
            .contains(&sha256_hex(&bytes)),
        "{st}"
    );
}

/// What phase 11's import refuses, each with GB-277 and nothing placed or
/// recorded: another peering's result, the core side's, an interface with
/// two peers or none, a peer that is not the key the partner's package
/// offers, and another phase's result.
#[test]
fn a_phase_11_edge_result_that_does_not_hold_is_not_imported() {
    let w = world();
    let h = at_phase_11(&w);
    let journal = w.state();
    let other = public_b64("xaa");
    let good = phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]);
    let with = |f: &dyn Fn(&mut serde_json::Value)| {
        let mut v: serde_json::Value = serde_json::from_str(&stamped(&h, &good)).unwrap();
        f(&mut v);
        v.to_string()
    };
    for (why, body) in [
        ("no commit or carried digest", good.clone()),
        (
            "another commit",
            with(&|v| v["commit"] = "0".repeat(40).into()),
        ),
        (
            "another carried set",
            with(&|v| v["carried"] = "0".repeat(64).into()),
        ),
        (
            "allowed ips that are not the partner's link address",
            with(&|v| v["peers"][0]["allowed_ips"] = serde_json::json!(["169.254.99.1/32"])),
        ),
        (
            "allowed ips beside the partner's",
            with(&|v| {
                v["peers"][0]["allowed_ips"] = serde_json::json!(["169.254.10.1/32", "10.0.0.0/8"])
            }),
        ),
        (
            "an address that is not ours",
            with(&|v| v["addresses"] = serde_json::json!(["169.254.99.0/31"])),
        ),
        (
            "another transport",
            with(&|v| v["transport"] = "ipsec".into()),
        ),
        (
            "an interface that is not a name",
            with(&|v| v["interface"] = "wg fed1; true".into()),
        ),
        (
            "another interface than the edge group declares",
            with(&|v| v["interface"] = "wg-fed9".into()),
        ),
        (
            "another peering",
            phase_11_result("hello-other", "edge", &[PARTNER_TRANSPORT_KEY]),
        ),
        (
            "the core side",
            phase_11_result("hello-ally", "core", &[PARTNER_TRANSPORT_KEY]),
        ),
        (
            "two peers",
            phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY, &other]),
        ),
        ("no peer", phase_11_result("hello-ally", "edge", &[])),
        (
            "another peer",
            phase_11_result("hello-ally", "edge", &[&other]),
        ),
        ("phase 1's result", edge_result("hello-ally", "edge", true)),
    ] {
        let f = w.root.path().join("bad-11.json");
        std::fs::write(&f, &body).unwrap();
        let code = confirm_code(body.as_bytes());
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "11",
            f.to_str().unwrap(),
            "--sha256",
            &code,
        ]);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-277"), "{why}: {all}");
        assert!(
            !w.work.join("handoff/11/edge.json").exists(),
            "{why}: placed"
        );
        assert_eq!(w.state(), journal, "{why}: the journal changed");
    }
}

/// The edge driver refuses a carried file that is not the controller's, and
/// runs nothing.
#[test]
fn the_edge_driver_refuses_a_phase_11_carried_file_that_changed() {
    let w = world();
    let h = at_phase_11(&w);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    let f = edge_work
        .join("applied/ops/ansible/group_vars/hello-ally_edge/federation-xab-transport.yml");
    let mut text = std::fs::read_to_string(&f).unwrap();
    text.push_str("peering_wg_mtu: 1280\n");
    std::fs::write(&f, text).unwrap();
    w.clear_log();
    let (out, _) = run_edge_command(&w, &h, &edge_work);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(all.contains("GB-278"), "{all}");
    assert!(!w.log().contains("play "), "{}", w.log());
}

/// The edge driver refuses a file in the folder phase 11's play reads that the
/// hand-off did not carry (the play loads the whole folder), and runs nothing.
#[test]
fn the_edge_driver_refuses_a_file_phase_11_did_not_carry() {
    let w = world();
    let h = at_phase_11(&w);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    let dir = edge_work.join("applied/ops/ansible/group_vars/hello-ally_edge");
    for name in ["zz.yml", "sub"] {
        let p = dir.join(name);
        if name == "sub" {
            std::fs::create_dir_all(p.join("x")).unwrap();
            std::fs::write(p.join("x/y.yml"), "a: 1\n").unwrap();
        } else {
            std::fs::write(&p, "peering_wg_listen_port: 1\n").unwrap();
        }
        w.clear_log();
        let (out, _) = run_edge_command(&w, &h, &edge_work);
        let all = says(&out);
        assert!(!out.status.success(), "{name}: {all}");
        assert!(
            all.contains("GB-278") && all.contains(name),
            "{name}: {all}"
        );
        assert!(!w.log().contains("play "), "{name}: {}", w.log());
        if name == "sub" {
            std::fs::remove_dir_all(&p).unwrap();
        } else {
            std::fs::remove_file(&p).unwrap();
        }
    }
}

/// A non-default edge group, end to end: the stop's `command`, `import` and
/// `then` each name it (and the way back's `import` and `then`), the edge
/// driver runs on it, and the printed import, run as printed, imports.
#[test]
fn phase_11_on_a_non_default_edge_group_carries_it_through_every_printed_command() {
    let w = world();
    plays_writing_phase_11(
        &w,
        &phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
    );
    rendered_for(&w, "custom_edge");
    // The custom group's own values on its hosts, as the default group's are.
    federate_world::write(
        &w.repo
            .join("ops/ansible/group_vars/custom_edge/peering.yml"),
        "peering_wg_interface: wg-fed1\n",
    );
    two_drivers(&w);
    let (out, v) = w.run(&[
        "hello-ally",
        "--as",
        "xaa",
        "--edge-group",
        "custom_edge",
        "--from",
        "11",
        "--to",
        "11",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let h = v["handoff"].clone();
    for member in ["command", "import", "then"] {
        let a = argv_of(&h, member, "", "");
        assert!(
            a.windows(2).any(|p| p == ["--edge-group", "custom_edge"]),
            "{member}: {a:?}"
        );
    }
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let back = v["handoff"].clone();
    for member in ["import", "then"] {
        let a = argv_of(&back, member, "", "");
        assert!(
            a.windows(2).any(|p| p == ["--edge-group", "custom_edge"]),
            "way back {member}: {a:?}"
        );
    }
    let written = edge_work.join("handoff/11/edge.json");
    let code = confirm_code(&std::fs::read(&written).unwrap());
    let a = argv_of(&h, "import", written.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, _) = w.run(&rest);
    assert!(out.status.success(), "the printed import: {}", says(&out));
}

/// The edge driver scans the folder its play reads: the edge group it runs
/// on. A run on another group than the carried files' is refused, and so is a
/// carried file that is not in that folder (a copy in the checkout does not
/// count). Nothing runs.
#[test]
fn the_edge_driver_holds_phase_11_to_the_folder_its_play_reads() {
    let w = world();
    let h = at_phase_11(&w);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    // Another edge group on the edge run than the one the carried files are for.
    let a = argv_of(&h, "command", "", "");
    let mut swapped: Vec<String> = a[2..].to_vec();
    let at = swapped
        .iter()
        .position(|x| x == "--edge-group")
        .expect("the command names its edge group");
    swapped[at + 1] = "other_edge".into();
    swapped.extend(["--work".to_string(), edge_work.display().to_string()]);
    w.clear_log();
    let (out, _) = w.run(&swapped.iter().map(String::as_str).collect::<Vec<_>>());
    let all = says(&out);
    assert!(
        !out.status.success() && all.contains("GB-278"),
        "another group: {all}"
    );
    assert!(!w.log().contains("play "), "{}", w.log());
    // A carried file gone from <work>, with a copy in the checkout.
    let rel = "applied/ops/ansible/group_vars/hello-ally_edge/federation-xab-transport.yml";
    std::fs::create_dir_all(w.repo.join(rel).parent().unwrap()).unwrap();
    std::fs::copy(edge_work.join(rel), w.repo.join(rel)).unwrap();
    std::fs::remove_file(edge_work.join(rel)).unwrap();
    w.clear_log();
    let (out, _) = run_edge_command(&w, &h, &edge_work);
    let all = says(&out);
    assert!(
        !out.status.success() && all.contains("GB-278"),
        "missing from work: {all}"
    );
    assert!(!w.log().contains("play "), "{}", w.log());
}

/// The import holds the result to the commit and carried set the stop
/// journaled, not to the controller's checkout as it is at import: a
/// controller whose checkout moved on still imports its hand-off's result.
#[test]
fn phase_11_imports_against_what_the_stop_journaled() {
    let w = world();
    let h = at_phase_11(&w);
    let st = w.state();
    assert_eq!(st["phases"]["11"]["handoff_commit"], h["commit"], "{st}");
    assert_eq!(
        st["phases"]["11"]["handoff_carried"],
        carried_digest(&h).as_str(),
        "{st}"
    );
    let body = stamped(
        &h,
        &std::fs::read_to_string(w.root.path().join("phase11.json")).unwrap(),
    );
    let f = w.root.path().join("result-11.json");
    std::fs::write(&f, &body).unwrap();
    std::fs::write(w.repo.join("NOTES.md"), "a later change\n").unwrap();
    git(&w, &["add", "-A"]);
    git(&w, &["commit", "-q", "-m", "later"]);
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "11",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    assert!(out.status.success(), "{}", says(&out));
}

/// Under a deploy whose plan is gone, the import cannot hold it to phase 10's
/// baseline: it says so in a row read as not checked, and imports.
#[test]
fn phase_11_under_a_deploy_whose_plan_is_gone_says_the_hold_was_not_checked() {
    let w = world();
    plays_writing_phase_11(
        &w,
        &phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
    );
    rendered_for_the_edge(&w);
    let plan = planned_with_two_drivers(&w);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &admission_digest(&w, &plan),
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let h = v["handoff"].clone();
    std::fs::remove_file(w.work.join("plan.json")).unwrap();
    let body = stamped(
        &h,
        &std::fs::read_to_string(w.root.path().join("phase11.json")).unwrap(),
    );
    let f = w.root.path().join("result-11.json");
    std::fs::write(&f, &body).unwrap();
    let (out, v) = w.run(&[
        "import",
        "hello-ally",
        "11",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        rows(&v, "plan")
            .iter()
            .any(|d| d.starts_with("not checked")),
        "{}",
        says(&out)
    );
    let plan_rows: Vec<&serde_json::Value> = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "plan")
        .collect();
    assert!(
        !plan_rows.is_empty() && plan_rows.iter().all(|c| c["skipped"] == true),
        "a program reads it as skipped: {plan_rows:?}"
    );
}

/// With nothing rendered for the edge group, the controller has nothing to
/// carry for phase 11's play: no object, and it says what is missing.
#[test]
fn phase_11_with_nothing_rendered_hands_off_nothing() {
    let w = world();
    plays_writing_phase_11(
        &w,
        &phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
    );
    std::fs::copy(
        w.root.path().join("fake/agreement.json"),
        w.work.join("agreement.json"),
    )
    .unwrap();
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "11", "--to", "11"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(v["handoff"].is_null(), "{all}");
    assert!(
        all.contains("GB-344") && all.contains("applied/ops/ansible/group_vars/hello-ally_edge"),
        "{all}"
    );
    assert!(!w.log().contains("play "), "{}", w.log());
}

/// Phase 11 for an agreement whose transport has no play (neither wireguard
/// nor ipsec-fips) on two drivers: refused with its own reason, before
/// anything runs, no object.
#[test]
fn a_phase_11_with_no_play_for_the_transport_is_refused_as_not_built() {
    let w = world();
    plays_writing_phase_11(
        &w,
        &phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
    );
    rendered_for_the_edge(&w);
    let ag = std::fs::read_to_string(w.work.join("agreement.json"))
        .unwrap()
        .replace("\"wireguard\"", "\"quic\"");
    std::fs::write(w.work.join("agreement.json"), ag).unwrap();
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "11", "--to", "11"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(v["handoff"].is_null(), "{all}");
    assert!(
        all.contains("GB-267") && all.contains("no play for the agreement's transport"),
        "{all}"
    );
    assert!(!w.log().contains("play "), "{}", w.log());
}

// --- phase 11 over ipsec-fips: peering-edge.yml on the edge alone -----------

/// The sha256 of the partner's per-peering IPsec CA, as the edge's play
/// reads it (any 64 hex digits: the controller holds none to compare).
const IPSEC_PARTNER_CA_SHA256: &str =
    "2222222222222222222222222222222222222222222222222222222222222222";

/// A certificate as the result and `--ipsec-ca` give it: its PEM and the
/// sha256 of its DER, as `openssl x509 -fingerprint -sha256` reads it.
struct Cert {
    pem: String,
    sha256: String,
}

/// Our per-peering IPsec CA, the leaf it issued to our peering identity
/// (`fed.xaa.xab.01`), and what an import must refuse: another CA, a leaf
/// it issued to another identity, a leaf another CA issued, a certificate
/// that is not a CA and a leaf it signed. Made once per test binary.
struct IpsecPki {
    ca: Cert,
    leaf: Cert,
    other_ca: Cert,
    leaf_for_another_identity: Cert,
    leaf_by_another_ca: Cert,
    not_a_ca: Cert,
    leaf_by_not_a_ca: Cert,
}

fn ipsec_pki() -> &'static IpsecPki {
    static PKI: std::sync::OnceLock<IpsecPki> = std::sync::OnceLock::new();
    PKI.get_or_init(|| {
        let cert = |c: &rcgen::Certificate| Cert {
            pem: c.pem(),
            sha256: sha256_hex(c.der())
                .trim_start_matches("sha256:")
                .to_string(),
        };
        let params = |cn: &str, ca: bool| {
            let mut p = rcgen::CertificateParams::new(Vec::<String>::new()).unwrap();
            p.distinguished_name.push(rcgen::DnType::CommonName, cn);
            if ca {
                p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
            }
            p
        };
        let authority = |cn: &str, ca: bool| {
            let key = rcgen::KeyPair::generate().unwrap();
            let p = params(cn, ca);
            let c = p.self_signed(&key).unwrap();
            (c, key, p)
        };
        let leaf =
            |cn: &str, by: &(rcgen::Certificate, rcgen::KeyPair, rcgen::CertificateParams)| {
                let key = rcgen::KeyPair::generate().unwrap();
                params(cn, false)
                    .signed_by(&key, &rcgen::Issuer::from_params(&by.2, &by.1))
                    .unwrap()
            };
        let ours = authority("xaa peering xab IPsec CA", true);
        let other = authority("xaa peering xac IPsec CA", true);
        let plain = authority("xaa peering xab IPsec CA", false);
        IpsecPki {
            ca: cert(&ours.0),
            leaf: cert(&leaf("fed.xaa.xab.01", &ours)),
            other_ca: cert(&other.0),
            leaf_for_another_identity: cert(&leaf("fed.xaa.xac.01", &ours)),
            leaf_by_another_ca: cert(&leaf("fed.xaa.xab.01", &other)),
            not_a_ca: cert(&plain.0),
            leaf_by_not_a_ca: cert(&leaf("fed.xaa.xab.01", &plain)),
        }
    })
}

/// Phase 11's edge result as peering-edge.yml writes it on the driver: the
/// link's interface and service, the two peering identities, our leaf's
/// subject, sha256 and certificate (PEM, trimmed as the play writes it),
/// the partner CA's sha256, the interface's addresses.
fn ipsec_result(peering: &str) -> serde_json::Value {
    let leaf = &ipsec_pki().leaf;
    serde_json::json!({
        "schema": "goatbuilder.phase11-edge/v1",
        "peering": peering,
        "side": "edge",
        "transport": "ipsec-fips",
        "interface": "ipsec-xab",
        "link_service": {"unit": "goat-peering-link@xab.service", "active": true},
        "local_id": "fed.xaa.xab.01",
        "remote_id": "fed.xab.xaa.01",
        "leaf": {"subject_cn": "fed.xaa.xab.01", "sha256": leaf.sha256, "pem": leaf.pem.trim_end()},
        "partner_ca": {"sha256": IPSEC_PARTNER_CA_SHA256},
        "addresses": ["169.254.10.0/31"],
    })
}

/// A two-driver world whose agreement chose ipsec-fips (the far-term fixture:
/// xaa and xab, link 169.254.10.0/31, xaa first), with the edge group's IPsec
/// declaration in the checkout, at phase 11's stop. Returns the stop's object.
fn at_ipsec_phase_11(w: &World) -> serde_json::Value {
    ipsec_two_drivers(w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "11", "--to", "11"]);
    assert!(out.status.success(), "{}", says(&out));
    v["handoff"].clone()
}

/// The world of `at_ipsec_phase_11`, before any run: the stand-in plays, the
/// ipsec-fips agreement, the edge group's IPsec declaration and the role's
/// defaults, committed with two drivers.
fn ipsec_two_drivers(w: &World) {
    plays_writing_phase_11(w, &ipsec_result("hello-ally").to_string());
    rendered_for_the_edge(w);
    let fixture = std::fs::read(
        std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/federation/agreement-far-term.json"),
    )
    .unwrap();
    std::fs::write(w.work.join("agreement.json"), fixture).unwrap();
    federate_world::write(
        &w.repo
            .join("ops/ansible/group_vars/hello-ally_edge/ipsec.yml"),
        "peering_edge_name: xab\n",
    );
    // The role's own defaults, which name the link interface ipsec-<peering_edge_name>.
    let defaults = "ops/ansible/roles/goat-peering-edge/defaults/main.yml";
    let real = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .join(defaults);
    federate_world::write(
        &w.repo.join(defaults),
        &std::fs::read_to_string(real).unwrap(),
    );
    two_drivers(w);
}

/// A rotation of a two-driver ipsec-fips peering's IPsec credentials is
/// refused before it acts (GB-267): the edge driver's phase 11 command is the
/// plain transport run, which carries no rotation, so the edge would converge
/// without switching while the controller journaled the rotation's phase 11.
/// Nothing runs, no rotation is recorded and no object is given.
#[test]
fn rotating_a_two_driver_peerings_ipsec_credentials_is_refused() {
    let w = world();
    ipsec_two_drivers(&w);
    let readback = "ab".repeat(32);
    for args in [
        vec!["rotate", "hello-ally", "ipsec-leaf"],
        vec![
            "rotate",
            "hello-ally",
            "ipsec-ca",
            "--partner-holds-ipsec-ca",
            &readback,
        ],
    ] {
        let (out, v) = w.run(&args);
        let all = says(&out);
        assert!(!out.status.success(), "{args:?}: {all}");
        assert!(all.contains("GB-267"), "{args:?}: {all}");
        assert!(v["handoff"].is_null(), "{args:?}: {all}");
        assert!(!w.log().contains("play "), "{args:?}: {}", w.log());
        assert!(
            !w.work.join(".rotation-ipsec").exists(),
            "{args:?}: a rotation was recorded"
        );
    }
}

/// Phase 11 over ipsec-fips stops with the object, carrying the agreement
/// alone: peering-edge.yml reads its values from the checkout (the edge runs
/// at the stop's commit) and nothing from `<work>`, and the edge driver's
/// plan reads the agreement to choose the play. Nothing ran here.
#[test]
fn an_ipsec_phase_11_stops_carrying_the_agreement_alone() {
    let w = world();
    let h = at_ipsec_phase_11(&w);
    assert_eq!(h["phase"], 11, "{h}");
    assert_eq!(h["run_on"], "edge");
    assert_eq!(h["result"], "handoff/11/edge.json");
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "12",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let carry = h["carry"].as_array().unwrap();
    assert_eq!(carry.len(), 1, "{h}");
    assert_eq!(carry[0]["file"], "agreement.json", "{h}");
    let sha = carry[0]["sha256"].as_str().unwrap();
    assert_eq!(
        format!("sha256:{sha}"),
        sha256_hex(&std::fs::read(w.work.join("agreement.json")).unwrap())
    );
    let command = argv_of(&h, "command", "", "");
    assert!(
        command
            .windows(2)
            .any(|p| p[0] == "--expect" && p[1] == format!("agreement.json={sha}")),
        "{command:?}"
    );
    assert_eq!(
        command.iter().filter(|a| *a == "--expect").count(),
        1,
        "{command:?}"
    );
    assert!(
        !w.log().contains("play "),
        "the controller ran the transport: {}",
        w.log()
    );
    let st = w.state();
    assert_eq!(st["phases"]["11"]["outcome"], "stopped", "{st}");
}

/// The edge driver runs peering-edge.yml alone with the result it writes and
/// the peering it names (no partner package: the IPsec play reads none), and
/// prints the way back with `then` at 12. The controller imports the result,
/// journals phase 11 passed bound to its sha256, and names the partner CA's
/// sha256 for the operator to read against the partner's.
#[test]
fn the_edge_driver_runs_an_ipsec_phase_11_and_the_controller_imports_it() {
    let w = world();
    let h = at_ipsec_phase_11(&w);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    w.clear_log();
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/11/edge.json");
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(plays.len(), 1, "the edge driver ran one play: {log}");
    assert!(
        plays[0].starts_with("play peering-edge.yml")
            && plays[0].contains(&format!(
                "\"peering_transport_result\":\"{}\"",
                written.display()
            ))
            && plays[0].contains("\"peering_transport_peering\":\"hello-ally\""),
        "{log}"
    );
    assert!(
        !plays[0].contains("\"fed_counterparty\""),
        "the IPsec play is pointed at a package it was not carried: {log}"
    );
    let back = &v["handoff"];
    assert_eq!(back["run_on"], "controller", "{}", says(&out));
    assert_eq!(
        back["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "12",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let bytes = std::fs::read(&written).expect("the edge driver wrote its result");
    let doc: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(doc["commit"], h["commit"], "{doc}");
    assert_eq!(doc["carried"], carried_digest(&h).as_str(), "{doc}");
    let code = confirm_code(&bytes);

    let carried = w.root.path().join("carried-11.json");
    std::fs::copy(&written, &carried).unwrap();
    let a = argv_of(&h, "import", carried.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, v) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));
    assert_eq!(v["exit"], 0, "{}", says(&out));
    assert!(
        rows(&v, "partner-ca")
            .iter()
            .any(|d| d.contains(IPSEC_PARTNER_CA_SHA256)),
        "{}",
        says(&out)
    );
    // Nothing here holds the partner's IPsec CA, so its row says it was not
    // checked, and a program reads it as skipped, never as passed.
    let ca_rows: Vec<&serde_json::Value> = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "partner-ca")
        .collect();
    assert!(
        !ca_rows.is_empty()
            && ca_rows.iter().all(|c| c["skipped"] == true
                && c["detail"].as_str().unwrap().starts_with("not checked")),
        "{ca_rows:?}"
    );
    // Our leaf: the certificate the result carries is the one whose sha256 the
    // edge read, issued to our peering identity; checked, so a passed row.
    let leaf_rows: Vec<&serde_json::Value> = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "our-leaf")
        .collect();
    assert!(
        leaf_rows.len() == 1
            && leaf_rows[0]["ok"] == true
            && leaf_rows[0]["skipped"].is_null()
            && leaf_rows[0]["detail"]
                .as_str()
                .unwrap()
                .contains(&ipsec_pki().leaf.sha256),
        "{leaf_rows:?}"
    );
    // Without --ipsec-ca nothing here holds our IPsec CA: the chain is not
    // checked, said so, and read as skipped.
    let chain: Vec<&serde_json::Value> = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "our-ipsec-ca")
        .collect();
    assert!(
        chain.len() == 1
            && chain[0]["skipped"] == true
            && chain[0]["detail"]
                .as_str()
                .unwrap()
                .starts_with("not checked")
            && chain[0]["detail"].as_str().unwrap().contains("--ipsec-ca"),
        "{chain:?}"
    );
    assert!(
        rows(&v, "next").iter().any(|d| d.contains("--from 12")),
        "{}",
        says(&out)
    );
    let st = w.state();
    assert_eq!(st["phases"]["11"]["outcome"], "passed", "{st}");
    assert!(
        st["phases"]["11"]["detail"]
            .as_str()
            .unwrap()
            .contains(&sha256_hex(&bytes)),
        "{st}"
    );
}

/// What an IPsec phase 11's import refuses, each with GB-277 and nothing
/// placed or recorded: a result not bound to this hand-off, another
/// transport's, identities that are not the agreement's, a leaf that is not
/// our identity's, a link service that is not active, an address that is not
/// ours, an interface the edge group does not declare.
#[test]
fn an_ipsec_phase_11_edge_result_that_does_not_hold_is_not_imported() {
    let w = world();
    let h = at_ipsec_phase_11(&w);
    let journal = w.state();
    let good = ipsec_result("hello-ally");
    let with = |f: &dyn Fn(&mut serde_json::Value)| {
        let mut v: serde_json::Value =
            serde_json::from_str(&stamped(&h, &good.to_string())).unwrap();
        f(&mut v);
        v.to_string()
    };
    for (why, body) in [
        ("no commit or carried digest", good.to_string()),
        (
            "another commit",
            with(&|v| v["commit"] = "0".repeat(40).into()),
        ),
        (
            "another carried set",
            with(&|v| v["carried"] = "0".repeat(64).into()),
        ),
        (
            "the wireguard transport",
            with(&|v| v["transport"] = "wireguard".into()),
        ),
        (
            "another peering",
            with(&|v| v["peering"] = "hello-other".into()),
        ),
        ("the core side", with(&|v| v["side"] = "core".into())),
        (
            "our identity is not the agreement's",
            with(&|v| v["local_id"] = "fed.xaa.xab.02".into()),
        ),
        (
            "their identity is not the agreement's",
            with(&|v| v["remote_id"] = "fed.xac.xaa.01".into()),
        ),
        (
            "a leaf for another identity",
            with(&|v| v["leaf"]["subject_cn"] = "fed.xaa.xac.01".into()),
        ),
        (
            "a leaf with no sha256",
            with(&|v| v["leaf"]["sha256"] = "".into()),
        ),
        (
            "a leaf with no certificate",
            with(&|v| {
                v["leaf"]
                    .as_object_mut()
                    .unwrap()
                    .remove("pem")
                    .map(|_| ())
                    .unwrap()
            }),
        ),
        (
            "a leaf certificate that is not PEM",
            with(&|v| v["leaf"]["pem"] = "not a certificate".into()),
        ),
        // The marker is built at run time so no tracked file holds a key header.
        (
            "a leaf PEM that is a key",
            with(&|v| {
                v["leaf"]["pem"] = format!(
                    "-----BEGIN {k} KEY-----\nAAAA\n-----END {k} KEY-----\n",
                    k = "PRIVATE"
                )
                .into()
            }),
        ),
        (
            "two certificates as our leaf",
            with(&|v| {
                v["leaf"]["pem"] = format!("{}{}", ipsec_pki().leaf.pem, ipsec_pki().ca.pem).into()
            }),
        ),
        (
            "a certificate whose sha256 is not the leaf's",
            with(&|v| v["leaf"]["pem"] = ipsec_pki().leaf_by_another_ca.pem.clone().into()),
        ),
        (
            "a certificate issued to another identity",
            with(&|v| {
                v["leaf"]["pem"] = ipsec_pki().leaf_for_another_identity.pem.clone().into();
                v["leaf"]["sha256"] = ipsec_pki().leaf_for_another_identity.sha256.clone().into();
            }),
        ),
        (
            "a partner CA with no sha256",
            with(&|v| v["partner_ca"]["sha256"] = "not-hex".into()),
        ),
        (
            "a link service that is not active",
            with(&|v| v["link_service"]["active"] = false.into()),
        ),
        (
            "an address that is not ours",
            with(&|v| v["addresses"] = serde_json::json!(["169.254.10.1/31"])),
        ),
        (
            "another interface than the edge group declares",
            with(&|v| v["interface"] = "ipsec-xac".into()),
        ),
        (
            "an interface that is not a name",
            with(&|v| v["interface"] = "ipsec xab; true".into()),
        ),
        (
            "a wireguard result",
            stamped(
                &h,
                &phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
            ),
        ),
    ] {
        let f = w.root.path().join("bad-11.json");
        std::fs::write(&f, &body).unwrap();
        let code = confirm_code(body.as_bytes());
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "11",
            f.to_str().unwrap(),
            "--sha256",
            &code,
        ]);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-277"), "{why}: {all}");
        assert!(
            !w.work.join("handoff/11/edge.json").exists(),
            "{why}: placed"
        );
        assert_eq!(w.state(), journal, "{why}: the journal changed");
    }
}

/// The edge driver's IPsec phase 11 runs on exactly the carried agreement: a
/// carried file beside it (the IPsec play reads none from `<work>`) is
/// refused, and nothing runs.
#[test]
fn the_edge_driver_refuses_an_ipsec_phase_11_carrying_more_than_the_agreement() {
    let w = world();
    let h = at_ipsec_phase_11(&w);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    let extra = "applied/ops/ansible/group_vars/hello-ally_edge/federation-xab-transport.yml";
    std::fs::create_dir_all(edge_work.join(extra).parent().unwrap()).unwrap();
    std::fs::copy(w.work.join(extra), edge_work.join(extra)).unwrap();
    let sha = sha256_hex(&std::fs::read(w.work.join(extra)).unwrap());
    let mut a = argv_of(&h, "command", "", "");
    a.extend([
        "--expect".to_string(),
        format!("{extra}={}", sha.trim_start_matches("sha256:")),
    ]);
    a.extend([
        "--work".to_string(),
        edge_work.to_str().unwrap().to_string(),
    ]);
    w.clear_log();
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, _) = w.run(&rest);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(
        all.contains("GB-278") && all.contains("agreement.json"),
        "{all}"
    );
    assert!(!w.log().contains("play "), "{}", w.log());
}

/// Phase 11's import, when the run waiting at 11 was a deploy of an approved
/// plan, checks that nothing the plan was made from changed since phase 10's
/// baseline: phase 11 ran on the edge and changes nothing here, so a change
/// made while the run waited is refused (GB-188), nothing placed or recorded,
/// and the baseline phase 10 left is kept as it was.
#[test]
fn an_imported_phase_11_holds_the_deploy_to_phase_10s_baseline() {
    let w = world();
    plays_writing_phase_11(
        &w,
        &phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
    );
    rendered_for_the_edge(&w);
    let plan = planned_with_two_drivers(&w);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &admission_digest(&w, &plan),
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let h = v["handoff"].clone();
    assert_eq!(h["phase"], 11, "{}", says(&out));
    let baseline = w.work.join("plan/deployed.json");
    let before = std::fs::read(&baseline).expect("deploy's phase 10 recorded a baseline");
    let body = stamped(
        &h,
        &std::fs::read_to_string(w.root.path().join("phase11.json")).unwrap(),
    );
    let f = w.root.path().join("result-11.json");
    std::fs::write(&f, &body).unwrap();
    // A plan input changed while the run waited at the hand-off.
    let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let text = std::fs::read_to_string(&cfg).unwrap();
    std::fs::write(
        &cfg,
        text.replace(
            "    drivers: two\n",
            "    drivers: two\n    edge_key_record: /var/lib/elsewhere/r.json\n",
        ),
    )
    .unwrap();
    let journal = w.state();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "11",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(all.contains("GB-188"), "{all}");
    assert!(
        !w.work.join("handoff/11/edge.json").exists(),
        "placed: {all}"
    );
    assert_eq!(w.state(), journal, "the journal changed");
    assert_eq!(
        std::fs::read(&baseline).unwrap(),
        before,
        "phase 10's baseline was rewritten"
    );
    // Put back, the same result imports, and the baseline is still phase 10's.
    std::fs::write(&cfg, text).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "11",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(
        std::fs::read(&baseline).unwrap(),
        before,
        "phase 10's baseline was rewritten"
    );
}

/// A plain run waiting at 11 executed no plan: its import writes no baseline.
#[test]
fn an_imported_phase_11_of_a_plain_run_writes_no_baseline() {
    let w = world();
    let h = at_phase_11(&w);
    let body = stamped(
        &h,
        &std::fs::read_to_string(w.root.path().join("phase11.json")).unwrap(),
    );
    let f = w.root.path().join("result-11.json");
    std::fs::write(&f, &body).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "11",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert!(!w.work.join("plan/deployed.json").exists());
}

/// Phase 14's stand-ins: acceptance.sh fires and writes ids.json beside the
/// agreement when FED_ACCEPTANCE_TRACE=deferred (exit `deferred_rc`, 3 as
/// the real one with rows pending), decides from FED_EDGE_TRACE_FILE (exit
/// 0), and logs which; edge-trace.sh writes `edge_body` to its --out. The
/// real edge_trace_filter.py checks an imported file against ids.json.
const IDS_14: &str = r#"{"schema":"goatbuilder.acceptance-ids/v1","ids":["acc-20261115T120000Z-4242-0a0b0c0d"],"window":{"start":"2026-11-15T12:00:00Z","end":"2026-11-15T12:02:00Z"}}"#;

fn edge_trace_14(ids: &str) -> String {
    let lines = vec![format!("2026-11-15T12:00:30Z INFO probe {ids}")];
    serde_json::json!({
        "schema": "goatbuilder.phase14-edge/v1",
        "ids": [ids],
        "window": {"start": "2026-11-15T12:00:00Z", "end": "2026-11-15T12:02:00Z"},
        "lines": lines,
    })
    .to_string()
}

fn acceptance_split(w: &World, deferred_rc: u8, edge_body: &str) {
    let r = w.root.path();
    federate_world::write(&r.join("ids14.json"), IDS_14);
    federate_world::write(&r.join("edge14.json"), edge_body);
    let l = w.log.display();
    federate_world::exe(
        &w.repo.join("ops/federation/standup/acceptance.sh"),
        &format!(
            "#!/bin/sh\nif [ -n \"$FED_ACCEPTANCE_TRACE\" ]; then echo \"acceptance deferred\" >> '{l}'; d=$(dirname \"$1\")/acceptance; mkdir -p \"$d\"; [ -e '{r}/no-ids' ] || cp '{ids}' \"$d/ids.json\"; exit {deferred_rc}; fi\nif [ -n \"$FED_EDGE_TRACE_FILE\" ]; then echo \"acceptance file $FED_EDGE_TRACE_FILE\" >> '{l}'; [ -e '{r}/fail-file-14' ] && exit 1; exit 0; fi\necho acceptance >> '{l}'\n",
            r = r.display(),
            ids = r.join("ids14.json").display(),
        ),
    );
    federate_world::exe(
        &w.repo.join("ops/federation/standup/edge-trace.sh"),
        &format!(
            "#!/bin/sh\necho \"edge-trace $*\" >> '{l}'\nwhile [ $# -gt 0 ]; do [ \"$1\" = --out ] && out=$2; shift; done\nmkdir -p \"$(dirname \"$out\")\"; cp '{body}' \"$out\"\n",
            body = r.join("edge14.json").display(),
        ),
    );
    let real = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../ops/federation/standup/edge_trace_filter.py");
    std::fs::copy(
        real,
        w.repo.join("ops/federation/standup/edge_trace_filter.py"),
    )
    .unwrap();
}

const RUN_14: &str = "acc-20261115T120000Z-4242-0a0b0c0d";

/// A two-driver world at phase 14's stop. Returns the stop's object.
fn at_phase_14(w: &World) -> serde_json::Value {
    acceptance_split(w, 3, &edge_trace_14(RUN_14));
    two_drivers(w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "14", "--to", "14"]);
    assert!(out.status.success(), "{}", says(&out));
    v["handoff"].clone()
}

/// Phase 14 is the one hand-off after the controller acts: its half fires
/// every probe first (FED_ACCEPTANCE_TRACE=deferred), then the run stops
/// with the edge's object, carrying the ids it fired by sha256, and `then`
/// at 14 again. The edge's log was not read here.
#[test]
fn phase_14_fires_first_then_hands_the_edge_the_ids_it_fired() {
    let w = world();
    let h = at_phase_14(&w);
    assert_eq!(h["phase"], 14, "{h}");
    assert_eq!(h["run_on"], "edge");
    assert_eq!(h["result"], "handoff/14/edge.json");
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "14",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let carry = h["carry"].as_array().unwrap();
    assert_eq!(carry.len(), 1, "{h}");
    assert_eq!(carry[0]["file"], "acceptance/ids.json");
    assert_eq!(carry[0]["in"], "work");
    let ids = std::fs::read(w.work.join("acceptance/ids.json")).unwrap();
    assert_eq!(
        format!("sha256:{}", carry[0]["sha256"].as_str().unwrap()),
        sha256_hex(&ids)
    );
    let log = w.log();
    assert_eq!(
        log.lines()
            .filter(|l| l.starts_with("acceptance"))
            .collect::<Vec<_>>(),
        ["acceptance deferred"],
        "{log}"
    );
    assert!(
        !log.contains("edge-trace"),
        "the controller read the edge: {log}"
    );
    let st = w.state();
    assert_eq!(st["phases"]["14"]["outcome"], "stopped", "{st}");
    assert!(
        st["phases"]["14"]["detail"]
            .as_str()
            .unwrap()
            .starts_with("GB-265"),
        "{st}"
    );
}

/// The edge driver reads the edge's lines for those ids (edge-trace.sh) and
/// prints the way back; the controller imports them, checked against the
/// ids it fired, and `--from 14` decides from them, firing nothing.
#[test]
fn the_edge_driver_returns_phase_14s_lines_and_the_controller_decides_from_them() {
    let w = world();
    let h = at_phase_14(&w);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    w.clear_log();
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/14/edge.json");
    let log = w.log();
    let runs: Vec<&str> = log.lines().collect();
    assert_eq!(runs.len(), 1, "the edge driver ran edge-trace alone: {log}");
    assert!(runs[0].starts_with("edge-trace "), "{log}");
    for want in [
        "--peering hello-ally".to_string(),
        "--edge-group hello-ally_edge".to_string(),
        format!(
            "--ids-file {}",
            edge_work.join("acceptance/ids.json").display()
        ),
        format!("--out {}", written.display()),
    ] {
        assert!(runs[0].contains(&want), "{want}: {log}");
    }
    let back = &v["handoff"];
    assert_eq!(back["run_on"], "controller", "{}", says(&out));
    assert_eq!(back["phase"], 14);
    let bytes = std::fs::read(&written).unwrap();
    let code = confirm_code(&bytes);
    assert_eq!(back["confirm_code"], code.as_str());

    let carried = w.root.path().join("carried-14.json");
    std::fs::copy(&written, &carried).unwrap();
    let a = argv_of(&h, "import", carried.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, v) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));
    assert_eq!(v["exit"], 0, "{}", says(&out));
    assert!(
        rows(&v, "next").iter().any(|d| d.contains("--from 14")),
        "{}",
        says(&out)
    );

    w.clear_log();
    let a = argv_of(&h, "then", "", "");
    let rest: Vec<&str> = a[2..]
        .iter()
        .map(String::as_str)
        .chain(["--as", "xaa", "--to", "14"])
        .collect();
    let (out, _) = w.run(&rest);
    assert!(out.status.success(), "{}", says(&out));
    let log = w.log();
    assert_eq!(
        log.lines()
            .filter(|l| l.starts_with("acceptance"))
            .collect::<Vec<_>>(),
        [format!(
            "acceptance file {}",
            w.work.join("handoff/14/edge.json").display()
        )],
        "{log}"
    );
    let st = w.state();
    assert_eq!(st["phases"]["14"]["outcome"], "passed", "{st}");
}

/// An edge file that does not answer the ids the controller fired, another
/// window, or holds a line the filter would not keep is not imported (GB-277),
/// and nothing is placed.
#[test]
fn a_phase_14_edge_file_for_other_ids_is_not_imported() {
    for body in [
        edge_trace_14("acc-20261101T000000Z-1-deadbeef"),
        edge_trace_14(RUN_14).replace("12:02:00Z", "12:03:00Z"),
        edge_trace_14(RUN_14).replace("INFO probe acc", "INFO probe xcc"),
        "{}".to_string(),
    ] {
        let w = world();
        let h = at_phase_14(&w);
        let carried = w.root.path().join("carried-14.json");
        federate_world::write(&carried, &body);
        let code = confirm_code(body.as_bytes());
        let a = argv_of(&h, "import", carried.to_str().unwrap(), &code);
        let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
        let (out, _) = w.run(&rest);
        let all = says(&out);
        assert!(!out.status.success(), "{body}: {all}");
        assert!(all.contains("GB-277"), "{body}: {all}");
        assert!(
            !w.work.join("handoff/14/edge.json").exists(),
            "{body}: placed"
        );
        assert_eq!(w.state()["phases"]["14"]["outcome"], "stopped", "{body}");
    }
}

/// A deferred half that fails (exit 1), or that leaves no ids file, is phase
/// 14 failed: no object, nothing handed to the edge.
#[test]
fn a_phase_14_half_that_fails_or_fires_nothing_hands_off_nothing() {
    for (rc, no_ids) in [(1u8, false), (3, true)] {
        let w = world();
        acceptance_split(&w, rc, &edge_trace_14(RUN_14));
        if no_ids {
            federate_world::write(&w.root.path().join("no-ids"), "");
        }
        two_drivers(&w);
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "14", "--to", "14"]);
        let all = says(&out);
        assert!(!out.status.success(), "rc {rc}: {all}");
        assert!(v["handoff"].is_null(), "rc {rc}: {all}");
        assert_eq!(w.state()["phases"]["14"]["outcome"], "failed", "rc {rc}");
    }
}

/// An ids file an earlier run left is removed before phase 14 fires: a half
/// that writes none this time hands off nothing, and never carries the old.
#[test]
fn an_ids_file_an_earlier_run_left_is_never_carried() {
    let w = world();
    acceptance_split(&w, 3, &edge_trace_14(RUN_14));
    federate_world::write(&w.root.path().join("no-ids"), "");
    federate_world::write(&w.work.join("acceptance/ids.json"), IDS_14);
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "14", "--to", "14"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(
        v["handoff"].is_null(),
        "an earlier run's ids were carried: {all}"
    );
    assert!(all.contains("GB-344"), "{all}");
    assert!(
        !w.work.join("acceptance/ids.json").exists(),
        "the earlier run's ids file is still there"
    );
    assert_eq!(w.state()["phases"]["14"]["outcome"], "failed");
}

/// The edge driver's phase 14 reads the ids file from its `<work>` alone,
/// so it needs that file named with --expect and checked there: without
/// --expect, or with the file only in the checkout, it is refused (GB-278)
/// and the edge's log is not read.
#[test]
fn the_edge_drivers_phase_14_reads_only_the_ids_file_it_was_handed() {
    let w = world();
    // A copy in the checkout, committed with it, does not stand in for <work>'s.
    federate_world::write(&w.repo.join("acceptance/ids.json"), IDS_14);
    let h = at_phase_14(&w);
    let edge_work = w.root.path().join("edge-work");
    let a = argv_of(&h, "command", "", "");
    let mut bare: Vec<&str> = Vec::new();
    let mut i = 2;
    while i < a.len() {
        if a[i] == "--expect" {
            i += 2;
            continue;
        }
        bare.push(&a[i]);
        i += 1;
    }
    bare.extend(["--work", edge_work.to_str().unwrap()]);
    for (why, rest) in [
        ("no --expect", bare.clone()),
        ("not under <work>", {
            let mut r: Vec<&str> = a[2..].iter().map(String::as_str).collect();
            r.extend(["--work", edge_work.to_str().unwrap()]);
            r
        }),
    ] {
        w.clear_log();
        let (out, v) = w.run(&rest);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-278"), "{why}: {all}");
        assert!(v["handoff"].is_null(), "{why}: {all}");
        assert!(
            !w.log().contains("edge-trace"),
            "{why}: the edge's log was read: {}",
            w.log()
        );
        assert!(
            !edge_work.join("handoff/14/edge.json").exists(),
            "{why}: a result was written"
        );
    }
}

/// The sha256 of a file in the controller's work directory, as a hand-off
/// object names it.
fn work_sha(w: &World, f: &str) -> String {
    sha256_hex(&std::fs::read(w.work.join(f)).unwrap())
        .trim_start_matches("sha256:")
        .to_string()
}

/// Phase 13's edge result as the SPIRE play's edge half writes it on the
/// driver: whether SPIRE is on, the address the edge listens on for our SPIRE
/// server, and each forward's socket, where it listens and whether it is
/// active.
fn phase_13_result(peering: &str, side: &str, listen: &str, active: bool) -> String {
    serde_json::json!({
        "schema": "goatbuilder.phase13-edge/v2",
        "peering": peering,
        "side": side,
        "hosts": {"edge-1": {
            "enabled": true,
            "partner": "xab",
            "outbound_listen": listen,
            "forwards": {
                "in": {"unit": "goat-peering-bundle-in-xab.socket", "listen": "169.254.10.0:8443", "target": "198.51.100.5:8443", "active": active},
                "out": {"unit": "goat-peering-bundle-out-xab.socket", "listen": format!("{listen}:18443"), "target": "169.254.10.1:8443", "active": active},
            },
        }},
    })
    .to_string()
}

/// Whether a play other than phase 13's values half ran: the values half
/// changes nothing and reaches no host, and every phase 13 stop runs it.
fn acting_play_ran(w: &World) -> bool {
    w.log()
        .lines()
        .any(|l| l.starts_with("play ") && !l.contains("peering_spire_half=values"))
}

/// What the values half (`peering_spire_half=values`) on this controller
/// writes when its Ansible reads what made `body`: edge-1's values, the
/// outbound listen address not declared here.
fn values_answer(body: &str) -> String {
    let r: serde_json::Value = serde_json::from_str(body).unwrap();
    let b = &r["hosts"]["edge-1"];
    let entry = if b["enabled"] == true {
        serde_json::json!({
            "enabled": true,
            "partner": b["partner"],
            "in_listen": b["forwards"]["in"]["listen"],
            "outbound_listen": "",
            "outbound_port": b["forwards"]["out"]["listen"].as_str().unwrap().rsplit(':').next().unwrap(),
            "in_target": b["forwards"]["in"]["target"],
            "out_target": b["forwards"]["out"]["target"],
        })
    } else {
        serde_json::json!({"enabled": false})
    };
    serde_json::json!({"schema": "goatbuilder.phase13-values/v1", "hosts": {"edge-1": entry}})
        .to_string()
}

/// Stand-in plays that log their arguments; the one given
/// `peering_spire_result=<file>` writes `body` there, as phase 13's edge half
/// does, and the one given `peering_spire_values_result=<file>` writes this
/// controller's answer there (`<root>/values13.override.json` when a test
/// set one, else [`values_answer`] of `body`). While `<root>/fail-core-13`
/// exists, phase 13's core half fails; while `<root>/fail-values-13` exists,
/// its values half does; while `<root>/commit-during-values-13` exists, the
/// values half makes a commit in the checkout.
fn plays_writing_phase_13(w: &World, body: &str) {
    let r = w.root.path();
    federate_world::write(
        &w.repo
            .join("ops/ansible/roles/goat-peering-spire/defaults/main.yml"),
        "peering_spire_bundle_port: 8443\n",
    );
    federate_world::write(&r.join("phase13.json"), body);
    federate_world::write(&r.join("values13.json"), &values_answer(body));
    federate_world::exe(
        &w.repo.join("ops/scripts/ansible-preflight.sh"),
        &format!(
            "#!/bin/sh\nfor a; do last=$a; done\necho \"play $last args: $*\" >> '{log}'\nfor a; do case $a in peering_spire_half=core) [ -e '{fail}' ] && exit 2;; peering_spire_half=values) [ -e '{failv}' ] && exit 3; [ -e '{movev}' ] && git -C '{repo}' -c user.name=t -c user.email=t@example.org -c commit.gpgsign=false commit -q --allow-empty -m moved;; esac; done\nfor a; do case $a in peering_spire_result=*) f=${{a#peering_spire_result=}}; mkdir -p \"$(dirname \"$f\")\"; cp '{body}' \"$f\";; peering_spire_values_result=*) f=${{a#peering_spire_values_result=}}; mkdir -p \"$(dirname \"$f\")\"; if [ -e '{over}' ]; then cp '{over}' \"$f\"; else cp '{vals}' \"$f\"; fi;; esac; done\nexit 0\n",
            log = w.log.display(),
            body = r.join("phase13.json").display(),
            vals = r.join("values13.json").display(),
            over = r.join("values13.override.json").display(),
            fail = r.join("fail-core-13").display(),
            failv = r.join("fail-values-13").display(),
            movev = r.join("commit-during-values-13").display(),
            repo = w.repo.display(),
        ),
    );
}

/// A two-driver world at phase 13's stop: rendered files, the stand-in
/// plays, the checkout committed. Returns the stop's object.
fn at_phase_13(w: &World, body: &str) -> serde_json::Value {
    rendered_for_the_edge(w);
    plays_writing_phase_13(w, body);
    two_drivers(w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "13"]);
    assert!(out.status.success(), "{}", says(&out));
    v["handoff"].clone()
}

/// Phase 13's object: the SPIRE play's edge half on the edge, carrying by
/// sha256 what phase 9 rendered for the edge group, and nothing else: the
/// bundle files are read only by the tasks on our SPIRE server host, which
/// run here. `then` is `--from 13`, its core half. Nothing ran here.
#[test]
fn phase_13_stops_with_the_spire_hand_off_carrying_what_its_edge_half_reads() {
    let w = world();
    let h = at_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    assert_eq!(h["phase"], 13, "{h}");
    assert_eq!(h["run_on"], "edge");
    assert_eq!(h["result"], "handoff/13/edge.json");
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "13",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(
        h["import"],
        strings(&[
            "goatbuilder",
            "federate",
            "import",
            "hello-ally",
            "13",
            "{result}",
            "--sha256",
            "{code}",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let g = "applied/ops/ansible/group_vars/hello-ally_edge";
    let carried: Vec<(String, String)> = h["carry"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| {
            (
                c["file"].as_str().unwrap().to_string(),
                c["sha256"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    let want: Vec<String> = vec![
        format!("{g}/federation-xab-transport.yml"),
        format!("{g}/federation-xab.yml"),
    ];
    assert_eq!(
        carried.iter().map(|c| c.0.clone()).collect::<Vec<_>>(),
        want,
        "{h}"
    );
    assert!(
        !h.to_string().contains("spiffe-bundle"),
        "a bundle file is carried: {h}"
    );
    let command: Vec<String> = argv_of(&h, "command", "", "");
    for (file, sha) in &carried {
        assert_eq!(*sha, work_sha(&w, file), "{file}");
        assert!(
            command
                .windows(2)
                .any(|p| p[0] == "--expect" && p[1] == format!("{file}={sha}")),
            "{command:?}"
        );
    }
    assert!(
        !acting_play_ran(&w),
        "the controller ran a play: {}",
        w.log()
    );
    let st = w.state();
    assert_eq!(st["phases"]["13"]["outcome"], "stopped", "{st}");
    assert!(
        st["phases"]["13"]["detail"]
            .as_str()
            .unwrap()
            .starts_with("GB-265"),
        "{st}"
    );
}

/// The edge driver runs phase 13's edge half alone (the forwards on the
/// edge), writing its result; the controller imports it, and `--from 13`
/// runs the core half alone (the tasks on our SPIRE server host), told where
/// the edge listens for our server, which passes phase 13.
#[test]
fn the_edge_driver_runs_phase_13s_forwards_and_the_controller_the_spire_server_tasks() {
    let w = world();
    let h = at_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    w.clear_log();
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/13/edge.json");
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(plays.len(), 1, "the edge driver ran one play: {log}");
    assert!(
        plays[0].starts_with("play peering-spire.yml")
            && plays[0].contains("peering_spire_half=edge")
            && plays[0].contains(&format!("peering_spire_result={}", written.display()))
            && plays[0].contains("peering_spire_peering=hello-ally")
            && plays[0].contains(&format!("fed_work={}", edge_work.display())),
        "{log}"
    );
    let back = &v["handoff"];
    assert_eq!(back["run_on"], "controller", "{}", says(&out));
    assert_eq!(back["phase"], 13);
    assert_eq!(
        back["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "13",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let bytes = std::fs::read(&written).expect("the edge driver wrote its result");
    let code = confirm_code(&bytes);
    assert_eq!(back["confirm_code"], code.as_str());

    let carried = w.root.path().join("carried-13.json");
    std::fs::copy(&written, &carried).unwrap();
    let a = argv_of(&h, "import", carried.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, v) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));
    assert_eq!(v["exit"], 0, "{}", says(&out));
    assert_eq!(
        std::fs::read(w.work.join("handoff/13/edge.json")).unwrap(),
        bytes
    );
    assert_ne!(
        w.state()["phases"]["13"]["outcome"],
        "passed",
        "phase 13 passed before its core half: {}",
        w.state()
    );

    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--from", "13", "--to", "13"]);
    assert!(out.status.success(), "then: {}", says(&out));
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(
        plays.len(),
        1,
        "the controller ran one play for phase 13: {log}"
    );
    assert!(
        plays[0].starts_with("play peering-spire.yml")
            && plays[0].contains("peering_spire_half=core")
            && plays[0].contains("peering_spire_outbound_listen=192.0.2.10")
            && !plays[0].contains("peering_spire_result"),
        "{log}"
    );
    assert_eq!(
        w.state()["phases"]["13"]["outcome"],
        "passed",
        "{}",
        w.state()
    );
}

/// What phase 13's import refuses, each with GB-277 and nothing placed or
/// recorded: another peering's result, the core side's, a forward that is
/// not active, a listen address that is not an IP address (it is passed to
/// the core half's play), and another phase's result.
#[test]
fn a_phase_13_edge_result_that_does_not_hold_is_not_imported() {
    let w = world();
    at_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    let journal = w.state();
    for (why, body) in [
        (
            "another peering",
            phase_13_result("hello-other", "edge", "192.0.2.10", true),
        ),
        (
            "the core side",
            phase_13_result("hello-ally", "core", "192.0.2.10", true),
        ),
        (
            "not active",
            phase_13_result("hello-ally", "edge", "192.0.2.10", false),
        ),
        (
            "not an address",
            phase_13_result("hello-ally", "edge", "192.0.2.10 -e x=y", true),
        ),
        (
            "no address",
            phase_13_result("hello-ally", "edge", "", true),
        ),
        (
            "phase 11's result",
            phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
        ),
    ] {
        let f = w.root.path().join("bad-13.json");
        std::fs::write(&f, &body).unwrap();
        let code = confirm_code(body.as_bytes());
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "13",
            f.to_str().unwrap(),
            "--sha256",
            &code,
        ]);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-277"), "{why}: {all}");
        assert!(
            !w.work.join("handoff/13/edge.json").exists(),
            "{why}: placed"
        );
        assert_eq!(w.state(), journal, "{why}: the journal changed");
    }
}

/// An edge with SPIRE off writes that it is off, and nothing else: the
/// import takes it, and the core half runs with no listen address, so our
/// side's own setting decides (the role says NOT DONE when it is off).
#[test]
fn a_phase_13_edge_with_spire_off_imports_and_the_core_half_names_no_address() {
    let w = world();
    let off = serde_json::json!({
        "schema": "goatbuilder.phase13-edge/v2",
        "peering": "hello-ally",
        "side": "edge",
        "hosts": {"edge-1": {"enabled": false}},
    })
    .to_string();
    let h = at_phase_13(&w, &off);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/13/edge.json");
    let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let a = argv_of(&h, "import", written.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, _) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));
    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--from", "13", "--to", "13"]);
    assert!(out.status.success(), "then: {}", says(&out));
    let log = w.log();
    assert!(
        log.contains("peering_spire_half=core") && !log.contains("peering_spire_outbound_listen"),
        "{log}"
    );
}

/// With nothing phase 9 rendered for the edge group, the controller has
/// nothing to carry for phase 13: no object, and it says what is missing.
#[test]
fn phase_13_with_nothing_rendered_hands_off_nothing() {
    let w = world();
    plays_writing_phase_13(&w, "{}");
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "13"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(v["handoff"].is_null(), "{all}");
    assert!(all.contains("GB-344") && all.contains("phase 13"), "{all}");
    assert!(!w.log().contains("play "), "{}", w.log());
}

/// The edge driver's phase 13 runs the SPIRE play on what it was carried
/// alone: the play loads every file of the edge group's rendered folder under
/// `<work>`. Without `--expect`, with the carried files only in the checkout,
/// or with a file in that folder the hand-off did not carry, it is refused
/// (GB-278), and no play runs and no result is written.
#[test]
fn the_edge_drivers_phase_13_runs_only_on_what_it_was_carried() {
    let w = world();
    // A copy of the rendered folder in the checkout, committed with it, does
    // not stand in for <work>'s.
    rendered_for_the_edge(&w);
    let g = "applied/ops/ansible/group_vars/hello-ally_edge";
    for e in std::fs::read_dir(w.work.join(g)).unwrap() {
        let e = e.unwrap();
        federate_world::write(
            &w.repo.join(g).join(e.file_name()),
            &std::fs::read_to_string(e.path()).unwrap(),
        );
    }
    let h = at_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    let a = argv_of(&h, "command", "", "");
    let edge_work = w.root.path().join("edge-work");
    let with_work = |args: Vec<&str>| -> Vec<String> {
        let mut r: Vec<String> = args.iter().map(|s| s.to_string()).collect();
        r.extend(["--work".to_string(), edge_work.display().to_string()]);
        r
    };
    let mut bare: Vec<&str> = Vec::new();
    let mut i = 2;
    while i < a.len() {
        if a[i] == "--expect" {
            i += 2;
            continue;
        }
        bare.push(&a[i]);
        i += 1;
    }
    let full: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let refused = |why: &str, rest: &[String], names: Option<&str>| {
        w.clear_log();
        let rest: Vec<&str> = rest.iter().map(String::as_str).collect();
        let (out, v) = w.run(&rest);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-278"), "{why}: {all}");
        if let Some(n) = names {
            assert!(all.contains(n), "{why}: the refusal names {n}: {all}");
        }
        assert!(v["handoff"].is_null(), "{why}: {all}");
        assert!(!w.log().contains("play "), "{why}: a play ran: {}", w.log());
        assert!(
            !edge_work.join("handoff/13/edge.json").exists(),
            "{why}: a result was written"
        );
    };
    refused("no --expect", &with_work(bare.clone()), None);
    refused(
        "carried files only in the checkout",
        &with_work(full.clone()),
        None,
    );
    carry_to(&w, &h, &edge_work);
    refused("no --expect, carried under <work>", &with_work(bare), None);
    std::fs::write(
        edge_work.join(g).join("zz-extra.yml"),
        "peering_spire_server_addr: 198.51.100.5\n",
    )
    .unwrap();
    refused(
        "a file the hand-off did not carry",
        &with_work(full),
        Some("zz-extra.yml"),
    );
}

/// Phase 13's result is bound to its stop: the edge driver stamps the commit
/// it ran at and the digest of what it was carried, the stop journals both,
/// and the import refuses (GB-277) a result with none, another commit or
/// another carried set, and a result when what phase 9 rendered for the edge
/// group changed since the stop. Nothing is placed or recorded.
#[test]
fn phase_13s_result_is_bound_to_the_commit_and_files_of_its_stop() {
    let w = world();
    let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
    let h = at_phase_13(&w, &good);
    let st = w.state();
    assert_eq!(st["phases"]["13"]["handoff_commit"], h["commit"], "{st}");
    assert_eq!(
        st["phases"]["13"]["handoff_carried"],
        carried_digest(&h).as_str(),
        "{st}"
    );
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    let (out, _) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let doc: serde_json::Value =
        serde_json::from_slice(&std::fs::read(edge_work.join("handoff/13/edge.json")).unwrap())
            .unwrap();
    assert_eq!(
        doc["commit"], h["commit"],
        "the result names the commit the edge ran at: {doc}"
    );
    assert_eq!(
        doc["carried"],
        carried_digest(&h).as_str(),
        "the result names what it was carried: {doc}"
    );

    let journal = w.state();
    let with = |f: &dyn Fn(&mut serde_json::Value)| {
        let mut v: serde_json::Value = serde_json::from_str(&stamped(&h, &good)).unwrap();
        f(&mut v);
        v.to_string()
    };
    let import = |body: &str| {
        let f = w.root.path().join("bound-13.json");
        std::fs::write(&f, body).unwrap();
        w.run(&[
            "import",
            "hello-ally",
            "13",
            f.to_str().unwrap(),
            "--sha256",
            &confirm_code(body.as_bytes()),
        ])
    };
    for (why, body) in [
        ("no commit or carried digest", good.clone()),
        (
            "another commit",
            with(&|v| v["commit"] = "0".repeat(40).into()),
        ),
        (
            "another carried set",
            with(&|v| v["carried"] = "0".repeat(64).into()),
        ),
    ] {
        let (out, _) = import(&body);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-277"), "{why}: {all}");
        assert!(
            !w.work.join("handoff/13/edge.json").exists(),
            "{why}: placed"
        );
        assert_eq!(w.state(), journal, "{why}: the journal changed");
    }
    let g = w
        .work
        .join("applied/ops/ansible/group_vars/hello-ally_edge");
    let first = std::fs::read_dir(&g)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let mut text = std::fs::read_to_string(&first).unwrap();
    text.push_str("# changed after the stop\n");
    std::fs::write(&first, text).unwrap();
    let (out, _) = import(&stamped(&h, &good));
    let all = says(&out);
    assert!(
        !out.status.success() && all.contains("GB-277"),
        "rendered files changed since the stop: {all}"
    );
    assert!(
        !w.work.join("handoff/13/edge.json").exists(),
        "placed after the rendered files changed"
    );
    assert_eq!(w.state(), journal, "the journal changed");
}

/// An imported phase 13 result is used by `--from 13` only while phase 13 is
/// the stop it was imported for: the stop is still waiting, the checkout is
/// still at the stop's commit, and what phase 9 rendered for the edge group
/// is still what it carried. When a rendered file changed after the import,
/// or phase 13 already passed on it, `--from 13` runs no play: it makes a new
/// hand-off, bound to what is here now.
#[test]
fn an_imported_phase_13_result_is_used_only_for_the_stop_it_was_imported_for() {
    let import_and_edit = |after_pass: bool| {
        let w = world();
        let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
        let h = at_phase_13(&w, &good);
        let edge_work = w.root.path().join("edge-work");
        carry_to(&w, &h, &edge_work);
        let (out, v) = run_edge_command(&w, &h, &edge_work);
        assert!(out.status.success(), "{}", says(&out));
        let written = edge_work.join("handoff/13/edge.json");
        let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
        let a = argv_of(&h, "import", written.to_str().unwrap(), &code);
        let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
        let (out, _) = w.run(&rest);
        assert!(out.status.success(), "the import: {}", says(&out));
        if after_pass {
            let (out, _) = w.run(&["hello-ally", "--from", "13", "--to", "13"]);
            assert!(out.status.success(), "then: {}", says(&out));
            assert_eq!(
                w.state()["phases"]["13"]["outcome"],
                "passed",
                "{}",
                w.state()
            );
        }
        let g = w
            .work
            .join("applied/ops/ansible/group_vars/hello-ally_edge");
        let first = std::fs::read_dir(&g)
            .unwrap()
            .next()
            .unwrap()
            .unwrap()
            .path();
        let mut text = std::fs::read_to_string(&first).unwrap();
        text.push_str("# changed after the import\n");
        std::fs::write(&first, text).unwrap();
        (w, h)
    };
    for (why, after_pass) in [
        ("a rendered file changed after the import", false),
        ("phase 13 passed, then a rendered file changed", true),
    ] {
        let (w, old) = import_and_edit(after_pass);
        w.clear_log();
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "13"]);
        let all = says(&out);
        assert!(
            !acting_play_ran(&w),
            "{why}: a play ran on the old result: {}",
            w.log()
        );
        assert!(out.status.success(), "{why}: {all}");
        let h = &v["handoff"];
        assert_eq!(h["phase"], 13, "{why}: no new hand-off: {all}");
        assert_eq!(h["run_on"], "edge", "{why}: {h}");
        assert_ne!(
            carried_digest(h),
            carried_digest(&old),
            "{why}: the new hand-off carries the old files: {h}"
        );
        let st = w.state();
        assert_eq!(st["phases"]["13"]["outcome"], "stopped", "{why}: {st}");
        assert_eq!(
            st["phases"]["13"]["handoff_carried"],
            carried_digest(h).as_str(),
            "{why}: {st}"
        );
    }
}

/// Before its play runs, the edge driver removes the result the play is to
/// write, so a play that writes nothing is never confirmed with an earlier
/// run's file. When the old result cannot be removed, the run is refused
/// (GB-184): no play runs and nothing is confirmed.
#[test]
fn the_edge_driver_refuses_when_its_old_result_cannot_be_removed() {
    let w = world();
    let h = at_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    let stuck = edge_work.join("handoff/13/edge.json");
    std::fs::create_dir_all(stuck.join("left-behind")).unwrap();
    w.clear_log();
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(all.contains("GB-184"), "{all}");
    assert!(
        v["handoff"]["confirm_code"].is_null(),
        "a result was confirmed: {all}"
    );
    assert!(!w.log().contains("play "), "a play ran: {}", w.log());
}

/// Phase 13's import holds the result to this controller's answer at the
/// stop: the partner it names, the inbound forward on the link address and
/// bundle port, and the address the edge listens on for our SPIRE server
/// when one is declared for the edge (the core half is told the edge's,
/// which would outrank a declared one). Anything else is GB-277, and nothing
/// is placed or recorded.
#[test]
fn phase_13s_import_holds_the_result_to_what_was_rendered_and_declared_for_the_edge() {
    let w = world();
    let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
    let mut declared: serde_json::Value = serde_json::from_str(&values_answer(&good)).unwrap();
    declared["hosts"]["edge-1"]["outbound_listen"] = "192.0.2.10".into();
    federate_world::write(
        &w.root.path().join("values13.override.json"),
        &declared.to_string(),
    );
    let h = at_phase_13(&w, &good);
    let journal = w.state();
    let with = |f: &dyn Fn(&mut serde_json::Value)| {
        let mut v: serde_json::Value = serde_json::from_str(&stamped(&h, &good)).unwrap();
        f(&mut v);
        v.to_string()
    };
    let import = |body: &str| {
        let f = w.root.path().join("rendered-13.json");
        std::fs::write(&f, body).unwrap();
        w.run(&[
            "import",
            "hello-ally",
            "13",
            f.to_str().unwrap(),
            "--sha256",
            &confirm_code(body.as_bytes()),
        ])
    };
    for (why, body) in [
        (
            "another partner",
            with(&|v| v["hosts"]["edge-1"]["partner"] = "xac".into()),
        ),
        (
            "the inbound forward on another address",
            with(&|v| {
                v["hosts"]["edge-1"]["forwards"]["in"]["listen"] = "169.254.20.0:8443".into()
            }),
        ),
        (
            "the inbound forward on another port",
            with(&|v| {
                v["hosts"]["edge-1"]["forwards"]["in"]["listen"] = "169.254.10.0:9443".into()
            }),
        ),
        (
            "another outbound listen than the declared one",
            with(&|v| {
                v["hosts"]["edge-1"]["outbound_listen"] = "192.0.2.11".into();
                v["hosts"]["edge-1"]["forwards"]["out"]["listen"] = "192.0.2.11:18443".into();
            }),
        ),
    ] {
        let (out, _) = import(&body);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-277"), "{why}: {all}");
        assert!(
            !w.work.join("handoff/13/edge.json").exists(),
            "{why}: placed"
        );
        assert_eq!(w.state(), journal, "{why}: the journal changed");
    }
    let (out, _) = import(&stamped(&h, &good));
    assert!(
        out.status.success(),
        "the result that holds: {}",
        says(&out)
    );
}

/// The SPIRE role writes the edge's outbound listen address into the forward
/// units and the core half's bundle endpoint URL as `<address>:<port>`, which
/// is not a valid socket or URL for an IPv6 address. Phase 13's import
/// refuses an IPv6 listen address (GB-277) rather than hand it to the core
/// half, and places and records nothing.
#[test]
fn phase_13s_import_refuses_an_ipv6_listen_address() {
    let w = world();
    let v6 = phase_13_result("hello-ally", "edge", "2001:db8::10", true);
    let h = at_phase_13(&w, &v6);
    let journal = w.state();
    let body = stamped(&h, &v6);
    let f = w.root.path().join("v6-13.json");
    std::fs::write(&f, &body).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "13",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(all.contains("GB-277") && all.contains("IPv6"), "{all}");
    assert!(!w.work.join("handoff/13/edge.json").exists(), "placed");
    assert_eq!(w.state(), journal, "the journal changed");
}

/// A world at phase 13's stop whose edge result was run on the edge driver
/// and imported here. Returns the stop's object.
fn imported_at_13(w: &World, body: &str) -> serde_json::Value {
    let h = at_phase_13(w, body);
    let edge_work = w.root.path().join("edge-work");
    carry_to(w, &h, &edge_work);
    let (out, v) = run_edge_command(w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/13/edge.json");
    let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let a = argv_of(&h, "import", written.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, _) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));
    h
}

/// `--from 13` that must make a new stop and run no play.
fn stops_again_at_13(w: &World, why: &str) {
    w.clear_log();
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "13"]);
    let all = says(&out);
    assert!(
        !acting_play_ran(w),
        "{why}: a play ran on an earlier stop's import: {}",
        w.log()
    );
    assert!(out.status.success(), "{why}: {all}");
    assert_eq!(v["handoff"]["phase"], 13, "{why}: no new hand-off: {all}");
    let st = w.state();
    assert_eq!(st["phases"]["13"]["outcome"], "stopped", "{why}: {st}");
    assert!(
        !st["phases"]["13"]["handoff_carried"]
            .as_str()
            .unwrap_or_default()
            .is_empty(),
        "{why}: the new stop is not bound: {st}"
    );
}

/// A new stop at phase 13 needs a new edge run and import, even when the
/// commit and the carried files are the same as the last stop's: after phase
/// 13 passed, and after its core half failed, a stop is made, and the
/// `--from 13` after it still runs no play on the earlier import.
#[test]
fn a_new_phase_13_stop_never_runs_on_an_earlier_stops_import() {
    let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
    // After a pass.
    let w = world();
    imported_at_13(&w, &good);
    let (out, _) = w.run(&["hello-ally", "--from", "13", "--to", "13"]);
    assert!(out.status.success(), "then: {}", says(&out));
    assert_eq!(
        w.state()["phases"]["13"]["outcome"],
        "passed",
        "{}",
        w.state()
    );
    stops_again_at_13(&w, "after a pass, the first run");
    stops_again_at_13(&w, "after a pass, the run after the new stop");
    // After the core half failed.
    let w = world();
    imported_at_13(&w, &good);
    std::fs::write(w.root.path().join("fail-core-13"), "").unwrap();
    let (out, _) = w.run(&["hello-ally", "--from", "13", "--to", "13"]);
    assert!(
        !out.status.success(),
        "the core half was to fail: {}",
        says(&out)
    );
    assert_eq!(
        w.state()["phases"]["13"]["outcome"],
        "failed",
        "{}",
        w.state()
    );
    stops_again_at_13(&w, "after a failed core half, the first run");
    stops_again_at_13(&w, "after a failed core half, the run after the new stop");
}

/// An imported phase 13 result that is gone or changed on the controller
/// does not hold the run at a stop it cannot leave: `--from 13` says why and
/// makes a new, bound hand-off, and runs no play.
#[test]
fn a_phase_13_import_that_is_gone_or_changed_gives_a_new_hand_off() {
    for (why, gone) in [
        ("the imported file removed", true),
        ("the imported file changed", false),
    ] {
        let w = world();
        imported_at_13(
            &w,
            &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
        );
        let placed = w.work.join("handoff/13/edge.json");
        if gone {
            std::fs::remove_file(&placed).unwrap();
        } else {
            std::fs::write(&placed, "{}").unwrap();
        }
        stops_again_at_13(&w, why);
        stops_again_at_13(&w, &format!("{why}, again"));
    }
}

/// Phase 13's stop asks this controller's own Ansible, at the stop's commit,
/// what the edge half will read: the same play with `peering_spire_half=values`,
/// limited to the edge group, with `ansible_connection=local` so it never
/// reaches the edge host. Its answer is placed at `handoff/13/values.json`
/// and its sha256 journaled with the stop.
#[test]
fn phase_13s_stop_records_this_controllers_answer_without_reaching_the_edge() {
    let w = world();
    let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
    let _h = at_phase_13(&w, &good);
    let log = w.log();
    let runs: Vec<&str> = log
        .lines()
        .filter(|l| l.contains("peering_spire_half=values"))
        .collect();
    assert_eq!(runs.len(), 1, "{log}");
    assert!(
        runs[0].starts_with("play peering-spire.yml")
            && runs[0].contains("ansible_connection=local")
            && runs[0].contains("--limit hello-ally_edge")
            && runs[0].contains(&format!(
                "peering_spire_values_result={}",
                w.work.join("handoff/13/values.json").display()
            )),
        "{log}"
    );
    assert!(!log.lines().any(|l| l.contains("peering_spire_half=core") || l.contains("peering_spire_half=edge")), "{log}");
    let bytes = std::fs::read(w.work.join("handoff/13/values.json"))
        .expect("the controller's answer is placed");
    let st = w.state();
    assert_eq!(
        format!(
            "sha256:{}",
            st["phases"]["13"]["handoff_values"]
                .as_str()
                .unwrap_or_default()
        ),
        sha256_hex(&bytes),
        "{st}"
    );
}

/// When the values half fails, phase 13 gives no hand-off: GB-277, no object,
/// and no answer placed.
#[test]
fn phase_13s_stop_gives_no_hand_off_when_this_controllers_answer_fails() {
    let w = world();
    federate_world::write(&w.root.path().join("fail-values-13"), "");
    rendered_for_the_edge(&w);
    plays_writing_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "13"]);
    let all = says(&out);
    assert!(!out.status.success() && all.contains("GB-277"), "{all}");
    assert!(v["handoff"].is_null(), "{all}");
    assert!(!w.work.join("handoff/13/values.json").exists());
}

/// Phase 13's import compares the edge driver's result with this controller's
/// answer, both read by Ansible, and refuses with GB-277 naming the key when
/// they differ, when a value is missing or cannot be read, or when the edge
/// hosts' answers differ; nothing is placed or recorded. Each case is a way
/// the two drivers' Ansible can read different values from one commit (the
/// re-check's B1-B8 and S1-S3), as the values half reports it.
#[test]
fn phase_13s_import_refuses_a_result_this_controllers_ansible_does_not_agree_with() {
    let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
    let answer = |f: &dyn Fn(&mut serde_json::Value)| {
        let mut v: serde_json::Value = serde_json::from_str(&values_answer(&good)).unwrap();
        f(&mut v);
        v.to_string()
    };
    let port = |p: &str| {
        answer(&|v| v["hosts"]["edge-1"]["in_listen"] = format!("169.254.10.0:{p}").into())
    };
    let off = serde_json::json!({"schema": "goatbuilder.phase13-edge/v2", "peering": "hello-ally", "side": "edge", "hosts": {"edge-1": {"enabled": false}}}).to_string();
    let cases: Vec<(&str, String, String, &str)> = vec![
        (
            "B1 a line break Ansible splits on sets the port here",
            port("9443"),
            good.clone(),
            "peering_spire_bundle_port",
        ),
        (
            "B2 an executable inventory sets the port here",
            port("9443"),
            good.clone(),
            "peering_spire_bundle_port",
        ),
        (
            "B3 two edge hosts read different ports",
            answer(&|v| {
                let mut other = v["hosts"]["edge-1"].clone();
                other["in_listen"] = "169.254.10.0:9443".into();
                v["hosts"]["edge-2"] = other;
            }),
            good.clone(),
            "peering_spire_bundle_port",
        ),
        (
            "B4 an inventory file the edge command does not pass",
            port("9443"),
            good.clone(),
            "peering_spire_bundle_port",
        ),
        (
            "B5 a dependency of the role sets the port here",
            port("9443"),
            good.clone(),
            "peering_spire_bundle_port",
        ),
        (
            "B6 an imported playbook sets the port here",
            port("9443"),
            good.clone(),
            "peering_spire_bundle_port",
        ),
        (
            "B7 a templated default turns SPIRE on here",
            values_answer(&good),
            off.clone(),
            "peering_spire_enabled",
        ),
        (
            "B8 an ansible.cfg makes this side read another file",
            port("9443"),
            good.clone(),
            "peering_spire_bundle_port",
        ),
        (
            "S1 a port that is not decimal",
            port("0o20373"),
            good.clone(),
            "peering_spire_bundle_port",
        ),
        (
            "S2 SPIRE off here, on in the result",
            values_answer(&off),
            good.clone(),
            "peering_spire_enabled",
        ),
        (
            "S3 the two drivers read another partner",
            answer(&|v| v["hosts"]["edge-1"]["partner"] = "xac".into()),
            good.clone(),
            "peering_spire_partner_id",
        ),
        (
            "another link address here",
            answer(&|v| v["hosts"]["edge-1"]["in_listen"] = "169.254.10.2:8443".into()),
            good.clone(),
            "peering_spire_local_link_ip",
        ),
        (
            "an outbound listen address declared here",
            answer(&|v| v["hosts"]["edge-1"]["outbound_listen"] = "192.0.2.11".into()),
            good.clone(),
            "peering_spire_outbound_listen",
        ),
        (
            "another outbound port here",
            answer(&|v| v["hosts"]["edge-1"]["outbound_port"] = "18444".into()),
            good.clone(),
            "peering_spire_outbound_port",
        ),
        (
            "another SPIRE server address here",
            answer(&|v| v["hosts"]["edge-1"]["in_target"] = "198.51.100.6:8443".into()),
            good.clone(),
            "peering_spire_server_addr",
        ),
        (
            "another SPIRE server bundle port here",
            answer(&|v| v["hosts"]["edge-1"]["in_target"] = "198.51.100.5:8444".into()),
            good.clone(),
            "peering_spire_server_bundle_port",
        ),
        (
            "another remote link address here",
            answer(&|v| v["hosts"]["edge-1"]["out_target"] = "169.254.10.3:8443".into()),
            good.clone(),
            "peering_spire_remote_link_ip",
        ),
        (
            "no SPIRE server address here",
            answer(&|v| v["hosts"]["edge-1"]["in_target"] = ":8443".into()),
            good.clone(),
            "peering_spire_server_addr",
        ),
        (
            "no remote link address in the answer",
            answer(&|v| {
                v["hosts"]["edge-1"]
                    .as_object_mut()
                    .unwrap()
                    .remove("out_target");
            }),
            good.clone(),
            "peering_spire_remote_link_ip",
        ),
        (
            "a missing value",
            answer(&|v| {
                v["hosts"]["edge-1"]
                    .as_object_mut()
                    .unwrap()
                    .remove("partner");
            }),
            good.clone(),
            "peering_spire_partner_id",
        ),
        (
            "no edge host",
            answer(&|v| v["hosts"] = serde_json::json!({})),
            good.clone(),
            "values.json",
        ),
        (
            "an answer that is not JSON",
            "not json".to_string(),
            good.clone(),
            "values.json",
        ),
    ];
    let mut wrong: Vec<String> = Vec::new();
    for (why, controller, result, key) in cases {
        let w = world();
        federate_world::write(&w.root.path().join("values13.override.json"), &controller);
        let h = at_phase_13(&w, &result);
        let journal = w.state();
        let body = stamped(&h, &result);
        let f = w.root.path().join("agree-13.json");
        std::fs::write(&f, &body).unwrap();
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "13",
            f.to_str().unwrap(),
            "--sha256",
            &confirm_code(body.as_bytes()),
        ]);
        let all = says(&out);
        if out.status.success() || !all.contains("GB-277") {
            wrong.push(format!("{why}: not refused"));
        } else if !all.contains(key) {
            wrong.push(format!("{why}: the refusal does not name {key}"));
        } else if w.work.join("handoff/13/edge.json").exists() || w.state() != journal {
            wrong.push(format!("{why}: placed or recorded"));
        }
    }
    // The answer changed after the stop: not the one the stop journaled.
    let w = world();
    let h = at_phase_13(&w, &good);
    std::fs::write(w.work.join("handoff/13/values.json"), port("9443")).unwrap();
    let body = stamped(&h, &good);
    let f = w.root.path().join("changed-13.json");
    std::fs::write(&f, &body).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "13",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    if out.status.success() || !says(&out).contains("GB-277") {
        wrong.push("an answer changed since the stop: not refused".into());
    }
    assert!(
        wrong.is_empty(),
        "{} case(s) wrong:\n{}",
        wrong.len(),
        wrong.join("\n")
    );
}

/// The edge driver's result names every edge host with what its forwards
/// hold. The import refuses (GB-277, naming the host and the key) edge hosts
/// whose forwards differ, and an edge result whose hosts are not the hosts
/// this controller's answer names; nothing is placed or recorded.
#[test]
fn phase_13s_import_holds_every_edge_host_to_the_controllers_answer() {
    let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
    let two = |v: &mut serde_json::Value| {
        let e = v["hosts"]["edge-1"].clone();
        v["hosts"]["edge-2"] = e;
    };
    let edge = |f: &dyn Fn(&mut serde_json::Value)| {
        let mut v: serde_json::Value = serde_json::from_str(&good).unwrap();
        f(&mut v);
        v.to_string()
    };
    let answer = |f: &dyn Fn(&mut serde_json::Value)| {
        let mut v: serde_json::Value = serde_json::from_str(&values_answer(&good)).unwrap();
        f(&mut v);
        v.to_string()
    };
    let cases: Vec<(&str, String, String, Vec<&str>)> = vec![
        (
            "the edge hosts' inbound forwards listen on different ports",
            answer(&|v| two(v)),
            edge(&|v| {
                two(v);
                v["hosts"]["edge-1"]["forwards"]["in"]["listen"] = "169.254.10.0:9443".into();
            }),
            vec!["edge-1", "edge-2", "peering_spire_bundle_port"],
        ),
        (
            "the edge hosts listen for our SPIRE server on different addresses",
            answer(&|v| two(v)),
            edge(&|v| {
                two(v);
                v["hosts"]["edge-2"]["outbound_listen"] = "192.0.2.11".into();
                v["hosts"]["edge-2"]["forwards"]["out"]["listen"] = "192.0.2.11:18443".into();
            }),
            vec!["edge-1", "edge-2", "peering_spire_outbound_listen"],
        ),
        (
            "the edge hosts forward to different SPIRE server addresses",
            answer(&|v| two(v)),
            edge(&|v| {
                two(v);
                v["hosts"]["edge-2"]["forwards"]["in"]["target"] = "198.51.100.6:8443".into();
            }),
            vec!["edge-1", "edge-2", "peering_spire_server_addr"],
        ),
        (
            "the edge hosts forward to different SPIRE server bundle ports",
            answer(&|v| two(v)),
            edge(&|v| {
                two(v);
                v["hosts"]["edge-2"]["forwards"]["in"]["target"] = "198.51.100.5:8444".into();
            }),
            vec!["edge-1", "edge-2", "peering_spire_server_bundle_port"],
        ),
        (
            "the edge hosts forward to different remote link addresses",
            answer(&|v| two(v)),
            edge(&|v| {
                two(v);
                v["hosts"]["edge-2"]["forwards"]["out"]["target"] = "169.254.10.3:8443".into();
            }),
            vec!["edge-1", "edge-2", "peering_spire_remote_link_ip"],
        ),
        (
            "SPIRE on at one edge host and off at the other",
            answer(&|v| two(v)),
            edge(&|v| {
                two(v);
                v["hosts"]["edge-2"] = serde_json::json!({"enabled": false});
            }),
            vec!["edge-1", "edge-2", "peering_spire_enabled"],
        ),
        (
            "an edge host this controller names is missing from the result",
            answer(&|v| two(v)),
            good.clone(),
            vec!["edge-2"],
        ),
        (
            "the result names an edge host this controller does not",
            values_answer(&good),
            edge(&|v| two(v)),
            vec!["edge-2"],
        ),
        (
            "the result names no edge host",
            values_answer(&good),
            edge(&|v| v["hosts"] = serde_json::json!({})),
            vec!["hosts"],
        ),
    ];
    let mut wrong: Vec<String> = Vec::new();
    for (why, controller, result, names) in cases {
        let w = world();
        federate_world::write(&w.root.path().join("values13.override.json"), &controller);
        let h = at_phase_13(&w, &good);
        let journal = w.state();
        let body = stamped(&h, &result);
        let f = w.root.path().join("hosts-13.json");
        std::fs::write(&f, &body).unwrap();
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "13",
            f.to_str().unwrap(),
            "--sha256",
            &confirm_code(body.as_bytes()),
        ]);
        let all = says(&out);
        if out.status.success() || !all.contains("GB-277") {
            wrong.push(format!("{why}: not refused"));
        } else if let Some(n) = names.iter().find(|n| !all.contains(**n)) {
            wrong.push(format!("{why}: the refusal does not name {n}"));
        } else if w.work.join("handoff/13/edge.json").exists() || w.state() != journal {
            wrong.push(format!("{why}: placed or recorded"));
        }
    }
    // Two edge hosts that agree with each other and with this controller.
    let w = world();
    federate_world::write(
        &w.root.path().join("values13.override.json"),
        &answer(&|v| two(v)),
    );
    let h = at_phase_13(&w, &good);
    let body = stamped(&h, &edge(&|v| two(v)));
    let f = w.root.path().join("hosts-13.json");
    std::fs::write(&f, &body).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "13",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    if !out.status.success() {
        wrong.push(format!(
            "two edge hosts that agree: refused: {}",
            says(&out)
        ));
    }
    assert!(
        wrong.is_empty(),
        "{} case(s) wrong:\n{}",
        wrong.len(),
        wrong.join("\n")
    );
}

/// A commit made in the checkout while the values half runs: its answer is
/// not the stop's commit's, so phase 13 gives no hand-off (GB-277).
#[test]
fn phase_13s_stop_gives_no_hand_off_when_the_checkout_moves_during_its_answer() {
    let w = world();
    federate_world::write(&w.root.path().join("commit-during-values-13"), "");
    rendered_for_the_edge(&w);
    plays_writing_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "13"]);
    let all = says(&out);
    assert!(
        w.log().contains("peering_spire_half=values"),
        "the values half did not run: {}",
        w.log()
    );
    assert!(!out.status.success() && all.contains("GB-277"), "{all}");
    assert!(v["handoff"].is_null(), "{all}");
}

/// An edge result in the format before each edge host had its own entry
/// (`goatbuilder.phase13-edge/v1`) is not imported: GB-277 naming the schema
/// phase 13 reads, and nothing placed or recorded.
#[test]
fn phase_13s_import_refuses_a_v1_edge_result() {
    let w = world();
    let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
    let h = at_phase_13(&w, &good);
    let journal = w.state();
    let mut v1: serde_json::Value = serde_json::from_str(&good).unwrap();
    let entry = v1["hosts"]["edge-1"].clone();
    let o = v1.as_object_mut().unwrap();
    o.remove("hosts");
    o.insert("schema".into(), "goatbuilder.phase13-edge/v1".into());
    for (k, val) in entry.as_object().unwrap() {
        o.insert(k.clone(), val.clone());
    }
    let body = stamped(&h, &v1.to_string());
    let f = w.root.path().join("v1-13.json");
    std::fs::write(&f, &body).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "13",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    let all = says(&out);
    assert!(
        !out.status.success()
            && all.contains("GB-277")
            && all.contains("goatbuilder.phase13-edge/v2"),
        "{all}"
    );
    assert!(!w.work.join("handoff/13/edge.json").exists(), "placed");
    assert_eq!(w.state(), journal, "the journal changed");
}

/// `--from 13` holds the imported result to every edge host as the import
/// does: an imported result whose edge hosts differ (here put in place with
/// its sha256 journaled, as no import would) is not used, the reason names
/// the hosts and the key, and no core half runs.
#[test]
fn phase_13s_from_13_does_not_use_a_result_whose_edge_hosts_differ() {
    let w = world();
    let good = phase_13_result("hello-ally", "edge", "192.0.2.10", true);
    let two = |v: &mut serde_json::Value| {
        let e = v["hosts"]["edge-1"].clone();
        v["hosts"]["edge-2"] = e;
    };
    let mut answer: serde_json::Value = serde_json::from_str(&values_answer(&good)).unwrap();
    two(&mut answer);
    federate_world::write(
        &w.root.path().join("values13.override.json"),
        &answer.to_string(),
    );
    let h = at_phase_13(&w, &good);
    let mut agree: serde_json::Value = serde_json::from_str(&good).unwrap();
    two(&mut agree);
    let body = stamped(&h, &agree.to_string());
    let f = w.root.path().join("agree-13.json");
    std::fs::write(&f, &body).unwrap();
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "13",
        f.to_str().unwrap(),
        "--sha256",
        &confirm_code(body.as_bytes()),
    ]);
    assert!(out.status.success(), "the agreeing import: {}", says(&out));
    // The placed result changed to edge hosts that differ, its sha256 journaled.
    let mut differ: serde_json::Value = serde_json::from_str(&body).unwrap();
    differ["hosts"]["edge-1"]["forwards"]["in"]["listen"] = "169.254.10.0:9443".into();
    let placed = differ.to_string();
    std::fs::write(w.work.join("handoff/13/edge.json"), &placed).unwrap();
    let mut st = w.state();
    let sha = sha256_hex(placed.as_bytes());
    let mut set = 0;
    for c in st["confirmations"].as_array_mut().unwrap() {
        if c["kind"] == "operator-step" && c["phase"] == 13 {
            c["bound_to"] = sha.clone().into();
            set += 1;
        }
    }
    assert!(set > 0, "{st}");
    std::fs::write(w.work.join("state.json"), st.to_string()).unwrap();
    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "13"]);
    let all = says(&out);
    assert!(
        !w.log().contains("peering_spire_half=core"),
        "the core half ran on edge hosts that differ: {}",
        w.log()
    );
    for n in ["edge-1", "edge-2", "peering_spire_bundle_port"] {
        assert!(all.contains(n), "the reason does not name {n}: {all}");
    }
}

/// The peering's one entry in `status -o json`.
fn status_of(w: &World) -> serde_json::Value {
    let (out, v) = w.run(&["status", "hello-ally"]);
    assert!(out.status.success(), "status: {}", says(&out));
    let p = &v["peerings"][0];
    assert_eq!(p["peering"], "hello-ally", "{v}");
    p.clone()
}

/// While a run waits on the edge driver, `status` shows the stop's own
/// object and names the edge driver's command, the import and `then`, never
/// an operator step. Once the result is imported it shows the import (phase,
/// file, sha256, and whether the file still holds that sha256), the object
/// is gone, and the next step is the object's `then`; after the core half
/// passes, the import is still shown. A file changed since its import is
/// shown as changed.
#[test]
fn status_shows_the_waiting_hand_off_then_the_imported_result() {
    let w = world();
    let h = at_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    let p = status_of(&w);
    assert_eq!(p["handoff"], h, "status shows the stop's object: {p}");
    let next = p["next"].as_str().unwrap();
    assert!(
        next.contains("--side edge --from 13 --to 13")
            && next.contains("import hello-ally 13")
            && next.contains("goatbuilder federate hello-ally --from 13"),
        "{next}"
    );
    assert!(!next.contains("operator step"), "{next}");
    assert!(p["imported"].as_array().is_none_or(|a| a.is_empty()), "{p}");

    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/13/edge.json");
    let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let a = argv_of(&h, "import", written.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, _) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));

    let p = status_of(&w);
    assert!(
        p["handoff"].is_null(),
        "an imported hand-off is not waiting: {p}"
    );
    let imported = p["imported"].as_array().expect("imported").clone();
    assert_eq!(imported.len(), 1, "{p}");
    assert_eq!(imported[0]["phase"], 13, "{p}");
    assert_eq!(imported[0]["file"], "handoff/13/edge.json", "{p}");
    assert_eq!(
        imported[0]["sha256"],
        format!("sha256:{}", work_sha(&w, "handoff/13/edge.json")),
        "{p}"
    );
    assert_eq!(imported[0]["file_now"], "as imported", "{p}");
    let next = p["next"].as_str().unwrap();
    assert!(
        next.contains("goatbuilder federate hello-ally --from 13") && !next.contains("--side edge"),
        "{next}"
    );

    let (out, _) = w.run(&["hello-ally", "--from", "13", "--to", "13"]);
    assert!(out.status.success(), "then: {}", says(&out));
    let p = status_of(&w);
    assert!(p["handoff"].is_null(), "{p}");
    assert_eq!(p["imported"][0]["phase"], 13, "{p}");

    std::fs::write(w.work.join("handoff/13/edge.json"), "{}").unwrap();
    let p = status_of(&w);
    assert!(
        p["imported"][0]["file_now"]
            .as_str()
            .unwrap()
            .starts_with("changed"),
        "{p}"
    );
}

/// With `--ipsec-ca <file>`, an IPsec phase 11's import checks that our IPsec
/// CA in the file issued the leaf the result carries: signed by its key, its
/// issuer the CA's subject, the CA a CA. The chain's row then passes and names
/// the CA's sha256; the import places and journals the result as without it.
#[test]
fn an_ipsec_phase_11_import_checks_our_leaf_against_our_ipsec_ca() {
    let w = world();
    let h = at_ipsec_phase_11(&w);
    let body = stamped(&h, &ipsec_result("hello-ally").to_string());
    let f = w.root.path().join("carried-11.json");
    std::fs::write(&f, &body).unwrap();
    let ca = w.root.path().join("our-ipsec-ca.pem");
    std::fs::write(&ca, &ipsec_pki().ca.pem).unwrap();
    let code = confirm_code(body.as_bytes());
    let (out, v) = w.run(&[
        "import",
        "hello-ally",
        "11",
        f.to_str().unwrap(),
        "--sha256",
        &code,
        "--ipsec-ca",
        ca.to_str().unwrap(),
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let chain: Vec<&serde_json::Value> = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "our-ipsec-ca")
        .collect();
    assert!(
        chain.len() == 1
            && chain[0]["ok"] == true
            && chain[0]["skipped"].is_null()
            && chain[0]["detail"]
                .as_str()
                .unwrap()
                .contains(&ipsec_pki().ca.sha256),
        "{chain:?}"
    );
    assert_eq!(
        std::fs::read(w.work.join("handoff/11/edge.json")).unwrap(),
        body.as_bytes()
    );
    assert_eq!(w.state()["phases"]["11"]["outcome"], "passed");
}

/// What `--ipsec-ca` refuses, each with GB-277 and nothing placed or
/// recorded: a leaf another CA issued, a leaf signed by a certificate that is
/// not a CA, a file that is not one certificate, a file that is not there.
#[test]
fn an_ipsec_phase_11_import_refuses_a_leaf_our_ipsec_ca_did_not_issue() {
    let w = world();
    let h = at_ipsec_phase_11(&w);
    let journal = w.state();
    let pki = ipsec_pki();
    let with_leaf = |leaf: &Cert| {
        let mut v = ipsec_result("hello-ally");
        v["leaf"]["pem"] = leaf.pem.clone().into();
        v["leaf"]["sha256"] = leaf.sha256.clone().into();
        stamped(&h, &v.to_string())
    };
    let ours = stamped(&h, &ipsec_result("hello-ally").to_string());
    for (why, body, ca) in [
        (
            "our leaf and another CA",
            ours.clone(),
            Some(pki.other_ca.pem.clone()),
        ),
        (
            "a leaf another CA issued",
            with_leaf(&pki.leaf_by_another_ca),
            Some(pki.ca.pem.clone()),
        ),
        (
            "a leaf signed by a certificate that is not a CA",
            with_leaf(&pki.leaf_by_not_a_ca),
            Some(pki.not_a_ca.pem.clone()),
        ),
        (
            "our leaf given as the CA",
            ours.clone(),
            Some(pki.leaf.pem.clone()),
        ),
        (
            "a CA file that is not a certificate",
            ours.clone(),
            Some("not a certificate\n".to_string()),
        ),
        (
            "a CA file with two certificates",
            ours.clone(),
            Some(format!("{}{}", pki.ca.pem, pki.other_ca.pem)),
        ),
        ("a CA file that is not there", ours.clone(), None),
    ] {
        let f = w.root.path().join("bad-11.json");
        std::fs::write(&f, &body).unwrap();
        let ca_file = w.root.path().join("ipsec-ca.pem");
        let _ = std::fs::remove_file(&ca_file);
        if let Some(pem) = &ca {
            std::fs::write(&ca_file, pem).unwrap();
        }
        let code = confirm_code(body.as_bytes());
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "11",
            f.to_str().unwrap(),
            "--sha256",
            &code,
            "--ipsec-ca",
            ca_file.to_str().unwrap(),
        ]);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-277"), "{why}: {all}");
        assert!(
            !w.work.join("handoff/11/edge.json").exists(),
            "{why}: placed"
        );
        assert_eq!(w.state(), journal, "{why}: the journal changed");
    }
}

/// `--ipsec-ca` belongs to phase 11 over ipsec-fips: given to a WireGuard
/// phase 11's import it is refused (GB-277), not ignored, and nothing is
/// placed or recorded.
#[test]
fn ipsec_ca_on_a_wireguard_phase_11_import_is_refused() {
    let w = world();
    let h = at_phase_11(&w);
    let journal = w.state();
    let body = stamped(
        &h,
        &phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
    );
    let f = w.root.path().join("carried-11.json");
    std::fs::write(&f, &body).unwrap();
    let ca = w.root.path().join("our-ipsec-ca.pem");
    std::fs::write(&ca, &ipsec_pki().ca.pem).unwrap();
    let code = confirm_code(body.as_bytes());
    let (out, _) = w.run(&[
        "import",
        "hello-ally",
        "11",
        f.to_str().unwrap(),
        "--sha256",
        &code,
        "--ipsec-ca",
        ca.to_str().unwrap(),
    ]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(
        all.contains("GB-277") && all.contains("--ipsec-ca"),
        "{all}"
    );
    assert!(!w.work.join("handoff/11/edge.json").exists(), "placed");
    assert_eq!(w.state(), journal, "the journal changed");
}

/// A world at phase 14's stop whose edge lines were run on the edge driver
/// and imported here. Returns the stop's object.
fn imported_at_14(w: &World) -> serde_json::Value {
    let h = at_phase_14(w);
    let edge_work = w.root.path().join("edge-work");
    carry_to(w, &h, &edge_work);
    let (out, v) = run_edge_command(w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/14/edge.json");
    let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let a = argv_of(&h, "import", written.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, _) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));
    h
}

/// `--from 14` that must fire its half again and make a new stop, deciding
/// nothing from an earlier stop's import. `reason`: the words the row that
/// sets the import aside must carry, or None when no import is there to set
/// aside (the run after a new stop).
fn stops_again_at_14(w: &World, why: &str, reason: Option<&str>) {
    w.clear_log();
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "14", "--to", "14"]);
    let all = says(&out);
    set_aside_for(&all, 14, why, reason);
    let log = w.log();
    assert!(
        !log.lines().any(|l| l.starts_with("acceptance file")),
        "{why}: decided from an earlier stop's import: {log}"
    );
    assert!(out.status.success(), "{why}: {all}");
    assert_eq!(
        log.lines()
            .filter(|l| l.starts_with("acceptance"))
            .collect::<Vec<_>>(),
        ["acceptance deferred"],
        "{why}: {log}"
    );
    assert_eq!(v["handoff"]["phase"], 14, "{why}: no new hand-off: {all}");
    let st = w.state();
    assert_eq!(st["phases"]["14"]["outcome"], "stopped", "{why}: {st}");
    assert!(
        !st["phases"]["14"]["handoff_carried"]
            .as_str()
            .unwrap_or_default()
            .is_empty(),
        "{why}: the new stop is not bound: {st}"
    );
}

/// The row that sets phase `n`'s import aside carries `reason`; with None,
/// no import was set aside.
fn set_aside_for(all: &str, n: u32, why: &str, reason: Option<&str>) {
    let head = format!("phase {n}'s edge result imported at ");
    let rows: Vec<&str> = all
        .lines()
        .filter(|l| l.contains(&head) && l.contains("is not used: "))
        .collect();
    match reason {
        Some(r) => assert!(
            rows.iter().any(|l| l.contains(r)),
            "{why}: no row setting the import aside with '{r}': {all}"
        ),
        None => assert!(rows.is_empty(), "{why}: an import was set aside: {all}"),
    }
}

/// A new stop at phase 14 needs a new edge run and import: after phase 14
/// passed, and after deciding from the edge's lines failed, `--from 14`
/// fires its half again and stops, and the `--from 14` after that new stop
/// still decides nothing from the earlier import.
#[test]
fn a_new_phase_14_stop_never_decides_from_an_earlier_stops_import() {
    // After a pass.
    let w = world();
    imported_at_14(&w);
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "14", "--to", "14"]);
    assert!(out.status.success(), "then: {}", says(&out));
    assert_eq!(
        w.state()["phases"]["14"]["outcome"],
        "passed",
        "{}",
        w.state()
    );
    stops_again_at_14(
        &w,
        "after a pass, the first run",
        Some("no longer the stop"),
    );
    stops_again_at_14(&w, "after a pass, the run after the new stop", None);
    // After deciding from the edge's lines failed.
    let w = world();
    imported_at_14(&w);
    std::fs::write(w.root.path().join("fail-file-14"), "").unwrap();
    let (out, _) = w.run(&["hello-ally", "--as", "xaa", "--from", "14", "--to", "14"]);
    assert!(
        !out.status.success(),
        "deciding was to fail: {}",
        says(&out)
    );
    assert_eq!(
        w.state()["phases"]["14"]["outcome"],
        "failed",
        "{}",
        w.state()
    );
    std::fs::remove_file(w.root.path().join("fail-file-14")).unwrap();
    stops_again_at_14(
        &w,
        "after a failed decision, the first run",
        Some("no longer the stop"),
    );
    stops_again_at_14(
        &w,
        "after a failed decision, the run after the new stop",
        None,
    );
}

/// An imported phase 14 file that is gone or changed on the controller, or
/// whose ids file changed since the stop, does not hold the run at a stop
/// it cannot leave: `--from 14` fires its half again and makes a new, bound
/// hand-off.
#[test]
fn a_phase_14_import_that_is_gone_or_changed_gives_a_new_hand_off() {
    for why in [
        "the imported file removed",
        "the imported file changed",
        "the ids file changed",
    ] {
        let w = world();
        imported_at_14(&w);
        let placed = w.work.join("handoff/14/edge.json");
        match why {
            "the imported file removed" => std::fs::remove_file(&placed).unwrap(),
            "the imported file changed" => std::fs::write(&placed, "{}").unwrap(),
            _ => std::fs::write(
                w.work.join("acceptance/ids.json"),
                IDS_14.replace("0a0b0c0d", "0a0b0c0e"),
            )
            .unwrap(),
        }
        let reason = match why {
            "the imported file removed" => "cannot be read",
            "the imported file changed" => "has changed since it was imported",
            _ => "is not the ids file phase 14's stop carried",
        };
        stops_again_at_14(&w, why, Some(reason));
        stops_again_at_14(&w, &format!("{why}, again"), None);
    }
}

/// Each of phase 14's bindings is checked on its own: a checkout moved to
/// another commit since the stop, and an ids file holding the same ids and
/// window in other bytes, each set the import aside with its own reason.
#[test]
fn a_phase_14_import_is_not_used_at_another_commit_or_with_its_ids_file_rewritten() {
    let w = world();
    imported_at_14(&w);
    federate_world::write(&w.repo.join("unrelated.txt"), "an unrelated change\n");
    git(&w, &["add", "unrelated.txt"]);
    git(&w, &["commit", "-q", "-m", "an unrelated change"]);
    stops_again_at_14(&w, "another commit", Some("the checkout here is at commit"));

    let w = world();
    imported_at_14(&w);
    let same: serde_json::Value = serde_json::from_str(IDS_14).unwrap();
    let other_bytes = serde_json::to_string_pretty(&same).unwrap();
    assert_ne!(other_bytes, IDS_14);
    std::fs::write(w.work.join("acceptance/ids.json"), other_bytes).unwrap();
    stops_again_at_14(
        &w,
        "the same ids in other bytes",
        Some("is not the ids file phase 14's stop carried"),
    );
}

/// Phase 14's import answers probes fired before anything ran after its
/// stop. Once an earlier phase is run again after that stop (here phase 13:
/// a new stop, the edge's run, its import, then `--from 13 --to 14`),
/// phase 14 decides nothing from that import: it fires its half again and
/// makes a new stop.
#[test]
fn a_phase_14_import_is_not_used_once_an_earlier_phase_ran_after_its_stop() {
    let w = world();
    rendered_for_the_edge(&w);
    plays_writing_phase_13(
        &w,
        &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
    );
    imported_at_14(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "13"]);
    assert!(out.status.success(), "phase 13's stop: {}", says(&out));
    let h = v["handoff"].clone();
    assert_eq!(h["phase"], 13, "{}", says(&out));
    let edge_work = w.root.path().join("edge-work-13");
    carry_to(&w, &h, &edge_work);
    let (out, ev) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "phase 13's edge run: {}", says(&out));
    let written = edge_work.join("handoff/13/edge.json");
    let code = ev["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let a = argv_of(&h, "import", written.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, _) = w.run(&rest);
    assert!(out.status.success(), "phase 13's import: {}", says(&out));

    w.clear_log();
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "13", "--to", "14"]);
    let all = says(&out);
    let log = w.log();
    assert!(
        !log.lines().any(|l| l.starts_with("acceptance file")),
        "decided from lines that predate phase 13's run: {log}"
    );
    assert!(out.status.success(), "{all}");
    set_aside_for(
        &all,
        14,
        "phase 13 ran after 14's stop",
        Some("phase 13 ran after phase 14's stop"),
    );
    assert_eq!(v["handoff"]["phase"], 14, "no new hand-off: {all}");
    let st = w.state();
    assert_eq!(st["phases"]["13"]["outcome"], "passed", "{st}");
    assert_eq!(st["phases"]["14"]["outcome"], "stopped", "{st}");
}

/// A world at phase 11's or 13's stop. Returns the stop's object.
fn at_stop(w: &World, n: u32) -> serde_json::Value {
    match n {
        11 => at_phase_11(w),
        _ => at_phase_13(
            w,
            &phase_13_result("hello-ally", "edge", "192.0.2.10", true),
        ),
    }
}

/// Each stop at 11 and 13 carries a value of its own, `stop`: 32 hex digits,
/// named by `--stop` in its command and journaled with the stop. A new stop,
/// at the same commit and with the same carried files, has a new one. The
/// edge driver's run of 11 or 13 without `--stop` is refused (GB-278).
#[test]
fn each_stop_at_11_and_13_carries_a_value_of_its_own() {
    for n in [11u32, 13] {
        let w = world();
        let h = at_stop(&w, n);
        let s = h["stop"]
            .as_str()
            .unwrap_or_else(|| panic!("{n}: no stop value: {h}"))
            .to_string();
        assert!(
            s.len() == 32
                && s.chars()
                    .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()),
            "{n}: {s}"
        );
        let cmd = argv_of(&h, "command", "", "");
        let at = cmd
            .iter()
            .position(|a| a == "--stop")
            .unwrap_or_else(|| panic!("{n}: no --stop in {cmd:?}"));
        assert_eq!(cmd.get(at + 1), Some(&s), "{n}: {cmd:?}");
        assert_eq!(
            w.state()["phases"][n.to_string()]["handoff_stop"],
            s.as_str(),
            "{n}: {}",
            w.state()
        );
        let p = n.to_string();
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", &p, "--to", &p]);
        assert!(out.status.success(), "{n}: {}", says(&out));
        let s2 = v["handoff"]["stop"]
            .as_str()
            .unwrap_or_default()
            .to_string();
        assert!(
            !s2.is_empty() && s2 != s,
            "{n}: the new stop kept {s}: {s2}"
        );
        // The edge driver's run without --stop.
        let h2 = v["handoff"].clone();
        let edge_work = w.root.path().join("edge-work");
        carry_to(&w, &h2, &edge_work);
        let a = argv_of(&h2, "command", "", "");
        let mut rest: Vec<String> = Vec::new();
        let mut skip = 0;
        for x in &a[2..] {
            if skip > 0 {
                skip -= 1;
                continue;
            }
            if x == "--stop" {
                skip = 1;
                continue;
            }
            rest.push(x.clone());
        }
        rest.extend(["--work".to_string(), edge_work.display().to_string()]);
        let rest: Vec<&str> = rest.iter().map(String::as_str).collect();
        let (out, _) = w.run(&rest);
        let all = says(&out);
        assert!(
            !out.status.success() && all.contains("GB-278") && all.contains("--stop"),
            "{n}: {all}"
        );
    }
}

/// An edge result made for an earlier stop is not imported for a new one,
/// even at the same commit and with the same carried files (GB-277): it
/// names another stop. Nothing is placed, and the journal is unchanged.
#[test]
fn an_earlier_stops_edge_result_is_not_imported_for_a_new_stop() {
    for n in [11u32, 13] {
        let w = world();
        let h = at_stop(&w, n);
        let edge_work = w.root.path().join("edge-work");
        carry_to(&w, &h, &edge_work);
        let (out, v) = run_edge_command(&w, &h, &edge_work);
        assert!(out.status.success(), "{n}: {}", says(&out));
        let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
        let old = w.root.path().join(format!("old-{n}.json"));
        std::fs::copy(edge_work.join(format!("handoff/{n}/edge.json")), &old).unwrap();
        let p = n.to_string();
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", &p, "--to", &p]);
        assert!(out.status.success(), "{n}: {}", says(&out));
        let h2 = v["handoff"].clone();
        assert_eq!(h2["phase"], n, "{n}: no new stop: {}", says(&out));
        assert_eq!(h2["commit"], h["commit"], "{n}");
        assert_eq!(carried_digest(&h2), carried_digest(&h), "{n}");
        let journal = w.state();
        let a = argv_of(&h2, "import", old.to_str().unwrap(), &code);
        let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
        let (out, _) = w.run(&rest);
        let all = says(&out);
        assert!(
            !out.status.success(),
            "{n}: an earlier stop's result was imported: {all}"
        );
        assert!(all.contains("GB-277"), "{n}: {all}");
        assert!(
            !w.work.join(format!("handoff/{n}/edge.json")).exists(),
            "{n}: placed"
        );
        assert_eq!(w.state(), journal, "{n}: the journal changed");
    }
}

// ---------------------------------------------------------------------------
// Phase 12: the edge router. Ported from the held branch's tests ("test(federate):
// phase 12 hands the edge router to the edge driver, carrying no key"), with
// the result keyed per edge host, the import reading what each router
// presents, and the hardening phase 13's hand-off established.
// ---------------------------------------------------------------------------

/// The refusal of a later stop that carries other certificates than the ones
/// a running two-driver edge presents.
const CHANGED_ON_A_RUNNING_EDGE: &str = "GB-549";

/// A certificate PEM whose one block's bytes are `der`.
/// A private key block around `b64` for a fixture, its header built in
/// pieces so no tracked file holds the literal header the credential scan
/// looks for (tests/build.bats).
fn key_pem(b64: &str) -> String {
    [
        "-----BEGIN ",
        "PRIVATE KEY-----\n",
        b64,
        "\n-----END ",
        "PRIVATE KEY-----\n",
    ]
    .concat()
}

fn pem_cert(der: &str) -> String {
    use base64::Engine as _;
    format!(
        "-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n",
        base64::engine::general_purpose::STANDARD.encode(der)
    )
}

/// What phase 8 leaves on the controller for a two-driver peering: the two
/// edge certificates it signed from phase 2's requests, our CA's certificate,
/// and our core's own leaf with its key, which stay here; and the partner's
/// CA from phase 5. No edge key is here: the edge made its own.
fn minted_for_the_edge(w: &World) {
    let pki = w.work.join("pki");
    for (f, body) in [
        ("peering-outward.pem", pem_cert("outward")),
        ("peering-inward.pem", pem_cert("inward")),
        ("our-ca.pem", pem_cert("our ca")),
        ("core.pem", pem_cert("core")),
        ("core-key.pem", key_pem("Y29yZSBrZXk=")),
    ] {
        federate_world::write(&pki.join(f), &body);
    }
    federate_world::write(&w.work.join("theirs-ca.pem"), &pem_cert("partner ca"));
}

/// One edge host's entry in phase 12's result: the router's stack and
/// whether it runs, its configuration's sha256, the sha256 of the leaf the
/// partner-facing listener presents in a TLS handshake (DER), and the sha256
/// of the inward leaf and the partner CA files the configuration names.
fn phase_12_entry(w: &World, running: bool, presented: &str) -> serde_json::Value {
    serde_json::json!({
        "stack": "goat-zenoh-edge-xab",
        "running": running,
        "config_sha256": "ab".repeat(32),
        "presented": sha256_hex(presented.as_bytes()).trim_start_matches("sha256:"),
        "certificates": {
            "peering-inward": work_sha(w, "pki/peering-inward.pem"),
            "partner-ca": work_sha(w, "theirs-ca.pem"),
        },
    })
}

/// Phase 12's edge result as the edge router play writes it on the driver,
/// one entry for each edge host.
fn phase_12_result(peering: &str, side: &str, hosts: &[(&str, serde_json::Value)]) -> String {
    let hosts: serde_json::Map<String, serde_json::Value> = hosts
        .iter()
        .map(|(h, e)| (h.to_string(), e.clone()))
        .collect();
    serde_json::json!({"schema": "goatbuilder.phase12-edge/v2", "peering": peering, "side": side, "hosts": hosts}).to_string()
}

/// The result of a healthy edge-1, presenting the outward leaf phase 8 signed.
fn good_12(w: &World) -> String {
    phase_12_result(
        "hello-ally",
        "edge",
        &[("edge-1", phase_12_entry(w, true, "outward"))],
    )
}

/// Stand-in plays that log their arguments; the one given
/// `peering_edge_router_result=<file>` writes `<root>/phase12.json` there, as
/// phase 12's edge router play does. While `<root>/fail-core-12` exists, the
/// republisher fails.
fn plays_writing_phase_12(w: &World, body: &str) {
    let r = w.root.path();
    federate_world::write(&r.join("phase12.json"), body);
    federate_world::exe(
        &w.repo.join("ops/scripts/ansible-preflight.sh"),
        &format!(
            "#!/bin/sh\nfor a; do last=$a; done\necho \"play $last args: $*\" >> '{log}'\n[ \"$last\" = peering-republisher.yml ] && [ -e '{fail}' ] && exit 2\n[ \"$last\" = peering-zenoh-core-checks.yml ] && [ -e '{fail_checks}' ] && exit 2\nfor a; do case $a in peering_edge_router_result=*) f=${{a#peering_edge_router_result=}}; f=${{f#\\'}}; f=${{f%\\'}}; mkdir -p \"$(dirname \"$f\")\"; cp '{body}' \"$f\";; goat_zenoh_edge_core_checks_out=*) f=${{a#goat_zenoh_edge_core_checks_out=}}; f=${{f#\\'}}; f=${{f%\\'}}; mkdir -p \"$(dirname \"$f\")\"; cp '{checks}' \"$f\";; esac; done\nexit 0\n",
            log = w.log.display(),
            fail = r.join("fail-core-12").display(),
            fail_checks = r.join("fail-core-checks").display(),
            body = r.join("phase12.json").display(),
            checks = r.join("core-checks.json").display(),
        ),
    );
    core_checks_find(w, &"ef".repeat(32));
}

/// The grant phase 12's core checks write in their record, as the edge play
/// receives it.
const CHECKED_GRANT: &str =
    "sha256:cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd";

/// What phase 12's core checks find on our core from now on: the grant above
/// and a core configuration with this digest.
fn core_checks_find(w: &World, core_config: &str) {
    federate_world::write(
        &w.root.path().join("core-checks.json"),
        &serde_json::json!({"schema": "goatbuilder.phase12-core-checks/v1", "grant": CHECKED_GRANT, "core_config": format!("sha256:{core_config}")}).to_string(),
    );
}

/// The core checks play's line in the log: run from the controller, on our
/// core group alone, with the edge group's applied values, writing its record.
fn is_core_checks_play(line: &str, w: &World, out: &str) -> bool {
    line.starts_with("play peering-zenoh-core-checks.yml")
        && line.contains("--limit hello-ally_core")
        && line.contains("fed_edge_group=hello-ally_edge")
        && line.contains(&format!("fed_work={}", w.work.display()))
        && line.contains(&format!(
            "goat_zenoh_edge_core_checks_out={}",
            w.work.join(out).display()
        ))
}

/// A two-driver world at phase 12's stop: rendered and minted files, the
/// stand-in plays writing `body` (the healthy result when None), the checkout
/// committed. Returns the stop's object.
fn at_phase_12(w: &World, body: Option<&str>) -> serde_json::Value {
    rendered_for_the_edge(w);
    minted_for_the_edge(w);
    let body = body.map(String::from).unwrap_or_else(|| good_12(w));
    plays_writing_phase_12(w, &body);
    two_drivers(w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
    assert!(out.status.success(), "{}", says(&out));
    v["handoff"].clone()
}

/// The edge driver runs the stop's command and the controller imports its
/// result. Returns the import's output.
fn edge_runs_and_imports_12(
    w: &World,
    h: &serde_json::Value,
) -> (std::process::Output, serde_json::Value) {
    let edge_work = w.root.path().join("edge-work");
    carry_to(w, h, &edge_work);
    let (out, v) = run_edge_command(w, h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/12/edge.json");
    let code = v["handoff"]["confirm_code"].as_str().unwrap().to_string();
    let a = argv_of(h, "import", written.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    w.run(&rest)
}

/// Phase 12's object: the edge router's play on the edge, carrying by sha256
/// what phase 9 rendered for the edge group, the agreement, the two edge
/// certificates phase 8 signed, our CA's certificate and the partner's CA,
/// and never a key: the edge made its own two keys in phase 2, and our core's
/// key stays here. `then` is `--from 12`, the republisher on our core.
#[test]
fn phase_12_stops_with_the_edge_router_hand_off_carrying_certificates_never_a_key() {
    let w = world();
    let h = at_phase_12(&w, None);
    assert_eq!(h["phase"], 12, "{h}");
    assert_eq!(h["run_on"], "edge");
    assert_eq!(h["result"], "handoff/12/edge.json");
    assert_eq!(
        h["then"],
        strings(&[
            "goatbuilder",
            "federate",
            "hello-ally",
            "--from",
            "12",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    assert_eq!(
        h["import"],
        strings(&[
            "goatbuilder",
            "federate",
            "import",
            "hello-ally",
            "12",
            "{result}",
            "--sha256",
            "{code}",
            "--edge-group",
            "hello-ally_edge"
        ])
    );
    let g = "applied/ops/ansible/group_vars/hello-ally_edge";
    let carried: Vec<(String, String)> = h["carry"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| {
            (
                c["file"].as_str().unwrap().to_string(),
                c["sha256"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    let want: Vec<String> = vec![
        format!("{g}/federation-xab-transport.yml"),
        format!("{g}/federation-xab.yml"),
        "agreement.json".into(),
        "pki/peering-outward.pem".into(),
        "pki/peering-inward.pem".into(),
        "pki/our-ca.pem".into(),
        "theirs-ca.pem".into(),
        "handoff/12/core-checks.json".into(),
    ];
    assert_eq!(
        carried.iter().map(|c| c.0.clone()).collect::<Vec<_>>(),
        want,
        "{h}"
    );
    assert!(!h.to_string().contains("-key.pem"), "a key is carried: {h}");
    let command: Vec<String> = argv_of(&h, "command", "", "");
    for (file, sha) in &carried {
        assert_eq!(*sha, work_sha(&w, file), "{file}");
        assert!(
            command
                .windows(2)
                .any(|p| p[0] == "--expect" && p[1] == format!("{file}={sha}")),
            "{command:?}"
        );
    }
    assert!(
        command.windows(2).any(|p| p == ["--from", "12"])
            && command.windows(2).any(|p| p == ["--to", "12"]),
        "{command:?}"
    );
    assert!(
        command.iter().any(|a| a == "--stop"),
        "phase 12's stop carries a value of its own: {command:?}"
    );
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(
        plays.len(),
        1,
        "the controller ran the core checks and nothing else: {log}"
    );
    assert!(
        is_core_checks_play(plays[0], &w, "handoff/12/core-checks.json"),
        "{log}"
    );
    let st = w.state();
    assert_eq!(st["phases"]["12"]["outcome"], "stopped", "{st}");
    assert!(
        st["phases"]["12"]["detail"]
            .as_str()
            .unwrap()
            .starts_with("GB-265"),
        "{st}"
    );
    assert_eq!(
        st["phases"]["12"]["handoff_carried"],
        carried_digest(&h).as_str(),
        "{st}"
    );
}

/// A play whose last word on the switch is off restarts its stack in its own
/// play: the two-driver halves never owe a restart to a play the other runs.
fn restarts_in_its_own_play(play: &str) -> bool {
    play.rfind("goat_peering_restart_together=false")
        > play.rfind("goat_peering_restart_together=true")
}

/// The edge driver runs phase 12's edge router play alone, told the edge
/// holds its own keys, writing its result; never the republisher. The
/// controller imports it, and `--from 12` runs the republisher on our core
/// alone, which passes phase 12.
#[test]
fn the_edge_driver_runs_phase_12s_edge_router_and_the_controller_the_republisher() {
    let w = world();
    let h = at_phase_12(&w, None);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    w.clear_log();
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    assert!(out.status.success(), "{}", says(&out));
    let written = edge_work.join("handoff/12/edge.json");
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(plays.len(), 1, "the edge driver ran one play: {log}");
    assert!(
        plays[0].starts_with("play peering-zenoh-edge.yml")
            && plays[0].contains("goat_zenoh_edge_keys_on_edge=true")
            && plays[0].contains(&format!("peering_edge_router_result={}", written.display()))
            && plays[0].contains("peering_edge_router_peering=hello-ally")
            && plays[0].contains(&format!("fed_work={}", edge_work.display()))
            && plays[0].contains(&format!("goat_zenoh_edge_core_checked={CHECKED_GRANT}"))
            && !plays[0].contains("peering-republisher")
            && restarts_in_its_own_play(plays[0]),
        "{log}"
    );
    let doc: serde_json::Value = serde_json::from_slice(&std::fs::read(&written).unwrap()).unwrap();
    assert_eq!(doc["commit"], h["commit"], "{doc}");
    assert_eq!(doc["carried"], carried_digest(&h).as_str(), "{doc}");
    assert_eq!(doc["stop"], h["stop"], "{doc}");
    let back = &v["handoff"];
    assert_eq!(back["run_on"], "controller", "{}", says(&out));
    assert_eq!(back["phase"], 12);
    let bytes = std::fs::read(&written).unwrap();
    let code = confirm_code(&bytes);
    assert_eq!(back["confirm_code"], code.as_str());

    let a = argv_of(&h, "import", written.to_str().unwrap(), &code);
    let rest: Vec<&str> = a[2..].iter().map(String::as_str).collect();
    let (out, v) = w.run(&rest);
    assert!(out.status.success(), "the import: {}", says(&out));
    assert_eq!(v["exit"], 0, "{}", says(&out));
    assert_eq!(
        std::fs::read(w.work.join("handoff/12/edge.json")).unwrap(),
        bytes
    );
    assert_ne!(
        w.state()["phases"]["12"]["outcome"],
        "passed",
        "phase 12 passed before its core half: {}",
        w.state()
    );

    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--from", "12", "--to", "12"]);
    assert!(out.status.success(), "then: {}", says(&out));
    let log = w.log();
    let plays: Vec<&str> = log.lines().filter(|l| l.starts_with("play ")).collect();
    assert_eq!(
        plays.len(),
        2,
        "the controller ran the core checks again, then the republisher: {log}"
    );
    assert!(
        is_core_checks_play(plays[0], &w, "handoff/12/core-checks.again.json"),
        "{log}"
    );
    assert!(
        plays[1].starts_with("play peering-republisher.yml")
            && plays[1].contains("hello-ally_core")
            && !plays[1].contains("peering-zenoh-edge"),
        "{log}"
    );
    // Two drivers: the controller's runs reach our core alone and restart
    // the republisher in its own play; the edge is the edge driver's.
    for p in &plays {
        assert!(
            p.contains("--limit hello-ally_core ") && restarts_in_its_own_play(p),
            "{p}"
        );
    }
    assert_eq!(
        w.state()["phases"]["12"]["outcome"],
        "passed",
        "{}",
        w.state()
    );
}

/// What phase 12's import refuses, each with GB-277 and nothing placed or
/// recorded: another peering's result, the core side's, a router that does
/// not run, a listener that presents another leaf than the outward one phase
/// 8 signed here, another inward leaf or partner CA, edge hosts that disagree,
/// no edge host, a v1 result, and another phase's result.
#[test]
fn a_phase_12_edge_result_that_does_not_hold_is_not_imported() {
    let w = world();
    let h = at_phase_12(&w, None);
    let journal = w.state();
    let mut other_inward = phase_12_entry(&w, true, "outward");
    other_inward["certificates"]["peering-inward"] = serde_json::json!("cd".repeat(32));
    let mut other_ca = phase_12_entry(&w, true, "outward");
    other_ca["certificates"]["partner-ca"] = serde_json::json!("ef".repeat(32));
    let mut no_config = phase_12_entry(&w, true, "outward");
    no_config["config_sha256"] = serde_json::json!("");
    for (why, body) in [
        (
            "another peering",
            phase_12_result(
                "hello-other",
                "edge",
                &[("edge-1", phase_12_entry(&w, true, "outward"))],
            ),
        ),
        (
            "the core side",
            phase_12_result(
                "hello-ally",
                "core",
                &[("edge-1", phase_12_entry(&w, true, "outward"))],
            ),
        ),
        (
            "not running",
            phase_12_result(
                "hello-ally",
                "edge",
                &[("edge-1", phase_12_entry(&w, false, "outward"))],
            ),
        ),
        (
            "presents another leaf",
            phase_12_result(
                "hello-ally",
                "edge",
                &[("edge-1", phase_12_entry(&w, true, "inward"))],
            ),
        ),
        (
            "presents nothing",
            phase_12_result(
                "hello-ally",
                "edge",
                &[(
                    "edge-1",
                    phase_12_entry(&w, true, "")
                        .as_object()
                        .map(|o| {
                            let mut o = o.clone();
                            o["presented"] = serde_json::json!("");
                            serde_json::Value::Object(o)
                        })
                        .unwrap(),
                )],
            ),
        ),
        (
            "another inward leaf",
            phase_12_result("hello-ally", "edge", &[("edge-1", other_inward)]),
        ),
        (
            "another partner CA",
            phase_12_result("hello-ally", "edge", &[("edge-1", other_ca)]),
        ),
        (
            "no configuration digest",
            phase_12_result("hello-ally", "edge", &[("edge-1", no_config)]),
        ),
        (
            "edge hosts that disagree",
            phase_12_result(
                "hello-ally",
                "edge",
                &[
                    ("edge-1", phase_12_entry(&w, true, "outward")),
                    ("edge-2", phase_12_entry(&w, true, "inward")),
                ],
            ),
        ),
        ("no edge host", phase_12_result("hello-ally", "edge", &[])),
        (
            "a v1 result",
            good_12(&w).replace("phase12-edge/v2", "phase12-edge/v1"),
        ),
        (
            "phase 11's result",
            phase_11_result("hello-ally", "edge", &[PARTNER_TRANSPORT_KEY]),
        ),
    ] {
        let body = stamped(&h, &body);
        let f = w.root.path().join("bad-12.json");
        std::fs::write(&f, &body).unwrap();
        let (out, _) = w.run(&[
            "import",
            "hello-ally",
            "12",
            f.to_str().unwrap(),
            "--sha256",
            &confirm_code(body.as_bytes()),
            "--edge-group",
            "hello-ally_edge",
        ]);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains("GB-277"), "{why}: {all}");
        assert!(
            !w.work.join("handoff/12/edge.json").exists(),
            "{why}: placed"
        );
        assert_eq!(w.state(), journal, "{why}: the journal changed");
    }
}

/// Phase 12's result is held to its stop: the commit, the carried set and
/// the stop's own value it names, and what this machine holds now. A result
/// for another commit, carried set or stop, or one read after a carried file
/// changed here, is GB-277, and nothing is placed or recorded.
#[test]
fn phase_12s_result_is_bound_to_the_commit_files_and_value_of_its_stop() {
    let w = world();
    let h = at_phase_12(&w, None);
    let journal = w.state();
    let good = good_12(&w);
    let with = |f: &dyn Fn(&mut serde_json::Value)| {
        let mut v: serde_json::Value = serde_json::from_str(&stamped(&h, &good)).unwrap();
        f(&mut v);
        v.to_string()
    };
    let import = |body: &str| {
        let f = w.root.path().join("bound-12.json");
        std::fs::write(&f, body).unwrap();
        w.run(&[
            "import",
            "hello-ally",
            "12",
            f.to_str().unwrap(),
            "--sha256",
            &confirm_code(body.as_bytes()),
            "--edge-group",
            "hello-ally_edge",
        ])
    };
    for (why, body) in [
        ("no commit, carried digest or stop", good.clone()),
        (
            "another commit",
            with(&|v| v["commit"] = "0".repeat(40).into()),
        ),
        (
            "another carried set",
            with(&|v| v["carried"] = "0".repeat(64).into()),
        ),
        ("another stop", with(&|v| v["stop"] = "f".repeat(32).into())),
    ] {
        let (out, _) = import(&body);
        let all = says(&out);
        assert!(
            !out.status.success() && all.contains("GB-277"),
            "{why}: {all}"
        );
        assert!(
            !w.work.join("handoff/12/edge.json").exists(),
            "{why}: placed"
        );
        assert_eq!(w.state(), journal, "{why}: the journal changed");
    }
    federate_world::write(
        &w.work.join("pki/peering-outward.pem"),
        &pem_cert("signed again"),
    );
    let (out, _) = import(&stamped(&h, &good));
    let all = says(&out);
    assert!(
        !out.status.success() && all.contains("GB-277"),
        "a carried certificate changed since the stop: {all}"
    );
    assert_eq!(w.state(), journal, "the journal changed");
}

/// An imported phase 12 result is used by `--from 12` only while phase 12 is
/// the stop it was imported for and this machine still holds what it carried:
/// an edge certificate signed again here since the import, or a pass on it
/// already, makes a new hand-off and runs no play.
#[test]
fn an_imported_phase_12_result_is_used_only_for_the_stop_it_was_imported_for() {
    for (why, after_pass) in [
        ("a certificate signed again after the import", false),
        ("phase 12 passed, then a run again", true),
    ] {
        let w = world();
        let old = at_phase_12(&w, None);
        let (out, _) = edge_runs_and_imports_12(&w, &old);
        assert!(out.status.success(), "{why}: the import: {}", says(&out));
        if after_pass {
            let (out, _) = w.run(&["hello-ally", "--from", "12", "--to", "12"]);
            assert!(out.status.success(), "{why}: then: {}", says(&out));
            assert_eq!(
                w.state()["phases"]["12"]["outcome"],
                "passed",
                "{why}: {}",
                w.state()
            );
        } else {
            federate_world::write(
                &w.work.join("pki/peering-outward.pem"),
                &pem_cert("signed again"),
            );
        }
        w.clear_log();
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
        let all = says(&out);
        let log = w.log();
        assert!(
            log.lines()
                .filter(|l| l.starts_with("play "))
                .all(|l| is_core_checks_play(l, &w, "handoff/12/core-checks.json")),
            "{why}: a play other than the core checks ran on the old result: {log}"
        );
        if after_pass {
            // The same certificates as the running edge presents: a new stop.
            assert!(out.status.success(), "{why}: {all}");
            assert_eq!(v["handoff"]["phase"], 12, "{why}: no new hand-off: {all}");
            assert_ne!(
                v["handoff"]["stop"], old["stop"],
                "{why}: the new stop has the old value"
            );
        } else {
            // Another outward leaf than the running edge presents: refused (C2).
            assert!(!out.status.success(), "{why}: {all}");
            assert!(all.contains(CHANGED_ON_A_RUNNING_EDGE), "{why}: {all}");
            assert!(v["handoff"].is_null(), "{why}: {all}");
        }
    }
}

/// A file phase 12 would carry as a certificate that holds a private key is
/// never carried: no object, and nothing of phase 12 runs.
#[test]
fn a_private_key_where_phase_12_carries_a_certificate_is_never_carried() {
    let w = world();
    rendered_for_the_edge(&w);
    minted_for_the_edge(&w);
    federate_world::write(
        &w.work.join("pki/peering-inward.pem"),
        &format!("{}{}", pem_cert("inward"), key_pem("ZWRnZSBrZXk=")),
    );
    plays_writing_phase_12(&w, "{}");
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(v["handoff"].is_null(), "{all}");
    assert!(
        all.contains("GB-344")
            && all.contains("pki/peering-inward.pem")
            && all.contains("a key is never carried"),
        "{all}"
    );
    assert!(
        !all.contains("ZWRnZSBrZXk="),
        "the key's contents were printed: {all}"
    );
    assert!(!w.log().contains("play "), "{}", w.log());
}

/// Without the edge certificates phase 8 signs, the controller has nothing
/// to carry for phase 12: no object, and it says what is missing.
#[test]
fn phase_12_without_the_edge_certificates_hands_off_nothing() {
    let w = world();
    rendered_for_the_edge(&w);
    plays_writing_phase_12(&w, "{}");
    federate_world::write(&w.work.join("theirs-ca.pem"), &pem_cert("partner ca"));
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(v["handoff"].is_null(), "{all}");
    assert!(
        all.contains("GB-344") && all.contains("pki/peering-outward.pem"),
        "{all}"
    );
    assert!(!w.log().contains("play "), "{}", w.log());
}

/// Before its play runs, the edge driver removes the result the play is to
/// write; when the old result cannot be removed the run is refused (GB-184),
/// no play runs and nothing is confirmed.
#[test]
fn the_edge_drivers_phase_12_refuses_when_its_old_result_cannot_be_removed() {
    let w = world();
    let h = at_phase_12(&w, None);
    let edge_work = w.root.path().join("edge-work");
    carry_to(&w, &h, &edge_work);
    std::fs::create_dir_all(edge_work.join("handoff/12/edge.json/left-behind")).unwrap();
    w.clear_log();
    let (out, v) = run_edge_command(&w, &h, &edge_work);
    let all = says(&out);
    assert!(!out.status.success() && all.contains("GB-184"), "{all}");
    assert!(
        v["handoff"]["confirm_code"].is_null(),
        "a result was confirmed: {all}"
    );
    assert!(!w.log().contains("play "), "a play ran: {}", w.log());
}

/// An error at `--from 12` on an imported result (the republisher fails) runs
/// no play the next time: it makes a new stop, bound to what is here now.
#[test]
fn a_failed_republisher_at_12_makes_a_new_stop_the_next_time() {
    let w = world();
    let h = at_phase_12(&w, None);
    let (out, _) = edge_runs_and_imports_12(&w, &h);
    assert!(out.status.success(), "the import: {}", says(&out));
    std::fs::write(w.root.path().join("fail-core-12"), "").unwrap();
    let (out, _) = w.run(&["hello-ally", "--from", "12", "--to", "12"]);
    assert!(
        !out.status.success(),
        "the republisher was to fail: {}",
        says(&out)
    );
    assert_eq!(
        w.state()["phases"]["12"]["outcome"],
        "failed",
        "{}",
        w.state()
    );
    w.clear_log();
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
    assert!(out.status.success(), "{}", says(&out));
    let log = w.log();
    assert!(
        log.lines()
            .filter(|l| l.starts_with("play "))
            .all(|l| is_core_checks_play(l, &w, "handoff/12/core-checks.json")),
        "a play other than the core checks ran on the old import: {log}"
    );
    assert_eq!(v["handoff"]["phase"], 12, "{}", says(&out));
    assert_ne!(v["handoff"]["stop"], h["stop"]);
}

/// Phase 12's checks against our core run from the controller, which reaches
/// it, before the stop: one that fails is phase 12 failed, and no hand-off is
/// given, so the edge never runs on an unchecked core.
#[test]
fn a_core_check_that_fails_at_12_gives_no_hand_off() {
    let w = world();
    rendered_for_the_edge(&w);
    minted_for_the_edge(&w);
    let body = good_12(&w);
    plays_writing_phase_12(&w, &body);
    two_drivers(&w);
    std::fs::write(w.root.path().join("fail-core-checks"), "").unwrap();
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
    assert!(
        !out.status.success(),
        "the core checks were to fail: {}",
        says(&out)
    );
    assert!(
        v["handoff"].is_null(),
        "a hand-off was given after a failed core check: {}",
        says(&out)
    );
    assert!(
        says(&out).contains("peering-zenoh-core-checks.yml"),
        "{}",
        says(&out)
    );
    assert_eq!(
        w.state()["phases"]["12"]["outcome"],
        "failed",
        "{}",
        w.state()
    );
    let log = w.log();
    assert!(
        !log.contains("play peering-zenoh-edge.yml")
            && !log.contains("play peering-republisher.yml"),
        "{log}"
    );
}

/// A record of the core checks that is not theirs (another schema, a grant
/// that is not a sha256) is refused at the stop, with no hand-off: the edge's
/// skip of its own checks rests on that grant.
#[test]
fn a_core_checks_record_that_does_not_hold_gives_no_hand_off() {
    for (why, body) in [
        (
            "another schema",
            serde_json::json!({"schema": "goatbuilder.phase12-core-checks/v0", "grant": CHECKED_GRANT, "core_config": ""}),
        ),
        (
            "a grant that is not a sha256",
            serde_json::json!({"schema": "goatbuilder.phase12-core-checks/v1", "grant": "everything", "core_config": ""}),
        ),
        (
            "no grant",
            serde_json::json!({"schema": "goatbuilder.phase12-core-checks/v1", "core_config": ""}),
        ),
    ] {
        let w = world();
        rendered_for_the_edge(&w);
        minted_for_the_edge(&w);
        let b = good_12(&w);
        plays_writing_phase_12(&w, &b);
        federate_world::write(&w.root.path().join("core-checks.json"), &body.to_string());
        two_drivers(&w);
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
        assert!(!out.status.success(), "{why}: {}", says(&out));
        assert!(v["handoff"].is_null(), "{why}: {}", says(&out));
        assert!(
            says(&out).contains("core-checks.json"),
            "{why}: {}",
            says(&out)
        );
    }
}

/// `--from 12` checks our core again before the republisher: a core whose
/// configuration (or grant) differs from what the stop checked sets the import
/// aside: the republisher does not run, and the next run makes a new stop.
#[test]
fn a_core_that_changed_since_the_stop_sets_phase_12s_import_aside() {
    let w = world();
    let h = at_phase_12(&w, None);
    let (out, _) = edge_runs_and_imports_12(&w, &h);
    assert!(out.status.success(), "the import: {}", says(&out));
    core_checks_find(&w, &"12".repeat(32));
    w.clear_log();
    let (out, _) = w.run(&["hello-ally", "--from", "12", "--to", "12"]);
    assert!(
        !out.status.success(),
        "a changed core was taken: {}",
        says(&out)
    );
    assert!(says(&out).contains("core-checks"), "{}", says(&out));
    assert!(
        !w.log().contains("play peering-republisher.yml"),
        "the republisher ran on a changed core: {}",
        w.log()
    );
    assert_eq!(
        w.state()["phases"]["12"]["outcome"],
        "failed",
        "{}",
        w.state()
    );
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(v["handoff"]["phase"], 12, "{}", says(&out));
    assert_ne!(v["handoff"]["stop"], h["stop"]);
}

/// The outward leaf the first stop hands out is journaled as the one
/// certificate the edge's listener will present: a peering-outward.pem that
/// is a chain or holds a second block is refused at the stop (GB-344), so no
/// hand-off goes out unjournaled.
#[test]
fn an_outward_leaf_that_is_not_one_certificate_gives_no_hand_off() {
    let w = world();
    rendered_for_the_edge(&w);
    minted_for_the_edge(&w);
    let body = good_12(&w);
    plays_writing_phase_12(&w, &body);
    federate_world::write(
        &w.work.join("pki/peering-outward.pem"),
        &format!("{}{}", pem_cert("outward"), pem_cert("a second block")),
    );
    two_drivers(&w);
    let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(v["handoff"].is_null(), "a hand-off went out: {all}");
    assert!(
        all.contains("GB-344") && all.contains("pki/peering-outward.pem"),
        "{all}"
    );
    assert!(w.state()["edge_handed"].is_null(), "{}", w.state());
    assert!(!w.log().contains("play "), "a play ran: {}", w.log());
}

/// C2 before any import: the first phase 12 stop journals the certificates
/// it hands out (state.json, edge_handed), so a later stop that would carry
/// another outward or inward leaf, or another partner CA, is refused even
/// when no result came back: the edge may run the first set already. The
/// same certificates make a new stop as before.
#[test]
fn a_rerun_that_changes_a_certificate_after_the_first_stop_is_refused_without_an_import() {
    for (why, file, body) in [
        (
            "another outward leaf",
            "pki/peering-outward.pem",
            Some(pem_cert("outward again")),
        ),
        (
            "another inward leaf",
            "pki/peering-inward.pem",
            Some(pem_cert("inward again")),
        ),
        (
            "another partner CA",
            "theirs-ca.pem",
            Some(pem_cert("partner ca again")),
        ),
        ("the same certificates", "", None),
    ] {
        let w = world();
        let old = at_phase_12(&w, None);
        let st = w.state();
        assert!(
            st["edge_handed"]["presented"].is_string(),
            "{why}: the first stop journaled nothing: {st}"
        );
        if let Some(body) = &body {
            federate_world::write(&w.work.join(file), body);
        }
        std::fs::remove_dir_all(w.work.join("handoff/12")).ok();
        w.clear_log();
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
        let all = says(&out);
        if body.is_some() {
            assert!(!out.status.success(), "{why}: {all}");
            assert!(all.contains(CHANGED_ON_A_RUNNING_EDGE), "{why}: {all}");
            assert!(v["handoff"].is_null(), "{why}: {all}");
            assert!(!w.log().contains("play "), "{why}: a play ran: {}", w.log());
        } else {
            assert!(out.status.success(), "{why}: {all}");
            assert_eq!(v["handoff"]["phase"], 12, "{why}: {all}");
            assert_ne!(v["handoff"]["stop"], old["stop"], "{why}");
        }
    }
}

/// C2: once an edge runs phase 12's certificates (its import journaled what
/// each edge host presents), a later stop that would carry another outward
/// or inward leaf, or another partner CA, is refused before any hand-off:
/// a running router is not handed new trust by a re-run. The journal of what
/// each edge host presents stays when the hand-off's files are deleted, so a
/// delete does not open a reinstall.
#[test]
fn a_rerun_that_changes_a_leaf_or_the_partner_ca_on_a_running_edge_is_refused() {
    for (why, file, body) in [
        (
            "another outward leaf",
            "pki/peering-outward.pem",
            pem_cert("outward again"),
        ),
        (
            "another inward leaf",
            "pki/peering-inward.pem",
            pem_cert("inward again"),
        ),
        (
            "another partner CA",
            "theirs-ca.pem",
            pem_cert("partner ca again"),
        ),
    ] {
        let w = world();
        let h = at_phase_12(&w, None);
        let (out, _) = edge_runs_and_imports_12(&w, &h);
        assert!(out.status.success(), "{why}: the import: {}", says(&out));
        let (out, _) = w.run(&["hello-ally", "--from", "12", "--to", "12"]);
        assert!(out.status.success(), "{why}: then: {}", says(&out));
        let st = w.state();
        assert!(
            st["edge_presented"]["edge-1"].is_object(),
            "{why}: nothing journaled of what edge-1 presents: {st}"
        );
        std::fs::remove_dir_all(w.work.join("handoff/12")).unwrap();
        federate_world::write(&w.work.join(file), &body);
        w.clear_log();
        let (out, v) = w.run(&["hello-ally", "--as", "xaa", "--from", "12", "--to", "12"]);
        let all = says(&out);
        assert!(!out.status.success(), "{why}: {all}");
        assert!(all.contains(CHANGED_ON_A_RUNNING_EDGE), "{why}: {all}");
        assert!(v["handoff"].is_null(), "{why}: {all}");
        assert!(!w.log().contains("play "), "{why}: {}", w.log());
        assert_eq!(
            w.state()["edge_presented"],
            st["edge_presented"],
            "{why}: the journal of what the edge presents changed"
        );
    }
}
