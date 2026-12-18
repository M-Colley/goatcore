//! The goatrope type (docs/design/goatbuilder-build-targets.md section 3.8),
//! through the built binary: a machine that runs goatrope beyond the tap, its
//! decode-and-send. It states its tap as a network tap does (mode,
//! source, ports, management; no default), and two values goatrope's play is
//! written from: the recording (`goatrope_record`) and the sections that make
//! it more than a tap (`goatrope_extra_toml`, its `[[send]]` or `[[decode]]`,
//! tests/goatrope_roles.rs). A machine that only records the link is a network
//! tap, so an empty `goatrope_extra_toml` is refused before any phase, as each
//! missing value is.
//! Its phase 13 puts what goatrope needs on the machine, then installs goatrope
//! at its release pin, or is a skip that says why there is none; a goatnet that
//! opts in to goatrope carries its pin on the type's group. The release is a
//! synthetic one. Nothing here reaches a host.

#[path = "common/coverage.rs"]
mod coverage;
#[path = "support/sigstore.rs"]
mod sigstore;

use std::path::{Path, PathBuf};
use std::process::Command;

const GROUP: &str = "zagros_goatrope_hosts";

fn real() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

const TAP: &str =
    "tap:\n  mode: listen\n  source: mirror-port\n  ports: [eth1]\n  management: eth0\n";
const RECORD: &str =
    "goatrope_record:\n  ports: [eth1]\n  filter: \"\"\n  file_mb: 50\n  files: 40\n";
const SEND: &str = "goatrope_extra_toml: |\n  [[send]]\n  name = \"feed\"\n  protocol = \"udp\"\n";

/// Goatnet `zagros`, one founder site with goatrope machines, in a checkout
/// with no type files of its own: the binary's are read.
fn checkout() -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    write(
        t.path(),
        "ops/goatbuilder/goatbuilder.yaml",
        "schema: goatbuilder/v1\n\
         repo: {source: example-org/example-repo, image_namespace: ghcr.io/example-org}\n\
         components:\n  netbird-mgmt: {declared_in: ops/pins/fleet-pins.yaml}\n\
         environments:\n  - name: zagros\n    converger: push-ansible\n\
         promotion:\n  path:\n    - {name: zagros, kind: rung, environment: zagros}\n\
         deploy: {ssh_user: operator}\n",
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\n",
    );
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_goatrope_hosts]\nrope-1\nrope-2\nrope-3\nrope-4\nrope-5\n",
    );
    // rope-1 sends; rope-2 states no tap; rope-3 only records; rope-4 has no recording.
    write(
        t.path(),
        "ops/ansible/host_vars/rope-1.yml",
        &format!("platform_family: host-class\n{TAP}{RECORD}{SEND}"),
    );
    write(
        t.path(),
        "ops/ansible/host_vars/rope-2.yml",
        &format!("{RECORD}{SEND}"),
    );
    write(
        t.path(),
        "ops/ansible/host_vars/rope-3.yml",
        &format!("{TAP}{RECORD}goatrope_extra_toml: \"\"\n"),
    );
    write(
        t.path(),
        "ops/ansible/host_vars/rope-4.yml",
        &format!("{TAP}{SEND}"),
    );
    // rope-5 is a phone, which the type does not accept.
    write(
        t.path(),
        "ops/ansible/host_vars/rope-5.yml",
        &format!("platform_family: phone\n{TAP}{RECORD}{SEND}"),
    );
    let scripts = t.path().join("ops/scripts");
    std::fs::create_dir_all(&scripts).unwrap();
    std::fs::copy(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/inventory-hosts.py"),
        scripts.join("inventory-hosts.py"),
    )
    .unwrap();
    std::fs::copy(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible/network-tap-machine.yml"),
        t.path().join("ops/ansible/network-tap-machine.yml"),
    )
    .unwrap();
    t
}

/// The exit code, and stdout and stderr together, of one run.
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
        .expect("run goatbuilder");
    (
        o.status.code().unwrap_or(-1),
        format!(
            "{}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        ),
    )
}

fn rows(out: &str) -> Vec<serde_json::Value> {
    let v: serde_json::Value = serde_json::from_str(out).unwrap_or_else(|e| panic!("{e}: {out}"));
    v["checks"].as_array().unwrap().clone()
}

fn row<'a>(rows: &'a [serde_json::Value], name: &str) -> &'a serde_json::Value {
    rows.iter()
        .find(|r| r["name"] == name)
        .unwrap_or_else(|| panic!("no row {name}: {rows:?}"))
}

