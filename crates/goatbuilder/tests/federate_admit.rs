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

/// The digest to approve, from the fix line of the stop or refusal that asks
/// for it (GB-197 with --review-in-pr, GB-630 without a terminal).
fn admission_digest(v: &serde_json::Value) -> String {
    let fix = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "stopped" || c["name"] == "failed")
        .filter_map(|c| c["fix"].as_str())
        .find(|f| f.contains("--approve-admission sha256:"))
        .expect("the stop names the digest")
        .to_string();
    fix.split("--approve-admission ")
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
    let (_, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--review-in-pr",
    ]);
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

/// Without a terminal and without --approve-admission, deploy says which value
/// it lacks (C4 round 3 stop S4): the summary of what our core would admit, its
/// digest, the review file, and the command that carries on, refused with
/// GB-630 and a non-zero exit, nothing on the core changed. The command it
/// names then admits and carries on through phase 13.
#[test]
fn without_a_terminal_deploy_names_the_admission_digest_and_refuses() {
    let w = world();
    let plan = ready(&w, true);
    let (out, v) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan]);
    let text = says(&out);
    assert_eq!(out.status.code(), Some(1), "{text}");
    assert_eq!(phases_run(&v), [10], "{text}");
    assert!(
        !rows(&v, "note").iter().any(|d| d.contains("OPERATOR STEP")),
        "not the by-hand stop: {text}"
    );
    let summary = rows(&v, "admission").join("\n");
    assert!(
        summary.contains("fed.xab.xaa.01") && summary.contains("Approval digest:"),
        "the summary is shown: {text}"
    );
    let failed = rows(&v, "failed");
    let refusal = failed
        .iter()
        .find(|d| d.starts_with("GB-630"))
        .unwrap_or_else(|| panic!("refused with GB-630: {text}"));
    let digest = refusal
        .split("by its digest, ")
        .nth(1)
        .and_then(|r| r.split(';').next())
        .unwrap()
        .to_string();
    assert!(digest.starts_with("sha256:"), "{refusal}");
    assert!(
        summary.contains(&format!("Approval digest:   {digest}")),
        "the refusal names the summary's digest: {text}"
    );
    let carry_on = format!("--approve-plan {plan} --approve-admission {digest} --yes");
    let fixes: Vec<&str> = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "failed")
        .filter_map(|c| c["fix"].as_str())
        .collect();
    assert!(
        fixes
            .iter()
            .any(|f| f.contains("goatbuilder federate deploy hello-ally") && f.contains(&carry_on)),
        "the fix names the command that carries on: {fixes:?}"
    );
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    assert!(review.contains(&carry_on), "{review}");
    assert!(
        !w.root.path().join("core/config.json5").exists(),
        "nothing on the core changed"
    );

    // --review-in-pr after it stages the same admission again and names the same digest.
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--review-in-pr",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let reviewed = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    assert!(reviewed.contains(&carry_on), "{reviewed}");

    // What the refusal and the review staged under <work>/admission/ is not
    // what the plan was made from (C4 round 3, O24): the command it named
    // passes the plan's recheck with no second plan, admits, and runs 11 to 13.
    assert_eq!(plan_hash(&w), plan, "plan.json is the one approved");
    let fix = fixes.iter().find(|f| f.contains(&carry_on)).unwrap();
    let named: Vec<&str> = fix
        .split("goatbuilder federate ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .collect();
    let (out, v) = w.run(&named);
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        rows(&v, "recheck")
            .iter()
            .any(|d| d.contains("no input changed")),
        "{}",
        says(&out)
    );
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    assert!(w.root.path().join("core/config.json5").exists());
}

/// Phase 6 without a terminal and without --agreement-digest compares nothing
/// (C4 round 3, O21). The run names the digest at phase 6, and deploy without
/// a terminal refuses with GB-194 before GB-630, naming the digest and the
/// command that compares it. That command, then the admission digest, carry
/// on through phase 13 on the same plan.
#[test]
fn without_a_terminal_an_uncompared_agreement_digest_is_named_with_its_command() {
    let w = world();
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
    let agreement = sha256_file(&w.root.path().join("fake/agreement.json"));
    let (out, v) = w.run(&["hello-ally", "--from", "6", "--to", "9"]);
    assert!(out.status.success(), "{}", says(&out));
    let compare = format!(
        "--work {} --from 6 --to 6 --agreement-digest {agreement} --yes",
        w.work.display()
    );
    assert!(
        rows(&v, "note")
            .iter()
            .any(|d| d.contains("is not compared with the partner yet")
                && d.contains("then run: goatbuilder federate hello-ally ")
                && d.ends_with(&compare)),
        "phase 6 names the digest and the command: {}",
        says(&out)
    );
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);

    let (out, v) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan]);
    let text = says(&out);
    assert_eq!(out.status.code(), Some(1), "{text}");
    assert!(
        rows(&v, "failed")
            .iter()
            .any(|d| d.starts_with("GB-194") && d.contains(&agreement)),
        "{text}"
    );
    assert!(!text.contains("GB-630"), "the agreement first: {text}");
    let fix = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "failed")
        .filter_map(|c| c["fix"].as_str())
        .next()
        .unwrap()
        .to_string();
    assert!(
        fix.contains("then run: goatbuilder federate hello-ally ") && fix.ends_with(&compare),
        "{fix}"
    );
    assert!(
        !w.root.path().join("core/config.json5").exists(),
        "nothing on the core changed"
    );

    let named: Vec<&str> = fix
        .split("goatbuilder federate ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .collect();
    let (out, _) = w.run(&named);
    assert!(out.status.success(), "{}", says(&out));
    let (out, v) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan]);
    assert!(says(&out).contains("GB-630"), "{}", says(&out));
    let digest = admission_digest(&v);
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

