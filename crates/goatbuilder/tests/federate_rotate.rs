//! `goatbuilder federate rotate <partner> <key>`, through the real binary
//! against a stand-in repository (federate_world).

mod federate_world;

use federate_world::{exe, says, world};

fn text(out: &std::process::Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    )
}

/// `rotate <partner> leaves` runs phases 8 to 14 with phase 8 replacing every
/// leaf: the leaf helper gets --rotate, and nothing before phase 8 runs.
#[test]
fn rotating_the_leaves_starts_at_phase_8_and_asks_the_helper_to_rotate() {
    let w = world();
    let log = w.root.path().join("mint.log");
    exe(
        &w.repo.join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!("#!/bin/sh\necho \"mint $*\" >> '{}'\n", log.display()),
    );
    let (out, _) = w.run(&["rotate", "hello-ally", "leaves", "--dry-run"]);
    assert!(out.status.success(), "{}", says(&out));
    let (out, _) = w.run(&["rotate", "hello-ally", "leaves"]);
    let mint = std::fs::read_to_string(&log).unwrap_or_default();
    assert!(mint.contains("--rotate"), "{mint}\n{}", says(&out));
    assert!(
        !w.log().contains("federate init"),
        "a phase before 8 ran: {}",
        w.log()
    );
}

/// A key this build does not rotate, or `signing` without its new seed, is
/// refused before anything runs, and the refusal says why.
#[test]
fn a_key_this_build_does_not_rotate_is_refused_before_anything_runs() {
    let w = world();
    for (key, code, why) in [
        ("signing", "GB-496", "nothing changed"),
        ("everything", "GB-189", "takes one of"),
    ] {
        let (out, _) = w.run(&["rotate", "hello-ally", key]);
        assert_eq!(out.status.code(), Some(1), "{key}: {}", says(&out));
        let t = text(&out);
        assert!(t.contains(code) && t.contains(why), "{key}: {t}");
        assert!(w.log().is_empty(), "{key}: something ran: {}", w.log());
        assert!(
            !w.work.join("state.json").exists(),
            "{key}: a run was journaled"
        );
    }
}

/// `rotate <partner> signing --new-seed <file> --dry-run` runs nothing and
/// changes no file: the seed keeps its bytes, and no copy aside, temporary
/// file or rotation record is left.
#[test]
fn a_dry_run_signing_rotation_changes_no_file() {
    let w = world();
    let dir = w.root.path();
    let seed = dir.join("signing.key");
    let old = std::fs::read(&seed).unwrap();
    let new = dir.join("new.seed");
    std::fs::write(&new, format!("{}\n", federate_world::seed_hex("xab"))).unwrap();
    let files = || {
        // The seed's own folder: the seed and anything named after it.
        let mut v: Vec<_> = std::fs::read_dir(dir)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .filter(|n| n.starts_with("signing.key"))
            .collect();
        v.sort();
        v
    };
    let before = files();
    let (out, _) = w.run(&[
        "rotate",
        "hello-ally",
        "signing",
        "--new-seed",
        new.to_str().unwrap(),
        "--dry-run",
    ]);
    let t = text(&out);
    assert_eq!(std::fs::read(&seed).unwrap(), old, "the seed changed: {t}");
    assert_eq!(files(), before, "{t}");
    assert!(!w.work.join("rotation.json").exists(), "{t}");
    assert!(w.log().is_empty(), "something ran: {}", w.log());
}

/// `rotate <partner> ca` runs in stages (ADR 1242). With no stage word it
/// prints where the rotation stands and changes nothing; an unknown word is
/// GB-282; a stage whose precondition fails is GB-318. Nothing runs, and no
/// run is journaled.
#[test]
fn our_ca_rotation_prints_its_state_and_refuses_an_unknown_or_unready_stage() {
    let w = world();
    let (out, _) = w.run(&["rotate", "hello-ally", "ca"]);
    let t = text(&out);
    assert!(out.status.success(), "{t}");
    assert!(t.contains("no rotation of our CA is under way"), "{t}");
    for (args, code, why) in [
        (
            vec!["rotate", "hello-ally", "ca", "annouce"],
            "GB-282",
            "names no stage of the CA rotation",
        ),
        (
            vec!["rotate", "hello-ally", "ca", "announce"],
            "GB-318",
            "--next-ca",
        ),
        (
            vec!["rotate", "hello-ally", "ca", "switch"],
            "GB-319",
            "CA rotation record",
        ),
        (
            vec!["rotate", "hello-ally", "leaves", "announce"],
            "GB-189",
            "takes no stage word",
        ),
    ] {
        let (out, _) = w.run(&args);
        let t = text(&out);
        assert!(!out.status.success(), "{args:?}: {t}");
        assert!(t.contains(code) && t.contains(why), "{args:?}: {t}");
        assert!(w.log().is_empty(), "{args:?}: something ran: {}", w.log());
    }
    assert!(!w.work.join("state.json").exists(), "a run was journaled");
}

/// `rotate <partner> carrier` on a peering no forwarder relays is refused
/// before anything runs: its edge has no carrier, so a run would report a
/// rotation that changed no key. It is a configuration precondition, so
/// GB-317 with exit 1, not GB-189 (a stage asked the wrong way). The id is not kept. Phase 2 passing the id
/// to its plays, for a relayed peering, is held by `rotation::tests`.
#[test]
fn rotating_the_carrier_of_a_peering_with_no_forwarder_is_refused_before_anything_runs() {
    let w = world();
    let (out, _) = w.run(&["rotate", "hello-ally", "carrier"]);
    assert_eq!(out.status.code(), Some(1), "{}", says(&out));
    let t = text(&out);
    assert!(t.contains("GB-317") && t.contains("no forwarder"), "{t}");
    assert!(!t.contains("GB-189"), "{t}");
    assert!(w.log().is_empty(), "something ran: {}", w.log());
    assert!(
        !w.work.join(".rotation-carrier").exists(),
        "a rotation id was kept for a carrier that does not exist: {t}"
    );
    assert!(!w.work.join("state.json").exists(), "a run was journaled");
}

/// A hand-run deployment declares its forwarder in the edge group's own
/// switch, `peering_wg_via_forwarder: true` (what makes goat-peering-wg build
/// the carrier), with the forwarder's entry, and the edge's carrier public key
/// in it, in hand-written group_vars. A rotation would make the edge's new key
/// in phase 2 and could not change the forwarder's entry, so the carrier would
/// stay down. It stops before anything runs (GB-312), naming the value the
/// forwarder holds, the play that applies it, and the way to rotate: declare
/// the forwarder in goatbuilder.yaml. No id is kept and nothing is journaled.
#[test]
fn a_hand_declared_forwarder_stops_the_carrier_rotation_before_anything_runs() {
    let w = world();
    federate_world::write(
        &w.repo
            .join("ops/ansible/group_vars/hello-ally_edge/forwarder.yml"),
        "peering_wg_via_forwarder: true\npeering_wg_forwarder_endpoint: 192.0.2.20:51900\n",
    );
    let (out, _) = w.run(&["rotate", "hello-ally", "carrier"]);
    assert_eq!(
        out.status.code(),
        Some(1),
        "a configuration precondition: {}",
        says(&out)
    );
    let t = text(&out);
    assert!(t.contains("GB-312"), "{t}");
    assert!(!t.contains("no forwarder"), "{t}");
    for name in [
        "peering_forwarder_peerings[name=hello-ally].edge_carrier_public_key",
        "peering-forwarder.yml",
        "forwarder:",
        "goatbuilder federate allocate",
    ] {
        assert!(t.contains(name), "{name}: {t}");
    }
    // In that order: the value, then the play.
    assert!(
        t.find("edge_carrier_public_key").unwrap() < t.find("peering-forwarder.yml").unwrap(),
        "{t}"
    );
    assert!(w.log().is_empty(), "something ran: {}", w.log());
    assert!(
        !w.work.join(".rotation-carrier").exists(),
        "a rotation id was kept: {t}"
    );
    assert!(!w.work.join("state.json").exists(), "a run was journaled");
}

/// The same peering with its forwarder declared in goatbuilder.yaml instead,
/// adopted as it runs: its values pinned, the hand-written lines that allocate
/// now owns removed, and `goatbuilder federate allocate` run.
fn declare_the_forwarder_in_goatbuilder_yaml(w: &federate_world::World) {
    let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let text_before = std::fs::read_to_string(&cfg).unwrap();
    let declared = text_before.replacen(
        "    edge_class: edge\n",
        &format!(
            "    edge_class: edge\n    forwarder:\n      endpoint: 192.0.2.20\n    values:\n      wg_interface: wg-fed1\n      wg_listen_port: 51821\n      edge_listen_port: 7448\n      republisher_metrics_port: 9464\n      cert_dir: {}\n",
            w.work.join("pki").display()
        ),
        1,
    );
    assert_ne!(declared, text_before, "the fixture's peering entry moved");
    federate_world::write(&cfg, &declared);
    let gv = w
        .repo
        .join("ops/ansible/group_vars/hello-ally_edge/peering.yml");
    let kept: String = std::fs::read_to_string(&gv)
        .unwrap()
        .lines()
        .filter(|l| {
            ![
                "peering_wg_interface:",
                "peering_wg_listen_port:",
                "goat_zenoh_edge_listen_port:",
            ]
            .iter()
            .any(|k| l.starts_with(k))
        })
        .map(|l| format!("{l}\n"))
        .collect();
    federate_world::write(&gv, &kept);
    federate_world::write(
        &w.repo
            .join("ops/ansible/group_vars/hello-ally_core/peering.yml"),
        "",
    );
    let (a, _) = w.run(&["allocate", "hello-ally"]);
    assert!(a.status.success(), "allocate: {}", says(&a));
}

#[test]
fn a_forwarder_declared_in_goatbuilder_yaml_is_a_carrier_to_rotate() {
    let w = world();
    declare_the_forwarder_in_goatbuilder_yaml(&w);
    rotate_the_carrier_through_both_plays(&w);
}

/// A forwarder declared in goatbuilder.yaml, with a hand switch
/// (`peering_wg_via_forwarder: true`) put back in the edge group's vars after
/// allocate: the declaration wins, so goatbuilder applies the forwarder and
/// the rotation is neither stopped for a hand-declared forwarder (GB-312) nor
/// refused for having none.
#[test]
fn a_forwarder_in_goatbuilder_yaml_wins_over_a_leftover_hand_switch() {
    let w = world();
    declare_the_forwarder_in_goatbuilder_yaml(&w);
    federate_world::write(
        &w.repo
            .join("ops/ansible/group_vars/hello-ally_edge/forwarder.yml"),
        "peering_wg_via_forwarder: true\n",
    );
    rotate_the_carrier_through_both_plays(&w);
}

/// A carrier rotation of a forwarder goatbuilder applies: the run passes,
/// phase 2 runs the edge's play and the forwarder's, and its command hands
/// both one rotation id, for this peering; the id is dropped once phase 2
/// passes. The stand-in plays copy no key, so the forwarder's carrier public
/// key that phase 2 waits for is put where the copy would leave it.
fn rotate_the_carrier_through_both_plays(w: &federate_world::World) {
    federate_world::write(
        &w.work.join("pki/forwarder-carrier.pub"),
        "stand-in-forwarder-carrier-public-key\n",
    );
    let (out, v) = w.run(&["rotate", "hello-ally", "carrier"]);
    let t = text(&out);
    assert!(!t.contains("GB-312") && !t.contains("no forwarder"), "{t}");
    assert_eq!(out.status.code(), Some(0), "{}\n{}", says(&out), w.log());
    let log = w.log();
    for play in [
        "play peering-prepare.yml",
        "play peering-carrier-keys.yml",
        "play peering-forwarder.yml",
    ] {
        assert!(log.lines().any(|l| l == play), "{play} did not run:\n{log}");
    }
    let phase_2 = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "cmd")
        .filter_map(|c| c["detail"].as_str())
        .find(|d| d.contains("peering-prepare.yml"))
        .unwrap_or_else(|| panic!("no phase 2 command: {}", says(&out)));
    let parts: Vec<&str> = phase_2.split(") && (").collect();
    let edge = parts
        .iter()
        .find(|p| p.contains(" peering-prepare.yml"))
        .unwrap();
    let fwd = parts
        .iter()
        .find(|p| p.contains(" peering-forwarder.yml"))
        .unwrap_or_else(|| panic!("phase 2 runs no forwarder play: {phase_2}"));
    let id = |p: &str| {
        p.split("-e peering_wg_carrier_rotation='")
            .nth(1)
            .and_then(|r| r.split('\'').next())
            .map(String::from)
    };
    let edge_id = id(edge).unwrap_or_else(|| panic!("the edge's play has no rotation id: {edge}"));
    assert!(edge_id.starts_with("carrier-"), "{edge_id}");
    assert_eq!(
        id(fwd).as_deref(),
        Some(edge_id.as_str()),
        "one id for both plays: {fwd}"
    );
    for p in [edge, fwd] {
        assert!(p.contains(&format!("-e peering_forwarder_carrier_rotation='{edge_id}' -e peering_forwarder_carrier_rotation_name='hello-ally'")), "{p}");
    }
    assert!(
        !w.work.join(".rotation-carrier").exists(),
        "the id is kept after phase 2 passed"
    );
}

