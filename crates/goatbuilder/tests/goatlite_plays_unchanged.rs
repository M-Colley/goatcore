//! The plays a goatlite runs, on each profile, are recorded in
//! `tests/fixtures/goatlite-plays.golden.json`. `ops/scripts/standup-images.py
//! --preset lite` reads that record to list the images those plays' roles run
//! (docs/design/goatlite.md §11), so the record must name what `standup` plans
//! today. This test plans the goatlite fixture with `standup --dry-run -o json` on
//! both profiles and compares the playbooks its ansible commands run with the
//! record.
//!
//! A change that adds or removes a goatlite play regenerates the record in the same
//! change:
//! `GOATBUILDER_GOLDEN=overwrite cargo test -p goatbuilder --test goatlite_plays_unchanged`.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::process::Command;

#[path = "common/test_home.rs"]
mod test_home;

const FIXTURE: &str = "goatnet-from-scratch/00-goatlite";

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .expect("repo root")
}

fn golden_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/goatlite-plays.golden.json")
}

/// The playbooks (`<name>.yml` in ops/ansible) the plan's ansible commands run.
fn plays(profile: &str) -> Vec<String> {
    let dir = tempfile::tempdir().unwrap();
    std::fs::create_dir_all(dir.path().join("ops/goatbuilder")).unwrap();
    let config = repo()
        .join("ops/goatbuilder/fixtures")
        .join(FIXTURE)
        .join("goatbuilder.yaml");
    std::fs::copy(&config, dir.path().join("ops/goatbuilder/goatbuilder.yaml")).unwrap();
    let o = test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
        .args([
            "-o",
            "json",
            "standup",
            "-C",
            dir.path().to_str().unwrap(),
            "pasture",
            "--site",
            "pasture",
            "--profile",
            profile,
            "--dry-run",
        ])
        .env("GOAT_MESH_PROBE", "0")
        .env_remove("GOAT_AWS_PROFILE")
        .env_remove("OWNER_EMAIL")
        .output()
        .expect("run goatbuilder");
    let out = String::from_utf8_lossy(&o.stdout).to_string();
    assert!(
        o.status.success(),
        "{FIXTURE} ({profile}): {out}{}",
        String::from_utf8_lossy(&o.stderr)
    );
    let v: serde_json::Value = serde_json::from_str(&out).unwrap();
    let ansible = repo().join("ops/ansible");
    let mut names = BTreeSet::new();
    for row in v["checks"].as_array().unwrap() {
        let detail = row["detail"].as_str().unwrap_or_default();
        if row["name"] != "cmd"
            || !(detail.contains("ansible-preflight.sh") || detail.contains("ansible-playbook"))
        {
            continue;
        }
        for word in detail.split(|c: char| c.is_whitespace() || c == '\'' || c == '"') {
            let is_name = word.ends_with(".yml")
                && word.len() > 4
                && word
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_' || c == '.');
            if is_name && ansible.join(word).is_file() {
                names.insert(word.to_string());
            }
        }
    }
    names.into_iter().collect()
}

#[test]
fn the_goatlite_play_record_is_current() {
    let mut now = serde_json::Map::new();
    for profile in ["lan", "internet"] {
        let p = plays(profile);
        assert!(
            p.iter().any(|n| n == "site-bootstrap.yml"),
            "{profile}: the plan was read: {p:?}"
        );
        now.insert(profile.to_string(), serde_json::json!(p));
    }
    let now = serde_json::Value::Object(now);
    if std::env::var("GOATBUILDER_GOLDEN").as_deref() == Ok("overwrite") {
        std::fs::write(
            golden_path(),
            serde_json::to_string_pretty(&now).unwrap() + "\n",
        )
        .unwrap();
        return;
    }
    let was: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(golden_path()).expect("the recorded plays"))
            .unwrap();
    assert_eq!(
        was, now,
        "the plays a goatlite runs changed: regenerate the record (see this file's header)"
    );
}
