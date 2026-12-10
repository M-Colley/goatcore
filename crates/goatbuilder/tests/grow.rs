//! Gate row G1 through the binary (docs/design/goatlite-growth.md §8): on the lite
//! fixture `ops/goatbuilder/fixtures/goatnet-from-scratch/00-goatlite`,
//! `goatbuilder grow --dry-run` produces a full configuration that passes
//! validation, shows its difference from goatlite.yaml, and writes nothing.
//!
//! The rest of the row is proven next to the code: the standup plan from the grown
//! configuration changes nothing that exists
//! (`config::tests::a_standup_plan_from_the_grown_config_changes_nothing_that_exists`),
//! and a real run's hand-over and refusals (`grow::tests`).
//!
//! C10 at a terminal is proven here, through the real command line on a
//! pseudo-terminal: `grow` asks only when it can be answered (stdin and stderr both
//! a terminal), and without --yes it never writes when it cannot ask.

#[path = "common/test_home.rs"]
mod test_home;
use std::path::Path;
use std::process::Command;

fn lite_fixture() -> String {
    std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join(
            "../../ops/goatbuilder/fixtures/goatnet-from-scratch/00-goatlite/goatbuilder.yaml",
        ),
    )
    .unwrap()
}

#[test]
fn grow_dry_run_on_the_lite_fixture_shows_a_valid_full_config_and_writes_nothing() {
    let t = tempfile::tempdir().unwrap();
    std::fs::write(t.path().join("goatlite.yaml"), lite_fixture()).unwrap();
    // The dry run asks the checkout's own renderer which files the hand-over
    // takes (`--hand-over --check`, which writes nothing); nothing is rendered
    // here, so it names none. The renderer reads the goatlite's facts first, and
    // those need the administrator's public key file to exist.
    let home = test_home::path();
    std::fs::create_dir_all(home.join(".ssh")).unwrap();
    std::fs::write(
        home.join(".ssh/id_ed25519.pub"),
        "ssh-ed25519 placeholder-for-the-grow-test\n",
    )
    .unwrap();
    let renderer = t.path().join("ops/scripts/goatlite-render.py");
    std::fs::create_dir_all(renderer.parent().unwrap()).unwrap();
    std::fs::copy(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/goatlite-render.py"),
        &renderer,
    )
    .unwrap();
    let out = test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
        .args(["-C"])
        .arg(t.path())
        .args(["grow", "--dry-run", "-o", "json"])
        .output()
        .unwrap();
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(
        out.status.success(),
        "exit {:?}\nstdout:\n{stdout}\nstderr:\n{}",
        out.status,
        String::from_utf8_lossy(&out.stderr)
    );
    let report: serde_json::Value = serde_json::from_str(&stdout).unwrap();
    assert_eq!(report["verb"], "grow");
    assert_eq!(report["ok"], true);
    let details: Vec<String> = report["checks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| {
            format!(
                "{} {}",
                c["name"].as_str().unwrap(),
                c["detail"].as_str().unwrap()
            )
        })
        .collect();
    let all = details.join("\n");
    assert!(all.contains("config goatlite.yaml grows into a full configuration that validates against goatbuilder/v1"), "{all}");
    assert!(
        all.contains("difference ~ preset: \"lite\" -> \"full\""),
        "{all}"
    );
    assert!(
        all.contains("plan would write ops/goatbuilder/goatbuilder.yaml"),
        "{all}"
    );
    assert!(
        all.contains(&format!(
            "plan would hand the rendered files over: python3 {} --site pasture --config {} --hand-over",
            renderer.display(),
            t.path().join("goatlite.yaml").display()
        )),
        "the dry run shows the command the real run executes: {all}"
    );
    let mut left: Vec<String> = std::fs::read_dir(t.path())
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    left.sort();
    assert_eq!(
        left,
        vec!["goatlite.yaml".to_string(), "ops".to_string()],
        "a dry run writes nothing into the checkout"
    );
    assert!(
        !t.path().join("ops/goatbuilder").exists(),
        "a dry run writes no config"
    );
}

