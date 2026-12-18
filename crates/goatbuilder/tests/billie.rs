//! The Billie node type (gate J17; docs/design/goatbuilder-build-targets.md
//! section 3.4), through the built binary: `join-node` builds the machine by
//! push, the families it accepts are held, and phase 13 installs the platform at
//! its release pin and, for each declared sensor, that sensor's kid; a kid no
//! sensor names is a declared skip, so a node with no sensor runs no kid.
//! Nothing here reaches a host: every run is a dry run or refused.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::Path;
use std::process::Command;

const GROUP: &str = "zagros_billie_hosts";
const PIN: &str = "example-org/example-billie@v0.3.0@sha256:1111111111111111111111111111111111111111111111111111111111111111";
const KID: &str = "weather-station-bite";
const SENSOR: &str = "billie_sensors:\n  - {kid: weather-station-bite, listener: wx-udp, transport: udp, port: 40100, bind_address: 192.0.2.20, source_cidr: 192.0.2.0/24, interface: eth1, address: 192.0.2.20/24}\n";

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

/// Goatnet `zagros`, one founder site with one Billie node of the family given.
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
        &format!("[zagros_hosts]\nmgmt-zagros-01-a\n[{GROUP}]\nb-1\n"),
    );
    write(
        t.path(),
        "ops/ansible/host_vars/b-1.yml",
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

/// The platform and (with `kid`) the kid, pinned for the node's group, as one
/// release's files.
fn pin(root: &Path, kid: bool) {
    let row = |name: &str, var: &str, file: &str| {
        format!("  {name}:\n    var: {var}\n    artifact_type: release\n    fleet: \"{PIN}\"\n    release:\n      checksums: SHA256SUMS\n      bundle: sigstore\n      files: {{amd64: {file}_amd64, arm64: {file}_arm64}}\n      signer: https://github.com/example-org/example-billie/.github/workflows/release.yml\n")
    };
    let mut pins = format!(
        "goatnets:\n  zagros:\n    members: [zagros_hosts, {GROUP}]\ncomponents:\n{}",
        row(
            "billie-platform",
            "billie_platform_release",
            "billie-platform"
        )
    );
    let mut group = format!("billie_platform_release: \"{PIN}\"\n");
    if kid {
        pins.push_str(&row(
            "billie-kid-weather-station-bite",
            "billie_kid_weather_station_bite_release",
            "billie-kid-weather-station-bite",
        ));
        group.push_str(&format!(
            "billie_kid_weather_station_bite_release: \"{PIN}\"\n"
        ));
    }
    write(root, "ops/pins/fleet-pins.yaml", &pins);
    write(
        root,
        &format!("ops/ansible/group_vars/{GROUP}/pins.yml"),
        &group,
    );
    write(root, "ops/ansible/release-file-deploy.yml", "- name: the play of a release with none of its own\n  hosts: \"{{ target | mandatory }}\"\n  tasks: []\n");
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
    "b-1",
    "--class",
    "billie",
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

fn declared(out: &str) -> Vec<String> {
    rows(out)
        .iter()
        .filter(|r| r["name"] == "declared")
        .map(|r| r["detail"].as_str().unwrap().to_string())
        .collect()
}

#[test]
fn with_no_sensor_the_platform_is_installed_and_no_kid_is() {
    for family in ["small-computer", "host-class"] {
        let t = checkout(family);
        pin(t.path(), true);
        let (rc, out) = run(t.path(), &JOIN);
        assert_eq!(rc, 0, "{out}");
        let p = phases(&out);
        assert!(
            p.iter().any(
                |x| x.starts_with("=== Phase 13 [A] [billie] Billie platform") && x.contains(PIN)
            ),
            "{p:?}"
        );
        assert!(
            p.iter()
                .any(|x| x.starts_with("=== Phase 3 [GATE] billie-platform's release")),
            "{p:?}"
        );
        assert!(
            p.iter()
                .any(|x| x.starts_with("=== Phase 13 [SKIP] [billie] kid weather-station-bite")),
            "{p:?}"
        );
        assert!(
            out.contains("no sensor of b-1 names the kid weather-station-bite"),
            "{out}"
        );
        assert!(
            !p.iter()
                .any(|x| x.contains("billie-kid-weather-station-bite's release")),
            "no kid is verified or installed: {p:?}"
        );
        assert!(
            declared(&out)
                .iter()
                .any(|d| d.contains("billie_sensors: none, so no kid runs on it")),
            "{out}"
        );
    }
}

#[test]
fn a_declared_sensor_installs_exactly_its_kid() {
    let t = checkout("small-computer");
    pin(t.path(), true);
    write(
        t.path(),
        "ops/ansible/host_vars/b-1.yml",
        &format!("platform_family: small-computer\n{SENSOR}"),
    );
    let (rc, out) = run(t.path(), &JOIN);
    assert_eq!(rc, 0, "{out}");
    let p = phases(&out);
    assert!(
        p.iter().any(|x| x
            .starts_with("=== Phase 3 [GATE] billie-kid-weather-station-bite's release")
            && x.contains(PIN)),
        "{p:?}"
    );
    assert!(
        p.iter().any(
            |x| x.starts_with("=== Phase 13 [A] [billie] kid weather-station-bite")
                && x.contains(PIN)
        ),
        "{p:?}"
    );
    assert!(
        !p.iter().any(|x| x.contains("[SKIP] [billie] kid")),
        "{p:?}"
    );
    assert!(declared(&out).iter().any(|d| d.contains("sensor weather-station-bite: udp 192.0.2.20:40100 from 192.0.2.0/24; listener wx-udp; eth1 at 192.0.2.20/24 (ops/ansible/host_vars/b-1.yml)")), "{out}");
}

#[test]
fn a_declared_sensor_whose_kid_has_no_pin_is_refused_before_the_node_changes() {
    let t = checkout("host-class");
    pin(t.path(), false);
    write(
        t.path(),
        "ops/ansible/host_vars/b-1.yml",
        &format!("platform_family: host-class\n{SENSOR}"),
    );
    let (_, out) = run(t.path(), &JOIN);
    // Phase 0, the read-only goatnet readiness check, comes first; the
    // refusal is the first phase that would touch the node.
    let p: Vec<_> = phases(&out)
        .into_iter()
        .filter(|x| !x.starts_with("=== Phase 0 "))
        .collect();
    assert!(
        p[0].starts_with("=== Phase 1 [GATE]") && p[0].contains("GB-471"),
        "{p:?}"
    );
    assert!(
        out.contains(&format!(
            "GB-471: b-1 declares sensors whose kid has no release pin for {GROUP}: {KID}"
        )),
        "{out}"
    );
    assert!(!p.iter().any(|x| x.contains("[A] [billie] kid")), "{p:?}");
}

#[test]
fn a_sensor_for_a_kid_the_type_does_not_install_is_refused() {
    let t = checkout("host-class");
    pin(t.path(), true);
    write(
        t.path(),
        "ops/ansible/host_vars/b-1.yml",
        &format!(
            "platform_family: host-class\n{}",
            SENSOR.replace("kid: weather-station-bite", "kid: radar-x")
        ),
    );
    let (rc, out) = run(t.path(), &JOIN);
    assert!(
        rc == 2
            && out.contains("GB-471")
            && out.contains("installs no such kid (it installs: weather-station-bite)")
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
}

#[test]
fn a_sensor_declaration_that_is_not_valid_is_refused() {
    let t = checkout("host-class");
    write(
        t.path(),
        "ops/ansible/host_vars/b-1.yml",
        &format!(
            "platform_family: host-class\n{}",
            SENSOR.replace("transport: udp", "transport: sctp")
        ),
    );
    let (rc, out) = run(t.path(), &JOIN);
    assert!(
        rc == 2
            && out.contains("GB-470")
            && out.contains("udp or tcp")
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
}

#[test]
fn with_no_pin_nothing_is_installed_and_a_family_it_does_not_accept_is_refused() {
    let t = checkout("small-computer");
    let (rc, out) = run(t.path(), &JOIN);
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("this machine runs no relays"), "{out}");
    let (rc, out) = run(checkout("cloud").path(), &JOIN);
    assert!(
        rc != 0 && out.contains("GB-376") && !out.contains("=== Phase"),
        "{out}"
    );
}
