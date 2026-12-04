//! Confirmation 2, phase 10 by the command, through the real binary against
//! the stand-in repository (federate_world): the summary and its digest, the
//! approval bound to it, the core's access control assembled, the dry run
//! and the restart, inside `deploy`.

mod federate_world;

use std::path::Path;

use federate_world::{phases_run, public_b64, rows, says, sha256_hex, world, World};

fn sha256_file(p: &Path) -> String {
    sha256_hex(&std::fs::read(p).unwrap())
}

/// Phases 1 to 9 with confirmation 1 by flag, and a plan; returns its hash.
fn ready(w: &World, confirm_digest: bool) -> String {
    let fp = sha256_hex(b"fake-ca-der");
    let key = public_b64("xab");
    // compose writes a fixed agreement in the stand-in, so its digest is known.
    let digest = sha256_file(&w.root.path().join("fake/agreement.json"));
    let mut args = vec![
        "hello-ally",
        "--to",
        "9",
        "--partner-key",
        &key,
        "--partner-ca-fingerprint",
        &fp,
    ];
    if confirm_digest {
        args.extend(["--agreement-digest", &digest]);
    }
    let (out, v) = w.run(&args);
    assert!(out.status.success(), "{}", says(&out));
    if confirm_digest {
        assert_eq!(
            phases_run(&v),
            [1, 2, 3, 4, 5, 6, 7, 8, 9],
            "{}",
            says(&out)
        );
    }
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    plan_hash(w)
}

fn plan_hash(w: &World) -> String {
    let plan: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(w.work.join("plan.json")).unwrap()).unwrap();
    assert_eq!(plan["verdict"], "READY", "{plan}");
    plan["hash"].as_str().unwrap().to_string()
}

/// The digest to approve, from the stop's row.
fn admission_digest(v: &serde_json::Value) -> String {
    let d = rows(v, "stopped")
        .into_iter()
        .find(|d| d.contains("--approve-admission"))
        .expect("the stop names the digest")
        .to_string();
    d.split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string()
}

#[test]
fn deploy_admits_the_edge_after_the_admission_is_approved_by_its_digest() {
    let w = world();
    let plan = ready(&w, true);
    w.clear_log();
    // Asked to admit, with nothing approved yet: the summary and its digest, and a stop.
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--review-in-pr",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        rows(&v, "stopped").iter().any(|d| d.starts_with("GB-197")),
        "{}",
        says(&out)
    );
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    assert!(
        review.contains("fed.xab.xaa.01") && review.contains(&plan),
        "the summary names the plan: {review}"
    );
    let digest = review
        .split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string();
    assert!(
        !w.root.path().join("core/config.json5").exists(),
        "nothing on the core changed"
    );

    // Approved by its digest: merged, assembled, dry run, restart, then 11 to 13.
    w.clear_log();
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    let cfg = std::fs::read_to_string(w.root.path().join("core/config.json5")).unwrap();
    assert!(
        cfg.contains("fed-w-xab") && cfg.contains("fed.xab.xaa.01"),
        "{cfg}"
    );
    let log = w.log();
    let (dry, restart, play) = (
        log.find("dry-run").unwrap(),
        log.find("restart").unwrap(),
        log.find("peering-wg.yml").unwrap(),
    );
    assert!(
        dry < restart && restart < play,
        "dry run, then restart, then the transport: {log}"
    );
    assert!(
        !w.work.join("pki/partner-ca.pem").exists(),
        "their CA is the edge role's to install, not phase 10's"
    );
    let st = w.state();
    assert!(st["confirmations"]
        .as_array()
        .unwrap()
        .iter()
        .any(|c| c["kind"] == "admission"
            && c["bound_to"] == digest.as_str()
            && c["values"]["plan"] == plan.as_str()));
    assert_eq!(st["phases"]["10"]["outcome"], "passed");
}

#[test]
fn another_digest_or_an_unconfirmed_agreement_changes_nothing() {
    let w = world();
    // Keys confirmed at phase 5; phases 6 to 9 run without comparing the digest.
    let (fp, key) = (sha256_hex(b"fake-ca-der"), public_b64("xab"));
    let (out, _) = w.run(&[
        "hello-ally",
        "--to",
        "5",
        "--partner-key",
        &key,
        "--partner-ca-fingerprint",
        &fp,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let (out, _) = w.run(&["hello-ally", "--from", "6", "--to", "9"]);
    assert!(out.status.success(), "{}", says(&out));
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);

    // Another digest.
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        "sha256:00",
    ]);
    assert_eq!(out.status.code(), Some(1), "{}", says(&out));
    assert!(says(&out).contains("GB-194"), "{}", says(&out));

    // The right digest, but the agreement was never compared with the partner.
    let (_, v) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan, "--confirm"]);
    let digest = admission_digest(&v);
    w.clear_log();
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    let text = says(&out);
    assert_eq!(out.status.code(), Some(1), "{text}");
    assert!(
        text.contains("GB-194") && text.contains("has not been confirmed with the partner"),
        "{text}"
    );
    assert!(
        !w.root.path().join("core/config.json5").exists(),
        "nothing on the core changed"
    );
    assert!(!w.log().contains("restart"), "{}", w.log());
}

#[test]
fn without_the_flags_phase_10_stops_as_before() {
    let w = world();
    let plan = ready(&w, true);
    let (out, v) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10]);
    assert!(
        rows(&v, "note").iter().any(|d| d.contains("OPERATOR STEP")),
        "{}",
        says(&out)
    );
    assert!(!w.root.path().join("core/config.json5").exists());
}

#[test]
fn a_failed_dry_run_puts_every_file_back() {
    let w = world();
    let plan = ready(&w, true);
    let org_before = std::fs::read_to_string(w.root.path().join("core/org.json5")).unwrap();
    let (_, v) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan, "--confirm"]);
    let digest = admission_digest(&v);
    let out = w
        .command(&[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ])
        .env("FED_CORE_DRY_RUN", "exit 3")
        .output()
        .unwrap();
    let text = says(&out);
    assert_eq!(out.status.code(), Some(1), "{text}");
    assert!(
        text.contains("GB-195") && text.contains("every file placed is put back"),
        "{text}"
    );
    assert_eq!(
        org_before,
        std::fs::read_to_string(w.root.path().join("core/org.json5")).unwrap()
    );
    assert!(
        !w.root.path().join("core/config.json5").exists(),
        "a file that was not there is gone again"
    );
}

