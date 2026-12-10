//! The site bundle's own signature (ADR 1279 decision 4; docs/design/site-bundle.md
//! section 3). `goatbuilder bundle --sign` signs manifest.json keylessly with
//! cosign, as the operator, writes manifest.json.sigstore.json beside it, checks
//! it as a run will and names the signer. A run with `--bundle` names the signer
//! of a signature that verifies, refuses one that does not (GB-621) before phase
//! 1, and says a bundle with none is unsigned and accepted. cosign is a stand-in
//! that signs with the stand-in Sigstore of tests/support/sigstore.rs: it runs
//! this test binary's `stand_in_cosign`, which writes the signature and the
//! trusted root the run is given.

#[path = "support/sigstore.rs"]
mod sigstore;

use std::path::{Path, PathBuf};
use std::process::Command;

/// Who the stand-in signs as, and the issuer that vouches for it.
const SIGNER_REPO: &str = "example-org/site-ops";
const ISSUER: &str = "https://accounts.example.org";

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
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

/// A goatlite checkout whose stand-in bundle-binaries.py lists no download.
fn checkout() -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    let d = t.path();
    std::fs::write(d.join("goatlite.yaml"), "schema: goatbuilder/v1\npreset: lite\nlite:\n  name: pasture\n  host: 192.0.2.10\n  ssh_user: ubuntu\n  admin: admin@example.org\n").unwrap();
    for f in [
        "ops/scripts/standup-images.py",
        "ops/scripts/goatlite-render.py",
        "ops/pins/fleet-pins.yaml",
        "ops/pins/lite-pins.yaml",
        "ops/ansible/group_vars/all.yml",
    ] {
        let to = d.join(f);
        std::fs::create_dir_all(to.parent().unwrap()).unwrap();
        if repo().join(f).is_file() {
            std::fs::copy(repo().join(f), &to).unwrap();
        }
    }
    copy_dir(&repo().join("ops/consistency"), &d.join("ops/consistency"));
    copy_dir(&repo().join("ops/scripts/lib"), &d.join("ops/scripts/lib"));
    std::fs::write(d.join("ops/scripts/bundle-binaries.py"), "print('[]')\n").unwrap();
    t
}

fn executable(p: &Path, body: &str) {
    std::fs::write(p, body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o755)).unwrap();
    }
}

/// A directory holding a stand-in crane (as in tests/bundle_images.rs) and,
/// when `cosign` is given, a stand-in cosign with that body.
fn tools(dir: &Path, cosign: Option<&str>) -> PathBuf {
    let bin = dir.join("tools");
    std::fs::create_dir_all(&bin).unwrap();
    executable(&bin.join("crane"), "#!/usr/bin/env python3\nimport json, os, sys\nif sys.argv[1] == 'version':\n    print('v0.20.2'); sys.exit(0)\nargs = [a for a in sys.argv[2:] if a not in ('--format', 'oci')]\nrefs, out = args[:-1], args[-1]\nos.makedirs(out, exist_ok=True)\njson.dump({'schemaVersion': 2, 'manifests': [{'digest': r.rsplit('@', 1)[1]} for r in refs]}, open(os.path.join(out, 'index.json'), 'w'))\n");
    if let Some(body) = cosign {
        executable(&bin.join("cosign"), body);
    }
    bin
}

/// A cosign that signs with the stand-in Sigstore: this test binary's
/// `stand_in_cosign`, given cosign's arguments.
fn signing_cosign() -> String {
    let exe = std::env::current_exe().unwrap();
    format!("#!/bin/sh\nSTAND_IN_COSIGN=\"$*\" exec '{}' stand_in_cosign --exact --quiet --test-threads=1 >/dev/null\n", exe.display())
}

