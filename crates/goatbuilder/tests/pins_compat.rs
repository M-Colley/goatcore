//! The pin table of the last goatbuilder release is accepted by this build
//! (ADR 1315, gate 3; docs/design/contract-compatibility-gates.md section 3.2).
//!
//! The pin table has no schema file: its rules are code in `src/pins.rs`, so
//! the gate runs this build over the release's own table. The release is the
//! newest `goatbuilder/v<x.y.z>` tag reachable from HEAD, read with `git show`.
//! The public table declares no goatnet, so the tree gets a synthetic one,
//! `zagros`, the way `first_bite_public_pins.rs` does; a row with no public
//! image is declared absent on it. The release's target types and platform
//! families come with its table, since the table places components by them.
//! The intent schema is this build's: the rendered intent is this build's
//! output, and a newer build is not held to an older reader of it.
//!
//! The test needs the release tags in the checkout (`fetch-depth: 0` in CI).

use std::path::{Path, PathBuf};
use std::process::Command;

const GROUP: &str = "zagros_hosts";

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn git(args: &[&str]) -> Vec<u8> {
    let o = Command::new("git")
        .arg("-C")
        .arg(repo())
        .args(args)
        .output()
        .expect("git runs");
    assert!(
        o.status.success(),
        "git {}: {}",
        args.join(" "),
        String::from_utf8_lossy(&o.stderr)
    );
    o.stdout
}

/// The newest `goatbuilder/v<x.y.z>` tag reachable from HEAD and not on HEAD
/// itself, so a tag push compares the new release with the one before it; a
/// `-rc.N` tag is not a release.
fn last_release() -> String {
    let out = String::from_utf8(git(&[
        "tag",
        "--merged",
        "HEAD",
        "--no-contains",
        "HEAD",
        "--list",
        "goatbuilder/v*",
    ]))
    .unwrap();
    out.lines()
        .filter_map(|t| {
            let v: Vec<u64> = t.strip_prefix("goatbuilder/v")?.split('.').map(|p| p.parse().ok()).collect::<Option<_>>()?;
            (v.len() == 3).then(|| ((v[0], v[1], v[2]), t.to_string()))
        })
        .max()
        .map(|(_, t)| t)
        .expect("no goatbuilder/v<x.y.z> tag reachable from HEAD: fetch the tags (git fetch --tags, or fetch-depth: 0)")
}

fn write(root: &Path, rel: &str, bytes: &[u8]) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, bytes).unwrap();
}

/// The release's pin table, target types and families, under a synthetic goatnet.
fn tree(root: &Path, tag: &str) {
    let names = String::from_utf8(git(&["ls-tree", "-r", "--name-only", tag])).unwrap();
    for f in names.lines() {
        let wanted = f.starts_with("ops/goatbuilder/targets/")
            || f.starts_with("ops/goatbuilder/families/")
            || f.starts_with("ops/consistency/python/")
            || [
                "ops/pins/parity-capabilities.yaml",
                "ops/pins/unmigrated-pins.txt",
                "ops/pins/generate-pins.py",
            ]
            .contains(&f);
        if wanted {
            write(root, f, &git(&["show", &format!("{tag}:{f}")]));
        }
    }
    let schema = "ops/consistency/schema/intent-v1.schema.json";
    write(root, schema, &std::fs::read(repo().join(schema)).unwrap());
    std::fs::create_dir_all(root.join("ops/ansible/group_vars").join(GROUP)).unwrap();

    let mut table: serde_yaml::Value =
        serde_yaml::from_slice(&git(&["show", &format!("{tag}:ops/pins/fleet-pins.yaml")]))
            .unwrap();
    assert_eq!(
        table["goatnets"],
        serde_yaml::from_str::<serde_yaml::Value>("{}").unwrap(),
        "the public table of {tag} declares no goatnet"
    );
    table["goatnets"] = serde_yaml::from_str(&format!("zagros:\n  members: [{GROUP}]\n")).unwrap();
    for (_, c) in table["components"]
        .as_mapping_mut()
        .expect("the table has components")
        .iter_mut()
    {
        if c["fleet"].is_null() {
            c["deviations"] =
                serde_yaml::from_str(&format!("{GROUP}: {{absent: true, reason: not run here}}"))
                    .unwrap();
        }
    }
    write(
        root,
        "ops/pins/fleet-pins.yaml",
        serde_yaml::to_string(&table).unwrap().as_bytes(),
    );
    write(
        root,
        "ops/pins/lite-pins.yaml",
        b"---\ngoatnets: {}\ncomponents: {}\n",
    );
}

#[test]
fn this_build_accepts_the_pin_table_of_the_last_release() {
    let tag = last_release();
    let dir = tempfile::tempdir().unwrap();
    tree(dir.path(), &tag);
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .arg("-C")
        .arg(dir.path())
        .arg("pins")
        .output()
        .unwrap();
    assert!(
        o.status.success(),
        "this build refuses the pin table of {tag} (exit {:?}). A pin table field or rule that \
         refuses a table the release accepted lands only in a major version \
         (the contract compatibility gates design, section 4).\n{}{}",
        o.status.code(),
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    );
    let rendered = std::fs::read_to_string(
        dir.path()
            .join("ops/ansible/group_vars")
            .join(GROUP)
            .join("pins.yml"),
    )
    .unwrap_or_default();
    assert!(
        !rendered.is_empty(),
        "this build accepted the pin table of {tag} but rendered no pins.yml for {GROUP}"
    );
}