#[test]
fn a_failed_restart_keeps_the_first_backup_when_retried() {
    let w = world();
    let plan = ready(&w, true);
    let org_before = std::fs::read_to_string(w.root.path().join("core/org.json5")).unwrap();
    // The restart route is part of what is approved, so the digest is read
    // with the same settings it is approved under.
    let out = w
        .command(&["deploy", "hello-ally", "--approve-plan", &plan, "--confirm"])
        .env("FED_CORE_RESTART", "exit 4")
        .output()
        .unwrap();
    let digest = admission_digest(&serde_json::from_slice(&out.stdout).unwrap());
    let out = w
        .command(&[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ])
        .env("FED_CORE_RESTART", "exit 4")
        .output()
        .unwrap();
    assert!(says(&out).contains("GB-196"), "{}", says(&out));
    // The original is in that run's backup folder.
    let backups: Vec<_> = walk(&w.work.join("admission"))
        .into_iter()
        .filter(|p| {
            p.to_string_lossy().contains("/backup/") && p.to_string_lossy().ends_with("org.json5")
        })
        .collect();
    assert_eq!(backups.len(), 1, "{backups:?}");
    assert_eq!(org_before, std::fs::read_to_string(&backups[0]).unwrap());
    // Retried: a new digest (the org fragment in place changed), a new backup folder.
    let (_, v) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan, "--confirm"]);
    let digest2 = admission_digest(&v);
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest2,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(
        org_before,
        std::fs::read_to_string(&backups[0]).unwrap(),
        "the first backup is never overwritten"
    );
}

fn walk(d: &Path) -> Vec<std::path::PathBuf> {
    let mut out = Vec::new();
    if let Ok(rd) = std::fs::read_dir(d) {
        for e in rd.flatten() {
            let p = e.path();
            if p.is_dir() {
                out.extend(walk(&p));
            } else {
                out.push(p);
            }
        }
    }
    out
}

