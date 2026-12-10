//! A founder site's CA id is one value: the CA `mint-site-certs.sh` makes is
//! named by the site's cert manifest (`ca.ca_id` in
//! `ops/enrollment/manifests/<site>-certs.yaml`), and phase 12 signs the
//! portal's certificate under `goat_ca_id` in the site's group_vars
//! (`portal_cert_sign_ca_id`). When the two differ, standup refuses before its
//! first phase, a dry run included, naming both files and both values (GB-617).

#[path = "common/test_home.rs"]
mod test_home;

use std::path::Path;
use std::process::Command;

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

/// Goatnet `zagros`, one founder site, whose manifest names the CA `manifest_id`
/// and whose vars.yml sets `goat_ca_id: vars_id`.
fn checkout(manifest_id: &str, vars_id: &str) -> tempfile::TempDir {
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
        &format!("goatnet_founder: true\nsite_id: zagros\ngoat_ca_id: \"{vars_id}\"\nportal_cert_sign_ca_id: \"{{{{ goat_ca_id }}}}\"\n"),
    );
    write(
        t.path(),
        "ops/enrollment/manifests/zagros-certs.yaml",
        &format!("site_id: zagros\nca:\n  root_cert: ops/enrollment/ca/zagros/root-cert.pem\n  root_key: ~/.goat/state/zagros-ca/ca.key.age\n  ca_id: {manifest_id}            # e.g. dev-<site>-ca-ecdsa-<YYYY-MM-DD>\nleaves: []\n"),
    );
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n",
    );
    let scripts = t.path().join("ops/scripts");
    std::fs::create_dir_all(&scripts).unwrap();
    std::fs::copy(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/inventory-hosts.py"),
        scripts.join("inventory-hosts.py"),
    )
    .unwrap();
    t
}

fn dry_run(root: &Path) -> (i32, String) {
    // A home of the test's own: a dry run still writes its run record.
    let o = test_home::isolate(&mut Command::new(env!("CARGO_BIN_EXE_goatbuilder")))
        .args(["-C"])
        .arg(root)
        .args([
            "standup",
            "zagros",
            "--site",
            "zagros",
            "--profile",
            "lan",
            "--dry-run",
        ])
        .env("GOAT_NO_FUN", "1")
        .env("GOAT_LANG", "en")
        .env("NO_COLOR", "1")
        .env("GOAT_NO_CAFFEINATE", "1")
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

/// The tutorial's founder: the manifest's `ca.ca_id` set for this goatnet, the
/// example's `goat_ca_id` left as copied. Refused, naming both.
#[test]
fn a_founder_whose_goat_ca_id_is_not_the_manifest_s_ca_is_refused_naming_both() {
    let t = checkout(
        "dev-zagros-ca-ecdsa-2026-12-07",
        "dev-zagros-ca-ecdsa-2026-12-05",
    );
    let (rc, out) = dry_run(t.path());
    assert_ne!(rc, 0, "{out}");
    for want in [
        "GB-617",
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goat_ca_id",
        "dev-zagros-ca-ecdsa-2026-12-05",
        "ops/enrollment/manifests/zagros-certs.yaml",
        "ca.ca_id",
        "dev-zagros-ca-ecdsa-2026-12-07",
    ] {
        assert!(out.contains(want), "{want}: {out}");
    }
    assert!(
        !out.contains("=== Phase 1 "),
        "refused before the plan: {out}"
    );
}

/// The same two values: the plan is made.
#[test]
fn a_founder_whose_goat_ca_id_is_the_manifest_s_ca_plans() {
    let t = checkout(
        "dev-zagros-ca-ecdsa-2026-12-07",
        "dev-zagros-ca-ecdsa-2026-12-07",
    );
    let (rc, out) = dry_run(t.path());
    assert!(!out.contains("GB-617"), "{out}");
    assert_eq!(rc, 0, "{out}");
}