/// The switch set false in the edge group's vars is no forwarder: still refused.
#[test]
fn an_edge_group_that_switches_the_forwarder_off_is_still_refused() {
    let w = world();
    federate_world::write(
        &w.repo
            .join("ops/ansible/group_vars/hello-ally_edge/forwarder.yml"),
        "peering_wg_via_forwarder: false\n",
    );
    let (out, _) = w.run(&["rotate", "hello-ally", "carrier"]);
    assert_eq!(out.status.code(), Some(1), "{}", says(&out));
    let t = text(&out);
    assert!(t.contains("GB-317") && t.contains("no forwarder"), "{t}");
    assert!(w.log().is_empty(), "something ran: {}", w.log());
}

/// The check reads the edge group the run deploys to: `--edge-group`, else
/// `<partner>_edge`, never a goatbuilder.yaml `values.edge_group` pin that the
/// run itself does not read. With such a pin and no allocation record, the
/// switch in the pinned group alone is no carrier the run would touch
/// (refused), and the switch in `<partner>_edge` alone is (not refused).
#[test]
fn the_forwarder_switch_is_read_from_the_group_the_run_deploys_to() {
    let pinned = |switch_group: &str| {
        let w = world();
        let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
        let text_before = std::fs::read_to_string(&cfg).unwrap();
        let declared = text_before.replacen(
            "    edge_class: edge\n",
            "    edge_class: edge\n    values:\n      edge_group: ally_pinned_edge\n",
            1,
        );
        assert_ne!(declared, text_before, "the fixture's peering entry moved");
        federate_world::write(&cfg, &declared);
        federate_world::write(
            &w.repo.join(format!(
                "ops/ansible/group_vars/{switch_group}/forwarder.yml"
            )),
            "peering_wg_via_forwarder: true\n",
        );
        let (out, _) = w.run(&["rotate", "hello-ally", "carrier"]);
        (text(&out), w.log(), out.status.code())
    };
    let (t, log, rc) = pinned("ally_pinned_edge");
    assert_eq!(rc, Some(1), "{t}");
    assert!(t.contains("GB-317") && t.contains("no forwarder"), "{t}");
    assert!(log.is_empty(), "something ran: {log}");
    let (t, _, _) = pinned("hello-ally_edge");
    assert!(!t.contains("no forwarder"), "{t}");
}

/// Phase 6 keeps a copy of the package the agreement was composed from,
/// `<work>/ours.composed.json`, beside `agreement.json`: phase 3 rewrites
/// ours.canonical.json on every run, so a later phase 3 cross-checks a
/// re-declared MTU against the offer the applied agreement holds, read from
/// that copy.
#[test]
fn phase_6_keeps_the_package_the_agreement_was_composed_from() {
    let w = world();
    std::fs::write(w.work.join("keys.txt"), "xaa=QUJD\nxab=QUJE\n").unwrap();
    w.run(&["hello-ally"]);
    assert!(
        !w.work.join("ours.composed.json").exists(),
        "a copy before phase 6"
    );
    let (out, _) = w.run(&["hello-ally", "--from", "6", "--to", "6"]);
    assert!(out.status.success(), "{}", says(&out));
    let composed = std::fs::read(w.work.join("ours.composed.json"))
        .expect("phase 6 wrote no ours.composed.json");
    assert_eq!(
        composed,
        std::fs::read(w.work.join("ours.canonical.json")).unwrap()
    );
}

/// Phase 6 that cannot keep the copy (here a folder stands where the copy
/// goes) fails with GB-184, the working folder that cannot be written, and
/// exit 1; `explain` reads the row's words as GB-184.
#[test]
fn phase_6_that_cannot_keep_the_copy_is_gb_184() {
    let w = world();
    std::fs::write(w.work.join("keys.txt"), "xaa=QUJD\nxab=QUJE\n").unwrap();
    w.run(&["hello-ally"]);
    federate_world::write(&w.work.join("ours.composed.json/in-the-way"), "");
    let (out, _) = w.run(&["hello-ally", "--from", "6", "--to", "6"]);
    assert_eq!(out.status.code(), Some(1), "{}", says(&out));
    let t = text(&out);
    let row = t
        .lines()
        .find(|l| l.contains("could not keep") && l.contains("ours.composed.json"))
        .unwrap_or_else(|| panic!("no row names the copy: {t}"));
    assert!(row.contains("(GB-184)"), "{row}");
    let detail = row
        .trim()
        .trim_start_matches("\"detail\": \"")
        .trim_end_matches(['"', ',']);
    let hits = goat_errors::interpret(detail).hits;
    assert!(
        hits.first().is_some_and(|h| h.code == "GB-184"),
        "explain does not read it as GB-184: {detail}"
    );
}

/// `rotate <partner> transport` runs from phase 2 with the rotation's id on
/// phase 2's plays, and writes the record phase 3 measures into our new
/// package (ADR 1229 lets the partner's phase 5 take it). Nothing before
/// phase 2 runs, and once phase 2 has passed the id is no longer kept.
#[test]
fn rotating_the_transport_key_starts_at_phase_2_and_records_the_rotation_for_phase_3() {
    let w = world();
    let plays = w.root.path().join("plays.log");
    exe(
        &w.repo.join("ops/scripts/ansible-preflight.sh"),
        &format!(
            "#!/bin/sh\necho \"play $*\" >> '{}'\nexit 0\n",
            plays.display()
        ),
    );
    let (out, _) = w.run(&["rotate", "hello-ally", "transport"]);
    let t = text(&out);
    assert!(!t.contains("GB-189"), "transport was refused: {t}");
    let played = std::fs::read_to_string(&plays).unwrap_or_default();
    let first = played.lines().next().unwrap_or_default();
    assert!(
        first.contains("peering_wg_transport_rotation=transport-"),
        "phase 2's first play has no rotation id: {played}\n{t}"
    );
    assert!(!w.log().contains("preflight "), "phase 1 ran: {}", w.log());
    let record = std::fs::read_to_string(w.work.join("rotation.json")).unwrap_or_default();
    assert!(
        record.contains("\"key\":\"transport\""),
        "no record for phase 3: {record}\n{t}"
    );
    assert!(
        !w.work.join(".rotation-transport").exists(),
        "the id is kept after phase 2 passed: {t}"
    );
}

