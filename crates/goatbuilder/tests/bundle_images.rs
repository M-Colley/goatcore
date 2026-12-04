//! `goatbuilder bundle <env> --site <site>` (docs/design/site-bundle.md, build
//! order step 2, the images): on a goatlite checkout, every image the lite
//! preset pins is copied by digest into one OCI layout and named in
//! manifest.json; a dry run writes nothing; without crane nothing is written
//! (GB-455); a copy that changes a digest is refused.

use std::path::{Path, PathBuf};
use std::process::Command;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap()
}

/// A goatlite checkout: the learner's file, the pin tables and the script that
/// lists the images.
fn lite_checkout() -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    let d = t.path();
    std::fs::write(d.join("goatlite.yaml"), "schema: goatbuilder/v1\npreset: lite\nlite:\n  name: pasture\n  host: 192.0.2.10\n  ssh_user: ubuntu\n  admin: admin@example.org\n").unwrap();
    for f in ["ops/scripts/standup-images.py", "ops/scripts/goatlite-render.py", "ops/pins/fleet-pins.yaml", "ops/pins/lite-pins.yaml", "ops/ansible/group_vars/all.yml"] {
        let to = d.join(f);
        std::fs::create_dir_all(to.parent().unwrap()).unwrap();
        if repo().join(f).is_file() {
            std::fs::copy(repo().join(f), &to).unwrap();
        }
    }
    copy_dir(&repo().join("ops/consistency"), &d.join("ops/consistency"));
    copy_dir(&repo().join("ops/scripts/lib"), &d.join("ops/scripts/lib"));
      // This checkout's roles download nothing (tests/bundle_binaries.rs covers bin/).
    std::fs::write(d.join("ops/scripts/bundle-binaries.py"), "print('[]')\n").unwrap();
    t
}

fn copy_dir(from: &Path, to: &Path) {
    if !from.is_dir() {
        return;
    }
    std::fs::create_dir_all(to).unwrap();
    for e in std::fs::read_dir(from).unwrap() {
        let e = e.unwrap();
        if e.file_type().unwrap().is_dir() {
            copy_dir(&e.path(), &to.join(e.file_name()));
        } else {
            std::fs::copy(e.path(), to.join(e.file_name())).unwrap();
        }
    }
}

/// A stand-in crane on PATH: `pull --format oci <ref>... <dir>` writes an OCI
/// index naming each ref's digest (or a changed digest when told to);
/// `version` prints one.
fn fake_crane(dir: &Path, change: bool) -> PathBuf {
    let bin = dir.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    let body = format!(
        "#!/usr/bin/env python3\nimport json, os, sys\nif sys.argv[1] == 'version':\n    print('v0.20.2'); sys.exit(0)\nargs = [a for a in sys.argv[2:] if a not in ('--format', 'oci')]\nrefs, out = args[:-1], args[-1]\nos.makedirs(out, exist_ok=True)\nds = [r.rsplit('@', 1)[1] for r in refs]\nif {change}: ds[0] = 'sha256:' + '0' * 64\njson.dump({{'schemaVersion': 2, 'manifests': [{{'digest': d}} for d in ds]}}, open(os.path.join(out, 'index.json'), 'w'))\n",
        change = if change { "True" } else { "False" }
    );
    std::fs::write(bin.join("crane"), body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(bin.join("crane"), std::fs::Permissions::from_mode(0o755)).unwrap();
    }
    bin
}

fn run(root: &Path, path: &str, extra: &[&str]) -> (i32, String) {
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["-o", "json", "bundle", "-C"])
        .arg(root)
        .args(["pasture", "--site", "pasture", "--out"])
        .arg(root.join("out"))
        .args(extra)
        .env("PATH", path)
        .env("HOME", root.join("home"))
        .output()
        .unwrap();
    (o.status.code().unwrap_or(-1), format!("{}{}", String::from_utf8_lossy(&o.stdout), String::from_utf8_lossy(&o.stderr)))
}

fn pinned(root: &Path) -> Vec<String> {
    let o = Command::new("python3").arg(root.join("ops/scripts/standup-images.py")).args(["--preset", "lite"]).current_dir(root).output().unwrap();
    String::from_utf8_lossy(&o.stdout).lines().map(String::from).filter(|l| !l.is_empty()).collect()
}

fn system_path() -> String {
    std::env::var("PATH").unwrap_or_default()
}

