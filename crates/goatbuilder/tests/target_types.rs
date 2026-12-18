//! Target types read from files (ADR 1257), through the built binary: a
//! private type needs no public change, a play that is not in the tree stops a
//! run and not a plan, and a machine of the wrong platform family is refused.
//! Nothing here reaches a host: every run is a dry run or refused before its
//! first phase.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::Path;
use std::process::Command;

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

/// Goatnet `zagros`, one founder site, in a checkout with no type files.
fn checkout() -> tempfile::TempDir {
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
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_acme_hosts]\nacme-1\n",
    );
    // The LAN address the site's SPIRE server publishes its attestation port
    // on, for a network-jump machine's agent (GB-490), and the founder's
    // management API the gate before it reads (GB-491).
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/spire.yml",
        "spire_server_bind_address: 192.0.2.20\npublic_mgmt_fqdn: netbird.zagros.example.org\n",
    );
    let scripts = t.path().join("ops/scripts");
    std::fs::create_dir_all(&scripts).unwrap();
    std::fs::copy(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/inventory-hosts.py"),
        scripts.join("inventory-hosts.py"),
    )
    .unwrap();
    // The fresh-source check a real run starts before its first play: the checkout is current, at this trunk commit.
    write(
        t.path(),
        "ops/scripts/fresh-source.sh",
        "#!/bin/sh\necho 0123456789abcdef0123456789abcdef01234567\n",
    );
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(
            scripts.join("fresh-source.sh"),
            std::fs::Permissions::from_mode(0o755),
        )
        .unwrap();
    }
    t
}

/// A private overlay's type, whose play is in no public repository.
fn with_acme(root: &Path) {
    write(
        root,
        "ops/goatbuilder/overlay/families/rack.yaml",
        "schema: goatbuilder-family/v1\nfamily: rack\ntitle: A rack server\nmodels: [rack-1]\n",
    );
    write(
        root,
        "ops/goatbuilder/overlay/targets/acme.yaml",
        "schema: goatbuilder-target/v1\ntype: acme\nfamilies: [rack]\nsite: {declared_by: has_acme_node, absent_reason: acme_absent_reason, standup: phase-14}\nphases:\n  - label: the acme appliance at {site}\n    plays:\n      - {play: acme-deploy.yml, args: \"-e target={group}\", from: overlay}\n",
    );
}

/// The exit code, stdout and stderr of one run.
fn run(root: &Path, args: &[&str]) -> (i32, String) {
    let home = root.join("home");
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["-o", "json", "--yes", args[0], "-C", root.to_str().unwrap()])
        .args(&args[1..])
        .env_clear()
        .envs(coverage::profile())
        .env("PATH", std::env::var("PATH").unwrap_or_default())
        .env("HOME", &home)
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

fn join<'a>(class: &'a str, node: &'a str, rest: &[&'a str]) -> Vec<&'a str> {
    let mut v = vec![
        "join-node",
        "zagros",
        "--site",
        "zagros",
        "--node",
        node,
        "--class",
        class,
        "--address",
        "192.0.2.9",
    ];
    v.extend(rest);
    v
}

#[test]
fn a_private_type_needs_no_public_change() {
    let t = checkout();
    let (rc, out) = run(t.path(), &join("acme", "acme-1", &["--dry-run"]));
    assert!(rc != 0 && out.contains("GB-247") && out.contains("known: billie, breakglass, core, federation-boundary, first-bite, goat-processors, goatrope, network-jump, network-tap, obs, octo-pod, phone, phone-peer, scapegoat, simple-boundary, vendor-gateway"), "no such type yet: {out}");
    with_acme(t.path());
    let (rc, out) = run(t.path(), &join("acme", "acme-1", &["--dry-run"]));
    assert_eq!(rc, 0, "{out}");
    assert!(
        out.contains("=== Phase 13 [A] [acme] the acme appliance at zagros ===")
            && out.contains("acme-deploy.yml -e target=zagros_acme_hosts -l acme-1"),
        "{out}"
    );
    assert!(
        out.contains("mgmt-host-baseline.yml -e target=zagros_acme_hosts"),
        "the node's own group throughout: {out}"
    );
    // standup builds the site's declared machine of the type, in phase 14.
    let standup = [
        "standup",
        "zagros",
        "--site",
        "zagros",
        "--profile",
        "lan",
        "--dry-run",
    ];
    let (rc, out) = run(t.path(), &standup);
    assert!(
        rc == 0 && out.contains("has_acme_node is not true"),
        "{out}"
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\nhas_acme_node: true\n",
    );
    let (rc, out) = run(t.path(), &standup);
    assert!(
        rc == 0
            && out.contains("=== Phase 14 [A] the acme appliance at zagros ===")
            && out.contains("acme-deploy.yml -e target=zagros_acme_hosts"),
        "{out}"
    );
}

/// A phase-14 type with no entry for this kind of site says so, rather than
/// building nothing and printing nothing.
#[test]
fn a_phase_14_type_with_nothing_for_this_site_says_so() {
    let t = checkout();
    with_acme(t.path());
    let text = std::fs::read_to_string(t.path().join("ops/goatbuilder/overlay/targets/acme.yaml"))
        .unwrap();
    write(
        t.path(),
        "ops/goatbuilder/overlay/targets/acme.yaml",
        &text.replace(
            "  - label: the acme appliance at {site}\n",
            "  - label: the acme appliance at {site}\n    when: joiner\n",
        ),
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\nhas_acme_node: true\n",
    );
    let (rc, out) = run(
        t.path(),
        &[
            "standup",
            "zagros",
            "--site",
            "zagros",
            "--profile",
            "lan",
            "--dry-run",
        ],
    );
    assert!(
        rc == 0
            && out.contains("no phase entry of the type acme is for a founder site")
            && !out.contains("acme-deploy.yml"),
        "{out}"
    );
}

