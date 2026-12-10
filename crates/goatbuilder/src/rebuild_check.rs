//! `goatbuilder rebuild-check <env> --mode eviction --release-dir <DIR>
//! --version <v> --bundle <BUNDLE>`: the root-of-trust check an eviction
//! rebuild passes before the first site is burnt down (ADR 1319 decision 8,
//! docs/design/phoenix-root-of-trust.md).
//!
//! Six rows, in the decision's order, each PASS, FAIL or NOT BUILT with one
//! line of reason:
//!
//! 1. release: the release's offline verification bundle (ADR 1317), checked
//!    by `update verify-release --bundle` against the declared release signers.
//! 2. images: the check before use of ADR 1318. Not built.
//! 3. configuration commits: `git verify-commit` against the overlay's
//!    allowed signers. Not built.
//! 4. extract signer and approvers: every key on `goatnet_rebuild_approvers`
//!    is a FIDO2 hardware key (read as `extract` reads it). The rest of the row
//!    (the list read at a signed commit older than `compromised_since`, a
//!    second approver on a later change, each approver's token statement) is
//!    not built, so the row is NOT BUILT even when every key is hardware-held.
//! 5. offline CA custody record. Not built.
//! 6. administrative workstation record. Not built.
//!
//! The verb passes only when every row is PASS; otherwise it refuses with
//! GB-673, naming each row that did not pass. `--json` prints one canonical
//! (RFC 8785) `goat-root-of-trust/v1` object for the validation record and the
//! review page. A hygiene rebuild needs no root-of-trust check: decision 8
//! applies to eviction only.

use std::path::Path;

use anyhow::Result;
use serde_json::{json, Value};

use crate::{config, extract, update, Check, Report, EXIT_REFUSED};

pub const SCHEMA: &str = "goat-root-of-trust/v1";
const REFUSED: &str = "GB-673";

pub struct Options<'a> {
    pub env: &'a str,
    pub mode: &'a str,
    pub release_dir: Option<&'a Path>,
    pub version: Option<&'a str>,
    pub bundle: Option<&'a Path>,
    pub json: bool,
    /// How the rows print before a refusal: the table's colour choice, or
    /// None when stdout carries a document (`-o json|yaml`) and the refusal
    /// is the document.
    pub table: Option<crate::output::ColorChoice>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    Pass,
    Fail,
    NotBuilt,
}