/// The rotating side's phase 5 after `rotate <partner> transport` (ADR 1229): a
/// world where both confirmations were journaled through the command.
fn confirmed_world() -> federate_world::World {
    use federate_world::{public_b64, sha256_hex};
    let w = world();
    let fp = sha256_hex(b"fake-ca-der");
    let key = public_b64("xab");
    let (out, _) = w.run(&[
        "hello-ally",
        "--partner-key",
        &key,
        "--partner-ca-fingerprint",
        &fp,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let digest = sha256_hex(&std::fs::read(w.work.join("agreement.json")).unwrap());
    let (out, _) = w.run(&["hello-ally", "--resume", "--agreement-digest", &digest]);
    assert!(out.status.success(), "{}", says(&out));
    w
}

/// Change the journal: `edit` gets the confirmations array.
fn edit_journal(w: &federate_world::World, edit: impl FnOnce(&mut Vec<serde_json::Value>)) {
    let path = w.work.join("state.json");
    let mut st = w.state();
    edit(st["confirmations"].as_array_mut().unwrap());
    std::fs::write(&path, serde_json::to_vec_pretty(&st).unwrap()).unwrap();
}

fn set_keys_value(w: &federate_world::World, key: &str, value: &str) {
    edit_journal(w, |cs| {
        let c = cs
            .iter_mut()
            .find(|c| c["kind"] == "keys")
            .expect("a keys confirmation");
        c["values"][key] = serde_json::Value::String(value.into());
    });
}

/// Runs the rotation and requires it to stop at phase 5: phase 5 ran, phase 6
/// did not, and phase 5 did not carry on.
fn assert_stops_at_phase_5(w: &federate_world::World) {
    use federate_world::phases_run;
    let (out, v) = w.run(&["rotate", "hello-ally", "transport"]);
    let ran = phases_run(&v);
    assert!(
        ran.contains(&5) && !ran.contains(&6),
        "{ran:?}: {}",
        says(&out)
    );
    let st = w.state();
    assert!(
        !st["phases"]["5"]["detail"]
            .as_str()
            .unwrap_or("")
            .contains("unchanged"),
        "{}",
        st["phases"]["5"]
    );
}

/// (a) Our own verifying key changed since the keys were confirmed: stops.
#[test]
fn rotating_side_phase_5_stops_a_when_our_verifying_key_changed() {
    let w = confirmed_world();
    set_keys_value(&w, "our_key", &federate_world::public_b64("xab"));
    assert_stops_at_phase_5(&w);
}

/// (b) Our CA fingerprint changed: stops.
#[test]
fn rotating_side_phase_5_stops_b_when_our_ca_fingerprint_changed() {
    let w = confirmed_world();
    set_keys_value(
        &w,
        "our_ca_fingerprint",
        &format!("sha256:{}", "cd".repeat(32)),
    );
    assert_stops_at_phase_5(&w);
}

/// (c) The partner's key, or their CA fingerprint, changed: stops (each).
#[test]
fn rotating_side_phase_5_stops_c_when_the_partners_key_or_fingerprint_changed() {
    let w = confirmed_world();
    set_keys_value(&w, "partner_key", &federate_world::public_b64("xaa"));
    assert_stops_at_phase_5(&w);
    let w = confirmed_world();
    set_keys_value(
        &w,
        "partner_ca_fingerprint",
        &format!("sha256:{}", "ef".repeat(32)),
    );
    assert_stops_at_phase_5(&w);
}

/// (d) The agreement on disk is not the one whose digest was confirmed: stops
/// at phase 5, before compose.
#[test]
fn rotating_side_phase_5_stops_d_when_the_agreement_digest_differs_from_the_confirmed_one() {
    let w = confirmed_world();
    edit_journal(&w, |cs| {
        let c = cs
            .iter_mut()
            .find(|c| c["kind"] == "agreement")
            .expect("an agreement confirmation");
        c["bound_to"] = serde_json::Value::String(format!("sha256:{}", "12".repeat(32)));
    });
    assert_stops_at_phase_5(&w);
}

/// (e) No keys confirmation journaled (the keys bound by hand): stops.
#[test]
fn rotating_side_phase_5_stops_e_when_no_keys_confirmation_is_journaled() {
    let w = confirmed_world();
    edit_journal(&w, |cs| cs.retain(|c| c["kind"] != "keys"));
    assert_stops_at_phase_5(&w);
}

/// (f) A pure transport rotation: phase 5 carries on, saying why, and phase 6
/// does not ask the agreement digest again.
#[test]
fn rotating_side_phase_5_continues_f_for_a_pure_transport_rotation() {
    use federate_world::phases_run;
    let w = confirmed_world();
    let (out, v) = w.run(&["rotate", "hello-ally", "transport"]);
    let t = text(&out);
    let ran = phases_run(&v);
    assert!(ran.starts_with(&[2, 3, 4, 5, 6]), "{ran:?}: {t}");
    let st = w.state();
    assert_eq!(
        st["phases"]["5"]["outcome"], "passed",
        "{}",
        st["phases"]["5"]
    );
    assert!(
        st["phases"]["5"]["detail"]
            .as_str()
            .unwrap_or("")
            .contains("unchanged"),
        "{}",
        st["phases"]["5"]
    );
    assert_eq!(
        st["phases"]["6"]["outcome"], "passed",
        "{}",
        st["phases"]["6"]
    );
    assert!(!t.contains("waiting for the agreement digest"), "{t}");
    // No directory step here (the hand exchange): nobody has sent our new
    // package, so the row says to send it now.
    assert!(
        t.contains("send our new package") && t.contains("ours.canonical.json"),
        "{t}"
    );
}

/// (g) A new package of the partner's is waiting (theirs.incoming.json): the
/// rotation does not skip phase 5, which asks about it.
#[test]
fn rotating_side_phase_5_stops_g_when_a_partner_package_is_waiting() {
    let w = confirmed_world();
    let fp = federate_world::sha256_hex(b"fake-ca-der");
    std::fs::write(
        w.work.join("theirs.incoming.json"),
        federate_world::resigned_with_transport(
            "xab",
            &fp,
            Some("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="),
        ),
    )
    .unwrap();
    assert_stops_at_phase_5(&w);
}

// ---------------------------------------------------------------- K6: the IPsec leaf
// docs/design/federation-key-rotation.md §8. goat-peering-edge does the edge's
// checks, set-aside, switch and roll-back; the command picks the run, passes the
// rotation to phase 11's play, and keeps the rotation's record until phase 11 passed.

const READBACK: &str = "sha256:5f1c0e4b8d6a2f90a1b3c5d7e9f00112233445566778899aabbccddeeff00112";

/// A world whose agreement chose ipsec-fips, with phase 11's play recorded.
fn ipsec_world(kind: &str) -> (federate_world::World, std::path::PathBuf) {
    let w = world();
    std::fs::create_dir_all(&w.work).unwrap();
    std::fs::write(
        w.work.join("agreement.json"),
        format!(r#"{{"spec":"federation-agreement/v1","transport":{{"kind":"{kind}"}}}}"#),
    )
    .unwrap();
    let plays = w.root.path().join("plays.log");
    exe(
        &w.repo.join("ops/scripts/ansible-preflight.sh"),
        &format!(
            "#!/bin/sh\necho \"play $*\" >> '{}'\nexit 0\n",
            plays.display()
        ),
    );
    (w, plays)
}

fn edge_play(plays: &std::path::Path) -> String {
    std::fs::read_to_string(plays)
        .unwrap_or_default()
        .lines()
        .find(|l| l.contains("peering-edge.yml"))
        .unwrap_or_default()
        .to_string()
}

/// `ipsec-leaf` runs phases 11 to 14 and passes the rotation to peering-edge.yml;
/// nothing before phase 11 runs, and the record is gone once phase 11 passed.
#[test]
fn rotating_the_ipsec_leaf_runs_from_phase_11_and_passes_the_rotation_to_the_edge() {
    let (w, plays) = ipsec_world("ipsec-fips");
    let (out, _) = w.run(&["rotate", "hello-ally", "ipsec-leaf"]);
    let t = text(&out);
    let edge = edge_play(&plays);
    assert!(
        edge.contains("peering_edge_rotation=ipsec-")
            && edge.contains("peering_edge_rotation_kind=leaf"),
        "phase 11 has no rotation: {edge}\n{t}"
    );
    assert!(
        !edge.contains("peering_edge_rotation_ca_readback"),
        "{edge}"
    );
    assert!(
        !w.log().contains("federate init"),
        "a phase before 11 ran: {}",
        w.log()
    );
    assert!(
        !std::fs::read_to_string(&plays)
            .unwrap_or_default()
            .contains("peering-prepare.yml"),
        "phase 2 ran"
    );
    assert!(
        !w.work.join(".rotation-ipsec").exists(),
        "the record is kept after phase 11 passed: {t}"
    );
}

/// `ipsec-ca` needs the partner's read-back of our new CA, well formed, before anything runs.
#[test]
fn rotating_the_ipsec_ca_needs_the_partners_read_back_before_anything_runs() {
    for extra in [
        vec![],
        vec!["--partner-holds-ipsec-ca", "not-a-fingerprint"],
    ] {
        let (w, plays) = ipsec_world("ipsec-fips");
        let mut a = vec!["rotate", "hello-ally", "ipsec-ca"];
        a.extend(extra.iter().copied());
        let (out, _) = w.run(&a);
        assert!(!out.status.success(), "{extra:?}: {}", says(&out));
        let t = text(&out);
        assert!(
            t.contains("GB-303") && t.contains("--partner-holds-ipsec-ca"),
            "{extra:?}: {t}"
        );
        assert!(!plays.exists(), "{extra:?}: a play ran");
        assert!(
            !w.work.join(".rotation-ipsec").exists(),
            "{extra:?}: a record was written"
        );
    }
    let (w, plays) = ipsec_world("ipsec-fips");
    let (out, _) = w.run(&[
        "rotate",
        "hello-ally",
        "ipsec-ca",
        "--partner-holds-ipsec-ca",
        READBACK,
    ]);
    let edge = edge_play(&plays);
    assert!(
        edge.contains("peering_edge_rotation_kind=ca")
            && edge.contains(&format!("peering_edge_rotation_ca_readback={READBACK}")),
        "{edge}\n{}",
        text(&out)
    );
}

/// The read-back belongs to `ipsec-ca`; on any other key it is refused.
#[test]
fn the_read_back_is_refused_on_any_other_key() {
    let (w, plays) = ipsec_world("ipsec-fips");
    let (out, _) = w.run(&[
        "rotate",
        "hello-ally",
        "ipsec-leaf",
        "--partner-holds-ipsec-ca",
        READBACK,
    ]);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(text(&out).contains("GB-189"), "{}", text(&out));
    assert!(!plays.exists(), "a play ran");
}

/// A WireGuard peering has no IPsec leaf: refused, naming the transport, before anything runs.
#[test]
fn an_ipsec_rotation_on_a_wireguard_peering_is_refused() {
    let (w, plays) = ipsec_world("wireguard");
    let (out, _) = w.run(&["rotate", "hello-ally", "ipsec-leaf"]);
    assert!(!out.status.success(), "{}", says(&out));
    let t = text(&out);
    assert!(
        t.contains("GB-189") && t.contains("ipsec-fips") && t.contains("wireguard"),
        "{t}"
    );
    assert!(!plays.exists(), "a play ran");
}

/// A rotation under way is resumed with the same id; one of another kind, or with
/// another read-back, is refused (GB-298) and nothing runs.
#[test]
fn a_rotation_under_way_resumes_with_its_id_and_another_kind_is_refused() {
    let (w, plays) = ipsec_world("ipsec-fips");
    std::fs::write(
        w.work.join(".rotation-ipsec"),
        "{\"kind\":\"leaf\",\"id\":\"ipsec-kept-1\"}\n",
    )
    .unwrap();
    let (out, _) = w.run(&[
        "rotate",
        "hello-ally",
        "ipsec-ca",
        "--partner-holds-ipsec-ca",
        READBACK,
    ]);
    assert!(!out.status.success(), "{}", says(&out));
    let t = text(&out);
    assert!(t.contains("GB-298") && t.contains("ipsec-kept-1"), "{t}");
    assert!(!plays.exists(), "a play ran");
    let (out, _) = w.run(&["rotate", "hello-ally", "ipsec-leaf"]);
    assert!(
        edge_play(&plays).contains("peering_edge_rotation=ipsec-kept-1"),
        "{}",
        text(&out)
    );
}

/// `--retire <id>` passes the retire step for a rotation this side saw switch
/// and pass phase 14 (its ledger), and needs no read-back.
#[test]
fn retiring_passes_the_rotation_id_and_the_retire_step() {
    let (w, plays) = ipsec_world("ipsec-fips");
    std::fs::write(
        w.work.join("ipsec-rotations.json"),
        "{\"rotations\":[{\"id\":\"ipsec-20261114T200000Z\",\"kind\":\"ca\",\"started\":\"2026-11-14T20:00:00Z\",\"switched\":\"2026-11-14T20:05:00Z\",\"accepted\":\"2026-11-14T20:20:00Z\"}]}\n",
    )
    .unwrap();
    let (out, _) = w.run(&[
        "rotate",
        "hello-ally",
        "ipsec-ca",
        "--retire",
        "ipsec-20261114T200000Z",
    ]);
    let edge = edge_play(&plays);
    assert!(
        edge.contains("peering_edge_rotation=ipsec-20261114T200000Z")
            && edge.contains("peering_edge_rotation_retire=true"),
        "{edge}\n{}",
        text(&out)
    );
}

/// A retire of an id this side never saw pass phase 14 is refused before anything runs.
#[test]
fn retiring_an_unknown_rotation_is_refused_before_anything_runs() {
    let (w, plays) = ipsec_world("ipsec-fips");
    let (out, _) = w.run(&[
        "rotate",
        "hello-ally",
        "ipsec-leaf",
        "--retire",
        "ipsec-typo",
    ]);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(text(&out).contains("GB-309"), "{}", text(&out));
    assert!(!plays.exists(), "a play ran");
}

/// A run that leaves phase 11 out rotates nothing and records nothing.
#[test]
fn a_rotation_from_after_phase_11_records_nothing() {
    let (w, _plays) = ipsec_world("ipsec-fips");
    let _ = w.run(&["rotate", "hello-ally", "ipsec-leaf", "--from", "13"]);
    assert!(!w.work.join(".rotation-ipsec").exists());
    assert!(!w.work.join("ipsec-rotations.json").exists());
}

// --- `rotate <partner> ca announce` (ADR 1242, design §2.2) ---------------------

/// A CA certificate and its key, both PEM.
fn ca_pair(cn: &str) -> (String, String) {
    let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
    p.distinguished_name.push(rcgen::DnType::CommonName, cn);
    p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    (p.self_signed(&key).unwrap().pem(), key.serialize_pem())
}

fn der_of(pem: &str) -> Vec<u8> {
    use base64::Engine;
    let b64: String = pem.lines().filter(|l| !l.starts_with("-----")).collect();
    base64::engine::general_purpose::STANDARD
        .decode(b64)
        .unwrap()
}

/// Every file under `root` holding a private key, with its bytes.
fn key_files(root: &std::path::Path) -> std::collections::BTreeMap<std::path::PathBuf, Vec<u8>> {
    let mut out = std::collections::BTreeMap::new();
    let mut dirs = vec![root.to_path_buf()];
    while let Some(d) = dirs.pop() {
        for e in std::fs::read_dir(&d).into_iter().flatten().flatten() {
            let p = e.path();
            let Ok(m) = std::fs::symlink_metadata(&p) else {
                continue;
            };
            if m.is_dir() {
                dirs.push(p);
            } else if m.is_file() {
                let b = std::fs::read(&p).unwrap_or_default();
                if b.windows(11).any(|w| w == b"PRIVATE KEY") {
                    out.insert(p, b);
                }
            }
        }
    }
    out
}

/// The world with hello-ally on package v2, its CA rotation record kept
/// beside a CA state folder outside the working folder, and our next CA's
/// certificate and key where the operator keeps them.
struct Announce {
    w: federate_world::World,
    record: std::path::PathBuf,
    state: std::path::PathBuf,
    next: std::path::PathBuf,
    next_fp: String,
    next_key: String,
}

fn announce_world() -> Announce {
    let w = world();
    let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let text = std::fs::read_to_string(&cfg).unwrap();
    let text = text.replacen(
        "  - with: hello-ally\n",
        "  - with: hello-ally\n    package: v2\n",
        1,
    );
    std::fs::write(&cfg, text).unwrap();
    let state = w.root.path().join("state/alpha-ca");
    let record = state.join("hello-ally-ca-rotation.json");
    let keep = w.root.path().join("operator");
    std::fs::create_dir_all(&keep).unwrap();
    let (cert, key) = ca_pair("our next CA");
    let next = keep.join("next-ca.pem");
    std::fs::write(&next, &cert).unwrap();
    std::fs::write(keep.join("next-ca-key.pem"), &key).unwrap();
    let next_fp = federate_world::sha256_hex(&der_of(&cert));
    // The agreement in force, whose term --next-ca must outlive.
    std::fs::write(
        w.work.join("agreement.json"),
        format!(
            r#"{{"spec":"federation-agreement/v1","expires":"2099-12-31","parties":[{{"sovereign_id":"xaa","ca_fingerprint":"{}"}},{{"sovereign_id":"xab","ca_fingerprint":"{}"}}]}}"#,
            federate_world::sha256_hex(b"our-ca-der"),
            federate_world::sha256_hex(b"fake-ca-der")
        ),
    )
    .unwrap();
    // The declaration phase 3 offers our package from: a 30-day term.
    let ctx = w.profile.join("contexts/default");
    std::fs::create_dir_all(&ctx).unwrap();
    std::fs::write(
        ctx.join("federation.toml"),
        "sovereign_id = \"xaa\"\nterm_days = 30\ncut_contact = \"ops@example.org\"\n",
    )
    .unwrap();
    Announce {
        w,
        record,
        state,
        next,
        next_fp,
        next_key: key,
    }
}

impl Announce {
    fn run(&self, extra: &[&str]) -> std::process::Output {
        self.w
            .command_with(&[], extra)
            .env("FED_CA_ROTATION_RECORD", &self.record)
            .output()
            .unwrap()
    }
}

/// announce writes the record first (stage announced, our next CA, the digest
/// of the exact file given), keeps a copy of the next CA's certificate beside
/// it (0600), records the rotation in `<work>/rotation.json` so phase 3
/// measures a new package, and runs from phase 3, whose `init` announces our
/// next CA. No CA key is written: no file under the working folder or
/// the record's folder holds the next CA's key, and no new file there holds
/// any private key.
#[test]
fn announcing_our_next_ca_records_it_first_and_phase_3_announces_it_with_no_key_written() {
    let a = announce_world();
    let before: Vec<_> = key_files(&a.w.work).into_keys().collect();
    let next = a.next.display().to_string();
    let out = a.run(&["rotate", "hello-ally", "ca", "announce", "--next-ca", &next]);
    let t = text(&out);
    assert!(
        !t.contains("GB-318") && !t.contains("GB-189") && !t.contains("GB-319"),
        "{t}"
    );
    let r: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).expect("the record")).unwrap();
    assert_eq!(r["stage"], "announced", "{r}");
    assert_eq!(r["next"], a.next_fp.as_str(), "{r}");
    assert_eq!(
        r["next_cert_sha256"],
        federate_world::sha256_hex(&std::fs::read(&a.next).unwrap()).as_str(),
        "{r}"
    );
    assert!(
        r["id"].as_str().unwrap_or_default().starts_with("ca-"),
        "{r}"
    );
    assert!(!r["since"].as_str().unwrap_or_default().is_empty(), "{r}");
    use std::os::unix::fs::PermissionsExt;
    let copy = a.record.with_extension("next-ca.pem");
    assert_eq!(
        std::fs::read(&copy).unwrap(),
        std::fs::read(&a.next).unwrap()
    );
    assert_eq!(
        std::fs::metadata(&copy).unwrap().permissions().mode() & 0o777,
        0o600
    );
    let rot = std::fs::read_to_string(a.w.work.join("rotation.json")).expect("rotation.json");
    assert!(rot.contains("\"key\":\"ca\""), "{rot}");
    let log = a.w.log();
    assert!(
        log.contains(&format!("--next-ca-fingerprint {}", a.next_fp)),
        "phase 3 did not announce: {log}\n{t}"
    );
    assert!(!log.contains("preflight "), "a phase before 3 ran: {log}");
    // The CA key stays where the operator keeps it.
    for root in [&a.w.work, &a.state] {
        let after = key_files(root);
        for (p, b) in &after {
            assert_ne!(
                b,
                a.next_key.as_bytes(),
                "the next CA's key is at {}",
                p.display()
            );
        }
        if root == &a.w.work {
            let now: Vec<_> = after.into_keys().collect();
            assert_eq!(
                now, before,
                "a new file under the working folder holds a private key"
            );
        } else {
            assert!(
                after.is_empty(),
                "the record's folder holds a private key: {after:?}"
            );
        }
    }
}

/// The same announce again resumes it: the record keeps its id. Another next
/// CA while it is under way is refused (GB-318), and nothing changes.
#[test]
fn announcing_again_resumes_the_same_rotation_and_refuses_another_next_ca() {
    let a = announce_world();
    let next = a.next.display().to_string();
    a.run(&["rotate", "hello-ally", "ca", "announce", "--next-ca", &next]);
    let first = std::fs::read(&a.record).unwrap();
    let id = serde_json::from_slice::<serde_json::Value>(&first).unwrap()["id"].clone();
    let out = a.run(&["rotate", "hello-ally", "ca", "announce", "--next-ca", &next]);
    let t = text(&out);
    assert!(!t.contains("GB-318"), "the same announce is a resume: {t}");
    let again: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(again["id"], id, "the resumed stage keeps its id");
    let (other, _) = ca_pair("another CA");
    let other_p = a.w.root.path().join("operator/other-ca.pem");
    std::fs::write(&other_p, other).unwrap();
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "announce",
        "--next-ca",
        &other_p.display().to_string(),
    ]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("under way"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
}

/// A later plain run of the peering keeps announcing: phase 3 takes our next
/// CA from the record, and phase 8 its certificate (FED_NEXT_CA_CERT).
#[test]
fn a_plain_run_after_announce_keeps_our_next_ca_from_the_record() {
    let a = announce_world();
    let next = a.next.display().to_string();
    a.run(&["rotate", "hello-ally", "ca", "announce", "--next-ca", &next]);
    a.w.clear_log();
    let out = a.run(&["hello-ally", "--from", "3", "--to", "3"]);
    let t = text(&out);
    assert!(
        a.w.log()
            .contains(&format!("--next-ca-fingerprint {}", a.next_fp)),
        "{}\n{t}",
        a.w.log()
    );
}

// --- `rotate <partner> ca switch` (ADR 1242, design §2.2) -----------------------

/// The announce world after its announce run, with what switch waits for in
/// place: the agreement both sides confirmed naming our next CA, and phase 14
/// passed after the record was announced.
fn announced_world() -> Announce {
    let a = announce_world();
    let next = a.next.display().to_string();
    a.run(&["rotate", "hello-ally", "ca", "announce", "--next-ca", &next]);
    let ours = federate_world::resigned("xaa", &federate_world::sha256_hex(b"our-ca-der"));
    std::fs::write(a.w.work.join("ours.canonical.json"), ours).unwrap();
    std::fs::write(
        a.w.work.join("agreement.json"),
        format!(
            r#"{{"spec":"federation-agreement/v2","parties":[{{"sovereign_id":"xaa","ca_fingerprint":"{}","ca_fingerprint_next":"{}"}},{{"sovereign_id":"xab","ca_fingerprint":"{}"}}]}}"#,
            federate_world::sha256_hex(b"our-ca-der"),
            a.next_fp,
            federate_world::sha256_hex(b"fake-ca-der")
        ),
    )
    .unwrap();
    // Phase 14 passed after the announce: the record's `since` is earlier.
    let mut r: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    r["since"] = "2000-01-01T00:00:00Z".into();
    std::fs::write(&a.record, serde_json::to_vec_pretty(&r).unwrap()).unwrap();
    let path = a.w.work.join("state.json");
    let mut st: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&path).unwrap_or_else(|_| b"{}".to_vec()))
            .unwrap_or_default();
    if st.get("schema").is_none() {
        st = serde_json::json!({"schema": "goatbuilder.federate.state/v1", "peering": "hello-ally", "updated": "2026-01-01T00:00:00Z", "runs": [], "phases": {}, "confirmations": []});
    }
    st["phases"]["14"] = serde_json::json!({"outcome": "passed", "inputs": "", "outputs": "", "at": "2026-01-01T00:00:00Z", "run": "r0", "attempts": 1, "detail": ""});
    std::fs::write(&path, serde_json::to_vec_pretty(&st).unwrap()).unwrap();
    a.w.clear_log();
    a
}