#[test]
fn a_run_without_the_play_is_refused_before_its_first_phase() {
    let t = checkout();
    with_acme(t.path());
    let (rc, out) = run(t.path(), &join("acme", "acme-1", &[]));
    assert!(
        rc != 0
            && out.contains("GB-377")
            && out.contains("ops/ansible/acme-deploy.yml")
            && out.contains("private overlay")
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
    // goatcore does not have the network-jump play either: goatstuff does.
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml",
        &format!("herd_connector_image: \"{IMAGE}\"\n"),
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/pins.yml",
        SPIRE_PINS,
    );
    let (rc, out) = run(t.path(), &join("network-jump", "nj-1", &[]));
    assert!(
        rc != 0 && out.contains("GB-377") && out.contains("USAREUR-AF/goatstuff"),
        "{rc} {out}"
    );
    // A run that stops before phase 13 does not need it: the refusal is another one.
    let (_, out) = run(
        t.path(),
        &join("acme", "acme-1", &["--from", "3", "--to", "3"]),
    );
    assert!(!out.contains("GB-377"), "{out}");
    // standup, for the machines the site declares.
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\nhas_acme_node: true\n",
    );
    let (rc, out) = run(
        t.path(),
        &["standup", "zagros", "--site", "zagros", "--profile", "lan"],
    );
    assert!(
        rc != 0 && out.contains("GB-377") && out.contains("--to 13"),
        "{rc} {out}"
    );
}

/// The goatnet's SPIRE images, as `goatbuilder pins` writes them into a member group's pins.yml (synthetic digests).
const SPIRE_PINS: &str = "spire_server_image: \"ghcr.io/spiffe/spire-server:1.11.2@sha256:0000000000000000000000000000000000000000000000000000000000000002\"\nspire_agent_image: \"ghcr.io/spiffe/spire-agent:1.11.2@sha256:0000000000000000000000000000000000000000000000000000000000000003\"\n";

/// Phase 13 installs a network-jump machine's SPIRE agent (spire-agent-deploy.yml),
/// whose role reads the goatnet's SPIRE images. They reach the machine only through
/// its group's pins.yml, which `goatbuilder pins` writes for a member group of the
/// goatnet. A group that is no member had neither, and the run stopped in phase 13
/// at "'spire_server_image' is undefined". The plan refuses it before any phase.
#[test]
fn a_network_jump_machine_without_the_goatnets_spire_images_is_refused_before_any_phase() {
    let t = checkout();
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_network_jump_hosts]\nnj-1\n",
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml",
        &format!("herd_connector_image: \"{IMAGE}\"\n"),
    );
    let plan = join("network-jump", "nj-1", &["--dry-run"]);
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2
            && out.contains("GB-414")
            && out
                .contains("nj-1, a network-jump machine, needs spire_server_image: it is not set")
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
    assert!(
        out.contains("goatbuilder pins") && out.contains("member"),
        "the refusal names the pins step: {out}"
    );
    // The server image alone is not enough: the agent's is read too.
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/pins.yml",
        SPIRE_PINS.lines().next().unwrap(),
    );
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2 && out.contains("needs spire_agent_image: it is not set"),
        "{rc} {out}"
    );
    // Both, in the group's pins.yml as goatbuilder pins writes them: planned.
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/pins.yml",
        SPIRE_PINS,
    );
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 0
            && out.contains("nj-1: spire_server_image: ")
            && out.contains("nj-1: spire_agent_image: "),
        "{rc} {out}"
    );
}

/// An image an operator supplies, pinned by digest (synthetic).
const IMAGE: &str = "ghcr.io/example-org/herd-connector:1.0@sha256:0000000000000000000000000000000000000000000000000000000000000001";

#[test]
fn a_machine_without_its_types_input_is_refused_before_any_phase() {
    let t = checkout();
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_network_jump_hosts]\nnj-1\n",
    );
    let plan = join("network-jump", "nj-1", &["--dry-run"]);
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2
            && out.contains("GB-414")
            && out.contains(
                "nj-1, a network-jump machine, needs herd_connector_image: it is not set"
            )
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
    // The role's placeholder is not a value.
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml",
        "herd_connector_image: PENDING\n",
    );
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2
            && out.contains("sets it to 'PENDING', which is a placeholder")
            && out.contains("group_vars/zagros_network_jump_hosts/vars.yml"),
        "{rc} {out}"
    );
    // Set where Ansible reads it for the machine: its group's vars, or its own host_vars, which win.
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml",
        &format!("herd_connector_image: \"{IMAGE}\"\n"),
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/pins.yml",
        SPIRE_PINS,
    );
    let (rc, out) = run(t.path(), &plan);
    assert!(rc == 0 && out.contains(&format!("nj-1: herd_connector_image: {IMAGE} (ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml)")), "{rc} {out}");
    write(
        t.path(),
        "ops/ansible/host_vars/nj-1.yml",
        "herd_connector_image: PENDING\n",
    );
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2 && out.contains("host_vars/nj-1.yml sets it to 'PENDING'"),
        "{rc} {out}"
    );
    std::fs::remove_file(t.path().join("ops/ansible/host_vars/nj-1.yml")).unwrap();
    // doctor --target shows it as a row of its own.
    let (_, out) = run(
        t.path(),
        &[
            "doctor",
            "--target",
            "network-jump",
            "--site",
            "zagros",
            "--all",
        ],
    );
    assert!(
        out.contains("input nj-1 herd_connector_image") && out.contains(IMAGE),
        "{out}"
    );
    // standup refuses a run that reaches phase 14 before any phase; a dry run plans.
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml",
        "herd_connector_image: PENDING\n",
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\nhas_network_jump_node: true\n",
    );
    let (rc, out) = run(
        t.path(),
        &["standup", "zagros", "--site", "zagros", "--profile", "lan"],
    );
    assert!(
        rc == 2 && out.contains("GB-414") && !out.contains("=== Phase"),
        "{rc} {out}"
    );
    let (rc, out) = run(
        t.path(),
        &[
            "standup",
            "zagros",
            "--site",
            "zagros",
            "--profile",
            "lan",
            "--from",
            "1",
            "--to",
            "13",
        ],
    );
    assert!(!out.contains("GB-414"), "{rc} {out}");
}