/// A checkout holding the lite fixture and a stand-in renderer that records each
/// run in `renderer-ran` and lists nothing to hand over.
fn checkout_with_stand_in_renderer() -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    std::fs::write(t.path().join("goatlite.yaml"), lite_fixture()).unwrap();
    let renderer = t.path().join("ops/scripts/goatlite-render.py");
    std::fs::create_dir_all(renderer.parent().unwrap()).unwrap();
    std::fs::write(
        &renderer,
        "import pathlib, sys\n\
         root = pathlib.Path(__file__).resolve().parents[2]\n\
         with open(root / 'renderer-ran', 'a') as f: f.write(' '.join(sys.argv[1:]) + '\\n')\n\
         print('goatlite-render: pasture -- would hand over:')\n",
    )
    .unwrap();
    t
}

/// Run `goatbuilder <args>` with its stdin and stdout on a pseudo-terminal, and its
/// stderr on that terminal too, or in `stderr_file` when one is given. When the run
/// asks ("Type yes"), `answer` is typed. Returns the exit code and what the
/// terminal showed. Python's pty module opens the terminal on Linux and macOS.
fn at_a_terminal(
    dir: &Path,
    args: &[&str],
    stderr_file: Option<&Path>,
    answer: Option<&str>,
) -> (Option<i32>, String) {
    let driver = dir.join("pty-driver.py");
    std::fs::write(
        &driver,
        r#"import os, pty, select, subprocess, sys, time
err = os.environ.pop("PTY_STDERR", "")
answer = os.environ.pop("PTY_ANSWER", None)
m, s = pty.openpty()
ef = open(err, "w") if err else s
p = subprocess.Popen(sys.argv[1:], stdin=s, stdout=s, stderr=ef, start_new_session=True)
os.close(s)
buf, sent, deadline = b"", False, time.time() + 120
while time.time() < deadline:
    r, _, _ = select.select([m], [], [], 0.2)
    if r:
        try:
            d = os.read(m, 4096)
        except OSError:
            d = b""
        if not d:
            break
        buf += d
        if answer is not None and not sent and b"Type yes" in buf:
            os.write(m, (answer + "\n").encode())
            sent = True
    elif p.poll() is not None:
        break
p.wait(timeout=30)
sys.stdout.write(buf.decode("utf-8", "replace"))
sys.exit(p.returncode)
"#,
    )
    .unwrap();
    let mut cmd = Command::new("python3");
    test_home::isolate(&mut cmd)
        .arg(&driver)
        .arg(env!("CARGO_BIN_EXE_goatbuilder"))
        .arg("-C")
        .arg(dir)
        .args(args);
    if let Some(f) = stderr_file {
        cmd.env("PTY_STDERR", f);
    }
    if let Some(a) = answer {
        cmd.env("PTY_ANSWER", a);
    }
    let out = cmd.output().unwrap();
    (
        out.status.code(),
        String::from_utf8_lossy(&out.stdout).into_owned(),
    )
}

/// C10 through main.rs: stdin is a terminal but stderr is a file, so a question
/// could not be seen. Without --yes, grow refuses (GB-008) and changes nothing:
/// no config, goatlite.yaml kept, the renderer never run.
#[test]
fn at_a_terminal_with_stderr_redirected_grow_without_yes_changes_nothing() {
    let t = checkout_with_stand_in_renderer();
    let err = t.path().join("grow-stderr");
    let (code, shown) = at_a_terminal(t.path(), &["grow"], Some(&err), None);
    let stderr = std::fs::read_to_string(&err).unwrap_or_default();
    assert_eq!(code, Some(2), "terminal:\n{shown}\nstderr:\n{stderr}");
    assert!(stderr.contains("GB-008"), "stderr:\n{stderr}");
    assert!(
        t.path().join("goatlite.yaml").exists()
            && !t.path().join("ops/goatbuilder/goatbuilder.yaml").exists()
            && !t.path().join("renderer-ran").exists(),
        "nothing changed: terminal:\n{shown}\nstderr:\n{stderr}"
    );
}