/// --no-confirm keeps the admission by hand: phase 10 stops for the operator.
#[test]
fn with_no_confirm_phase_10_stops_for_the_admission_by_hand() {
    let w = world();
    let plan = ready(&w, true);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--no-confirm",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10]);
    assert!(
        rows(&v, "note").iter().any(|d| d.contains("OPERATOR STEP")),
        "{}",
        says(&out)
    );
    // Without a terminal the command that carries on needs --yes too (GB-008).
    assert!(
        rows(&v, "note").iter().any(|d| d
            .starts_with("the command that carries on: goatbuilder federate deploy hello-ally")
            && d.ends_with(&format!("--approve-plan {plan} --from 11 --yes"))),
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
    py.env_clear().envs(federate_world::coverage::profile());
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
    let command = notes.iter().position(|d| {
        d.contains("goatbuilder federate deploy hello-ally") && d.contains("--approve-admission")
    });
    let by_hand = notes.iter().position(|d| d.contains("OPERATOR STEP"));
    assert!(command.is_some() && command < by_hand, "{}", says(&out));
    assert!(
        notes[by_hand.unwrap()].contains("by hand instead")
            && notes[by_hand.unwrap()].contains("--from 11"),
        "{}",
        says(&out)
    );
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
    assert_eq!(
        saved["verdict"], "READY, 1 check(s) not verified",
        "{saved}"
    );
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
    assert!(
        !out.status.success() && says(&out).contains("nothing to accept"),
        "{}",
        says(&out)
    );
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
        accepted["detail"]
            .as_str()
            .unwrap()
            .contains("wireguard interface of velmara/zagros"),
        "{saved}"
    );
    let plan = saved["hash"].as_str().unwrap().to_string();

    // The SKIP now reads differently: refused, naming both.
    std::fs::write(
        gv.join("peering.yml"),
        "peering_wg_interface: [wg-a, wg-b]\n",
    )
    .unwrap();
    let (out, _) = w.run(&["deploy", "hello-ally", "--approve-plan", &plan]);
    let all = says(&out);
    assert!(!out.status.success(), "{all}");
    assert!(
        all.contains("GB-188") && all.contains("not the SKIP the plan accepted"),
        "{all}"
    );
    assert!(
        all.contains("is not a single value") && all.contains("is templated"),
        "{all}"
    );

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
    let (out, v) = run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--review-in-pr",
    ]);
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
    let (out, _) = run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--review-in-pr",
    ]);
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
        rows(&v, "slots")
            .iter()
            .any(|d| d.starts_with("NOT APPLICABLE")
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
/// `ansible`, standing in on PATH for one module call on the core machine,
/// whose files are under `<root>/remote`: logs how it was called, and reads
/// the module's arguments as Ansible does (JSON, else `key=value` words,
/// where a later key wins).
const FAKE_ANSIBLE: &str = r##"#!/usr/bin/env python3
import json, os, shutil, sys
LOG, REM, ROOT = "{log}", "{rem}", "{root}"
a = sys.argv[1:]
with open(LOG, "a") as f:
    f.write("ansible " + " ".join(a) + "\n")
m, raw = a[a.index("-m") + 1], a[a.index("-a") + 1]
if raw.startswith("{"):
    args = json.loads(raw)
else:
    args = {}
    for w in raw.split():
        if "=" in w:
            k, v = w.split("=", 1)
            args[k] = v
def ok(d):
    print("xaa-core | SUCCESS => " + json.dumps(d))
if m.endswith("fetch"):
    shutil.copyfile(REM + args["src"], args["dest"])
elif m.endswith("copy"):
    os.makedirs(os.path.dirname(REM + args["dest"]), exist_ok=True)
    shutil.copyfile(args["src"], REM + args["dest"])
elif m.endswith("stat"):
    p = REM + args["path"]
    ok({"changed": False, "stat": {"exists": os.path.lexists(p), "islnk": os.path.islink(p)}})
elif m.endswith("find"):
    top = REM + args["paths"]
    links = [top] if os.path.islink(top) else []
    for d, ds, fs in os.walk(top):
        links += [os.path.join(d, x) for x in ds + fs if os.path.islink(os.path.join(d, x))]
    ok({"changed": False, "matched": len(links), "files": [{"path": x[len(REM):]} for x in links]})
elif m.endswith("command"):
    argv = args.get("argv") or raw.split()
    if argv[:2] != ["docker", "inspect"]:
        sys.exit(2)
    if not os.path.exists(ROOT + "/docker.json"):
        print("xaa-core | FAILED | rc=1 >>\nError: No such object")
        sys.exit(2)
    print("xaa-core | CHANGED | rc=0 >>")
    sys.stdout.write(open(ROOT + "/docker.json").read())
else:
    sys.exit(2)
"##;

fn role_core(w: &World) -> std::path::PathBuf {
    let r = w.root.path();
    let a = w.repo.join("ops/ansible");
    federate_world::write(&a.join("roles/goat-zenoh/defaults/main.yml"), "zenoh_router_image: \"x\"\nzenoh_stack: \"{{ site_id }}-zenoh\"   # a shared role must not name a goatnet\ngoat_zenoh_acl_org_path: \"/etc/{{ zenoh_stack }}/acl-org-fragment.json5\"\nzenoh_sovereign_peerings: []\n");
    federate_world::write(
        &a.join("zenoh-deploy.yml"),
        "- hosts: \"{{ target | mandatory }}\"\n  roles: [goat-zenoh]\n",
    );
    federate_world::write(&w.repo.join("ops/pins/fleet-pins.yaml"), "components:\n  zenoh-router:\n    var: zenoh_router_image\n    deploy_playbook: zenoh-deploy.yml\n");
    federate_world::write(
        &a.join("inventory/core-router.ini"),
        "[core_router]\nxaa-core ansible_host=192.0.2.11 ansible_user=goat\n",
    );
    federate_world::write(
        &a.join("group_vars/core_router/zenoh.yml"),
        "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: xaa\n",
    );
    let org = std::fs::read_to_string(r.join("core/org.json5")).unwrap();
    federate_world::write(&r.join("remote/etc/xaa-zenoh/acl-org-fragment.json5"), &org);
    let bin = r.join("role-bin");
    federate_world::exe(
        &bin.join("ansible"),
        &FAKE_ANSIBLE
            .replace("{log}", &w.log.display().to_string())
            .replace("{rem}", &r.join("remote").display().to_string())
            .replace("{root}", &r.display().to_string()),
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
        for k in [
            "FED_CORE_ACL_ORG",
            "FED_CORE_ACL_SEED",
            "FED_CORE_ACL_OUT",
            "FED_CORE_DRY_RUN",
            "FED_CORE_RESTART",
        ] {
            c.env_remove(k);
        }
        c.env(
            "PATH",
            format!("{}:{}", bin.display(), std::env::var("PATH").unwrap()),
        );
        let out = c.output().unwrap();
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap_or_default();
        (out, v)
    };
    let (out, _) = role_run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--review-in-pr",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    assert!(
        review.contains("/etc/xaa-zenoh/acl-org-fragment.json5 on [core_router]")
            && review.contains(
                "zenoh-deploy.yml on [core_router] in inventory/core-router.ini (site_id xaa)"
            ),
        "{review}"
    );
    let remote = w
        .root
        .path()
        .join("remote/etc/xaa-zenoh/acl-org-fragment.json5");
    assert!(
        !std::fs::read_to_string(&remote)
            .unwrap()
            .contains("fed-w-xab"),
        "nothing on the core changed before approval"
    );
    let digest = review
        .split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string();
    w.clear_log();
    let (out, v) = role_run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    let placed = std::fs::read_to_string(&remote).unwrap();
    assert!(
        placed.contains("fed-w-xab") && placed.contains("vendor-a") && placed.contains("fed-w-xac"),
        "merged on the host, every other block kept: {placed}"
    );
    let log = w.log();
    let (fetch, copy, dry, play) = (
        log.find("ansible.builtin.fetch").unwrap(),
        log.find("ansible.builtin.copy").unwrap(),
        log.find("play --diff").unwrap(),
        log.find("play zenoh-deploy.yml").unwrap(),
    );
    assert!(
        fetch < copy && copy < dry && dry < play,
        "fetch, place, dry run, restart: {log}"
    );
    // The core's admission in the role's own declarations, from the fragment's subject.
    let peerings = std::fs::read_to_string(
        w.repo
            .join("ops/ansible/group_vars/core_router/peerings.yml"),
    )
    .unwrap();
    let doc: serde_yaml::Value = serde_yaml::from_str(&peerings).unwrap();
    assert_eq!(
        doc["zenoh_sovereign_peerings"][0]["sovereign"], "xab",
        "{peerings}"
    );
    assert_eq!(
        doc["zenoh_sovereign_peerings"][0]["cn"], "fed.xab.xaa.01",
        "{peerings}"
    );
    assert!(
        review.contains("peerings.yml  ->"),
        "the summary names it: {review}"
    );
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

/// The goat-zenoh role's play, standing in for `ops/scripts/ansible-preflight.sh`
/// on a slot-pool core: `render <peerings source> <side>` prints a core
/// configuration built from a `zenoh_sovereign_peerings` list (a JSON
/// extra-variables file or a peerings.yml); as the play, a `--check` run
/// prints Ansible's output with the unified diff of that render against the
/// live configuration on the stand-in core host, and a deploy writes it there.
/// `<root>/mode` holds words that change the run: skip (a diff Ansible
/// skipped), none (a change and no diff printed), unrendered (the render task
/// skipped), otherpath (the render changes another file), churn / churn2 (the
/// operator subject's CN, the same in every run), churn-moves (that CN differs
/// between the run with extra variables and the one after placing), foreign
/// (xac's write rule widened), hide-cr / hide-ls / hide-ps (the operator
/// subject gains a CN behind a `//` comment that a carriage return, U+2028 or
/// U+2029 ends for the router), esc (the operator subject's CN list holds an
/// ESC byte inside a string), trustroot / compose (the play also changes the
/// extra trust roots or the compose file); `<root>/drift` widens xab's write
/// rule in the run after placing, `<root>/deploy-drift` in what the deploy
/// writes, `<root>/deploy-other` changes the operator subject's CN in what the
/// deploy writes. Lines are split at newlines only, as the configuration's own
/// lines are. Each run logs its colour settings and its tags. `<root>/bundle-drift`
/// appends `<root>/extra-ca.pem` to the core's CA bundle in the dry run after
/// placing, `<root>/bundle-drift-deploy` in the deploy.
const FAKE_ROLE: &str = r##"#!/usr/bin/env python3
import difflib, json, os, re, sys
ROOT, LOG, LIVE, PF = "{root}", "{log}", "{live}", "{pf}"
CFG = "/etc/xaa-zenoh/config.json5"

def log(s):
    with open(LOG, "a") as f:
        f.write(s + "\n")

def mode():
    try:
        return open(ROOT + "/mode").read().split()
    except OSError:
        return []

def yaml_list(path):
    try:
        text = open(path).read()
    except OSError:
        return []
    out, cur, key = [], None, None
    for l in text.splitlines():
        item = re.match(r"^ +- +(.*)$", l)
        if item and not re.match(r"^ *- +[a-z_]+:", l) and cur is not None and key and isinstance(cur.get(key), list):
            cur[key].append(item.group(1).strip().strip("'\""))
            continue
        m = re.match(r"^ *(- |  )([a-z_]+):\s*(.*)$", l)
        if not m:
            continue
        if m.group(1) == "- ":
            cur = {}
            out.append(cur)
        k, v = m.group(2), m.group(3).strip()
        if v.startswith("["):
            v = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        elif v == "":
            v = []
        else:
            v = v.strip("'\"")
        cur[k] = v
        key = k
    return out

def peers(src):
    if src.endswith(".json"):
        return json.load(open(src))["zenoh_sovereign_peerings"]
    return yaml_list(src)

def q(xs):
    return ", ".join('"%s"' % x for x in xs)

def transport(side):
    md = mode()
    ca = "/etc/xaa-zenoh/tls/ca-root-cert.pem"
    eps = '"tls/0.0.0.0:7447"'
    if side != "live" and "ca-elsewhere" in md:
        ca = "/etc/xaa-zenoh/other/ca.pem"
    if side != "live" and "endpoint-ca" in md:
        eps += ', "tls/192.0.2.9:7447#root_ca_certificate_file=/tmp/other-ca.pem"'
    mtls = "true"
    if side != "live" and "mtls-off" in md:
        mtls = "false"
    if side != "live" and "endpoint-mtls" in md:
        eps += ', "tls/192.0.2.9:7447#enable_mtls=false"'
    if side != "live" and "tcp-listen" in md:
        eps += ', "tcp/0.0.0.0:7449"'
    if side != "live" and "ws-listen" in md:
        eps += ', "ws/0.0.0.0:7450"'
    conn = ''
    if side != "live" and "tcp-connect" in md:
        conn = '  connect: {\n    endpoints: ["tcp/198.51.100.7:7447"],\n  },\n'
    return ('  listen: {\n    endpoints: [' + eps + '],\n  },\n' + conn + '  transport: {\n    link: {\n      tls: {\n'
            '        root_ca_certificate: "' + ca + '",\n        enable_mtls: ' + mtls + ',\n      },\n    },\n  },\n')

def render(ps, side):
    md = mode()
    op = "unassigned"
    if side != "live":
        if "churn" in md:
            op = "slot-assigned"
        if "churn2" in md:
            op = "slot-other"
        if "churn-moves" in md:
            op = "slot-a" if side == "vars" else "slot-b"
    ops = '["' + op + '"]'
    seps = {"hide-cr": "\r", "hide-ls": "\u2028", "hide-ps": "\u2029"}
    for k, sep in seps.items():
        if side != "live" and k in md:
            ops = '[\n          "' + op + '", // n' + sep + '"evil",\n        ]'
    if side != "live" and "esc" in md:
        ops = '["x\\\x1b[m", \'fed.xab.xaa.01\'], //"]'
    if side == "deployed" and os.path.exists(ROOT + "/deploy-other"):
        ops = '["slot-deployed"]'
    stores = rules = subjects = policies = ""
    for p in ps:
        s, rel, rp = p["sovereign"], p.get("release_key_exprs") or [], p.get("republisher_cn", "")
        w = ["from/%s/**" % s]
        if side == "placed" and s == "xab" and os.path.exists(ROOT + "/drift"):
            w.append("drift/**")
        if side == "deployed" and s == "xab" and os.path.exists(ROOT + "/deploy-drift"):
            w.append("tamper/**")
        if side != "live" and s == "xac" and "foreign" in md:
            w.append("from/xac/extra/**")
        stores += '        "sovereign_from_%s": {\n          key_expr: "from/%s/**",\n          time_to_live: 86400000,\n        },\n' % (s, s)
        def rule(i, k):
            return ('      {\n        id: "sovereign-%s%s",\n        messages: ["put", "delete"],\n        flows: ["ingress"],\n'
                    '        permission: "allow",\n        key_exprs: [%s],\n      },\n') % (s, i, q(k))
        rules += rule("-w", w) + rule("-w-interest", w)
        names = ["sovereign-%s-w" % s, "sovereign-%s-w-interest" % s]
        if rel:
            rules += rule("-r", rel) + rule("-r-interest", rel)
            names += ["sovereign-%s-r" % s, "sovereign-%s-r-interest" % s]
        subjects += '      {\n        id: "sovereign-%s",\n        cert_common_names: ["%s"],\n      },\n' % (s, p["cn"])
        policies += '      { rules: [%s], subjects: ["sovereign-%s"] },\n' % (q(names), s)
        if rp:
            subjects += '      // its republisher\n      {\n        id: "sovereign-%s-republisher",\n        cert_common_names: ["%s"],\n      },\n' % (s, rp)
    return ('// zenoh config (test render)\n{\n  plugins: {\n    storage_manager: {\n      storages: {\n'
            '        audit: {\n          key_expr: "ops/audit/**",\n        },\n' + stores +
            '      },\n    },\n  },\n' + transport(side) + '  access_control: {\n    enabled: true,\n    rules: [\n'
            '      {\n        id: "operator-w-ops",\n        messages: ["put"],\n        flows: ["ingress"],\n'
            '        permission: "allow",\n        key_exprs: ["ops/**"],\n      },\n' + rules +
            '    ],\n    subjects: [\n      {\n        id: "operator",\n        cert_common_names: ' + ops + ',\n      },\n'
            + subjects + '    ],\n    policies: [\n      { rules: ["operator-w-ops"], subjects: ["operator"] },\n'
            + policies + '    ],\n  },\n}\n')

a = sys.argv[1:]
if a and a[0] == "render":
    sys.stdout.write(render(peers(a[1]), a[2]))
    sys.exit(0)
log("play " + (a[-1] if a else ""))
log("colour %s %s" % (os.environ.get("ANSIBLE_NOCOLOR", "unset"), os.environ.get("ANSIBLE_FORCE_COLOR", "unset")))
log("tags %s" % (a[a.index("--tags") + 1] if "--tags" in a else "none"))
BUNDLE = os.path.join(os.path.dirname(LIVE), "tls", "ca-root-cert.pem")
COMPOSE = ROOT + "/remote/opt/xaa-zenoh/docker-compose.yml"
def drift_compose(flag):
    if os.path.exists(ROOT + "/" + flag):
        with open(COMPOSE, "a") as f:
            f.write("      - /srv/extra:/srv/extra\n")
def drift_link(flag):
    to = os.path.join(os.path.dirname(BUNDLE), "linked.pem")
    if os.path.exists(ROOT + "/" + flag) and not os.path.lexists(to):
        os.symlink("ca-root-cert.pem", to)
def drift_bundle(flag):
    if os.path.exists(ROOT + "/" + flag):
        with open(BUNDLE, "a") as f:
            f.write(open(ROOT + "/extra-ca.pem").read())
vars_ = None
for i, x in enumerate(a):
    if x == "-e" and i + 1 < len(a) and a[i + 1].startswith("@"):
        vars_ = a[i + 1][1:]
if "zenoh-deploy.yml" in a and "--check" in a:
    log("role dry run with vars" if vars_ else "role dry run")
    if not vars_:
        drift_bundle("bundle-drift")
        drift_compose("compose-drift")
        drift_link("link-drift")
    log("diff size " + os.environ.get("ANSIBLE_MAX_DIFF_SIZE", "unset"))
    md = mode()
    after = render(peers(vars_ or PF), "vars" if vars_ else "placed")
    before = open(LIVE).read()
    d = list(difflib.unified_diff(before.split("\n"), after.split("\n"), lineterm="", n=3))[2:]
    tmp = "+++ after: /tmp/ansible-local-%d/config.json5.j2" % os.getpid()
    out = ["PLAY [core_router] ****", "", "TASK [goat-zenoh : Deliver the goatnet's router leaf cert to host] ****",
           "--- before: /etc/xaa-zenoh/tls/router-cert.pem", "+++ after: /w/core.pem", "@@ -1 +1 @@", "-a", "+b", "",
           "changed: [xaa-core]", ""]
    if "trustroot" in md:
        out += ["TASK [goat-zenoh : Deliver repo-side extra trust roots to host] ****", "changed: [xaa-core] => (item=extra-ca.pem)", ""]
    if "compose" in md:
        out += ["TASK [goat-zenoh : Render zenoh docker-compose.yml] ****", "changed: [xaa-core]", ""]
    out += ["TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****"]
    if "unrendered" in md:
        out += ["skipping: [xaa-core]"]
    elif "skip" in md:
        out += ["diff skipped: source file size is greater than 104448", "changed: [xaa-core]"]
    elif "none" in md:
        out += ["changed: [xaa-core]"]
    elif "otherpath" in md:
        out += ["--- before: /etc/other/config.json5", tmp] + d + ["", "changed: [xaa-core]"]
    elif d:
        out += ["--- before: " + CFG, tmp] + d + ["", "changed: [xaa-core]"]
    else:
        out += ["ok: [xaa-core]"]
    out += ["", "RUNNING HANDLER [goat-zenoh : Restart zenoh router] ****", "changed: [xaa-core]", "", "PLAY RECAP ****"]
    sys.stdout.write("\n".join(out) + "\n")
elif "zenoh-deploy.yml" in a:
    drift_bundle("bundle-drift-deploy")
    drift_compose("compose-drift-deploy")
    md = mode()
    new = render(peers(PF), "deployed")
    changed = open(LIVE).read() != new
    with open(LIVE, "w") as f:
        f.write(new)
    # The role restarts the router when the render changes or admission asks
    # (goat_zenoh_admit_restart); "norestart" stands for a run that does not.
    ask = "goat_zenoh_admit_restart=true" in a
    owed = "goat_zenoh_restart_owed=true" in a
    log("deploy asks for the restart" if ask else "deploy without asking for the restart")
    out = ["PLAY [core_router] ****", "", "TASK [goat-zenoh : Render zenoh docker-compose.yml] ****",
           "changed: [xaa-core]" if "compose-changed" in md else "ok: [xaa-core]", ""]
    if (changed or ask) and owed:
        # goat_zenoh_restart_owed: the role marks the restart owed; phase 12's
        # joint restart (peering-republisher.yml, below) restarts the router.
        log("deploy owes the restart")
        open(ROOT + "/owed", "w").write("owed\n")
        out += ["RUNNING HANDLER [goat-zenoh : Restart zenoh router] ****", "skipping: [xaa-core]", "",
                "RUNNING HANDLER [goat-zenoh : Owe zenoh router restart] ****", "changed: [xaa-core]", ""]
    elif (changed or ask) and "norestart" not in md:
        n = int(re.search(r'"Id": "c([0-9]+)"', open(ROOT + "/docker.json").read()).group(1)) + 1
        with open(ROOT + "/docker.json", "w") as f:
            f.write('[{"Id": "c%d", "State": {"Running": %s, "StartedAt": "2026-12-04T00:00:0%dZ"}}]\n' % (n, "false" if "down" in md else "true", n))
        out += ["RUNNING HANDLER [goat-zenoh : Restart zenoh router] ****", "changed: [xaa-core]", ""]
        if "nowait" not in md:
            # The wait polls: a line per miss before its result.
            out += ["RUNNING HANDLER [goat-zenoh : Wait for zenoh router after restart] ****"]
            out += ["FAILED - RETRYING: [xaa-core]: Wait for zenoh router after restart (%d retries left)." % n for n in (60, 59)]
            out += ["fatal: [xaa-core]: FAILED! => {\"msg\": \"Status code was -1\"}" if "waitfatal" in md else "ok: [xaa-core]", ""]
    sys.stdout.write("\n".join(out + ["PLAY RECAP ****"]) + "\n")
elif "peering-republisher.yml" in a:
    md = mode()
    if "p12fail" in md:
        sys.exit(2)
    # The last play restarts what is owed: a restart keeps the container's id
    # and starts it again; "norestart" stands for one that did not happen.
    if os.path.exists(ROOT + "/owed") and "norestart" not in md:
        cur = open(ROOT + "/docker.json").read()
        cid = re.search(r'"Id": "(c[0-9]+)"', cur).group(1)
        n = open(LOG).read().count("joint restart of the owed core") + 1
        with open(ROOT + "/docker.json", "w") as f:
            f.write('[{"Id": "%s", "State": {"Running": %s, "StartedAt": "2026-12-04T01:00:%02dZ"}}]\n' % (cid, "false" if "down" in md else "true", n))
        os.remove(ROOT + "/owed")
        log("joint restart of the owed core")
"##;

/// `ansible-inventory`, standing in on PATH: logs how it was called, fails
/// when `<root>/inventory-fails` exists, and fails `--host` alone when
/// `<root>/host-fails` exists. `--list` prints each group's hosts
/// (host ranges such as `core[1:2]` expanded) and children; `--host` prints
/// the machine's plain variables from `group_vars/all`, the group_vars of
/// each group it is in (directly or through a child group), and
/// `host_vars/<machine>.yml`, in that order.
const FAKE_INVENTORY: &str = r##"#!/usr/bin/env python3
import glob, json, os, re, sys
with open("{log}", "a") as f:
    f.write("ansible-inventory " + " ".join(sys.argv[1:]) + " in " + os.getcwd() + "\n")
if os.path.exists("{root}/inventory-fails"):
    sys.exit(1)
if "--host" in sys.argv and os.path.exists("{root}/host-fails"):
    sys.exit(1)
a = sys.argv[1:]
inv = a[a.index("-i") + 1]

def expand(name):
    m = re.match(r"^(.*)\[([0-9]+):([0-9]+)\](.*)$", name)
    if not m:
        return [name]
    lo, hi, w = int(m.group(2)), int(m.group(3)), len(m.group(2))
    return ["%s%0*d%s" % (m.group(1), w, i, m.group(4)) for i in range(lo, hi + 1)]

hosts, children, cur, kind = {}, {}, None, None
for l in open(inv):
    l = l.strip()
    if not l or l.startswith(("#", ";")):
        continue
    if l.startswith("[") and l.endswith("]"):
        cur, _, kind = l[1:-1].partition(":")
        hosts.setdefault(cur, [])
        children.setdefault(cur, [])
    elif cur and kind == "children":
        children[cur].append(l.split()[0])
    elif cur and not kind:
        hosts[cur] += expand(l.split()[0])

def members(g):
    out = list(hosts.get(g, []))
    for c in children.get(g, []):
        out += [h for h in members(c) if h not in out]
    return out

if "--list" in a:
    print(json.dumps({g: {"hosts": hosts[g], "children": children[g]} for g in hosts}))
    sys.exit(0)
host = a[a.index("--host") + 1]
groups = [g for g in hosts if host in members(g)]
vals = {}
def load(p):
    last = None
    for l in open(p):
        l = l.rstrip("\n")
        item = re.match(r"^\s+-\s+(.*)$", l)
        if item and last is not None:
            vals[last].append(item.group(1).strip())
            continue
        last = None
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", l)
        if m and m.group(2).strip() == "[]":
            vals[m.group(1)] = []
        elif m and not m.group(2):
            last = m.group(1)
            vals[last] = []
        elif m and not m.group(2).startswith(("[", "{")):
            v = m.group(2).strip()
            if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            vals[m.group(1)] = v
for g in ["all"] + groups:
    for p in sorted(glob.glob("group_vars/%s.yml" % g) + glob.glob("group_vars/%s/*.yml" % g)):
        load(p)
for p in glob.glob("host_vars/%s.yml" % host):
    load(p)
print(json.dumps(vals))
"##;

/// A goat-zenoh role core in per-uuid-slot-pool mode: the role renders the
/// whole access control from its declarations, so no org fragment is on the
/// host. The role's play stands in as [`FAKE_ROLE`], `ansible-inventory` as
/// [`FAKE_INVENTORY`], and the core host holds a live configuration rendered
/// from the group's declared peerings ([`seed_live`]). Returns the stand-in
/// bin folder and the drift file.
fn slot_pool_core(w: &World) -> (std::path::PathBuf, std::path::PathBuf) {
    let bin = role_core(w);
    let r = w.root.path();
    let a = w.repo.join("ops/ansible");
    // No org fragment on the host: the role keeps none in this mode.
    std::fs::remove_file(r.join("remote/etc/xaa-zenoh/acl-org-fragment.json5")).unwrap();
    federate_world::write(&a.join("roles/goat-zenoh/defaults/main.yml"), "zenoh_router_image: \"x\"\nzenoh_stack: \"{{ site_id }}-zenoh\"\nzenoh_identity_model: \"per-vendor\"\ngoat_zenoh_config_path: \"/etc/{{ zenoh_stack }}/config.json5\"\ngoat_zenoh_acl_org_path: \"/etc/{{ zenoh_stack }}/acl-org-fragment.json5\"\ngoat_zenoh_tls_dir: \"/etc/{{ zenoh_stack }}/tls\"\ngoat_zenoh_extra_ca_paths: []\ngoat_zenoh_compose_path: \"/opt/{{ zenoh_stack }}/docker-compose.yml\"\nzenoh_sovereign_peerings: []\n");
    // The compose file the restart uses, mounting the configuration and the
    // TLS folder admission reads, and the router container it runs.
    federate_world::write(&r.join("remote/opt/xaa-zenoh/docker-compose.yml"), COMPOSE);
    federate_world::write(&r.join("docker.json"), &docker_json(1, true));
    // The leaf where the role reads it, declared for the group.
    federate_world::write(
        &a.join("group_vars/core_router/zenoh.yml"),
        &format!(
            "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: xaa\nzenoh_identity_model: per-uuid-slot-pool\nzenoh_router_leaf_cert_path: {}\nzenoh_router_leaf_key_path: {}\n",
            r.join("leaf/router-cert.pem").display(),
            r.join("leaf/router-key.pem").display()
        ),
    );
    // The CA bundle the router loads, on the core host: one root.
    federate_world::write(
        &r.join("remote/etc/xaa-zenoh/tls/ca-root-cert.pem"),
        &ca_pem("zagros-root"),
    );
    let fill = |t: &str| {
        t.replace("{root}", &r.display().to_string())
            .replace("{log}", &w.log.display().to_string())
            .replace(
                "{live}",
                &r.join("remote/etc/xaa-zenoh/config.json5")
                    .display()
                    .to_string(),
            )
            .replace(
                "{pf}",
                &a.join("group_vars/core_router/peerings.yml")
                    .display()
                    .to_string(),
            )
    };
    federate_world::exe(
        &w.repo.join("ops/scripts/ansible-preflight.sh"),
        &fill(FAKE_ROLE),
    );
    federate_world::exe(&bin.join("ansible-inventory"), &fill(FAKE_INVENTORY));
    // The wrapper every ansible call goes through, logging what it runs.
    federate_world::exe(
        &w.repo.join("ops/scripts/with-aws"),
        &fill("#!/bin/sh\nwhile [ \"$1\" != -- ]; do shift; done; shift; echo \"with-aws -> $*\" >> '{log}'; exec \"$@\"\n"),
    );
    seed_live(w, None);
    (bin, r.join("drift"))
}

/// The core host's compose file, as the role's template renders it (its
/// volumes written last, so a test can add one).
const COMPOSE: &str = "# Rendered by ops/ansible/roles/goat-zenoh/. Do not edit on host.\n\nservices:\n  xaa-zenoh-router:\n    image: ghcr.io/example-org/zenoh@sha256:00\n    container_name: xaa-zenoh-router\n    labels:\n      org.goat.component: zenoh-core\n    restart: unless-stopped\n    ulimits:\n      nofile:\n        soft: 1048576\n        hard: 1048576\n    deploy:\n      resources:\n        limits:\n          cpus: \"6.0\"\n          memory: \"4G\"\n        reservations:\n          memory: \"512M\"\n    command:\n      - --config\n      - /etc/zenoh/config.json5\n    environment:\n      RUST_LOG: \"info\"\n      ZENOH_RUNTIME: \"(rx: (worker_threads: 8))\"\n    ports:\n      - \"192.0.2.11:7447:7447\"\n      - \"127.0.0.1:8000:8000\"\n    healthcheck:\n      test: [\"CMD\", \"wget\", \"-qO-\", \"http://127.0.0.1:8000/@/local/router/config\"]\n      interval: 30s\n      timeout: 5s\n      retries: 3\n      start_period: 180s\n    volumes:\n      - \"/etc/xaa-zenoh/config.json5:/etc/zenoh/config.json5:ro\"\n      - \"/opt/xaa-zenoh/plugins:/opt/zenoh/plugins:ro\"\n      - \"/etc/xaa-zenoh/tls:/etc/xaa-zenoh/tls:ro\"\n      - \"/var/lib/xaa-zenoh/rocksdb:/var/lib/xaa-zenoh/rocksdb\"\n";

/// `docker inspect` of the router container, the `n`th one created.
fn docker_json(n: u32, running: bool) -> String {
    format!("[{{\"Id\": \"c{n}\", \"State\": {{\"Running\": {running}, \"StartedAt\": \"2026-12-04T00:00:0{n}Z\"}}}}]\n")
}

/// A self-signed CA certificate, as PEM, named `cn`.
fn ca_pem(cn: &str) -> String {
    let mut p = rcgen::CertificateParams::new(Vec::<String>::new()).unwrap();
    p.distinguished_name.push(rcgen::DnType::CommonName, cn);
    p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    let k = rcgen::KeyPair::generate().unwrap();
    p.self_signed(&k).unwrap().pem()
}

/// The core host's live configuration: the stand-in role's render of
/// `peerings` (a peerings.yml text), else of the group's declared peerings.yml.
fn seed_live(w: &World, peerings: Option<&str>) {
    let r = w.root.path();
    let src = match peerings {
        Some(t) => {
            let f = r.join("live-peerings.yml");
            federate_world::write(&f, t);
            f
        }
        None => w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml"),
    };
    let out = std::process::Command::new("python3")
        .arg(w.repo.join("ops/scripts/ansible-preflight.sh"))
        .args(["render", &src.display().to_string(), "live"])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    federate_world::write(
        &r.join("remote/etc/xaa-zenoh/config.json5"),
        &String::from_utf8(out.stdout).unwrap(),
    );
}

fn declare(w: &World, peerings: &str) {
    federate_world::write(
        &w.repo
            .join("ops/ansible/group_vars/core_router/peerings.yml"),
        peerings,
    );
}

/// The fragment `goat federate apply` renders for xab when the agreement
/// offers it `release` (our wire names) and our republisher `rp_cn` reads
/// `rp_release` (crates/goat-federation render.rs, the same ids and shape).
fn full_fragment(release: &[&str], rp_cn: &str, rp_release: &[&str]) -> String {
    let rule = |id: &str, keys: &[&str]| {
        let k: String = keys
            .iter()
            .map(|k| format!("          \"{k}\",\n"))
            .collect();
        format!("      {{\n        id: \"{id}\",\n        messages: [\"put\", \"delete\"],\n        flows: [\"egress\"],\n        permission: \"allow\",\n        key_exprs: [\n{k}        ],\n      }},\n")
    };
    format!(
        "// GENERATED\n##ACL-ORG-REGION storages\n##ACL-ORG-REGION write-rules\n{}{}{}{}{}{}{}{}##ACL-ORG-REGION subjects\n      {{\n        id: \"fed-xab\",\n        cert_common_names: [\"fed.xab.xaa.01\"],\n      }},\n      {{\n        id: \"fed-rp-xab\",\n        cert_common_names: [\"{rp_cn}\"],\n      }},\n##ACL-ORG-REGION policies\n",
        rule("fed-w-xab", &["from/xab/**"]),
        rule("fed-w-interest-xab", &["from/xab/**"]),
        rule("fed-r-xab", release),
        rule("fed-r-interest-xab", &["from/xaa/**"]),
        rule("fed-rp-r-xab", rp_release),
        rule("fed-rp-r-interest-xab", rp_release),
        rule("fed-rp-w-xab", release),
        rule("fed-rp-w-interest-xab", &["from/xaa/**"]),
    )
}

/// Phase 9 again with `fragment` as apply's output, and a new plan.
fn refragment(w: &World, fragment: &str) -> String {
    federate_world::write(&w.root.path().join("fake/fragment.json5"), fragment);
    let (out, _) = w.run(&["hello-ally", "--from", "9", "--to", "9"]);
    assert!(out.status.success(), "{}", says(&out));
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    plan_hash(w)
}

/// How the journal confirms the admission placed (`<work>/state.json`).
fn journal_text(w: &World) -> String {
    let v: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(w.work.join("state.json")).unwrap_or_default(),
    )
    .unwrap_or_default();
    v["confirmations"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|c| c["kind"] == "admission-placed")
        .map(|c| c["how"].as_str().unwrap_or("").to_string())
        .collect::<Vec<_>>()
        .join("\n")
}