#[test]
fn keys_are_placed_for_the_owner_only_and_a_missing_key_is_refused() {
    use std::os::unix::fs::PermissionsExt;
    let w = world();
    let plan = ready(&w, true);
    let key = w.root.path().join("core/core-key.pem");
    let cert = w.root.path().join("core/core.pem");
    let run = |extra: &[&str]| {
        let mut args = vec!["deploy", "hello-ally", "--approve-plan", &plan];
        args.extend_from_slice(extra);
        let out = w
            .command(&args)
            .env("FED_CORE_CERT", &cert)
            .env("FED_CORE_KEY", &key)
            .output()
            .unwrap();
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap_or_default();
        (out, v)
    };
    let (_, v) = run(&["--confirm"]);
    let digest = admission_digest(&v);
    let (out, _) = run(&["--approve-admission", &digest]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(
        std::fs::metadata(&key).unwrap().permissions().mode() & 0o777,
        0o600,
        "a new key file is 0600"
    );
    let staged: Vec<_> = walk(&w.work.join("admission"))
        .into_iter()
        .filter(|p| p.ends_with("staged/core-key.pem"))
        .collect();
    assert!(
        staged.is_empty(),
        "the staged key copy is removed once placed: {staged:?}"
    );
    // A missing key that FED_CORE_KEY says to place: refused, nothing placed.
    let w2 = world();
    let plan2 = ready(&w2, true);
    std::fs::remove_file(w2.work.join("pki/core-key.pem")).unwrap();
    let out = w2
        .command(&[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan2,
            "--approve-admission",
            "sha256:00",
        ])
        .env("FED_CORE_KEY", w2.root.path().join("core/core-key.pem"))
        .output()
        .unwrap();
    let text = says(&out);
    assert!(
        text.contains("GB-188") || text.contains("is missing or is not a PEM private key"),
        "{text}"
    );
    assert!(!w2.root.path().join("core/core-key.pem").exists());
}

#[test]
fn admission_flags_belong_to_deploy() {
    let w = world();
    let (out, _) = w.run(&[
        "hello-ally",
        "--approve-admission",
        "sha256:00",
        "--dry-run",
    ]);
    assert!(says(&out).contains("GB-189"), "{}", says(&out));
}

/// The admission digest the review names (`--review-in-pr` writes it and stops).
fn reviewed_digest(w: &World, plan: &str) -> String {
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        plan,
        "--review-in-pr",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    std::fs::read_to_string(w.work.join("admission/review.md"))
        .unwrap()
        .split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string()
}

/// Admission that places their CA under pki/, a section the plan records. The
/// edge then mounts a file from the working directory, so the driver runs on the
/// edge host here (ansible_connection=local): from another machine, phase 12 is
/// refused unless the role installs the files (GB-275, federate_edge_delivery.rs).
fn ca_in_pki(w: &World) {
    let inv = w.repo.join("ops/ansible/inventory/peering-edges.ini");
    let text = std::fs::read_to_string(&inv).unwrap();
    std::fs::write(
        &inv,
        text.replace(
            "edge-1 ansible_host=192.0.2.10",
            "edge-1 ansible_host=192.0.2.10 ansible_connection=local",
        ),
    )
    .unwrap();
    let gv = w
        .repo
        .join("ops/ansible/group_vars/hello-ally_edge/peering.yml");
    let text = std::fs::read_to_string(&gv).unwrap();
    let text: String = text
        .lines()
        .map(|l| {
            if l.starts_with("goat_zenoh_edge_partner_ca_path:") {
                format!(
                    "goat_zenoh_edge_partner_ca_path: {}",
                    w.work.join("pki/partner-ca.pem").display()
                )
            } else {
                l.to_string()
            }
        })
        .collect::<Vec<_>>()
        .join("\n");
    std::fs::write(&gv, text + "\n").unwrap();
}

/// Deploy's own phases change what the plan was made from: here the
/// admission places their CA in pki/. One approved plan carries deploy from
/// 10 through 13 in one run, with no second plan.
#[test]
fn deploy_carries_past_its_own_admission() {
    let w = world();
    ca_in_pki(&w);
    let plan = ready(&w, true);
    let digest = reviewed_digest(&w, &plan);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    assert!(
        w.work.join("pki/partner-ca.pem").exists(),
        "the admission changed pki/"
    );
}

/// What deploy's last phase left is the reference for the next run of the
/// same plan: a hand change after it is refused, and the same run passes
/// once the change is gone.
#[test]
fn a_change_after_deploys_last_phase_is_refused() {
    let w = world();
    ca_in_pki(&w);
    let plan = ready(&w, true);
    let digest = reviewed_digest(&w, &plan);
    let deploy = [
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ];
    std::fs::write(&w.fail_12, "").unwrap();
    let (out, _) = w.run(&deploy);
    assert!(!out.status.success(), "phase 12 fails: {}", says(&out));
    std::fs::remove_file(&w.fail_12).unwrap();

    let by_hand = w.work.join("pki/by-hand.pem");
    std::fs::write(&by_hand, "not deploy's\n").unwrap();
    let (out, _) = w.run(&deploy);
    let text = says(&out);
    assert!(!out.status.success(), "{text}");
    assert!(text.contains("GB-188") && text.contains("pki"), "{text}");

    std::fs::remove_file(&by_hand).unwrap();
    let (out, v) = w.run(&deploy);
    assert!(out.status.success(), "{}", says(&out));
    assert!(phases_run(&v).ends_with(&[12, 13]), "{}", says(&out));
}

/// Run `cmd` with a terminal on stdin, stdout and stderr (a pseudo-terminal),
/// answering `yes` to each "Type yes" question. Returns everything printed.
fn at_a_terminal(cmd: &std::process::Command) -> String {
    const PTY: &str = r#"import os, pty, sys
pid, fd = pty.fork()
if pid == 0:
    os.execv(sys.argv[1], sys.argv[1:])
seen, asked = b"", 0
while True:
    try:
        d = os.read(fd, 65536)
    except OSError:
        break
    if not d:
        break
    seen += d
    while seen.count(b"Type yes") > asked:
        asked += 1
        os.write(fd, b"yes\n")
os.waitpid(pid, 0)
sys.stdout.buffer.write(seen)
"#;
    let mut py = std::process::Command::new("python3");
    py.arg("-c")
        .arg(PTY)
        .arg(cmd.get_program())
        .args(cmd.get_args());
    py.env_clear();
    for (k, v) in cmd.get_envs() {
        if let Some(v) = v {
            py.env(k, v);
        }
    }
    if let Some(d) = cmd.get_current_dir() {
        py.current_dir(d);
    }
    let out = py.output().unwrap();
    String::from_utf8_lossy(&out.stdout).into_owned()
}

/// With a person at the terminal, the plain `goatbuilder federate <partner>`
/// does not stop at phase 10: it makes the plan, asks to approve it, asks to
/// approve what our core admits, and carries on through 10 to 14.
#[test]
fn the_plain_run_admits_at_its_prompt_and_carries_on() {
    let w = world();
    ready(&w, true);
    w.clear_log();
    let printed = at_a_terminal(&w.command_with(&["-o", "table"], &["hello-ally", "--from", "10"]));
    assert_eq!(
        printed.matches("Type yes").count(),
        2,
        "the plan, then the admission: {printed}"
    );
    let st = w.state();
    for n in ["10", "11", "12", "13", "14"] {
        assert_eq!(st["phases"][n]["outcome"], "passed", "phase {n}: {printed}");
    }
    assert!(w.work.join("plan.json").exists(), "the plan was made");
    let cfg = std::fs::read_to_string(w.root.path().join("core/config.json5")).unwrap();
    assert!(
        cfg.contains("fed.xab.xaa.01"),
        "admitted on our core: {cfg}"
    );
    assert!(w.log().contains("acceptance"), "{}", w.log());
}

/// Without a terminal the plain run still stops at phase 10, and the stop
/// names the commands that admit by the command.
#[test]
fn without_a_terminal_the_stop_at_10_names_plan_and_deploy() {
    let w = world();
    ready(&w, true);
    let (out, v) = w.run(&["hello-ally", "--from", "10"]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10]);
    assert!(
        rows(&v, "note")
            .iter()
            .any(|d| d.contains("goatbuilder federate plan hello-ally")
                && d.contains("goatbuilder federate deploy hello-ally")),
        "{}",
        says(&out)
    );
    // The command path first; admitting by hand and --from 11 only as the
    // fallback, after it.
    let notes = rows(&v, "note");
    let command = notes.iter().position(|d| d.contains("goatbuilder federate deploy hello-ally") && d.contains("--approve-admission"));
    let by_hand = notes.iter().position(|d| d.contains("OPERATOR STEP"));
    assert!(command.is_some() && command < by_hand, "{}", says(&out));
    assert!(notes[by_hand.unwrap()].contains("by hand instead") && notes[by_hand.unwrap()].contains("--from 11"), "{}", says(&out));
}

/// A plan whose host-allocation row is SKIP cannot be deployed, and the
/// refusal (GB-188) and the run record say which SKIP and how to clear it
/// (#742): here the inventory names no host for this peering.
#[test]
fn a_host_allocation_skip_names_its_case_and_route_in_the_refusal() {
    let w = world();
    ready(&w, true);
    // The inventory now names only another peering's hosts.
    std::fs::write(
        w.repo.join("ops/ansible/inventory/peering-edges.ini"),
        "[velmara_edge]\nedge-9 ansible_host=192.0.2.90\n\n[velmara_core]\ncore-9 ansible_host=192.0.2.91\n",
    )
    .unwrap();
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let saved: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(w.work.join("plan.json")).unwrap()).unwrap();
    assert_eq!(saved["verdict"], "READY, 1 check(s) not verified", "{saved}");
    let plan = saved["hash"].as_str().unwrap().to_string();
    let (out, _) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    for want in [
        "GB-188",
        "host-allocation was SKIP when the plan was made: the peering inventory names no host",
        "goatbuilder federate allocate hello-ally",
        "inventory/peering-hello-ally_edge.ini",
    ] {
        assert!(all.contains(want), "{want}: {all}");
    }
    let runs = w.root.path().join(".goat/state/runs");
    let newest = std::fs::read_dir(&runs)
        .unwrap()
        .flatten()
        .map(|e| e.path())
        .max()
        .unwrap();
    let record = std::fs::read_to_string(newest.join("run.json")).unwrap();
    assert!(
        record.contains("goatbuilder federate allocate hello-ally"),
        "the run record does not say how to clear it: {record}"
    );
}