#[test]
fn a_machine_of_the_wrong_family_is_refused() {
    let t = checkout();
    with_acme(t.path());
    write(
        t.path(),
        "ops/ansible/host_vars/acme-1.yml",
        "platform_family: small-computer\n",
    );
    let (rc, out) = run(t.path(), &join("acme", "acme-1", &["--dry-run"]));
    assert!(
        rc != 0 && out.contains("GB-376") && out.contains("host_vars/acme-1.yml"),
        "{rc} {out}"
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\nhas_acme_node: true\n",
    );
    let (rc, out) = run(
        t.path(),
        &[
            "standup",
            "zagros",
            "--site",
            "zagros",
            "--profile",
            "lan",
            "--dry-run",
        ],
    );
    assert!(rc != 0 && out.contains("GB-376"), "{rc} {out}");
    write(
        t.path(),
        "ops/ansible/host_vars/acme-1.yml",
        "platform_family: rack\n",
    );
    let (rc, out) = run(t.path(), &join("acme", "acme-1", &["--dry-run"]));
    assert_eq!(rc, 0, "{out}");
}

/// An obs machine may be a small computer (GBI-51): the stack's images run on
/// arm64, and the Raspberry Pi builder encrypts the root, so the group declares
/// no data volume of its own and keeps Docker's data on that root. join-node and
/// standup both plan it; a core machine on one is still refused.
#[test]
fn an_obs_machine_on_a_small_computer_is_planned() {
    let t = checkout();
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_obs_hosts]\nobs-1\n",
    );
    write(t.path(), "ops/ansible/utility-host-bootstrap.yml", "---\n");
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_obs_hosts/vars.yml",
        "obs_scrape_targets:\n  - {name: core-a-node, addr: \"192.0.2.10:9100\", job: node_exporter}\nluks_volumes_mgmt_host: []\ndocker_engine_data_root: /opt/docker-data/docker\n",
    );
    write(
        t.path(),
        "ops/ansible/host_vars/obs-1.yml",
        "platform_family: small-computer\n",
    );
    let (rc, out) = run(t.path(), &join("obs", "obs-1", &["--dry-run"]));
    assert!(
        rc == 0 && !out.contains("GB-376") && out.contains("obs-host-bootstrap.yml"),
        "{rc} {out}"
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\nhas_obs_host: true\n",
    );
    let (rc, out) = run(
        t.path(),
        &[
            "standup",
            "zagros",
            "--site",
            "zagros",
            "--profile",
            "lan",
            "--dry-run",
        ],
    );
    assert!(!out.contains("GB-376"), "{rc} {out}");
    write(
        t.path(),
        "ops/ansible/host_vars/mgmt-zagros-01-a.yml",
        "platform_family: small-computer\n",
    );
    let (rc, out) = run(t.path(), &join("core", "mgmt-zagros-01-a", &["--dry-run"]));
    assert!(
        rc != 0
            && out.contains("GB-376")
            && out.contains("the type core accepts only: host-class, cloud"),
        "{rc} {out}"
    );
}

#[test]
fn a_type_file_with_an_unknown_field_is_refused() {
    let t = checkout();
    with_acme(t.path());
    let at = "ops/goatbuilder/overlay/targets/acme.yaml";
    let text = std::fs::read_to_string(t.path().join(at)).unwrap();
    write(t.path(), at, &format!("{text}colour: red\n"));
    let (rc, out) = run(t.path(), &join("core", "node-x", &["--dry-run"]));
    assert!(
        rc != 0 && out.contains("GB-374") && out.contains(at) && out.contains("colour"),
        "{rc} {out}"
    );
    write(t.path(), at, &text.replace("[rack]", "[mainframe]"));
    let (rc, out) = run(t.path(), &join("core", "node-x", &["--dry-run"]));
    assert!(
        rc != 0 && out.contains("GB-375") && out.contains("mainframe"),
        "{rc} {out}"
    );
}

/// An overlay copied over goatcore changes no built-in type, through the binary.
#[test]
fn an_assembled_tree_whose_overlay_replaces_a_type_is_refused() {
    let t = checkout();
    let rel = "ops/goatbuilder/targets/breakglass.yaml";
    let text = std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../..")
            .join(rel),
    )
    .unwrap();
    write(t.path(), rel, &text);
    let git = |args: &[&str]| {
        let o = Command::new("git")
            .arg("-C")
            .arg(t.path())
            .args([
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@localhost",
                "-c",
                "commit.gpgsign=false",
            ])
            .args(args)
            .output()
            .unwrap();
        assert!(
            o.status.success(),
            "git {args:?}: {}",
            String::from_utf8_lossy(&o.stderr)
        );
        String::from_utf8_lossy(&o.stdout).trim().to_string()
    };
    git(&["init", "-q"]);
    git(&["add", "-A"]);
    git(&["commit", "-q", "-m", "goatcore"]);
    write(
        t.path(),
        ".goat-assembled",
        &format!(
            "goatcore_ref={}\noverlay_commit={}\n",
            git(&["rev-parse", "HEAD"]),
            "b".repeat(40)
        ),
    );
    let args = join("breakglass", "bg-1", &["--dry-run"]);
    let standup = [
        "standup",
        "zagros",
        "--site",
        "zagros",
        "--profile",
        "lan",
        "--dry-run",
    ];
    let (rc, out) = run(t.path(), &args);
    assert_eq!(rc, 0, "{out}");
    write(
        t.path(),
        rel,
        &text.replace("breakglass-nodes.yml", "other.yml"),
    );
    for a in [&args[..], &standup[..]] {
        let (rc, out) = run(t.path(), a);
        assert!(
            rc != 0 && out.contains("GB-378") && out.contains(rel),
            "{rc} {out}"
        );
    }
}

/// INFRA is granted to the obs type by name (ADR 1275), so an overlay never
/// takes a name this build ships, even in a tree whose own type files leave
/// that one out: an overlay's obs type, declaring INFRA, is refused.
#[test]
fn an_overlay_never_takes_a_name_this_build_ships() {
    let t = checkout();
    let rel = "ops/goatbuilder/targets/breakglass.yaml";
    let text = std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../..")
            .join(rel),
    )
    .unwrap();
    write(t.path(), rel, &text);
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_obs_hosts]\nobs-1\n",
    );
    write(
        t.path(),
        "ops/goatbuilder/overlay/targets/obs.yaml",
        "schema: goatbuilder-target/v1\ntype: obs\nfamilies: [host-class]\nmesh_groups: [INFRA]\nphases:\n  - label: an overlay's obs\n    plays:\n      - {play: acme-deploy.yml, args: \"-e target={group}\", from: overlay}\n",
    );
    let (rc, out) = run(t.path(), &join("obs", "obs-1", &["--dry-run"]));
    assert!(
        rc != 0
            && out.contains("GB-374")
            && out.contains("ops/goatbuilder/overlay/targets/obs.yaml")
            && out.contains("obs.yaml is a name this build of goatbuilder ships")
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
}

