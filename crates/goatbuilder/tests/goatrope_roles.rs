//! The goatrope type's roles (docs/design/goatbuilder-build-targets.md, the
//! goatrope type), through the built binary. A goatrope machine is a tap that
//! also decodes and sends: besides `tap:`, its host_vars declare the rest of
//! goatrope's declaration as TOML in `goatrope_extra_toml`, which goatrope's
//! own play appends, unread, after the `[tap]` and `[tap.record]` tables it
//! renders. join-node and doctor --target read it before any phase: they show
//! the machine's roles, and refuse (GB-605) a declaration that is missing, is
//! not TOML, puts a key before its first table, carries its own `schema` or
//! `[tap]`, declares a relay (not built in goatbuilder), names a table goatrope
//! does not know, or declares no role beyond the tap (that machine is a
//! network-tap). Nothing here reaches a host.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::Path;
use std::process::Command;

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

const TAP: &str = "platform_family: small-computer\ntap:\n  mode: listen\n  source: mirror-port\n  ports: [eth1]\n  management: eth0\ngoatrope_record:\n  ports: [eth1]\n  filter: \"\"\n  file_mb: 50\n  files: 40\n";

const SEND: &str = "[[send]]\nname = \"feed-a\"\nport = \"eth1\"\nmatch = { protocol = \"udp\", dst_port = 5000 }\nto = [\"udp://192.0.2.20:5000\", { url = \"tcp://192.0.2.21:5001\", framing = \"len32be\" }]\n";

const DECODE: &str = "[[decode]]\nname = \"decoder-a\"\ncomponent = \"first-bite\"\nbinary = \"/usr/local/bin/mind\"\nversion = \"1.2.3\"\nsha256 = \"0000000000000000000000000000000000000000000000000000000000000000\"\nports = [\"eth1\"]\n";

/// The host_vars of a goatrope machine whose `goatrope_extra_toml` is `toml`
/// (None: the key is absent).
fn host_vars(toml: Option<&str>) -> String {
    match toml {
        None => TAP.to_string(),
        Some(t) => {
            let body: String = t.lines().map(|l| format!("  {l}\n")).collect();
            format!("{TAP}goatrope_extra_toml: |\n{body}")
        }
    }
}

/// Goatnet `zagros`, one founder site, the machines `rope-*` in the goatrope
/// group; the type file is this build's.
fn checkout(machines: &[(&str, String)]) -> tempfile::TempDir {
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
    let names: Vec<&str> = machines.iter().map(|(n, _)| *n).collect();
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        &format!(
            "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_goatrope_hosts]\n{}\n",
            names.join("\n")
        ),
    );
    for (n, vars) in machines {
        write(t.path(), &format!("ops/ansible/host_vars/{n}.yml"), vars);
    }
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

fn join(root: &Path, node: &str) -> (i32, String) {
    run(
        root,
        &[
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
        ],
    )
}

#[test]
fn join_node_shows_what_the_machine_sends_and_decodes() {
    let t = checkout(&[
        ("rope-1", host_vars(Some(SEND))),
        ("rope-2", host_vars(Some(DECODE))),
        ("rope-3", host_vars(Some(&format!("{SEND}\n{DECODE}")))),
    ]);
    let (rc, out) = join(t.path(), "rope-1");
    assert_eq!(rc, 0, "{out}");
    assert!(
        out.contains("rope-1: listen from a mirror-port, fail-open"),
        "the tap line stays: {out}"
    );
    assert!(out.contains("rope-1: decode-and-send: send feed-a on eth1 to 2 destinations (ops/ansible/host_vars/rope-1.yml)"), "{out}");
    let (rc, out) = join(t.path(), "rope-2");
    assert!(rc == 0 && out.contains("rope-2: decode-and-send: decode decoder-a with first-bite 1.2.3 (ops/ansible/host_vars/rope-2.yml)"), "{out}");
    let (rc, out) = join(t.path(), "rope-3");
    assert!(rc == 0 && out.contains("rope-3: decode-and-send: send feed-a on eth1 to 2 destinations; decode decoder-a with first-bite 1.2.3"), "{out}");
}

#[test]
fn a_declaration_that_is_not_a_goatrope_role_is_refused_before_any_phase() {
    let cases: [(&str, Option<&str>, &str); 9] = [
        ("rope-none", None, "its host_vars declare no goatrope_extra_toml"),
        ("rope-empty", Some("# nothing\n"), "it declares no role beyond the tap ([[send]] or [[decode]]): a machine that only records is a network-tap"),
        ("rope-relay", Some(&format!("{SEND}\n[relay]\nover = \"mesh\"\n")), "[relay] is not built in goatbuilder"),
        ("rope-tap", Some(&format!("[tap]\nmode = \"inline\"\n{SEND}")), "[tap] is rendered by goatrope's play from tap: and goatrope_record:"),
        ("rope-schema", Some(&format!("schema = 1\n{SEND}")), "schema is a key before its first table"),
        ("rope-bare", Some(&format!("filter = \"udp\"\n{SEND}")), "filter is a key before its first table, which would land in [tap.record]"),
        ("rope-toml", Some("[[send]\nname = 1\n"), "it is not TOML"),
        ("rope-unknown", Some(&format!("{SEND}\n[[sniff]]\nname = \"x\"\n")), "[sniff] is not a table of goatrope's declaration (known: send, decode)"),
        ("rope-template", Some(&format!("{SEND}# {{{{ feeds }}}}\n")), "it is templated"),
    ];
    let machines: Vec<(&str, String)> = cases
        .iter()
        .map(|(n, toml, _)| (*n, host_vars(*toml)))
        .collect();
    let t = checkout(&machines);
    for (n, _, why) in cases {
        let (rc, out) = join(t.path(), n);
        assert!(
            rc != 0 && out.contains("GB-605") && out.contains(why),
            "{n}: {out}"
        );
        assert!(
            !out.contains("network-tap-machine.yml"),
            "{n}: refused before any phase: {out}"
        );
    }
}

#[test]
fn doctor_target_shows_each_machines_roles_and_refuses_a_bad_one() {
    let t = checkout(&[
        ("rope-1", host_vars(Some(SEND))),
        (
            "rope-2",
            host_vars(Some(&format!("{SEND}\n[relay]\nover = \"mesh\"\n"))),
        ),
    ]);
    let (_, out) = run(
        t.path(),
        &["doctor", "--target", "goatrope", "--site", "zagros"],
    );
    let v: serde_json::Value = serde_json::from_str(&out).unwrap_or_else(|e| panic!("{e}: {out}"));
    let rows = v["checks"].as_array().unwrap();
    let row = |name: &str| {
        rows.iter()
            .find(|r| r["name"] == name)
            .unwrap_or_else(|| panic!("no row {name}: {rows:?}"))
            .clone()
    };
    let ok = row("decode-and-send rope-1");
    assert!(
        ok["ok"] == true
            && ok["detail"]
                .as_str()
                .unwrap()
                .contains("send feed-a on eth1 to 2 destinations"),
        "{ok}"
    );
    let bad = row("decode-and-send rope-2");
    assert!(
        bad["ok"] == false
            && bad["detail"]
                .as_str()
                .unwrap()
                .contains("[relay] is not built in goatbuilder"),
        "{bad}"
    );
    let tap = row("tap rope-2");
    assert_eq!(
        tap["ok"], true,
        "the tap's own row reads only the tap: {tap}"
    );
}
