//! `goatbuilder bundle <env> --site <site> --ubuntu <release>`: the package
//! mirror (docs/design/site-bundle.md sections 2 and 4, build order step 2).
//! The site's package set (ops/scripts/bundle-packages.py) is resolved by
//! ops/scripts/bundle-apt.sh in the release's container, pinned by digest in
//! ops/goatbuilder/bundle-ubuntu.yaml, and every package it mirrors is named in
//! manifest.json; one the release does not carry is listed as not in the
//! bundle. A release with no declared container is refused (GB-539), and so is
//! a run without docker (GB-540), before anything is written.
//!
//! The set is the site's (`--group <site>_hosts`): a role's list the site
//! switches off is not in it. Each other apt source the set needs
//! (`bundle-packages.py --sources`) goes to the container as apt-sources.tsv,
//! and the manifest names it with the key the role pins.

use std::path::{Path, PathBuf};
use std::process::Command;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

/// The sha256 docker-engine pins for Docker's apt key in this checkout.
const DOCKER_KEY: &str = "1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570";

/// A goatlite checkout whose one node class installs chrony and docker-engine's
/// list (docker-ce, from Docker's apt source), and whose one playbook applies a
/// role that installs vpn-client only when vpn_installed is set.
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
        "ops/goatbuilder/apt-sources.yaml",
        "ops/pins/fleet-pins.yaml",
        "ops/pins/lite-pins.yaml",
        "ops/ansible/group_vars/all.yml",
    ] {
        let to = d.join(f);
        std::fs::create_dir_all(to.parent().unwrap()).unwrap();
        std::fs::copy(repo().join(f), &to).unwrap();
    }
    std::fs::write(d.join("ops/goatbuilder/node-classes.yaml"), "classes:\n  small:\n    packages: [chrony]\n    package_lists: [docker-engine:docker_engine_packages]\n").unwrap();
    let files = [
        ("ops/ansible/roles/docker-engine/defaults/main.yml", format!("docker_engine_packages: [docker-ce]\ndocker_engine_apt_key_sha256: \"{DOCKER_KEY}\"\n")),
        ("crates/goatbuilder/src/phases.rs", "const PLAY: &str = \"vpn.yml\";\n".to_string()),
        ("ops/ansible/vpn.yml", "- hosts: all\n  roles: [vpn]\n".to_string()),
        ("ops/ansible/roles/vpn/defaults/main.yml", "vpn_installed: false\nvpn_packages: [vpn-client]\n".to_string()),
        ("ops/ansible/roles/vpn/tasks/main.yml", "- ansible.builtin.apt:\n    name: \"{{ vpn_packages }}\"\n  when: vpn_installed | bool\n".to_string()),
    ];
    for (f, body) in files {
        std::fs::create_dir_all(d.join(f).parent().unwrap()).unwrap();
        std::fs::write(d.join(f), body).unwrap();
    }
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
/// docker records its arguments and writes what bundle-apt.sh would: chrony
/// mirrored from the archive, a suite's InRelease, and for each source in
/// apt-sources.tsv its key and docker-ce under apt/sources/<name>/ (without
/// one, docker-ce is not in the archive).
fn tools(dir: &Path, with_docker: bool) -> PathBuf {
    let bin = dir.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    exe(&bin, "crane", "#!/usr/bin/env python3\nimport json, os, sys\nif sys.argv[1] == 'version':\n    print('v0.20.2'); sys.exit(0)\nargs = [a for a in sys.argv[2:] if a not in ('--format', 'oci')]\nrefs, out = args[:-1], args[-1]\nos.makedirs(out, exist_ok=True)\njson.dump({'schemaVersion': 2, 'manifests': [{'digest': r.rsplit('@', 1)[1]} for r in refs]}, open(os.path.join(out, 'index.json'), 'w'))\n");
    if with_docker {
        exe(&bin, "docker", &format!("#!/usr/bin/env python3\nimport os, sys\nopen({log:?}, 'w').write('\\n'.join(sys.argv[1:]))\nout = [a.split(':')[0] for a in sys.argv if a.endswith(':/out')][0]\nos.makedirs(os.path.join(out, 'apt/dists/noble'), exist_ok=True)\nos.makedirs(os.path.join(out, 'apt/pool/main/c/chrony'), exist_ok=True)\nopen(os.path.join(out, 'apt/pool/main/c/chrony/chrony_4.5_amd64.deb'), 'w').write('deb')\nrows = 'chrony\\t4.5\\tamd64\\t' + 'a' * 64 + '\\tpool/main/c/chrony/chrony_4.5_amd64.deb\\n'\nsources = [l.split('\\t')[0] for l in open(os.path.join(out, 'apt-sources.tsv')).read().splitlines()] if os.path.exists(os.path.join(out, 'apt-sources.tsv')) else []\nfor n in sources:\n    deb = 'sources/' + n + '/dists/noble/pool/stable/amd64/docker-ce_29.1_amd64.deb'\n    os.makedirs(os.path.dirname(os.path.join(out, 'apt', deb)), exist_ok=True)\n    open(os.path.join(out, 'apt', deb), 'w').write('deb')\n    open(os.path.join(out, 'apt/sources', n, 'key.asc'), 'w').write('key')\n    rows += 'docker-ce\\t29.1\\tamd64\\t' + 'b' * 64 + '\\t' + deb + '\\n'\nopen(os.path.join(out, 'apt/packages.tsv'), 'w').write(rows)\nopen(os.path.join(out, 'apt/not-in-archive.txt'), 'w').write('' if sources else 'docker-ce\\n')\nopen(os.path.join(out, 'apt/dists/noble/InRelease'), 'w').write('Origin: Ubuntu\\nSuite: noble\\nDate: Thu, 25 Apr 2024 15:10:33 UTC\\n')\n", log = dir.join("docker-args.txt").display().to_string()));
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
    (
        o.status.code().unwrap_or(-1),
        format!(
            "{}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        ),
    )
}

fn path_with(bin: &Path) -> String {
    format!(
        "{}:{}",
        bin.display(),
        std::env::var("PATH").unwrap_or_default()
    )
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
    // vpn-client is used only under vpn_installed, which the site leaves false.
    assert_eq!(
        std::fs::read_to_string(t.path().join("out/packages.txt")).unwrap(),
        "chrony\ndocker-ce\n"
    );
    let args = std::fs::read_to_string(t.path().join("docker-args.txt")).unwrap();
    let pinned =
        std::fs::read_to_string(t.path().join("ops/goatbuilder/bundle-ubuntu.yaml")).unwrap();
    let image = args
        .lines()
        .find(|l| l.starts_with("ubuntu:"))
        .expect("the image is passed to docker run");
    assert!(
        image.contains("@sha256:") && pinned.contains(image),
        "{image} is the pinned container"
    );
    assert!(args.contains("linux/amd64"), "{args}");
    let m = manifest(t.path());
    let pkgs: Vec<&serde_json::Value> = m["items"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|i| i["kind"] == "package")
        .collect();
    assert_eq!(pkgs.len(), 2, "{m}");
    assert_eq!(pkgs[0]["name"], "chrony");
    assert_eq!(pkgs[0]["digest"], format!("sha256:{}", "a".repeat(64)));
    assert_eq!(
        pkgs[0]["source"],
        "apt/pool/main/c/chrony/chrony_4.5_amd64.deb"
    );
    assert_eq!(m["ubuntu"]["release"], "24.04");
    assert_eq!(m["ubuntu"]["in_release"][0]["suite"], "noble");
    assert_eq!(
        m["ubuntu"]["in_release"][0]["date"],
        "Thu, 25 Apr 2024 15:10:33 UTC"
    );
    let missing = m["not_in_bundle"].as_array().unwrap();
    assert!(!missing.iter().any(|x| x["kind"] == "packages"), "{m}");
    assert!(!missing.iter().any(|x| x["name"] == "docker-ce"), "{m}");
}

#[test]
fn docker_s_packages_come_from_docker_s_source_with_the_key_the_role_pins() {
    let t = checkout();
    let bin = tools(t.path(), true);
    let (code, out) = run(t.path(), &path_with(&bin), &["--ubuntu", "24.04"]);
    assert_eq!(code, 0, "{out}");
    let tsv = std::fs::read_to_string(t.path().join("out/apt-sources.tsv")).unwrap();
    assert_eq!(tsv, format!("docker\thttps://download.docker.com/linux/ubuntu\t{{codename}}\tstable\thttps://download.docker.com/linux/ubuntu/gpg\t{DOCKER_KEY}\n"));
    let m = manifest(t.path());
    assert_eq!(
        m["apt_sources"],
        serde_json::json!([{"name": "docker", "uri": "https://download.docker.com/linux/ubuntu", "suite": "noble", "components": ["stable"], "key_sha256": DOCKER_KEY, "key": "apt/sources/docker/key.asc"}]),
        "{m}"
    );
    let docker = m["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["kind"] == "package" && i["name"] == "docker-ce")
        .expect("docker-ce is a mirrored item");
    assert_eq!(
        docker["source"],
        "apt/sources/docker/dists/noble/pool/stable/amd64/docker-ce_29.1_amd64.deb"
    );
}

#[test]
fn a_role_list_the_site_switches_on_is_in_the_set() {
    let t = checkout();
    std::fs::create_dir_all(t.path().join("ops/ansible/group_vars")).unwrap();
    std::fs::write(
        t.path().join("ops/ansible/group_vars/pasture_hosts.yml"),
        "vpn_installed: true\n",
    )
    .unwrap();
    let bin = tools(t.path(), true);
    let (code, out) = run(t.path(), &path_with(&bin), &["--ubuntu", "24.04"]);
    assert_eq!(code, 0, "{out}");
    assert_eq!(
        std::fs::read_to_string(t.path().join("out/packages.txt")).unwrap(),
        "chrony\ndocker-ce\nvpn-client\n"
    );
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
        let real = Command::new("sh")
            .args(["-c", &format!("command -v {tool}")])
            .output()
            .unwrap();
        std::os::unix::fs::symlink(String::from_utf8_lossy(&real.stdout).trim(), bin.join(tool))
            .unwrap();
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
    assert!(
        m["not_in_bundle"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x["kind"] == "packages" && x["why"].as_str().unwrap().contains("--ubuntu")),
        "{m}"
    );
}
