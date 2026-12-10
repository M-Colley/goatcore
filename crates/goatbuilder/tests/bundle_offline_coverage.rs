//! `standup --offline --bundle DIR` (docs/design/site-bundle.md section 6): before
//! phase 1 the run compares the bundle with what the run needs, and refuses with
//! GB-548, naming each missing item, when anything is missing:
//!
//! - every image the site's pins name, by digest, in the bundle's image layout;
//! - every binary the roles download (`ops/scripts/bundle-binaries.py --arch`
//!   for the bundle's architecture) under `bin/<sha256>`; a download with no
//!   declared digest cannot be carried and is missing too;
//! - packages, while the bundle says it holds none (`not_in_bundle`).
//!
//! An online run with the same bundle is not checked: it fetches what the bundle
//! lacks. The checkout here is a goatlite's; the binaries list is a stand-in
//! script with the real one's output shape.

use std::path::{Path, PathBuf};
use std::process::Command;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

/// The digest of the stand-in key's bytes, "key" (sha256sum).
const DECLARED: &str = "2c70e12b7a0646f92279f427c7b38e7334d8e5389cff167a1dc30e73f826b683";

/// A goatlite checkout with a stand-in bundle-binaries.py: one download with a
/// declared digest and a URL learned at run time (so `bundle` names it and
/// fetches nothing), one the site selects none of and, when `undigested`, one
/// verified after it (no declared digest).
fn lite_checkout(undigested: bool) -> tempfile::TempDir {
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
    let undigested_row = if undigested {
        r#" {"file": "roles/goat-get/tasks/main.yml", "task": "goat-get | fetch the release", "check": "verified-after", "sha256": null, "item": null, "url": "https://example.org/goat-get.tar.gz", "dest": "/opt/goat-get.tar.gz", "kind": "binary"},
"#
    } else {
        ""
    };
    let rows = format!(
        r#"[{{"file": "roles/docker-engine/tasks/main.yml", "task": "Add Docker apt signing key", "check": "declared", "sha256": "{DECLARED}", "item": null, "url": null, "dest": "/etc/apt/keyrings/docker.asc", "kind": "key"}},
{undigested_row} {{"file": "roles/rathole/tasks/main.yml", "task": "rathole | download", "check": "unselected", "sha256": null, "item": null, "url": null, "dest": "/usr/local/bin/rathole", "kind": "binary"}}]"#
    );
    std::fs::write(d.join("ops/scripts/bundle-binaries.py"), format!("import sys\nassert sys.argv[1:5] == ['--arch', 'amd64', '--group', 'pasture_hosts'], sys.argv\nprint('''{rows}''')\n")).unwrap();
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

/// A stand-in crane, as in tests/bundle_images.rs: the layout's index names
/// each pinned digest.
fn fake_crane(dir: &Path) -> PathBuf {
    let bin = dir.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    let body = "#!/usr/bin/env python3\nimport json, os, sys\nif sys.argv[1] == 'version':\n    print('v0.20.2'); sys.exit(0)\nargs = [a for a in sys.argv[2:] if a not in ('--format', 'oci')]\nrefs, out = args[:-1], args[-1]\nos.makedirs(out, exist_ok=True)\njson.dump({'schemaVersion': 2, 'manifests': [{'digest': r.rsplit('@', 1)[1]} for r in refs]}, open(os.path.join(out, 'index.json'), 'w'))\n";
    std::fs::write(bin.join("crane"), body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(bin.join("crane"), std::fs::Permissions::from_mode(0o755))
            .unwrap();
    }
    bin
}

/// The site's bundle, as `goatbuilder bundle` writes it with no --ubuntu.
fn built(t: &tempfile::TempDir) -> PathBuf {
    let path = format!(
        "{}:{}",
        fake_crane(t.path()).display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["bundle", "-C"])
        .arg(t.path())
        .args(["pasture", "--site", "pasture", "--arch", "amd64", "--out"])
        .arg(t.path().join("out"))
        .env("PATH", path)
        .env("HOME", t.path().join("home"))
        .output()
        .unwrap();
    assert!(
        o.status.success(),
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    );
    t.path().join("out")
}