/// A platform family is held to the same rule as a type: an overlay adds a
/// family under a name of its own, and never takes one goatcore ships, whether
/// the tree has goatcore's file for it or not.
#[test]
fn an_overlay_never_takes_a_family_name_this_build_ships() {
    let t = checkout();
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let own = "ops/goatbuilder/families/small-computer.yaml";
    write(
        t.path(),
        own,
        &std::fs::read_to_string(root.join(own)).unwrap(),
    );
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n",
    );
    let host_class =
        std::fs::read_to_string(root.join("ops/goatbuilder/families/host-class.yaml")).unwrap();
    // A name this build ships, which the tree's own families leave out.
    write(
        t.path(),
        "ops/goatbuilder/overlay/families/host-class.yaml",
        &host_class,
    );
    let (rc, out) = run(
        t.path(),
        &["doctor", "--target", "core", "--site", "zagros"],
    );
    assert!(
        rc != 0
            && out.contains("GB-374")
            && out.contains("ops/goatbuilder/overlay/families/host-class.yaml")
            && out.contains("host-class.yaml is a name this build of goatbuilder ships"),
        "{rc} {out}"
    );
    // A name the tree's own families already have.
    std::fs::remove_file(
        t.path()
            .join("ops/goatbuilder/overlay/families/host-class.yaml"),
    )
    .unwrap();
    write(
        t.path(),
        "ops/goatbuilder/overlay/families/small-computer.yaml",
        &std::fs::read_to_string(root.join(own)).unwrap(),
    );
    let (rc, out) = run(
        t.path(),
        &["doctor", "--target", "core", "--site", "zagros"],
    );
    assert!(
        rc != 0
            && out.contains("GB-374")
            && out.contains("ops/goatbuilder/families/small-computer.yaml already has that name"),
        "{rc} {out}"
    );
}

/// A type that declares its own inventory, whose machines only it names: every
/// play from phase 5 on is given that inventory after the goatnet's base and
/// before the transport override, so the node is found by the type's group
/// and reached by the transport, as phase 13 reaches it.
#[test]
fn a_types_own_inventory_is_given_to_every_play_before_the_transport() {
    let t = checkout();
    with_acme(t.path());
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n",
    );
    write(
        t.path(),
        "ops/ansible/inventory/zagros-acme.ini",
        "[zagros_acme_hosts]\nacme-1\n",
    );
    let rel = "ops/goatbuilder/overlay/targets/acme.yaml";
    let text = std::fs::read_to_string(t.path().join(rel)).unwrap();
    assert!(text.contains("families: [rack]\n"), "{text}");
    write(
        t.path(),
        rel,
        &text.replace(
            "families: [rack]\n",
            "families: [rack]\ninventory: \"inventory/{site}-acme.ini\"\n",
        ),
    );
    let (rc, out) = run(t.path(), &join("acme", "acme-1", &["--dry-run"]));
    assert_eq!(rc, 0, "{out}");
    let want = "-i inventory/mgmt-hosts.ini -i inventory/zagros-acme.ini -i inventory/mgmt-hosts-mesh.ini ";
    let mut seen = Vec::new();
    for block in out.split("=== Phase ").skip(1) {
        let n: u32 = block
            .split(|c: char| !c.is_ascii_digit())
            .next()
            .unwrap_or("")
            .parse()
            .unwrap_or(0);
        if block.contains("ansible-preflight.sh") {
            assert!(
                block.contains(want),
                "phase {n} is not given the type's inventory before the transport's: {block}"
            );
            seen.push(n);
        }
    }
    // Phase 10's enrolment is refused for a class that declares no NetBird
    // groups of its own (GB-430), so it runs no play for this one.
    for n in [5, 6, 11, 13] {
        assert!(
            seen.contains(&n),
            "phase {n} runs no play here ({seen:?}): {out}"
        );
    }
    assert!(!seen.contains(&10) && out.contains("GB-430"), "{out}");
}

/// The obs type's input is a list: the stack's scrape targets. Unset, empty or
/// not a list, join-node refuses before any phase (GB-414), where before the
/// stack play refused it in phase 13, after the baseline and LUKS had changed
/// the machine. standup's obs leg does not ask before its run.
#[test]
fn an_obs_machine_without_scrape_targets_is_refused_before_any_phase() {
    let t = checkout();
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_obs_hosts]\nobs-1\n",
    );
    // goatcore ships no utility play; an assembled tree does.
    write(t.path(), "ops/ansible/utility-host-bootstrap.yml", "---\n");
    let gv = "ops/ansible/group_vars/zagros_obs_hosts/vars.yml";
    let plan = join("obs", "obs-1", &["--dry-run"]);
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2
            && out.contains("GB-414")
            && out.contains("obs-1, an obs machine, needs obs_scrape_targets: it is not set")
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
    // The role's default, an empty list, is not a value.
    write(t.path(), gv, "obs_scrape_targets: []\n");
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2
            && out.contains("group_vars/zagros_obs_hosts/vars.yml sets it to an empty list")
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
    // One string is not the list the play reads.
    write(t.path(), gv, "obs_scrape_targets: \"192.0.2.10:9100\"\n");
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2
            && out.contains("sets it to '192.0.2.10:9100', which is not a list")
            && !out.contains("=== Phase"),
        "{rc} {out}"
    );
    // A list with an entry is the value, counted in the declared row.
    write(t.path(), gv, "obs_scrape_targets:\n  - {name: core-a-node, addr: \"192.0.2.10:9100\", job: node_exporter}\n");
    let (rc, out) = run(t.path(), &plan);
    assert!(rc == 0 && out.contains("obs-1: obs_scrape_targets: 1 entry (ops/ansible/group_vars/zagros_obs_hosts/vars.yml)") && out.contains("obs-host-bootstrap.yml"), "{rc} {out}");
    // The machine's own host_vars win over its group's.
    write(
        t.path(),
        "ops/ansible/host_vars/obs-1.yml",
        "obs_scrape_targets: []\n",
    );
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 2 && out.contains("host_vars/obs-1.yml sets it to an empty list"),
        "{rc} {out}"
    );
    // A templated value is taken as set: the play reads it.
    write(
        t.path(),
        "ops/ansible/host_vars/obs-1.yml",
        "obs_scrape_targets: \"{{ site_scrape_targets }}\"\n",
    );
    let (rc, out) = run(t.path(), &plan);
    assert!(
        rc == 0 && out.contains("obs_scrape_targets: templated"),
        "{rc} {out}"
    );
    std::fs::remove_file(t.path().join("ops/ansible/host_vars/obs-1.yml")).unwrap();
    // doctor --target shows it as a row of its own.
    let (_, out) = run(
        t.path(),
        &["doctor", "--target", "obs", "--site", "zagros", "--all"],
    );
    assert!(
        out.contains("input obs-1 obs_scrape_targets") && out.contains("1 entry"),
        "{out}"
    );
    // standup's obs leg is not asked before its run: on an internet site the
    // core's mesh addresses the list names exist only from phase 10.
    write(t.path(), gv, "obs_scrape_targets: []\n");
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_hosts/vars.yml",
        "goatnet_founder: true\nhas_obs_host: true\n",
    );
    let (_, out) = run(
        t.path(),
        &[
            "standup",
            "zagros",
            "--site",
            "zagros",
            "--profile",
            "lan",
            "--dry-run",
        ],
    );
    assert!(!out.contains("GB-414"), "{out}");
}