fn phases(out: &str) -> Vec<String> {
    rows(out)
        .iter()
        .filter(|r| r["name"] == "phase")
        .map(|r| r["detail"].as_str().unwrap().to_string())
        .collect()
}

fn commands(out: &str) -> Vec<String> {
    rows(out)
        .iter()
        .filter(|r| r["name"] == "cmd")
        .map(|r| r["detail"].as_str().unwrap().to_string())
        .collect()
}

fn join(node: &str) -> Vec<&str> {
    vec![
        "join-node",
        "zagros",
        "--site",
        "zagros",
        "--node",
        node,
        "--class",
        "goatrope",
        "--address",
        "192.0.2.9",
        "--dry-run",
    ]
}

#[test]
fn join_node_knows_the_type_and_shows_the_tap_it_reads() {
    let t = checkout();
    let (_, out) = run(t.path(), &join("rope-1"));
    assert!(
        !out.contains("GB-247"),
        "goatrope is a type join-node converges: {out}"
    );
    assert!(
        out.contains("rope-1: listen from a mirror-port, fail-open: "),
        "the machine's tap line, as a network tap's: {out}"
    );
    for var in ["goatrope_record", "goatrope_extra_toml"] {
        assert!(
            !out.contains(&format!("{var} is not set")),
            "{var} is read from the machine's host_vars: {out}"
        );
    }
}

#[test]
fn a_machine_with_no_tap_is_refused_before_any_phase() {
    let t = checkout();
    let (rc, out) = run(t.path(), &join("rope-2"));
    assert!(
        rc != 0 && out.contains("GB-380") && out.contains("there is no default"),
        "{out}"
    );
    assert!(!out.contains("Phase 1"), "refused before any phase: {out}");
}

#[test]
fn a_machine_that_only_records_or_has_no_recording_is_refused_before_any_phase() {
    let t = checkout();
    let (rc, out) = run(t.path(), &join("rope-3"));
    assert!(
        rc != 0 && out.contains("GB-605") && out.contains("goatrope_extra_toml"),
        "{out}"
    );
    assert!(
        out.contains("a machine that only records is a network-tap"),
        "the refusal says which type such a machine is: {out}"
    );
    assert!(!out.contains("Phase 1"), "refused before any phase: {out}");
    let (rc, out) = run(t.path(), &join("rope-4"));
    assert!(
        rc != 0 && out.contains("GB-414") && out.contains("goatrope_record"),
        "{out}"
    );
    assert!(!out.contains("Phase 1"), "refused before any phase: {out}");
}

#[test]
fn doctor_target_reads_each_machines_tap_and_inputs() {
    let t = checkout();
    let (_, out) = run(
        t.path(),
        &["doctor", "--target", "goatrope", "--site", "zagros"],
    );
    assert!(!out.contains("GB-247"), "doctor knows the type: {out}");
    let r = rows(&out);
    assert!(
        row(&r, "tap rope-1")["detail"]
            .as_str()
            .unwrap()
            .starts_with("listen from a mirror-port, fail-open: "),
        "{out}"
    );
    assert!(
        out.contains("input rope-1 goatrope_record"),
        "the recording is a row of the doctor: {out}"
    );
    assert!(
        row(&r, "decode-and-send rope-1")["ok"] == true,
        "what the machine sends is a row of the doctor: {out}"
    );
    let enc = row(&r, "encryption");
    assert!(
        enc["ok"] == false
            && enc["detail"]
                .as_str()
                .unwrap()
                .starts_with("UNKNOWN — goatrope requires an encrypted root"),
        "{enc}"
    );
    assert!(
        row(&r, "plays")["ok"] == true,
        "the type's one play is in the checkout: {out}"
    );
}

