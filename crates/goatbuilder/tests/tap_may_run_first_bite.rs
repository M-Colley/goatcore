//! A network tap may run first-bite (docs/design/goatbuilder-build-targets.md
//! section 3.8: what reads the recording is a service the machine may run, not
//! part of the type). The network-tap type lists it in `may_run:`, so a tap's
//! member group carries first-bite's pin beside goatrope's, and `goatbuilder
//! deploy --component first-bite --group <the tap's group>` finds it there. A
//! component a type may run is not installed by join-node. Both avenues render
//! the same bytes.

use std::path::{Path, PathBuf};
use std::process::Command;

const GROUPS: [&str; 2] = ["zagros_hosts", "zagros_network_tap_hosts"];
const GOATROPE: &str = "USAREUR-AF/goatrope@goatrope-v0.4.2@sha256:da552c1da54edf58970dd15453bc2fe50884090a1a7bc69b6ac9fb4f4ec2c764";
const FIRST_BITE: &str = "USAREUR-AF/first-bite@v1.1.0@sha256:b8776f12584ae4bf283ca647b87c86d21b5e0835ff3ae153c4d8e7d89f4bc499";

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

/// A goatnet whose members are its core group and a tap's group, with
/// goatrope and first-bite declared as the network-tap VM type declares them,
/// the real type and family files, and both renderers.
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
            "goatnets:\n  zagros:\n    members: [{}]\ncomponents:\n  goatrope:\n    var: goatrope_release\n    artifact_type: release\n    owns_state: true\n    rollback: pin-revert\n    fleet: \"{GOATROPE}\"\n    release:\n      checksums: SHA256SUMS\n      files: {{amd64: goatrope-0.4.2.tar.gz, arm64: goatrope-0.4.2.tar.gz}}\n      signer: https://github.com/USAREUR-AF/goatrope/.github/workflows/release.yml\n      play: deploy/ansible/goatrope-deploy.yml\n  first-bite:\n    var: first_bite_release\n    artifact_type: release\n    owns_state: true\n    rollback: pin-revert\n    fleet: \"{FIRST_BITE}\"\n    release:\n      checksums: SHA256SUMS\n      bundle: attestation\n      files: {{amd64: first-bite-1.1.0-x86_64-linux-gnu.tar.gz, arm64: first-bite-1.1.0-aarch64-linux-gnu.tar.gz}}\n      signer: https://github.com/USAREUR-AF/first-bite/.github/workflows/release.yml\n",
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
fn a_tap_group_carries_first_bite_beside_goatrope_on_both_avenues() {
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
        let tap = pins(root, "zagros_network_tap_hosts");
        assert_eq!(
            vars(&tap),
            ["goatrope_release", "first_bite_release"],
            "{}: {tap}",
            root.display()
        );
        assert!(tap.contains(FIRST_BITE), "{tap}");
    }
    for g in GROUPS {
        assert_eq!(pins(&rust, g), pins(&py, g), "{g}");
    }
}
