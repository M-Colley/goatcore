//! The scapegoat type's build path (docs/design/goatbuilder-build-targets.md
//! section 3.12), through the built binary: phase 13 names the release
//! component scapegoat, a declared skip with no pin, and with one
//! `scapegoat-deploy.yml` (found by the component's name), after phase 3 has
//! verified the release; `doctor --target scapegoat` names the pin. Every run is
//! a dry run, and nothing reaches a host.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::Path;
use std::process::Command;

const GROUP: &str = "zagros_scapegoat_hosts";

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

fn checkout() -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    write(t.path(), "ops/goatbuilder/goatbuilder.yaml", "schema: goatbuilder/v1\nrepo: {source: example-org/example-repo, image_namespace: ghcr.io/example-org}\ncomponents:\n  netbird-mgmt: {declared_in: ops/pins/fleet-pins.yaml}\nenvironments:\n  - name: zagros\n    converger: push-ansible\npromotion:\n  path:\n    - {name: zagros, kind: rung, environment: zagros}\ndeploy: {ssh_user: operator}\n");
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\n",
    );
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        &format!("[zagros_hosts]\nmgmt-zagros-01-a\n[{GROUP}]\nc2-1\n"),
    );
    write(t.path(), "ops/ansible/host_vars/c2-1.yml", "platform_family: host-class\nscapegoat_toml: |\n  profile = \"sim-local\"\n  node_name = \"c2-1\"\n");
    let s = t.path().join("ops/scripts");
    std::fs::create_dir_all(&s).unwrap();
    std::fs::copy(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/inventory-hosts.py"),
        s.join("inventory-hosts.py"),
    )
    .unwrap();
    t
}

fn run(root: &Path, args: &[&str]) -> (i32, String) {
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["-o", "json", "--yes", args[0], "-C", root.to_str().unwrap()])
        .args(&args[1..])
        .env_clear()
        .envs(coverage::profile())
        .env("PATH", std::env::var("PATH").unwrap_or_default())
        .env("HOME", root.join("home"))
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env("GOAT_MESH_PROBE", "0")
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

const JOIN: [&str; 11] = [
    "join-node",
    "zagros",
    "--site",
    "zagros",
    "--node",
    "c2-1",
    "--class",
    "scapegoat",
    "--address",
    "192.0.2.9",
    "--dry-run",
];

fn rows(out: &str) -> Vec<serde_json::Value> {
    let v: serde_json::Value = serde_json::from_str(out).unwrap_or_else(|e| panic!("{e}: {out}"));
    v["checks"].as_array().unwrap().clone()
}

/// The public row's shape (ops/pins/fleet-pins.yaml), at a synthetic pin.
fn pin_in(root: &Path) -> String {
    let pin = format!(
        "example-org/example-c2@scapegoat-v0.1.0@sha256:{}",
        "a".repeat(64)
    );
    write(root, "ops/pins/fleet-pins.yaml", &format!("goatnets:\n  zagros:\n    members: [zagros_hosts, {GROUP}]\ncomponents:\n  scapegoat:\n    var: scapegoat_release\n    artifact_type: release\n    owns_state: true\n    rollback: pin-revert\n    fleet: \"{pin}\"\n    release:\n      checksums: SHA256SUMS\n      files: {{amd64: scapegoat-0.1.0.tar.gz, arm64: scapegoat-0.1.0.tar.gz}}\n      signer: https://github.com/example-org/example-c2/.github/workflows/release.yml\n"));
    write(
        root,
        &format!("ops/ansible/group_vars/{GROUP}/pins.yml"),
        &format!("scapegoat_release: \"{pin}\"\n"),
    );
    let play = std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible/scapegoat-deploy.yml"),
    )
    .unwrap();
    write(root, "ops/ansible/scapegoat-deploy.yml", &play);
    pin
}

#[test]
fn with_no_pin_phase_13_is_the_declared_skip_and_says_why() {
    let t = checkout();
    let (_, out) = run(t.path(), &JOIN);
    assert!(out.contains("=== Phase 13 [SKIP] [scapegoat]"), "{out}");
    assert!(out.contains("nothing is installed, and this machine speaks to no sensor: this checkout has no ops/pins/fleet-pins.yaml, so scapegoat has no pin"), "{out}");
    assert!(!out.contains("scapegoat-deploy.yml"), "{out}");
}