/// An input's kind is one of the two the schema names: any other is refused
/// when the file is read, as an unknown field is.
#[test]
fn an_input_of_an_unknown_kind_is_refused() {
    let t = checkout();
    with_acme(t.path());
    let at = "ops/goatbuilder/overlay/targets/acme.yaml";
    let text = std::fs::read_to_string(t.path().join(at)).unwrap();
    for (kind, refused) in [("list", false), ("string", false), ("map", true)] {
        write(
            t.path(),
            at,
            &text.replace(
                "phases:\n",
                &format!(
                    "inputs:\n  - {{var: acme_targets, kind: {kind}, why: set it}}\nphases:\n"
                ),
            ),
        );
        let (rc, out) = run(t.path(), &join("acme", "acme-1", &["--dry-run"]));
        if refused {
            assert!(
                rc != 0 && out.contains("GB-374") && out.contains(at) && !out.contains("=== Phase"),
                "{kind}: {rc} {out}"
            );
        } else {
            assert!(
                rc == 2
                    && out.contains("GB-414")
                    && out.contains("needs acme_targets: it is not set"),
                "{kind}: {rc} {out}"
            );
        }
    }
}

#[test]
fn a_type_file_with_an_unknown_reach_is_refused() {
    let t = checkout();
    with_acme(t.path());
    let at = "ops/goatbuilder/overlay/targets/acme.yaml";
    let text = std::fs::read_to_string(t.path().join(at)).unwrap();
    write(t.path(), at, &format!("{text}reach: lan\n"));
    let (rc, out) = run(t.path(), &join("core", "node-x", &["--dry-run"]));
    assert!(
        rc != 0 && out.contains("GB-374") && out.contains(at) && out.contains("reach"),
        "{rc} {out}"
    );
    // The two it knows read.
    for reach in ["mesh", "declared"] {
        write(t.path(), at, &format!("{text}reach: {reach}\n"));
        let (rc, out) = run(t.path(), &join("core", "node-x", &["--dry-run"]));
        assert!(!out.contains("GB-374"), "{reach}: {rc} {out}");
    }
}

/// A network-jump site: the machine's group, its connector image, its own
/// inventory, which declares it at `line`'s address, and a NETWORK-JUMP group
/// in the site's taxonomy that no rule reaches (ADR 1280).
fn network_jump(root: &Path, line: &str) {
    write(
        root,
        "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml",
        &format!("herd_connector_image: \"{IMAGE}\"\n"),
    );
    write(
        root,
        "ops/ansible/group_vars/zagros_network_jump_hosts/pins.yml",
        SPIRE_PINS,
    );
    write(
        root,
        "ops/ansible/inventory/zagros-network-jump.ini",
        &format!("[zagros_network_jump_hosts]\n{line}\n"),
    );
    write(root, "ops/ansible/netbird_acl_taxonomy.yml", "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZAGROS\n    groups:\n    - suffix: INFRA\n    - suffix: NETWORK-JUMP\n");
    write(root, "ops/ansible/netbird_acl_matrix.yml", "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZAGROS\n    rules:\n    - {name: gear, sources: [NETWORK-JUMP], destinations: [INFRA], protocol: tcp, ports: ['443'], action: accept, bidirectional: false}\n");
}

/// The text of each phase block of a plan that holds `what`, by phase number.
fn phases_with(out: &str, what: &str) -> Vec<u32> {
    out.split("=== Phase ")
        .skip(1)
        .filter(|b| b.contains(what))
        .map(|b| {
            b.split(|c: char| !c.is_ascii_digit())
                .next()
                .unwrap_or("")
                .parse()
                .unwrap_or(0)
        })
        .collect()
}