#[test]
fn the_bundle_holds_every_pinned_digest() {
    let t = lite_checkout();
    let refs = pinned(t.path());
    assert!(refs.len() >= 5, "the lite preset pins images: {refs:?}");
    let bin = fake_crane(t.path(), false);
    let (rc, out) = run(t.path(), &format!("{}:{}", bin.display(), system_path()), &[]);
    assert_eq!(rc, 0, "{out}");
    let m: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(t.path().join("out/manifest.json")).unwrap()).unwrap();
    assert_eq!(m["schema"], "goatbuilder.site-bundle/v1");
    let digests: Vec<&str> = m["items"].as_array().unwrap().iter().map(|i| i["digest"].as_str().unwrap()).collect();
    for r in &refs {
        assert!(digests.contains(&r.rsplit_once('@').unwrap().1), "{r} is in the manifest");
    }
    assert_eq!(m["tools"][0]["name"], "crane");
    assert_eq!(m["tools"][0]["version"], "v0.20.2");
}

#[test]
fn a_dry_run_writes_nothing() {
    let t = lite_checkout();
    let bin = fake_crane(t.path(), false);
    let (rc, out) = run(t.path(), &format!("{}:{}", bin.display(), system_path()), &["--dry-run"]);
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("crane pull --format oci"), "{out}");
    assert!(!t.path().join("out").exists());
}

#[test]
fn without_crane_nothing_is_written() {
    let t = lite_checkout();
    // A PATH with python3 and git but no crane.
    let dir = t.path().join("nocrane");
    std::fs::create_dir_all(&dir).unwrap();
    for tool in ["python3", "git"] {
        if let Some(p) = std::env::split_paths(&system_path()).map(|d| d.join(tool)).find(|p| p.is_file()) {
            std::os::unix::fs::symlink(p, dir.join(tool)).unwrap();
        }
    }
    let (rc, out) = run(t.path(), &dir.display().to_string(), &[]);
    assert_ne!(rc, 0, "{out}");
    assert!(out.contains("GB-455"), "{out}");
    assert!(!t.path().join("out/manifest.json").exists());
}

#[test]
fn a_copy_that_changes_a_digest_is_refused() {
    let t = lite_checkout();
    let bin = fake_crane(t.path(), true);
    let (rc, out) = run(t.path(), &format!("{}:{}", bin.display(), system_path()), &[]);
    assert_ne!(rc, 0, "{out}");
    assert!(out.contains("does not hold the pinned digest"), "{out}");
    assert!(!t.path().join("out/manifest.json").exists());
}

/// The bundle names each image in its layout by its pin, so a host's
/// `docker load` registers it under the digest the pre-pull looks for.
#[test]
fn the_layout_names_each_image_by_its_pin() {
    let t = lite_checkout();
    let refs = pinned(t.path());
    let bin = fake_crane(t.path(), false);
    let (rc, out) = run(t.path(), &format!("{}:{}", bin.display(), system_path()), &[]);
    assert_eq!(rc, 0, "{out}");
    let idx: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(t.path().join("out/images/index.json")).unwrap()).unwrap();
    let names: Vec<&str> = idx["manifests"].as_array().unwrap().iter().map(|m| m["annotations"]["io.containerd.image.name"].as_str().unwrap()).collect();
    for r in &refs {
        let (name, digest) = r.rsplit_once('@').unwrap();
        let repo = name.rsplit_once(':').filter(|(_, t)| !t.contains('/')).map(|(n, _)| n).unwrap_or(name);
        assert!(names.contains(&format!("{repo}@{digest}").as_str()), "{r}: {names:?}");
    }
}

/// standup --bundle and join-node --bundle refuse, before phase 1, a bundle
/// that is not this run's (GB-458).
#[test]
fn a_bundle_for_another_run_is_refused_before_phase_1() {
    let t = lite_checkout();
    let bin = fake_crane(t.path(), false);
    let (rc, out) = run(t.path(), &format!("{}:{}", bin.display(), system_path()), &[]);
    assert_eq!(rc, 0, "{out}");
    let m = t.path().join("out/manifest.json");
    let text = std::fs::read_to_string(&m).unwrap();
    std::fs::write(&m, text.replace("\"site\": \"pasture\"", "\"site\": \"meadow\"")).unwrap();
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["standup", "-C"])
        .arg(t.path())
        .args(["pasture", "--site", "pasture", "--dry-run", "--bundle"])
        .arg(t.path().join("out"))
        .env("HOME", t.path().join("home"))
        .output()
        .unwrap();
    let text = format!("{}{}", String::from_utf8_lossy(&o.stdout), String::from_utf8_lossy(&o.stderr));
    assert!(!o.status.success() && text.contains("GB-458") && text.contains("built for pasture/meadow"), "{text}");
}
