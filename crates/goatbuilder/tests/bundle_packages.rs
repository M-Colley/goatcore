//! `goatbuilder bundle <env> --site <site> --ubuntu <release>`: the package
//! mirror (docs/design/site-bundle.md sections 2 and 4, build order step 2).
//! The site's package set (ops/scripts/bundle-packages.py) is resolved by
//! ops/scripts/bundle-apt.sh in the release's container, pinned by digest in
//! ops/goatbuilder/bundle-ubuntu.yaml, and every package it mirrors is named in
//! manifest.json; one the release does not carry is listed as not in the
//! bundle. A release with no declared container is refused (GB-539), and so is
//! a run without docker (GB-540), before anything is written.

use std::path::{Path, PathBuf};
use std::process::Command;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap()
}

/// A goatlite checkout whose one node class installs chrony and docker-ce.
fn checkout() -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    let d = t.path();
    std::fs::write(d.join("goatlite.yaml"), "schema: goatbuilder/v1\npreset: lite\nlite:\n  name: pasture\n  host: 192.0.2.10\n  ssh_user: ubuntu\n  admin: admin@example.org\n").unwrap();
    for f in [
        "ops/scripts/standup-images.py",
        "ops/scripts/goatlite-render.py",
        "ops/scripts/bundle-packages.py",
        "ops/scripts/bundle-apt.sh",
        "ops/goatbuilder/bundle-ubuntu.yaml",
        "ops/pins/fleet-pins.yaml",
        "ops/pins/lite-pins.yaml",
        "ops/ansible/group_vars/all.yml",
    ] {
        let to = d.join(f);
        std::fs::create_dir_all(to.parent().unwrap()).unwrap();
        std::fs::copy(repo().join(f), &to).unwrap();
    }
    std::fs::write(d.join("ops/goatbuilder/node-classes.yaml"), "classes:\n  small:\n    packages: [chrony, docker-ce]\n").unwrap();
    for dir in ["ops/consistency", "ops/scripts/lib"] {
        copy_dir(&repo().join(dir), &d.join(dir));
    }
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

fn exe(bin: &Path, name: &str, body: &str) {
    std::fs::write(bin.join(name), body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(bin.join(name), std::fs::Permissions::from_mode(0o755)).unwrap();
    }
}

