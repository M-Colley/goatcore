//! `goat admin onboard --repair` runs the revoke leg, then the enroll leg
//! through operator-onboard.yml, which is retired and refuses. A real run must
//! refuse before the revoke leg starts, or the person loses access and gets
//! none back.

#[path = "../../goatbuilder/tests/common/coverage.rs"]
mod coverage;

use std::process::Command;

fn repair(temp: &std::path::Path, dry_run: bool) -> (bool, String) {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_goat"));
    cmd.env_clear()
        .envs(coverage::profile())
        .env("GOAT_OPERATOR_HANDLE", "fixture")
        // The enroll fence's override clears only the fence; --repair has none.
        .env("GOAT_I_UNDERSTAND_THE_ENROLL_LEG_IS_RETIRED", "true")
        .args([
            "--profile-dir",
            temp.to_str().unwrap(),
            "admin",
            "onboard",
            "fixture",
            "--repair",
            "--env",
            "zagros",
            "--repo-root",
            temp.to_str().unwrap(),
        ]);
    if dry_run {
        cmd.arg("--dry-run");
    }
    let out = cmd.output().unwrap();
    (
        out.status.success(),
        String::from_utf8_lossy(&out.stderr).into_owned(),
    )
}

#[test]
fn repair_refuses_before_the_revoke_leg_starts() {
    let temp = tempfile::tempdir().unwrap();
    let (ok, err) = repair(temp.path(), false);
    assert!(!ok, "{err}");
    assert!(
        !err.contains("step 1/2"),
        "the revoke leg started before the refusal: {err}"
    );
    assert!(err.contains("refused before step 1"), "{err}");
    assert!(err.contains("the ENROLL leg is retired"), "{err}");
    assert!(err.contains("goat admin invite --env zagros"), "{err}");
}

#[test]
fn a_repair_dry_run_is_not_refused() {
    let temp = tempfile::tempdir().unwrap();
    let (_, err) = repair(temp.path(), true);
    assert!(!err.contains("refused before step 1"), "{err}");
    assert!(err.contains("step 1/2"), "{err}");
}