/// switch writes the record first (stage switched, a new id and time), then
/// runs phases 8 to 14 with phase 8 re-issuing our leaves under our next CA:
/// the leaf helper gets --rotate and FED_CA_SIGNING=next. Nothing before
/// phase 8 runs, and no CA key is written under the working folder or the
/// record's folder.
#[test]
fn switching_records_first_and_reissues_our_leaves_under_the_next_ca() {
    let a = announced_world();
    let log = a.w.root.path().join("mint.log");
    exe(
        &a.w.repo
            .join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!(
            "#!/bin/sh\necho \"mint signing=$FED_CA_SIGNING next=$FED_NEXT_CA_CERT $*\" >> '{}'\n",
            log.display()
        ),
    );
    let before: Vec<_> = key_files(&a.w.work).into_keys().collect();
    let id_before = serde_json::from_slice::<serde_json::Value>(&std::fs::read(&a.record).unwrap())
        .unwrap()["id"]
        .clone();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch"]);
    let t = text(&out);
    assert!(
        !t.contains("GB-318") && !t.contains("GB-189") && !t.contains("GB-319"),
        "{t}"
    );
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(r["stage"], "switched", "{r}");
    assert_eq!(r["next"], a.next_fp.as_str(), "{r}");
    assert_ne!(r["id"], id_before, "switch is a stage of its own");
    assert_ne!(r["since"], "2000-01-01T00:00:00Z", "{r}");
    let mint = std::fs::read_to_string(&log).unwrap_or_default();
    assert!(
        mint.contains("--rotate") && mint.contains("signing=next"),
        "{mint}\n{t}"
    );
    assert!(
        mint.contains("next-ca.pem"),
        "phase 8 reads the next CA's certificate: {mint}"
    );
    assert!(
        !a.w.log().contains("federate init"),
        "a phase before 8 ran: {}",
        a.w.log()
    );
    for (p, b) in key_files(&a.w.work)
        .iter()
        .chain(key_files(&a.state).iter())
    {
        assert_ne!(
            b,
            a.next_key.as_bytes(),
            "the next CA's key is at {}",
            p.display()
        );
    }
    assert_eq!(key_files(&a.w.work).into_keys().collect::<Vec<_>>(), before);
    assert!(key_files(&a.state).is_empty());
}