/// C10 through main.rs: stdin and stderr both a terminal, no --yes. grow shows
/// every write, asks, and on Enter stops (exit 1) with nothing changed.
#[test]
fn at_a_terminal_grow_without_yes_asks_and_enter_changes_nothing() {
    let t = checkout_with_stand_in_renderer();
    let (code, shown) = at_a_terminal(t.path(), &["grow"], None, Some(""));
    assert!(
        shown.contains("would write ops/goatbuilder/goatbuilder.yaml")
            && shown.contains("Type yes"),
        "{shown}"
    );
    assert_eq!(code, Some(1), "{shown}");
    assert!(
        t.path().join("goatlite.yaml").exists()
            && !t.path().join("ops/goatbuilder/goatbuilder.yaml").exists(),
        "{shown}"
    );
    let ran = std::fs::read_to_string(t.path().join("renderer-ran")).unwrap_or_default();
    assert!(
        ran.lines().all(|l| l.ends_with("--check")),
        "only the check ran before the answer: {ran}"
    );
}

/// The real renderer, with one rendered file still carrying its generated header
/// and one the learner already owns: the dry run lists exactly the headed file as
/// "would hand over", parsed from the renderer's own output, and a real run takes
/// that header off, keeps the other file as it is, and removes goatlite.yaml.
#[test]
fn with_the_real_renderer_the_headed_file_is_listed_and_handed_over() {
    let t = tempfile::tempdir().unwrap();
    std::fs::write(t.path().join("goatlite.yaml"), lite_fixture()).unwrap();
    let renderer = t.path().join("ops/scripts/goatlite-render.py");
    std::fs::create_dir_all(renderer.parent().unwrap()).unwrap();
    std::fs::copy(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/goatlite-render.py"),
        &renderer,
    )
    .unwrap();
    let header = "# generated by ops/scripts/goatlite-render.py from goatlite.yaml — edit goatlite.yaml, or remove this line to own the file";
    let gv = t.path().join("ops/ansible/group_vars/pasture_hosts");
    std::fs::create_dir_all(&gv).unwrap();
    std::fs::write(
        gv.join("vars.yml"),
        format!("{header}\nsite_name: pasture\n"),
    )
    .unwrap();
    std::fs::write(
        gv.join("spire.yml"),
        "spire_trust_domain: pasture.example.org\n",
    )
    .unwrap();
    // The renderer reads the goatlite's facts first, and those need the
    // administrator's public key file to exist (lite.ssh_pubkey, else ~/.ssh).
    let home = test_home::path();
    std::fs::create_dir_all(home.join(".ssh")).unwrap();
    std::fs::write(
        home.join(".ssh/id_ed25519.pub"),
        "ssh-ed25519 placeholder-for-the-grow-test\n",
    )
    .unwrap();
    let run = |args: &[&str]| {
        let out = test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
            .arg("-C")
            .arg(t.path())
            .args(args)
            .output()
            .unwrap();
        let stdout = String::from_utf8_lossy(&out.stdout).into_owned();
        assert!(
            out.status.success(),
            "{args:?}: exit {:?}\n{stdout}\n{}",
            out.status,
            String::from_utf8_lossy(&out.stderr)
        );
        let report: serde_json::Value = serde_json::from_str(&stdout).unwrap();
        report["checks"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| {
                format!(
                    "{} {}",
                    c["name"].as_str().unwrap(),
                    c["detail"].as_str().unwrap()
                )
            })
            .collect::<Vec<_>>()
    };
    let plan = run(&["grow", "--dry-run", "-o", "json"]);
    let handed: Vec<&String> = plan
        .iter()
        .filter(|l| l.starts_with("plan would hand over "))
        .collect();
    assert_eq!(handed.len(), 1, "exactly the headed file: {plan:#?}");
    assert!(
        handed[0].ends_with("ops/ansible/group_vars/pasture_hosts/vars.yml"),
        "{plan:#?}"
    );
    let done = run(&["--yes", "grow", "-o", "json"]);
    assert!(
        done.iter()
            .any(|l| l.starts_with("handed over ") && l.contains("vars.yml")),
        "{done:#?}"
    );
    assert_eq!(
        std::fs::read_to_string(gv.join("vars.yml")).unwrap(),
        "site_name: pasture\n"
    );
    assert_eq!(
        std::fs::read_to_string(gv.join("spire.yml")).unwrap(),
        "spire_trust_domain: pasture.example.org\n"
    );
    assert!(
        !t.path().join("goatlite.yaml").exists()
            && t.path().join("ops/goatbuilder/goatbuilder.yaml").exists()
    );
}

