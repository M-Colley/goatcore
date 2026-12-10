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

use std::path::{Path, PathBuf};

use anyhow::Result;
use chrono::{DateTime, Utc};
use serde_json::{json, Value};

use crate::rebuild_record::{self, Kind};
use crate::{config, extract, update, Check, Report, EXIT_REFUSED};

pub const SCHEMA: &str = "goat-root-of-trust/v1";
const REFUSED: &str = "GB-673";

pub struct Options<'a> {
    pub env: &'a str,
    pub mode: &'a str,
    pub release_dir: Option<&'a Path>,
    pub version: Option<&'a str>,
    pub bundle: Option<&'a Path>,
    /// When the intruder may first have been in (RFC 3339): every record must
    /// be made after it.
    pub compromised_since: Option<&'a str>,
    /// The sites presumed compromised (ADR 1319 decision 1): every record
    /// must name the same.
    pub scope: &'a [String],
    /// The administrative workstation's signed record (row 6).
    pub workstation: Option<&'a Path>,
    /// The offline CA's signed custody record (row 5).
    pub custody: Option<&'a Path>,
    /// Each approver's signed token statement (row 4).
    pub tokens: &'a [PathBuf],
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

/// What rows 4 to 6 read beyond the checkout: `compromised_since` and the
/// signed records (crate::rebuild_record).
pub struct Records<'a> {
    pub env: &'a str,
    pub since: DateTime<Utc>,
    pub workstation: Option<&'a Path>,
    pub custody: Option<&'a Path>,
    pub tokens: &'a [PathBuf],
    /// The bytes of the goatbuilder that is running, for row 6.
    pub running: &'a [u8],
    /// The sites presumed compromised, sorted and unique.
    pub scope: &'a [String],
    /// The SHA-256 of each file the release row verified, or None when it
    /// did not pass.
    pub verified: Option<&'a [String]>,
}

impl Records<'_> {
    fn bound(&self) -> rebuild_record::Bound<'_> {
        rebuild_record::Bound {
            env: self.env,
            scope: self.scope,
            since: self.since,
        }
    }
}

/// Each approver's signed statement that their token was not used on a host
/// in scope: every file given must hold, and every approver must have one.
pub fn token_statements(approvers: &[(String, String)], rec: &Records) -> Result<(), String> {
    let mut stated: Vec<String> = Vec::new();
    for f in rec.tokens {
        let s = rebuild_record::read(f, Kind::Token, &rec.bound(), approvers)
            .map_err(|e| format!("a token statement does not hold: {e}"))?;
        rebuild_record::token(&s)?;
        stated.push(s.signer);
    }
    let missing: Vec<&str> = approvers
        .iter()
        .map(|(h, _)| h.as_str())
        .filter(|h| !stated.iter().any(|s| s == h))
        .collect();
    if missing.is_empty() {
        Ok(())
    } else {
        Err(format!(
            "no signed token statement (--token-statement <file>, {}) from: {}",
            Kind::Token.schema(),
            missing.join(", ")
        ))
    }
}