/// Not a test of its own: the stand-in cosign, when `STAND_IN_COSIGN` holds
/// `sign-blob --yes --bundle <signature> <file>`. It signs the file as the
/// stand-in signer and writes the stand-in Sigstore's trusted root where
/// `STAND_IN_ROOT` says, which the run reads after cosign returns.
#[test]
fn stand_in_cosign() {
    let Ok(args) = std::env::var("STAND_IN_COSIGN") else {
        return;
    };
    let a: Vec<&str> = args.split(' ').collect();
    assert_eq!(&a[..3], &["sign-blob", "--yes", "--bundle"], "{args}");
    let (sig, file) = (a[3], a[4]);
    let s = sigstore::Sigstore::new();
    let w = sigstore::Workflow {
        repo: SIGNER_REPO.into(),
        workflow: "build-bundle.yml".into(),
        tag: "v1".into(),
    };
    let leaf = sigstore::Leaf {
        issuer: Some(ISSUER),
        ..Default::default()
    };
    std::fs::write(
        sig,
        s.bundle_v03_with(
            &std::fs::read(file).unwrap(),
            &w,
            leaf,
            sigstore::Checkpoint::Good,
        ),
    )
    .unwrap();
    std::fs::write(std::env::var("STAND_IN_ROOT").unwrap(), s.trusted_root()).unwrap();
}

/// `goatbuilder bundle` into `<t>/out`, with `tools` first on PATH (and, when
/// `bare`, no other directory of PATH that holds a cosign).
fn bundle(t: &tempfile::TempDir, tools: &Path, extra: &[&str], bare: bool) -> (i32, String) {
    let path = std::env::var("PATH").unwrap_or_default();
    let rest = if bare {
        path.split(':')
            .filter(|d| !Path::new(d).join("cosign").exists())
            .collect::<Vec<_>>()
            .join(":")
    } else {
        path
    };
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["bundle", "-C"])
        .arg(t.path())
        .args(["pasture", "--site", "pasture", "--arch", "amd64", "--out"])
        .arg(t.path().join("out"))
        .args(extra)
        .env("PATH", format!("{}:{rest}", tools.display()))
        .env("HOME", t.path().join("home"))
        .env("STAND_IN_ROOT", t.path().join("trusted_root.json"))
        .env(
            "GOATBUILDER_UPDATE_TRUSTED_ROOT",
            t.path().join("trusted_root.json"),
        )
        .output()
        .unwrap();
    (
        o.status.code().unwrap_or(-1),
        format!(
            "{}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        ),
    )
}

/// `goatbuilder standup --dry-run --bundle <t>/out`, trusting the stand-in root.
fn standup(t: &tempfile::TempDir) -> (bool, String) {
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["standup", "-C"])
        .arg(t.path())
        .args(["pasture", "--site", "pasture", "--dry-run", "--bundle"])
        .arg(t.path().join("out"))
        .env("HOME", t.path().join("home"))
        .env(
            "GOATBUILDER_UPDATE_TRUSTED_ROOT",
            t.path().join("trusted_root.json"),
        )
        .output()
        .unwrap();
    (
        o.status.success(),
        format!(
            "{}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        ),
    )
}

const SIGNATURE: &str = "manifest.json.sigstore.json";

#[test]
fn bundle_sign_writes_the_signature_beside_the_manifest_and_names_who_signed() {
    let t = checkout();
    let (rc, out) = bundle(
        &t,
        &tools(t.path(), Some(&signing_cosign())),
        &["--sign"],
        false,
    );
    assert_eq!(rc, 0, "{out}");
    assert!(t.path().join("out").join(SIGNATURE).is_file(), "{out}");
    // The stand-in's certificate names its signer by a URI in this repository.
    assert!(
        out.contains(&format!("signed by https://github.com/{SIGNER_REPO}/"))
            && out.contains(&format!(" (issuer {ISSUER}), logged ")),
        "{out}"
    );
    assert!(out.contains("Rekor log index"), "{out}");
}

