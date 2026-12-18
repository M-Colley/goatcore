//! `doctor --target billie --live` (gate J17; docs/design/goatbuilder-build-targets.md
//! section 3.4), through the built binary: on each Billie node, every kid a
//! declared sensor names runs, a kid no sensor names is a warning, and the
//! platform's own `billie verify` passes. `with-aws`, which starts every ansible
//! tool, is a stand-in that answers the one read command with what each stand-in
//! machine would print.

#[path = "common/coverage.rs"]
mod coverage;
#[path = "../src/test_support.rs"]
mod test_support;

use std::path::Path;
use std::process::Command;

const SENSOR: &str = "billie_sensors:\n  - {kid: weather-station-bite, listener: wx-udp, transport: udp, port: 40100, bind_address: 192.0.2.20, source_cidr: 192.0.2.0/24}\n";
const PIN: &str = "example-org/example-billie@v0.3.0@sha256:1111111111111111111111111111111111111111111111111111111111111111";

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

/// Goatnet `zagros` with four Billie nodes on host-class boxes: b-1 declares a
/// sensor and runs its kid; b-2 declares none and runs a kid; b-3 declares a
/// sensor whose kid has failed, and its verification fails; b-4 does not answer.
fn checkout() -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    let r = t.path();
    let real = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    write(
        r,
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_billie_hosts]\nb-1\nb-2\nb-3\nb-4\n",
    );
    write(
        r,
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\n",
    );
    for (m, sensor) in [("b-1", true), ("b-2", false), ("b-3", true), ("b-4", true)] {
        write(
            r,
            &format!("ops/ansible/host_vars/{m}.yml"),
            &format!(
                "platform_family: host-class\n{}",
                if sensor { SENSOR } else { "" }
            ),
        );
    }
    for (f, d) in [
        ("inventory-hosts.py", "ops/scripts"),
        ("project-setting.sh", "ops/scripts"),
    ] {
        test_support::copied_executable(&real.join(d).join(f), &r.join(d).join(f));
    }
    let ok = |body: &str| format!("{{node}} | CHANGED | rc=0 >>\n{body}");
    for (m, text) in [
        ("b-1", ok("GBBI unitsrc 0\nGBBI units billie-kid-weather-station-bite.service=active \nGBBI verify 0\n")),
        ("b-2", ok("GBBI unitsrc 0\nGBBI units billie-kid-weather-station-bite.service=active \nGBBI verify 0\n")),
        ("b-3", ok("GBBI unitsrc 0\nGBBI units billie-kid-weather-station-bite.service=failed \nGBBI verify 2\nGBBI why fatal: [localhost]: FAILED! => {\"msg\": \"health timer inactive\"}\n")),
    ] {
        write(r, &format!("machine/{m}"), &text.replace("{node}", m));
    }
    test_support::executable(
        &r.join("ops/scripts/with-aws"),
        r#"#!/bin/sh
shift; [ "$1" = "--" ] && shift
echo "$*" >> "$GB_CALLS"
[ "$1" = ansible ] || exit 0
shift
node=""
while [ $# -gt 0 ]; do case "$1" in -i) shift 2 ;; -m) shift 2 ;; -b) shift ;; -a) shift 2 ;; *) node="$1"; shift ;; esac; done
[ -f "$GB_MACHINE/$node" ] || { printf '%s | UNREACHABLE! => {\n    "msg": "no route to host"\n}\n' "$node"; exit 4; }
cat "$GB_MACHINE/$node"
"#,
    );
    t
}

fn pin(root: &Path) {
    write(root, "ops/pins/fleet-pins.yaml", &format!("goatnets:\n  zagros:\n    members: [zagros_hosts, zagros_billie_hosts]\ncomponents:\n  billie-platform:\n    var: billie_platform_release\n    artifact_type: release\n    fleet: \"{PIN}\"\n    release:\n      checksums: SHA256SUMS\n      bundle: sigstore\n      files: {{amd64: p_amd64, arm64: p_arm64}}\n      signer: https://github.com/example-org/example-billie/.github/workflows/release.yml\n"));
    write(
        root,
        "ops/ansible/group_vars/zagros_billie_hosts/pins.yml",
        &format!("billie_platform_release: \"{PIN}\"\n"),
    );
    write(root, "ops/ansible/release-file-deploy.yml", "- name: the play of a release with none of its own\n  hosts: \"{{ target | mandatory }}\"\n  tasks: []\n");
}