/// Row 4: key types and token statements built; the history half is not.
pub fn approvers_row(repo: &Path, groups: &[String], rec: &Records) -> Row {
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
    if seen.is_empty() {
        return row(
            WHAT,
            Outcome::Fail,
            "goatnet_rebuild_approvers is empty: an eviction rebuild needs at least one approver with a hardware key",
        );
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
    if let Err(e) = token_statements(&seen, rec) {
        return row(WHAT, Outcome::Fail, e);
    }
    row(
        WHAT,
        Outcome::NotBuilt,
        format!(
            "built part passed: every key on goatnet_rebuild_approvers is hardware-held and every approver signed a token statement ({}); not built: the list read at a signed commit older than compromised_since, and a second approver's signature on a later change",
            seen.iter().map(|(h, _)| h.as_str()).collect::<Vec<_>>().join(", ")
        ),
    )
}

/// The approvers of the environment, for rows 5 and 6; empty when row 4
/// could not read them (row 4 then says why).
fn approvers_of(repo: &Path, groups: &[String]) -> Vec<(String, String)> {
    let mut seen: Vec<(String, String)> = Vec::new();
    for g in groups {
        for e in extract::approvers(repo, g).unwrap_or_default() {
            if !seen.contains(&e) {
                seen.push(e);
            }
        }
    }
    seen
}

/// Row 5: the offline CA's custody record.
pub fn custody_row(approvers: &[(String, String)], rec: &Records) -> Row {
    const WHAT: &str = "offline CA";
    let Some(f) = rec.custody else {
        return row(
            WHAT,
            Outcome::Fail,
            format!(
                "no custody record given (--ca-custody <file>, a {} record signed by its custodian)",
                Kind::Custody.schema()
            ),
        );
    };
    match rebuild_record::read(f, Kind::Custody, &rec.bound(), approvers)
        .and_then(|s| rebuild_record::custody(&s, rec.since))
    {
        Ok(why) => row(WHAT, Outcome::Pass, why),
        Err(e) => row(WHAT, Outcome::Fail, e),
    }
}

/// Row 6: the administrative workstation's record.
pub fn workstation_row(approvers: &[(String, String)], rec: &Records) -> Row {
    const WHAT: &str = "administrative workstation";
    let Some(f) = rec.workstation else {
        return row(
            WHAT,
            Outcome::Fail,
            format!(
                "no workstation record given (--workstation <file>, a {} record signed by its operator)",
                Kind::Workstation.schema()
            ),
        );
    };
    match rebuild_record::read(f, Kind::Workstation, &rec.bound(), approvers)
        .and_then(|s| rebuild_record::workstation(&s, rec.running, rec.verified))
    {
        Ok(why) => row(WHAT, Outcome::Pass, why),
        Err(e) => row(WHAT, Outcome::Fail, e),
    }
}

/// The six rows of ADR 1319 decision 8, in its order.
pub fn rows(repo: &Path, groups: &[String], release: Row, rec: &Records) -> Vec<Row> {
    let approvers = approvers_of(repo, groups);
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
        approvers_row(repo, groups, rec),
        custody_row(&approvers, rec),
        workstation_row(&approvers, rec),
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
    let (Some(dir), Some(version), Some(bundle), Some(since)) =
        (o.release_dir, o.version, o.bundle, o.compromised_since)
    else {
        return Err(goat_errors::coded(
            "GB-242",
            "rebuild-check --mode eviction takes --release-dir <DIR>, --version <VERSION>, --bundle <BUNDLE> and --compromised-since <TIME>",
        )
        .into());
    };
    let since = DateTime::parse_from_rfc3339(since)
        .map_err(|e| {
            goat_errors::coded(
                "GB-242",
                format!("--compromised-since {since:?} is not an RFC 3339 time (2026-01-31T00:00:00Z): {e}"),
            )
        })?
        .with_timezone(&Utc);
    let mut scope: Vec<String> = o
        .scope
        .iter()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect();
    scope.sort();
    scope.dedup();
    if scope.is_empty() {
        return Err(goat_errors::coded(
            "GB-242",
            "rebuild-check --mode eviction takes --scope <SITE,...>: the sites presumed compromised",
        )
        .into());
    }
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
    // Row 6 compares the goatbuilder the workstation record names with the one
    // running; a binary that cannot read itself matches no record.
    let running = std::env::current_exe()
        .and_then(std::fs::read)
        .unwrap_or_default();
    let release = release_row(verified);
    // The files the release row verified, by SHA-256 (its SHA256SUMS), for
    // row 6: the workstation must run one of them.
    let digests: Option<Vec<String>> = (release.outcome == Outcome::Pass).then(|| {
        std::fs::read_to_string(dir.join("SHA256SUMS"))
            .unwrap_or_default()
            .lines()
            .filter_map(|l| l.split_whitespace().next().map(str::to_string))
            .collect()
    });
    let rec = Records {
        env: o.env,
        since,
        workstation: o.workstation,
        custody: o.custody,
        tokens: o.tokens,
        running: &running,
        scope: &scope,
        verified: digests.as_deref(),
    };
    let rows = rows(repo, &site_groups(&env), release, &rec);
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
            compromised_since: Some(SINCE),
            scope: scope(),
            workstation: None,
            custody: None,
            tokens: &[],
            json,
            table: None,
        }
    }

    const SINCE: &str = "2026-01-01T00:00:00Z";

    /// This eviction's scope.
    fn scope() -> &'static [String] {
        Box::leak(vec!["zagros".to_string()].into_boxed_slice())
    }

    fn since() -> DateTime<Utc> {
        DateTime::parse_from_rfc3339(SINCE)
            .unwrap()
            .with_timezone(&Utc)
    }

    /// No signed record given.
    fn no_records() -> Records<'static> {
        Records {
            env: "zagros",
            since: since(),
            workstation: None,
            custody: None,
            tokens: &[],
            running: b"",
            scope: scope(),
            verified: None,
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
            &no_records(),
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

    /// Hardware keys and no token statements: the row fails naming each
    /// approver whose statement is missing.
    #[test]
    fn hardware_keys_without_token_statements_fail_the_approver_row() {
        let t = tree(Some(&hardware_only()));
        let r = approvers_row(t.path(), &groups(), &no_records());
        assert_eq!(r.outcome, Outcome::Fail);
        assert!(
            r.reason.ends_with("goat-rebuild-token/v1) from: ana, ben"),
            "{}",
            r.reason
        );
    }

    #[test]
    fn an_empty_approver_list_fails_the_row() {
        let t = tree(Some("goatnet_rebuild_approvers: []\n"));
        let r = approvers_row(t.path(), &groups(), &no_records());
        assert_eq!(r.outcome, Outcome::Fail);
        assert!(r.reason.contains("is empty"), "{}", r.reason);
    }

    #[test]
    fn a_key_that_is_not_hardware_fails_the_approver_row_naming_its_holder() {
        let t = tree(Some(&format!(
            "{}- handle: cy\n  ssh_key: \"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample\"\n",
            hardware_only()
        )));
        let r = approvers_row(t.path(), &groups(), &no_records());
        assert_eq!(r.outcome, Outcome::Fail);
        assert!(r.reason.ends_with(": cy (ssh-ed25519)"), "{}", r.reason);
        assert!(!r.reason.contains("ana"), "{}", r.reason);
    }

    /// No list is a FAIL row carrying GB-652's refusal, so the other rows are
    /// still reported.
    #[test]
    fn no_approver_list_fails_the_row_with_gb_652() {
        let t = tree(None);
        let r = approvers_row(t.path(), &groups(), &no_records());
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
        let rows = rows(t.path(), &groups(), pass, &no_records());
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
        assert!(m.contains("5 of 6 rows did not pass: images (NOT BUILT), configuration commits (NOT BUILT), extract signer and approvers (FAIL), offline CA (FAIL), administrative workstation (FAIL)"), "{m}");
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
            &no_records(),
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
        let o = Options {
            compromised_since: None,
            ..opts("eviction", p, p, false)
        };
        assert_eq!(code(&run(t.path(), &o).unwrap_err()), "GB-242");
        let o = Options {
            scope: &[],
            ..opts("eviction", p, p, false)
        };
        assert_eq!(code(&run(t.path(), &o).unwrap_err()), "GB-242");
        let o = Options {
            compromised_since: Some("last week"),
            ..opts("eviction", p, p, false)
        };
        assert_eq!(code(&run(t.path(), &o).unwrap_err()), "GB-242");
    }

    /// An ed25519 key made in `dir`: its private key path and public key line.
    /// Hardware keys cannot be made in a test; the key-type gate is tested on
    /// literal sk keys above, and the signatures here on ed25519 keys.
    fn keygen(dir: &Path, name: &str) -> (PathBuf, String) {
        let k = dir.join(name);
        let st = std::process::Command::new("ssh-keygen")
            .args(["-q", "-t", "ed25519", "-N", "", "-C", name, "-f"])
            .arg(&k)
            .status()
            .unwrap();
        assert!(st.success());
        let public = std::fs::read_to_string(dir.join(format!("{name}.pub"))).unwrap();
        (k, public.trim().to_string())
    }

    /// Write `body` to `dir/name` and sign it with `key` in `ns`.
    fn signed(dir: &Path, name: &str, body: &Value, key: &Path, ns: &str) -> PathBuf {
        let f = dir.join(name);
        std::fs::write(&f, serde_json::to_vec(body).unwrap()).unwrap();
        let st = std::process::Command::new("ssh-keygen")
            .args(["-q", "-Y", "sign", "-n", ns, "-f"])
            .arg(key)
            .arg(&f)
            .status()
            .unwrap();
        assert!(st.success());
        f
    }

    fn sha(b: &[u8]) -> String {
        use sha2::{Digest, Sha256};
        format!("{:x}", Sha256::digest(b))
    }

    const RUNNING: &[u8] = b"the goatbuilder that runs";
    const MEDIA: &str = "0f0e0d0c0b0a09080706050403020100f0e0d0c0b0a090807060504030201000";

    fn workstation_body(time: &str) -> Value {
        json!({"schema": "goat-rebuild-workstation/v1", "env": "zagros", "scope": ["zagros"], "compromised_since": SINCE, "operator": "ana", "time": time,
               "media_sha256": MEDIA, "never_joined": true, "goatbuilder_sha256": sha(RUNNING)})
    }

    fn with<'a>(rec: Records<'a>, f: impl FnOnce(&mut Records<'a>)) -> Records<'a> {
        let mut r = rec;
        f(&mut r);
        r
    }

    /// The workstation row passes on a record its operator signed after
    /// compromised_since, naming the goatbuilder that runs; each departure
    /// fails it with its reason.
    #[test]
    fn the_workstation_row_passes_only_on_its_operators_signed_record() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (cy, _) = keygen(d.path(), "cy");
        let list = vec![("ana".to_string(), ana_pub)];
        let ns = Kind::Workstation.namespace();
        let verified: &'static [String] =
            Box::leak(vec![sha(b"another file"), sha(RUNNING)].into_boxed_slice());
        let base = || Records {
            running: RUNNING,
            verified: Some(verified),
            ..no_records()
        };

        let good = signed(
            d.path(),
            "ws.json",
            &workstation_body("2026-02-01T00:00:00Z"),
            &ana,
            ns,
        );
        let r = workstation_row(&list, &with(base(), |r| r.workstation = Some(&good)));
        assert_eq!(r.outcome, Outcome::Pass, "{}", r.reason);
        assert!(
            r.reason.starts_with("ana recorded at 2026-02-01"),
            "{}",
            r.reason
        );

        let cases: Vec<(&str, Value, &Path, &str, &str)> = vec![
            (
                "early.json",
                workstation_body("2025-12-31T00:00:00Z"),
                &ana,
                ns,
                "not after compromised_since",
            ),
            (
                "ns.json",
                workstation_body("2026-02-01T00:00:00Z"),
                &ana,
                Kind::Custody.namespace(),
                "does not verify",
            ),
            (
                "cy.json",
                workstation_body("2026-02-01T00:00:00Z"),
                &cy,
                ns,
                "does not verify",
            ),
            (
                "joined.json",
                {
                    let mut b = workstation_body("2026-02-01T00:00:00Z");
                    b["never_joined"] = json!(false);
                    b
                },
                &ana,
                ns,
                "never joined",
            ),
            (
                "other.json",
                {
                    let mut b = workstation_body("2026-02-01T00:00:00Z");
                    b["goatbuilder_sha256"] = json!(sha(b"another"));
                    b
                },
                &ana,
                ns,
                "but the goatbuilder running is",
            ),
            (
                "env.json",
                {
                    let mut b = workstation_body("2026-02-01T00:00:00Z");
                    b["env"] = json!("other");
                    b
                },
                &ana,
                ns,
                "is for environment",
            ),
            (
                "kind.json",
                {
                    let mut b = workstation_body("2026-02-01T00:00:00Z");
                    b["schema"] = json!("goat-rebuild-custody/v1");
                    b
                },
                &ana,
                ns,
                "is not a goat-rebuild-workstation/v1 record",
            ),
            (
                "scope.json",
                {
                    let mut b = workstation_body("2026-02-01T00:00:00Z");
                    b["scope"] = json!(["zagros", "other"]);
                    b
                },
                &ana,
                ns,
                "not this eviction's",
            ),
            (
                "since.json",
                {
                    let mut b = workstation_body("2026-02-01T00:00:00Z");
                    b["compromised_since"] = json!("2025-06-01T00:00:00Z");
                    b
                },
                &ana,
                ns,
                "not this eviction's",
            ),
        ];
        for (name, body, key, ns, want) in cases {
            let f = signed(d.path(), name, &body, key, ns);
            let r = workstation_row(&list, &with(base(), |r| r.workstation = Some(&f)));
            assert_eq!(r.outcome, Outcome::Fail, "{name}");
            assert!(r.reason.contains(want), "{name}: want {want}: {}", r.reason);
        }

        // A changed byte after signing; no signature beside it; no record at all.
        let f = d.path().join("ns.json");
        std::fs::copy(&good, &f).unwrap();
        let mut b = std::fs::read(&f).unwrap();
        b.push(b' ');
        std::fs::write(&f, b).unwrap();
        let r = workstation_row(&list, &with(base(), |r| r.workstation = Some(&f)));
        assert!(r.reason.contains("does not verify"), "{}", r.reason);
        let f = d.path().join("unsigned.json");
        std::fs::write(
            &f,
            serde_json::to_vec(&workstation_body("2026-02-01T00:00:00Z")).unwrap(),
        )
        .unwrap();
        let r = workstation_row(&list, &with(base(), |r| r.workstation = Some(&f)));
        assert!(r.reason.contains("no signature beside it"), "{}", r.reason);
        let r = workstation_row(&list, &base());
        assert_eq!(r.outcome, Outcome::Fail);
        assert!(r.reason.contains("--workstation <file>"), "{}", r.reason);
        // A goatbuilder that cannot read itself matches no record.
        let r = workstation_row(&list, &with(no_records(), |r| r.workstation = Some(&good)));
        assert!(r.reason.contains("could not be read"), "{}", r.reason);
        // The running goatbuilder must be one the release row verified.
        let other: &'static [String] = Box::leak(vec![sha(b"another file")].into_boxed_slice());
        let r = workstation_row(
            &list,
            &with(base(), |r| {
                r.workstation = Some(&good);
                r.verified = Some(other);
            }),
        );
        assert!(
            r.reason
                .contains("is not one of the binaries the release row verified"),
            "{}",
            r.reason
        );
        let r = workstation_row(
            &list,
            &with(base(), |r| {
                r.workstation = Some(&good);
                r.verified = None;
            }),
        );
        assert!(
            r.reason.contains("did not verify the release"),
            "{}",
            r.reason
        );
    }

    /// The offline CA passes when it was never on a host in scope, or was
    /// rotated after compromised_since.
    #[test]
    fn the_offline_ca_row_needs_custody_or_a_rotation_after_the_compromise() {
        let d = tempfile::tempdir().unwrap();
        let (ben, ben_pub) = keygen(d.path(), "ben");
        let list = vec![("ben".to_string(), ben_pub)];
        let ns = Kind::Custody.namespace();
        let body = |extra: Value| {
            let mut b = json!({"schema": "goat-rebuild-custody/v1", "env": "zagros", "scope": ["zagros"], "compromised_since": SINCE, "custodian": "ben",
                               "time": "2026-02-01T00:00:00Z", "ca_sha256": MEDIA});
            for (k, v) in extra.as_object().unwrap() {
                b[k] = v.clone();
            }
            b
        };
        for (name, extra, pass, want) in [
            (
                "kept.json",
                json!({"never_on_host_in_scope": true}),
                true,
                "was never on a host in scope",
            ),
            (
                "rotated.json",
                json!({"rotated_at": "2026-01-15T00:00:00Z"}),
                true,
                "was rotated at 2026-01-15",
            ),
            (
                "stale.json",
                json!({"rotated_at": "2025-06-01T00:00:00Z"}),
                false,
                "rotate it again",
            ),
            (
                "neither.json",
                json!({}),
                false,
                "rotate the offline CA before the rebuild",
            ),
        ] {
            let f = signed(d.path(), name, &body(extra), &ben, ns);
            let r = custody_row(&list, &with(no_records(), |r| r.custody = Some(&f)));
            assert_eq!(r.outcome == Outcome::Pass, pass, "{name}: {}", r.reason);
            assert!(r.reason.contains(want), "{name}: {}", r.reason);
        }
        let r = custody_row(&list, &no_records());
        assert!(r.reason.contains("--ca-custody <file>"), "{}", r.reason);
    }

    /// Every approver needs a statement of their own; one signed by another
    /// approver's key, or saying anything else, does not count.
    #[test]
    fn each_approver_signs_a_token_statement_of_their_own() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (ben, ben_pub) = keygen(d.path(), "ben");
        let list = vec![("ana".to_string(), ana_pub), ("ben".to_string(), ben_pub)];
        let ns = Kind::Token.namespace();
        let stmt = |who: &str, ok: bool| {
            json!({"schema": "goat-rebuild-token/v1", "env": "zagros", "scope": ["zagros"], "compromised_since": SINCE, "approver": who,
                                               "time": "2026-02-01T00:00:00Z", "token_not_used_in_scope": ok})
        };
        let a = signed(d.path(), "ana.json", &stmt("ana", true), &ana, ns);
        let b = signed(d.path(), "ben.json", &stmt("ben", true), &ben, ns);
        let both = [a.clone(), b];
        assert_eq!(
            token_statements(&list, &with(no_records(), |r| r.tokens = &both)),
            Ok(())
        );
        let one = [a.clone()];
        let e = token_statements(&list, &with(no_records(), |r| r.tokens = &one)).unwrap_err();
        assert!(e.ends_with("from: ben"), "{e}");
        let forged = [
            a.clone(),
            signed(d.path(), "forged.json", &stmt("ben", true), &ana, ns),
        ];
        let e = token_statements(&list, &with(no_records(), |r| r.tokens = &forged)).unwrap_err();
        assert!(e.contains("does not verify for ben"), "{e}");
        let used = [
            a,
            signed(d.path(), "used.json", &stmt("ben", false), &ben, ns),
        ];
        let e = token_statements(&list, &with(no_records(), |r| r.tokens = &used)).unwrap_err();
        assert!(e.contains("token_not_used_in_scope: true"), "{e}");
    }
}