fn standup(t: &tempfile::TempDir, bundle: &Path, offline: bool) -> (bool, String) {
    let mut c = Command::new(env!("CARGO_BIN_EXE_goatbuilder"));
    if offline {
        c.arg("--offline");
    }
    let o = c
        .args(["standup", "-C"])
        .arg(t.path())
        .args(["pasture", "--site", "pasture", "--dry-run", "--bundle"])
        .arg(bundle)
        .env("HOME", t.path().join("home"))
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

fn manifest(b: &Path) -> serde_json::Value {
    serde_json::from_str(&std::fs::read_to_string(b.join("manifest.json")).unwrap()).unwrap()
}

/// Everything the run needs is in the bundle: the binaries under bin/<sha256>,
/// each a manifest item of kind binary with the dest its role downloads to (the
/// run puts it there), and the manifest no longer says packages are left out.
fn complete(b: &Path) {
    std::fs::create_dir_all(b.join("bin")).unwrap();
    std::fs::write(b.join("bin").join(DECLARED), "key").unwrap();
    let mut m = manifest(b);
    m["not_in_bundle"] = serde_json::json!([]);
    m["items"].as_array_mut().unwrap().push(serde_json::json!({
        "kind": "binary", "name": "docker.asc", "digest": format!("sha256:{DECLARED}"), "source": format!("bin/{DECLARED}"),
        "url": "https://download.docker.com/linux/ubuntu/gpg", "dest": "/etc/apt/keyrings/docker.asc",
        "file": "roles/docker-engine/tasks/main.yml", "task": "Add Docker apt signing key", "item": null,
    }));
    std::fs::write(
        b.join("manifest.json"),
        serde_json::to_string_pretty(&m).unwrap(),
    )
    .unwrap();
}

/// The bundle's binary items, changed by `f`.
fn binary_items(b: &Path, f: impl Fn(&mut Vec<serde_json::Value>)) {
    let mut m = manifest(b);
    let items = m["items"].as_array_mut().unwrap();
    let mut bins: Vec<serde_json::Value> = items
        .iter()
        .filter(|i| i["kind"] == "binary")
        .cloned()
        .collect();
    items.retain(|i| i["kind"] != "binary");
    f(&mut bins);
    items.extend(bins);
    std::fs::write(
        b.join("manifest.json"),
        serde_json::to_string_pretty(&m).unwrap(),
    )
    .unwrap();
}

/// The run puts each download in place from the manifest's binary items, so a
/// file under bin/ the manifest does not list, or lists for another dest, is not
/// put where the role looks, and the role would fetch it.
#[test]
fn a_binary_the_manifest_does_not_place_at_its_roles_dest_is_named() {
    let t = lite_checkout(false);
    let b = built(&t);
    complete(&b);
    binary_items(&b, |v| v.clear());
    let (ok, out) = standup(&t, &b, true);
    assert!(
        !ok && out.contains("GB-548")
            && out.contains("Add Docker apt signing key")
            && out.contains("no binary item"),
        "{out}"
    );

    complete(&b);
    binary_items(&b, |v| {
        v.iter_mut()
            .for_each(|i| i["dest"] = serde_json::json!("/etc/apt/keyrings/other.asc"))
    });
    let (ok, out) = standup(&t, &b, true);
    assert!(
        !ok && out.contains("GB-548") && out.contains("/etc/apt/keyrings/docker.asc"),
        "{out}"
    );
}

/// With no manifest the run could put no download in place, so it is refused
/// before phase 1 (GB-458, as for any --bundle run).
#[test]
fn a_bundle_with_no_manifest_is_refused_offline() {
    let t = lite_checkout(false);
    let b = built(&t);
    complete(&b);
    std::fs::remove_file(b.join("manifest.json")).unwrap();
    let (ok, out) = standup(&t, &b, true);
    assert!(
        !ok && out.contains("GB-458")
            && out.contains("manifest.json")
            && out.contains("Nothing was changed"),
        "{out}"
    );
}

#[test]
fn an_offline_run_names_each_item_the_bundle_lacks_before_phase_1() {
    let t = lite_checkout(true);
    let b = built(&t);
    let (ok, out) = standup(&t, &b, true);
    assert!(!ok, "{out}");
    assert!(out.contains("GB-548"), "{out}");
    // The packages it says it does not hold, each binary by its task and digest,
    // and the download that has no digest to carry it by.
    assert!(out.contains("packages"), "{out}");
    assert!(
        out.contains("Add Docker apt signing key") && out.contains(DECLARED),
        "{out}"
    );
    assert!(out.contains("goat-get | fetch the release"), "{out}");
    // An unselected download is not needed by this site.
    assert!(!out.contains("rathole"), "{out}");
    // Refused before phase 1: no phase is planned or run.
    assert!(!out.contains("Phase 1 "), "{out}");
    assert!(out.contains("Nothing was changed"), "{out}");
}

#[test]
fn an_image_whose_digest_is_not_in_the_layout_is_named() {
    let t = lite_checkout(false);
    let b = built(&t);
    complete(&b);
    let index = b.join("images/index.json");
    let mut i: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&index).unwrap()).unwrap();
    let gone = i["manifests"][0]["digest"].as_str().unwrap().to_string();
    i["manifests"].as_array_mut().unwrap().remove(0);
    std::fs::write(&index, i.to_string()).unwrap();
    let (ok, out) = standup(&t, &b, true);
    assert!(
        !ok && out.contains("GB-548") && out.contains(&gone),
        "{out}"
    );
    assert!(
        !out.contains("Add Docker apt signing key"),
        "only the missing item is named: {out}"
    );
}