fn role_run(w: &World, bin: &Path, extra: &[&str]) -> (std::process::Output, serde_json::Value) {
    role_run_env(w, bin, extra, &[])
}

fn role_run_env(
    w: &World,
    bin: &Path,
    extra: &[&str],
    env: &[(&str, &Path)],
) -> (std::process::Output, serde_json::Value) {
    let mut c = w.command(extra);
    for k in [
        "FED_CORE_ACL_ORG",
        "FED_CORE_ACL_SEED",
        "FED_CORE_ACL_OUT",
        "FED_CORE_DRY_RUN",
        "FED_CORE_RESTART",
    ] {
        c.env_remove(k);
    }
    for (k, v) in env {
        c.env(k, v);
    }
    c.env(
        "PATH",
        format!("{}:{}", bin.display(), std::env::var("PATH").unwrap()),
    );
    let out = c.output().unwrap();
    let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap_or_default();
    (out, v)
}

fn digest_of(w: &World) -> String {
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    review
        .split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string()
}

fn review(w: &World, bin: &Path, plan: &str) -> (std::process::Output, String) {
    let (out, _) = role_run(
        w,
        bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            plan,
            "--review-in-pr",
        ],
    );
    let text = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap_or_default();
    (out, text)
}

/// Issue 1921: on a slot-pool role core phase 10 fetches no org fragment
/// (there is none) and places none. The summary shows, as the rules our core
/// will load, the partner's entries of the core configuration as the role's
/// dry run renders them with this admission's zenoh_sovereign_peerings, read
/// against the live configuration fetched from the core host; the approval
/// binds those entries. The entry is then placed, the dry run repeated and
/// the role's play restarts the router.
#[test]
fn a_slot_pool_role_core_shows_the_roles_dry_run_as_the_rules_and_needs_no_org_fragment() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    w.clear_log();
    let (out, review) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    for k in [
        "rule sovereign-xab-w (added)",
        "rule sovereign-xab-w-interest (added)",
        "subject sovereign-xab (added): {\"id\":\"sovereign-xab\",\"cert_common_names\":[\"fed.xab.xaa.01\"]}",
        r#"policy ["sovereign-xab"] -> ["sovereign-xab-w","sovereign-xab-w-interest"] (added)"#,
        "storage sovereign_from_xab (added)",
    ] {
        assert!(review.contains(k), "{k}: {review}");
    }
    assert!(review.contains("changes 5 of xab's entries"), "{review}");
    assert!(
        review.contains("+        cert_common_names: [\"fed.xab.xaa.01\"],"),
        "the diff is shown: {review}"
    );
    assert!(
        review.contains(": 0 entry(ies), applied by this restart, not this partner's"),
        "{review}"
    );
    let kept: Vec<_> = walk(&w.work.join("admission"))
        .into_iter()
        .filter(|p| p.ends_with("role-dry-run-approved.diff"))
        .collect();
    assert_eq!(kept.len(), 1, "{kept:?}");
    let diff = std::fs::read_to_string(&kept[0]).unwrap();
    assert!(
        diff.starts_with("--- before: /etc/xaa-zenoh/config.json5\n+++ after\n@@ "),
        "only the configuration's diff: {diff}"
    );
    assert!(
        !review.contains("router-cert.pem\n+++"),
        "another file's diff is not the rules: {review}"
    );
    assert!(
        review.contains("The agreement's access-control fragment (the rules agreed with the partner; this core\n  does not load it")
            && review.contains("fed-w-xab"),
        "the agreement's fragment, labelled as the agreed rules: {review}"
    );
    assert!(
        !review.contains("acl-org-fragment.json5"),
        "no org fragment is staged or placed: {review}"
    );
    let log = w.log();
    assert!(
        log.contains("ansible.builtin.fetch -a {\"src\":\"/etc/xaa-zenoh/config.json5\""),
        "the live configuration is read: {log}"
    );
    assert!(
        !log.contains("acl-org-fragment") && !log.contains("ansible.builtin.copy"),
        "nothing else fetched, nothing copied: {log}"
    );
    assert!(
        log.contains(&format!(
            "ansible-inventory -i inventory/core-router.ini --playbook-dir . --host xaa-core in {}",
            std::fs::canonicalize(w.repo.join("ops/ansible"))
                .unwrap()
                .display()
        )),
        "the mode comes from the inventory, from ops/ansible: {log}"
    );
    assert!(log.contains("role dry run with vars"), "{log}");
    assert!(
        log.contains("diff size 16777216") && !log.contains("diff size unset"),
        "Ansible's diff size limit is raised: {log}"
    );
    assert!(
        !log.contains("play zenoh-deploy.yml"),
        "nothing restarted before approval: {log}"
    );
    assert!(
        !w.repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists(),
        "nothing placed before approval"
    );
    // The extra variables hold the list alone, never a key.
    let vars: Vec<_> = walk(&w.work.join("admission"))
        .into_iter()
        .filter(|p| p.ends_with("role-dry-run-vars.json"))
        .collect();
    let v: serde_json::Value = serde_json::from_slice(&std::fs::read(&vars[0]).unwrap()).unwrap();
    assert_eq!(
        v,
        serde_json::json!({"zenoh_sovereign_peerings": [{"sovereign": "xab", "cn": "fed.xab.xaa.01"}]})
    );
    // The same inputs give the same digest.
    let digest = digest_of(&w);
    let (out, again) = self::review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        again.contains(&format!("--approve-admission {digest}")),
        "{again}"
    );

    w.clear_log();
    let (out, v) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(phases_run(&v), [10, 11, 12, 13], "{}", says(&out));
    let log = w.log();
    let (pre, post, restart) = (
        log.find("role dry run with vars").unwrap(),
        log.find("role dry run\n").unwrap(),
        log.find("play zenoh-deploy.yml").unwrap(),
    );
    assert!(
        pre < post && post < restart,
        "dry run with the entry, placed, dry run, restart: {log}"
    );
    let peerings = std::fs::read_to_string(
        w.repo
            .join("ops/ansible/group_vars/core_router/peerings.yml"),
    )
    .unwrap();
    assert!(
        peerings.contains("sovereign: xab") && peerings.contains("cn: fed.xab.xaa.01"),
        "{peerings}"
    );
    assert!(
        rows(&v, "dry-run")
            .iter()
            .any(|d| d.contains("exactly as approved")),
        "{}",
        says(&out)
    );
}