fn run(root: &Path, args: &[&str]) -> (i32, String) {
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["-o", "json", args[0], "-C", root.to_str().unwrap()])
        .args(&args[1..])
        .env_clear()
        .envs(coverage::profile())
        .env("PATH", "/usr/sbin:/usr/bin:/sbin:/bin")
        .env("HOME", root.join("home"))
        .env("GB_CALLS", root.join("calls"))
        .env("GB_MACHINE", root.join("machine"))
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

type Row = (String, bool, String);

fn rows(out: &str) -> Vec<Row> {
    let v: serde_json::Value = serde_json::from_str(out).unwrap_or_else(|e| panic!("{e}: {out}"));
    v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| {
            (
                c["name"].as_str().unwrap().to_string(),
                c["ok"] == true,
                c["detail"].as_str().unwrap().to_string(),
            )
        })
        .collect()
}

/// A row's fix, or "" when it has none.
fn fix(out: &str, name: &str) -> String {
    let v: serde_json::Value = serde_json::from_str(out).unwrap();
    v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["name"] == name)
        .and_then(|c| c["fix"].as_str())
        .unwrap_or("")
        .to_string()
}

fn row<'a>(rows: &'a [Row], name: &str) -> &'a Row {
    rows.iter()
        .find(|r| r.0 == name)
        .unwrap_or_else(|| panic!("no row {name}: {rows:#?}"))
}

#[test]
fn each_machine_runs_exactly_its_declared_kids_and_its_verification_passes() {
    let t = checkout();
    pin(t.path());
    let (rc, out) = run(
        t.path(),
        &["doctor", "--target", "billie", "--site", "zagros", "--live"],
    );
    assert_ne!(rc, 0, "b-3 and b-4 fail: {out}");
    let rows = rows(&out);
    let r = row(&rows, "billie kids b-1");
    assert!(
        r.1 && r.2 == "each declared sensor's kid runs: weather-station-bite, and no other kid",
        "{r:?}"
    );
    assert!(row(&rows, "billie verify b-1").1, "{rows:#?}");
    // A kid no sensor names runs: a warning, not a failure.
    let r = row(&rows, "billie kids b-2");
    assert!(r.1 && r.2.starts_with("warning: no sensor is declared; and a kid no sensor declares runs: weather-station-bite"), "{r:?}");
    let r = row(&rows, "billie kids b-3");
    assert!(
        !r.1 && r
            .2
            .contains("billie-kid-weather-station-bite.service is failed"),
        "{r:?}"
    );
    let r = row(&rows, "billie verify b-3");
    assert!(
        !r.1 && r.2.contains("exit 2") && r.2.contains("health timer inactive"),
        "{r:?}"
    );
    // Each fix names the step that does it: phase 13 runs the kid's play, which
    // activates the kid, and the platform's play, which ends with billie verify.
    let f = fix(&out, "billie kids b-3");
    assert!(
        f.contains("phase 13")
            && f.contains("billie-kid-deploy.yml")
            && f.contains("billie kid activate"),
        "{f}"
    );
    let f = fix(&out, "billie verify b-3");
    assert!(
        f.contains("phase 13")
            && f.contains("billie-platform-deploy.yml")
            && f.contains("billie apply"),
        "{f}"
    );
    // A machine that did not answer is unknown, never a pass.
    for name in ["billie kids b-4", "billie verify b-4"] {
        let r = row(&rows, name);
        assert!(
            !r.1 && r.2.starts_with("UNKNOWN") && r.2.contains("UNREACHABLE"),
            "{r:?}"
        );
    }
    let calls = std::fs::read_to_string(t.path().join("calls")).unwrap();
    assert!(
        calls.contains(" b-1 -b -m shell -a ")
            && calls.contains("timeout 240 /usr/local/bin/billie verify"),
        "{calls}"
    );
    // A host-key or password prompt fails at once, and the connection is bounded.
    assert!(
        calls.contains(
            "ansible -i inventory/mgmt-hosts.ini -T 20 --ssh-extra-args=-o BatchMode=yes b-1 "
        ),
        "{calls}"
    );
}

#[test]
fn without_live_the_sensors_are_read_from_the_checkout_and_the_machines_are_not() {
    let t = checkout();
    let (_, out) = run(
        t.path(),
        &["doctor", "--target", "billie", "--site", "zagros"],
    );
    let rows = rows(&out);
    assert!(
        row(&rows, "billie")
            .2
            .starts_with("not checked: --live reads"),
        "{rows:#?}"
    );
    assert!(
        row(&rows, "sensors b-1")
            .2
            .starts_with("sensor weather-station-bite: udp 192.0.2.20:40100"),
        "{rows:#?}"
    );
    assert!(
        row(&rows, "sensors b-2")
            .2
            .starts_with("billie_sensors: none"),
        "{rows:#?}"
    );
    assert!(
        !t.path().join("calls").exists(),
        "nothing reads a machine without --live"
    );
}