/// Before the agreement names our next CA, switch is refused and nothing
/// changes.
#[test]
fn switching_before_the_agreement_names_our_next_ca_changes_nothing() {
    let a = announced_world();
    std::fs::write(a.w.work.join("agreement.json"), r#"{"spec":"federation-agreement/v2","parties":[{"sovereign_id":"xaa","ca_fingerprint":"x"},{"sovereign_id":"xab","ca_fingerprint":"y"}]}"#).unwrap();
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("agreement"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
    assert!(a.w.log().is_empty(), "something ran: {}", a.w.log());
}

// --- `rotate <partner> ca switch --back` --------------------------------------------

/// The announced world switched, with phase 8's kept old pairs in place (the
/// helper keeps them at <work>/pki/.switch-previous until phase 14 passes;
/// the world's mint is a stand-in, so they are laid down here).
fn switched_world() -> Announce {
    let a = announced_world();
    exe(
        &a.w.repo
            .join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!(
            "#!/bin/sh\necho \"mint signing=$FED_CA_SIGNING $*\" >> '{}'\n",
            a.w.root.path().join("mint.log").display()
        ),
    );
    a.run(&["rotate", "hello-ally", "ca", "switch"]);
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(r["stage"], "switched", "{r}");
    a.w.clear_log();
    a
}

fn lay_pairs(a: &Announce) -> std::path::PathBuf {
    use std::os::unix::fs::PermissionsExt;
    let pki = a.w.work.join("pki");
    let kept = pki.join(".switch-previous");
    std::fs::create_dir_all(&kept).unwrap();
    std::fs::set_permissions(&kept, std::fs::Permissions::from_mode(0o700)).unwrap();
    for (f, old, new) in [
        ("peering-outward.pem", "OLD CERT", "NEW CERT"),
        ("peering-outward-key.pem", "OLD KEY", "NEW KEY"),
    ] {
        std::fs::write(kept.join(f), old).unwrap();
        std::fs::set_permissions(kept.join(f), std::fs::Permissions::from_mode(0o600)).unwrap();
        std::fs::write(pki.join(f), new).unwrap();
    }
    kept
}

/// --back restores the kept old pairs by rename, records switched-back, and
/// runs phases 8 to 14 with our leaves validated under the CURRENT CA again
/// (no FED_CA_SIGNING). No CA key is left anywhere.
#[test]
fn switching_back_restores_the_old_pairs_by_rename_and_validates_under_the_current_ca() {
    use std::os::unix::fs::MetadataExt;
    let a = switched_world();
    let kept = lay_pairs(&a);
    let inode = std::fs::metadata(kept.join("peering-outward-key.pem"))
        .unwrap()
        .ino();
    let log = a.w.root.path().join("mint.log");
    let _ = std::fs::remove_file(&log);
    let out = a.run(&["rotate", "hello-ally", "ca", "switch", "--back"]);
    let t = text(&out);
    assert!(
        !t.contains("GB-318") && !t.contains("GB-189") && !t.contains("GB-319"),
        "{t}"
    );
    let pki = a.w.work.join("pki");
    assert_eq!(
        std::fs::read_to_string(pki.join("peering-outward.pem")).unwrap(),
        "OLD CERT"
    );
    assert_eq!(
        std::fs::read_to_string(pki.join("peering-outward-key.pem")).unwrap(),
        "OLD KEY"
    );
    assert_eq!(
        std::fs::metadata(pki.join("peering-outward-key.pem"))
            .unwrap()
            .ino(),
        inode,
        "restored by rename"
    );
    assert!(!kept.exists(), "the kept pairs are gone once restored");
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(r["stage"], "switched-back", "{r}");
    let mint = std::fs::read_to_string(&log).unwrap_or_default();
    assert!(
        mint.contains("mint signing= ") && !mint.contains("--rotate"),
        "phase 8 validates under the current CA: {mint}\n{t}"
    );
    for (p, b) in key_files(&a.w.work)
        .iter()
        .chain(key_files(&a.state).iter())
    {
        assert_ne!(
            b,
            a.next_key.as_bytes(),
            "the next CA's key is at {}",
            p.display()
        );
    }
    assert!(key_files(&a.state).is_empty());
}

/// --back without kept pairs, or before a switch, is refused and changes
/// nothing.
#[test]
fn switching_back_without_kept_pairs_or_before_a_switch_is_refused() {
    let a = switched_world();
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch", "--back"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains(".switch-previous"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
    let a = announced_world();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch", "--back"]);
    let t = text(&out);
    assert!(!out.status.success() && t.contains("GB-318"), "{t}");
}

// --- `rotate <partner> ca retire`: profile-driven (ADR 1242) ---------------------

/// A goat profile context whose root bundle holds `ca_cert` (named `cn`, its
/// key `ca_key`) and whose certificate that CA signed: the profile derives
/// `ca_cert` as our CA.
fn profile_deriving(a: &Announce, cn: &str, ca_cert: &str, ca_key: &str) {
    // The issuer as rcgen signs with it: the same name and key as `ca_cert`.
    let key = rcgen::KeyPair::from_pem(ca_key).unwrap();
    let mut ip = rcgen::CertificateParams::new(vec![]).unwrap();
    ip.distinguished_name.push(rcgen::DnType::CommonName, cn);
    ip.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    let issuer = rcgen::Issuer::from_params(&ip, &key);
    let leaf_key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let mut p = rcgen::CertificateParams::new(vec!["operator.xaa.example.org".into()]).unwrap();
    p.distinguished_name
        .push(rcgen::DnType::CommonName, "operator");
    let leaf = p.signed_by(&leaf_key, &issuer).unwrap().pem();
    let ctx = a.w.profile.join("contexts/default");
    std::fs::create_dir_all(&ctx).unwrap();
    std::fs::write(ctx.join("ca-roots.pem"), ca_cert).unwrap();
    std::fs::write(ctx.join("mtls.cert.pem"), leaf).unwrap();
}

/// After a switch, retire is refused (GB-318) while the goat profile derives
/// no CA, or another CA than our next one, and nothing changes; once the
/// profile derives our next CA, that precondition holds and retire goes on to
/// the leaves our hosts present.
#[test]
fn retiring_waits_until_the_goat_profile_derives_our_next_ca() {
    let a = switched_world();
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("profile"),
        "{t}"
    );
    let (other, other_key) = ca_pair("our current CA");
    profile_deriving(&a, "our current CA", &other, &other_key);
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    let other_fp = federate_world::sha256_hex(&der_of(&other));
    assert!(
        !out.status.success()
            && t.contains("GB-318")
            && t.contains(&other_fp)
            && t.contains(&a.next_fp),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
    assert!(a.w.log().is_empty(), "something ran: {}", a.w.log());
    let next_cert = std::fs::read_to_string(&a.next).unwrap();
    profile_deriving(&a, "our next CA", &next_cert, &a.next_key);
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    assert!(
        !t.contains("profile derives"),
        "the profile's precondition holds: {t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
}

/// A leaf signed by the CA named `cn` with key `ca_key`, PEM.
fn leaf_signed_by(cn: &str, ca_key: &str) -> String {
    let key = rcgen::KeyPair::from_pem(ca_key).unwrap();
    let mut ip = rcgen::CertificateParams::new(vec![]).unwrap();
    ip.distinguished_name.push(rcgen::DnType::CommonName, cn);
    ip.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    let issuer = rcgen::Issuer::from_params(&ip, &key);
    let leaf_key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let mut p = rcgen::CertificateParams::new(vec!["fed.xaa.xab.01".into()]).unwrap();
    p.distinguished_name
        .push(rcgen::DnType::CommonName, "fed.xaa.xab.01");
    p.signed_by(&leaf_key, &issuer).unwrap().pem()
}

/// The switched world with the profile deriving our next CA, phase 14 passed
/// since the switch, and a stand-in read-back play that writes our three
/// leaves, each signed by our next CA, its container started after the leaf
/// was written and no restart pending, into the folder goatbuilder names with
/// fed_readback_dir; `inward` marks the edge's inward leaf: (its host file
/// differs, its read fails).
fn retire_world(inward: (bool, bool)) -> Announce {
    retire_world_with(inward, &|_, _| {})
}

/// retire_world, with each read-back row passed through `edit` (its `which`,
/// the row).
fn retire_world_with(
    inward: (bool, bool),
    edit: &dyn Fn(&str, &mut serde_json::Value),
) -> Announce {
    let a = switched_world();
    set_phase(&a, 14, "passed", "2999-01-01T00:00:00Z");
    let next_cert = std::fs::read_to_string(&a.next).unwrap();
    profile_deriving(&a, "our next CA", &next_cert, &a.next_key);
    readback_stand_in(&a, inward, edit);
    a
}

/// The stand-in read-back play of retire_world_with, laid into `a`'s repo:
/// our three leaves, each signed by our next CA, with `inward` and `edit` as
/// there. Clears the log.
fn readback_stand_in(
    a: &Announce,
    inward: (bool, bool),
    edit: &dyn Fn(&str, &mut serde_json::Value),
) {
    use base64::Engine;
    let leaf = leaf_signed_by("our next CA", &a.next_key);
    let fixture = a.w.root.path().join("readback-fixture");
    std::fs::create_dir_all(&fixture).unwrap();
    let digest = federate_world::sha256_hex(leaf.as_bytes())
        .trim_start_matches("sha256:")
        .to_string();
    let json: Vec<serde_json::Value> = ["edge outward", "edge inward", "core republisher"]
        .iter()
        .map(|which| {
            let (differs, fails) = if *which == "edge inward" { inward } else { (false, false) };
            let mut row = serde_json::json!({
                "which": which, "host": "edge-1", "container": "goat-zenoh-edge-xab", "path": "/etc/x.pem",
                "read_rc": if fails { 1 } else { 0 },
                "read_error": if fails { "Error response from daemon: No such container: goat-zenoh-edge-xab" } else { "" },
                "inside_sha256": if fails { String::new() } else { digest.clone() },
                "inside_b64": if fails { String::new() } else { base64::engine::general_purpose::STANDARD.encode(leaf.as_bytes()) },
                "host_sha256": if differs { "0".repeat(64) } else { digest.clone() },
                // The leaf written at 2001-09-09T01:46:40Z, the container started after it.
                "host_mtime": 1_000_000_000.25,
                "started_at": "2026-01-01T00:00:00.123456789Z",
                "started_error": "",
                "restart_pending": false,
            });
            edit(which, &mut row);
            row
        })
        .collect();
    std::fs::write(
        fixture.join("edge-edge-1.json"),
        serde_json::to_vec(&json).unwrap(),
    )
    .unwrap();
    let log = a.w.root.path().join("log");
    exe(
        &a.w.repo.join("ops/scripts/ansible-preflight.sh"),
        &format!(
            "#!/bin/sh\nfor a; do last=$a; case $a in fed_readback_dir=*) dir=${{a#fed_readback_dir=}};; esac; done\necho \"play $last\" >> '{}'\nif [ \"$last\" = peering-leaf-readback.yml ]; then cp '{}'/*.json \"$dir\"/; fi\nexit 0\n",
            log.display(),
            fixture.display()
        ),
    );
    a.w.clear_log();
}

/// retire reads our leaves back from the running containers with the
/// read-back play, after the record and profile preconditions hold. Every leaf
/// issued by our next CA, equal to the host's file: the read-back refuses
/// nothing. A failed read, or a leaf whose bytes differ from the host's file,
/// is refused (GB-318), naming it, and nothing else runs.
#[test]
fn retiring_reads_our_leaves_back_from_the_running_containers() {
    let a = retire_world((false, false));
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    assert!(
        a.w.log().contains("play peering-leaf-readback.yml"),
        "{}\n{t}",
        a.w.log()
    );
    assert!(
        !t.contains("GB-318"),
        "every leaf is issued by our next CA: {t}"
    );
    for (bad, want) in [
        ((true, false), "differs from the host"),
        ((false, true), "No such container"),
    ] {
        let a = retire_world(bad);
        let before = std::fs::read(&a.record).unwrap();
        let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
        let t = text(&out);
        assert!(
            !out.status.success()
                && t.contains("GB-318")
                && t.contains(want)
                && t.contains("edge inward"),
            "{t}"
        );
        assert_eq!(std::fs::read(&a.record).unwrap(), before);
        assert_eq!(
            a.w.log().trim(),
            "play peering-leaf-readback.yml",
            "only the read-back ran: {}",
            a.w.log()
        );
    }
}

/// The retire run: once the read-back shows every leaf under our next CA, the
/// record is written first (stage retired, our next CA now current, no next,
/// the old CA retired for good, a new id), the rotation is recorded for phase 3,
/// and phases 3 to 14 run: phase 3's package names one CA (no
/// --next-ca-fingerprint), so the new agreement drops the old one.
#[test]
fn retiring_records_first_and_runs_from_phase_3_with_one_ca() {
    let a = retire_world((false, false));
    let old: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    assert!(
        !t.contains("GB-318") && !t.contains("GB-189") && !t.contains("GB-319"),
        "{t}"
    );
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(r["stage"], "retired", "{r}");
    assert_eq!(r["current"], a.next_fp.as_str(), "{r}");
    assert!(r.get("next").is_none(), "{r}");
    let our_old = federate_world::sha256_hex(b"our-ca-der");
    assert!(
        r["retired"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x == our_old.as_str()),
        "our old CA is retired for good: {r} (record before: {old})"
    );
    assert_ne!(r["id"], old["id"], "{r}");
    let rot = std::fs::read_to_string(a.w.work.join("rotation.json")).unwrap();
    assert!(rot.contains(r["id"].as_str().unwrap()), "{rot}");
    let log = a.w.log();
    let readback = log
        .find("play peering-leaf-readback.yml")
        .expect("the read-back ran");
    let init = log
        .find("federate init")
        .unwrap_or_else(|| panic!("phase 3 ran: {log}\n{t}"));
    assert!(
        readback < init,
        "the read-back runs before anything moves: {log}"
    );
    assert!(
        !log.contains("--next-ca-fingerprint"),
        "our package names one CA: {log}"
    );
    assert!(!log.contains("preflight "), "a phase before 3 ran: {log}");
}

// --- `rotate <partner> ca switch --and-retire` (ADR 1242, design §4) ----------------

/// The announced world with the profile deriving our next CA, and a stand-in
/// leaf helper that logs how phase 8 mints.
fn switch_retire_world() -> Announce {
    let a = announced_world();
    let next_cert = std::fs::read_to_string(&a.next).unwrap();
    profile_deriving(&a, "our next CA", &next_cert, &a.next_key);
    exe(
        &a.w.repo
            .join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!(
            "#!/bin/sh\necho \"mint signing=$FED_CA_SIGNING $*\" >> '{}'\n",
            a.w.root.path().join("mint.log").display()
        ),
    );
    a.w.clear_log();
    a
}

/// switch --and-retire writes the record first (stage switched, retire set, a new
/// id and time), records the rotation for phase 3, and runs phases 3 to 14 with
/// phase 8 re-issuing our leaves: phase 3's package names our next CA alone (no
/// --next-ca-fingerprint), so the agreement drops our old CA, and phase 8 mints
/// with --rotate under the CA the profile derives (no FED_CA_SIGNING=next, which
/// needs the agreement to name a next CA). Nothing before phase 3 runs.
#[test]
fn switching_with_retire_records_first_and_runs_from_phase_3_with_one_ca_and_new_leaves() {
    let a = switch_retire_world();
    let id_before = serde_json::from_slice::<serde_json::Value>(&std::fs::read(&a.record).unwrap())
        .unwrap()["id"]
        .clone();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch", "--and-retire"]);
    let t = text(&out);
    assert!(
        !t.contains("GB-318") && !t.contains("GB-189") && !t.contains("GB-319"),
        "{t}"
    );
    assert!(
        t.contains("only after our phase 14 has passed"),
        "the partner's order is said before anything moves: {t}"
    );
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(
        (r["stage"].as_str(), r["retire"].as_bool()),
        (Some("switched"), Some(true)),
        "{r}"
    );
    assert_eq!(r["next"], a.next_fp.as_str(), "{r}");
    assert_ne!(
        r["id"], id_before,
        "switch --and-retire is a stage of its own"
    );
    let rot = std::fs::read_to_string(a.w.work.join("rotation.json")).unwrap();
    assert!(rot.contains(r["id"].as_str().unwrap()), "{rot}");
    let log = a.w.log();
    assert!(log.contains("federate init"), "phase 3 ran: {log}\n{t}");
    assert!(
        !log.contains("--next-ca-fingerprint"),
        "our package names our next CA alone: {log}"
    );
    assert!(!log.contains("preflight "), "a phase before 3 ran: {log}");
    let mint = std::fs::read_to_string(a.w.root.path().join("mint.log")).unwrap_or_default();
    assert!(
        mint.is_empty(),
        "nothing is re-issued before the partner confirms: {mint}\n{t}"
    );
    assert!(
        t.contains(
            "carries on: goatbuilder federate rotate hello-ally ca switch --and-retire --from"
        ),
        "{t}"
    );
    // After the partner confirms: phase 8 re-issues our leaves under the CA the
    // profile derives (--rotate, no FED_CA_SIGNING=next), and the record is kept.
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "switch",
        "--and-retire",
        "--from",
        "8",
    ]);
    let t = text(&out);
    assert!(!t.contains("GB-318"), "{t}");
    let mint = std::fs::read_to_string(a.w.root.path().join("mint.log")).unwrap_or_default();
    assert!(
        mint.contains("--rotate") && mint.contains("mint signing= "),
        "phase 8 re-issues our leaves under the CA the profile derives: {mint}\n{t}"
    );
    let again: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(again["id"], r["id"], "{again}");
    for (p, b) in key_files(&a.w.work)
        .iter()
        .chain(key_files(&a.state).iter())
    {
        assert_ne!(
            b,
            a.next_key.as_bytes(),
            "the next CA's key is at {}",
            p.display()
        );
    }
}

/// switch --and-retire has switch's preconditions and retire's profile check: before
/// the agreement names our next CA, or while the profile does not derive it, it
/// is refused (GB-318) and nothing is written or run.
#[test]
fn switching_with_retire_before_its_preconditions_changes_nothing() {
    let a = announced_world();
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch", "--and-retire"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("profile"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
    assert!(a.w.log().is_empty(), "something ran: {}", a.w.log());
    let a = switch_retire_world();
    std::fs::write(a.w.work.join("agreement.json"), r#"{"spec":"federation-agreement/v2","parties":[{"sovereign_id":"xaa","ca_fingerprint":"x"},{"sovereign_id":"xab","ca_fingerprint":"y"}]}"#).unwrap();
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch", "--and-retire"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("agreement"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
}

/// The same switch --and-retire again, before its phase 8 has passed, resumes it:
/// the record keeps its id.
#[test]
fn switching_with_retire_again_resumes_under_the_same_id() {
    let a = switch_retire_world();
    a.run(&["rotate", "hello-ally", "ca", "switch", "--and-retire"]);
    let first: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(
        (first["stage"].as_str(), first["retire"].as_bool()),
        (Some("switched"), Some(true)),
        "{first}"
    );
    set_phase(&a, 8, "failed", "2999-01-01T00:00:00Z");
    let out = a.run(&["rotate", "hello-ally", "ca", "switch", "--and-retire"]);
    let t = text(&out);
    assert!(
        !t.contains("GB-318"),
        "the same switch --and-retire is a resume: {t}"
    );
    let again: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(
        (&again["id"], &again["retire"]),
        (&first["id"], &first["retire"]),
        "{again}"
    );
}

/// Once switch --and-retire's phases 6 and 14 have passed since its record,
/// retire completes it on the leaves read back from the running containers
/// (phase 6 not passed since: GB-318, the record kept): every leaf under our
/// next CA, the record says retired (our next CA current, no next, the old CA
/// retired for good) and no phase runs again, since the agreement already
/// names our next CA alone. A leaf under another CA is refused (GB-318), naming it, and
/// the record is kept.
#[test]
fn retire_after_switch_with_retire_completes_on_the_read_back_and_runs_no_phase() {
    let a = switch_retire_world();
    a.run(&["rotate", "hello-ally", "ca", "switch", "--and-retire"]);
    set_phase(&a, 14, "passed", "2999-01-01T00:00:00Z");
    // Phase 6 last passed before the switch was recorded: refused, record kept.
    set_phase(&a, 6, "passed", "2000-01-01T00:00:00Z");
    readback_stand_in(&a, (false, false), &|_, _| {});
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("phase 6"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
    set_phase(&a, 6, "passed", "2999-01-01T00:00:00Z");
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    assert!(!t.contains("GB-318") && !t.contains("GB-319"), "{t}");
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(r["stage"], "retired", "{r}");
    assert_eq!(r["current"], a.next_fp.as_str(), "{r}");
    assert!(
        r.get("next").is_none() && r.get("retire").is_none_or(|v| v == false),
        "{r}"
    );
    let our_old = federate_world::sha256_hex(b"our-ca-der");
    assert!(
        r["retired"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x == our_old.as_str()),
        "{r}"
    );
    let log = a.w.log();
    assert!(log.contains("play peering-leaf-readback.yml"), "{log}\n{t}");
    assert!(!log.contains("federate init"), "no phase runs again: {log}");

    let a = switch_retire_world();
    a.run(&["rotate", "hello-ally", "ca", "switch", "--and-retire"]);
    set_phase(&a, 6, "passed", "2999-01-01T00:00:00Z");
    set_phase(&a, 14, "passed", "2999-01-01T00:00:00Z");
    let (old_cert, old_key) = ca_pair("our old CA");
    let old_leaf = leaf_signed_by("our old CA", &old_key);
    let _ = old_cert;
    readback_stand_in(&a, (false, false), &|which, row| {
        if which == "edge outward" {
            use base64::Engine;
            row["inside_b64"] = base64::engine::general_purpose::STANDARD
                .encode(old_leaf.as_bytes())
                .into();
            let d = federate_world::sha256_hex(old_leaf.as_bytes())
                .trim_start_matches("sha256:")
                .to_string();
            row["inside_sha256"] = d.clone().into();
            row["host_sha256"] = d.into();
        }
    });
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("edge outward"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
}

/// switch --back is refused once switch --and-retire has passed phase 6: the
/// agreement no longer names our old CA.
#[test]
fn switching_back_after_switch_with_retire_passed_phase_6_is_refused() {
    let a = switch_retire_world();
    a.run(&["rotate", "hello-ally", "ca", "switch", "--and-retire"]);
    set_phase(&a, 6, "passed", "2999-01-01T00:00:00Z");
    lay_pairs(&a);
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch", "--back"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("--and-retire"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
}

// --- `rotate <partner> ca gap` (ADR 1242, design §2.2) -----------------------------

/// The world on package v1 with the goat profile already deriving our new CA
/// (the gap follows our CA's rotation), and that CA's certificate where the
/// operator keeps it.
fn gap_world() -> Announce {
    let a = announce_world();
    let cfg = a.w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let text = std::fs::read_to_string(&cfg)
        .unwrap()
        .replacen("    package: v2\n", "", 1);
    std::fs::write(&cfg, text).unwrap();
    let ours = federate_world::resigned("xaa", &federate_world::sha256_hex(b"our-ca-der"));
    std::fs::write(a.w.work.join("ours.canonical.json"), ours).unwrap();
    let next_cert = std::fs::read_to_string(&a.next).unwrap();
    profile_deriving(&a, "our next CA", &next_cert, &a.next_key);
    let log = a.w.root.path().join("mint.log");
    exe(
        &a.w.repo
            .join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!(
            "#!/bin/sh\necho \"mint signing=$FED_CA_SIGNING $*\" >> '{}'\n",
            log.display()
        ),
    );
    a.w.clear_log();
    a
}

/// gap names the gap before anything moves, writes the record first (stage
/// gap, our new CA as next, the old CA retired at once, not compromised), records
/// the rotation for phase 3, and runs from phase 3. It does not re-issue our
/// leaves before the partner has confirmed: the run stops at phase 5, phase 8
/// has not run, and the command that carries on is the same gap, whose phase 8
/// re-issues (--rotate). The same gap again resumes it (the record keeps its
/// id). --compromised, on a package v2 peering, also marks the record
/// compromised.
#[test]
fn a_gap_rotation_names_the_gap_records_first_and_reissues_our_leaves() {
    let a = gap_world();
    let next = a.next.display().to_string();
    let out = a.run(&["rotate", "hello-ally", "ca", "gap", "--next-ca", &next]);
    let t = text(&out);
    assert!(
        !t.contains("GB-318") && !t.contains("GB-189") && !t.contains("GB-319"),
        "{t}"
    );
    assert!(
        t.contains("data stops from whichever side moves first"),
        "the gap is named: {t}"
    );
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(r["stage"], "gap", "{r}");
    assert_eq!(r["next"], a.next_fp.as_str(), "{r}");
    let old = federate_world::sha256_hex(b"our-ca-der");
    assert!(
        r["retired"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x == old.as_str()),
        "the old CA is retired at once: {r}"
    );
    assert_eq!(r["compromised"], false, "{r}");
    assert!(std::fs::read_to_string(a.w.work.join("rotation.json"))
        .unwrap()
        .contains(r["id"].as_str().unwrap()));
    let log = a.w.log();
    assert!(
        log.contains("federate init") && !log.contains("preflight "),
        "phases from 3: {log}\n{t}"
    );
    let mint = std::fs::read_to_string(a.w.root.path().join("mint.log")).unwrap_or_default();
    assert!(
        mint.is_empty(),
        "nothing is re-issued before the partner confirms: {mint}\n{t}"
    );
    assert!(
        t.contains(
            "carries on: goatbuilder federate rotate hello-ally ca gap --next-ca <pem> --from"
        ),
        "{t}"
    );
    let id = r["id"].clone();
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "gap",
        "--next-ca",
        &next,
        "--from",
        "8",
    ]);
    let t = text(&out);
    assert!(!t.contains("GB-318"), "the same gap resumes: {t}");
    let again: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(again["id"], id, "the resumed gap keeps its id");
    let mint = std::fs::read_to_string(a.w.root.path().join("mint.log")).unwrap_or_default();
    assert!(
        mint.contains("--rotate") && mint.contains("signing= "),
        "phase 8 re-issues our leaves under the CA the deployment names: {mint}\n{t}"
    );

    let a = announce_world();
    let ours = federate_world::resigned("xaa", &federate_world::sha256_hex(b"our-ca-der"));
    std::fs::write(a.w.work.join("ours.canonical.json"), ours).unwrap();
    let next_cert = std::fs::read_to_string(&a.next).unwrap();
    profile_deriving(&a, "our next CA", &next_cert, &a.next_key);
    let next = a.next.display().to_string();
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "gap",
        "--next-ca",
        &next,
        "--compromised",
    ]);
    let t = text(&out);
    assert!(!t.contains("GB-318") && !t.contains("GB-189"), "{t}");
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(
        (r["stage"].as_str(), r["compromised"].as_bool()),
        (Some("gap"), Some(true)),
        "{r}"
    );
}