/// The dry run after placing changes this partner's entries otherwise than
/// the one approved (a declaration changed meanwhile): nothing restarts, the
/// entry placed is taken back, and so is the router leaf.
#[test]
fn a_slot_pool_dry_run_that_differs_from_the_approved_one_restarts_nothing() {
    let w = world();
    let (bin, drift) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (cert, key) = (
        w.root.path().join("leaf/router-cert.pem"),
        w.root.path().join("leaf/router-key.pem"),
    );
    federate_world::write(&cert, "the leaf before\n");
    federate_world::write(&key, "the key before\n");
    let env: [(&str, &Path); 2] = [("FED_CORE_CERT", &cert), ("FED_CORE_KEY", &key)];
    let (out, _) = role_run_env(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--review-in-pr",
        ],
        &env,
    );
    assert!(out.status.success(), "{}", says(&out));
    let digest = digest_of(&w);
    std::fs::write(&drift, "").unwrap();
    w.clear_log();
    let (out, _) = role_run_env(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
        &env,
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-195")
            && says(&out).contains("otherwise than the dry run that was approved"),
        "{}",
        says(&out)
    );
    assert!(
        !w.log().contains("play zenoh-deploy.yml"),
        "nothing restarted: {}",
        w.log()
    );
    assert!(
        !w.repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists(),
        "the entry placed is taken back"
    );
    assert_ne!(
        std::fs::read(w.work.join("pki/core.pem")).unwrap(),
        b"the leaf before\n",
        "admission would place another leaf"
    );
    assert_eq!(
        std::fs::read_to_string(&cert).unwrap(),
        "the leaf before\n",
        "the router leaf is put back"
    );
    assert_eq!(
        std::fs::read_to_string(&key).unwrap(),
        "the key before\n",
        "its key is put back"
    );
}

/// A dry run whose diff of the core configuration cannot be read (Ansible
/// skipped it, the render reports a change and prints none, the render task
/// was skipped, or the render changes another file) is refused before
/// approval, and nothing is placed.
#[test]
fn a_slot_pool_dry_run_that_shows_no_rules_is_refused_before_anything_is_placed() {
    for (mode, why) in [
        ("skip", "diff skipped"),
        ("none", "printed no diff"),
        ("unrendered", "skipped rendering"),
        ("otherpath", "/etc/other/config.json5"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(w.root.path().join("mode"), mode).unwrap();
        let plan = ready(&w, true);
        w.clear_log();
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{mode}: {}", says(&out));
        assert!(
            says(&out).contains("GB-195") && says(&out).contains(why),
            "{mode}: {}",
            says(&out)
        );
        assert!(
            !w.repo
                .join("ops/ansible/group_vars/core_router/peerings.yml")
                .exists(),
            "{mode}: nothing placed"
        );
        assert!(
            !w.log().contains("play zenoh-deploy.yml"),
            "{mode}: nothing restarted: {}",
            w.log()
        );
    }
}

/// Another change than the partner's (the operator subject's CN here, as a
/// portal's slot assignment would be) is shown and counted, labelled as
/// applied by the restart, and its digest is part of the approval digest:
/// another set of other changes needs another approval, both when the
/// approval is given by flag and after placing.
#[test]
fn a_slot_pool_approval_binds_this_partners_entries_and_checks_the_other_changes() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let set = |m: &str| std::fs::write(w.root.path().join("mode"), m).unwrap();
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let base = digest_of(&w);
    set("churn");
    let (out, text) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        text.contains(": 1 entry(ies), applied by this restart, not this partner's"),
        "{text}"
    );
    assert!(
        text.contains("    subject operator (changed)"),
        "the other change is shown: {text}"
    );
    assert!(
        text.contains("+        cert_common_names: [\"slot-assigned\"],"),
        "and its diff: {text}"
    );
    let churn = digest_of(&w);
    assert_ne!(churn, base, "the other changes are in the approval digest");
    // What the summary showed changed before the approval: refused.
    set("churn2");
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &churn,
        ],
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-194")
            && says(&out).contains("is not the digest of what would be admitted now"),
        "{}",
        says(&out)
    );
    assert!(!w
        .repo
        .join("ops/ansible/group_vars/core_router/peerings.yml")
        .exists());
    // It changes between the dry run approved and the one after placing:
    // refused, and taken back.
    set("churn-moves");
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let moves = digest_of(&w);
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &moves,
        ],
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-195")
            && says(&out).contains("otherwise than the dry run that was approved"),
        "{}",
        says(&out)
    );
    assert!(!w
        .repo
        .join("ops/ansible/group_vars/core_router/peerings.yml")
        .exists());
    // The same change shown and applied: admitted.
    set("churn");
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let (out, v) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &churn,
        ],
    );
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        rows(&v, "dry-run")
            .iter()
            .any(|d| d.contains("exactly as approved")),
        "{}",
        says(&out)
    );
    assert!(w.log().contains("play zenoh-deploy.yml"), "{}", w.log());
}

/// ADV1: the partner's release set lives in its -r rules, whose key_exprs line
/// names no sovereign. A re-admission that changes it is the partner's change:
/// shown, bound (another release set, another digest), and admitted.
#[test]
fn a_partners_release_set_is_bound_wherever_its_lines_are() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    seed_live(&w, Some("zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n  release_key_exprs: [from/xaa/rel-old/**]\n"));
    ready(&w, true);
    let mut digests = Vec::new();
    let mut plan = String::new();
    for rel in ["rel-a", "rel-b"] {
        let wire = format!("from/xaa/{rel}/**");
        plan = refragment(
            &w,
            &full_fragment(&[&wire], "fed.xaa.xab.republisher.01", &["release/all/**"]),
        );
        let (out, text) = review(&w, &bin, &plan);
        assert!(out.status.success(), "{rel}: {}", says(&out));
        assert!(
            text.contains("rule sovereign-xab-r (changed)")
                && text.contains(&format!("from/xaa/{rel}/**")),
            "{rel}: {text}"
        );
        assert!(
            text.contains(": 0 entry(ies), applied by this restart"),
            "{rel}: not another change: {text}"
        );
        digests.push(digest_of(&w));
    }
    assert_ne!(digests[0], digests[1], "the release set is bound");
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digests[1],
        ],
    );
    assert!(out.status.success(), "{}", says(&out));
}

