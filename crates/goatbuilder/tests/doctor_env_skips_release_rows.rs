//! `goatbuilder doctor --env <env>` checks one environment's stand-up, which
//! cuts no release: the rows only a release reads (gh, a candidate's digest,
//! crane, the live rows' goat contexts) are skipped, as declared, as the lite
//! preset skips them. `goatbuilder doctor` with no `--env`, run before a
//! release, still requires them.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::Path;
use std::process::Command;

const RELEASE_ROWS: [&str; 4] = [
    "tool:gh",
    "tool:image-digest",
    "tool:crane",
    "tool:goat-contexts",
];

/// The doctor's rows, on a PATH that holds none of gh, crane, skopeo or docker.
fn rows(root: &Path, args: &[&str]) -> Vec<serde_json::Value> {
    let bin = root.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["-o", "json", "doctor", "-C", root.to_str().unwrap()])
        .args(args)
        .env_clear()
        .envs(coverage::profile())
        .env("PATH", &bin)
        .env("HOME", root.join("home"))
        .env("GOAT_AWS_MODE", "none")
        .env("GOAT_DEPLOY_OFFLINE", "1")
        .output()
        .expect("run goatbuilder");
    let out = String::from_utf8_lossy(&o.stdout).into_owned();
    let v: serde_json::Value = serde_json::from_str(&out).unwrap_or_else(|e| panic!("{e}: {out}"));
    v["checks"].as_array().unwrap().clone()
}

fn row<'a>(rows: &'a [serde_json::Value], name: &str) -> &'a serde_json::Value {
    rows.iter()
        .find(|r| r["name"] == name)
        .unwrap_or_else(|| panic!("no {name} row: {rows:?}"))
}

#[test]
fn doctor_env_skips_the_rows_only_a_release_reads() {
    let t = tempfile::tempdir().unwrap();
    let rows = rows(t.path(), &["--env", "zagros-dev"]);
    for name in RELEASE_ROWS {
        let r = row(&rows, name);
        assert_eq!(r["ok"], true, "{r}");
        let detail = r["detail"].as_str().unwrap();
        assert!(
            detail.starts_with("not checked: declared:") && detail.contains("--env"),
            "{r}"
        );
        assert_eq!(r["skipped"], true, "a declared skip did not run: {r}");
    }
    // What a stand-up needs is still checked under --env.
    let git = row(&rows, "tool:git");
    assert_eq!(git["ok"], false, "{git}");
}

#[test]
fn doctor_without_env_still_requires_them_before_a_release() {
    let t = tempfile::tempdir().unwrap();
    let rows = rows(t.path(), &[]);
    for name in ["tool:gh", "tool:image-digest", "tool:crane"] {
        assert_eq!(row(&rows, name)["ok"], false, "{}", row(&rows, name));
    }
}
