//! A network-jump machine runs the goatnet's SPIRE agent (phase 13's builtin
//! site-spire-agent, spire-agent-deploy.yml, whose role refuses placeholder
//! SPIRE images) and herd-connector (herd-connector-deploy.yml). Its own phases
//! install them, so the type lists them in `carries:`: its member group's
//! pins.yml carries those three components' pins and no other, and neither
//! join-node nor `goatbuilder deploy` puts them on the machine as components.
//! Both avenues render the same bytes.

use std::path::{Path, PathBuf};
use std::process::Command;

const GROUPS: [&str; 2] = ["zagros_hosts", "zagros_network_jump_hosts"];

/// SPIRE's two images and herd-connector as ops/pins/fleet-pins.yaml declares
/// them (herd-connector, which has no fleet value, given one here), and a
/// component no network-jump machine runs.
const COMPONENTS: &str = "  spire:\n    owns_state: true\n    rollback: none\n    var: spire_server_image\n    fleet: ghcr.io/spiffe/spire-server:1.11.2@sha256:0ca091ecef5cbc19f2900a789f68ff5c00a31b056768468c6f2d4c3160a7f03c\n  spire-agent:\n    owns_state: true\n    rollback: none\n    coupled_with: [spire]\n    var: spire_agent_image\n    fleet: ghcr.io/spiffe/spire-agent:1.11.2@sha256:7561ee91bfe07812f335d5b9e564bbb2ab77ef601558898a23177f692db15fc1\n  herd-connector:\n    owns_state: false\n    rollback: pin-revert\n    var: herd_connector_image\n    fleet: registry.example.org/herd-connector:1.0.0@sha256:1111111111111111111111111111111111111111111111111111111111111111\n  zenoh-router:\n    owns_state: true\n    rollback: pin-revert\n    var: zenoh_router_image\n    deploy_playbook: zenoh-deploy.yml\n    fleet: ghcr.io/example/zenoh@sha256:f8c8076245e2938abdb1d5b8485103eab8d19c95d44bed299222efe6f4019f93\n";

fn real() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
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

/// A goatnet whose members are its core group and a network-jump group, with
/// the components above, the real type
/// and family files, and both renderers.
fn tree(root: &Path) {
    let r = real();
    for d in [
        "ops/consistency/python",
        "ops/consistency/schema",
        "ops/goatbuilder/targets",
        "ops/goatbuilder/families",
    ] {
        copy_tree(&r.join(d), &root.join(d));
    }
    std::fs::create_dir_all(root.join("ops/pins")).unwrap();
    for f in [
        "ops/pins/generate-pins.py",
        "ops/pins/parity-capabilities.yaml",
        "ops/pins/unmigrated-pins.txt",
    ] {
        std::fs::copy(r.join(f), root.join(f)).unwrap();
    }
    for g in GROUPS {
        std::fs::create_dir_all(root.join("ops/ansible/group_vars").join(g)).unwrap();
    }
    std::fs::write(
        root.join("ops/pins/fleet-pins.yaml"),
        format!(
            "goatnets:\n  zagros:\n    members: [{}]\ncomponents:\n{COMPONENTS}",
            GROUPS.join(", ")
        ),
    )
    .unwrap();
    std::fs::write(
        root.join("ops/pins/lite-pins.yaml"),
        "---\ngoatnets: {}\ncomponents: {}\n",
    )
    .unwrap();
}

fn pins(root: &Path, group: &str) -> String {
    std::fs::read_to_string(
        root.join("ops/ansible/group_vars")
            .join(group)
            .join("pins.yml"),
    )
    .unwrap()
}

fn vars(text: &str) -> Vec<&str> {
    text.lines()
        .filter(|l| !l.starts_with('#') && !l.starts_with(' ') && l.contains(':'))
        .filter_map(|l| l.split(':').next())
        .filter(|v| v.ends_with("_image") || v.ends_with("_release"))
        .collect()
}

fn run(c: &mut Command) {
    let o = c.output().unwrap();
    assert!(
        o.status.success(),
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    );
}

#[test]
fn a_network_jump_group_carries_the_spire_and_herd_connector_pins_alone_on_both_avenues() {
    let dir = tempfile::tempdir().unwrap();
    let (rust, py) = (dir.path().join("rust"), dir.path().join("py"));
    tree(&rust);
    tree(&py);
    run(Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .current_dir(&rust)
        .args(["pins", "--yes"]));
    run(Command::new("python3")
        .current_dir(&py)
        .arg("ops/pins/generate-pins.py"));
    for root in [&rust, &py] {
        let nj = pins(root, "zagros_network_jump_hosts");
        let mut got = vars(&nj);
        got.sort();
        assert_eq!(
            got,
            [
                "herd_connector_image",
                "spire_agent_image",
                "spire_server_image"
            ],
            "{}: {nj}",
            root.display()
        );
        assert!(
            vars(&pins(root, "zagros_hosts")).contains(&"zenoh_router_image"),
            "the core group still carries the goatnet's other components"
        );
    }
    for g in GROUPS {
        assert_eq!(pins(&rust, g), pins(&py, g), "{g}");
    }
}