/// ADV2: the partner's republisher subject's CN is the partner's entry too.
#[test]
fn a_partners_republisher_cn_is_bound() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    seed_live(&w, Some("zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n  republisher_cn: fed.xaa.xab.republisher.01\n"));
    ready(&w, true);
    let mut digests = Vec::new();
    for n in ["02", "03"] {
        let plan = refragment(
            &w,
            &full_fragment(
                &["from/xaa/all/**"],
                &format!("fed.xaa.xab.republisher.{n}"),
                &["release/all/**"],
            ),
        );
        let (out, text) = review(&w, &bin, &plan);
        assert!(out.status.success(), "{n}: {}", says(&out));
        assert!(
            text.contains("subject sovereign-xab-republisher (changed)"),
            "{n}: {text}"
        );
        digests.push(digest_of(&w));
    }
    assert_ne!(digests[0], digests[1], "the republisher CN is bound");
}

/// Phase 10 writes this partner's whole entry from the agreement's fragment,
/// starting from what phases 9 and 10 really leave (no entry, or the entry
/// with only sovereign and cn): the partner's read rules, where its interest
/// may reach, and our outbound republisher's subject and read rule. Without
/// them the role renders only the partner's write rules and nothing crosses
/// towards it.
#[test]
fn admission_writes_the_whole_entry_from_the_fragment() {
    for before in [
        None,
        Some("zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        federate_world::write(
            &w.root.path().join("fake/fragment.json5"),
            &full_fragment(
                &["from/xaa/all/**", "from/xaa/xab/**"],
                "fed.xaa.xab.republisher.01",
                &["release/all/**", "release/xab/**"],
            ),
        );
        if let Some(b) = before {
            declare(&w, b);
        }
        let plan = ready(&w, true);
        let (out, text) = review(&w, &bin, &plan);
        assert!(out.status.success(), "{before:?}: {}", says(&out));
        for shown in ["rule sovereign-xab-r", "from/xaa/xab/**"] {
            assert!(
                text.contains(shown),
                "{before:?}: the review shows {shown}: {text}"
            );
        }
        let digest = digest_of(&w);
        let (out, _) = role_run(
            &w,
            &bin,
            &[
                "deploy",
                "hello-ally",
                "--approve-plan",
                &plan,
                "--approve-admission",
                &digest,
            ],
        );
        assert!(out.status.success(), "{before:?}: {}", says(&out));
        let peerings = std::fs::read_to_string(
            w.repo
                .join("ops/ansible/group_vars/core_router/peerings.yml"),
        )
        .unwrap();
        let doc: serde_yaml::Value = serde_yaml::from_str(&peerings).unwrap();
        let l = doc["zenoh_sovereign_peerings"].as_sequence().unwrap();
        assert_eq!(l.len(), 1, "{peerings}");
        let e = &l[0];
        let strs = |k: &str| -> Vec<String> {
            e[k].as_sequence()
                .map(|s| {
                    s.iter()
                        .filter_map(|v| v.as_str().map(String::from))
                        .collect()
                })
                .unwrap_or_default()
        };
        assert_eq!(
            (e["sovereign"].as_str(), e["cn"].as_str()),
            (Some("xab"), Some("fed.xab.xaa.01")),
            "{peerings}"
        );
        assert_eq!(
            strs("release_key_exprs"),
            ["from/xaa/all/**", "from/xaa/xab/**"],
            "{peerings}"
        );
        assert_eq!(
            strs("release_interest_key_exprs"),
            ["from/xaa/**"],
            "{peerings}"
        );
        assert_eq!(
            e["republisher_cn"].as_str(),
            Some("fed.xaa.xab.republisher.01"),
            "{peerings}"
        );
        assert_eq!(
            strs("republisher_release_key_exprs"),
            ["release/all/**", "release/xab/**"],
            "{peerings}"
        );
    }
}

/// Another sovereign's entries that differ between the live configuration
/// and the render are another admission's change: refused, by name, whatever
/// line of the entry changes.
#[test]
fn another_sovereigns_pending_change_is_refused_by_name() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    declare(
        &w,
        "zenoh_sovereign_peerings:\n- sovereign: xac\n  cn: fed.xac.xaa.01\n",
    );
    seed_live(&w, None);
    std::fs::write(w.root.path().join("mode"), "foreign").unwrap();
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-195")
            && says(&out).contains("rules of xac")
            && says(&out).contains("another admission's change"),
        "{}",
        says(&out)
    );
    let declared = std::fs::read_to_string(
        w.repo
            .join("ops/ansible/group_vars/core_router/peerings.yml"),
    )
    .unwrap();
    assert!(!declared.contains("xab"), "nothing placed: {declared}");
}

/// ADV3 and ADV4: a sovereign id outside 2 to 16 of a-z, 0-9 and '-' (an
/// uppercase one), or a CN with any other character (a JSON5 escape that
/// loads as another sovereign's CN), is refused before the dry run.
#[test]
fn a_bad_sovereign_id_or_cn_in_the_peerings_is_refused() {
    for (decl, bad) in [
        (
            "zenoh_sovereign_peerings:\n- sovereign: Xac\n  cn: fed.xac.xaa.01\n",
            "'Xac'",
        ),
        (
            "zenoh_sovereign_peerings:\n- sovereign: xac\n  cn: 'fed\\u002exab.xaa.01'\n",
            "u002exab.xaa.01",
        ),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        declare(&w, decl);
        let plan = ready(&w, true);
        w.clear_log();
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{bad}: {}", says(&out));
        assert!(
            says(&out).contains("GB-194") && says(&out).contains(bad),
            "{bad}: {}",
            says(&out)
        );
        assert!(
            !w.log().contains("role dry run"),
            "{bad}: refused before the dry run: {}",
            w.log()
        );
    }
}

/// A slot-pool role core renders its whole configuration from the role, so
/// FED_CORE_ACL_SEED and FED_CORE_ACL_OUT are refused; and its group must
/// hold exactly the one machine whose dry run is shown, also when only
/// another machine resolves to slot-pool mode.
#[test]
fn a_slot_pool_core_refuses_an_acl_seed_or_out_and_more_than_one_machine() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    // (Either alone is refused before this, as on any core: they are set together.)
    let (seed, out_cfg) = (
        w.root.path().join("seed.json5"),
        w.root.path().join("out/config.json5"),
    );
    federate_world::write(&seed, "{}\n");
    w.clear_log();
    let (out, _) = role_run_env(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--review-in-pr",
        ],
        &[("FED_CORE_ACL_SEED", &seed), ("FED_CORE_ACL_OUT", &out_cfg)],
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-194")
            && says(&out).contains("unset FED_CORE_ACL_SEED and FED_CORE_ACL_OUT"),
        "{}",
        says(&out)
    );
    assert!(
        !w.log().contains("role dry run"),
        "refused before the dry run: {}",
        w.log()
    );
    // Two machines; the group's files say per-vendor, the second machine's
    // host_vars say slot-pool.
    let a = w.repo.join("ops/ansible");
    federate_world::write(&a.join("inventory/core-router.ini"), "[core_router]\nxaa-core ansible_host=192.0.2.11 ansible_user=goat\nxaa-core2 ansible_host=192.0.2.12 ansible_user=goat\n");
    federate_world::write(
        &a.join("group_vars/core_router/zenoh.yml"),
        "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: xaa\n",
    );
    federate_world::write(
        &a.join("host_vars/xaa-core2.yml"),
        "zenoh_identity_model: per-uuid-slot-pool\n",
    );
    w.clear_log();
    let (out, _) = review(&w, &bin, &plan);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-236") && says(&out).contains("holds 2 machines"),
        "{}",
        says(&out)
    );
    assert!(
        w.log().contains("--host xaa-core2"),
        "each machine is asked: {}",
        w.log()
    );
    assert!(
        !w.log().contains("role dry run"),
        "no dry run on two machines: {}",
        w.log()
    );
}

/// A `//` comment ends at a carriage return, U+2028 or U+2029 for the
/// router's JSON5 reader, so a CN behind one is loaded. A configuration that
/// holds such a character, on either side of the dry run, is refused before
/// anything is placed, whatever this parser would read.
#[test]
fn a_line_terminator_the_router_reads_inside_a_comment_is_refused() {
    for (mode, code) in [
        ("hide-cr", "U+000D"),
        ("hide-ls", "U+2028"),
        ("hide-ps", "U+2029"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(w.root.path().join("mode"), mode).unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{mode}: {}", says(&out));
        assert!(
            says(&out).contains("GB-195") && says(&out).contains(code),
            "{mode}: {}",
            says(&out)
        );
        assert!(
            !w.repo
                .join("ops/ansible/group_vars/core_router/peerings.yml")
                .exists(),
            "{mode}: nothing placed"
        );
    }
}

/// The role renders each key expression raw between quotes, so one holding a
/// quote, a backslash, whitespace, a control character or anything outside
/// ASCII could add key expressions the approval never shows. Such a value,
/// or a key-expression list that is not a list, is refused by entry before
/// the dry run.
#[test]
fn a_key_expression_outside_the_key_expression_characters_is_refused() {
    for (decl, field) in [
        ("zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n  release_key_exprs: ['a\", \"**\", \"c']\n", "release_key_exprs"),
        ("zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n  release_interest_key_exprs: ['from/xaa/a b/**']\n", "release_interest_key_exprs"),
        ("zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n  republisher_cn: fed.xaa.xab.republisher.01\n  republisher_release_key_exprs: ['from/xaa/\\\\x/**']\n", "republisher_release_key_exprs"),
        ("zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n  release_key_exprs: from/xaa/**\n", "release_key_exprs"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        declare(&w, decl);
        let plan = ready(&w, true);
        w.clear_log();
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{field}: {}", says(&out));
        assert!(says(&out).contains("GB-194") && says(&out).contains(field) && says(&out).contains("xab"), "{field}: {}", says(&out));
        assert!(!w.log().contains("role dry run"), "{field}: refused before the dry run: {}", w.log());
    }
}

/// After the restart the live configuration is read again: the partner's
/// entries must be the ones approved. When they are not, the run says the
/// core restarted and does not hold what was approved, naming the entries.
#[test]
fn after_the_restart_the_core_must_hold_the_partners_entries_as_approved() {
    for tamper in [false, true] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(out.status.success(), "{}", says(&out));
        let digest = digest_of(&w);
        if tamper {
            std::fs::write(w.root.path().join("deploy-drift"), "").unwrap();
        }
        w.clear_log();
        let (out, v) = role_run(
            &w,
            &bin,
            &[
                "deploy",
                "hello-ally",
                "--approve-plan",
                &plan,
                "--approve-admission",
                &digest,
            ],
        );
        let log = w.log();
        let restart = log.find("play zenoh-deploy.yml").expect("restarted");
        assert!(
            log[restart..]
                .contains("ansible.builtin.fetch -a {\"src\":\"/etc/xaa-zenoh/config.json5\""),
            "read again after the restart: {log}"
        );
        if tamper {
            assert!(!out.status.success(), "{}", says(&out));
            assert!(
                says(&out).contains("GB-196")
                    && says(&out).contains("restarted, but")
                    && says(&out).contains("rule sovereign-xab-w"),
                "{}",
                says(&out)
            );
            assert!(
                w.repo
                    .join("ops/ansible/group_vars/core_router/peerings.yml")
                    .exists(),
                "nothing is said to be put back"
            );
        } else {
            assert!(out.status.success(), "{}", says(&out));
            assert!(
                rows(&v, "live")
                    .iter()
                    .any(|d| d
                        .contains("holds the render approved and read after placing, every entry")),
                "{}",
                says(&out)
            );
        }
    }
}

/// The core group's machines are counted as Ansible lists them: a host range
/// and a child group's machines count.
#[test]
fn the_core_groups_machines_are_counted_as_ansible_inventory_lists_them() {
    for ini in [
        "[core_router]\nxaa-core[1:2] ansible_user=goat\n",
        "[core_router]\nxaa-core ansible_host=192.0.2.11 ansible_user=goat\n[core_router:children]\ncore_extra\n[core_extra]\nxaa-core9 ansible_host=192.0.2.19 ansible_user=goat\n",
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        federate_world::write(&w.repo.join("ops/ansible/inventory/core-router.ini"), ini);
        let plan = ready(&w, true);
        w.clear_log();
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{ini}: {}", says(&out));
        assert!(says(&out).contains("GB-236") && says(&out).contains("holds 2 machines"), "{ini}: {}", says(&out));
        assert!(w.log().contains("ansible-inventory -i inventory/core-router.ini --playbook-dir . --list"), "{ini}: {}", w.log());
        assert!(!w.log().contains("role dry run"), "{ini}: {}", w.log());
    }
}

/// Every ansible call admission makes runs with colour off, so no escape
/// sequence is ever taken out of a diff; a control byte in a diff (an ESC
/// inside a configuration string, which the router reads as part of the
/// string) is refused, never edited away.
#[test]
fn an_escape_byte_in_the_render_is_refused_and_ansible_runs_without_colour() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    std::fs::write(w.root.path().join("mode"), "esc").unwrap();
    let plan = ready(&w, true);
    w.clear_log();
    let one = Path::new("1");
    let (out, _) = role_run_env(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--review-in-pr",
        ],
        &[("ANSIBLE_FORCE_COLOR", one)],
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-195") && says(&out).contains("U+001B"),
        "{}",
        says(&out)
    );
    assert!(
        w.log().contains("colour 1 0"),
        "colour off, forced colour off: {}",
        w.log()
    );
    assert!(
        !w.repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists(),
        "nothing placed"
    );
}