impl Outcome {
    pub fn word(self) -> &'static str {
        match self {
            Outcome::Pass => "PASS",
            Outcome::Fail => "FAIL",
            Outcome::NotBuilt => "NOT BUILT",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Row {
    pub what: &'static str,
    pub outcome: Outcome,
    pub reason: String,
}

fn row(what: &'static str, outcome: Outcome, reason: impl Into<String>) -> Row {
    Row {
        what,
        outcome,
        reason: reason.into(),
    }
}

/// A refusal's code and message, as `<code>: <message>`.
fn said(e: &anyhow::Error) -> String {
    match e.downcast_ref::<goat_errors::Coded>() {
        Some(c) => format!("{}: {}", c.code, c.message),
        None => format!("{e:#}"),
    }
}

/// Row 1 from what the offline bundle verifier returned.
pub fn release_row(verified: Result<Report>) -> Row {
    const WHAT: &str = "release";
    match verified {
        Ok(r) if r.ok => row(
            WHAT,
            Outcome::Pass,
            format!(
                "the offline bundle verified: {} checks passed against the declared release signers (ADR 1317)",
                r.checks.len()
            ),
        ),
        Ok(r) => row(
            WHAT,
            Outcome::Fail,
            r.checks
                .iter()
                .find(|c| !c.ok)
                .map(|c| format!("{}: {}", c.name, c.detail))
                .unwrap_or_else(|| "the offline bundle did not verify".into()),
        ),
        Err(e) => row(WHAT, Outcome::Fail, said(&e)),
    }
}

/// The inventory groups whose `goatnet_rebuild_approvers` the environment's
/// extracts read: each declared site's `<site>_hosts`, else the
/// environment's groups, else `all`.
fn site_groups(env: &config::Environment) -> Vec<String> {
    let groups: Vec<String> = if env.sites.is_empty() {
        env.groups.clone()
    } else {
        env.sites
            .iter()
            .map(|s| format!("{}_hosts", s.name.replace('-', "_")))
            .collect()
    };
    if groups.is_empty() {
        vec!["all".into()]
    } else {
        groups
    }
}

/// Row 4: the key-type half is built; the history and token half is not.
pub fn approvers_row(repo: &Path, groups: &[String]) -> Row {
    const WHAT: &str = "extract signer and approvers";
    let mut seen: Vec<(String, String)> = Vec::new();
    for g in groups {
        match extract::approvers(repo, g) {
            Ok(list) => {
                for e in list {
                    if !seen.contains(&e) {
                        seen.push(e);
                    }
                }
            }
            Err(e) => return row(WHAT, Outcome::Fail, said(&e)),
        }
    }
    let soft: Vec<String> = seen
        .iter()
        .filter(|(_, k)| !extract::hardware_key(k))
        .map(|(h, k)| {
            format!(
                "{h} ({})",
                k.split_whitespace().next().unwrap_or("no key type")
            )
        })
        .collect();
    if !soft.is_empty() {
        return row(
            WHAT,
            Outcome::Fail,
            format!(
                "goatnet_rebuild_approvers holds a key that is not a FIDO2 hardware key ({}): {}",
                extract::SK_TYPES.join(" or "),
                soft.join(", ")
            ),
        );
    }
    row(
        WHAT,
        Outcome::NotBuilt,
        format!(
            "built half passed: every key on goatnet_rebuild_approvers is hardware-held ({}); not built: the list read at a signed commit older than compromised_since, a second approver's signature on a later change, and each approver's statement that their token was not used on a host in scope",
            seen.iter().map(|(h, _)| h.as_str()).collect::<Vec<_>>().join(", ")
        ),
    )
}

/// The six rows of ADR 1319 decision 8, in its order.
pub fn rows(repo: &Path, groups: &[String], release: Row) -> Vec<Row> {
    vec![
        release,
        row(
            "images",
            Outcome::NotBuilt,
            "each image's provenance and SBOM checked before use (ADR 1318): not built; digests are pinned",
        ),
        row(
            "configuration commits",
            Outcome::NotBuilt,
            "every overlay commit since the last reviewed baseline checked with git verify-commit against the overlay's allowed signers: not built",
        ),
        approvers_row(repo, groups),
        row(
            "offline CA",
            Outcome::NotBuilt,
            "a custody record showing the offline CA was never on a host in scope: not built",
        ),
        row(
            "administrative workstation",
            Outcome::NotBuilt,
            "the operator's record that the workstation was installed from known-good media, never joined the mesh and runs the verified goatbuilder: not built",
        ),
    ]
}

/// The `goat-root-of-trust/v1` object.
pub fn document(env: &str, mode: &str, rows: &[Row]) -> Value {
    json!({
        "schema": SCHEMA,
        "env": env,
        "mode": mode,
        "rows": rows.iter().map(|r| json!({
            "what": r.what,
            "outcome": r.outcome.word(),
            "reason": r.reason,
        })).collect::<Vec<_>>(),
        "passed": rows.iter().all(|r| r.outcome == Outcome::Pass),
    })
}

/// The refusal when any row did not pass, naming each.
pub fn refusal(rows: &[Row]) -> Option<anyhow::Error> {
    let not: Vec<String> = rows
        .iter()
        .filter(|r| r.outcome != Outcome::Pass)
        .map(|r| format!("{} ({})", r.what, r.outcome.word()))
        .collect();
    (!not.is_empty()).then(|| {
        goat_errors::coded(
            REFUSED,
            format!(
                "an eviction rebuild's root-of-trust check did not pass: {} of {} rows did not pass: {}. An eviction rebuild starts only when every row passes (ADR 1319 decision 8)",
                not.len(),
                rows.len(),
                not.join(", ")
            ),
        )
        .into()
    })
}

fn checks(rows: &[Row]) -> Vec<Check> {
    rows.iter()
        .map(|r| Check {
            name: r.what.to_string(),
            ok: r.outcome == Outcome::Pass,
            // The table's first column says FAIL for any row that did not pass;
            // the detail says when that is because the check is not built.
            detail: match r.outcome {
                Outcome::NotBuilt => format!("NOT BUILT: {}", r.reason),
                _ => r.reason.clone(),
            },
            fix: None,
        })
        .collect()
}

fn environment(repo: &Path, name: &str) -> Result<config::Environment> {
    let cfg = config::load(&repo.join("ops/goatbuilder/goatbuilder.yaml"))?;
    let names: Vec<&str> = cfg.environments.iter().map(|e| e.name.as_str()).collect();
    match cfg.environments.iter().find(|e| e.name == name) {
        Some(e) => Ok(e.clone()),
        None => Err(goat_errors::coded(
            "GB-241",
            format!("unknown environment \"{name}\"; declared: {names:?}"),
        )
        .into()),
    }
}

/// What the verb prints and returns for the rows it evaluated.
fn finish(o: &Options, rows: &[Row]) -> Result<Report> {
    if o.json {
        println!("{}", extract::canonical(&document(o.env, o.mode, rows))?);
    }
    let shown = if o.json { Vec::new() } else { checks(rows) };
    match refusal(rows) {
        None => Ok(Report::new("rebuild-check", shown, EXIT_REFUSED)),
        Some(e) => {
            if let (false, Some(color)) = (o.json, o.table) {
                let r = Report::new("rebuild-check", shown, EXIT_REFUSED);
                println!(
                    "{}",
                    crate::output::render(&r, crate::OutputFormat::Table, color)
                );
            }
            Err(e)
        }
    }
}

pub fn run(repo: &Path, o: &Options) -> Result<Report> {
    let env = environment(repo, o.env)?;
    if o.mode == "hygiene" {
        if o.json {
            println!("{}", extract::canonical(&document(o.env, o.mode, &[]))?);
            return Ok(Report::new("rebuild-check", Vec::new(), EXIT_REFUSED));
        }
        return Ok(Report::new(
            "rebuild-check",
            vec![Check {
                name: "hygiene".into(),
                ok: true,
                detail: "a hygiene rebuild needs no root-of-trust check: ADR 1319 decision 8 applies to an eviction rebuild".into(),
                fix: None,
            }],
            EXIT_REFUSED,
        ));
    }
    let (Some(dir), Some(version), Some(bundle)) = (o.release_dir, o.version, o.bundle) else {
        return Err(goat_errors::coded(
            "GB-242",
            "rebuild-check --mode eviction takes --release-dir <DIR>, --version <VERSION> and --bundle <BUNDLE>",
        )
        .into());
    };
    let verified = update::verify_release(&update::VerifyRelease {
        dir,
        repo: None,
        version,
        trusted_root: None,
        bundle: Some(bundle),
    });
    // A version that is not one is the command line's problem, not the release's.
    if let Err(e) = &verified {
        if e.downcast_ref::<goat_errors::Coded>()
            .is_some_and(|c| c.code == "GB-242")
        {
            return verified;
        }
    }
    let rows = rows(repo, &site_groups(&env), release_row(verified));
    finish(o, &rows)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::update::offline::tests::{bundle_of, release_dir};

    const SK: &str = "sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIExample0000000000000000000000000000000AAAABHNzaDo=";
    const SK_ECDSA: &str = "sk-ecdsa-sha2-nistp256@openssh.com AAAAInNrLWVjZHNhLXNoYTItbmlzdHAyNTZAb3BlbnNzaC5jb20Example";

    fn tree(approvers: Option<&str>) -> tempfile::TempDir {
        let t = tempfile::tempdir().unwrap();
        let w = |p: &str, s: &str| {
            let f = t.path().join(p);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, s).unwrap();
        };
        w("ops/goatbuilder/goatbuilder.yaml", "schema: goatbuilder/v1\nrepo:\n  source: example-org/example-repo\n  image_namespace: ghcr.io/example-org\n  signing: intent-sign\ncomponents:\n  alpha:\n    image_workflow: alpha.yml\n    declared_in: ops/pins/fleet-pins.yaml\n    var: alpha_image\n    ledger: alpha-ledger\nenvironments:\n- name: zagros\n  converger: push-ansible\n  groups:\n  - zagros_hosts\npromotion:\n  path:\n  - name: prod\n    kind: rung\n    environment: zagros\nsecrets:\n  store: env-file\n");
        w(
            "ops/ansible/group_vars/zagros_hosts/vars.yml",
            "site_id: zagros\ngoatnet_hub_site: zagros\n",
        );
        w(
            "ops/ansible/group_vars/all/vars.yml",
            approvers.unwrap_or("x: 1\n"),
        );
        t
    }

    fn hardware_only() -> String {
        format!("goatnet_rebuild_approvers:\n- handle: ana\n  ssh_key: \"{SK} ana@example.org\"\n- handle: ben\n  ssh_key: \"{SK_ECDSA}\"\n")
    }

    fn opts<'a>(mode: &'a str, dir: &'a Path, bundle: &'a Path, json: bool) -> Options<'a> {
        Options {
            env: "zagros",
            mode,
            release_dir: Some(dir),
            version: Some("0.18.9"),
            bundle: Some(bundle),
            json,
            table: None,
        }
    }

    fn code(e: &anyhow::Error) -> String {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.clone())
            .unwrap_or_default()
    }

    fn groups() -> Vec<String> {
        vec!["zagros_hosts".into()]
    }

    /// A verified report passes the release row; a refusal fails it with the
    /// verifier's code and reason.
    #[test]
    fn the_release_row_passes_only_when_the_verifier_passes() {
        let ok = Report::new(
            "update-verify-release",
            vec![Check {
                name: "signature".into(),
                ok: true,
                detail: "verified".into(),
                fix: None,
            }],
            EXIT_REFUSED,
        );
        let r = release_row(Ok(ok));
        assert_eq!(r.outcome, Outcome::Pass, "{}", r.reason);
        let r = release_row(Err(goat_errors::coded(
            "GB-647",
            "refused: x (check: bundle)",
        )
        .into()));
        assert_eq!(r.outcome, Outcome::Fail);
        assert!(r.reason.starts_with("GB-647: refused: x"), "{}", r.reason);
    }

    /// The published goatbuilder v0.18.9 bundle reaches the verifier's last
    /// check, the commit object, which its stand-in fails (update/offline.rs
    /// tests): the row is FAIL with that reason. One changed byte in
    /// SHA256SUMS fails it earlier, at the signature.
    #[test]
    fn the_release_row_runs_the_offline_verifier_on_the_bundle() {
        let t = tree(Some(&hardware_only()));
        let release = "goatbuilder-v0.18.9";
        let d = release_dir(release, &bundle_of(release, None));
        let b = d.path().join("release-offline-bundle.tar");
        let e = run(t.path(), &opts("eviction", d.path(), &b, false)).unwrap_err();
        assert_eq!(code(&e), "GB-673");
        let rows = rows(
            t.path(),
            &groups(),
            release_row(crate::update::verify_release(&update::VerifyRelease {
                dir: d.path(),
                repo: None,
                version: "0.18.9",
                trusted_root: None,
                bundle: Some(&b),
            })),
        );
        assert_eq!(rows[0].outcome, Outcome::Fail);
        assert!(
            rows[0].reason.starts_with("GB-648: ")
                && rows[0].reason.contains("git/commit is the object"),
            "{}",
            rows[0].reason
        );

        let mut sums = std::fs::read(format!(
            "{}/tests/fixtures/offline/{release}/SHA256SUMS",
            env!("CARGO_MANIFEST_DIR")
        ))
        .unwrap();
        sums[3] = if sums[3] == b'a' { b'b' } else { b'a' };
        let d = release_dir(release, &bundle_of(release, Some(("SHA256SUMS", sums))));
        let b = d.path().join("release-offline-bundle.tar");
        let r = release_row(crate::update::verify_release(&update::VerifyRelease {
            dir: d.path(),
            repo: None,
            version: "0.18.9",
            trusted_root: None,
            bundle: Some(&b),
        }));
        assert_eq!(r.outcome, Outcome::Fail);
        assert!(
            r.reason
                .starts_with(&format!("{}: ", update::SIGNATURE_REFUSED)),
            "{}",
            r.reason
        );
    }

    #[test]
    fn hardware_keys_only_leave_the_approver_row_not_built_and_say_so() {
        let t = tree(Some(&hardware_only()));
        let r = approvers_row(t.path(), &groups());
        assert_eq!(r.outcome, Outcome::NotBuilt);
        assert!(
            r.reason.contains("hardware-held (ana, ben)"),
            "{}",
            r.reason
        );
        assert!(r.reason.contains("compromised_since"), "{}", r.reason);
    }

    #[test]
    fn a_key_that_is_not_hardware_fails_the_approver_row_naming_its_holder() {
        let t = tree(Some(&format!(
            "{}- handle: cy\n  ssh_key: \"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample\"\n",
            hardware_only()
        )));
        let r = approvers_row(t.path(), &groups());
        assert_eq!(r.outcome, Outcome::Fail);
        assert!(r.reason.ends_with(": cy (ssh-ed25519)"), "{}", r.reason);
        assert!(!r.reason.contains("ana"), "{}", r.reason);
    }

    /// No list is a FAIL row carrying GB-652's refusal, so the other rows are
    /// still reported.
    #[test]
    fn no_approver_list_fails_the_row_with_gb_652() {
        let t = tree(None);
        let r = approvers_row(t.path(), &groups());
        assert_eq!(r.outcome, Outcome::Fail);
        assert!(
            r.reason
                .starts_with("GB-652: no goatnet_rebuild_approvers list"),
            "{}",
            r.reason
        );
    }

    #[test]
    fn the_rows_are_decision_8s_six_in_order_and_any_not_pass_refuses_with_gb_673() {
        let t = tree(Some(&hardware_only()));
        let pass = row("release", Outcome::Pass, "verified");
        let rows = rows(t.path(), &groups(), pass);
        assert_eq!(
            rows.iter().map(|r| r.what).collect::<Vec<_>>(),
            [
                "release",
                "images",
                "configuration commits",
                "extract signer and approvers",
                "offline CA",
                "administrative workstation"
            ]
        );
        let e = refusal(&rows).unwrap();
        assert_eq!(code(&e), "GB-673");
        let m = format!("{e:#}");
        assert!(m.contains("5 of 6 rows did not pass: images (NOT BUILT), configuration commits (NOT BUILT), extract signer and approvers (NOT BUILT), offline CA (NOT BUILT), administrative workstation (NOT BUILT)"), "{m}");
        assert!(!m.contains("release ("), "{m}");
        let all: Vec<Row> = rows
            .iter()
            .map(|r| Row {
                outcome: Outcome::Pass,
                ..r.clone()
            })
            .collect();
        assert!(refusal(&all).is_none());
    }

    #[test]
    fn the_json_record_is_canonical_and_parses() {
        let t = tree(Some(&hardware_only()));
        let rows = rows(
            t.path(),
            &groups(),
            row("release", Outcome::Fail, "GB-648: refused"),
        );
        let text = extract::canonical(&document("zagros", "eviction", &rows)).unwrap();
        let v: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(extract::canonical(&v).unwrap(), text);
        assert!(text.starts_with(r#"{"env":"zagros","mode":"eviction","passed":false,"rows":[{"outcome":"FAIL","reason":"GB-648: refused","what":"release"},{"outcome":"NOT BUILT","#), "{text}");
        assert!(
            text.ends_with(r#""schema":"goat-root-of-trust/v1"}"#),
            "{text}"
        );
        assert_eq!(v["rows"].as_array().unwrap().len(), 6);
    }

    #[test]
    fn hygiene_needs_no_root_of_trust_check() {
        let t = tree(None);
        let none = Path::new("/nonexistent");
        let o = Options {
            release_dir: None,
            version: None,
            bundle: None,
            ..opts("hygiene", none, none, false)
        };
        let r = run(t.path(), &o).unwrap();
        assert!(r.ok && r.exit == 0);
        assert!(r.checks[0].detail.contains("needs no root-of-trust check"));
        assert_eq!(
            extract::canonical(&document("zagros", "hygiene", &[])).unwrap(),
            r#"{"env":"zagros","mode":"hygiene","passed":true,"rows":[],"schema":"goat-root-of-trust/v1"}"#
        );
    }

    #[test]
    fn an_undeclared_environment_or_a_missing_eviction_flag_is_refused_before_any_check() {
        let t = tree(Some(&hardware_only()));
        let p = Path::new("/nonexistent");
        let o = Options {
            env: "other",
            ..opts("eviction", p, p, false)
        };
        assert_eq!(code(&run(t.path(), &o).unwrap_err()), "GB-241");
        let o = Options {
            bundle: None,
            ..opts("eviction", p, p, false)
        };
        assert_eq!(code(&run(t.path(), &o).unwrap_err()), "GB-242");
        let o = Options {
            version: Some("1/2"),
            ..opts("eviction", p, p, false)
        };
        assert_eq!(code(&run(t.path(), &o).unwrap_err()), "GB-242");
    }
}