/// ADR 1131 lets nothing reach the network-gear jump box over the mesh, so
/// join-node finishes it (phases 11 to 14) at the LAN or out-of-band address
/// its site declares for it in the type's inventory, not at the mesh address.
#[test]
fn a_network_jump_node_is_finished_at_its_declared_address() {
    let t = checkout();
    network_jump(t.path(), "nj-1 ansible_host=192.0.2.9");
    let (rc, out) = run(t.path(), &join("network-jump", "nj-1", &["--dry-run"]));
    assert_eq!(rc, 0, "{out}");
    assert!(
        !out.contains("refused before the node changes (GB-432)"),
        "{out}"
    );
    // Phases 11 and 13: the type's inventory after the transport's, so its line wins.
    let last = "-i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini -i inventory/zagros-network-jump.ini ";
    let after = phases_with(&out, last);
    assert!(
        after.contains(&11) && after.contains(&13),
        "{after:?}: {out}"
    );
    // Before enrolment the plays keep the order every type has.
    let before = phases_with(&out, "-i inventory/mgmt-hosts.ini -i inventory/zagros-network-jump.ini -i inventory/mgmt-hosts-mesh.ini ");
    assert!(
        before.contains(&5)
            && before.contains(&6)
            && !before.contains(&11)
            && !before.contains(&13),
        "{before:?}: {out}"
    );
    // Phase 12 holds the node to its declared address, not the mesh one; phase 14 reaches it there.
    let p12 = out.split("=== Phase 12").nth(1).unwrap_or("");
    assert!(
        p12.contains("--inventory inventory/zagros-network-jump.ini")
            && p12.contains("[ \\\"$d\\\" != \\\"$m\\\" ]"),
        "{p12}"
    );
    assert!(
        out.contains("ssh operator@192.0.2.9 'sudo systemctl unmask"),
        "{out}"
    );
    assert!(!phases_with(&out, "--inventory inventory/mgmt-hosts-mesh.ini --ssh-target --user operator --host nj-1) && [ -n").contains(&14), "{out}");
    // Left without --address, the run reaches it at the declared one from phase 1.
    let (rc, out) = run(
        t.path(),
        &[
            "join-node",
            "zagros",
            "--site",
            "zagros",
            "--node",
            "nj-1",
            "--class",
            "network-jump",
            "--dry-run",
        ],
    );
    assert!(
        rc == 0 && out.contains("join-node-reach.sh' ssh operator@192.0.2.9"),
        "{rc} {out}"
    );
    // and a run without --address is not refused for the want of one (it stops later, at the play goatstuff has).
    let (rc, out) = run(
        t.path(),
        &[
            "join-node",
            "zagros",
            "--site",
            "zagros",
            "--node",
            "nj-1",
            "--class",
            "network-jump",
        ],
    );
    assert!(
        rc != 0 && !out.contains("GB-242") && out.contains("GB-377"),
        "{rc} {out}"
    );
    // Phase 10 enrols it into NETWORK-JUMP alone (ADR 1280).
    let (_, out) = run(t.path(), &join("network-jump", "nj-1", &["--dry-run"]));
    let p10 = out.split("=== Phase 10").nth(1).unwrap_or("");
    assert!(
        p10.contains("mesh_enroll_group_names")
            && p10.contains("ZAGROS-NETWORK-JUMP")
            && !p10.contains("ZAGROS-INFRA")
            && !out.contains("mesh_enroll_groups_from_peer")
            && !out.contains("GB-430")
            && !out.contains("GB-431"),
        "{out}"
    );
    // A rule that lets a peer reach the group refuses the run at phase 1, before the node changes (GB-431).
    write(t.path(), "ops/ansible/netbird_acl_matrix.yml", "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZAGROS\n    rules:\n    - {name: adm, sources: [PLATFORM-ADMIN], destinations: [NETWORK-JUMP], protocol: tcp, ports: ['22'], action: accept, bidirectional: false}\n");
    let (_, out) = run(t.path(), &join("network-jump", "nj-1", &["--dry-run"]));
    // Phase 0 (the read-only goatnet check) comes first; the refusal is the first phase after it.
    let first = out
        .split("=== Phase ")
        .skip(1)
        .find(|b| !b.starts_with("0 "))
        .unwrap_or("");
    assert!(
        first.starts_with("1 [GATE]")
            && first.contains("GB-431")
            && first.contains("let a peer reach NETWORK-JUMP (adm)"),
        "{out}"
    );
    assert!(
        !out.split("=== Phase 10")
            .nth(1)
            .unwrap_or("")
            .contains("mesh_enroll_group_names"),
        "nothing minted: {out}"
    );
    // A break-glass node is still finished over the mesh.
    let (rc, out) = run(t.path(), &join("breakglass", "bg-1", &["--dry-run"]));
    assert!(rc == 0 && out.contains("--inventory inventory/mgmt-hosts-mesh.ini --ssh-target --user operator --host bg-1) && [ -n"), "{rc} {out}");
}

