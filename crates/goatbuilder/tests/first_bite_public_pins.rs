//! first-bite, the decoder, has a row in the public pins
//! (docs/design/goatbuilder-build-targets.md section 3.2). It is opt-in: a
//! goatnet whose row lists it carries its pin on its first-bite machines' group
//! and on its network taps' group, whose type may run it (`may_run`), and on no
//! other group; a goatnet that does not list it carries it nowhere. The
//! table read here is this repository's own `ops/pins/fleet-pins.yaml`, with a
//! synthetic `goatnets:`. Both avenues render the same bytes.

use std::path::{Path, PathBuf};
use std::process::Command;

const FIRST_BITE: &str = "USAREUR-AF/first-bite@v1.1.0@sha256:b8776f12584ae4bf283ca647b87c86d21b5e0835ff3ae153c4d8e7d89f4bc499";
const GROUPS: [&str; 6] = [
    "zagros_hosts",
    "zagros_first_bite_hosts",
    "zagros_network_tap_hosts",
    "example_hosts",
    "example_first_bite_hosts",
    "example_network_tap_hosts",
];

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

/// The public table's components, under two goatnets: zagros opts in to
/// first-bite, example does not. Each has a core group, a first-bite group and a
/// network tap's group.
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
    let mut table: serde_yaml::Value =
        serde_yaml::from_str(&std::fs::read_to_string(r.join("ops/pins/fleet-pins.yaml")).unwrap())
            .unwrap();
    assert_eq!(
        table["goatnets"],
        serde_yaml::from_str::<serde_yaml::Value>("{}").unwrap(),
        "the public table declares no goatnet"
    );
    table["goatnets"] = serde_yaml::from_str(
        "zagros:\n  members: [zagros_hosts, zagros_first_bite_hosts, zagros_network_tap_hosts]\n  opt_in: [first-bite]\nexample:\n  members: [example_hosts, example_first_bite_hosts, example_network_tap_hosts]\n",
    )
    .unwrap();
    // A row with no public image (`fleet: null`) needs each goatnet's own value; these
    // goatnets run none of them.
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
    std::fs::write(
        root.join("ops/pins/fleet-pins.yaml"),
        serde_yaml::to_string(&table).unwrap(),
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
    .unwrap_or_default()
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
fn the_public_first_bite_row_lands_on_an_opted_in_goatnets_first_bite_and_tap_groups_alone() {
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
        for g in ["zagros_first_bite_hosts", "zagros_network_tap_hosts"] {
            let carried = pins(root, g);
            assert!(
                carried
                    .lines()
                    .any(|l| l == format!("first_bite_release: \"{FIRST_BITE}\"")),
                "{}: an opted-in goatnet's {g} carries first-bite's pin: {carried}",
                root.display()
            );
        }
        for g in [
            "zagros_hosts",
            "example_hosts",
            "example_first_bite_hosts",
            "example_network_tap_hosts",
        ] {
            assert!(
                !pins(root, g).contains("first_bite_release"),
                "{}: {g} carries first-bite: {}",
                root.display(),
                pins(root, g)
            );
        }
    }
    for g in GROUPS {
        assert_eq!(pins(&rust, g), pins(&py, g), "{g}");
    }
}
