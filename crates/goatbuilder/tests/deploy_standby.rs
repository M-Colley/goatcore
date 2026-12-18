//! GB-373: `goatbuilder deploy --verify-only` (the release ladder's read of the
//! rung below) on a group whose B host is a streaming standby of its A host, for
//! a component the primary carries by physical replication
//! (`replicated_standby: true`). The real binary, a stand-in checkout, and a
//! stubbed ansible that answers the ledger read and the standby read apart. No
//! host is touched.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

const DIGEST: &str = "sha256:be5f2d8ca3d7b4427243bbe44c55dc5e3424278c5bd54cf2f7542271207d3a2b";
const OTHER: &str = "sha256:0000000000000000000000000000000000000000000000000000000000000000";
const A: &str = "zagros-core-a";
const B: &str = "zagros-core-b";
const GROUP: &str = "zagros_dev_hosts";

/// `ops/scripts/with-aws <profile> -- <tool> <args...>`: the inventory lists A
/// (router_role A) and B (router_role B); the standby read answers
/// `$GB_STUB_DIR/probe`, every other ansible read `$GB_STUB_DIR/rows`.
const WITH_AWS: &str = r#"#!/bin/sh
d="${GB_STUB_DIR:?}"
printf '%s\n' "$*" >> "$d/calls"
shift
[ "$1" = "--" ] && shift
case "$1" in
  ansible-inventory)
    printf '%s\n' '{"_meta":{"hostvars":{"zagros-core-a":{"router_role":"A"},"zagros-core-b":{"router_role":"B"}}},"all":{"children":["zagros_dev_hosts"]},"zagros_dev_hosts":{"hosts":["zagros-core-a","zagros-core-b"]}}' ;;
  ansible)
    case "$*" in
      *GBSTANDBY*) cat "$d/probe" ;;
      *) cat "$d/rows" ;;
    esac ;;
esac
"#;

struct World {
    root: tempfile::TempDir,
    repo: PathBuf,
}

fn exec(p: &Path) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o755)).unwrap();
}

fn world(replicated: bool) -> World {
    let root = tempfile::tempdir().unwrap();
    let r = root.path();
    let repo = r.join("repo");
    let real = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let w = |p: &str, t: &str| {
        let p = repo.join(p);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(&p, t).unwrap();
        exec(&p);
    };
    for e in std::fs::read_dir(real.join("ops/scripts"))
        .unwrap()
        .flatten()
    {
        if e.file_type().unwrap().is_file() {
            w(
                &format!("ops/scripts/{}", e.file_name().to_string_lossy()),
                "#!/bin/sh\nexit 0\n",
            );
        }
    }
    w(
        "ops/scripts/served-payloads.py",
        &std::fs::read_to_string(real.join("ops/scripts/served-payloads.py")).unwrap(),
    );
    w("ops/scripts/with-aws", WITH_AWS);
    w(
        "ops/release/ladder_gate.py",
        &std::fs::read_to_string(real.join("ops/release/ladder_gate.py")).unwrap(),
    );
    w(
        "ops/secrets/posture.py",
        "import sys\nsys.exit(0 if sys.argv[1:2] == [\"available\"] else 2)\n",
    );
    w(
        "ops/pins/fleet-pins.yaml",
        &format!(
            "goatnets:\n  zagros_dev:\n    members: [{GROUP}]\ncomponents:\n  hub-authority:\n    owns_state: true\n    artifact_type: config\n    var: hub_authority_ref\n    deploy_playbook: hub-authority-deploy.yml\n    ledger_component: hub-authority\n{}    fleet: hub-authority@{DIGEST}\n",
            if replicated { "    replicated_standby: true\n" } else { "" }
        ),
    );
    w(
        "ops/ansible/hub-authority-deploy.yml",
        "- name: hub-authority\n  hosts: \"{{ target }}\"\n  tasks: []\n",
    );
    w(
        "ops/ansible/inventory/mgmt-hosts.ini",
        &format!("[{GROUP}]\n{A} ansible_host=192.0.2.11 router_role=A\n{B} ansible_host=192.0.2.12 router_role=B\n"),
    );
    w(
        &format!("ops/ansible/group_vars/{GROUP}/pins.yml"),
        &format!("hub_authority_ref: \"hub-authority@{DIGEST}\"\n"),
    );
    for d in ["home", "tmp", "stub", "bin"] {
        std::fs::create_dir_all(r.join(d)).unwrap();
    }
    let netbird = r.join("bin/netbird");
    std::fs::write(&netbird, "#!/bin/sh\nexit 0\n").unwrap();
    exec(&netbird);
    World { root, repo }
}