/// A gap resumes with its own file after its first run moved our package to
/// the gap CA (phase 3 rewrites ours.canonical.json): the record names that
/// file, so `--next-ca` being our current CA now is the resume, not a refusal.
/// The record keeps its id and its retired CA. A gap that is not under way,
/// given our current CA, is still refused (GB-318).
#[test]
fn a_gap_resumes_with_its_own_file_after_our_package_names_the_gap_ca() {
    let a = announce_world();
    let ours = federate_world::resigned("xaa", &federate_world::sha256_hex(b"our-ca-der"));
    std::fs::write(a.w.work.join("ours.canonical.json"), ours).unwrap();
    let next_cert = std::fs::read_to_string(&a.next).unwrap();
    profile_deriving(&a, "our next CA", &next_cert, &a.next_key);
    let next = a.next.display().to_string();
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "gap",
        "--next-ca",
        &next,
        "--compromised",
    ]);
    assert!(!text(&out).contains("GB-318"), "{}", text(&out));
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(r["stage"], "gap", "{r}");
    // What phase 3 of the gap's first run leaves: our package names the gap CA.
    std::fs::write(
        a.w.work.join("ours.canonical.json"),
        federate_world::resigned("xaa", &a.next_fp),
    )
    .unwrap();
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "gap",
        "--next-ca",
        &next,
        "--compromised",
        "--from",
        "7",
    ]);
    let t = text(&out);
    assert!(
        !t.contains("GB-318") && !t.contains("GB-319"),
        "the same gap resumes with its own file: {t}"
    );
    let again: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(
        (&again["id"], &again["stage"], &again["next"]),
        (&r["id"], &r["stage"], &r["next"]),
        "{again}"
    );
    assert_eq!(again["retired"], r["retired"], "{again}");
    assert_eq!(again["compromised"], true, "{again}");

    let a = announce_world();
    std::fs::write(
        a.w.work.join("ours.canonical.json"),
        federate_world::resigned("xaa", &a.next_fp),
    )
    .unwrap();
    let next_cert = std::fs::read_to_string(&a.next).unwrap();
    profile_deriving(&a, "our next CA", &next_cert, &a.next_key);
    let next = a.next.display().to_string();
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "gap",
        "--next-ca",
        &next,
        "--compromised",
    ]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("is our current CA"),
        "a gap not under way, given our current CA: {t}"
    );
    assert!(!a.record.exists(), "nothing was written");
}

/// announce refuses (GB-318) a next CA that ends inside the agreement's term
/// (its `expires`) plus a leaf's lifetime, naming the term, and nothing is
/// written or run.
#[test]
fn announcing_a_next_ca_that_ends_inside_the_agreements_term_changes_nothing() {
    let a = announce_world();
    let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
    p.distinguished_name
        .push(rcgen::DnType::CommonName, "a short next CA");
    p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    let now = time::OffsetDateTime::now_utc();
    p.not_before = now - time::Duration::days(1);
    p.not_after = now + time::Duration::days(400);
    let short = a.w.root.path().join("operator/short-ca.pem");
    std::fs::write(&short, p.self_signed(&key).unwrap().pem()).unwrap();
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "announce",
        "--next-ca",
        &short.display().to_string(),
    ]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("term"),
        "{t}"
    );
    assert!(!a.record.exists(), "a record was written");
    assert!(a.w.log().is_empty(), "something ran: {}", a.w.log());
}

/// announce checks, before anything is written, that the CA key phase 8
/// reaches signs under our next CA (the leaf helper's --check-signing-key with
/// the copy of --next-ca); when it cannot, announce is refused (GB-318) naming
/// what the check said, no record is written and no phase runs.
#[test]
fn announcing_checks_the_ca_key_reaches_our_next_ca_first() {
    let a = announce_world();
    let next = a.next.display().to_string();
    std::fs::write(a.w.root.path().join("no-ca-key"), "").unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "announce", "--next-ca", &next]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("no CA key: set FED_CA_KEY"),
        "{t}"
    );
    assert!(!a.record.exists(), "a record was written");
    assert_eq!(
        a.w.log().trim(),
        format!("check-signing-key {next}"),
        "only the check ran: {}",
        a.w.log()
    );
    std::fs::remove_file(a.w.root.path().join("no-ca-key")).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "announce", "--next-ca", &next]);
    let t = text(&out);
    assert!(!t.contains("GB-318"), "{t}");
    let log = a.w.log();
    let check = log.find("check-signing-key").expect("the check ran");
    let init = log
        .find("federate init")
        .unwrap_or_else(|| panic!("phase 3 ran: {log}"));
    assert!(check < init && a.record.exists(), "{log}");
}