#[test]
fn a_run_names_the_signer_of_a_signed_bundle() {
    let t = checkout();
    let (rc, out) = bundle(
        &t,
        &tools(t.path(), Some(&signing_cosign())),
        &["--sign"],
        false,
    );
    assert_eq!(rc, 0, "{out}");
    let (ok, out) = standup(&t);
    assert!(ok, "{out}");
    assert!(
        out.contains(&format!("(issuer {ISSUER})"))
            && out.contains("Each item is still checked against this checkout"),
        "{out}"
    );
}

#[test]
fn a_run_refuses_a_bundle_whose_manifest_changed_after_it_was_signed() {
    let t = checkout();
    let (rc, out) = bundle(
        &t,
        &tools(t.path(), Some(&signing_cosign())),
        &["--sign"],
        false,
    );
    assert_eq!(rc, 0, "{out}");
    let m = t.path().join("out/manifest.json");
    let text = std::fs::read_to_string(&m)
        .unwrap()
        .replace("\"site\": \"pasture\"", "\"site\":  \"pasture\"");
    std::fs::write(&m, text).unwrap();
    let (ok, out) = standup(&t);
    assert!(!ok, "{out}");
    assert!(
        out.contains("GB-621: ") && out.contains("Nothing was changed"),
        "{out}"
    );
}

#[test]
fn a_run_accepts_an_unsigned_bundle_and_says_it_is_unsigned() {
    let t = checkout();
    let (rc, out) = bundle(&t, &tools(t.path(), None), &[], false);
    assert_eq!(rc, 0, "{out}");
    assert!(!t.path().join("out").join(SIGNATURE).exists());
    let (ok, out) = standup(&t);
    assert!(ok, "{out}");
    assert!(
        out.contains("unsigned. A run does not need the bundle's signature"),
        "{out}"
    );
}

#[test]
fn without_cosign_bundle_sign_writes_nothing() {
    let t = checkout();
    let (rc, out) = bundle(&t, &tools(t.path(), None), &["--sign"], true);
    assert_ne!(rc, 0, "{out}");
    assert!(
        out.contains("GB-620: ") && out.contains("Nothing was written"),
        "{out}"
    );
    assert!(!t.path().join("out/manifest.json").exists());
}

#[test]
fn a_cosign_that_fails_leaves_the_bundle_unsigned_with_no_signature_file() {
    let t = checkout();
    let failing =
        "#!/bin/sh\necho partial > \"$4\"\necho 'error signing: sign-in cancelled' >&2\nexit 1\n";
    let (rc, out) = bundle(&t, &tools(t.path(), Some(failing)), &["--sign"], false);
    assert_ne!(rc, 0, "{out}");
    assert!(
        out.contains("GB-620: cosign sign-blob exited 1") && out.contains("written, unsigned"),
        "{out}"
    );
    assert!(t.path().join("out/manifest.json").is_file(), "{out}");
    assert!(!t.path().join("out").join(SIGNATURE).exists(), "{out}");
}

#[test]
fn a_signature_that_does_not_verify_is_not_left_by_bundle_sign() {
    let t = checkout();
    // Signs, then changes the manifest, as a broken signer would.
    let body = format!(
        "{}\nfor a; do last=\"$a\"; done\necho >> \"$last\"\n",
        signing_cosign().replace("exec ", "")
    );
    let (rc, out) = bundle(&t, &tools(t.path(), Some(&body)), &["--sign"], false);
    assert_ne!(rc, 0, "{out}");
    assert!(
        out.contains("GB-621: ") && out.contains("written, unsigned"),
        "{out}"
    );
    assert!(!t.path().join("out").join(SIGNATURE).exists(), "{out}");
}

#[test]
fn explain_names_both_codes() {
    for code in ["GB-620", "GB-621"] {
        let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
            .args(["explain", code])
            .output()
            .unwrap();
        let text = String::from_utf8_lossy(&o.stdout);
        assert!(
            o.status.success() && text.contains("manifest.json"),
            "{code}: {text}"
        );
    }
}
