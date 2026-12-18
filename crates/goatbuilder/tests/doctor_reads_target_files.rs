//! `goatbuilder doctor --all` reads the checkout's machine-type files as
//! `standup` does: a file this goatbuilder cannot read (written for a newer
//! release) fails the doctor with GB-374 instead of passing it.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::Path;
use std::process::Command;

fn doctor(root: &Path) -> (i32, String) {
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args([
            "-o",
            "json",
            "doctor",
            "--all",
            "-C",
            root.to_str().unwrap(),
        ])
        .env_clear()
        .envs(coverage::profile())
        .env("PATH", std::env::var("PATH").unwrap_or_default())
        .env("HOME", root.join("home"))
        .env("GOAT_AWS_MODE", "none")
        .env("GOAT_DEPLOY_OFFLINE", "1")
        .output()
        .expect("run goatbuilder");
    (
        o.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&o.stdout).into_owned(),
    )
}

fn targets_row(out: &str) -> serde_json::Value {
    let v: serde_json::Value = serde_json::from_str(out).unwrap_or_else(|e| panic!("{e}: {out}"));
    v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["name"] == "targets")
        .cloned()
        .unwrap_or_else(|| panic!("no targets row: {out}"))
}

#[test]
fn doctor_all_fails_on_a_target_file_this_release_cannot_read() {
    let t = tempfile::tempdir().unwrap();
    let (_, out) = doctor(t.path());
    assert_eq!(targets_row(&out)["ok"], true, "{out}");

    let shipped = std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/goatbuilder/targets/billie.yaml"),
    )
    .unwrap();
    let f = t.path().join("ops/goatbuilder/targets/billie.yaml");
    std::fs::create_dir_all(f.parent().unwrap()).unwrap();
    std::fs::write(
        &f,
        shipped.replace("checks: [billie]", "checks: [a-check-of-a-newer-release]"),
    )
    .unwrap();
    let (rc, out) = doctor(t.path());
    let r = targets_row(&out);
    assert_ne!(rc, 0, "{out}");
    assert_eq!(r["ok"], false, "{r}");
    assert!(r["detail"].as_str().unwrap().contains("GB-374"), "{r}");
}