/// `rotate <partner> ca distrust` without --fingerprint is refused (GB-318):
/// no record is written and nothing runs.
#[test]
fn distrust_without_a_fingerprint_is_refused_and_changes_nothing() {
    let a = announce_world();
    let out = a.run(&["rotate", "hello-ally", "ca", "distrust"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("--fingerprint"),
        "{t}"
    );
    assert!(!a.record.exists(), "a record was written");
    assert!(a.w.log().is_empty(), "something ran: {}", a.w.log());
}

/// Every file under each of `roots` (a root may be a file, or missing), with
/// its bytes.
fn files_under(
    roots: &[&std::path::Path],
) -> std::collections::BTreeMap<std::path::PathBuf, Vec<u8>> {
    let mut out = std::collections::BTreeMap::new();
    let mut todo: Vec<std::path::PathBuf> = roots.iter().map(|r| r.to_path_buf()).collect();
    while let Some(p) = todo.pop() {
        let Ok(m) = std::fs::symlink_metadata(&p) else {
            continue;
        };
        if m.is_dir() {
            out.insert(p.clone(), Vec::new());
            todo.extend(
                std::fs::read_dir(&p)
                    .into_iter()
                    .flatten()
                    .flatten()
                    .map(|e| e.path()),
            );
        } else {
            out.insert(p.clone(), std::fs::read(&p).unwrap_or_default());
        }
    }
    out
}

/// `--dry-run`, and `--mock`, print each stage's plan and change nothing: the
/// CA rotation record, its folder, `<work>/pki`, `<work>/rotation.json` and
/// the leaf helper's log are byte-identical afterwards, and no check or play
/// runs.
#[test]
fn a_dry_run_or_mock_of_each_stage_plans_it_and_changes_nothing() {
    let plan = |a: &Announce, global: &[&str], args: &[&str]| {
        let mint = a.w.root.path().join("mint.log");
        let pki = a.w.work.join("pki");
        let rot = a.w.work.join("rotation.json");
        let roots = [
            a.state.as_path(),
            pki.as_path(),
            rot.as_path(),
            mint.as_path(),
        ];
        let before = files_under(&roots);
        a.w.clear_log();
        let out =
            a.w.command_with(global, args)
                .env("FED_CA_ROTATION_RECORD", &a.record)
                .output()
                .unwrap();
        let t = text(&out);
        assert!(
            out.status.success() && t.contains("PLAN ONLY"),
            "{args:?}: {t}"
        );
        assert_eq!(files_under(&roots), before, "{args:?} changed a file: {t}");
        assert!(
            a.w.log().is_empty(),
            "{args:?} ran something: {}\n{t}",
            a.w.log()
        );
    };
    let a = announce_world();
    let next = a.next.display().to_string();
    plan(
        &a,
        &[],
        &[
            "rotate",
            "hello-ally",
            "ca",
            "announce",
            "--next-ca",
            &next,
            "--dry-run",
        ],
    );
    assert!(!a.record.exists(), "a record was written");

    let a = announced_world();
    plan(
        &a,
        &[],
        &["rotate", "hello-ally", "ca", "switch", "--dry-run"],
    );
    // A fixture: --mock reads the deployment's goatbuilder.yaml from it.
    let mock = a.w.root.path().join("mock");
    std::fs::create_dir_all(&mock).unwrap();
    std::fs::copy(
        a.w.repo.join("ops/goatbuilder/goatbuilder.yaml"),
        mock.join("goatbuilder.yaml"),
    )
    .unwrap();
    plan(
        &a,
        &["--mock", &mock.display().to_string()],
        &["rotate", "hello-ally", "ca", "switch"],
    );

    let a = switched_world();
    lay_pairs(&a);
    plan(
        &a,
        &[],
        &[
            "rotate",
            "hello-ally",
            "ca",
            "switch",
            "--back",
            "--dry-run",
        ],
    );

    let a = retire_world((false, false));
    plan(
        &a,
        &[],
        &["rotate", "hello-ally", "ca", "retire", "--dry-run"],
    );

    let a = gap_world();
    let next = a.next.display().to_string();
    plan(
        &a,
        &[],
        &[
            "rotate",
            "hello-ally",
            "ca",
            "gap",
            "--next-ca",
            &next,
            "--dry-run",
        ],
    );
}

/// Phase `n` recorded in `<work>/state.json` with `outcome` at `at`.
fn set_phase(a: &Announce, n: u32, outcome: &str, at: &str) {
    let path = a.w.work.join("state.json");
    let mut st: serde_json::Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    st["phases"][n.to_string()] = serde_json::json!({"outcome": outcome, "inputs": "", "outputs": "", "at": at, "run": "r0", "attempts": 1, "detail": ""});
    std::fs::write(&path, serde_json::to_vec_pretty(&st).unwrap()).unwrap();
}

/// A switch whose phase 8 fails names the same switch as the command that
/// carries on, and that switch resumes while phase 8 has not passed since it
/// was recorded: the record keeps its id and time, and phase 8 re-issues our
/// leaves under our next CA. Once phase 8 has passed since the switch, switch
/// is refused (GB-318) and nothing changes.
#[test]
fn a_switch_resumes_under_the_same_id_until_its_phase_8_passes() {
    let a = announced_world();
    let log = a.w.root.path().join("mint.log");
    let mint =
        a.w.repo
            .join("ops/federation/standup/mint-peering-leaves.sh");
    exe(
        &mint,
        &format!(
            "#!/bin/sh\necho \"mint signing=$FED_CA_SIGNING $*\" >> '{}'\nexit 1\n",
            log.display()
        ),
    );
    let out = a.run(&["rotate", "hello-ally", "ca", "switch"]);
    let t = text(&out);
    assert!(!out.status.success(), "phase 8 fails: {t}");
    assert!(t.contains("run the stage again (its checks and plays all run again): goatbuilder federate rotate hello-ally ca switch"), "{t}");
    assert!(
        !t.contains("goatbuilder federate hello-ally --from 9"),
        "{t}"
    );
    let first: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(first["stage"], "switched", "{first}");

    exe(
        &mint,
        &format!(
            "#!/bin/sh\necho \"mint signing=$FED_CA_SIGNING $*\" >> '{}'\n",
            log.display()
        ),
    );
    let _ = std::fs::remove_file(&log);
    let out = a.run(&["rotate", "hello-ally", "ca", "switch"]);
    let t = text(&out);
    assert!(!t.contains("GB-318"), "the switch resumes: {t}");
    let again: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(
        (&again["id"], &again["since"]),
        (&first["id"], &first["since"]),
        "the resumed switch keeps its id and time"
    );
    let minted = std::fs::read_to_string(&log).unwrap_or_default();
    assert!(
        minted.contains("--rotate") && minted.contains("signing=next"),
        "{minted}\n{t}"
    );

    set_phase(&a, 8, "passed", "2999-01-01T00:00:00Z");
    let before = std::fs::read(&a.record).unwrap();
    a.w.clear_log();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch"]);
    let t = text(&out);
    assert!(!out.status.success() && t.contains("GB-318"), "{t}");
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
    assert!(a.w.log().is_empty(), "something ran: {}", a.w.log());
}

/// retire requires each container started after its leaf was written, no
/// pending restart, and phase 14 passed since the switch. A read-back showing
/// a pending restart, a container started before its leaf was written, or a
/// start time not read, is refused (GB-318) naming the leaf, after the
/// read-back alone; retire before phase 14 has passed since the switch is
/// refused (GB-318) before anything runs. The record is unchanged.
#[test]
fn retiring_requires_containers_started_after_their_leaves_no_pending_restart_and_phase_14() {
    type Edit = fn(&str, &mut serde_json::Value);
    let cases: [(Edit, &str, &str); 4] = [
        (
            |w, r| {
                if w == "edge inward" {
                    r["restart_pending"] = true.into()
                }
            },
            "edge inward",
            "restart",
        ),
        (
            |w, r| {
                if w == "edge outward" {
                    r["started_at"] = "2001-09-09T01:46:40Z".into()
                }
            },
            "edge outward",
            "started at",
        ),
        (
            |w, r| {
                if w == "core republisher" {
                    r["started_at"] = "2000-01-01T00:00:00Z".into()
                }
            },
            "core republisher",
            "started at",
        ),
        (
            |w, r| {
                if w == "edge inward" {
                    r["started_at"] = "".into();
                    r["started_error"] = "Error: No such object: goat-zenoh-edge-xab".into();
                }
            },
            "edge inward",
            "No such object",
        ),
    ];
    for (edit, which, want) in cases {
        let a = retire_world_with((false, false), &edit);
        let before = std::fs::read(&a.record).unwrap();
        let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
        let t = text(&out);
        assert!(
            !out.status.success() && t.contains("GB-318") && t.contains(which) && t.contains(want),
            "{which}: {t}"
        );
        assert_eq!(std::fs::read(&a.record).unwrap(), before);
        assert_eq!(
            a.w.log().trim(),
            "play peering-leaf-readback.yml",
            "only the read-back ran: {}",
            a.w.log()
        );
    }
    let a = retire_world((false, false));
    set_phase(&a, 14, "passed", "2000-01-01T00:00:00Z");
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "retire"]);
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("phase 14"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
    assert!(a.w.log().is_empty(), "something ran: {}", a.w.log());
}

/// announce measures --next-ca against the longer of the agreement's term
/// left and the term the next agreement is offered for (the declaration's
/// term_days), plus a leaf's lifetime: with 28 days left, term_days 365 and
/// FED_LEAF_DAYS 90, a next CA valid for 120 days is refused (GB-318), and
/// nothing is written or run.
#[test]
fn announcing_measures_the_next_ca_against_the_declared_term_too() {
    let a = announce_world();
    let now = time::OffsetDateTime::now_utc();
    let agreement = a.w.work.join("agreement.json");
    let text_now = std::fs::read_to_string(&agreement).unwrap();
    std::fs::write(
        &agreement,
        text_now.replace(
            "2099-12-31",
            &(now.date() + time::Duration::days(28)).to_string(),
        ),
    )
    .unwrap();
    let ctx = a.w.profile.join("contexts/default");
    std::fs::create_dir_all(&ctx).unwrap();
    std::fs::write(
        ctx.join("federation.toml"),
        "sovereign_id = \"xaa\"\nterm_days = 365\ncut_contact = \"ops@example.org\"\n",
    )
    .unwrap();
    let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
    p.distinguished_name
        .push(rcgen::DnType::CommonName, "a 120-day next CA");
    p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    p.not_before = now - time::Duration::days(1);
    p.not_after = now + time::Duration::days(120);
    let short = a.w.root.path().join("operator/120-day-ca.pem");
    std::fs::write(&short, p.self_signed(&key).unwrap().pem()).unwrap();
    let out =
        a.w.command_with(
            &[],
            &[
                "rotate",
                "hello-ally",
                "ca",
                "announce",
                "--next-ca",
                &short.display().to_string(),
            ],
        )
        .env("FED_CA_ROTATION_RECORD", &a.record)
        .env("FED_LEAF_DAYS", "90")
        .output()
        .unwrap();
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-318") && t.contains("term"),
        "{t}"
    );
    assert!(!a.record.exists(), "a record was written");
    assert!(a.w.log().is_empty(), "something ran: {}", a.w.log());
}

/// A fresh switch starts with no kept pairs: a kept set left at
/// `<work>/pki/.switch-previous` is removed before phase 8, so the pairs phase
/// 8 keeps (here a stand-in that keeps the pairs in place when none are kept,
/// as the leaf helper does) are the ones that switch replaced, which `--back`
/// puts back. A kept set that cannot be removed refuses the switch (GB-254)
/// naming it, and the record is unchanged.
#[test]
fn a_fresh_switch_removes_a_kept_set_left_behind_first() {
    let a = announced_world();
    let pki = a.w.work.join("pki");
    let kept = pki.join(".switch-previous");
    std::fs::create_dir_all(&kept).unwrap();
    std::fs::write(kept.join("peering-outward.pem"), "STALE CERT").unwrap();
    std::fs::write(pki.join("peering-outward.pem"), "REPLACED CERT").unwrap();
    let snapshot = a.w.root.path().join("kept-at-phase-8");
    exe(
        &a.w.repo.join("ops/federation/standup/mint-peering-leaves.sh"),
        &format!(
            "#!/bin/sh\nif [ \"$FED_CA_SIGNING\" = next ] && [ ! -d '{k}' ]; then mkdir '{k}' && cp '{p}/peering-outward.pem' '{k}/' && cp -R '{k}' '{s}'; echo NEW > '{p}/peering-outward.pem'; fi\n",
            k = kept.display(),
            p = pki.display(),
            s = snapshot.display()
        ),
    );
    let out = a.run(&["rotate", "hello-ally", "ca", "switch"]);
    let t = text(&out);
    assert!(!t.contains("GB-318") && !t.contains("GB-254"), "{t}");
    assert_eq!(
        std::fs::read_to_string(snapshot.join("peering-outward.pem")).unwrap_or_default(),
        "REPLACED CERT",
        "the pairs kept at phase 8 are the ones the switch replaced: {t}"
    );

    use std::os::unix::fs::PermissionsExt;
    let a = announced_world();
    let pki = a.w.work.join("pki");
    let kept = pki.join(".switch-previous");
    std::fs::create_dir_all(&kept).unwrap();
    std::fs::write(kept.join("peering-outward.pem"), "STALE CERT").unwrap();
    std::fs::set_permissions(&pki, std::fs::Permissions::from_mode(0o500)).unwrap();
    if std::fs::write(pki.join("probe"), "").is_ok() {
        // Running as root: a read-only folder is still writable, so the case cannot be made.
        std::fs::set_permissions(&pki, std::fs::Permissions::from_mode(0o700)).unwrap();
        eprintln!("skipped: a read-only folder is writable here (root)");
        return;
    }
    let before = std::fs::read(&a.record).unwrap();
    let out = a.run(&["rotate", "hello-ally", "ca", "switch"]);
    std::fs::set_permissions(&pki, std::fs::Permissions::from_mode(0o700)).unwrap();
    let t = text(&out);
    assert!(
        !out.status.success() && t.contains("GB-254") && t.contains(".switch-previous"),
        "{t}"
    );
    assert_eq!(std::fs::read(&a.record).unwrap(), before);
}