/// `plan --accept host-allocation` (#742 part 3): another declared peering
/// shares this peering's edge and its interface is templated, so the check is
/// SKIP. Accepted, the plan records the exact detail, and deploy goes ahead
/// while the SKIP reads the same; when it reads differently, deploy refuses
/// (GB-188) and names both.
#[test]
fn an_accepted_host_allocation_skip_deploys_and_a_changed_one_does_not() {
    let w = world();
    ready(&w, true);
    // A host-allocation that passes has nothing to accept.
    let (out, _) = w.run(&["plan", "hello-ally", "--accept", "host-allocation"]);
    assert!(!out.status.success() && says(&out).contains("nothing to accept"), "{}", says(&out));
    let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let text = std::fs::read_to_string(&cfg).unwrap();
    std::fs::write(
        &cfg,
        text.replace(
            "    edge_class: edge\n",
            "    edge_class: edge\n  - with: velmara\n    environment: zagros\n    site: alpha\n    edge_class: edge\n",
        ),
    )
    .unwrap();
    let inv = w.repo.join("ops/ansible/inventory/peering-edges.ini");
    let mut text = std::fs::read_to_string(&inv).unwrap();
    text.push_str("\n[velmara_edge]\nedge-v ansible_host=192.0.2.10\n");
    std::fs::write(&inv, text).unwrap();
    let gv = w.repo.join("ops/ansible/group_vars/velmara_edge");
    std::fs::create_dir_all(&gv).unwrap();
    let templated = "peering_wg_interface: \"{{ velmara_if }}\"\n";
    std::fs::write(gv.join("peering.yml"), templated).unwrap();

    let (out, _) = w.run(&["plan", "hello-ally", "--accept", "host-allocation"]);
    assert!(out.status.success(), "{}", says(&out));
    let saved: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(w.work.join("plan.json")).unwrap()).unwrap();
    let accepted = &saved["accepted"][0];
    assert_eq!(accepted["check"], "host-allocation", "{saved}");
    assert!(
        accepted["detail"].as_str().unwrap().contains("wireguard interface of velmara/zagros"),
        "{saved}"
    );
    let plan = saved["hash"].as_str().unwrap().to_string();

    // The SKIP now reads differently: refused, naming both.
    std::fs::write(gv.join("peering.yml"), "peering_wg_interface: [wg-a, wg-b]\n").unwrap();
    let (out, _) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(all.contains("GB-188") && all.contains("not the SKIP the plan accepted"), "{all}");
    assert!(all.contains("is not a single value") && all.contains("is templated"), "{all}");

    // As accepted: deploy goes ahead.
    std::fs::write(gv.join("peering.yml"), templated).unwrap();
    let digest = reviewed_digest(&w, &plan);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
}

/// Not every peering declares `hosts:`: `goatbuilder federate allocate`
/// renders this peering's groups into its own `peering-<edge group>.ini`
/// beside the hand-written `peering-edges.ini`, which holds another peering.
/// The planner reads both, as the plays do, so the host-allocation row is not
/// SKIP and the plan and deploy reach the admission.
#[test]
fn a_peering_in_its_own_inventory_file_is_planned_and_deployed() {
    let w = world();
    let inv = w.repo.join("ops/ansible/inventory");
    std::fs::write(
        inv.join("peering-edges.ini"),
        "[velmara_edge]\nedge-9 ansible_host=192.0.2.90\n\n[velmara_core]\ncore-9 ansible_host=192.0.2.91\n",
    )
    .unwrap();
    std::fs::write(
        inv.join("peering-hello-ally_edge.ini"),
        "[peering_edges:children]\nhello-ally_edge\n\n[hello-ally_edge]\nedge-1 ansible_host=192.0.2.10\n\n\
         [peering_cores:children]\nhello-ally_core\n\n[hello-ally_core]\ncore-1 ansible_host=192.0.2.11\n",
    )
    .unwrap();
    let plan = ready(&w, true);
    let saved: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(w.work.join("plan.json")).unwrap()).unwrap();
    let row = saved["readiness"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["check"] == "host-allocation")
        .cloned()
        .unwrap();
    assert_eq!(row["outcome"], "PASS", "{row}");
    let digest = reviewed_digest(&w, &plan);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    assert_eq!(w.state()["phases"]["10"]["outcome"], "passed");
}

/// A core that keeps no committed slot list (no
/// `group_vars/<env>_hosts/zenoh-lazy-storage.yml`) needs no slot registry and
/// no FED_SLOT_CHECK=skip: the check is NOT APPLICABLE, as preflight judges
/// it. A core that keeps one still needs its registry named (GB-194).
#[test]
fn the_slot_check_is_not_applicable_without_lazy_slot_storage() {
    let w = world();
    let plan = ready(&w, true);
    let run = |extra: &[&str]| {
        let out = w
            .command(extra)
            .env_remove("FED_SLOT_CHECK")
            .output()
            .unwrap();
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap_or_default();
        (out, v)
    };
    // The slot list exists: the registry must be named, and nothing is placed.
    let anchors = w
        .repo
        .join("ops/ansible/group_vars/zagros_hosts/zenoh-lazy-storage.yml");
    std::fs::create_dir_all(anchors.parent().unwrap()).unwrap();
    std::fs::write(&anchors, "zenoh_lazy_storage_slots: []\n").unwrap();
    let (out, v) = run(&["deploy", "hello-ally", "--approve-plan", &plan, "--review-in-pr"]);
    assert!(
        rows(&v, "failed")
            .iter()
            .any(|d| d.starts_with("GB-194") && d.contains("FED_SLOT_REGISTRY_DB")),
        "{}",
        says(&out)
    );
    // No slot list: the summary and its digest, then the approved admission
    // with the slot check NOT APPLICABLE.
    std::fs::remove_file(&anchors).unwrap();
    let (out, _) = run(&["deploy", "hello-ally", "--approve-plan", &plan, "--review-in-pr"]);
    assert!(out.status.success(), "{}", says(&out));
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    let digest = review
        .split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string();
    let (out, v) = run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        rows(&v, "slots").iter().any(|d| d.starts_with("NOT APPLICABLE")
            && d.contains("zagros_hosts/zenoh-lazy-storage.yml")),
        "{}",
        says(&out)
    );
    assert!(w.log().contains("restart"), "{}", w.log());
}

