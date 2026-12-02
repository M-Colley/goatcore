//! A member group carries the components its machines' type declares (ADR 1257
//! decision 2; docs/design/goatbuilder-build-targets.md). A goatnet whose members
//! are its core groups and a goat-processors machine's group, and which opts in to
//! goat-processors-runner, renders the runner's pin into the goat-processors group
//! alone, and none of the core components there. `diff`, `verify`, `status` and
//! `deploy` read which groups carry a component from these files (push::want), so
//! they expect the runner on that machine only. An opt-in component no type
//! declares stays in every member group. Both avenues render the same bytes.

use std::path::{Path, PathBuf};
use std::process::Command;

const GROUPS: [&str; 3] = ["zagros_hosts", "beta_hosts", "beta_goat_processors_hosts"];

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

/// A tree with the goatnet above, the real type and family files, and both
/// renderers.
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
    // The runner's row as the fleet table declares it, so its release shape is the real one.
    let fleet: serde_yaml::Value =
        serde_yaml::from_str(&std::fs::read_to_string(r.join("ops/pins/fleet-pins.yaml")).unwrap())
            .unwrap();
    let runner = serde_yaml::to_string(&fleet["components"]["goat-processors-runner"]).unwrap();
    let runner: String = runner.lines().map(|l| format!("    {l}\n")).collect();
    let digest = |c: char| std::iter::repeat_n(c, 64).collect::<String>();
    std::fs::write(
        root.join("ops/pins/fleet-pins.yaml"),
        format!(
            "goatnets:\n  zagros:\n    members: [{}]\n    opt_in: [goat-processors-runner, extra]\ncomponents:\n  app:\n    var: app_image\n    fleet: \"ghcr.io/example-org/app@sha256:{}\"\n  extra:\n    var: extra_image\n    opt_in: true\n    fleet: \"ghcr.io/example-org/extra@sha256:{}\"\n  goat-processors-runner:\n{runner}",
            GROUPS.join(", "),
            digest('a'),
            digest('b')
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
fn a_goat_processors_member_group_carries_the_runner_alone_and_the_core_groups_do_not() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    tree(root);
    run(Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .current_dir(root)
        .args(["pins", "--yes"]));
    assert_eq!(
        vars(&pins(root, "beta_goat_processors_hosts")),
        ["goat_processors_runner_release"]
    );
    for core in ["zagros_hosts", "beta_hosts"] {
        let text = pins(root, core);
        let v = vars(&text);
        assert!(
            !v.contains(&"goat_processors_runner_release"),
            "{core}: {v:?}"
        );
        // An opt-in component no type declares keeps its goatnet-wide placement.
        assert_eq!(v, ["app_image", "extra_image"], "{core}");
    }
}

#[test]
fn both_avenues_render_the_same_pins_for_a_typed_member_group() {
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
    for g in GROUPS {
        assert_eq!(pins(&rust, g), pins(&py, g), "{g}");
    }
}

/// Core's group template `{site_us}_hosts` also fits `beta_goat_processors_hosts`.
/// With core declaring a service, the goat-processors group still carries the
/// runner alone (the template with the most literal text decides), and the core
/// groups carry core's service alone, on both avenues.
#[test]
fn a_core_type_with_a_service_does_not_claim_the_goat_processors_group() {
    let dir = tempfile::tempdir().unwrap();
    let (rust, py) = (dir.path().join("rust"), dir.path().join("py"));
    for root in [&rust, &py] {
        tree(root);
        let core = root.join("ops/goatbuilder/targets/core.yaml");
        let text = std::fs::read_to_string(&core).unwrap();
        std::fs::write(&core, format!("{text}services: [app]\n")).unwrap();
    }
    run(Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .current_dir(&rust)
        .args(["pins", "--yes"]));
    run(Command::new("python3")
        .current_dir(&py)
        .arg("ops/pins/generate-pins.py"));
    for root in [&rust, &py] {
        assert_eq!(
            vars(&pins(root, "beta_goat_processors_hosts")),
            ["goat_processors_runner_release"],
            "{}",
            root.display()
        );
        for core in ["zagros_hosts", "beta_hosts"] {
            assert_eq!(
                vars(&pins(root, core)),
                ["app_image"],
                "{core} in {}",
                root.display()
            );
        }
    }
    for g in GROUPS {
        assert_eq!(pins(&rust, g), pins(&py, g), "{g}");
    }
}