#[test]
fn with_a_pin_phase_3_verifies_the_release_and_phase_13_runs_scapegoats_play() {
    let t = checkout();
    let pin = pin_in(t.path());
    let (_, out) = run(t.path(), &JOIN);
    assert!(!out.contains("speaks to no sensor"), "{out}");
    let r = rows(&out);
    let phases: Vec<&str> = r
        .iter()
        .filter(|x| x["name"] == "phase")
        .map(|x| x["detail"].as_str().unwrap())
        .collect();
    let gate = phases
        .iter()
        .position(|p| p.starts_with("=== Phase 3 [GATE] scapegoat's release") && p.contains(&pin))
        .unwrap_or_else(|| panic!("{phases:?}"));
    let four = phases
        .iter()
        .position(|p| p.starts_with("=== Phase 4"))
        .unwrap();
    assert!(
        gate < four,
        "before anything on the node changes: {phases:?}"
    );
    assert!(
        phases
            .iter()
            .any(|p| p.starts_with("=== Phase 13 [A] [scapegoat]") && p.contains(&pin)),
        "{phases:?}"
    );
    let cmds: Vec<&str> = r
        .iter()
        .filter(|x| x["name"] == "cmd")
        .map(|x| x["detail"].as_str().unwrap())
        .collect();
    assert!(
        cmds.iter().any(|c| c.ends_with(&format!(
            " deploy --env zagros --component scapegoat --group {GROUP} --dry-run"
        ))),
        "{cmds:?}"
    );
    assert!(
        cmds.iter().any(|c| c.contains(&format!(
            "scapegoat-deploy.yml -e target={GROUP} -e @\"$vars\" -l c2-1"
        ))),
        "{cmds:?}"
    );
    let (_, out) = run(
        t.path(),
        &["doctor", "--target", "scapegoat", "--site", "zagros"],
    );
    let c = rows(&out)
        .into_iter()
        .find(|x| x["name"] == "component scapegoat")
        .unwrap_or_else(|| panic!("{out}"));
    assert!(
        c["detail"]
            .as_str()
            .unwrap()
            .starts_with(&format!("pinned at {pin}")),
        "{c}"
    );
}

/// The play is goatcore's, named for the component, and refuses a machine with
/// no site configuration before it installs anything (GB-604).
#[test]
fn the_play_is_in_the_checkout_and_refuses_a_machine_without_its_configuration() {
    let play = std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible/scapegoat-deploy.yml"),
    )
    .expect("ops/ansible/scapegoat-deploy.yml");
    let v: serde_yaml::Value = serde_yaml::from_str(&play).unwrap();
    let pre = serde_yaml::to_string(&v[0]["pre_tasks"]).unwrap();
    assert!(
        pre.contains("scapegoat_toml") && pre.contains("GB-604"),
        "{pre}"
    );
    assert!(
        serde_yaml::to_string(&v[0]["roles"])
            .unwrap()
            .contains("release-file"),
        "{play}"
    );
}

/// Without `--live`, `doctor --target scapegoat` names what `--live` reads on
/// each machine (the type file's `checks: [scapegoat]`), not that it reads
/// nothing.
#[test]
fn doctor_target_names_what_live_reads_on_each_machine() {
    let t = checkout();
    let (_, out) = run(
        t.path(),
        &["doctor", "--target", "scapegoat", "--site", "zagros"],
    );
    let r = rows(&out);
    let sg = r
        .iter()
        .find(|x| x["name"] == "scapegoat")
        .unwrap_or_else(|| panic!("{out}"));
    assert!(sg["detail"].as_str().unwrap().contains("not checked: --live reads on each machine of scapegoat its installed version, the release it came from, its scapegoat.toml and its service"), "{sg}");
    assert!(
        r.iter().all(|x| x["name"] != "live"),
        "scapegoat declares what --live reads: {out}"
    );
}