/// A core the goat-zenoh role deploys: its declarations in the stand-in
/// repository (the role's defaults, the fleet pin and its play, the core
/// router's inventory group and group_vars), and an `ansible` that reads and
/// writes a stand-in core host under `<root>/remote`. Returns that bin dir.
fn role_core(w: &World) -> std::path::PathBuf {
    let r = w.root.path();
    let a = w.repo.join("ops/ansible");
    federate_world::write(&a.join("roles/goat-zenoh/defaults/main.yml"), "zenoh_router_image: \"x\"\nzenoh_stack: \"{{ site_id }}-zenoh\"   # a shared role must not name a goatnet\ngoat_zenoh_acl_org_path: \"/etc/{{ zenoh_stack }}/acl-org-fragment.json5\"\nzenoh_sovereign_peerings: []\n");
    federate_world::write(&a.join("zenoh-deploy.yml"), "- hosts: \"{{ target | mandatory }}\"\n  roles: [goat-zenoh]\n");
    federate_world::write(&w.repo.join("ops/pins/fleet-pins.yaml"), "components:\n  zenoh-router:\n    var: zenoh_router_image\n    deploy_playbook: zenoh-deploy.yml\n");
    federate_world::write(&a.join("inventory/core-router.ini"), "[core_router]\nxaa-core ansible_host=192.0.2.11 ansible_user=goat\n");
    federate_world::write(&a.join("group_vars/core_router/zenoh.yml"), "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: xaa\n");
    let org = std::fs::read_to_string(r.join("core/org.json5")).unwrap();
    federate_world::write(&r.join("remote/etc/xaa-zenoh/acl-org-fragment.json5"), &org);
    let bin = r.join("role-bin");
    federate_world::exe(
        &bin.join("ansible"),
        &format!(
            "#!/bin/sh\necho \"ansible $*\" >> '{log}'\nwhile [ $# -gt 0 ]; do case $1 in -m) m=$2; shift;; -a) a=$2; shift;; esac; shift; done\nsrc=$(echo \"$a\" | sed 's/.*src=\\([^ ]*\\).*/\\1/'); dest=$(echo \"$a\" | sed 's/.*dest=\\([^ ]*\\).*/\\1/')\ncase $m in *fetch) cp '{rem}'\"$src\" \"$dest\";; *copy) mkdir -p \"$(dirname '{rem}'\"$dest\")\"; cp \"$src\" '{rem}'\"$dest\";; esac\n",
            log = w.log.display(),
            rem = r.join("remote").display()
        ),
    );
    bin
}