/// The real renderer refusing (here: no administrator public key, so it cannot read
/// the goatlite's facts) exits 1, the same code its --check uses for "would
/// change". The dry run must not read that as "nothing to hand over": it stops
/// with the renderer's own words (GB-258) and writes nothing.
#[test]
fn a_renderer_that_refuses_is_not_read_as_nothing_to_hand_over() {
    let t = tempfile::tempdir().unwrap();
    std::fs::write(t.path().join("goatlite.yaml"), lite_fixture()).unwrap();
    let renderer = t.path().join("ops/scripts/goatlite-render.py");
    std::fs::create_dir_all(renderer.parent().unwrap()).unwrap();
    std::fs::copy(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/goatlite-render.py"),
        &renderer,
    )
    .unwrap();
    let out = test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
        .arg("-C")
        .arg(t.path())
        .args(["grow", "--dry-run"])
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert_eq!(
        out.status.code(),
        Some(1),
        "stdout:\n{}\nstderr:\n{stderr}",
        String::from_utf8_lossy(&out.stdout)
    );
    assert!(
        stderr.contains("GB-258") && stderr.contains("no SSH public key"),
        "{stderr}"
    );
    assert!(!t.path().join("ops/goatbuilder").exists());
}

/// A real run's hand-over is three steps the runner frames
/// (goatbuilder-output-levels.md, "Where it applies"): each prints its heading,
/// and under `--progress json` each starts and finishes, all ok.
#[test]
fn a_real_grow_prints_its_three_steps() {
    let t = checkout_with_stand_in_renderer();
    let out = test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
        .arg("-C")
        .arg(t.path())
        .args(["--yes", "grow"])
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(out.status.success(), "exit {:?}\n{stderr}", out.status);
    for heading in [
        "Phase 1 \u{b7} write the grown configuration",
        "Phase 2 \u{b7} hand the rendered files over",
        "Phase 3 \u{b7} remove goatlite.yaml",
    ] {
        assert!(stderr.contains(heading), "{heading:?} in:\n{stderr}");
    }
}

#[test]
fn a_real_grow_under_progress_json_starts_and_finishes_each_step() {
    let t = checkout_with_stand_in_renderer();
    let out = test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
        .arg("-C")
        .arg(t.path())
        .args(["--yes", "--progress", "json", "grow"])
        .output()
        .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(out.status.success(), "exit {:?}\n{stderr}", out.status);
    let events: Vec<serde_json::Value> = stderr
        .lines()
        .filter_map(|l| serde_json::from_str(l).ok())
        .collect();
    let of = |kind: &str| -> Vec<String> {
        events
            .iter()
            .filter(|e| e["event"] == kind)
            .map(|e| e["step"].as_str().unwrap_or_default().to_string())
            .collect()
    };
    assert_eq!(of("step-start"), ["1", "2", "3"], "{stderr}");
    assert_eq!(of("step-finish"), ["1", "2", "3"], "{stderr}");
    for e in events.iter().filter(|e| e["event"] == "step-finish") {
        assert_eq!(e["result"], "ok", "{e}");
    }
}

/// A run that stopped after writing the configuration is run again: the first
/// step finds it written and says so (`skipped`), and the rest run.
#[test]
fn a_grow_run_again_after_the_config_was_written_skips_that_step() {
    let t = checkout_with_stand_in_renderer();
    let grow = |args: &[&str]| {
        test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
            .arg("-C")
            .arg(t.path())
            .args(args)
            .output()
            .unwrap()
    };
    let first = grow(&["--yes", "grow"]);
    assert!(
        first.status.success(),
        "{}",
        String::from_utf8_lossy(&first.stderr)
    );
    // As if the run had stopped after step 1: the lite file is back.
    std::fs::write(t.path().join("goatlite.yaml"), lite_fixture()).unwrap();
    let again = grow(&["--yes", "grow"]);
    let stderr = String::from_utf8_lossy(&again.stderr);
    assert!(again.status.success(), "exit {:?}\n{stderr}", again.status);
    assert!(
        stderr.contains("Phase 1 \u{b7} write the grown configuration"),
        "{stderr}"
    );
    assert!(
        stderr.contains(
            "  skipped: ops/goatbuilder/goatbuilder.yaml already holds the grown configuration"
        ),
        "{stderr}"
    );
    assert!(
        stderr.contains("Phase 3 \u{b7} remove goatlite.yaml"),
        "{stderr}"
    );
}