/// A first-bite node joins its account's FIRST-BITE group alone (ADR 1284),
/// where before it was refused at phase 10 (GB-430). The class is never
/// delegable and is the first-bite type's own: an overlay's type may not
/// declare it, and the first-bite type may declare no other. It is held to the
/// checks SIMPLE-BOUNDARY and TAP are: the site's taxonomy has the class, and a
/// one-way rule lets PLATFORM-ADMIN reach it on SSH; otherwise the run is
/// refused at its first phase, before the node changes, and nothing is minted.
#[test]
fn a_first_bite_node_joins_first_bite_alone() {
    let t = checkout();
    let taxonomy = |extra: &str| {
        write(t.path(), "ops/ansible/netbird_acl_taxonomy.yml", &format!("netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZAGROS\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n{extra}"))
    };
    let rule = |r: &str| {
        write(
            t.path(),
            "ops/ansible/netbird_acl_matrix.yml",
            &format!(
                "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZAGROS\n    rules:\n    - {r}\n"
            ),
        )
    };
    let first = |out: &str| {
        out.split("=== Phase ")
            .skip(1)
            .find(|b| !b.starts_with("0 "))
            .unwrap_or("")
            .to_string()
    };
    let minted = |out: &str| {
        out.split("=== Phase 10")
            .nth(1)
            .unwrap_or("")
            .contains("mesh_enroll_group_names")
    };
    let ssh = "{name: ssh, sources: [PLATFORM-ADMIN], destinations: [FIRST-BITE], protocol: tcp, ports: ['22'], action: accept, bidirectional: false}";

    // A site whose taxonomy has no FIRST-BITE class.
    taxonomy("");
    rule(ssh);
    let (_, out) = run(t.path(), &join("first-bite", "fb-1", &["--dry-run"]));
    let f = first(&out);
    assert!(
        f.starts_with("1 [GATE]")
            && f.contains("GB-431")
            && f.contains("the taxonomy of zagros has no FIRST-BITE group"),
        "{out}"
    );
    assert!(!out.contains("GB-430") && !minted(&out), "{out}");

    // The class, with only a rule from it to PLATFORM-ADMIN: not the admin reaching the node.
    taxonomy("    - suffix: FIRST-BITE\n");
    rule("{name: out, sources: [FIRST-BITE], destinations: [PLATFORM-ADMIN], protocol: all, action: accept, bidirectional: false}");
    let (_, out) = run(t.path(), &join("first-bite", "fb-1", &["--dry-run"]));
    let f = first(&out);
    assert!(
        f.starts_with("1 [GATE]")
            && f.contains("GB-431")
            && f.contains(
                "no rule of the rule intents of zagros declares PLATFORM-ADMIN reaching FIRST-BITE"
            )
            && !minted(&out),
        "{out}"
    );

    // A one-way SSH rule: phase 10 mints FIRST-BITE alone, never the founder peer's groups, never P2P.
    rule(ssh);
    let (rc, out) = run(t.path(), &join("first-bite", "fb-1", &["--dry-run"]));
    assert!(
        rc == 0 && !out.contains("GB-430") && !out.contains("GB-431"),
        "{rc} {out}"
    );
    let p10 = out.split("=== Phase 10").nth(1).unwrap_or("");
    // The plan is JSON, so the key's quotes are escaped in it.
    assert!(
        p10.contains(r#"-e '{\"mesh_enroll_group_names\":[\"ZAGROS-FIRST-BITE\"]}'"#),
        "{out}"
    );
    assert!(
        !out.contains("mesh_enroll_groups_from_peer") && !out.contains("P2P"),
        "{out}"
    );

    // An overlay's type never declares it: FIRST-BITE is a reserved tier (ADR 1275 2e).
    with_acme(t.path());
    write(
        t.path(),
        "ops/goatbuilder/overlay/targets/acme.yaml",
        "schema: goatbuilder-target/v1\ntype: acme\nfamilies: [rack]\nmesh_groups: [FIRST-BITE]\nphases:\n  - label: the acme appliance at {site}\n    plays:\n      - {play: acme-deploy.yml, args: \"-e target={group}\", from: overlay}\n",
    );
    let (_, out) = run(t.path(), &join("acme", "acme-1", &["--dry-run"]));
    assert!(out.contains("GB-431") && out.contains("FIRST-BITE is one of goatcore") && out.contains("reserved tiers (INFRA, BREAKGLASS, NETWORK-JUMP, FUSION, SIMPLE-BOUNDARY, TAP, FIRST-BITE, VENDOR-GATEWAY, SCAPEGOAT, PEERING-EDGE)") && !minted(&out), "{out}");

    // The first-bite type declares FIRST-BITE and nothing else: not the substrate tier.
    let own = std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/goatbuilder/targets/first-bite.yaml"),
    )
    .unwrap();
    assert!(own.contains("\nmesh_groups: [FIRST-BITE]\n"), "{own}");
    write(
        t.path(),
        "ops/goatbuilder/targets/first-bite.yaml",
        &own.replace("mesh_groups: [FIRST-BITE]", "mesh_groups: [INFRA]"),
    );
    let (_, out) = run(t.path(), &join("first-bite", "fb-1", &["--dry-run"]));
    assert!(
        out.contains("GB-431")
            && out.contains("INFRA is not a group a first-bite type may declare")
            && !minted(&out),
        "{out}"
    );
}

/// FIRST-BITE is the first-bite type's alone (ADR 1284 decision 3): another of
/// goatcore's own types that declares it is refused before the node changes
/// (GB-431), and nothing is minted, even where the site has the class and a
/// rule letting PLATFORM-ADMIN reach it.
#[test]
fn no_other_goatcore_type_declares_first_bite() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    for (class, node, from) in [
        ("network-tap", "tap-1", "[TAP]"),
        ("obs", "obs-1", "[INFRA]"),
    ] {
        let t = checkout();
        write(t.path(), "ops/ansible/inventory/mgmt-hosts.ini", "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_obs_hosts]\nobs-1\n[zagros_tap_hosts]\ntap-1\n");
        write(t.path(), "ops/ansible/netbird_acl_taxonomy.yml", "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZAGROS\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n    - suffix: FIRST-BITE\n");
        write(t.path(), "ops/ansible/netbird_acl_matrix.yml", "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZAGROS\n    rules:\n    - {name: ssh, sources: [PLATFORM-ADMIN], destinations: [FIRST-BITE], protocol: tcp, ports: ['22'], action: accept, bidirectional: false}\n");
        // Each type's own inputs, so the run reaches the group check.
        write(
            t.path(),
            "ops/ansible/host_vars/tap-1.yml",
            "tap:\n  mode: inline\n  ports: [eth1, eth2]\n  management: eth0\n",
        );
        write(t.path(), "ops/ansible/utility-host-bootstrap.yml", "---\n");
        write(t.path(), "ops/ansible/group_vars/zagros_obs_hosts/vars.yml", "obs_scrape_targets:\n  - {name: core-a-node, addr: \"192.0.2.10:9100\", job: node_exporter}\n");
        let rel = format!("ops/goatbuilder/targets/{class}.yaml");
        let own = std::fs::read_to_string(root.join(&rel)).unwrap();
        let line = format!("\nmesh_groups: {from}\n");
        assert!(own.contains(&line), "{class}: {own}");
        write(
            t.path(),
            &rel,
            &own.replace(&line, "\nmesh_groups: [FIRST-BITE]\n"),
        );
        let (_, out) = run(t.path(), &join(class, node, &["--dry-run"]));
        assert!(
            out.contains("GB-431")
                && out.contains(&format!(
                    "FIRST-BITE is not a group a {class} type may declare"
                )),
            "{class}: {out}"
        );
        assert!(
            !out.split("=== Phase 10")
                .nth(1)
                .unwrap_or("")
                .contains("mesh_enroll_group_names"),
            "{class}: nothing minted: {out}"
        );
    }
}