/// The restart runs the whole play. Its dry run may change the render and
/// the router leaf admission places, nothing else: a trust root or the
/// compose file it would also change is refused, naming the task.
#[test]
fn a_dry_run_that_changes_more_than_the_render_and_the_leaf_is_refused() {
    for (mode, task) in [
        ("trustroot", "Deliver repo-side extra trust roots to host"),
        ("compose", "Render zenoh docker-compose.yml"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(w.root.path().join("mode"), mode).unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{mode}: {}", says(&out));
        assert!(
            says(&out).contains("GB-195") && says(&out).contains(task),
            "{mode}: {}",
            says(&out)
        );
        assert!(
            !w.repo
                .join("ops/ansible/group_vars/core_router/peerings.yml")
                .exists(),
            "{mode}: nothing placed"
        );
    }
}

/// The read-back after the restart compares the whole configuration with the
/// render approved: an entry outside the partner's reach that differs is
/// reported too.
#[test]
fn after_the_restart_the_whole_configuration_must_be_the_approved_render() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let digest = digest_of(&w);
    std::fs::write(w.root.path().join("deploy-other"), "").unwrap();
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-196") && says(&out).contains("subject operator"),
        "{}",
        says(&out)
    );
}

/// The other changes are part of the approval digest: another set of other
/// changes gives another digest, and an approval of the earlier one is
/// refused.
#[test]
fn another_set_of_other_changes_needs_another_approval() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let set = |m: &str| std::fs::write(w.root.path().join("mode"), m).unwrap();
    set("churn");
    let (out, text) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert!(text.contains("Other changes:     sha256:"), "{text}");
    let first = digest_of(&w);
    set("churn2");
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert_ne!(
        digest_of(&w),
        first,
        "a --review-in-pr run with other changes gives another digest"
    );
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &first,
        ],
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(says(&out).contains("GB-194"), "{}", says(&out));
    assert!(!w.log().contains("play zenoh-deploy.yml\n"), "{}", w.log());
}

/// The core group's machines are listed by ansible-inventory through the same
/// wrapper as every other ansible call; when it cannot list them, admission
/// stops, saying so, and never counts the inventory file's lines instead.
#[test]
fn when_ansible_inventory_cannot_list_the_core_group_admission_stops() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    w.clear_log();
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        w.log().contains(
            "with-aws -> ansible-inventory -i inventory/core-router.ini --playbook-dir . --list"
        ),
        "{}",
        w.log()
    );
    std::fs::write(w.root.path().join("inventory-fails"), "").unwrap();
    let (out, _) = review(&w, &bin, &plan);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-236") && says(&out).contains("ansible-inventory --list"),
        "{}",
        says(&out)
    );
}

/// Admission runs the role's `zenoh-admit` subset only: both dry runs and
/// the restart.
#[test]
fn admission_runs_only_the_zenoh_admit_tasks() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let digest = digest_of(&w);
    w.clear_log();
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert!(out.status.success(), "{}", says(&out));
    let log = w.log();
    let runs: Vec<&str> = log
        .lines()
        .filter(|l| l.starts_with("with-aws -> ") && l.contains("zenoh-deploy.yml"))
        .collect();
    assert_eq!(
        runs.len(),
        3,
        "the dry runs before approval and after placing, and the restart: {log}"
    );
    for l in &runs {
        assert!(l.contains(" --tags zenoh-admit zenoh-deploy.yml"), "{l}");
    }
    assert!(
        runs[2].ends_with("--tags zenoh-admit zenoh-deploy.yml"),
        "the restart: {}",
        runs[2]
    );
}

/// The router leaf goes where the role reads it as the core machine
/// resolves it: a host_vars value elsewhere is refused before anything is
/// placed.
#[test]
fn the_leaf_must_go_where_the_core_machine_resolves_the_role_reads_it() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    federate_world::write(
        &w.repo.join("ops/ansible/host_vars/xaa-core.yml"),
        "zenoh_router_leaf_cert_path: /srv/other/router-cert.pem\n",
    );
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-236")
            && says(&out).contains("zenoh_router_leaf_cert_path")
            && says(&out).contains("/srv/other/router-cert.pem"),
        "{}",
        says(&out)
    );
    assert!(!w
        .repo
        .join("ops/ansible/group_vars/core_router/peerings.yml")
        .exists());
}

/// The CA bundle the router loads at the restart is read from the core,
/// each certificate shown by fingerprint and subject, and bound by the
/// approval digest.
#[test]
fn the_ca_bundle_the_router_loads_is_shown_and_bound() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (out, text) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        text.contains("/etc/xaa-zenoh/tls/ca-root-cert.pem") && text.contains("CN=zagros-root"),
        "{text}"
    );
    let fp = text
        .lines()
        .find(|l| l.contains("CN=zagros-root"))
        .unwrap_or_default()
        .to_string();
    assert!(fp.contains("sha256:"), "{text}");
    let first = digest_of(&w);
    let bundle = w
        .root
        .path()
        .join("remote/etc/xaa-zenoh/tls/ca-root-cert.pem");
    let mut b = std::fs::read_to_string(&bundle).unwrap();
    b.push_str(&ca_pem("zagros-second"));
    std::fs::write(&bundle, b).unwrap();
    let (out, text) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert!(text.contains("CN=zagros-second"), "{text}");
    assert_ne!(digest_of(&w), first, "the bundle is in the approval digest");
}

/// A trust root goat_zenoh_extra_ca_paths names on the core must already be
/// in the bundle: admission never delivers trust roots, so one not yet there
/// is refused, naming the deploy that shows it.
#[test]
fn an_extra_trust_root_not_yet_in_the_bundle_is_refused() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let gv = w.repo.join("ops/ansible/group_vars/core_router/zenoh.yml");
    let mut v = std::fs::read_to_string(&gv).unwrap();
    v.push_str("goat_zenoh_extra_ca_paths:\n  - /etc/spire-trust/bundle.pem\n");
    std::fs::write(&gv, v).unwrap();
    federate_world::write(
        &w.root.path().join("remote/etc/spire-trust/bundle.pem"),
        &ca_pem("spire-extra"),
    );
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-195")
            && says(&out).contains("/etc/spire-trust/bundle.pem")
            && says(&out).contains("zenoh-deploy.yml"),
        "{}",
        says(&out)
    );
    // Once the normal deploy has put it in the bundle: admitted for review.
    let bundle = w
        .root
        .path()
        .join("remote/etc/xaa-zenoh/tls/ca-root-cert.pem");
    let mut b = std::fs::read_to_string(&bundle).unwrap();
    b.push_str(
        &std::fs::read_to_string(w.root.path().join("remote/etc/spire-trust/bundle.pem")).unwrap(),
    );
    std::fs::write(&bundle, b).unwrap();
    let (out, text) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert!(text.contains("CN=spire-extra"), "{text}");
}

/// The bundle must be the one approved just before the restart (else the
/// placed files are put back) and after it (else GB-196).
#[test]
fn a_ca_bundle_that_changes_after_approval_is_refused() {
    for (flag, code) in [
        ("bundle-drift", "GB-195"),
        ("bundle-drift-deploy", "GB-196"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        federate_world::write(&w.root.path().join("extra-ca.pem"), &ca_pem("zagros-rogue"));
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(out.status.success(), "{}", says(&out));
        let digest = digest_of(&w);
        std::fs::write(w.root.path().join(flag), "").unwrap();
        w.clear_log();
        let (out, _) = role_run(
            &w,
            &bin,
            &[
                "deploy",
                "hello-ally",
                "--approve-plan",
                &plan,
                "--approve-admission",
                &digest,
            ],
        );
        assert!(!out.status.success(), "{flag}: {}", says(&out));
        assert!(
            says(&out).contains(code) && says(&out).contains("ca-root-cert.pem"),
            "{flag}: {}",
            says(&out)
        );
        let placed = w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists();
        if code == "GB-195" {
            assert!(!placed, "put back: {}", says(&out));
            assert!(
                !w.log().contains("play zenoh-deploy.yml"),
                "nothing restarted: {}",
                w.log()
            );
        } else {
            assert!(placed, "nothing is put back after the restart");
        }
    }
}

/// The compose file the restart uses is read from the core: its
/// configuration mount must be the configuration admission renders and reads
/// back, its TLS mount the folder the CA bundle and the leaf are in; its
/// digest is shown and bound by the approval.
#[test]
fn the_compose_file_the_restart_uses_is_checked_shown_and_bound() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (out, text) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let compose = w
        .root
        .path()
        .join("remote/opt/xaa-zenoh/docker-compose.yml");
    let sha = {
        use sha2::Digest;
        format!(
            "sha256:{:x}",
            sha2::Sha256::digest(std::fs::read(&compose).unwrap())
        )
    };
    assert!(
        text.contains("/opt/xaa-zenoh/docker-compose.yml") && text.contains(&sha),
        "{text}"
    );
    // The file itself is shown, not only its digest.
    assert!(
        text.contains("| ")
            && text.contains("container_name: xaa-zenoh-router")
            && text.contains("RUST_LOG"),
        "{text}"
    );
    let first = digest_of(&w);
    std::fs::write(&compose, format!("{COMPOSE}# a comment\n")).unwrap();
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    assert_ne!(
        digest_of(&w),
        first,
        "the compose file is in the approval digest"
    );
    for (from, to, what) in [
        (
            "/etc/xaa-zenoh/config.json5:/etc/zenoh/config.json5",
            "/etc/old-zenoh/config.json5:/etc/zenoh/config.json5",
            "/etc/old-zenoh/config.json5",
        ),
        (
            "/etc/xaa-zenoh/tls:/etc/xaa-zenoh/tls",
            "/etc/old-zenoh/tls:/etc/old-zenoh/tls",
            "/etc/old-zenoh/tls",
        ),
    ] {
        std::fs::write(&compose, COMPOSE.replace(from, to)).unwrap();
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{}", says(&out));
        assert!(
            says(&out).contains("GB-195")
                && says(&out).contains(what)
                && says(&out).contains("docker-compose.yml"),
            "{}",
            says(&out)
        );
        assert!(!w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists());
    }
}

/// The compose file must be the one approved just before the restart (else
/// the placed files are put back) and after it (else GB-196).
#[test]
fn a_compose_file_that_changes_after_approval_is_refused() {
    for (flag, code) in [
        ("compose-drift", "GB-195"),
        ("compose-drift-deploy", "GB-196"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(out.status.success(), "{}", says(&out));
        let digest = digest_of(&w);
        std::fs::write(w.root.path().join(flag), "").unwrap();
        w.clear_log();
        let (out, _) = role_run(
            &w,
            &bin,
            &[
                "deploy",
                "hello-ally",
                "--approve-plan",
                &plan,
                "--approve-admission",
                &digest,
            ],
        );
        assert!(!out.status.success(), "{flag}: {}", says(&out));
        assert!(
            says(&out).contains(code) && says(&out).contains("docker-compose.yml"),
            "{flag}: {}",
            says(&out)
        );
        let placed = w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists();
        if code == "GB-195" {
            assert!(
                !placed && !w.log().contains("play zenoh-deploy.yml"),
                "put back, nothing restarted: {}",
                w.log()
            );
        } else {
            assert!(placed, "nothing is put back after the restart");
        }
    }
}

/// Admission always asks for the router's restart, and a deploy, which runs
/// on through phase 12, owes it to phase 12's joint restart and checks after
/// it that the router was restarted and runs.
#[test]
fn admission_always_restarts_the_router_and_checks_it_came_up() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let digest = digest_of(&w);
    std::fs::write(w.root.path().join("mode"), "norestart").unwrap();
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert!(!out.status.success(), "{}", says(&out));
    // Deploy runs on through phase 12, so the restart is owed to its joint
    // restart and checked after it.
    assert!(
        says(&out).contains("GB-196") && says(&out).contains("was not restarted"),
        "{}",
        says(&out)
    );
    // Admission asked the role for the restart, owed to phase 12.
    assert!(
        w.log().contains("deploy asks for the restart"),
        "{}",
        w.log()
    );
    assert!(
        w.log().contains("-e goat_zenoh_admit_restart=true")
            && w.log().contains("-e goat_zenoh_restart_owed=true"),
        "{}",
        w.log()
    );
    // A run that stops before phase 12's check passes is finished by the next:
    // an_owed_restart_left_by_a_stopped_run_is_finished_by_the_next.
}

/// A run that stops between admission and phase 12 leaves the admission
/// journaled as placed with its restart owed, which is not done: the next run
/// admits again, phase 12 restarts the router, and only its check after phase
/// 12 records the admission as restarted.
#[test]
fn an_owed_restart_left_by_a_stopped_run_is_finished_by_the_next() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let digest = digest_of(&w);
    std::fs::write(w.root.path().join("mode"), "p12fail").unwrap();
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        w.root.path().join("owed").exists(),
        "the restart stays owed on the core"
    );
    let journal = journal_text(&w);
    assert!(
        journal.contains("placed, restart owed to phase 12"),
        "{journal}"
    );
    std::fs::remove_file(w.root.path().join("mode")).unwrap();
    w.clear_log();
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert!(out.status.success(), "{}", says(&out));
    assert!(
        !says(&out).contains("nothing placed, nothing restarted"),
        "{}",
        says(&out)
    );
    assert!(
        w.log().contains("joint restart of the owed core") && says(&out).contains("is running"),
        "{}\n{}",
        w.log(),
        says(&out)
    );
    let journal = journal_text(&w);
    assert!(
        !journal.contains("placed, restart owed to phase 12") && journal.contains("restarted"),
        "{journal}"
    );
}

