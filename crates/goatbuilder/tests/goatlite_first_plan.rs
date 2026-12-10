//! A goatlite's first standup, planned from a checkout that holds only the
//! learner's `goatlite.yaml` (docs/tutorials/00-goatlite.md §5).
//!
//! Phase 1 renders the goatnet's config surface from that file
//! (ops/scripts/goatlite-render.py), founder declaration included, so the plan
//! made before phase 1 neither tells the learner to author the surface by hand
//! nor shows phase 11 as the person's step when the declared secrets posture
//! keeps a copy of the bootstrap token: the run mints it (ADR 1274).

#[path = "common/test_home.rs"]
mod test_home;
use std::path::{Path, PathBuf};
use std::process::Command;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .expect("repo root")
}

const FOUR_FACTS: &str = "schema: goatbuilder/v1\npreset: lite\nlite:\n  name: pasture\n  host: 192.0.2.50\n  ssh_user: ubuntu\n  admin: admin@example.org\n";

/// The dry run's rows, `(name, detail)`, for a checkout of `goatlite.yaml` and the
/// repository's secrets posture (the module every run asks which store is in force).
fn first_plan(posture: bool) -> Vec<(String, String)> {
    let dir = tempfile::tempdir().unwrap();
    std::fs::write(dir.path().join("goatlite.yaml"), FOUR_FACTS).unwrap();
    if posture {
        std::fs::create_dir_all(dir.path().join("ops")).unwrap();
        std::os::unix::fs::symlink(repo().join("ops/secrets"), dir.path().join("ops/secrets"))
            .unwrap();
    }
    let o = test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
        .args([
            "-o",
            "json",
            "standup",
            "-C",
            dir.path().to_str().unwrap(),
            "pasture",
            "--dry-run",
        ])
        .env("GOAT_MESH_PROBE", "0")
        .env_remove("GOAT_SECRET_STORE")
        .env_remove("GOAT_LITE_CONFIG")
        .env_remove("GOAT_BUILDER_CONFIG")
        .output()
        .expect("run goatbuilder");
    let out = String::from_utf8_lossy(&o.stdout).to_string();
    assert!(
        o.status.success(),
        "the lite dry run plans: {out}{}",
        String::from_utf8_lossy(&o.stderr)
    );
    let plan: serde_json::Value = serde_json::from_str(&out).expect("the dry run's JSON");
    plan["checks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| {
            (
                c["name"].as_str().unwrap_or("").to_string(),
                c["detail"].as_str().unwrap_or("").to_string(),
            )
        })
        .collect()
}

#[test]
fn the_first_plan_does_not_ask_the_learner_to_author_what_phase_1_renders() {
    for posture in [false, true] {
        let rows = first_plan(posture);
        assert!(
            rows.iter()
                .any(|(_, d)| d.contains("goatlite: render the config surface from goatlite.yaml")),
            "phase 1 renders the surface: {rows:?}"
        );
        let author: Vec<&String> = rows
            .iter()
            .map(|(_, d)| d)
            .filter(|d| d.contains("does not exist") || d.contains("Author it first"))
            .collect();
        assert!(
            author.is_empty(),
            "a goatlite's surface is rendered by phase 1, not authored: {author:?}"
        );
    }
}

#[test]
fn the_first_plan_shows_phase_11_as_the_lite_run_does_it() {
    let rows = first_plan(true);
    let p11: Vec<&String> = rows
        .iter()
        .filter(|(n, d)| n == "phase" && d.starts_with("=== Phase 11 "))
        .map(|(_, d)| d)
        .collect();
    assert!(!p11.is_empty(), "phase 11 is planned: {rows:?}");
    assert!(
        p11.iter().all(|d| !d.contains("[MANUAL]")),
        "the env-file posture keeps the token, so the run mints it (ADR 1274): {p11:?}"
    );
    assert!(
        p11.iter()
            .any(|d| d.contains("the bootstrap NetBird identity")),
        "{p11:?}"
    );
}

/// Phase 12's ACL play reaches the management API at the name phase 1 renders,
/// public_mgmt_fqdn: netbird.<lite.zone> (ops/scripts/goatlite-render.py). The plan
/// is made before phase 1 writes it, and phase 12 in that same run was given an
/// empty host (`netbird_mgmt_url=https://`).
#[test]
fn the_first_plan_gives_phase_12_the_management_name_phase_1_renders() {
    let rows = first_plan(true);
    let urls: Vec<String> = rows
        .iter()
        .filter_map(|(_, d)| {
            d.split_once("netbird_mgmt_url=")
                .map(|x| x.1.split_whitespace().next().unwrap_or("").to_string())
        })
        .collect();
    assert!(
        !urls.is_empty(),
        "phase 12 passes the management URL: {rows:?}"
    );
    for u in &urls {
        assert_eq!(u, "https://netbird.pasture.lan", "{rows:?}");
    }
}