/// The public `zagros` taxonomy lists FIRST-BITE, and its rule intents give it
/// no rule (ADR 1284 decision 4): the class's reach is each deployment's own
/// intents, so a site that has not written them refuses the join (GB-431).
#[test]
fn the_public_zagros_taxonomy_lists_first_bite_with_no_rules() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let read = |f: &str, key: &str| -> serde_yaml::Value {
        let d: serde_yaml::Value = serde_yaml::from_str(
            &std::fs::read_to_string(root.join("ops/ansible").join(f)).unwrap(),
        )
        .unwrap();
        d[key]["zagros"].clone()
    };
    let groups = read("netbird_acl_taxonomy.yml", "netbird_acl_taxonomy")["groups"]
        .as_sequence()
        .cloned()
        .unwrap_or_default();
    assert_eq!(
        groups
            .iter()
            .filter(|g| g["suffix"].as_str() == Some("FIRST-BITE"))
            .count(),
        1,
        "zagros lists FIRST-BITE once"
    );
    let rules = read("netbird_acl_matrix.yml", "netbird_acl_matrix")["rules"]
        .as_sequence()
        .cloned()
        .unwrap_or_default();
    assert!(
        !rules.is_empty(),
        "the zagros matrix has its substrate rules"
    );
    for r in &rules {
        let named = ["sources", "destinations"]
            .iter()
            .flat_map(|k| r[*k].as_sequence().cloned().unwrap_or_default())
            .any(|g| {
                g.as_str()
                    .map(|s| s == "FIRST-BITE" || s.ends_with(":FIRST-BITE"))
                    .unwrap_or(false)
            });
        assert!(!named, "a zagros rule names FIRST-BITE: {r:?}");
    }
}

/// The public `zagros` taxonomy lists SCAPEGOAT, and its rule intents give it
/// no rule (ADR 1300 decision 4): the class's reach is each deployment's own
/// intents, so a site that has not written them refuses the join (GB-431).
#[test]
fn the_public_zagros_taxonomy_lists_scapegoat_with_no_rules() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let read = |f: &str, key: &str| -> serde_yaml::Value {
        let d: serde_yaml::Value = serde_yaml::from_str(
            &std::fs::read_to_string(root.join("ops/ansible").join(f)).unwrap(),
        )
        .unwrap();
        d[key]["zagros"].clone()
    };
    let groups = read("netbird_acl_taxonomy.yml", "netbird_acl_taxonomy")["groups"]
        .as_sequence()
        .cloned()
        .unwrap_or_default();
    assert_eq!(
        groups
            .iter()
            .filter(|g| g["suffix"].as_str() == Some("SCAPEGOAT"))
            .count(),
        1,
        "zagros lists SCAPEGOAT once"
    );
    let rules = read("netbird_acl_matrix.yml", "netbird_acl_matrix")["rules"]
        .as_sequence()
        .cloned()
        .unwrap_or_default();
    assert!(
        !rules.is_empty(),
        "the zagros matrix has its substrate rules"
    );
    for r in &rules {
        let named = ["sources", "destinations"]
            .iter()
            .flat_map(|k| r[*k].as_sequence().cloned().unwrap_or_default())
            .any(|g| {
                g.as_str()
                    .map(|s| s == "SCAPEGOAT" || s.ends_with(":SCAPEGOAT"))
                    .unwrap_or(false)
            });
        assert!(!named, "a zagros rule names SCAPEGOAT: {r:?}");
    }
}

/// Without a usable declared address, a run that reaches phase 11 is refused
/// at its first phase, before the node changes (GB-432); each case its own.
#[test]
fn a_network_jump_node_without_a_usable_declared_address_is_refused() {
    let refused = |root: &Path, args: &[&str], says: &str| {
        // The plan shows the refusal first; a run (which stops before phase 13's play) is refused by it.
        let mut plan = args.to_vec();
        plan.push("--dry-run");
        let (rc, out) = run(root, &plan);
        // At phase 1, beside GB-430's refusal, before any later phase.
        let blocks: Vec<&str> = out
            .split("=== Phase ")
            .skip(1)
            .filter(|b| !b.starts_with("0 "))
            .collect();
        let at = blocks
            .iter()
            .position(|b| b.contains("GB-432") && b.contains(says));
        assert!(
            rc == 0 && at.is_some_and(|i| blocks[..=i].iter().all(|b| b.starts_with("1 "))),
            "{says}: {rc} {out}"
        );
        let mut resume = args.to_vec();
        resume.extend(["--from", "11", "--to", "12"]);
        let (rc, out) = run(root, &resume);
        assert!(
            rc != 0
                && out.contains("GB-432")
                && out.contains(says)
                && !out.contains("wireguard-kmod.yml -e target"),
            "{says}: {rc} {out}"
        );
    };
    let t = checkout();
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml",
        &format!("herd_connector_image: \"{IMAGE}\"\n"),
    );
    write(
        t.path(),
        "ops/ansible/group_vars/zagros_network_jump_hosts/pins.yml",
        SPIRE_PINS,
    );
    let args = join("network-jump", "nj-1", &[]);
    // No inventory of the type's at all, then one that does not name the node, then one with no address.
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts.ini",
        "[zagros_hosts]\nmgmt-zagros-01-a\n[zagros_network_jump_hosts]\nnj-1\n",
    );
    refused(t.path(), &args, "ops/ansible/inventory/zagros-network-jump.ini declares none for nj-1 under [zagros_network_jump_hosts]");
    network_jump(t.path(), "nj-2 ansible_host=192.0.2.9");
    refused(t.path(), &args, "declares none for nj-1");
    network_jump(t.path(), "nj-1");
    refused(t.path(), &args, "declares none for nj-1");
    // Not an address.
    network_jump(t.path(), "nj-1 ansible_host=192.0.2.9;reboot");
    refused(t.path(), &args, "which is not an IP address or a host name");
    // --address names another.
    network_jump(t.path(), "nj-1 ansible_host=192.0.2.10");
    refused(t.path(), &args, "--address 192.0.2.9 is not the address ops/ansible/inventory/zagros-network-jump.ini declares for nj-1");
    // The node's own mesh address.
    network_jump(t.path(), "nj-1 ansible_host=100.127.0.9");
    write(
        t.path(),
        "ops/ansible/inventory/mgmt-hosts-mesh.ini",
        "[zagros_network_jump_hosts]\nnj-1 ansible_host=100.127.0.9\n",
    );
    let mesh: Vec<&str> = join("network-jump", "nj-1", &[])
        .into_iter()
        .map(|a| if a == "192.0.2.9" { "100.127.0.9" } else { a })
        .collect();
    refused(
        t.path(),
        &mesh,
        "the address the mesh inventory records for it",
    );
    // A run that stops before phase 11 needs none.
    let (_, out) = run(
        t.path(),
        &join(
            "network-jump",
            "nj-1",
            &["--from", "4", "--to", "4", "--dry-run"],
        ),
    );
    assert!(!out.contains("GB-432"), "{out}");
}