#[test]
fn a_bundle_that_holds_everything_passes_the_check() {
    let t = lite_checkout(false);
    let b = built(&t);
    complete(&b);
    let (_, out) = standup(&t, &b, true);
    assert!(!out.contains("GB-548"), "{out}");
}

/// On a goatlite the binaries are listed for what a goatlite runs
/// (`bundle-binaries.py --preset lite`): a download only another kind of site
/// runs, with no digest to carry it by, is not demanded.
#[test]
fn a_goatlite_is_checked_for_the_downloads_a_goatlite_runs() {
    let t = lite_checkout(true);
    let script = t.path().join("ops/scripts/bundle-binaries.py");
    let body = std::fs::read_to_string(&script).unwrap();
    // The stand-in lists the undigested download unless it is asked for a goatlite's.
    let lite = body.replace("print('''", "rows = '''").replace("''')\n", "'''\nif '--preset' in sys.argv and sys.argv[sys.argv.index('--preset') + 1] == 'lite':\n    import json\n    print(json.dumps([r for r in json.loads(rows) if r['check'] != 'verified-after']))\nelse:\n    print(rows)\n");
    assert_ne!(body, lite);
    std::fs::write(&script, lite).unwrap();
    let b = built(&t);
    complete(&b);
    let (_, out) = standup(&t, &b, true);
    assert!(!out.contains("GB-548"), "{out}");
}

#[test]
fn an_online_run_is_not_checked_for_coverage() {
    let t = lite_checkout(true);
    let b = built(&t);
    let (_, out) = standup(&t, &b, false);
    assert!(!out.contains("GB-548"), "{out}");
}

#[test]
fn a_binary_whose_bytes_do_not_have_its_digest_is_named() {
    let t = lite_checkout(false);
    let b = built(&t);
    complete(&b);
    std::fs::write(b.join("bin").join(DECLARED), "another key").unwrap();
    let (ok, out) = standup(&t, &b, true);
    assert!(
        !ok && out.contains("GB-548")
            && out.contains("Add Docker apt signing key")
            && out.contains("does not have that digest"),
        "{out}"
    );
}

