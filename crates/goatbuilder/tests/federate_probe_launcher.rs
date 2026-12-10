//! Phase 14 in a bilateral session gives acceptance.sh our own probe launcher
//! (FED_PROBE_LAUNCHER_OURS) and the values it reads, derived from the
//! deployment, or refuses with GB-623 before acceptance.sh starts
//! (docs/design/federation-acceptance.md §2.4, §6.4; federate/probe_env.rs).
//! Through the real binary on the federate tests' stand-in world, whose
//! inventory names the edge at 192.0.2.10.

mod federate_world;

use federate_world::{exe, rows, says, world, write};

const IMAGE: &str =
    "ghcr.io/{{ ghcr_org }}/zenoh@sha256:0000000000000000000000000000000000000000000000000000000000000011";

/// Phases 1 to 13 done; then what phases 8 and 9 leave in the working
/// directory, our edge's rendered image, and an acceptance.sh that records the
/// probe values it was given.
fn at_phase_14(partner_core_cn: bool) -> federate_world::World {
    let w = world();
    std::fs::write(w.work.join("keys.txt"), "xaa=QUJD\nxab=QUJE\n").unwrap();
    write(
        &w.repo
            .join("ops/ansible/group_vars/hello-ally_edge/mounts.yml"),
        "goat_zenoh_edge_install_certs: true\n",
    );
    w.run(&["hello-ally"]);
    let (out, _) = w.run(&["hello-ally", "--from", "6", "--to", "13"]);
    assert!(out.status.success(), "{}", says(&out));
    let pki = w.work.join("pki");
    for f in ["peering-outward.pem", "peering-outward-key.pem"] {
        write(&pki.join(f), "x\n");
    }
    write(
        &w.work.join("applied/ops/ansible/group_vars/hello-ally_edge/federation-xab.yml"),
        "goat_peering_local_link_ip: \"169.254.10.0\"\ngoat_peering_remote_link_ip: \"169.254.10.1\"\n",
    );
    let record = w.root.path().join("ca/issued-leaves.jsonl");
    std::fs::create_dir_all(record.parent().unwrap()).unwrap();
    let mut vars = format!(
        "goat_zenoh_edge_image: \"{IMAGE}\"\ngoat_federation_probe_issued_record: {}\n",
        record.display()
    );
    if partner_core_cn {
        vars.push_str("goat_federation_partner_core_cn: core-xab\n");
    }
    write(
        &w.repo
            .join("ops/ansible/group_vars/hello-ally_edge/probe.yml"),
        &vars,
    );
    // The checkout's own group_vars/all.yml: its ghcr_org fills the edge
    // image's {{ ghcr_org }} for the edge play, and so for the probes.
    std::fs::copy(
        std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../ops/ansible/group_vars/all.yml"),
        w.repo.join("ops/ansible/group_vars/all.yml"),
    )
    .unwrap();
    write(
        &w.repo.join("ops/ansible/inventory/peering-edges.ini"),
        "[hello-ally_edge]\nedge-1 ansible_host=192.0.2.10 ansible_user=ubuntu\n\n[hello-ally_core]\ncore-1 ansible_host=192.0.2.11\n",
    );
    exe(
        &w.repo.join("ops/federation/standup/acceptance.sh"),
        &format!(
            "#!/bin/sh\necho acceptance >> '{l}'\nenv | grep -E '^FED_(PROBE|PL)_' | sort >> '{l}'\n",
            l = w.log.display()
        ),
    );
    w.clear_log();
    w
}

fn phase_14(
    w: &federate_world::World,
    env: &[(&str, &str)],
) -> (std::process::Output, serde_json::Value) {
    let mut c = w.command(&["hello-ally", "--from", "14", "--to", "14"]);
    c.env("FED_CORE_CN", "core-xaa");
    for (k, v) in env {
        c.env(k, v);
    }
    let out = c.output().unwrap();
    let v = serde_json::from_slice(&out.stdout).unwrap_or(serde_json::Value::Null);
    (out, v)
}

#[test]
fn in_a_session_phase_14_starts_with_our_own_probe_launcher_and_its_values() {
    let w = at_phase_14(true);
    let (out, _) = phase_14(&w, &[("FED_ACCEPTANCE_SESSION", "/srv/session.json")]);
    let log = w.log();
    assert!(
        log.contains("acceptance\n"),
        "acceptance.sh did not run: {}\n{log}",
        says(&out)
    );
    let launcher = w.repo.join("ops/federation/standup/probe-identities.sh");
    for line in [
        format!("FED_PROBE_LAUNCHER_OURS={}", launcher.display()),
        format!("FED_PROBE_AGREEMENT={}/agreement.json", w.work.display()),
        format!("FED_PROBE_PKI={}/pki", w.work.display()),
        format!("FED_PROBE_FAR_CA={}/theirs-ca.pem", w.work.display()),
        "FED_PROBE_PARTNER_CORE_CN=core-xab".to_string(),
        "FED_PL_SSH=ubuntu@192.0.2.10".to_string(),
        "FED_PL_REST_IP=192.0.2.10".to_string(),
        "FED_PL_FAR_IP=169.254.10.1".to_string(),
        "FED_PL_PORT=8600".to_string(),
        // The image the edge play pulls (group_vars/all.yml's ghcr_org), not
        // tutorial 3's repo.image_namespace, ghcr.io/example-org.
        format!(
            "FED_PL_IMAGE={}",
            IMAGE.replace("{{ ghcr_org }}", "usareur-af")
        ),
    ] {
        assert!(
            log.lines().any(|l| l == line),
            "{line} not given to acceptance.sh:\n{log}"
        );
    }
}

#[test]
fn in_a_session_a_value_nothing_gives_refuses_phase_14_before_acceptance_starts() {
    let w = at_phase_14(false);
    let (out, v) = phase_14(&w, &[("FED_ACCEPTANCE_SESSION", "/srv/session.json")]);
    assert!(!out.status.success(), "{}", says(&out));
    let failed = rows(&v, "failed");
    assert_eq!(failed.len(), 1, "{}", says(&out));
    assert!(failed[0].starts_with("GB-623: "), "{}", failed[0]);
    assert!(failed[0].contains("FED_PROBE_PARTNER_CORE_CN: group_vars/hello-ally_edge: goat_federation_partner_core_cn"), "{}", failed[0]);
    assert!(
        !w.log().contains("acceptance"),
        "acceptance.sh ran: {}",
        w.log()
    );
}

#[test]
fn a_launcher_the_operator_gives_and_a_run_outside_a_session_are_left_as_they_are() {
    let w = at_phase_14(false);
    let (out, _) = phase_14(
        &w,
        &[
            ("FED_ACCEPTANCE_SESSION", "/srv/session.json"),
            ("FED_PROBE_LAUNCHER", "/srv/drill-launcher"),
        ],
    );
    assert!(w.log().contains("acceptance\n"), "{}", says(&out));
    assert!(
        w.log().contains("FED_PROBE_LAUNCHER=/srv/drill-launcher\n"),
        "{}",
        w.log()
    );
    assert!(
        !w.log().contains("FED_PROBE_LAUNCHER_OURS"),
        "a drill's launcher and ours are refused together: {}",
        w.log()
    );
    w.clear_log();
    let (out, _) = phase_14(&w, &[]);
    assert!(w.log().contains("acceptance\n"), "{}", says(&out));
    assert!(
        !w.log().contains("FED_PROBE_") && !w.log().contains("FED_PL_"),
        "outside a session nothing is added: {}",
        w.log()
    );
}