/// A peering whose declaration goatbuilder renders (`federation_toml:
/// rendered`) keeps it at ops/federation/<environment>/peerings/<with>/
/// federation.toml, which phase 3 reads (FED_DECLARATION), and the goat
/// context holds none. announce measures --next-ca against that declaration's
/// term_days: with term_days 365 and FED_LEAF_DAYS 90, a 120-day next CA is
/// refused (GB-318) naming the peering's file, and nothing is written; a next
/// CA valid long enough plans under --dry-run.
#[test]
fn announce_reads_term_days_from_the_peering_declaration_phase_3_reads() {
    let a = announce_world();
    std::fs::remove_file(a.w.profile.join("contexts/default/federation.toml")).unwrap();
    let cfg = std::fs::read_to_string(a.w.repo.join("ops/goatbuilder/goatbuilder.yaml")).unwrap();
    let entry = cfg.split("- with: hello-ally\n").nth(1).unwrap();
    let env = entry
        .lines()
        .find_map(|l| l.trim().strip_prefix("environment:"))
        .unwrap()
        .trim()
        .trim_matches('"')
        .to_string();
    let rel = format!("ops/federation/{env}/peerings/hello-ally/federation.toml");
    let decl = a.w.repo.join(&rel);
    std::fs::create_dir_all(decl.parent().unwrap()).unwrap();
    std::fs::write(
        &decl,
        "# GENERATED by `goatbuilder federate allocate` from ops/goatbuilder/goatbuilder.yaml\nsovereign_id = \"xaa\"\nterm_days = 365\ncut_contact = \"ops@example.org\"\n",
    )
    .unwrap();
    let now = time::OffsetDateTime::now_utc();
    // The agreement in force ends in 28 days, so the declaration's term decides.
    let agreement = a.w.work.join("agreement.json");
    let text_now = std::fs::read_to_string(&agreement).unwrap();
    std::fs::write(
        &agreement,
        text_now.replace(
            "2099-12-31",
            &(now.date() + time::Duration::days(28)).to_string(),
        ),
    )
    .unwrap();
    let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
    p.distinguished_name
        .push(rcgen::DnType::CommonName, "a 120-day next CA");
    p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    p.not_before = now - time::Duration::days(1);
    p.not_after = now + time::Duration::days(120);
    let short = a.w.root.path().join("operator/120-day-ca.pem");
    std::fs::write(&short, p.self_signed(&key).unwrap().pem()).unwrap();
    let run = |next: &std::path::Path, dry: bool| {
        let mut args = vec!["rotate", "hello-ally", "ca", "announce", "--next-ca"];
        let next = next.display().to_string();
        args.push(&next);
        if dry {
            args.push("--dry-run");
        }
        let out =
            a.w.command_with(&[], &args)
                .env("FED_CA_ROTATION_RECORD", &a.record)
                .env("FED_LEAF_DAYS", "90")
                .output()
                .unwrap();
        (out.status.success(), text(&out))
    };
    let (ok, t) = run(&short, false);
    assert!(
        !ok && t.contains("GB-318") && t.contains("term") && t.contains(&rel),
        "{t}"
    );
    assert!(!t.contains("contexts/default/federation.toml"), "{t}");
    assert!(!a.record.exists(), "a record was written");
    let (ok, t) = run(&a.next, true);
    assert!(ok && t.contains("PLAN ONLY"), "{t}");
    assert!(!a.record.exists(), "a record was written");
}

/// The world with hello-ally on package v2, an agreement naming their current
/// and next CA, their CA file holding both, and the peering's CA rotation
/// record kept outside the working folder (none yet).
struct Distrust {
    w: federate_world::World,
    record: std::path::PathBuf,
    current: String,
    next: String,
    current_fp: String,
    next_fp: String,
}

fn distrust_world() -> Distrust {
    let w = world();
    let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let text = std::fs::read_to_string(&cfg).unwrap();
    std::fs::write(
        &cfg,
        text.replacen(
            "  - with: hello-ally\n",
            "  - with: hello-ally\n    package: v2\n",
            1,
        ),
    )
    .unwrap();
    let record = w
        .root
        .path()
        .join("state/alpha-ca/hello-ally-ca-rotation.json");
    let (current, _) = ca_pair("their current CA");
    let (next, _) = ca_pair("their next CA");
    let (current_fp, next_fp) = (
        federate_world::sha256_hex(&der_of(&current)),
        federate_world::sha256_hex(&der_of(&next)),
    );
    std::fs::write(
        w.work.join("agreement.json"),
        format!(
            r#"{{"spec":"federation-agreement/v2","expires":"2099-12-31","transport":{{"kind":"wireguard"}},"parties":[{{"sovereign_id":"xaa","ca_fingerprint":"{}"}},{{"sovereign_id":"xab","ca_fingerprint":"{current_fp}","ca_fingerprint_next":"{next_fp}"}}]}}"#,
            federate_world::sha256_hex(b"our-ca-der")
        ),
    )
    .unwrap();
    std::fs::write(w.work.join("theirs-ca.pem"), format!("{current}{next}")).unwrap();
    Distrust {
        w,
        record,
        current,
        next,
        current_fp,
        next_fp,
    }
}

impl Distrust {
    fn run(&self, extra: &[&str]) -> std::process::Output {
        self.w
            .command_with(&[], extra)
            .env("FED_CA_ROTATION_RECORD", &self.record)
            .output()
            .unwrap()
    }
    fn plays(&self) -> String {
        std::fs::read_to_string(format!("{}.plays", self.w.log.display())).unwrap_or_default()
    }
}

/// The file the edge mounts (goat_zenoh_edge_partner_ca_path, which admission
/// writes and an edge without goat_zenoh_edge_install_certs trusts) loses the
/// distrusted CA too, its old content kept beside it (0600). Distrusting their
/// last CA (with --data-from-partner-stops) leaves it empty.
#[test]
fn distrust_drops_the_ca_from_the_file_a_mounting_edge_trusts() {
    let d = distrust_world();
    let mounted = d.w.root.path().join("edge/partner-ca.pem");
    std::fs::create_dir_all(mounted.parent().unwrap()).unwrap();
    std::fs::write(&mounted, format!("{}{}", d.current, d.next)).unwrap();
    let out = d.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "distrust",
        "--fingerprint",
        &d.next_fp,
    ]);
    let t = text(&out);
    assert!(!t.contains("GB-318") && !t.contains("GB-319"), "{t}");
    assert_eq!(
        std::fs::read_to_string(&mounted).unwrap(),
        d.current,
        "the mounted partner CA file still holds the distrusted CA\n{t}"
    );
    use std::os::unix::fs::PermissionsExt;
    let kept: Vec<_> = std::fs::read_dir(mounted.parent().unwrap())
        .unwrap()
        .filter_map(|e| e.ok())
        .filter(|e| {
            e.file_name()
                .to_string_lossy()
                .starts_with("partner-ca.pem.distrusted-")
        })
        .collect();
    assert_eq!(kept.len(), 1, "one kept copy of the mounted file: {kept:?}");
    assert_eq!(
        std::fs::read_to_string(kept[0].path()).unwrap(),
        format!("{}{}", d.current, d.next)
    );
    assert_eq!(
        kept[0].metadata().unwrap().permissions().mode() & 0o777,
        0o600
    );
    let out = d.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "distrust",
        "--fingerprint",
        &d.current_fp,
        "--data-from-partner-stops",
    ]);
    assert!(!text(&out).contains("GB-318"), "{}", text(&out));
    assert_eq!(
        std::fs::read_to_string(&mounted).unwrap(),
        "",
        "every CA of theirs distrusted: the mounted file is empty"
    );
}

/// When the partner distrusts the next CA we announced, the way on is the
/// existing `gap --compromised`: it is allowed while our rotation is still
/// announced, and it replaces the announced next CA with a new one (stage
/// gap, our current CA retired at once, the record marked compromised).
#[test]
fn gap_compromised_replaces_an_announced_next_ca_the_partner_distrusted() {
    let a = announce_world();
    let ours = federate_world::resigned("xaa", &federate_world::sha256_hex(b"our-ca-der"));
    std::fs::write(a.w.work.join("ours.canonical.json"), ours).unwrap();
    let distrusted = format!("sha256:{}", "d".repeat(64));
    std::fs::create_dir_all(a.record.parent().unwrap()).unwrap();
    std::fs::write(
        &a.record,
        format!(
            r#"{{"schema":"goatbuilder.ca-rotation/v1","stage":"announced","id":"ca-announce-1","since":"2026-12-01T00:00:00Z","current":"{}","next":"{distrusted}"}}"#,
            federate_world::sha256_hex(b"our-ca-der")
        ),
    )
    .unwrap();
    let next_cert = std::fs::read_to_string(&a.next).unwrap();
    profile_deriving(&a, "our next CA", &next_cert, &a.next_key);
    let next = a.next.display().to_string();
    let out = a.run(&["rotate", "hello-ally", "ca", "announce", "--next-ca", &next]);
    assert!(
        text(&out).contains("GB-318"),
        "announce does not replace an announced next CA: {}",
        text(&out)
    );
    let out = a.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "gap",
        "--next-ca",
        &next,
        "--compromised",
    ]);
    let t = text(&out);
    assert!(!t.contains("GB-318") && !t.contains("GB-319"), "{t}");
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&a.record).unwrap()).unwrap();
    assert_eq!(
        (r["stage"].as_str(), r["compromised"].as_bool()),
        (Some("gap"), Some(true)),
        "{r}"
    );
    assert_eq!(
        r["next"],
        a.next_fp.as_str(),
        "the new CA replaces the distrusted one: {r}"
    );
    let old = federate_world::sha256_hex(b"our-ca-der");
    assert!(
        r["retired"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x == old.as_str()),
        "{r}"
    );
}

/// distrust of their next CA: the record first (the CA in partner_retired, no
/// rotation of ours started), their CA file rewritten without it (the old file
/// kept beside it, 0600), then phases 11 to 14, phase 12's edge play told
/// which CA is distrusted. Phase 5 does not run, and their current CA stays.
#[test]
fn distrusting_their_next_ca_records_it_first_and_the_edge_drops_it() {
    let d = distrust_world();
    let out = d.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "distrust",
        "--fingerprint",
        &d.next_fp,
    ]);
    let t = text(&out);
    assert!(
        !t.contains("GB-189") && !t.contains("GB-318") && !t.contains("GB-319"),
        "{t}"
    );
    let r: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&d.record).expect("the record")).unwrap();
    assert_eq!(
        r["stage"], "retired",
        "distrust starts no rotation of ours: {r}"
    );
    assert_eq!(
        r["partner_retired"][0]["fingerprint"],
        d.next_fp.as_str(),
        "{r}"
    );
    assert_eq!(
        std::fs::read_to_string(d.w.work.join("theirs-ca.pem")).unwrap(),
        d.current,
        "their CA file"
    );
    use std::os::unix::fs::PermissionsExt;
    let kept: Vec<_> = std::fs::read_dir(&d.w.work)
        .unwrap()
        .filter_map(|e| e.ok())
        .filter(|e| {
            e.file_name()
                .to_string_lossy()
                .starts_with("theirs-ca.pem.distrusted-")
        })
        .collect();
    assert_eq!(kept.len(), 1, "one kept copy of the old file");
    assert_eq!(
        std::fs::read_to_string(kept[0].path()).unwrap(),
        format!("{}{}", d.current, d.next)
    );
    assert_eq!(
        kept[0].metadata().unwrap().permissions().mode() & 0o777,
        0o600
    );
    let log = d.w.log();
    assert!(
        log.contains("play peering-zenoh-edge.yml"),
        "phase 12 did not run: {log}\n{t}"
    );
    assert!(
        !log.contains("goat federate compose") && !log.contains("preflight "),
        "a phase before 11 ran: {log}"
    );
    let plays = d.plays();
    let edge = plays
        .lines()
        .find(|l| l.ends_with("peering-zenoh-edge.yml"))
        .expect("the edge play");
    assert!(
        edge.contains(&format!(
            "\"goat_zenoh_edge_distrusted_cas\": [\"{}\"]",
            d.next_fp
        )),
        "{edge}"
    );
    assert!(!edge.contains(&d.current_fp), "{edge}");
}

/// Distrusting their only CA left stops the data from them: refused before
/// anything is written unless --data-from-partner-stops names it.
#[test]
fn distrusting_their_last_ca_is_refused_unless_the_run_names_that_data_stops() {
    let d = distrust_world();
    let out = d.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "distrust",
        "--fingerprint",
        &d.next_fp,
    ]);
    assert!(!text(&out).contains("GB-318"), "{}", text(&out));
    let record_before = std::fs::read(&d.record).unwrap();
    let file_before = std::fs::read(d.w.work.join("theirs-ca.pem")).unwrap();
    let out = d.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "distrust",
        "--fingerprint",
        &d.current_fp,
    ]);
    let t = text(&out);
    assert!(!out.status.success(), "{t}");
    assert!(
        t.contains("GB-318") && t.contains("data from") && t.contains("--data-from-partner-stops"),
        "{t}"
    );
    assert_eq!(
        std::fs::read(&d.record).unwrap(),
        record_before,
        "the record changed"
    );
    assert_eq!(
        std::fs::read(d.w.work.join("theirs-ca.pem")).unwrap(),
        file_before,
        "their CA file changed"
    );
    let out = d.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "distrust",
        "--fingerprint",
        &d.current_fp,
        "--data-from-partner-stops",
    ]);
    let t = text(&out);
    assert!(!t.contains("GB-318"), "{t}");
    assert_eq!(
        std::fs::read_to_string(d.w.work.join("theirs-ca.pem")).unwrap(),
        "",
        "no CA of theirs is left"
    );
    let r: serde_json::Value = serde_json::from_slice(&std::fs::read(&d.record).unwrap()).unwrap();
    assert_eq!(
        r["partner_retired"].as_array().map(|a| a.len()),
        Some(2),
        "{r}"
    );
}

/// A distrust of a CA the agreement does not name for them changes nothing.
#[test]
fn distrusting_a_ca_they_do_not_have_changes_nothing() {
    let d = distrust_world();
    let other = federate_world::sha256_hex(b"another CA");
    let out = d.run(&[
        "rotate",
        "hello-ally",
        "ca",
        "distrust",
        "--fingerprint",
        &other,
    ]);
    let t = text(&out);
    assert!(t.contains("GB-318"), "{t}");
    assert!(!d.record.exists(), "a record was written");
    assert_eq!(
        std::fs::read_to_string(d.w.work.join("theirs-ca.pem")).unwrap(),
        format!("{}{}", d.current, d.next)
    );
}