/// Stand-ins on PATH: crane writes an OCI index naming each ref's digest;
/// docker records its arguments and writes what bundle-apt.sh would: one
/// package mirrored, docker-ce not in the archive, and a suite's InRelease.
fn tools(dir: &Path, with_docker: bool) -> PathBuf {
    let bin = dir.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    exe(&bin, "crane", "#!/usr/bin/env python3\nimport json, os, sys\nif sys.argv[1] == 'version':\n    print('v0.20.2'); sys.exit(0)\nargs = [a for a in sys.argv[2:] if a not in ('--format', 'oci')]\nrefs, out = args[:-1], args[-1]\nos.makedirs(out, exist_ok=True)\njson.dump({'schemaVersion': 2, 'manifests': [{'digest': r.rsplit('@', 1)[1]} for r in refs]}, open(os.path.join(out, 'index.json'), 'w'))\n");
    if with_docker {
        exe(&bin, "docker", &format!("#!/usr/bin/env python3\nimport os, sys\nopen({log:?}, 'w').write('\\n'.join(sys.argv[1:]))\nout = [a.split(':')[0] for a in sys.argv if a.endswith(':/out')][0]\nos.makedirs(os.path.join(out, 'apt/dists/noble'), exist_ok=True)\nos.makedirs(os.path.join(out, 'apt/pool/main/c/chrony'), exist_ok=True)\nopen(os.path.join(out, 'apt/pool/main/c/chrony/chrony_4.5_amd64.deb'), 'w').write('deb')\nopen(os.path.join(out, 'apt/packages.tsv'), 'w').write('chrony\\t4.5\\tamd64\\t' + 'a' * 64 + '\\tpool/main/c/chrony/chrony_4.5_amd64.deb\\n')\nopen(os.path.join(out, 'apt/not-in-archive.txt'), 'w').write('docker-ce\\n')\nopen(os.path.join(out, 'apt/dists/noble/InRelease'), 'w').write('Origin: Ubuntu\\nSuite: noble\\nDate: Thu, 25 Apr 2024 15:10:33 UTC\\n')\n", log = dir.join("docker-args.txt").display().to_string()));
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

fn path_with(bin: &Path) -> String {
    format!("{}:{}", bin.display(), std::env::var("PATH").unwrap_or_default())
}

fn manifest(root: &Path) -> serde_json::Value {
    serde_json::from_str(&std::fs::read_to_string(root.join("out/manifest.json")).unwrap()).unwrap()
}

#[test]
fn the_release_s_container_mirrors_the_package_set_and_the_manifest_names_each_package() {
    let t = checkout();
    let bin = tools(t.path(), true);
    let (code, out) = run(t.path(), &path_with(&bin), &["--ubuntu", "24.04"]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(std::fs::read_to_string(t.path().join("out/packages.txt")).unwrap(), "chrony\ndocker-ce\n");
    let args = std::fs::read_to_string(t.path().join("docker-args.txt")).unwrap();
    let pinned = std::fs::read_to_string(t.path().join("ops/goatbuilder/bundle-ubuntu.yaml")).unwrap();
    let image = args.lines().find(|l| l.starts_with("ubuntu:")).expect("the image is passed to docker run");
    assert!(image.contains("@sha256:") && pinned.contains(image), "{image} is the pinned container");
    assert!(args.contains("linux/amd64"), "{args}");
    let m = manifest(t.path());
    let pkgs: Vec<&serde_json::Value> = m["items"].as_array().unwrap().iter().filter(|i| i["kind"] == "package").collect();
    assert_eq!(pkgs.len(), 1, "{m}");
    assert_eq!(pkgs[0]["name"], "chrony");
    assert_eq!(pkgs[0]["digest"], format!("sha256:{}", "a".repeat(64)));
    assert_eq!(pkgs[0]["source"], "apt/pool/main/c/chrony/chrony_4.5_amd64.deb");
    assert_eq!(m["ubuntu"]["release"], "24.04");
    assert_eq!(m["ubuntu"]["in_release"][0]["suite"], "noble");
    assert_eq!(m["ubuntu"]["in_release"][0]["date"], "Thu, 25 Apr 2024 15:10:33 UTC");
    let missing = m["not_in_bundle"].as_array().unwrap();
    assert!(missing.iter().any(|x| x["kind"] == "package" && x["name"] == "docker-ce"), "{m}");
    assert!(!missing.iter().any(|x| x["kind"] == "packages"), "{m}");
}

#[test]
fn a_release_with_no_declared_container_is_refused_before_anything_is_written() {
    let t = checkout();
    let bin = tools(t.path(), true);
    let (code, out) = run(t.path(), &path_with(&bin), &["--ubuntu", "99.04"]);
    assert_ne!(code, 0, "{out}");
    assert!(out.contains("GB-539"), "{out}");
    assert!(out.contains("bundle-ubuntu.yaml"), "{out}");
    assert!(!t.path().join("out").exists());
}

#[test]
fn without_docker_the_package_mirror_is_refused_before_anything_is_written() {
    let t = checkout();
    let bin = tools(t.path(), false);
    // PATH holds the stand-in crane and the tools the bundle runs, and no docker.
    for tool in ["python3", "git"] {
        let real = Command::new("sh").args(["-c", &format!("command -v {tool}")]).output().unwrap();
        std::os::unix::fs::symlink(String::from_utf8_lossy(&real.stdout).trim(), bin.join(tool)).unwrap();
    }
    let (code, out) = run(t.path(), &bin.display().to_string(), &["--ubuntu", "24.04"]);
    assert_ne!(code, 0, "{out}");
    assert!(out.contains("GB-540"), "{out}");
    assert!(!t.path().join("out").exists());
}

#[test]
fn without_ubuntu_the_manifest_says_the_bundle_holds_no_packages() {
    let t = checkout();
    let bin = tools(t.path(), true);
    let (code, out) = run(t.path(), &path_with(&bin), &[]);
    assert_eq!(code, 0, "{out}");
    assert!(!t.path().join("docker-args.txt").exists());
    let m = manifest(t.path());
    assert!(m["not_in_bundle"].as_array().unwrap().iter().any(|x| x["kind"] == "packages" && x["why"].as_str().unwrap().contains("--ubuntu")), "{m}");
}