#[test]
fn a_role_core_is_admitted_through_the_roles_play_and_its_fragment_on_the_host() {
    let w = world();
    let bin = role_core(&w);
    let plan = ready(&w, true);
    let role_run = |extra: &[&str]| {
        let mut c = w.command(extra);
        for k in ["FED_CORE_ACL_ORG", "FED_CORE_ACL_SEED", "FED_CORE_ACL_OUT", "FED_CORE_DRY_RUN", "FED_CORE_RESTART"] {
            c.env_remove(k);
        }
        c.env("PATH", format!("{}:{}", bin.display(), std::env::var("PATH").unwrap()));
        let out = c.output().unwrap();
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap_or_default();
        (out, v)
    };
    let (out, _) = role_run(&["deploy", "hello-ally", "--approve-plan", &plan, "--review-in-pr"]);
    assert!(out.status.success(), "{}", says(&out));
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    assert!(
        review.contains("/etc/xaa-zenoh/acl-org-fragment.json5 on [core_router]")
            && review.contains("zenoh-deploy.yml on [core_router] in inventory/core-router.ini (site_id xaa)"),
        "{review}"
    );
    let remote = w.root.path().join("remote/etc/xaa-zenoh/acl-org-fragment.json5");
    assert!(!std::fs::read_to_string(&remote).unwrap().contains("fed-w-xab"), "nothing on the core changed before approval");
    let digest = review.split("--approve-admission ").nth(1).unwrap().split_whitespace().next().unwrap().to_string();
    w.clear_log();
    let (out, v) = role_run(&["deploy", "hello-ally", "--approve-plan", &plan, "--approve-admission", &digest]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    let placed = std::fs::read_to_string(&remote).unwrap();
    assert!(placed.contains("fed-w-xab") && placed.contains("vendor-a") && placed.contains("fed-w-xac"), "merged on the host, every other block kept: {placed}");
    let log = w.log();
    let (fetch, copy, dry, play) = (
        log.find("ansible.builtin.fetch").unwrap(),
        log.find("ansible.builtin.copy").unwrap(),
        log.find("play --diff").unwrap(),
        log.find("play zenoh-deploy.yml").unwrap(),
    );
    assert!(fetch < copy && copy < dry && dry < play, "fetch, place, dry run, restart: {log}");
    // The core's admission in the role's own declarations, from the fragment's subject.
    let peerings = std::fs::read_to_string(w.repo.join("ops/ansible/group_vars/core_router/peerings.yml")).unwrap();
    let doc: serde_yaml::Value = serde_yaml::from_str(&peerings).unwrap();
    assert_eq!(doc["zenoh_sovereign_peerings"][0]["sovereign"], "xab", "{peerings}");
    assert_eq!(doc["zenoh_sovereign_peerings"][0]["cn"], "fed.xab.xaa.01", "{peerings}");
    assert!(review.contains("peerings.yml  ->"), "the summary names it: {review}");
}

/// On a goat-zenoh role core, admission places phase 8's router leaf where the
/// role reads it (`goat_leaf`: the controller's state directory), with no
/// FED_CORE_CERT or FED_CORE_KEY, and restarts the core through the role's play.
#[test]
fn on_a_role_core_the_router_leaf_goes_where_the_role_reads_it() {
    let w = world();
    let real = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    for (rel, text) in [
        ("ops/ansible/roles/goat-zenoh/defaults/main.yml", "zenoh_router_image: \"x\"\n".to_string()),
        ("ops/ansible/zenoh-deploy.yml", "- hosts: \"{{ target | mandatory }}\"\n".into()),
        ("ops/pins/fleet-pins.yaml", "components:\n  zenoh-router:\n    var: zenoh_router_image\n    deploy_playbook: zenoh-deploy.yml\n".into()),
        ("ops/ansible/inventory/core-router.ini", "[core_router]\nzagros-core ansible_host=192.0.2.10 ansible_user=goat\n".into()),
        ("ops/ansible/group_vars/core_router/zenoh.yml", "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: zagros\n".into()),
        ("ops/ansible/filter_plugins/goat_leaf.py", std::fs::read_to_string(real.join("ops/ansible/filter_plugins/goat_leaf.py")).unwrap()),
    ] {
        let f = w.repo.join(rel);
        std::fs::create_dir_all(f.parent().unwrap()).unwrap();
        std::fs::write(f, text).unwrap();
    }
    let plan = ready(&w, true);
    let run = |extra: &[&str]| {
        let mut args = vec!["deploy", "hello-ally", "--approve-plan", &plan];
        args.extend_from_slice(extra);
        let out = w
            .command(&args)
            .env_remove("FED_CORE_RESTART")
            .env_remove("FED_CORE_DRY_RUN")
            .output()
            .unwrap();
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap_or_default();
        (out, v)
    };
    let (out, _) = run(&["--review-in-pr"]);
    assert!(out.status.success(), "{}", says(&out));
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    let leaves = w.root.path().join(".goat/state/zagros-leaves");
    assert!(
        review.contains(&leaves.join("router-cert.pem").display().to_string()),
        "the summary names where the leaf goes: {review}"
    );
    let digest = review
        .split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string();
    let (out, _) = run(&["--approve-admission", &digest]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(
        std::fs::read(leaves.join("router-cert.pem")).unwrap(),
        std::fs::read(w.work.join("pki/core.pem")).unwrap()
    );
    assert_eq!(
        std::fs::read(leaves.join("router-key.pem")).unwrap(),
        std::fs::read(w.work.join("pki/core-key.pem")).unwrap()
    );
    assert!(w.log().contains("play zenoh-deploy.yml"), "{}", w.log());
}

/// Item 1b of the key-rotation design: phase 10 by the command makes no
/// change when the admission it would make is the one already placed and
/// restarted, and every file on the core is byte for byte what it would
/// place. A later run of phase 10 whose inputs changed and whose placement
/// did not (a leaf the edge presents replaced, the core leaf not) then
/// places nothing and restarts nothing.
/// A file changed on the core, or an admission that failed to restart, is
/// admitted again.
#[test]
fn an_admission_already_in_place_byte_for_byte_places_nothing_and_restarts_nothing() {
    let w = world();
    let plan = ready(&w, true);
    let digest = reviewed_digest(&w, &plan);
    let deploy = [
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ];
    let restarts = |w: &World| w.log().lines().filter(|l| *l == "restart").count();
    w.clear_log();
    let (out, _) = w.run(&deploy);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(restarts(&w), 1, "{}", w.log());
    let cfg = w.root.path().join("core/config.json5");
    let placed = std::fs::read(&cfg).unwrap();
    let backups = |w: &World| {
        walk(&w.work.join("admission"))
            .iter()
            .filter(|p| p.to_string_lossy().contains("/backup/"))
            .count()
    };
    let backed_up = backups(&w);

    // An input of phase 10 changes and nothing it places does: a leaf the
    // edge presents is replaced (a leaf rotation without a core leaf), so a
    // new plan is made and phase 10 runs again. The core is left as it is.
    std::fs::write(w.work.join("pki/peering-outward.pem"), "a rotated leaf\n").unwrap();
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan2 = plan_hash(&w);
    assert_ne!(plan2, plan);
    w.clear_log();
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan2,
        "--review-in-pr",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    assert_eq!(restarts(&w), 0, "the core restarted again: {}", w.log());
    assert!(!w.log().contains("dry-run"), "{}", w.log());
    assert!(
        rows(&v, "unchanged")
            .iter()
            .any(|d| d.contains("nothing placed, nothing restarted")),
        "{}",
        says(&out)
    );
    assert_eq!(std::fs::read(&cfg).unwrap(), placed);
    assert_eq!(
        backups(&w),
        backed_up,
        "a backup was taken of an unchanged file"
    );

    // A file on the core changed by hand, and phase 10 run again: the
    // admission is not in place, so it is approved and restarted again.
    std::fs::write(&cfg, b"{}\n").unwrap();
    std::fs::write(w.work.join("pki/peering-outward.pem"), "rotated again\n").unwrap();
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan2 = plan_hash(&w);
    w.clear_log();
    let (_, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan2,
        "--confirm",
    ]);
    let digest3 = admission_digest(&v);
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan2,
        "--approve-admission",
        &digest3,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(restarts(&w), 1, "{}", w.log());
    assert_eq!(std::fs::read(&cfg).unwrap(), placed);
}

/// An admission whose restart failed is not in place, even with every file
/// placed: the next run restarts.
#[test]
fn an_admission_whose_restart_failed_is_restarted_by_the_next_run() {
    let w = world();
    let plan = ready(&w, true);
    let out = w
        .command(&["deploy", "hello-ally", "--approve-plan", &plan, "--confirm"])
        .env("FED_CORE_RESTART", "exit 4")
        .output()
        .unwrap();
    let digest = admission_digest(&serde_json::from_slice(&out.stdout).unwrap());
    let failed = |w: &World| {
        w.command(&[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ])
        .env("FED_CORE_RESTART", "exit 4")
        .output()
        .unwrap()
    };
    assert!(says(&failed(&w)).contains("GB-196"));
    let again = failed(&w);
    assert!(
        says(&again).contains("GB-196"),
        "the restart is tried again: {}",
        says(&again)
    );
}

/// `party`'s package as v2 announcing `next` as its next CA, signed again with
/// the committed test seed.
fn package_v2_next(party: &str, fp: &str, next: &str) -> Vec<u8> {
    use base64::Engine;
    use goat_federation::json::{canonical, parse_document, JVal};
    let b = federate_world::resigned(party, fp);
    let JVal::Obj(mut top) = parse_document(&b).unwrap().without_member("signature") else {
        panic!()
    };
    for (k, v) in top.iter_mut() {
        if k == "spec" {
            *v = JVal::Str("federation-package/v2".into());
        }
        if let (true, JVal::Obj(id)) = (k == "identity", v) {
            id.push(("ca_fingerprint_next".into(), JVal::Str(next.into())));
        }
    }
    let hex = federate_world::seed_hex(party);
    let seed: [u8; 32] = (0..32)
        .map(|i| u8::from_str_radix(&hex[2 * i..2 * i + 2], 16).unwrap())
        .collect::<Vec<u8>>()
        .try_into()
        .unwrap();
    let sk = ed25519_dalek::SigningKey::from_bytes(&seed);
    let sig = ed25519_dalek::Signer::sign(&sk, canonical(&JVal::Obj(top.clone())).as_bytes());
    top.push((
        "signature".into(),
        JVal::Str(base64::engine::general_purpose::STANDARD.encode(sig.to_bytes())),
    ));
    canonical(&JVal::Obj(top)).into_bytes()
}

/// ADR 1242: a partner's CA set, once phase 5 confirms it and the agreement
/// names it, is admitted as a set: their CA file holds one certificate per
/// fingerprint the agreement names for them, and that file is what admission
/// places for the edge. Until then (step P4) a confirmed next CA was trusted
/// nowhere.
#[test]
fn a_confirmed_next_ca_set_is_admitted_with_one_certificate_per_fingerprint() {
    let w = world();
    let fp = sha256_hex(b"fake-ca-der");
    let next = sha256_hex(b"fake-next-ca-der");
    let pem = |d: &[u8]| {
        format!(
            "-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n",
            federate_world::b64(d)
        )
    };
    std::fs::write(
        w.work.join("theirs.canonical.json"),
        package_v2_next("xab", &fp, &next),
    )
    .unwrap();
    // Next CA first: the order in the file is not the order in the agreement.
    let set = pem(b"fake-next-ca-der") + &pem(b"fake-ca-der");
    std::fs::write(w.work.join("theirs-ca.pem"), &set).unwrap();
    // The agreement as v2 composes it: their party names its next CA.
    let ag = w.root.path().join("fake/agreement.json");
    let text = std::fs::read_to_string(&ag)
        .unwrap()
        .replace("federation-agreement/v1", "federation-agreement/v2")
        .replace(
            &format!(r#""ca_fingerprint":"{fp}""#),
            &format!(r#""ca_fingerprint":"{fp}","ca_fingerprint_next":"{next}""#),
        );
    std::fs::write(&ag, text).unwrap();
    let digest = sha256_file(&ag);
    let key = public_b64("xab");
    let (out, v) = w.run(&[
        "hello-ally",
        "--to",
        "9",
        "--partner-key",
        &key,
        "--partner-ca-fingerprint",
        &fp,
        "--partner-ca-fingerprint",
        &next,
        "--agreement-digest",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(
        phases_run(&v),
        [1, 2, 3, 4, 5, 6, 7, 8, 9],
        "{}",
        says(&out)
    );
    let st = w.state();
    assert!(
        st["confirmations"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["kind"] == "keys"
                && c["values"]["partner_ca_fingerprint_next"] == next.as_str()),
        "phase 5 confirmed their next CA: {st}"
    );
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);

    let digest = reviewed_digest(&w, &plan);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    assert_eq!(
        std::fs::read_to_string(w.root.path().join("edge/partner-ca.pem")).unwrap(),
        set,
        "their CA set is placed for the edge as confirmed"
    );
}

/// A CA this peering distrusted is not admitted, even in a set phase 5
/// confirmed before the record named it.
#[test]
fn admission_refuses_a_set_naming_a_ca_this_peering_distrusted() {
    let w = world();
    let fp = sha256_hex(b"fake-ca-der");
    let next = sha256_hex(b"fake-next-ca-der");
    let pem = |d: &[u8]| {
        format!(
            "-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n",
            federate_world::b64(d)
        )
    };
    std::fs::write(w.work.join("theirs.canonical.json"), package_v2_next("xab", &fp, &next)).unwrap();
    std::fs::write(w.work.join("theirs-ca.pem"), pem(b"fake-ca-der") + &pem(b"fake-next-ca-der")).unwrap();
    let ag = w.root.path().join("fake/agreement.json");
    let text = std::fs::read_to_string(&ag)
        .unwrap()
        .replace("federation-agreement/v1", "federation-agreement/v2")
        .replace(
            &format!(r#""ca_fingerprint":"{fp}""#),
            &format!(r#""ca_fingerprint":"{fp}","ca_fingerprint_next":"{next}""#),
        );
    std::fs::write(&ag, text).unwrap();
    let digest = sha256_file(&ag);
    let key = public_b64("xab");
    // The record's place is an input of the plan, so every run is given it.
    let rec = w.root.path().join("ca-state/xab-ca-rotation.json");
    let run = |args: &[&str]| w.command(args).env("FED_CA_ROTATION_RECORD", &rec).output().unwrap();
    let out = run(&[
        "hello-ally", "--to", "9", "--partner-key", &key, "--partner-ca-fingerprint", &fp,
        "--partner-ca-fingerprint", &next, "--agreement-digest", &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let out = run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);
    let out = run(&["deploy", "hello-ally", "--approve-plan", &plan, "--review-in-pr"]);
    assert!(out.status.success(), "{}", says(&out));
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    let reviewed = review.split("--approve-admission ").nth(1).unwrap().split_whitespace().next().unwrap().to_string();
    // The record, outside the working folder, now names their next CA as distrusted.
    std::fs::create_dir_all(rec.parent().unwrap()).unwrap();
    std::fs::write(
        &rec,
        format!(
            r#"{{"schema":"goatbuilder.ca-rotation/v1","stage":"retired","current":"{}","partner_retired":[{{"fingerprint":"{next}","at":"2026-11-15T00:00:00Z"}}]}}"#,
            sha256_hex(b"our-ca-der")
        ),
    )
    .unwrap();
    let out = run(&["deploy", "hello-ally", "--approve-plan", &plan, "--approve-admission", &reviewed]);
    let t = says(&out);
    assert!(!out.status.success(), "{t}");
    assert!(t.contains("GB-319") && t.contains(&next), "{t}");
    assert!(!w.root.path().join("edge/partner-ca.pem").exists(), "nothing is placed for the edge");
}

/// A partner package still waiting unconfirmed when the run reaches phase 14
/// is named again in phase 14's summary: the last row of the run after the
/// phase, and phase 14's journaled detail, so a run that reaches the end does
/// not leave it buried in a middle row.
#[test]
fn a_package_still_waiting_at_phase_14_is_named_in_its_summary() {
    let w = world();
    let plan = ready(&w, true);
    let digest = reviewed_digest(&w, &plan);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    let fp = sha256_hex(b"fake-ca-der");
    let new = federate_world::resigned_with_transport(
        "xab",
        &fp,
        Some("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="),
    );
    std::fs::write(w.work.join("theirs.incoming.json"), &new).unwrap();
    let waiting = sha256_hex(&new);
    let (out, v) = w.run(&["test", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [14], "{}", says(&out));
    let checks = v["checks"].as_array().unwrap();
    let banner = checks
        .iter()
        .position(|c| c["name"] == "phase" && c["detail"].as_str().unwrap_or("").starts_with("=== Phase 14 "))
        .expect("phase 14 ran");
    let last_warn = checks
        .iter()
        .rposition(|c| c["name"] == "warn")
        .expect("a warning row");
    assert!(last_warn > banner, "the warning comes after phase 14: {}", says(&out));
    let d = checks[last_warn]["detail"].as_str().unwrap();
    assert!(
        d.contains("phase 14") && d.contains(&waiting) && d.contains("--accept-partner-package"),
        "{d}"
    );
    assert!(
        checks[last_warn + 1..].iter().all(|c| c["name"] == "journal"),
        "it is the run's last row: {}",
        says(&out)
    );
    let st = w.state();
    let detail = st["phases"]["14"]["detail"].as_str().unwrap_or_default();
    assert!(
        detail.contains("waiting and not confirmed") && detail.contains(&waiting),
        "phase 14's journaled summary names it: {}",
        st["phases"]["14"]
    );
}

/// A real CA certificate (rcgen) with this common name, as PEM.
fn real_ca(cn: &str) -> String {
    let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
    p.distinguished_name.push(rcgen::DnType::CommonName, cn);
    p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    p.self_signed(&key).unwrap().pem()
}

fn der_of(pem: &str) -> Vec<u8> {
    use base64::Engine;
    let b64: String = pem.lines().filter(|l| !l.starts_with("-----")).collect();
    base64::engine::general_purpose::STANDARD.decode(b64).unwrap()
}

/// ADR 1242 decision 4: the admission summary names every
/// certificate the placed partner CA file holds, in the file's order, each
/// with its role, subject, fingerprint and validity; the approval binds to
/// that list, so a file holding the set in another order (or anything else)
/// is refused at placement and nothing is placed.
#[test]
fn the_review_names_every_certificate_placed_and_a_different_file_is_refused() {
    let w = world();
    let (cur, next) = (real_ca("xab current CA"), real_ca("xab next CA"));
    let (fp, nfp) = (sha256_hex(&der_of(&cur)), sha256_hex(&der_of(&next)));
    std::fs::write(w.work.join("theirs.canonical.json"), package_v2_next("xab", &fp, &nfp)).unwrap();
    std::fs::write(w.work.join("theirs-ca.pem"), format!("{next}{cur}")).unwrap();
    let ag = w.root.path().join("fake/agreement.json");
    let old_fp = sha256_hex(b"fake-ca-der");
    let text = std::fs::read_to_string(&ag)
        .unwrap()
        .replace("federation-agreement/v1", "federation-agreement/v2")
        .replace(
            &format!(r#""ca_fingerprint":"{old_fp}""#),
            &format!(r#""ca_fingerprint":"{fp}","ca_fingerprint_next":"{nfp}""#),
        );
    std::fs::write(&ag, text).unwrap();
    let agreement = sha256_file(&ag);
    let key = public_b64("xab");
    let (out, _) = w.run(&[
        "hello-ally", "--to", "9", "--partner-key", &key,
        "--partner-ca-fingerprint", &fp, "--partner-ca-fingerprint", &nfp,
        "--agreement-digest", &agreement,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);
    let digest = reviewed_digest(&w, &plan);
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    let (n, c) = (
        review.find("xab next CA").expect("the next CA is named"),
        review.find("xab current CA").expect("the current CA is named"),
    );
    assert!(n < c, "in the file's order: {review}");
    // Each certificate's entry: from its "their CA <n> of 2" line to the next.
    let at = |n: usize| review.find(&format!("their CA {n} of 2")).expect("an entry per certificate");
    let (one, two) = (at(1), at(2));
    let end = review[two..].find("our core").map(|i| two + i).unwrap_or(review.len());
    let entries: Vec<String> = [&review[one..two], &review[two..end]]
        .iter()
        .map(|e| e.trim_start_matches("their CA ").replace(' ', "").to_lowercase())
        .collect();
    for (n, (role, f)) in [("next", &nfp), ("current", &fp)].into_iter().enumerate() {
        let hex = f.trim_start_matches("sha256:");
        let e = &entries[n];
        assert!(
            e.starts_with(&format!("{}of2,{role}", n + 1)) && e.contains(hex) && e.contains("valid"),
            "entry {} is the {role} CA with its fingerprint and validity: {review}",
            n + 1
        );
    }
    assert!(review.contains("valid"), "{review}");
    assert!(!review.contains("(the one the agreement names)"), "no single-CA wording: {review}");

    // The same set in the other order: not what was reviewed, so refused.
    std::fs::write(w.work.join("theirs-ca.pem"), format!("{cur}{next}")).unwrap();
    let (out, _) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan, "--approve-admission", &digest]);
    let all = says(&out);
    assert!(!out.status.success() && all.contains("GB-194") && all.contains("something changed since it was approved"), "refused as not what was approved: {all}");
    assert!(
        !w.root.path().join("edge/partner-ca.pem").exists(),
        "a file other than the one reviewed is not placed: {all}"
    );
}

/// The edge's partner CA file is written from the certificates admission's
/// check read, in standard form.
#[test]
fn the_edge_partner_ca_file_is_written_from_the_certificates_the_check_read() {
    let w = world();
    ready(&w, true);
    let theirs = w.work.join("theirs-ca.pem");
    let standard = std::fs::read_to_string(&theirs).unwrap();
    assert!(!standard.contains('\r'), "the stand-in's file is in standard form: {standard}");
    std::fs::write(&theirs, format!("\r\n{}", standard.replace('\n', "\r\n"))).unwrap();
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);
    let digest = reviewed_digest(&w, &plan);
    let (out, _) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan, "--approve-admission", &digest]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(
        std::fs::read_to_string(w.root.path().join("edge/partner-ca.pem")).unwrap(),
        standard,
        "the partner CA file on the edge is the certificates read, in standard form"
    );
}