/// A router recreated but not running, or whose wait did not pass, is
/// reported (GB-196), never confirmed.
#[test]
fn a_router_that_does_not_come_up_is_reported() {
    {
        let (mode, what) = ("down", "not running");
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(out.status.success(), "{}", says(&out));
        let digest = digest_of(&w);
        std::fs::write(w.root.path().join("mode"), mode).unwrap();
        let (out, _) = role_run(
            &w,
            &bin,
            &[
                "deploy",
                "hello-ally",
                "--approve-plan",
                &plan,
                "--approve-admission",
                &digest,
            ],
        );
        assert!(!out.status.success(), "{mode}: {}", says(&out));
        assert!(
            says(&out).contains("GB-196") && says(&out).contains(what),
            "{mode}: {}",
            says(&out)
        );
    }
}

/// `ready`, then the peering declared with two drivers and a new plan: the
/// core driver's deploy admits at phase 10 and stops at 11 for the edge
/// driver, so this run never reaches phase 12's joint restart.
fn ready_two_drivers(w: &World) -> String {
    ready(w, true);
    let cfg = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let text = std::fs::read_to_string(&cfg).unwrap();
    let declared = text.replace(
        "    edge_class: edge\n",
        "    edge_class: edge\n    drivers: two\n",
    );
    assert_ne!(declared, text, "the fixture's hello-ally entry moved");
    std::fs::write(&cfg, declared).unwrap();
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    plan_hash(w)
}

/// A run that does not reach phase 12's joint restart (two drivers: the core
/// driver stops at 11) owes nothing: admission restarts the router itself and
/// checks it came up (src/federate/mod.rs, the owe gate at phase 10).
#[test]
fn admission_in_a_run_that_stops_before_phase_12_restarts_the_router_now() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready_two_drivers(&w);
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let digest = digest_of(&w);
    w.clear_log();
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert_eq!(
        w.state()["phases"]["10"]["outcome"],
        "passed",
        "{}\n{}",
        says(&out),
        w.state()
    );
    assert!(
        w.log().contains("deploy asks for the restart")
            && !w.log().contains("deploy owes the restart"),
        "{}",
        w.log()
    );
    assert!(
        w.log().contains("-e goat_zenoh_admit_restart=true")
            && !w.log().contains("goat_zenoh_restart_owed"),
        "{}",
        w.log()
    );
    assert!(
        !w.root.path().join("owed").exists(),
        "nothing is owed on the core"
    );
    assert!(
        says(&out).contains("c2") && says(&out).contains("running"),
        "{}",
        says(&out)
    );
    assert!(
        !journal_text(&w).contains("restart owed to phase 12"),
        "{}",
        journal_text(&w)
    );
}

/// On the restart-now path, a router not recreated, recreated but not
/// running, or whose wait did not pass, is reported (GB-196), never confirmed.
#[test]
fn a_router_restarted_now_that_does_not_come_up_is_reported() {
    for (mode, what) in [
        ("norestart", "not recreated"),
        ("down", "not running"),
        ("nowait", "Wait for zenoh router after restart"),
        ("waitfatal", "ended 'fatal: [xaa-core]"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        let plan = ready_two_drivers(&w);
        let (out, _) = review(&w, &bin, &plan);
        assert!(out.status.success(), "{mode}: {}", says(&out));
        let digest = digest_of(&w);
        std::fs::write(w.root.path().join("mode"), mode).unwrap();
        let (out, _) = role_run(
            &w,
            &bin,
            &[
                "deploy",
                "hello-ally",
                "--approve-plan",
                &plan,
                "--approve-admission",
                &digest,
            ],
        );
        assert!(!out.status.success(), "{mode}: {}", says(&out));
        assert!(
            says(&out).contains("GB-196") && says(&out).contains(what),
            "{mode}: {}",
            says(&out)
        );
        assert!(
            !w.log().contains("goat_zenoh_restart_owed"),
            "{mode}: {}",
            w.log()
        );
    }
}

/// The render may name one CA bundle only, the one admission binds: an
/// endpoint that carries its own root, or a root_ca_certificate elsewhere
/// than the TLS folder's bundle, is refused before anything is placed.
#[test]
fn a_render_that_names_another_trust_root_is_refused() {
    for (mode, what) in [
        ("endpoint-ca", "root_ca_certificate_file"),
        ("ca-elsewhere", "/etc/xaa-zenoh/other/ca.pem"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(w.root.path().join("mode"), mode).unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{mode}: {}", says(&out));
        assert!(
            says(&out).contains("GB-195") && says(&out).contains(what),
            "{mode}: {}",
            says(&out)
        );
        assert!(!w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists());
    }
}

/// A compose file outside the role template's shape is refused before
/// anything is placed: an entrypoint a value broke out into, a second
/// volume for the configuration's target (Compose keeps the last), or a
/// config targeting the configuration.
#[test]
fn a_compose_file_outside_the_templates_shape_is_refused() {
    let tls = "      - \"/etc/xaa-zenoh/tls:/etc/xaa-zenoh/tls:ro\"\n";
    for (compose, what) in [
        (
            COMPOSE.replace(
                "      RUST_LOG: \"info\"\n",
                "      RUST_LOG: \"info\"\n    entrypoint: [\"/zenohd\", \"--cfg=transport/link/tls/root_ca_certificate:/tmp/other.pem\"]\n    x-rest:\n",
            ),
            "entrypoint",
        ),
        (format!("{COMPOSE}      - \"/tmp/other.json5:/etc/zenoh/config.json5:ro\"\n"), "/etc/zenoh/config.json5"),
        (
            COMPOSE.replace(tls, &format!("{tls}    configs:\n      - source: other\n        target: /etc/zenoh/config.json5\n")),
            "configs",
        ),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(w.root.path().join("remote/opt/xaa-zenoh/docker-compose.yml"), &compose).unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{what}: {}", says(&out));
        assert!(says(&out).contains("GB-195") && says(&out).contains(what), "{what}: {}", says(&out));
        assert!(!w.repo.join("ops/ansible/group_vars/core_router/peerings.yml").exists());
    }
}

/// The restart's own run re-renders for real: a task the approval does not
/// cover (the compose file's render) that changes is reported (GB-196),
/// naming it and saying the restart has happened.
#[test]
fn a_change_in_the_restarts_own_run_is_reported() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let digest = digest_of(&w);
    std::fs::write(w.root.path().join("mode"), "compose-changed").unwrap();
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert!(!out.status.success(), "{}", says(&out));
    let s = says(&out);
    assert!(
        s.contains("GB-196")
            && s.contains("goat-zenoh : Render zenoh docker-compose.yml")
            && s.contains("the restart has happened"),
        "{s}"
    );
}

/// An inventory that sets the variable only admission's restart run passes
/// would restart the router on every run of the play: refused.
#[test]
fn an_inventory_that_asks_for_the_restart_is_refused() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    federate_world::write(
        &w.repo
            .join("ops/ansible/group_vars/core_router/restart.yml"),
        "goat_zenoh_admit_restart: true\n",
    );
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-236") && says(&out).contains("goat_zenoh_admit_restart"),
        "{}",
        says(&out)
    );
    assert!(!w
        .repo
        .join("ops/ansible/group_vars/core_router/peerings.yml")
        .exists());
}

/// When the core machine's variables cannot be read, whether the inventory
/// asks for the restart is not known: refused, naming the variable.
#[test]
fn an_inventory_whose_host_variables_cannot_be_read_is_refused() {
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    std::fs::write(w.root.path().join("host-fails"), "").unwrap();
    let (out, _) = review(&w, &bin, &plan);
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-236") && says(&out).contains("goat_zenoh_admit_restart"),
        "{}",
        says(&out)
    );
    assert!(!w
        .repo
        .join("ops/ansible/group_vars/core_router/peerings.yml")
        .exists());
}

/// Compose cleans mount paths and keeps the last mount for a target, a
/// mount inside another's target replaces what the router reads there, a
/// `$` written as a YAML escape or inside `!!binary` is interpolated at the
/// restart, and a volume with a fourth field is not what the parser reads:
/// each is refused before anything is placed.
#[test]
fn a_compose_file_that_mounts_other_files_than_it_shows_is_refused() {
    let tls = "      - \"/etc/xaa-zenoh/tls:/etc/xaa-zenoh/tls:ro\"\n";
    for (compose, what) in [
        (
            format!("{COMPOSE}      - \"/tmp/other.json5:/etc/zenoh/./config.json5:ro\"\n"),
            "/etc/zenoh/./config.json5",
        ),
        (
            format!("{COMPOSE}      - \"/tmp/evtls:/etc/xaa-zenoh/tls/:ro\"\n"),
            "/etc/xaa-zenoh/tls/",
        ),
        (
            format!("{COMPOSE}      - \"/tmp/evil.pem:/etc/xaa-zenoh/tls/ca-root-cert.pem:ro\"\n"),
            "inside",
        ),
        (
            COMPOSE.replace(
                "image: ghcr.io/example-org/zenoh@sha256:00",
                "image: \"ghcr.io/example-org/zenoh:\\x24{TAG:-x}\"",
            ),
            "$",
        ),
        (
            COMPOSE.replace(
                "image: ghcr.io/example-org/zenoh@sha256:00",
                "image: !!binary ZXhhbXBsZS96ZW5vaDoke1RBRzoteH0=",
            ),
            "YAML tag",
        ),
        (
            format!("{COMPOSE}      - \"/tmp/other.json5:/opt/x:ro:/etc/zenoh/config.json5\"\n"),
            "source:target[:ro]",
        ),
    ] {
        assert!(compose.contains(tls));
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(
            w.root
                .path()
                .join("remote/opt/xaa-zenoh/docker-compose.yml"),
            &compose,
        )
        .unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{what}: {}", says(&out));
        assert!(
            says(&out).contains("GB-195") && says(&out).contains(what),
            "{what}: {}",
            says(&out)
        );
        assert!(!w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists());
    }
}

/// With mTLS off, globally or on an endpoint, the router's peers present no
/// certificate and no subject's CN matches: refused before anything is
/// placed.
#[test]
fn a_render_without_mtls_is_refused() {
    for mode in ["mtls-off", "endpoint-mtls"] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(w.root.path().join("mode"), mode).unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{mode}: {}", says(&out));
        assert!(
            says(&out).contains("GB-195") && says(&out).contains("enable_mtls"),
            "{mode}: {}",
            says(&out)
        );
        assert!(!w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists());
    }
}

/// The router resolves a symbolic link inside its container, where another
/// mount can put another file at its target, while admission reads it on
/// the host: a link as the CA bundle, anywhere in the TLS folder, as the
/// TLS folder or as the configuration is refused before anything is
/// placed, and one that appears after approval is refused just before the
/// restart, with the placed files put back.
#[test]
fn a_symbolic_link_where_the_router_reads_is_refused() {
    let link = |dir: &Path, from: &str, to: &str| {
        std::fs::rename(dir.join(from), dir.join(to)).unwrap();
        std::os::unix::fs::symlink(to, dir.join(from)).unwrap();
    };
    for (case, what) in [
        ("bundle", "ca-root-cert.pem"),
        ("other", "other.pem"),
        (
            "folder",
            "/etc/xaa-zenoh/tls on the core host is a symbolic link",
        ),
        (
            "config",
            "/etc/xaa-zenoh/config.json5 on the core host is a symbolic link",
        ),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        let etc = w.root.path().join("remote/etc/xaa-zenoh");
        match case {
            "bundle" => link(&etc.join("tls"), "ca-root-cert.pem", "real.pem"),
            "other" => {
                std::os::unix::fs::symlink("/etc/hostname", etc.join("tls/other.pem")).unwrap()
            }
            "folder" => link(&etc, "tls", "tls-real"),
            _ => link(&etc, "config.json5", "config-real.json5"),
        }
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{case}: {}", says(&out));
        assert!(
            says(&out).contains("GB-195")
                && says(&out).contains("symbolic link")
                && says(&out).contains(what),
            "{case}: {}",
            says(&out)
        );
        assert!(!w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists());
    }
    let w = world();
    let (bin, _) = slot_pool_core(&w);
    let plan = ready(&w, true);
    let (out, _) = review(&w, &bin, &plan);
    assert!(out.status.success(), "{}", says(&out));
    let digest = digest_of(&w);
    std::fs::write(w.root.path().join("link-drift"), "").unwrap();
    w.clear_log();
    let (out, _) = role_run(
        &w,
        &bin,
        &[
            "deploy",
            "hello-ally",
            "--approve-plan",
            &plan,
            "--approve-admission",
            &digest,
        ],
    );
    assert!(!out.status.success(), "{}", says(&out));
    assert!(
        says(&out).contains("GB-195") && says(&out).contains("linked.pem"),
        "{}",
        says(&out)
    );
    assert!(
        !w.repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists()
            && !w.log().contains("play zenoh-deploy.yml"),
        "put back, nothing restarted: {}",
        w.log()
    );
}