/// The package mirror as `goatbuilder bundle --ubuntu` writes it: the declared
/// set in packages.txt, one manifest item per mirrored .deb, and a set package
/// the release does not carry under not_in_bundle.
fn with_packages(b: &Path, pool_has_curl: bool) {
    std::fs::write(b.join("packages.txt"), "curl\nchrony\nnot-in-noble\n").unwrap();
    let deb = "apt/pool/main/c/curl/curl_8.5.0_amd64.deb";
    std::fs::create_dir_all(b.join(deb).parent().unwrap()).unwrap();
    if pool_has_curl {
        std::fs::write(b.join(deb), "deb").unwrap();
    }
    let mut m = manifest(b);
    let items = m["items"].as_array_mut().unwrap();
    items.push(serde_json::json!({"kind": "package", "name": "curl", "version": "8.5.0", "arch": "amd64", "digest": "sha256:00", "source": deb}));
    m["not_in_bundle"] = serde_json::json!([{"kind": "package", "name": "not-in-noble", "why": "the release does not carry it"}]);
    std::fs::write(
        b.join("manifest.json"),
        serde_json::to_string_pretty(&m).unwrap(),
    )
    .unwrap();
}

#[test]
fn each_declared_package_is_a_mirrored_item_or_named() {
    let t = lite_checkout(false);
    let b = built(&t);
    complete(&b);
    with_packages(&b, false);
    let (ok, out) = standup(&t, &b, true);
    assert!(!ok && out.contains("GB-548"), "{out}");
    // Declared and not mirrored; mirrored but its file is not in the pool; left
    // out by the build, with its reason.
    assert!(out.contains("package chrony"), "{out}");
    assert!(
        out.contains("package curl") && out.contains("curl_8.5.0_amd64.deb"),
        "{out}"
    );
    assert!(
        out.contains("package not-in-noble") && out.contains("the release does not carry it"),
        "{out}"
    );
}

/// Docker's packages, as `goatbuilder bundle --ubuntu` mirrors them from Docker's
/// own apt source (apt/sources/docker/, ops/goatbuilder/apt-sources.yaml): each a
/// mirrored item whose file is in the bundle, so the run needs nothing more.
fn with_docker_source(b: &Path, held: bool) {
    let names = [
        "docker-ce",
        "docker-ce-cli",
        "containerd.io",
        "docker-buildx-plugin",
        "docker-compose-plugin",
    ];
    std::fs::write(b.join("packages.txt"), names.join("\n") + "\n").unwrap();
    let mut m = manifest(b);
    let items = m["items"].as_array_mut().unwrap();
    for n in names {
        let deb = format!("apt/sources/docker/dists/noble/pool/stable/amd64/{n}_1_amd64.deb");
        std::fs::create_dir_all(b.join(&deb).parent().unwrap()).unwrap();
        if held || n != "containerd.io" {
            std::fs::write(b.join(&deb), "deb").unwrap();
        }
        items.push(serde_json::json!({"kind": "package", "name": n, "version": "1", "arch": "amd64", "digest": "sha256:00", "source": deb}));
    }
    m["apt_sources"] = serde_json::json!([{"name": "docker", "uri": "https://download.docker.com/linux/ubuntu", "suite": "noble", "components": ["stable"], "key_sha256": "1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570", "key": "apt/sources/docker/key.asc"}]);
    std::fs::write(
        b.join("manifest.json"),
        serde_json::to_string_pretty(&m).unwrap(),
    )
    .unwrap();
}

#[test]
fn docker_s_packages_from_docker_s_source_cover_the_run() {
    let t = lite_checkout(false);
    let b = built(&t);
    complete(&b);
    with_docker_source(&b, true);
    let (_, out) = standup(&t, &b, true);
    assert!(!out.contains("GB-548"), "{out}");
}

#[test]
fn a_package_of_docker_s_source_whose_file_is_not_in_the_bundle_is_named() {
    let t = lite_checkout(false);
    let b = built(&t);
    complete(&b);
    with_docker_source(&b, false);
    let (ok, out) = standup(&t, &b, true);
    assert!(
        !ok && out.contains("GB-548")
            && out.contains("package containerd.io")
            && out.contains("apt/sources/docker/"),
        "{out}"
    );
}