#[test]
fn with_no_platform_pin_a_machine_without_billie_is_not_checked_for_its_verification() {
    let t = checkout();
    write(
        t.path(),
        "machine/b-2",
        "b-2 | CHANGED | rc=0 >>\nGBBI unitsrc 0\nGBBI units \nGBBI verify absent\n",
    );
    let (_, out) = run(
        t.path(),
        &[
            "doctor", "--target", "billie", "--site", "zagros", "--node", "b-2", "--live",
        ],
    );
    let unpinned = rows(&out);
    let r = row(&unpinned, "billie verify b-2");
    assert!(
        r.1 && r
            .2
            .starts_with("not checked: the platform is not installed, as declared"),
        "{r:?}"
    );
    assert!(
        row(&unpinned, "billie kids b-2").2 == "no sensor is declared, and no kid runs",
        "{unpinned:#?}"
    );
    // systemctl failed on the machine: its empty list is unknown, never "no kid runs".
    write(
        t.path(),
        "machine/b-2",
        "b-2 | CHANGED | rc=0 >>\nGBBI unitsrc 1\nGBBI units \nGBBI verify absent\n",
    );
    let (_, out) = run(
        t.path(),
        &[
            "doctor", "--target", "billie", "--site", "zagros", "--node", "b-2", "--live",
        ],
    );
    let r = row(&rows(&out), "billie kids b-2").clone();
    assert!(
        !r.1 && r.2.starts_with("UNKNOWN") && r.2.contains("systemctl"),
        "{r:?}"
    );
    write(
        t.path(),
        "machine/b-2",
        "b-2 | CHANGED | rc=0 >>\nGBBI unitsrc 0\nGBBI units \nGBBI verify absent\n",
    );
    // With a pin, the same machine fails: the platform should be there.
    pin(t.path());
    let (_, out) = run(
        t.path(),
        &[
            "doctor", "--target", "billie", "--site", "zagros", "--node", "b-2", "--live",
        ],
    );
    let pinned = rows(&out);
    let r = row(&pinned, "billie verify b-2");
    assert!(!r.1 && r.2.contains("not installed"), "{r:?}");
}

#[test]
fn a_node_that_is_not_one_host_of_the_group_is_refused_and_nothing_runs_on_it() {
    let t = checkout();
    pin(t.path());
    // An Ansible pattern would run the root read on every host it matches; a
    // name outside the group is not a Billie node.
    for node in [
        "all",
        "*",
        "b-1,b-2",
        "b-1:b-2",
        "!b-1",
        "zagros_billie_hosts",
        "mgmt-zagros-01-a",
        "../b-1",
    ] {
        let (rc, out) = run(
            t.path(),
            &[
                "doctor", "--target", "billie", "--site", "zagros", "--node", node, "--live",
            ],
        );
        assert_ne!(rc, 0, "{node}: {out}");
        let r = row(&rows(&out), &format!("billie {node}")).clone();
        assert!(
            !r.1 && r.2.starts_with("refused:") && r.2.contains("[zagros_billie_hosts]"),
            "{node}: {r:?}"
        );
        assert!(
            rows(&out)
                .iter()
                .all(|r| !r.0.starts_with("billie kids") && !r.0.starts_with("billie verify")),
            "{node}: {out}"
        );
    }
    let calls = std::fs::read_to_string(t.path().join("calls")).unwrap_or_default();
    assert!(
        !calls.contains(" -b -m shell"),
        "nothing is read as root: {calls}"
    );
}

#[test]
fn a_machine_whose_sensors_are_not_read_is_not_judged_and_fails() {
    let t = checkout();
    pin(t.path());
    write(
        t.path(),
        "ops/ansible/host_vars/b-1.yml",
        "platform_family: host-class\nbillie_sensors: not-a-list\n",
    );
    let (rc, out) = run(
        t.path(),
        &[
            "doctor", "--target", "billie", "--site", "zagros", "--node", "b-1", "--live",
        ],
    );
    assert_ne!(rc, 0, "{out}");
    let rows = rows(&out);
    let r = row(&rows, "billie kids b-1");
    assert!(
        !r.1 && r
            .2
            .starts_with("not judged: the machine's sensors are not read"),
        "{r:?}"
    );
    // The verification is the machine's own, and is still read.
    assert!(row(&rows, "billie verify b-1").1, "{rows:#?}");
}