impl World {
    fn answers(&self, a_digest: &str, b_state: &str) {
        let stub = self.root.path().join("stub");
        std::fs::write(
            stub.join("rows"),
            format!("{A} | CHANGED | rc=0 | (stdout) {{\"ts\": \"2026-12-16T11:00:00Z\", \"component\": \"hub-authority\", \"action\": \"deploy\", \"ref\": \"hub-authority@{a_digest}\"}}\n{B} | CHANGED | rc=0 | (stdout) NO_LEDGER\n"),
        )
        .unwrap();
        std::fs::write(
            stub.join("probe"),
            format!("{A} | CHANGED | rc=0 | (stdout) GBSTANDBY false none - ADDRS 10.20.0.11 100.64.1.11\n{B} | CHANGED | rc=0 | (stdout) GBSTANDBY {b_state} ADDRS 10.20.0.12\n"),
        )
        .unwrap();
    }

    fn verify(&self) -> Output {
        let r = self.root.path();
        Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
            .args(["-o", "table", "deploy", "-C"])
            .arg(&self.repo)
            .args([
                "--env",
                "zagros_dev",
                "--component",
                "hub-authority",
                "--verify-only",
            ])
            .env_clear()
            .envs(coverage::profile())
            .env("PATH", {
                let mut p = std::ffi::OsString::from(r.join("bin"));
                p.push(":");
                p.push(std::env::var_os("PATH").unwrap_or_default());
                p
            })
            .env("HOME", r.join("home"))
            .env("TMPDIR", r.join("tmp"))
            .env("GB_STUB_DIR", r.join("stub"))
            .env("GOAT_MESH_PROBE", "0")
            .env("GOAT_DOOR_OPEN", "0")
            .env("GOAT_NO_FUN", "1")
            .env("GOAT_EXPLAIN", "0")
            .env("GOAT_LANG", "en")
            .env("NO_COLOR", "1")
            .current_dir(r)
            .output()
            .unwrap()
    }

    fn probed(&self) -> bool {
        std::fs::read_to_string(self.root.path().join("stub/calls"))
            .unwrap_or_default()
            .contains("GBSTANDBY")
    }
}

fn text(o: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    )
}

/// A two-core site, the shape that refused: zagros-core-b has no hub-authority row and
/// streams from zagros-core-a, which is converged: the group is converged.
#[test]
fn a_b_core_streaming_from_a_converged_core_a_is_converged() {
    let w = world(true);
    w.answers(DIGEST, "true streaming 10.20.0.11");
    let out = w.verify();
    let t = text(&out);
    assert_eq!(out.status.code(), Some(0), "{t}");
    assert!(t.contains(&format!("converged through its primary {A} — no hub-authority ledger row here; postgres-a is a streaming standby of 10.20.0.11 (read live)")), "{t}");
}

#[test]
fn a_promoted_standby_with_no_row_is_not_converged() {
    let w = world(true);
    w.answers(DIGEST, "false none -");
    let out = w.verify();
    let t = text(&out);
    assert_ne!(out.status.code(), Some(0), "{t}");
    assert!(t.contains("NOT converged — no hub-authority ledger row here, and postgres-a is not a streaming standby (read live: false none -)"), "{t}");
}

#[test]
fn a_standby_streaming_from_a_host_that_is_not_converged_is_not_converged() {
    let w = world(true);
    w.answers(OTHER, "true streaming 10.20.0.11");
    let out = w.verify();
    let t = text(&out);
    assert_ne!(out.status.code(), Some(0), "{t}");
    assert!(t.contains(&format!("NOT converged — no hub-authority ledger row here; postgres-a streams from {A} (10.20.0.11), which is not converged on {DIGEST}")), "{t}");
}

/// Without `replicated_standby`, a host with no row is not converged and nothing reads postgres.
#[test]
fn without_replicated_standby_a_host_with_no_row_is_not_converged_and_nothing_is_probed() {
    let w = world(false);
    w.answers(DIGEST, "true streaming 10.20.0.11");
    let out = w.verify();
    let t = text(&out);
    assert_ne!(out.status.code(), Some(0), "{t}");
    assert!(
        t.contains(&format!(
            "NOT converged — ledger tail: {B} | CHANGED | rc=0 | (stdout) NO_LEDGER"
        )),
        "{t}"
    );
    assert!(!w.probed());
}
