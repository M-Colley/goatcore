//! The scapegoat type (docs/design/goatbuilder-build-targets.md section 3.2),
//! through the built binary on a checkout of goatnet `zagros`: the type loads,
//! the families it accepts are held, its root is encrypted, and phase 13 names
//! the release component scapegoat, a declared skip that says why where the
//! checkout has no pin for it. A machine of it joins SCAPEGOAT alone (ADR
//! 1300), and a site whose taxonomy or rule intents lack that class refuses
//! the run at its first phase (GB-431). Nothing here reaches a host.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::Path;
use std::process::Command;

const GROUP: &str = "zagros_scapegoat_hosts";
const SKIP: &str = "scapegoat installs at a pinned, signed release, and it has no pin here: nothing is installed, and this machine speaks to no sensor";
const LABEL: &str =
    "scapegoat (its archive at the pinned, signed release, installed by its own install.sh)";

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

/// Goatnet `zagros`, one founder site with one scapegoat machine of the
/// family given.
fn checkout(family: &str) -> tempfile::TempDir {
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
        &format!("[zagros_hosts]\nmgmt-zagros-01-a\n[{GROUP}]\nsg-1\n"),
    );
    write(
        t.path(),
        "ops/ansible/host_vars/sg-1.yml",
        &format!("platform_family: {family}\n"),
    );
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
    "sg-1",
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

fn phases(out: &str) -> Vec<String> {
    rows(out)
        .iter()
        .filter(|r| r["name"] == "phase")
        .map(|r| r["detail"].as_str().unwrap().to_string())
        .collect()
}

fn row<'a>(r: &'a [serde_json::Value], name: &str) -> &'a serde_json::Value {
    r.iter()
        .find(|x| x["name"] == name)
        .unwrap_or_else(|| panic!("no row {name}: {r:?}"))
}

#[test]
fn with_no_pin_phase_13_is_the_declared_skip_that_names_the_missing_pin() {
    for family in ["small-computer", "host-class"] {
        let t = checkout(family);
        let (rc, out) = run(t.path(), &JOIN);
        assert_eq!(rc, 0, "{out}");
        assert!(out.contains(&format!("-e target={GROUP}")), "{out}");
        let p = phases(&out);
        let skip = p
            .iter()
            .find(|x| x.starts_with("=== Phase 13 [SKIP] [scapegoat]"))
            .unwrap_or_else(|| panic!("{p:?}"));
        assert!(skip.contains(LABEL), "{skip}");
        assert!(
            out.contains(&format!(
                "{SKIP}: this checkout has no ops/pins/fleet-pins.yaml, so scapegoat has no pin"
            )),
            "{out}"
        );
        assert!(!out.contains("scapegoat-deploy.yml"), "{out}");
    }
}

#[test]
fn it_joins_scapegoat_and_a_site_whose_rules_lack_the_class_is_refused_at_its_first_phase() {
    let (rc, out) = run(checkout("small-computer").path(), &JOIN);
    assert_eq!(rc, 0, "{out}");
    assert!(
        !out.contains("GB-430"),
        "the type declares its group: {out}"
    );
    let p = phases(&out);
    let gate = p
        .iter()
        .position(|x| x.starts_with("=== Phase 1 [GATE]") && x.contains("(GB-431)"))
        .unwrap_or_else(|| panic!("{p:?}"));
    let two = p
        .iter()
        .position(|x| x.starts_with("=== Phase 2"))
        .unwrap_or_else(|| panic!("{p:?}"));
    assert!(gate < two, "refused before the node changes: {p:?}");
    assert!(
        out.contains("GB-431: --class scapegoat declares the NetBird groups SCAPEGOAT"),
        "{out}"
    );
}

#[test]
fn a_family_the_type_does_not_accept_is_refused() {
    for family in ["cloud", "phone"] {
        let (rc, out) = run(checkout(family).path(), &JOIN);
        assert!(
            rc != 0 && out.contains("GB-376") && !out.contains("=== Phase"),
            "{family}: {out}"
        );
    }
}

#[test]
fn doctor_target_reads_the_type_its_encryption_and_its_missing_pin() {
    let t = checkout("host-class");
    let (_, out) = run(
        t.path(),
        &["doctor", "--target", "scapegoat", "--site", "zagros"],
    );
    assert!(!out.contains("GB-247"), "the type is known: {out}");
    let r = rows(&out);
    let c = row(&r, "component scapegoat");
    assert!(
        c["detail"]
            .as_str()
            .unwrap()
            .contains("scapegoat has no pin"),
        "{c}"
    );
    let e = row(&r, "encryption");
    assert!(
        e["ok"] == false
            && e["detail"]
                .as_str()
                .unwrap()
                .starts_with("UNKNOWN — scapegoat requires an encrypted root"),
        "not read without --live, never a pass: {e}"
    );
}