#[test]
fn with_no_pin_phase_13_is_a_declared_skip_and_the_node_enrols_into_tap() {
    let t = checkout();
    write(t.path(), "ops/ansible/netbird_acl_taxonomy.yml", "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZAGROS\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n    - suffix: TAP\n");
    write(t.path(), "ops/ansible/netbird_acl_matrix.yml", "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZAGROS\n    rules:\n    - {name: ssh, sources: [PLATFORM-ADMIN], destinations: [TAP], protocol: tcp, ports: ['22'], action: accept, bidirectional: false}\n");
    let (rc, out) = run(t.path(), &join("rope-1"));
    assert_eq!(rc, 0, "{out}");
    assert!(
        commands(&out).iter().any(|c| c.contains(&format!(
            "network-tap-machine.yml -e target={GROUP} -l rope-1"
        ))),
        "what goatrope needs, first: {out}"
    );
    assert!(
        out.contains("it has no pin here: nothing is installed, and this machine is not a working goatrope machine: this checkout has no ops/pins/fleet-pins.yaml, so goatrope has no pin"),
        "phase 13 says goatrope is not installed: {out}"
    );
    // The node joins its account's TAP group alone, as a network tap's does
    // (ADR 1298, while it declares no relay): never GB-430's refusal.
    assert!(!out.contains("GB-430"), "{out}");
    let ten = out
        .split("=== Phase 10")
        .nth(1)
        .unwrap_or_else(|| panic!("{out}"));
    assert!(
        ten.contains(r#"mesh_enroll_group_names\":[\"ZAGROS-TAP\"]"#),
        "phase 10 mints the key with TAP: {out}"
    );
}

#[test]
fn a_machine_of_a_family_the_type_does_not_accept_is_refused() {
    let t = checkout();
    let (rc, out) = run(t.path(), &join("rope-5"));
    assert!(
        rc != 0 && out.contains("GB-376") && !out.contains("=== Phase"),
        "{out}"
    );
}

const REPO: &str = "example-org/example-rope";
const TAG: &str = "v0.1.0";

fn sha256(b: &[u8]) -> String {
    use sha2::Digest;
    format!("{:x}", sha2::Sha256::digest(b))
}

/// A synthetic release of goatrope, signed by a stand-in Sigstore, and its pin
/// for the goatrope machines' group.
fn pinned(root: &Path) -> String {
    let at = root.join("mirror").join(REPO).join(TAG);
    std::fs::create_dir_all(&at).unwrap();
    let sums = format!("{}  goatrope-linux-arm64\n", sha256(b"a synthetic build\n"));
    std::fs::write(at.join("goatrope-linux-arm64"), b"a synthetic build\n").unwrap();
    std::fs::write(at.join("SHA256SUMS"), &sums).unwrap();
    let s = sigstore::Sigstore::new();
    let w = sigstore::Workflow {
        repo: REPO.into(),
        workflow: "release.yml".into(),
        tag: TAG.into(),
    };
    std::fs::write(
        at.join("SHA256SUMS.cosign-bundle"),
        s.bundle(sums.as_bytes(), &w),
    )
    .unwrap();
    let pin = format!("{REPO}@{TAG}@sha256:{}", sha256(sums.as_bytes()));
    write(root, "ops/pins/fleet-pins.yaml", &format!("goatnets:\n  zagros:\n    members: [zagros_hosts, {GROUP}]\ncomponents:\n  goatrope:\n    var: goatrope_release\n    artifact_type: release\n    fleet: \"{pin}\"\n    release:\n      checksums: SHA256SUMS\n      files: {{arm64: goatrope-linux-arm64}}\n      signer: https://github.com/{REPO}/.github/workflows/release.yml\n"));
    write(
        root,
        "ops/ansible/release-file-deploy.yml",
        "- name: release\n  hosts: \"{{ target | mandatory }}\"\n  tasks: []\n",
    );
    write(
        root,
        &format!("ops/ansible/group_vars/{GROUP}/pins.yml"),
        &format!("goatrope_release: \"{pin}\"\n"),
    );
    pin
}

#[test]
fn with_a_pin_phase_3_verifies_goatrope_and_phase_13_installs_it_after_the_machine_play() {
    let t = checkout();
    let pin = pinned(t.path());
    let (rc, out) = run(t.path(), &join("rope-1"));
    assert_eq!(rc, 0, "{out}");
    assert!(!out.contains("is not a working goatrope machine"), "{out}");
    let ph = phases(&out);
    let gate = ph
        .iter()
        .position(|p| p.starts_with("=== Phase 3 [GATE] goatrope's release") && p.contains(&pin))
        .unwrap_or_else(|| panic!("{ph:?}"));
    let four = ph
        .iter()
        .position(|p| p.starts_with("=== Phase 4"))
        .unwrap();
    assert!(gate < four, "before anything on the node changes: {ph:?}");
    assert!(
        ph.iter()
            .any(|p| p.starts_with("=== Phase 13 [A] [goatrope]") && p.contains(&pin)),
        "{ph:?}"
    );
    let cmds = commands(&out);
    assert!(
        cmds.iter().any(|c| c.ends_with(&format!(
            " deploy --env zagros --component goatrope --group {GROUP} --dry-run"
        ))),
        "{cmds:?}"
    );
    let machine = cmds
        .iter()
        .position(|c| {
            c.contains(&format!(
                "network-tap-machine.yml -e target={GROUP} -l rope-1"
            ))
        })
        .unwrap_or_else(|| panic!("{cmds:?}"));
    let install = cmds
        .iter()
        .position(|c| {
            c.contains(&format!(
                "release-file-deploy.yml -e target={GROUP} -e @\"$vars\" -l rope-1"
            ))
        })
        .unwrap_or_else(|| panic!("{cmds:?}"));
    assert!(machine < install, "{cmds:?}");
    let (_, out) = run(
        t.path(),
        &["doctor", "--target", "goatrope", "--site", "zagros"],
    );
    assert!(
        row(&rows(&out), "component goatrope")["detail"]
            .as_str()
            .unwrap()
            .starts_with(&format!("pinned at {pin}")),
        "{out}"
    );
}

fn copy_tree(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for e in std::fs::read_dir(from).unwrap() {
        let e = e.unwrap();
        let dest = to.join(e.file_name());
        if e.file_type().unwrap().is_dir() {
            copy_tree(&e.path(), &dest);
        } else {
            std::fs::copy(e.path(), &dest).unwrap();
        }
    }
}

/// The public pins, with a goatnet that opts in to goatrope: its goatrope
/// machines' group carries goatrope's pin, because the type names the
/// component, and its core group does not. Both avenues render the same bytes.
#[test]
fn an_opted_in_goatnets_goatrope_group_carries_the_public_goatrope_pin() {
    const GROUPS: [&str; 2] = ["zagros_hosts", GROUP];
    let dir = tempfile::tempdir().unwrap();
    let r = real();
    let mut rendered = Vec::new();
    for avenue in ["rust", "py"] {
        let root = dir.path().join(avenue);
        for d in [
            "ops/consistency/python",
            "ops/consistency/schema",
            "ops/goatbuilder/targets",
            "ops/goatbuilder/families",
        ] {
            copy_tree(&r.join(d), &root.join(d));
        }
        for f in [
            "ops/pins/generate-pins.py",
            "ops/pins/parity-capabilities.yaml",
            "ops/pins/unmigrated-pins.txt",
        ] {
            write(&root, f, &std::fs::read_to_string(r.join(f)).unwrap());
        }
        for g in GROUPS {
            std::fs::create_dir_all(root.join("ops/ansible/group_vars").join(g)).unwrap();
        }
        let mut table: serde_yaml::Value = serde_yaml::from_str(
            &std::fs::read_to_string(r.join("ops/pins/fleet-pins.yaml")).unwrap(),
        )
        .unwrap();
        table["goatnets"] = serde_yaml::from_str(&format!(
            "zagros:\n  members: [zagros_hosts, {GROUP}]\n  opt_in: [goatrope]\n"
        ))
        .unwrap();
        for (_, c) in table["components"].as_mapping_mut().unwrap().iter_mut() {
            if c["fleet"].is_null() {
                let mut d = serde_yaml::Mapping::new();
                for g in GROUPS {
                    d.insert(
                        g.into(),
                        serde_yaml::from_str("{absent: true, reason: not run here}").unwrap(),
                    );
                }
                c["deviations"] = d.into();
            }
        }
        write(
            &root,
            "ops/pins/fleet-pins.yaml",
            &serde_yaml::to_string(&table).unwrap(),
        );
        write(
            &root,
            "ops/pins/lite-pins.yaml",
            "---\ngoatnets: {}\ncomponents: {}\n",
        );
        let o = if avenue == "rust" {
            Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
                .current_dir(&root)
                .args(["pins", "--yes"])
                .output()
                .unwrap()
        } else {
            Command::new("python3")
                .current_dir(&root)
                .arg("ops/pins/generate-pins.py")
                .output()
                .unwrap()
        };
        assert!(
            o.status.success(),
            "{avenue}: {}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        );
        let read = |g: &str| {
            std::fs::read_to_string(root.join("ops/ansible/group_vars").join(g).join("pins.yml"))
                .unwrap_or_default()
        };
        let fleet = table["components"]["goatrope"]["fleet"]
            .as_str()
            .unwrap()
            .to_string();
        assert!(
            read(GROUP)
                .lines()
                .any(|l| l == format!("goatrope_release: \"{fleet}\"")),
            "{avenue}: {}",
            read(GROUP)
        );
        assert!(
            !read("zagros_hosts").contains("goatrope_release"),
            "{avenue}: {}",
            read("zagros_hosts")
        );
        rendered.push(GROUPS.map(read));
    }
    assert_eq!(
        rendered[0], rendered[1],
        "both avenues render the same bytes"
    );
}