/// The compose file's tree below the service's keys is the template's: a
/// device request a filled value broke out into, a healthcheck command
/// other than the template's, a port published on every interface, a label
/// the template does not write, and a merge key in flow style are each
/// refused before anything is placed.
#[test]
fn a_compose_file_that_is_not_the_templates_tree_is_refused() {
    let res = "          memory: \"512M\"\n";
    for (compose, what) in [
        (
            COMPOSE.replace(res, &format!("{res}          devices:\n            - driver: cdi\n              capabilities: [gpu]\n              device_ids:\n                - \"zagros.example/cfg=router\"\n")),
            "devices",
        ),
        (
            COMPOSE.replace("[\"CMD\", \"wget\", \"-qO-\", \"http://127.0.0.1:8000/@/local/router/config\"]", "[\"CMD-SHELL\", \"wget -qO- http://127.0.0.1:8000/@/local/router/config || true\"]"),
            "healthcheck.test",
        ),
        (COMPOSE.replace("      - \"127.0.0.1:8000:8000\"\n", "      - \"8000:8000\"\n"), "ports"),
        (
            COMPOSE.replace("      org.goat.component: zenoh-core\n", "      org.goat.component: zenoh-core\n      com.example.injected: \"1\"\n"),
            "com.example.injected",
        ),
        (
            COMPOSE.replace("    labels:\n      org.goat.component: zenoh-core\n", "    labels: {<<: {com.example.injected: \"1\"}, org.goat.component: zenoh-core}\n"),
            "merge key",
        ),
    ] {
        assert_ne!(compose, COMPOSE, "{what}");
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(w.root.path().join("remote/opt/xaa-zenoh/docker-compose.yml"), &compose).unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{what}: {}", says(&out));
        assert!(says(&out).contains("GB-195") && says(&out).contains(what), "{what}: {}", says(&out));
        assert!(!w.repo.join("ops/ansible/group_vars/core_router/peerings.yml").exists());
    }
}

/// A listen or connect endpoint that is not TLS or QUIC carries no
/// certificate: refused before anything is placed.
#[test]
fn a_render_with_an_endpoint_that_is_not_tls_is_refused() {
    for (mode, what) in [
        ("tcp-listen", "tcp/0.0.0.0:7449"),
        ("tcp-connect", "tcp/198.51.100.7:7447"),
        ("ws-listen", "ws/0.0.0.0:7450"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        std::fs::write(w.root.path().join("mode"), mode).unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{mode}: {}", says(&out));
        assert!(
            says(&out).contains("GB-195") && says(&out).contains(what),
            "{mode}: {}",
            says(&out)
        );
        assert!(!w
            .repo
            .join("ops/ansible/group_vars/core_router/peerings.yml")
            .exists());
    }
}

/// A path the inventory gives is taken whole: one that is not in clean
/// absolute form (a space, '=', a second key such as ` src=`) is refused
/// before anything is read or placed, so no value can make admission read
/// another file than the one the role uses.
#[test]
fn an_inventory_path_that_is_not_clean_is_refused() {
    for (var, line, what) in [
        ("goat_zenoh_compose_path", "goat_zenoh_compose_path: \"/opt/xaa-zenoh/run.yml src=/opt/xaa-zenoh/docker-compose.yml\"\n", "goat_zenoh_compose_path"),
        ("extra src", "goat_zenoh_extra_ca_paths:\n  - /x/new-root.pem src=/etc/xaa-zenoh/tls/ca-root-cert.pem\n", "goat_zenoh_extra_ca_paths"),
        ("extra space", "goat_zenoh_extra_ca_paths:\n  - /etc/xaa-zenoh/new root.pem\n", "goat_zenoh_extra_ca_paths"),
        ("tls", "goat_zenoh_tls_dir: \"/etc/xaa-zenoh/tls=x\"\n", "goat_zenoh_tls_dir"),
    ] {
        let w = world();
        let (bin, _) = slot_pool_core(&w);
        let gv = w.repo.join("ops/ansible/group_vars/core_router/zenoh.yml");
        let mut v = std::fs::read_to_string(&gv).unwrap();
        v.push_str(line);
        std::fs::write(&gv, v).unwrap();
        let plan = ready(&w, true);
        let (out, _) = review(&w, &bin, &plan);
        assert!(!out.status.success(), "{var}: {}", says(&out));
        assert!(says(&out).contains("GB-236") && says(&out).contains(what) && says(&out).contains("clean absolute path"), "{var}: {}", says(&out));
        assert!(!w.repo.join("ops/ansible/group_vars/core_router/peerings.yml").exists());
    }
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
    std::fs::write(
        w.work.join("theirs.canonical.json"),
        package_v2_next("xab", &fp, &next),
    )
    .unwrap();
    std::fs::write(
        w.work.join("theirs-ca.pem"),
        pem(b"fake-ca-der") + &pem(b"fake-next-ca-der"),
    )
    .unwrap();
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
    let run = |args: &[&str]| {
        w.command(args)
            .env("FED_CA_ROTATION_RECORD", &rec)
            .output()
            .unwrap()
    };
    let out = run(&[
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
    let out = run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);
    let out = run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--review-in-pr",
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    let reviewed = review
        .split("--approve-admission ")
        .nth(1)
        .unwrap()
        .split_whitespace()
        .next()
        .unwrap()
        .to_string();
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
    // The distrusted CAs are an input of the plan (phase 12 leaves them out of
    // the edge's partner CA file): the old plan no longer holds (GB-188), and
    // under a new plan admission itself refuses the reviewed set (GB-319).
    let out = run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &reviewed,
    ]);
    assert!(
        !out.status.success() && says(&out).contains("GB-188"),
        "{}",
        says(&out)
    );
    let out = run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);
    let out = run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &reviewed,
    ]);
    let t = says(&out);
    assert!(!out.status.success(), "{t}");
    assert!(t.contains("GB-319") && t.contains(&next), "{t}");
    assert!(
        !w.root.path().join("edge/partner-ca.pem").exists(),
        "nothing is placed for the edge"
    );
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
        .position(|c| {
            c["name"] == "phase"
                && c["detail"]
                    .as_str()
                    .unwrap_or("")
                    .starts_with("=== Phase 14 ")
        })
        .expect("phase 14 ran");
    let last_warn = checks
        .iter()
        .rposition(|c| c["name"] == "warn")
        .expect("a warning row");
    assert!(
        last_warn > banner,
        "the warning comes after phase 14: {}",
        says(&out)
    );
    let d = checks[last_warn]["detail"].as_str().unwrap();
    assert!(
        d.contains("phase 14") && d.contains(&waiting) && d.contains("--accept-partner-package"),
        "{d}"
    );
    assert!(
        checks[last_warn + 1..]
            .iter()
            .all(|c| c["name"] == "journal"),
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
    base64::engine::general_purpose::STANDARD
        .decode(b64)
        .unwrap()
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
    std::fs::write(
        w.work.join("theirs.canonical.json"),
        package_v2_next("xab", &fp, &nfp),
    )
    .unwrap();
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
        "hello-ally",
        "--to",
        "9",
        "--partner-key",
        &key,
        "--partner-ca-fingerprint",
        &fp,
        "--partner-ca-fingerprint",
        &nfp,
        "--agreement-digest",
        &agreement,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);
    let digest = reviewed_digest(&w, &plan);
    let review = std::fs::read_to_string(w.work.join("admission/review.md")).unwrap();
    let (n, c) = (
        review.find("xab next CA").expect("the next CA is named"),
        review
            .find("xab current CA")
            .expect("the current CA is named"),
    );
    assert!(n < c, "in the file's order: {review}");
    // Each certificate's entry: from its "their CA <n> of 2" line to the next.
    let at = |n: usize| {
        review
            .find(&format!("their CA {n} of 2"))
            .expect("an entry per certificate")
    };
    let (one, two) = (at(1), at(2));
    let end = review[two..]
        .find("our core")
        .map(|i| two + i)
        .unwrap_or(review.len());
    let entries: Vec<String> = [&review[one..two], &review[two..end]]
        .iter()
        .map(|e| {
            e.trim_start_matches("their CA ")
                .replace(' ', "")
                .to_lowercase()
        })
        .collect();
    for (n, (role, f)) in [("next", &nfp), ("current", &fp)].into_iter().enumerate() {
        let hex = f.trim_start_matches("sha256:");
        let e = &entries[n];
        assert!(
            e.starts_with(&format!("{}of2,{role}", n + 1))
                && e.contains(hex)
                && e.contains("valid"),
            "entry {} is the {role} CA with its fingerprint and validity: {review}",
            n + 1
        );
    }
    assert!(review.contains("valid"), "{review}");
    assert!(
        !review.contains("(the one the agreement names)"),
        "no single-CA wording: {review}"
    );

    // The same set in the other order: not what was reviewed, so refused.
    std::fs::write(w.work.join("theirs-ca.pem"), format!("{cur}{next}")).unwrap();
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    let all = says(&out);
    assert!(
        !out.status.success()
            && all.contains("GB-194")
            && all.contains("something changed since it was approved"),
        "refused as not what was approved: {all}"
    );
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
    assert!(
        !standard.contains('\r'),
        "the stand-in's file is in standard form: {standard}"
    );
    std::fs::write(&theirs, format!("\r\n{}", standard.replace('\n', "\r\n"))).unwrap();
    let (out, _) = w.run(&["plan", "hello-ally"]);
    assert!(out.status.success(), "{}", says(&out));
    let plan = plan_hash(&w);
    let digest = reviewed_digest(&w, &plan);
    let (out, _) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        &digest,
    ]);
    assert!(out.status.success(), "{}", says(&out));
    assert_eq!(
        std::fs::read_to_string(w.root.path().join("edge/partner-ca.pem")).unwrap(),
        standard,
        "the partner CA file on the edge is the certificates read, in standard form"
    );
}

/// Where their CA goes for the edge router is read the way Ansible reads it:
/// `goat_zenoh_edge_install_certs: true` set for every edge in
/// group_vars/peering_edges/ (the edge group's parent) means the role installs
/// it, so phase 10 goes on to its approval stop instead of refusing with GB-194.
#[test]
fn install_certs_set_in_peering_edges_says_where_their_ca_goes() {
    let w = world();
    let gv = w
        .repo
        .join("ops/ansible/group_vars/hello-ally_edge/peering.yml");
    let text = std::fs::read_to_string(&gv).unwrap();
    let text: String = text
        .lines()
        .filter(|l| !l.starts_with("goat_zenoh_edge_partner_ca_path:"))
        .map(|l| format!("{l}\n"))
        .collect();
    std::fs::write(&gv, text).unwrap();
    let parent = w.repo.join("ops/ansible/group_vars/peering_edges");
    std::fs::create_dir_all(&parent).unwrap();
    std::fs::write(
        parent.join("certs.yml"),
        "goat_zenoh_edge_install_certs: true\n",
    )
    .unwrap();
    let plan = ready(&w, true);
    let (out, v) = w.run(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--review-in-pr",
    ]);
    let said = says(&out);
    assert!(!said.contains("GB-194"), "{said}");
    assert!(
        out.status.success() && rows(&v, "stopped").iter().any(|d| d.starts_with("GB-197")),
        "phase 10 reaches its approval stop: {said}"
    );
}

/// GB-188 names a changed input with what the plan read and what is read now,
/// and a URL's userinfo is never printed: here DOCKER_HOST carries a password
/// (a lead review nit on #2767). Neither the refusal nor the printed plan
/// holds it.
#[test]
fn a_changed_input_with_a_password_is_named_without_it() {
    let w = world();
    let plan = ready(&w, true);
    let with_secret = |args: &[&str]| {
        let out = w
            .command(args)
            .env("DOCKER_HOST", "ssh://u:secret@192.0.2.20")
            .output()
            .unwrap();
        format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        )
    };
    let said = with_secret(&[
        "deploy",
        "hello-ally",
        "--approve-plan",
        &plan,
        "--approve-admission",
        "sha256:00",
    ]);
    assert!(
        said.contains("GB-188")
            && said.contains("DOCKER_HOST: unset from $DOCKER_HOST in the plan"),
        "{said}"
    );
    assert!(said.contains("ssh://<redacted>@192.0.2.20"), "{said}");
    assert!(!said.contains("secret"), "{said}");
    let printed = with_secret(&["plan", "hello-ally"]);
    assert!(!printed.contains("secret"), "{printed}");
}

/// The dry run lists every phase-1 input with its value, and each phase's
/// command, in -o json and in the tutor's log; a URL's userinfo in an input is
/// never printed there.
#[test]
fn the_dry_run_lists_inputs_without_their_passwords() {
    let w = world();
    let ws = w.root.path().join("tutor");
    std::fs::create_dir_all(&ws).unwrap();
    std::fs::write(ws.join(".goatbuilder-tutor"), "").unwrap();
    let out = w
        .command(&["hello-ally", "--dry-run"])
        .env("GOATBUILDER_TUTOR", &ws)
        .env("FED_DIRECTORY_URL", "https://u:hunter2@dir.example/d")
        .env("FED_PACKAGE_URL", "https://ghp_hunter2@pkg.example/p")
        .env("FED_ROUTER_DOCKER_HOST", "ssh://u:ab/hunter2@192.0.2.20")
        .output()
        .unwrap();
    assert!(out.status.success(), "{}", says(&out));
    let json = String::from_utf8_lossy(&out.stdout).to_string();
    let log = std::fs::read_to_string(ws.join("log.jsonl")).unwrap();
    for (what, text) in [("-o json", &json), ("tutor log", &log)] {
        for row in [
            "FED_DIRECTORY_URL=https://<redacted>@dir.example/d",
            "FED_PACKAGE_URL=https://<redacted>@pkg.example/p",
            "FED_ROUTER_DOCKER_HOST=ssh://<redacted>@192.0.2.20",
        ] {
            assert!(text.contains(row), "{what} lacks {row}: {text}");
        }
        assert!(!text.contains("hunter2"), "{what}: {text}");
    }
}
