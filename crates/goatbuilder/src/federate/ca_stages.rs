//! `goatbuilder federate rotate <partner> ca [<stage>]`: the stages of our
//! CA's rotation (ADR 1242; docs/design/federation-key-rotation.md §4).
//!
//! Built: the stage word (an unknown one is GB-282), the status a run with no
//! stage word prints (changing nothing), and each stage's preconditions
//! (GB-318; the CA rotation record's own refusals are GB-319), and the runs
//! of announce, switch (with `switch --back`), retire, gap and distrust.

use std::path::Path;

use anyhow::Result;

use super::ca_rotation::{self, Record};

/// The stage words, in the order a planned rotation runs them.
pub const STAGES: &[&str] = &["announce", "switch", "retire", "gap", "distrust"];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Stage {
    Announce,
    Switch,
    Retire,
    Gap,
    Distrust,
}

impl Stage {
    pub fn word(self) -> &'static str {
        match self {
            Stage::Announce => "announce",
            Stage::Switch => "switch",
            Stage::Retire => "retire",
            Stage::Gap => "gap",
            Stage::Distrust => "distrust",
        }
    }
}

/// What `rotate <partner> ca` was given after `ca`.
#[derive(Debug, Clone, Default)]
pub struct CaArgs {
    pub stage: Option<String>,
    pub next_ca: Option<std::path::PathBuf>,
    pub compromised: bool,
    /// `switch --back`: put back the pairs the switch replaced.
    pub back: bool,
    /// `switch --and-retire`: switch and retire in one run.
    pub and_retire: bool,
    /// `distrust --fingerprint`: the partner's CA to stop trusting.
    pub fingerprint: Option<String>,
    /// `distrust --data-from-partner-stops`: the distrust may leave no CA of theirs trusted.
    pub data_from_partner_stops: bool,
}

/// Where phase 8 keeps the pairs a switch replaced, in `<work>/pki`, until
/// phase 14 passes (the leaf helper's KEPT_PAIRS).
pub const KEPT_PAIRS: &str = ".switch-previous";

/// After phase 14 passed, while the record says switched or gap: the pairs a
/// switch kept are removed; a gap rotation is complete (the record says
/// retired, the gap's new CA current, no next). Nothing else is touched.
/// Returns what could not be removed (GB-254, naming it), for the run's rows.
pub fn after_phase_14(paths: &super::run::Paths) -> Vec<String> {
    let Some(p) = paths.ca_rotation.as_ref() else {
        return Vec::new();
    };
    let record = ca_rotation::read(p).ok().flatten();
    let stage = record.as_ref().map(|r| r.stage.clone()).unwrap_or_default();
    if let Some(mut r) = record.filter(|r| r.stage == "gap") {
        if let Some(new) = r.next.take() {
            r.current = new;
        }
        r.next_cert_sha256 = None;
        r.stage = "retired".into();
        r.since = super::state::now();
        let _ = ca_rotation::write(p, &r);
    }
    if stage != "switched" && stage != "gap" {
        return Vec::new();
    }
    match remove_kept(&paths.pki) {
        Ok(()) => Vec::new(),
        Err(e) => vec![format!(
            "GB-254: {e:#}; the next switch removes it first or is refused"
        )],
    }
}

/// Remove the pairs a switch kept at `<pki>/.switch-previous`, if any; GB-254
/// naming it when they cannot be removed.
fn remove_kept(pki: &Path) -> Result<()> {
    let kept = pki.join(KEPT_PAIRS);
    match std::fs::symlink_metadata(&kept) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(file_error(&kept, "cannot be read", e)),
        Ok(m) if m.is_dir() => {
            std::fs::remove_dir_all(&kept).map_err(|e| file_error(&kept, "cannot be removed", e))
        }
        Ok(_) => std::fs::remove_file(&kept).map_err(|e| file_error(&kept, "cannot be removed", e)),
    }
}

/// What a stage's preconditions are decided on.
#[derive(Debug, Clone)]
pub struct Facts {
    pub partner: String,
    /// The peering selects package v2.
    pub v2: bool,
    /// The peering's CA rotation record, if any.
    pub record: Option<Record>,
    /// Our current CA's fingerprint, as our package carries it.
    pub current: String,
    /// The bytes of `--next-ca`.
    pub next_ca: Option<Vec<u8>>,
    /// `--compromised`.
    pub compromised: bool,
    /// Our `ca_fingerprint_next` in the agreement on disk.
    pub agreement_our_next: Option<String>,
    /// Phase 14 passed after the record entered its stage.
    pub phase_14_since_stage: bool,
    /// Phase 8 passed after the record's `since`: a switch's leaves are
    /// re-issued.
    pub phase_8_since_stage: bool,
    /// Phase 6 passed after the record's `since`: a `switch --and-retire`
    /// has composed the agreement naming our next CA alone.
    pub phase_6_since_stage: bool,
    /// `switch --and-retire`.
    pub and_retire: bool,
    /// The leaves our hosts present for this peering, read back: (which, the
    /// fingerprint of the CA that issued it). `None`: not read back.
    pub leaves: Option<Vec<(String, String)>>,
    /// How long `--next-ca` must still be valid beyond the agreement's term: a
    /// leaf's lifetime (FED_LEAF_DAYS).
    pub min_valid_seconds: i64,
    /// Seconds from now to the end of the agreement's term (the day its
    /// `expires` names), or why it cannot be read.
    pub term_seconds: std::result::Result<i64, String>,
    /// The term the next agreement is offered for: the declaration's
    /// `term_days` (phase 3's `expires` is today plus it), or why it cannot be
    /// read.
    pub term_days: std::result::Result<i64, String>,
    /// The declaration `term_days` was read from (or looked for at).
    pub term_days_source: String,
    /// Our CA as the goat profile derives it (`identity.ca_fingerprint`, what
    /// phase 3 puts in our package), or why it could not be derived.
    pub profile_ca: std::result::Result<String, String>,
    /// What the read-back of our leaves could not show (a failed read, bytes
    /// that differ from the host's file, a leaf no host answered for): retire
    /// refuses on any, never falling back to the host's file.
    pub leaf_faults: Vec<String>,
    /// The CAs the agreement on disk names for the partner: its
    /// `ca_fingerprint`, then on an agreement v2 its `ca_fingerprint_next`.
    pub their_set: Vec<String>,
    /// The CAs the agreement on disk names for us.
    pub ours_set: Vec<String>,
    /// `distrust --fingerprint`.
    pub distrust: Option<String>,
    /// `distrust --data-from-partner-stops`.
    pub data_from_partner_stops: bool,
}

/// One leaf as `peering-leaf-readback.yml` read it from a running container.
#[derive(Debug, Clone, Default, serde::Deserialize)]
pub struct ReadBack {
    pub which: String,
    #[serde(default)]
    pub host: String,
    #[serde(default)]
    pub container: String,
    #[serde(default)]
    pub path: String,
    pub read_rc: i64,
    #[serde(default)]
    pub read_error: String,
    #[serde(default)]
    pub inside_sha256: String,
    #[serde(default)]
    pub inside_b64: String,
    #[serde(default)]
    pub host_sha256: String,
    /// The host leaf file's mtime, seconds since the epoch (0: not read).
    #[serde(default)]
    pub host_mtime: f64,
    /// The container's State.StartedAt (RFC 3339; empty: not read).
    #[serde(default)]
    pub started_at: String,
    #[serde(default)]
    pub started_error: String,
    /// `<cert_dir>/.restart-pending` is present (the edge).
    #[serde(default)]
    pub restart_pending: bool,
}

/// The leaves our hosts present for a peering: the edge's two and the
/// republisher's.
pub const LEAVES: &[&str] = &["edge outward", "edge inward", "core republisher"];

/// The leaves read back, judged: (`<which> on <host>`, the CA that issued it:
/// `next_fp` when `next_ca_pem`'s key signed it), and the faults retire refuses
/// on. retire requires each container started after its leaf file was written
/// and no restart pending.
pub fn judge_readback(
    rows: &[ReadBack],
    next_ca_pem: &[u8],
    next_fp: &str,
) -> (Vec<(String, String)>, Vec<String>) {
    use base64::Engine;
    let next_der = x509_parser::pem::Pem::iter_from_buffer(next_ca_pem)
        .filter_map(|b| b.ok())
        .find(|b| b.label == "CERTIFICATE")
        .map(|b| b.contents);
    let next_cert = next_der
        .as_deref()
        .and_then(|d| x509_parser::parse_x509_certificate(d).ok().map(|(_, c)| c));
    let mut leaves = Vec::new();
    let mut faults = Vec::new();
    for r in rows {
        let label = format!("{} on {}", r.which, r.host);
        if r.read_rc != 0 {
            faults.push(format!("{label}: the read from inside {} failed ({}); retire never falls back to the host's file", r.container, r.read_error.trim()));
            continue;
        }
        if r.restart_pending {
            faults.push(format!("{label}: a restart of {} is pending (.restart-pending in its certificate directory); retire requires no pending restart", r.container));
        }
        match chrono::DateTime::parse_from_rfc3339(r.started_at.trim()) {
            Err(_) => faults.push(format!(
                "{label}: the start time of {} was not read ({}); retire requires each container started after its leaf was written",
                r.container,
                if r.started_error.trim().is_empty() { format!("'{}'", r.started_at) } else { r.started_error.trim().to_string() }
            )),
            Ok(started) => {
                let started_s = started.timestamp() as f64 + f64::from(started.timestamp_subsec_nanos()) / 1e9;
                if r.host_mtime <= 0.0 {
                    faults.push(format!("{label}: the time {} was written was not read; retire requires each container started after its leaf was written", r.path));
                } else if started_s < r.host_mtime {
                    let written = chrono::DateTime::from_timestamp(r.host_mtime.trunc() as i64, (r.host_mtime.fract() * 1e9) as u32).map(|t| t.to_rfc3339()).unwrap_or_default();
                    faults.push(format!("{label}: {} started at {}, before its leaf {} was written at {written}; retire requires each container started after its leaf was written", r.container, r.started_at.trim(), r.path));
                }
            }
        }
        let bytes = base64::engine::general_purpose::STANDARD
            .decode(r.inside_b64.trim())
            .unwrap_or_default();
        let read_digest = sha256_of(&bytes);
        if bytes.is_empty() || read_digest.trim_start_matches("sha256:") != r.inside_sha256 {
            faults.push(format!("{label}: the read-back from {} is damaged (its bytes do not match the digest taken beside them)", r.container));
            continue;
        }
        if r.host_sha256.is_empty() || r.host_sha256 != r.inside_sha256 {
            faults.push(format!(
                "{label}: {} reads a leaf (sha256 {}) that differs from the host's file {} (sha256 {}); the running process presents what it reads, so retire decides on neither until they are the same (restart it, or run phase 12 again)",
                r.container,
                r.inside_sha256,
                r.path,
                if r.host_sha256.is_empty() { "none: no file" } else { r.host_sha256.as_str() }
            ));
            continue;
        }
        let parsed = x509_parser::pem::Pem::iter_from_buffer(&bytes)
            .filter_map(|b| b.ok())
            .find(|b| b.label == "CERTIFICATE");
        let Some(pem) = parsed else {
            faults.push(format!(
                "{label}: what {} reads at {} is not a certificate",
                r.container, r.path
            ));
            continue;
        };
        let Ok((_, leaf)) = x509_parser::parse_x509_certificate(&pem.contents) else {
            faults.push(format!(
                "{label}: what {} reads at {} is not a readable certificate",
                r.container, r.path
            ));
            continue;
        };
        let by_next = next_cert.as_ref().is_some_and(|ca| {
            leaf.issuer() == ca.subject() && leaf.verify_signature(Some(ca.public_key())).is_ok()
        });
        let by = if by_next {
            next_fp.to_string()
        } else {
            format!("another CA than {next_fp} (issuer {})", leaf.issuer())
        };
        leaves.push((label, by));
    }
    for w in LEAVES {
        if !rows.iter().any(|r| r.which == *w) {
            faults.push(format!("{w}: not read back; no host answered for it"));
        }
    }
    (leaves, faults)
}

/// Read back the leaves our hosts present for the peering, from the running
/// containers, with `peering-leaf-readback.yml` on the edge and core groups,
/// into a new folder under `<work>`. A play that fails is a fault, with what
/// it printed last.
fn read_back(repo: &Path, o: &super::Options, work: &Path) -> (Vec<ReadBack>, Vec<String>) {
    let edge_group = o
        .edge_group
        .map(String::from)
        .unwrap_or_else(|| format!("{}_edge", o.with));
    let core_group = format!("{}_core", o.with);
    let stamp = chrono::Utc::now().format("%Y%m%dT%H%M%SZ").to_string();
    let mut dir = work.join(format!("readback-{stamp}"));
    let mut n = 1;
    while dir.exists() {
        n += 1;
        dir = work.join(format!("readback-{stamp}-{n}"));
    }
    if let Err(e) = std::fs::create_dir_all(&dir) {
        return (
            Vec::new(),
            vec![format!(
                "the read-back folder {} cannot be made ({e})",
                dir.display()
            )],
        );
    }
    let work_s = work.display().to_string();
    let cmd = super::peering_play(
        repo,
        &work_s,
        &edge_group,
        &format!("{edge_group},{core_group}"),
        &format!(" -e fed_readback_dir='{}'", dir.display()),
        "peering-leaf-readback.yml",
    );
    let out = crate::runner::Cmd::new("sh")
        .arg("-c")
        .arg(&cmd)
        .stdin(std::process::Stdio::null())
        .output();
    match out {
        Ok(o) if o.status.success() => {}
        Ok(o) => {
            let said = String::from_utf8_lossy(&o.stdout).to_string()
                + &String::from_utf8_lossy(&o.stderr);
            let tail: Vec<&str> = said
                .lines()
                .rev()
                .take(8)
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
                .collect();
            return (
                Vec::new(),
                vec![format!(
                    "the read-back play failed (exit {}): {}; it ran: {cmd}",
                    o.status.code().unwrap_or(-1),
                    tail.join(" | ")
                )],
            );
        }
        Err(e) => {
            return (
                Vec::new(),
                vec![format!("the read-back play could not start ({e}): {cmd}")],
            )
        }
    }
    let mut rows = Vec::new();
    let mut faults = Vec::new();
    let mut files: Vec<std::path::PathBuf> = std::fs::read_dir(&dir)
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x == "json"))
        .collect();
    files.sort();
    for f in files {
        match std::fs::read(&f)
            .ok()
            .and_then(|b| serde_json::from_slice::<Vec<ReadBack>>(&b).ok())
        {
            Some(mut r) => rows.append(&mut r),
            None => faults.push(format!(
                "the read-back file {} is not readable",
                f.display()
            )),
        }
    }
    (rows, faults)
}

fn refuse(code: &str, msg: String) -> anyhow::Error {
    goat_errors::coded(code, msg).into()
}

/// GB-254: a file a stage reads or writes, named, with the system's reason.
fn file_error(path: &Path, what: &str, e: std::io::Error) -> anyhow::Error {
    refuse("GB-254", format!("{} {what} ({e})", path.display()))
}

/// GB-318, in the one shape its catalog entry matches.
fn not_yet(partner: &str, stage: &str, msg: String) -> anyhow::Error {
    refuse(
        "GB-318",
        format!("`rotate {partner} ca {stage}` cannot run yet: {msg}"),
    )
}

/// The stage `word` names, `None` for none (the status). An unknown word is
/// GB-282.
pub fn stage_of(partner: &str, word: Option<&str>) -> Result<Option<Stage>> {
    let Some(w) = word else { return Ok(None) };
    for s in [
        Stage::Announce,
        Stage::Switch,
        Stage::Retire,
        Stage::Gap,
        Stage::Distrust,
    ] {
        if s.word() == w {
            return Ok(Some(s));
        }
    }
    Err(refuse(
        "GB-282",
        format!(
            "`rotate {partner} ca {w}` names no stage of the CA rotation ({}); nothing ran. `rotate {partner} ca` alone prints where the rotation stands and the next stage",
            STAGES.join(", ")
        ),
    ))
}

fn under_way(r: &Option<Record>) -> Option<&Record> {
    r.as_ref().filter(|r| r.stage != "retired")
}

/// Where the rotation stands and the stage that comes next, changing nothing;
/// then the partner CAs this peering distrusted, and what the partner does next.
pub fn status(f: &Facts) -> String {
    let ours = our_status(f);
    let Some(r) = f.record.as_ref().filter(|r| !r.partner_retired.is_empty()) else {
        return ours;
    };
    let p = &f.partner;
    let named: Vec<String> = r
        .partner_retired
        .iter()
        .map(|d| format!("{} (since {})", d.fingerprint, d.at))
        .collect();
    format!(
        "{ours} Distrusted CAs of {p}, never trusted again: {}. Next for {p}: a package naming only CAs of theirs this peering trusts, which our phase 5 confirms; a package still naming a distrusted CA is refused (GB-319).",
        named.join(", ")
    )
}

fn our_status(f: &Facts) -> String {
    let p = &f.partner;
    match under_way(&f.record) {
        None => {
            let after = if f.record.as_ref().is_some_and(|r| r.compromised) {
                " The record marks a compromised CA: announce is refused for this peering."
            } else {
                ""
            };
            if f.v2 {
                format!("no rotation of our CA is under way on {p}. To rotate it without a gap: goatbuilder federate rotate {p} ca announce --next-ca <pem>, then switch, then retire.{after}")
            } else {
                format!("no rotation of our CA is under way on {p}. The peering runs package v1, whose package carries one CA, so our CA rotates with a gap: goatbuilder federate rotate {p} ca gap --next-ca <pem>.{after}")
            }
        }
        Some(r) => {
            let next = r.next.clone().unwrap_or_else(|| "none".into());
            let then = match r.stage.as_str() {
                "announced" => format!("next: goatbuilder federate rotate {p} ca switch, once the agreement both sides confirmed names {next} as our next CA and the announce run's phase 14 has passed; switch --and-retire also retires our old CA in the same run, so each of our nodes restarts once"),
                "switched" if r.retire => format!("switched and retiring in one run (switch --and-retire); next: goatbuilder federate rotate {p} ca retire once its phase 14 has passed, which reads back every leaf our hosts present and, when each is issued by {next}, records the rotation retired and runs no phase. The partner applies the agreement naming {next} alone (its phases 11 and 12) after our phase 14 passes"),
                "switched" => format!("next: goatbuilder federate rotate {p} ca retire, once every leaf our hosts present is read back as issued by {next}; until phase 14 passes, rotate {p} ca switch --back puts the old leaves back"),
                "switched-back" => format!("our leaves are issued by the current CA again; next: goatbuilder federate rotate {p} ca switch, once the fault is fixed"),
                "gap" => format!("next: the gap rotation completes when the partner has confirmed the agreement naming {next}"),
                other => format!("the record's stage '{other}' is not one this goatbuilder runs"),
            };
            format!(
                "our CA's rotation on {p} is {}: current {}, next {next}. {then}.",
                r.stage, r.current
            )
        }
    }
}

/// `sha256:<hex>` of `b`.
pub(crate) fn sha256_of(b: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    format!(
        "sha256:{}",
        Sha256::digest(b)
            .iter()
            .map(|x| format!("{x:02x}"))
            .collect::<String>()
    )
}

/// The fingerprint of `--next-ca`, checked: exactly one certificate and no
/// private key, a CA, not our current CA, never retired, valid long enough.
/// `resuming` is a gap run again with the file its record names: its first run
/// already made that CA our current one (phase 3 rewrote our package), so the
/// current-CA check does not apply; the CA it replaced is in the record's
/// retired list, which is still refused.
fn next_ca(f: &Facts, w: &str, resuming: bool) -> Result<String> {
    let p = &f.partner;
    let Some(bytes) = f.next_ca.as_ref() else {
        return Err(not_yet(p, w, format!("`rotate {p} ca` needs --next-ca <pem>, our next CA's certificate alone; nothing ran")));
    };
    let text = String::from_utf8_lossy(bytes);
    if text.contains("PRIVATE KEY") {
        return Err(not_yet(p, w, "--next-ca holds a private key; give our next CA's certificate alone, never its key. Nothing ran".to_string()));
    }
    let blocks: Vec<x509_parser::pem::Pem> =
        x509_parser::pem::Pem::iter_from_buffer(bytes.as_slice())
            .filter_map(|b| b.ok())
            .collect();
    let certs: Vec<_> = blocks.iter().filter(|b| b.label == "CERTIFICATE").collect();
    if certs.len() != 1 || blocks.len() != 1 {
        return Err(not_yet(p, w, format!("--next-ca must hold exactly one certificate, our next CA's (it holds {} PEM blocks, {} of them certificates); nothing ran", blocks.len(), certs.len())));
    }
    let der = certs[0].contents.as_slice();
    let (_, cert) = x509_parser::parse_x509_certificate(der).map_err(|e| {
        not_yet(
            p,
            w,
            format!("--next-ca is not a readable certificate ({e}); nothing ran"),
        )
    })?;
    let is_ca = cert
        .basic_constraints()
        .ok()
        .flatten()
        .is_some_and(|b| b.value.ca);
    if !is_ca {
        return Err(not_yet(p, w, "--next-ca is not a CA certificate (basicConstraints CA:TRUE); our next CA issues our leaves. Nothing ran".to_string()));
    }
    let term = match &f.term_seconds {
        Ok(t) => *t,
        Err(why) => return Err(not_yet(p, w, format!("--next-ca must stay valid for the agreement's term and a leaf's lifetime, and the agreement's term cannot be read: {why}. Nothing ran"))),
    };
    let declared = match &f.term_days {
        Ok(d) => d.saturating_mul(86_400),
        Err(why) => return Err(not_yet(p, w, format!("--next-ca must stay valid for the term the next agreement is offered for and a leaf's lifetime, and the declaration's term_days cannot be read: {why}. Nothing ran"))),
    };
    let need = term.max(declared).max(0) + f.min_valid_seconds;
    let left = cert.validity().not_after.timestamp() - chrono::Utc::now().timestamp();
    if left < need {
        return Err(not_yet(p, w, format!("--next-ca is valid for {left} more seconds; it must be valid for at least {need}: the longer of the agreement's term ({term} seconds left) and the term the next agreement is offered for (term_days of {}, {declared} seconds), plus a leaf's lifetime ({} seconds). Nothing ran", if f.term_days_source.is_empty() { "the declaration" } else { f.term_days_source.as_str() }, f.min_valid_seconds)));
    }
    use sha2::{Digest, Sha256};
    let fp = format!(
        "sha256:{}",
        Sha256::digest(der)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>()
    );
    if fp == f.current && !resuming {
        return Err(not_yet(
            p,
            w,
            format!("--next-ca is our current CA ({fp}); a next CA is a different CA. Nothing ran"),
        ));
    }
    if f.record.as_ref().is_some_and(|r| r.is_retired(&fp)) {
        return Err(refuse("GB-319", format!("--next-ca is {fp}, a CA this peering retired; a retired CA is never announced, switched to or placed again. Nothing ran")));
    }
    Ok(fp)
}

/// Retire and gap are driven by the goat profile: our package carries the CA
/// the profile derives (phase 3), so either waits, GB-318, until the profile
/// derives `want`, the CA the stage moves to (the site's CA has rotated).
fn profile_derives(f: &Facts, w: &str, want: &str) -> Result<()> {
    let p = &f.partner;
    match &f.profile_ca {
        Err(why) => Err(not_yet(p, w, format!("{w} waits until the goat profile derives our CA {want} (the site's CA has rotated), and the profile's CA cannot be derived: {why}. Nothing ran"))),
        Ok(got) if got != want => Err(not_yet(p, w, format!("{w} waits until the goat profile derives our CA {want}: rotate the site's CA first; the profile derives {got} now. Nothing ran"))),
        Ok(_) => Ok(()),
    }
}

/// A stage's checks (design §2.2), its preconditions and, for retire, the
/// leaves read back: `Ok` with the CA the stage moves to, or the refusal.
/// Nothing is written.
#[cfg(test)]
fn check(stage: Stage, f: &Facts) -> Result<Option<String>> {
    let to = preconditions(stage, f)?;
    if stage == Stage::Retire {
        retire_leaves(f, to.as_deref().unwrap_or_default())?;
    }
    Ok(to)
}

/// A stage's preconditions, all but retire's read-back of our leaves (which
/// `retire_leaves` decides once they are read).
fn preconditions(stage: Stage, f: &Facts) -> Result<Option<String>> {
    let p = &f.partner;
    let w = stage.word();
    match stage {
        Stage::Announce => {
            if !f.v2 {
                return Err(not_yet(p, w, format!("`rotate {p} ca announce` is for a package v2 peering; {p} runs package v1, whose package carries one CA, so our CA rotates with a gap: goatbuilder federate rotate {p} ca gap --next-ca <pem> (ADR 1242 decision 6). Nothing ran")));
            }
            if let Some(r) = under_way(&f.record) {
                // The same announce again, with the file the record names, resumes it.
                let resumes = r.stage == "announced"
                    && f.next_ca.as_ref().is_some_and(|b| {
                        r.next_cert_sha256.as_deref() == Some(sha256_of(b).as_str())
                    });
                if !resumes {
                    return Err(not_yet(p, w, format!("a rotation of our CA is under way on {p} (stage {}); finish it before announcing another. `rotate {p} ca` names the next stage. Nothing ran", r.stage)));
                }
            }
            if f.record.as_ref().is_some_and(|r| r.compromised) {
                return Err(not_yet(p, w, format!("the CA rotation record of {p} marks our CA compromised (gap --compromised); a compromised CA is never overlapped, so announce is refused (ADR 1242 decision 7). Nothing ran")));
            }
            next_ca(f, w, false).map(Some)
        }
        Stage::Switch if f.and_retire => {
            let Some(r) = f.record.as_ref() else {
                ca_rotation::require(Path::new("<the CA rotation record>"), "switch")?;
                unreachable!("switch never runs without a record");
            };
            // A switch --and-retire whose phase 8 has not passed since it was
            // recorded resumes; its first run checked the agreement and phase
            // 14, which its own phase 6 has since changed.
            let resumes = r.stage == "switched" && r.retire && !f.phase_8_since_stage;
            if r.stage == "switched" && r.retire && !resumes {
                return Err(not_yet(p, w, format!("the switch --and-retire recorded at {} has re-issued our leaves (phase 8 passed since); carry on with goatbuilder federate {p} --from 9, then goatbuilder federate rotate {p} ca retire once phase 14 has passed. Nothing ran", r.since)));
            }
            if r.stage == "switched" && !r.retire {
                return Err(not_yet(p, w, format!("a switch without --and-retire is under way on {p} (recorded at {}); finish it with goatbuilder federate rotate {p} ca retire. Nothing ran", r.since)));
            }
            if r.stage != "announced" && r.stage != "switched-back" && !resumes {
                return Err(not_yet(p, w, format!("switch follows announce, and the CA rotation record of {p} is at stage '{}'; start with goatbuilder federate rotate {p} ca announce --next-ca <pem>. Nothing ran", r.stage)));
            }
            let next = r.next.clone().unwrap_or_default();
            if !resumes && f.agreement_our_next.as_deref() != Some(next.as_str()) {
                return Err(not_yet(p, w, format!("switch is refused until the agreement both sides confirmed names our next CA {next} as ca_fingerprint_next; the agreement on disk names {}. Nothing ran", f.agreement_our_next.as_deref().unwrap_or("none"))));
            }
            if !resumes && !f.phase_14_since_stage {
                return Err(not_yet(p, w, format!("the announce run has not passed phase 14 since our next CA was announced; run goatbuilder federate {p} --from 5 until phase 14 passes, then switch. Nothing ran")));
            }
            profile_derives(f, w, &next)?;
            Ok(Some(next))
        }
        Stage::Switch => {
            let Some(r) = f.record.as_ref() else {
                ca_rotation::require(Path::new("<the CA rotation record>"), "switch")?;
                unreachable!("switch never runs without a record");
            };
            // A switch whose phase 8 has not passed since it was recorded resumes.
            let resumes = r.stage == "switched" && !f.phase_8_since_stage;
            if r.stage == "switched" && !resumes {
                return Err(not_yet(p, w, format!("the switch recorded at {} has re-issued our leaves (phase 8 passed since); carry on with goatbuilder federate {p} --from 9, and retire once phase 14 has passed. Nothing ran", r.since)));
            }
            if r.retire && r.stage == "switched" {
                return Err(not_yet(p, w, format!("the switch under way on {p} retires our old CA in the same run (switch --and-retire, recorded at {}); carry it on with goatbuilder federate rotate {p} ca switch --and-retire. Nothing ran", r.since)));
            }
            if r.stage != "announced" && r.stage != "switched-back" && !resumes {
                return Err(not_yet(p, w, format!("switch follows announce, and the CA rotation record of {p} is at stage '{}'; start with goatbuilder federate rotate {p} ca announce --next-ca <pem>. Nothing ran", r.stage)));
            }
            let next = r.next.clone().unwrap_or_default();
            if f.agreement_our_next.as_deref() != Some(next.as_str()) {
                return Err(not_yet(p, w, format!("switch is refused until the agreement both sides confirmed names our next CA {next} as ca_fingerprint_next; the agreement on disk names {}. Nothing ran", f.agreement_our_next.as_deref().unwrap_or("none"))));
            }
            if !resumes && !f.phase_14_since_stage {
                return Err(not_yet(p, w, format!("the announce run has not passed phase 14 since our next CA was announced; run goatbuilder federate {p} --from 5 until phase 14 passes, then switch. Nothing ran")));
            }
            Ok(Some(next))
        }
        Stage::Retire => {
            let Some(r) = f.record.as_ref() else {
                ca_rotation::require(Path::new("<the CA rotation record>"), "retire")?;
                unreachable!("retire never runs without a record");
            };
            if r.stage != "switched" {
                let after = if r.stage == "retired" && !r.retired.is_empty() {
                    format!(" If a retire stopped part way, its record is written: carry on with goatbuilder federate {p} --from 3")
                } else {
                    String::new()
                };
                return Err(not_yet(p, w, format!("retire follows switch, and the CA rotation record of {p} is at stage '{}'.{after} Nothing ran", r.stage)));
            }
            let next = r.next.clone().unwrap_or_default();
            profile_derives(f, w, &next)?;
            if !f.phase_14_since_stage {
                return Err(not_yet(p, w, format!("retire requires phase 14 passed since the switch recorded at {}; run goatbuilder federate {p} --from 9 until phase 14 passes, then retire. Nothing ran", r.since)));
            }
            // retire after a switch --and-retire runs no phase: it relies on
            // that switch's phase 6 having composed the agreement naming the
            // next CA alone.
            if r.retire && !f.phase_6_since_stage {
                return Err(not_yet(p, w, format!("retire after the switch --and-retire recorded at {} runs no phase, and requires that switch's phase 6 passed since its record; run goatbuilder federate {p} --from 3 until phase 14 passes, then retire. Nothing ran", r.since)));
            }
            Ok(Some(next))
        }
        Stage::Gap => {
            if f.v2 && !f.compromised {
                return Err(not_yet(p, w, format!("on a package v2 peering our CA rotates without a gap: announce, switch, retire (goatbuilder federate rotate {p} ca announce --next-ca <pem>). gap is for a package v1 peering, or with --compromised for a CA that may be compromised. Nothing ran")));
            }
            // The same gap again, with the file the record names, resumes it.
            let resumes = under_way(&f.record).is_some_and(|r| {
                r.stage == "gap"
                    && f.next_ca.as_ref().is_some_and(|b| {
                        r.next_cert_sha256.as_deref() == Some(sha256_of(b).as_str())
                    })
            });
            if let Some(r) = under_way(&f.record) {
                if !f.compromised && !resumes {
                    return Err(not_yet(p, w, format!("a rotation of our CA is under way on {p} (stage {}); finish it first, or pass --compromised if the CA may be compromised. Nothing ran", r.stage)));
                }
            }
            let next = next_ca(f, w, resumes)?;
            profile_derives(f, w, &next)?;
            Ok(Some(next))
        }
        Stage::Distrust => {
            let Some(given) = f.distrust.as_deref().filter(|g| !g.trim().is_empty()) else {
                return Err(not_yet(p, w, format!("`rotate {p} ca distrust` needs --fingerprint <sha256>, the fingerprint of the CA of {p}'s this peering stops trusting, read aloud. Nothing ran")));
            };
            let same = super::prompt::same_value;
            let ours = f.ours_set.iter().chain(std::iter::once(&f.current)).chain(
                f.record
                    .iter()
                    .flat_map(|r| r.next.iter().chain(r.retired.iter())),
            );
            if ours.into_iter().any(|o| same(o, given)) {
                return Err(not_yet(p, w, format!("{given} is our own CA, not one of {p}'s; distrust stops trusting the partner's CA. A CA of ours that may be compromised rotates with goatbuilder federate rotate {p} ca gap --next-ca <pem> --compromised. Nothing ran")));
            }
            let already = |fp: &str| f.record.as_ref().is_some_and(|r| r.is_partner_retired(fp));
            let Some(fp) = f.their_set.iter().find(|t| same(t, given)).cloned() else {
                if f.their_set.is_empty() {
                    return Err(not_yet(p, w, format!("the agreement on disk names no CA for {p} (no agreement.json in the working folder, or none of its parties is {p}); run the peering's phases to 6 first. Nothing ran")));
                }
                return Err(not_yet(p, w, format!("{given} is a CA the agreement on disk does not name for {p} (it names {}); distrust stops trusting one of those. Nothing ran", f.their_set.join(", "))));
            };
            let left: Vec<&String> = f
                .their_set
                .iter()
                .filter(|t| **t != fp && !already(t))
                .collect();
            if left.is_empty() && !f.data_from_partner_stops {
                return Err(not_yet(p, w, format!("distrusting {fp} leaves no CA of {p}'s trusted: data from {p} stops until {p} sends a package naming another CA and our phase 5 confirms it. To distrust it all the same, pass --data-from-partner-stops. Nothing ran")));
            }
            Ok(Some(fp))
        }
    }
}

/// `pem` without the certificates whose fingerprint is in `drop`: every other
/// certificate block kept, in its order, each ending in a newline. Text outside
/// a certificate block is not kept (their CA file holds certificates alone).
pub(crate) fn without_cas(pem: &[u8], drop: &[String]) -> Result<Vec<u8>> {
    let text = std::str::from_utf8(pem).map_err(|e| {
        refuse(
            "GB-318",
            format!("their CA file is not text ({e}); nothing was changed"),
        )
    })?;
    let mut out = String::new();
    let mut block: Option<String> = None;
    for line in text.lines() {
        let l = line.trim_end_matches('\r');
        if l.trim() == "-----BEGIN CERTIFICATE-----" {
            block = Some(format!("{l}\n"));
        } else if let Some(mut b) = block.take() {
            b.push_str(l);
            b.push('\n');
            if l.trim() == "-----END CERTIFICATE-----" {
                let fp = super::confirm::pem_fingerprints(b.as_bytes());
                if !fp
                    .iter()
                    .any(|f| drop.iter().any(|d| super::prompt::same_value(d, f)))
                {
                    out.push_str(&b);
                }
            } else {
                block = Some(b);
            }
        }
    }
    if block.is_some() {
        return Err(refuse(
            "GB-318",
            "their CA file ends inside a certificate block; nothing was changed".to_string(),
        ));
    }
    Ok(out.into_bytes())
}

/// retire's decision on the leaves read back from the running containers:
/// GB-318 on any fault the read-back shows, on no read-back, and on a leaf
/// issued by another CA than `next`.
fn retire_leaves(f: &Facts, next: &str) -> Result<()> {
    let (p, w) = (&f.partner, Stage::Retire.word());
    if !f.leaf_faults.is_empty() {
        return Err(not_yet(p, w, format!("retire is decided on the leaves read back from the running containers, and the read-back shows: {}. Nothing ran", f.leaf_faults.join("; "))));
    }
    let Some(leaves) = f.leaves.as_ref() else {
        return Err(not_yet(p, w, format!("the leaves our hosts present for {p} were not read back; retire is decided on the leaves read back from the hosts, never on the controller's copy. Nothing ran")));
    };
    let old: Vec<String> = leaves
        .iter()
        .filter(|(_, by)| by.as_str() != next)
        .map(|(w, by)| format!("{w} (issued by {by})"))
        .collect();
    if !old.is_empty() || leaves.is_empty() {
        return Err(not_yet(p, w, format!("retire waits until every leaf our hosts present for {p} is issued by our next CA {next}; read back still under another CA: {}. Nothing ran", if old.is_empty() { "no leaf read back".into() } else { old.join(", ") })));
    }
    Ok(())
}

/// What a stage would do, for --dry-run and --mock. Its preconditions have
/// held; nothing is read from a host, no key is checked and nothing is written.
fn plan(
    stage: Stage,
    o: &super::Options,
    f: &Facts,
    place: &Path,
    work: &Path,
    next: &str,
) -> crate::Report {
    let p = &f.partner;
    let rot = work.join(super::rotation::RECORD_FILE);
    let edge_group = o
        .edge_group
        .map(String::from)
        .unwrap_or_else(|| format!("{p}_edge"));
    let what = match stage {
        Stage::Announce => format!(
            "check that the CA key phase 8 reaches signs under our next CA {next}; write the CA rotation record {} (stage announced) and a copy of --next-ca beside it; name the rotation in {}; run phases {} to 14, phase 3 announcing {next}",
            place.display(),
            rot.display(),
            o.from.max(3)
        ),
        Stage::Switch if f.and_retire => format!(
            "{}; name the rotation in {}; run phases {} to 14: phase 3 our package naming {next} alone, phase 6 the agreement naming it alone, phase 8 re-issuing our leaves under it, phases 10 and 12 installing them and dropping our old CA, each node restarting once; then goatbuilder federate rotate {p} ca retire reads the leaves back and records the rotation retired",
            match f.record.as_ref().filter(|r| r.stage == "switched" && r.retire) {
                Some(r) => format!("resume the switch --and-retire {} recorded at {} (the record is kept)", r.id, r.since),
                None => format!("write the CA rotation record {} (stage switched, retire set)", place.display()),
            },
            rot.display(),
            o.from.max(3)
        ),
        Stage::Retire if f.record.as_ref().is_some_and(|r| r.retire) => format!(
            "read back the leaves our hosts present with peering-leaf-readback.yml on {edge_group},{p}_core; when every leaf is issued by our next CA {next}, write the CA rotation record {} (stage retired, {next} current, our old CA retired) and run no phase (phases 6 and 14 have passed since the switch --and-retire recorded at {})",
            place.display(),
            f.record.as_ref().map(|r| r.since.as_str()).unwrap_or_default()
        ),
        Stage::Switch => format!(
            "{}; run phases {} to 14, phase 8 re-issuing our leaves under our next CA {next}",
            match f.record.as_ref().filter(|r| r.stage == "switched") {
                Some(r) => format!("resume the switch {} recorded at {} (the record is kept)", r.id, r.since),
                None => format!("write the CA rotation record {} (stage switched)", place.display()),
            },
            o.from.max(8)
        ),
        Stage::Retire => format!(
            "read back the leaves our hosts present with peering-leaf-readback.yml on {edge_group},{p}_core; when every leaf is issued by our next CA {next}, write the CA rotation record {} (stage retired, {next} current, our old CA retired), name the rotation in {} and run phases {} to 14",
            place.display(),
            rot.display(),
            o.from.max(3)
        ),
        Stage::Gap => format!(
            "write the CA rotation record {} (stage gap, {next} next, our old CA retired) and a copy of --next-ca beside it; name the rotation in {}; run phases {} to 14, phase 8 re-issuing our leaves under {next}",
            place.display(),
            rot.display(),
            o.from.max(3)
        ),
        Stage::Distrust => format!(
            "add {next} to the distrusted CAs of {p} in the CA rotation record {} (no rotation of ours is started); write {} without it, and the file the edge mounts when its group names goat_zenoh_edge_partner_ca_path, keeping each old file beside it; run phases {} to 14, phase 12 checking the edge's partner CA file holds none of them",
            place.display(),
            work.join("theirs-ca.pem").display(),
            o.from.max(11)
        ),
    };
    plan_report(format!(
        "`goatbuilder federate rotate {p} ca {}` would: {what}",
        stage.word()
    ))
}

fn plan_report(detail: String) -> crate::Report {
    let checks = vec![
        crate::Check { name: "plan".into(), ok: true, detail, fix: None },
        crate::Check {
            name: "footer".into(),
            ok: true,
            detail: "PLAN ONLY (--dry-run or --mock): nothing above executed. No record or file was written, no key was checked and no play ran".into(),
            fix: None,
        },
    ];
    crate::Report::new("federate-rotate", checks, crate::EXIT_REFUSED)
}

/// Seconds from now to the end of the agreement's term, the day its
/// `expires` names (UTC); 0 when that is past.
pub(crate) fn term_left(agreement: &Path) -> std::result::Result<i64, String> {
    let bytes = std::fs::read(agreement)
        .map_err(|e| format!("no agreement at {} ({e})", agreement.display()))?;
    let v: serde_json::Value = serde_json::from_slice(&bytes)
        .map_err(|e| format!("the agreement at {} is not JSON ({e})", agreement.display()))?;
    let Some(expires) = v["expires"].as_str() else {
        return Err(format!(
            "the agreement at {} carries no expires",
            agreement.display()
        ));
    };
    let day = chrono::NaiveDate::parse_from_str(expires, "%Y-%m-%d")
        .map_err(|_| format!("the agreement's expires '{expires}' is not a YYYY-MM-DD date"))?;
    let end = day
        .succ_opt()
        .and_then(|d| d.and_hms_opt(0, 0, 0))
        .ok_or_else(|| format!("the agreement's expires '{expires}' has no next day"))?
        .and_utc();
    Ok((end - chrono::Utc::now()).num_seconds().max(0))
}

/// The `term_days` of the declaration phase 3 reads
/// ([`super::declaration::phase3_declaration`]: the peering's rendered one, or
/// the goat context's): phase 3 offers our package until today plus it.
fn declared_term_days(
    repo: &Path,
    peering: &crate::config::Peering,
) -> (std::result::Result<i64, String>, String) {
    match super::declaration::phase3_declaration(repo, Some(peering)) {
        Ok(path) => (term_days_at(&path), path.display().to_string()),
        Err(e) => (
            Err(format!(
                "the declaration phase 3 reads could not be found ({e})"
            )),
            String::new(),
        ),
    }
}

fn term_days_at(path: &Path) -> std::result::Result<i64, String> {
    let text = std::fs::read_to_string(path)
        .map_err(|e| format!("no declaration at {} ({e})", path.display()))?;
    let v: toml::Value = toml::from_str(&text)
        .map_err(|e| format!("the declaration {} is not TOML ({e})", path.display()))?;
    v.get("term_days")
        .and_then(|d| d.as_integer())
        .ok_or_else(|| {
            format!(
                "the declaration {} carries no integer term_days",
                path.display()
            )
        })
}

/// The CA rotation record's place: FED_CA_ROTATION_RECORD, else the edge
/// group's goat_federation_ca_rotation_record, else beside our CA state. One
/// inside the working folder is refused (GB-319).
fn record_place(
    repo: &Path,
    o: &super::Options,
    site: &str,
    work: &Path,
) -> Result<std::path::PathBuf> {
    let edge_group = o
        .edge_group
        .map(String::from)
        .unwrap_or_else(|| format!("{}_edge", o.with));
    let named = super::runenv::var("FED_CA_ROTATION_RECORD")
        .ok()
        .filter(|v| !v.is_empty())
        .or_else(|| {
            super::preflight::group_var(repo, &edge_group, "goat_federation_ca_rotation_record")
        })
        .map(std::path::PathBuf::from);
    let state = std::path::PathBuf::from(crate::settings::state_dir_abs(repo));
    ca_rotation::record_path(&state, site, o.with, named.as_deref(), work)
}

fn json_at(p: &Path) -> Option<serde_json::Value> {
    serde_json::from_slice(&std::fs::read(p).ok()?).ok()
}

/// `rotate <partner> ca [<stage>]`: the status, or a stage's preconditions.
pub fn run(repo: &Path, o: &super::Options, ca: &CaArgs) -> Result<crate::Report> {
    let stage = stage_of(o.with, ca.stage.as_deref())?;
    let cfg_path = super::config_path(repo, o);
    let cfg = crate::config::load(&cfg_path)?;
    let Some(peering) = cfg
        .peerings
        .iter()
        .find(|p| p.with == o.with && o.env.map(|e| p.environment == e).unwrap_or(true))
    else {
        return Err(refuse(
            "GB-149",
            format!(
                "peering '{}' is not declared in {} peerings — declare it first (C1)",
                o.with,
                cfg_path.display()
            ),
        ));
    };
    let work = std::path::PathBuf::from(super::work_dir(o));
    let place = record_place(repo, o, &peering.site, &work)?;
    let record = ca_rotation::read(&place)?;
    let ours = json_at(&work.join("ours.canonical.json"));
    let us = ours
        .as_ref()
        .and_then(|v| v["sovereign_id"].as_str().map(String::from));
    let current = ours
        .as_ref()
        .and_then(|v| v["identity"]["ca_fingerprint"].as_str().map(String::from))
        .or_else(|| record.as_ref().map(|r| r.current.clone()))
        .unwrap_or_default();
    let agreement = json_at(&work.join("agreement.json"));
    let agreement_our_next = agreement.as_ref().and_then(|a| {
        a["parties"]
            .as_array()?
            .iter()
            .find(|p| Some(p["sovereign_id"].as_str().unwrap_or_default().to_string()) == us)?
            ["ca_fingerprint_next"]
            .as_str()
            .map(String::from)
    });
    // The partner's party: the sovereign their half names, else the party that is not us.
    let them = json_at(&work.join("theirs.canonical.json"))
        .and_then(|v| v["sovereign_id"].as_str().map(String::from));
    let parties: Vec<serde_json::Value> = agreement
        .as_ref()
        .and_then(|a| a["parties"].as_array().cloned())
        .unwrap_or_default();
    let id = |p: &serde_json::Value| p["sovereign_id"].as_str().unwrap_or_default().to_string();
    let theirs_party = parties
        .iter()
        .find(|p| them.as_deref() == Some(id(p).as_str()))
        .or_else(|| {
            parties
                .iter()
                .find(|p| us.is_some() && us.as_deref() != Some(id(p).as_str()))
        });
    let ours_party = parties
        .iter()
        .find(|p| us.as_deref() == Some(id(p).as_str()))
        .or_else(|| {
            parties
                .iter()
                .find(|p| theirs_party.is_some_and(|t| id(t) != id(p)))
        });
    // A v1 agreement's member that names a next CA is not read (ADR 1242: v1 has none).
    let v2_agreement = agreement
        .as_ref()
        .is_some_and(|a| a["spec"].as_str() == Some("federation-agreement/v2"));
    let set_of = |p: Option<&serde_json::Value>| -> Vec<String> {
        let Some(p) = p else { return Vec::new() };
        let mut v: Vec<String> = p["ca_fingerprint"]
            .as_str()
            .map(String::from)
            .into_iter()
            .collect();
        if v2_agreement {
            v.extend(p["ca_fingerprint_next"].as_str().map(String::from));
        }
        v
    };
    let (their_set, ours_set) = (set_of(theirs_party), set_of(ours_party));
    let state = super::state::State::load(&work, o.with).ok();
    let passed_since = |n: u32| match (state.as_ref(), record.as_ref()) {
        (Some(st), Some(r)) => st
            .phases
            .get(&n)
            .is_some_and(|ph| ph.outcome == super::state::Outcome::Passed && ph.at > r.since),
        _ => false,
    };
    let (phase_6_since_stage, phase_8_since_stage, phase_14_since_stage) =
        (passed_since(6), passed_since(8), passed_since(14));
    let next_ca = match ca.next_ca.as_ref() {
        Some(path) => Some(std::fs::read(path).map_err(|e| {
            not_yet(
                o.with,
                ca.stage.as_deref().unwrap_or("?"),
                format!(
                    "--next-ca {} cannot be read ({e}); nothing ran",
                    path.display()
                ),
            )
        })?),
        None => None,
    };
    let site =
        super::verbs::resolve_site(&super::verbs::SiteArgs::default()).map_err(|e| e.to_string());
    let leaf_days: i64 = super::runenv::var("FED_LEAF_DAYS")
        .ok()
        .and_then(|d| d.parse().ok())
        .unwrap_or(90);
    let (term_days, term_days_source) = declared_term_days(repo, peering);
    let f = Facts {
        partner: o.with.to_string(),
        v2: peering.package_version() == "v2",
        record,
        current,
        next_ca,
        compromised: ca.compromised,
        agreement_our_next,
        phase_14_since_stage,
        phase_8_since_stage,
        phase_6_since_stage,
        and_retire: ca.and_retire,
        // Read back below, for retire only, once the record and the profile allow it.
        leaves: None,
        min_valid_seconds: leaf_days * 86_400,
        term_seconds: term_left(&work.join("agreement.json")),
        term_days,
        term_days_source,
        leaf_faults: Vec::new(),
        profile_ca: site.and_then(|site| {
            goat_federation::derive::ca_fingerprint(&site.ca_roots_path, &site.cert_path).outcome
        }),
        their_set,
        ours_set,
        distrust: ca.fingerprint.clone(),
        data_from_partner_stops: ca.data_from_partner_stops,
    };
    let Some(stage) = stage else {
        let checks = vec![crate::Check {
            name: "ca rotation".into(),
            ok: true,
            detail: format!("{} (record: {})", status(&f), place.display()),
            fix: None,
        }];
        return Ok(crate::Report::new(
            "federate-rotate",
            checks,
            crate::EXIT_REFUSED,
        ));
    };
    let mut f = f;
    if stage == Stage::Switch && ca.back {
        if ca.and_retire {
            return Err(not_yet(
                o.with,
                "switch",
                "--back and --and-retire undo and make a switch; give one. Nothing ran".into(),
            ));
        }
        return switch_back(repo, o, &f, &place, &work);
    }
    let to = preconditions(stage, &f)?;
    // --dry-run and --mock print the plan: nothing is read from a host, no key
    // is checked and nothing is written.
    if o.dry_run || o.mock.is_some() {
        return Ok(plan(
            stage,
            o,
            &f,
            &place,
            &work,
            to.as_deref().unwrap_or_default(),
        ));
    }
    // retire reads our leaves back from the running containers once its other
    // preconditions hold, and decides on them.
    if stage == Stage::Retire {
        let next = to.clone().unwrap_or_default();
        let (rows, mut faults) = read_back(repo, o, &work);
        let next_pem = std::fs::read(ca_rotation::next_cert_path(&place)).unwrap_or_default();
        let (leaves, more) = judge_readback(&rows, &next_pem, &next);
        faults.extend(more);
        f.leaves = Some(leaves);
        f.leaf_faults = faults;
        retire_leaves(&f, &next)?;
    }
    if stage == Stage::Announce {
        let edge_group = o
            .edge_group
            .map(String::from)
            .unwrap_or_else(|| format!("{}_edge", o.with));
        let inputs = super::preflight::derive_inputs(
            repo,
            &cfg,
            peering,
            &work.display().to_string(),
            &edge_group,
            None,
        );
        let next_path = ca.next_ca.clone().unwrap_or_default();
        signing_key_reaches(repo, &f, &inputs, &next_path)?;
    }
    match stage {
        Stage::Announce => announce(repo, o, &f, &place, to.unwrap_or_default()),
        Stage::Switch if f.and_retire => switch_and_retire(repo, o, &f, &place, &work),
        Stage::Switch => switch(repo, o, &f, &place),
        Stage::Retire if f.record.as_ref().is_some_and(|r| r.retire) => {
            complete_retire(o, &f, &place, &work)
        }
        Stage::Retire => retire(repo, o, &f, &place, &work),
        Stage::Gap => gap(repo, o, &f, &place, &work, to.unwrap_or_default()),
        Stage::Distrust => distrust(repo, o, &f, &place, &work, to.unwrap_or_default()),
    }
}

/// The distrust run (ADR 1242 decision 7, for the partner's CA): the record
/// first (the CA added to the partner's distrusted CAs; no rotation of ours is
/// started, so a new record's stage is `retired` and an existing record's stage
/// is kept), then every file an edge trusts as the partner's CA without every
/// distrusted CA (their CA file in the working folder, and the file the edge
/// mounts when its group names goat_zenoh_edge_partner_ca_path; each old file
/// kept beside it, 0600, the new one written beside it and renamed over it),
/// then phases 11 to 14: phase 12 checks the edge's partner CA file holds none
/// of them in either mode, so the edge accepts no leaf they issued. Phase 5 refuses a
/// package of theirs that still names one (GB-319). The same distrust again
/// resumes it: the record already names the CA, and the file is written again.
fn distrust(
    repo: &Path,
    o: &super::Options,
    f: &Facts,
    place: &Path,
    work: &Path,
    fp: String,
) -> Result<crate::Report> {
    let p = &f.partner;
    let left: Vec<&String> = f
        .their_set
        .iter()
        .filter(|t| **t != fp && !f.record.as_ref().is_some_and(|r| r.is_partner_retired(t)))
        .collect();
    if left.is_empty() {
        eprintln!("distrusting {fp} leaves no CA of {p}'s trusted: data from {p} stops until {p} sends a package naming another CA and our phase 5 confirms it (--data-from-partner-stops)");
    }
    let r = next_record(Change::Distrust, f, &fp).expect("distrust always writes its record");
    ca_rotation::write(place, &r)?;
    let distrusted: Vec<String> = r
        .partner_retired
        .iter()
        .map(|d| d.fingerprint.clone())
        .collect();
    // Every file an edge trusts as the partner's CA: phase 5's output, which an
    // edge that installs its certificates (goat_zenoh_edge_install_certs) copies,
    // and the file admission wrote for an edge that mounts it
    // (goat_zenoh_edge_partner_ca_path).
    drop_distrusted(&work.join("theirs-ca.pem"), &distrusted)?;
    if let Some(mounted) = super::admit::edge_partner_ca_path(repo, &super::run_edge_group(o)) {
        drop_distrusted(&mounted, &distrusted)?;
    }
    let from = o.from.max(11);
    let mut s = super::run::Surface {
        stage: "rotate",
        again: Some(format!(
            "goatbuilder federate {} {p} ca distrust --fingerprint {fp}{}",
            super::rotation::VERB,
            if left.is_empty() {
                " --data-from-partner-stops"
            } else {
                ""
            }
        )),
        resume: false,
        ..Default::default()
    };
    super::federate_with(repo, &super::Options { from, to: 14, ..*o }, &mut s)
}

/// `file` without the certificates of every CA in `distrusted`: the old file
/// kept beside it as `<name>.distrusted-<UTC time>` (0600), the new one written
/// beside it with the old file's mode and renamed over it. A missing file, or
/// one that holds none of them, is left as it is.
fn drop_distrusted(file: &Path, distrusted: &[String]) -> Result<()> {
    use std::io::Write;
    use std::os::unix::fs::PermissionsExt;
    let old = match std::fs::read(file) {
        Ok(b) => b,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(file_error(file, "cannot be read", e)),
    };
    let new = without_cas(&old, distrusted)?;
    if new == old {
        return Ok(());
    }
    let dir = file.parent().unwrap_or(Path::new("."));
    let name = file
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let stamp = chrono::Utc::now().format("%Y%m%dT%H%M%SZ");
    let mut kept = dir.join(format!("{name}.distrusted-{stamp}"));
    let mut n = 1;
    while kept.exists() {
        kept = dir.join(format!("{name}.distrusted-{stamp}-{n}"));
        n += 1;
    }
    std::fs::write(&kept, &old).map_err(|e| file_error(&kept, "cannot be written", e))?;
    std::fs::set_permissions(&kept, std::fs::Permissions::from_mode(0o600))
        .map_err(|e| file_error(&kept, "cannot be made 0600", e))?;
    let mode = std::fs::metadata(file)
        .map(|m| m.permissions().mode() & 0o777)
        .unwrap_or(0o644);
    let staged = dir.join(format!(".{name}.distrust"));
    {
        let mut w = std::fs::File::create(&staged)
            .map_err(|e| file_error(&staged, "cannot be written", e))?;
        w.write_all(&new)
            .and_then(|_| w.sync_all())
            .map_err(|e| file_error(&staged, "cannot be written", e))?;
    }
    std::fs::set_permissions(&staged, std::fs::Permissions::from_mode(mode))
        .map_err(|e| file_error(&staged, "cannot keep the old file's mode", e))?;
    std::fs::rename(&staged, file).map_err(|e| file_error(file, "cannot be replaced", e))?;
    if let Ok(d) = std::fs::File::open(dir) {
        let _ = d.sync_all();
    }
    Ok(())
}

/// Which run changes the record: a stage, or the form of one (`switch
/// --and-retire`, `switch --back`, retire after a switch --and-retire).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Change {
    Announce,
    Switch,
    SwitchAndRetire,
    Retire,
    CompleteRetire,
    Back,
    Gap,
    Distrust,
}

/// The record a run writes before anything it places or mints, from the
/// record `f` holds, once its preconditions have held. `next` is what the
/// preconditions answered: our next CA for announce and gap, the partner's CA
/// for distrust; the other runs take it from the record. `None`: the run
/// resumes its stage, and the record is kept as it is, unwritten. Nothing is
/// read or written here; the time and a new stage id are its only inputs
/// beyond `f`.
fn next_record(change: Change, f: &Facts, next: &str) -> Option<Record> {
    let now = super::state::now;
    let held = || f.record.clone();
    match change {
        Change::Announce => {
            let digest = sha256_of(f.next_ca.as_deref().unwrap_or_default());
            match held() {
                Some(r)
                    if r.stage == "announced"
                        && r.next_cert_sha256.as_deref() == Some(digest.as_str()) =>
                {
                    None
                }
                old => {
                    let mut r = Record::new("announced", &f.current);
                    if let Some(old) = old {
                        r.retired = old.retired;
                        r.compromised = old.compromised;
                        r.partner_retired = old.partner_retired;
                        r.partner_replaced = old.partner_replaced;
                    }
                    r.id = stage_id("ca-announce", &r);
                    r.next = Some(next.to_string());
                    r.next_cert_sha256 = Some(digest);
                    Some(r)
                }
            }
        }
        Change::Switch => {
            let mut r = held().expect("switch's preconditions require a record");
            // A resumed switch (stage switched, phase 8 not passed since) keeps
            // its record.
            if r.stage == "switched" {
                return None;
            }
            r.stage = "switched".into();
            r.id = stage_id("ca-switch", &r);
            r.since = now();
            Some(r)
        }
        Change::SwitchAndRetire => {
            let mut r = held().expect("switch's preconditions require a record");
            if r.stage == "switched" && r.retire {
                return None;
            }
            r.stage = "switched".into();
            r.retire = true;
            r.id = stage_id("ca-switch-retire", &r);
            r.since = now();
            Some(r)
        }
        Change::Retire | Change::CompleteRetire => Some(retire_record(f).0),
        Change::Back => Some(back_record(
            held().expect("switch --back requires a record"),
        )),
        Change::Gap => {
            let digest = sha256_of(f.next_ca.as_deref().unwrap_or_default());
            let resumed = f.record.as_ref().is_some_and(|r| {
                r.stage == "gap" && r.next_cert_sha256.as_deref() == Some(digest.as_str())
            });
            let mut r = held().unwrap_or_else(|| Record::new("gap", &f.current));
            if !resumed {
                let old = if f.current.is_empty() {
                    r.current.clone()
                } else {
                    f.current.clone()
                };
                if !old.is_empty() && old != next && !r.is_retired(&old) {
                    r.retired.push(old);
                }
                r.stage = "gap".into();
                r.next = Some(next.to_string());
                r.next_cert_sha256 = Some(digest);
                r.id = stage_id("ca-gap", &r);
                r.since = now();
            }
            r.compromised |= f.compromised;
            Some(r)
        }
        Change::Distrust => {
            let mut r = held().unwrap_or_else(|| Record::new("retired", &f.current));
            r.distrust_partner(next, &now());
            Some(r)
        }
    }
}

/// The announce run (design §2.2): the record first (stage announced, our
/// next CA, the digest of the exact file given, a new id unless resumed), a
/// copy of the next CA's certificate beside it, then `<work>/rotation.json`
/// naming the rotation so phase 3 measures a new package, then phases 3 to
/// 14. Every phase takes our next CA from the record (preflight: phase 3's
/// FED_NEXT_CA_FINGERPRINT, the directory step's and phase 8's
/// FED_NEXT_CA_CERT). No CA key is written, and announcing changes no leaf; the
/// key is read only by the check before it (`signing_key_reaches`).
fn announce(
    repo: &Path,
    o: &super::Options,
    f: &Facts,
    place: &Path,
    next: String,
) -> Result<crate::Report> {
    let bytes = f.next_ca.clone().unwrap_or_default();
    let record = match next_record(Change::Announce, f, &next) {
        Some(r) => {
            ca_rotation::write(place, &r)?;
            r
        }
        None => f
            .record
            .clone()
            .expect("an announce resumes only from its record"),
    };
    ca_rotation::write_next_cert(place, &bytes)?;
    let work = std::path::PathBuf::from(super::work_dir(o));
    record_rotation(&work, &record.id)?;
    let from = o.from.max(3);
    let mut s = super::run::Surface {
        stage: "rotate",
        again: (from <= 3).then(|| {
            format!(
                "goatbuilder federate {} {} ca announce --next-ca <pem>",
                super::rotation::VERB,
                o.with
            )
        }),
        resume: false,
        ..Default::default()
    };
    super::federate_with(repo, &super::Options { from, to: 14, ..*o }, &mut s)
}

/// The CA key phase 8 reaches (FED_CA_KEY, or the opt-in age key, each as set
/// for this run or derived from the deployment) is the key of our next CA and
/// signs: the leaf helper's `--check-signing-key` over the `--next-ca` file, which
/// keeps nothing. Announce runs it before anything is written, so the switch
/// that follows can issue under our next CA. GB-318 with what it said otherwise.
fn signing_key_reaches(
    repo: &Path,
    f: &Facts,
    inputs: &[super::preflight::Input],
    next_ca: &Path,
) -> Result<()> {
    let mut cmd =
        crate::runner::Cmd::new(repo.join("ops/federation/standup/mint-peering-leaves.sh"));
    cmd.arg("--check-signing-key")
        .arg(next_ca)
        .stdin(std::process::Stdio::null());
    for name in [
        "FED_CA_KEY",
        "FED_CA_KEY_FROM_AGE",
        "FED_CA_KEY_AGE",
        "FED_AGE_IDENTITY",
        "FED_CA_KEY_TMP",
    ] {
        let set = super::runenv::var(name).ok().filter(|v| !v.is_empty());
        let derived = inputs
            .iter()
            .find(|i| i.name == name)
            .and_then(|i| i.value.clone());
        match set.or(derived) {
            Some(v) => cmd.env(name, v),
            None => cmd.env_remove(name),
        };
    }
    let out = cmd.output().map_err(|e| {
        not_yet(
            &f.partner,
            "announce",
            format!("the CA key check could not start ({e}). Nothing ran"),
        )
    })?;
    if out.status.success() {
        return Ok(());
    }
    let said = String::from_utf8_lossy(&out.stderr)
        .lines()
        .filter(|l| !l.trim().is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    Err(not_yet(&f.partner, "announce", format!("the CA key phase 8 reaches must sign under our next CA before it is announced (the switch issues our leaves with it), and the check says: {}. Nothing ran", said.trim())))
}

/// `<work>/rotation.json` naming the rotation `id`, so phase 3 measures a new
/// package.
/// The id of a stage of our CA's rotation, written in the record and as the
/// nonce of `<work>/rotation.json`, which phase 3 reads: a new rotation id
/// (`rotation::new_rotation_id`), never the one the record holds, so a stage
/// started in the same second as the last still changes phase 3's input.
fn stage_id(prefix: &str, r: &Record) -> String {
    super::rotation::new_rotation_id(prefix, &|id| id == r.id)
}

fn record_rotation(work: &Path, id: &str) -> Result<()> {
    std::fs::create_dir_all(work).map_err(|e| file_error(work, "cannot be made", e))?;
    let rot = work.join(super::rotation::RECORD_FILE);
    let want = format!("{{\"key\":\"ca\",\"nonce\":\"{id}\"}}\n");
    if std::fs::read_to_string(&rot).ok().as_deref() != Some(want.as_str()) {
        std::fs::write(&rot, want).map_err(|e| file_error(&rot, "cannot be written", e))?;
    }
    Ok(())
}

/// The CA a retire replaces: our current CA as our package names it, or the
/// record's (`recorded`) when the package names none or already names `next`.
fn replaced(f: &Facts, recorded: &str, next: &str) -> String {
    if f.current.is_empty() || f.current == next {
        recorded.to_string()
    } else {
        f.current.clone()
    }
}

/// The record retire writes, after a switch or a switch --and-retire: stage
/// retired, the next CA current, no next, retire cleared, a new id and time,
/// and the CA it replaces retired for good; returned with that CA. The CA it
/// replaces is our current CA as our package names it, or the record's when
/// the package names none or already names the next CA. The next CA is never
/// retired.
fn retire_record(f: &Facts) -> (Record, String) {
    let mut r = f
        .record
        .clone()
        .expect("retire's preconditions require a record");
    let next = r
        .next
        .take()
        .expect("retire's preconditions require a next CA");
    let recorded = std::mem::replace(&mut r.current, next.clone());
    let old = replaced(f, &recorded, &next);
    if !old.is_empty() && old != next && !r.is_retired(&old) {
        r.retired.push(old.clone());
    }
    r.next_cert_sha256 = None;
    r.retire = false;
    r.stage = "retired".into();
    r.id = stage_id("ca-retire", &r);
    r.since = super::state::now();
    (r, old)
}

/// The retire run (design §2.2), once every leaf our hosts present was read
/// back under our next CA and the profile derives it: the record first (stage
/// retired, the next CA current, no next, the old CA retired for good, a new
/// id and time), the rotation recorded for phase 3, then phases 3 to 14. Our
/// package names one CA, phase 5 confirms it and phase 6 composes the
/// agreement naming it alone, so admission and the edge drop the old CA. A run
/// stopped after the record carries on with the plain run.
fn retire(
    repo: &Path,
    o: &super::Options,
    f: &Facts,
    place: &Path,
    work: &Path,
) -> Result<crate::Report> {
    let r = next_record(Change::Retire, f, "").expect("retire always writes its record");
    ca_rotation::write(place, &r)?;
    record_rotation(work, &r.id)?;
    let from = o.from.max(3);
    let mut s = super::run::Surface {
        stage: "rotate",
        again: Some(format!("goatbuilder federate {}", o.with)),
        resume: false,
        ..Default::default()
    };
    super::federate_with(repo, &super::Options { from, to: 14, ..*o }, &mut s)
}

/// The gap run (design §2.2), for a package v1 peering or a CA that may be
/// compromised, once the profile derives the new CA: the gap said before
/// anything moves; the record first (stage gap, the new CA as next, the old CA
/// retired at once, compromised set by --compromised and never cleared, a new
/// id and time) with a copy of the new CA's certificate beside it; the rotation
/// recorded for phase 3; then phases 3 to 14 with phase 8 re-issuing our leaves
/// (`--rotate`), after phase 6 has composed the agreement the partner confirmed.
/// Phase 14 passing completes the rotation (after_phase_14).
fn gap(
    repo: &Path,
    o: &super::Options,
    f: &Facts,
    place: &Path,
    work: &Path,
    next: String,
) -> Result<crate::Report> {
    let p = &f.partner;
    eprintln!("the gap rotation of our CA on {p}: data stops from whichever side moves first until the other has moved (our package and leaves name {next} alone; the partner trusts it once they confirm the new agreement)");
    let bytes = f.next_ca.clone().unwrap_or_default();
    let r = next_record(Change::Gap, f, &next).expect("gap always writes its record");
    ca_rotation::write(place, &r)?;
    ca_rotation::write_next_cert(place, &bytes)?;
    record_rotation(work, &r.id)?;
    let from = o.from.max(3);
    // Until phase 8 has re-issued our leaves, the command that carries on is
    // the same gap again (a resume: the record keeps its id); after it, the
    // plain run (rotation::after_phase).
    let again = format!(
        "goatbuilder federate {} {p} ca gap --next-ca <pem>{}",
        super::rotation::VERB,
        if f.compromised { " --compromised" } else { "" }
    );
    let mut s = super::run::Surface {
        stage: "rotate",
        again: (from <= 8).then_some(again),
        rotate_leaves: from <= 8,
        resume: false,
        ..Default::default()
    };
    super::federate_with(repo, &super::Options { from, to: 14, ..*o }, &mut s)
}

/// The switch run (design §2.2): the record first (stage switched, a new id
/// and time), then phases 8 to 14 with phase 8 re-issuing our leaves under
/// our next CA (`--rotate`; preflight's FED_CA_SIGNING=next from the record),
/// and phases 10 and 12 installing them. The agreement does not change. The CA
/// key is read only by phase 8, by the existing key path (FED_CA_KEY, or the
/// opt-in age key opened into a private temporary directory), and must be the
/// next CA's.
fn switch(repo: &Path, o: &super::Options, f: &Facts, place: &Path) -> Result<crate::Report> {
    // A resumed switch (stage switched, phase 8 not passed since) keeps its
    // record and the pairs its phase 8 kept. A fresh switch starts with none
    // kept: phase 8 keeps the pairs this switch replaces.
    if let Some(r) = next_record(Change::Switch, f, "") {
        let work = std::path::PathBuf::from(super::work_dir(o));
        remove_kept(&work.join("pki"))?;
        ca_rotation::write(place, &r)?;
    }
    let from = o.from.max(8);
    let mut s = super::run::Surface {
        stage: "rotate",
        // Until phase 8 has re-issued our leaves, the command that carries on
        // is the same switch (a resume); after it, the plain run
        // (rotation::after_phase), so following a stop never mints another set.
        again: (from <= 8).then(|| {
            format!(
                "goatbuilder federate {} {} ca switch",
                super::rotation::VERB,
                o.with
            )
        }),
        rotate_leaves: from <= 8,
        resume: false,
        ..Default::default()
    };
    super::federate_with(repo, &super::Options { from, to: 14, ..*o }, &mut s)
}

/// The switch --and-retire run (design §4, *Switch and retire in one run*):
/// the record first (stage switched, retire set, a new id and time), the
/// rotation recorded for phase 3, then phases 3 to 14 with phase 8 re-issuing
/// our leaves (`--rotate`). The record leaves the announced stages, so
/// preflight names no next CA: phase 3's package names our next CA alone (the
/// profile derives it), phase 6 composes the agreement naming it alone, and
/// phase 8 issues our leaves under it as our CA. Phases 10 and 12 install the
/// new leaves and drop our old CA together, so each node restarts once.
fn switch_and_retire(
    repo: &Path,
    o: &super::Options,
    f: &Facts,
    place: &Path,
    work: &Path,
) -> Result<crate::Report> {
    let next = f
        .record
        .as_ref()
        .and_then(|r| r.next.clone())
        .unwrap_or_default();
    eprintln!("switch --and-retire on {}: our package and the agreement name {next} alone, and phases 10 and 12 install our new leaves and drop our old CA together. The partner applies that agreement (its phases 11 and 12) only after our phase 14 has passed; before it, data from us stops from their edge's restart until ours", o.with);
    let r = match next_record(Change::SwitchAndRetire, f, "") {
        Some(r) => {
            remove_kept(&work.join("pki"))?;
            ca_rotation::write(place, &r)?;
            r
        }
        None => f
            .record
            .clone()
            .expect("switch's preconditions require a record"),
    };
    record_rotation(work, &r.id)?;
    let from = o.from.max(3);
    let mut s = super::run::Surface {
        stage: "rotate",
        // Until phase 8 has re-issued our leaves, the command that carries on
        // is the same switch --and-retire (a resume); after it, the plain run.
        again: (from <= 8).then(|| {
            format!(
                "goatbuilder federate {} {} ca switch --and-retire",
                super::rotation::VERB,
                o.with
            )
        }),
        rotate_leaves: from <= 8,
        resume: false,
        ..Default::default()
    };
    super::federate_with(repo, &super::Options { from, to: 14, ..*o }, &mut s)
}

/// retire after a switch --and-retire, once that switch's phases 6 and 14
/// have passed since its record and the leaves read back are each issued by
/// our next CA: the record says retired (retire_record) and no phase runs.
fn complete_retire(
    o: &super::Options,
    f: &Facts,
    place: &Path,
    work: &Path,
) -> Result<crate::Report> {
    let before = f
        .record
        .as_ref()
        .expect("retire's preconditions require a record");
    let since = before.since.clone();
    let next = before
        .next
        .clone()
        .expect("retire's preconditions require a next CA");
    let old = replaced(f, &before.current, &next);
    let r = next_record(Change::CompleteRetire, f, "").expect("retire always writes its record");
    ca_rotation::write(place, &r)?;
    let mut checks = vec![crate::Check {
        name: "ca rotation".into(),
        ok: true,
        detail: format!(
            "our CA's rotation on {} is retired: every leaf our hosts present is issued by {next}, now our current CA; {old} is retired for good (record: {}). This run ran no phase; phases 6 and 14 have passed since the switch --and-retire recorded at {since}",
            o.with,
            place.display()
        ),
        fix: None,
    }];
    if let Err(e) = remove_kept(&work.join("pki")) {
        checks.push(crate::Check {
            name: "warning".into(),
            ok: true,
            detail: format!("GB-254: {e:#}; the next switch removes it first or is refused"),
            fix: None,
        });
    }
    Ok(crate::Report::new(
        "federate-rotate",
        checks,
        crate::EXIT_OK,
    ))
}

/// The record `switch --back` writes: stage switched-back, a new id and time;
/// retire is cleared: the switch it belonged to is undone, so the next switch
/// decides it again.
fn back_record(mut r: Record) -> Record {
    r.stage = "switched-back".into();
    r.retire = false;
    r.id = stage_id("ca-back", &r);
    r.since = super::state::now();
    r
}

/// `switch --back`: before phase 14 has passed after a switch, put back the
/// pairs it replaced, by rename from `<work>/pki/.switch-previous`; the record
/// first (stage switched-back), then the pairs, then phases 8 to 14, whose
/// phase 8 validates our leaves under the current CA again (no
/// FED_CA_SIGNING). They still verify: the partner holds both of our CAs.
fn switch_back(
    repo: &Path,
    o: &super::Options,
    f: &Facts,
    place: &Path,
    work: &Path,
) -> Result<crate::Report> {
    let p = &f.partner;
    let Some(r) = f.record.as_ref() else {
        ca_rotation::require(place, "switch")?;
        unreachable!("switch never runs without a record");
    };
    if r.stage != "switched" {
        return Err(not_yet(p, "switch", format!("--back undoes a switch, and the CA rotation record of {p} is at stage '{}'. Nothing ran", r.stage)));
    }
    if r.retire && f.phase_6_since_stage {
        return Err(not_yet(p, "switch", format!("--back cannot undo the switch --and-retire recorded at {}: its phase 6 composed the agreement naming our next CA alone, so our old leaves would no longer be trusted. Carry it on with goatbuilder federate {p} --from 7. Nothing ran", r.since)));
    }
    let kept = work.join("pki").join(KEPT_PAIRS);
    let files: Vec<std::path::PathBuf> = match std::fs::symlink_metadata(&kept) {
        Ok(m) if m.is_dir() => std::fs::read_dir(&kept)
            .map_err(|e| file_error(&kept, "cannot be read", e))?
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.is_file())
            .collect(),
        _ => Vec::new(),
    };
    if files.is_empty() {
        return Err(not_yet(p, "switch", format!("--back puts back the old leaves kept at {}, and none are kept there (phase 14 passed after the switch, or they were never kept). Nothing ran", kept.display())));
    }
    if o.dry_run || o.mock.is_some() {
        return Ok(plan_report(format!(
            "`goatbuilder federate rotate {p} ca switch --back` would: write the CA rotation record {} (stage switched-back); put back the {} files kept at {} by rename; run phases {} to 14, phase 8 validating our leaves under our current CA",
            place.display(),
            files.len(),
            kept.display(),
            o.from.max(8)
        )));
    }
    let r = next_record(Change::Back, f, "").expect("switch --back always writes its record");
    ca_rotation::write(place, &r)?;
    for f in &files {
        let name = f.file_name().expect("a file in the kept pairs");
        std::fs::rename(f, work.join("pki").join(name))
            .map_err(|e| file_error(f, "cannot be put back", e))?;
    }
    std::fs::remove_dir(&kept).map_err(|e| file_error(&kept, "cannot be removed", e))?;
    let from = o.from.max(8);
    let mut s = super::run::Surface {
        stage: "rotate",
        resume: false,
        ..Default::default()
    };
    super::federate_with(repo, &super::Options { from, to: 14, ..*o }, &mut s)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::federate::ca_rotation::Record;

    fn code(e: &anyhow::Error) -> &str {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.as_str())
            .unwrap_or_default()
    }

    /// A certificate, PEM: a CA unless `leaf`, valid for `days` from now.
    fn cert(cn: &str, leaf: bool, days: i64) -> String {
        let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
        p.distinguished_name.push(rcgen::DnType::CommonName, cn);
        if !leaf {
            p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
        }
        let now = time::OffsetDateTime::now_utc();
        p.not_before = now - time::Duration::days(1);
        p.not_after = now + time::Duration::days(days);
        p.self_signed(&key).unwrap().pem()
    }

    fn fp(pem: &str) -> String {
        crate::federate::confirm::pem_fingerprints(pem.as_bytes())[0].clone()
    }

    const OURS: &str = "sha256:1111111111111111111111111111111111111111111111111111111111111111";

    fn facts(v2: bool, record: Option<Record>) -> Facts {
        Facts {
            partner: "xab".into(),
            v2,
            record,
            current: OURS.into(),
            next_ca: None,
            compromised: false,
            agreement_our_next: None,
            phase_14_since_stage: false,
            phase_8_since_stage: false,
            phase_6_since_stage: false,
            and_retire: false,
            leaves: None,
            min_valid_seconds: 86_400,
            term_days: Ok(0),
            term_days_source: String::new(),
            term_seconds: Ok(0),
            profile_ca: Err("no goat profile in this test".into()),
            leaf_faults: Vec::new(),
            their_set: Vec::new(),
            ours_set: vec![OURS.into()],
            distrust: None,
            data_from_partner_stops: false,
        }
    }

    fn record(stage: &str, next: Option<&str>) -> Record {
        let mut r = Record::new(stage, OURS);
        r.next = next.map(String::from);
        r
    }

    // --- the stage word (GB-282) ----------------------------------------------------

    /// A stage started in the same second as the last one of the same kind
    /// gets an id of its own: the id is the nonce of `rotation.json`, so a
    /// repeated one leaves phase 3's input unchanged.
    #[test]
    fn a_stage_started_in_the_same_second_as_the_last_gets_a_new_id() {
        let mut r = record("announced", Some(OURS));
        for prefix in [
            "ca-announce",
            "ca-switch",
            "ca-switch-retire",
            "ca-retire",
            "ca-gap",
            "ca-back",
        ] {
            let a = stage_id(prefix, &r);
            assert!(a.starts_with(&format!("{prefix}-")), "{a}");
            r.id = a.clone();
            let b = stage_id(prefix, &r);
            assert_ne!(a, b, "{prefix}");
        }
    }

    #[test]
    fn no_stage_word_is_the_status_and_each_stage_word_is_known() {
        assert_eq!(stage_of("xab", None).unwrap(), None);
        for (w, s) in [
            ("announce", Stage::Announce),
            ("switch", Stage::Switch),
            ("retire", Stage::Retire),
            ("gap", Stage::Gap),
            ("distrust", Stage::Distrust),
        ] {
            assert_eq!(stage_of("xab", Some(w)).unwrap(), Some(s));
        }
    }

    /// An unknown word is GB-282, in the text its catalog entry matches.
    #[test]
    fn an_unknown_stage_word_is_gb_282_naming_every_stage() {
        let e = stage_of("xab", Some("annouce")).unwrap_err();
        assert_eq!(code(&e), "GB-282");
        let m = e.to_string();
        assert!(
            m.contains("`rotate xab ca annouce` names no stage of the CA rotation"),
            "{m}"
        );
        for w in STAGES {
            assert!(m.contains(w), "{m} names {w}");
        }
        assert!(m.contains("nothing ran"), "{m}");
    }

    // --- the status, no stage word ------------------------------------------------

    #[test]
    fn the_status_names_the_next_stage() {
        let s = status(&facts(true, None));
        assert!(
            s.contains("no rotation of our CA is under way") && s.contains("announce"),
            "{s}"
        );
        let s = status(&facts(false, None));
        assert!(s.contains("gap") && s.contains("package v1"), "{s}");
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let s = status(&facts(true, Some(record("announced", Some(next)))));
        assert!(
            s.contains("announced") && s.contains(next) && s.contains("switch"),
            "{s}"
        );
        let s = status(&facts(true, Some(record("switched", Some(next)))));
        assert!(s.contains("switched") && s.contains("retire"), "{s}");
    }

    // --- announce (GB-318, GB-319) ------------------------------------------------

    #[test]
    fn announce_on_a_v1_peering_is_refused_naming_gap() {
        let next = cert("next", false, 400);
        let mut f = facts(false, None);
        f.next_ca = Some(next.into_bytes());
        let e = check(Stage::Announce, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("rotate xab ca gap"), "{e}");
    }

    #[test]
    fn announce_takes_a_good_next_ca_and_names_its_fingerprint() {
        let next = cert("next", false, 400);
        for r in [None, Some(record("retired", None))] {
            let mut f = facts(true, r);
            f.next_ca = Some(next.clone().into_bytes());
            assert_eq!(check(Stage::Announce, &f).unwrap(), Some(fp(&next)));
        }
    }

    #[test]
    fn announce_while_a_rotation_is_under_way_or_compromised_is_refused() {
        let next = cert("next", false, 400);
        let mut f = facts(true, Some(record("announced", Some("sha256:22"))));
        f.next_ca = Some(next.clone().into_bytes());
        let e = check(Stage::Announce, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("under way"), "{e}");
        let mut r = record("retired", None);
        r.compromised = true;
        let mut f = facts(true, Some(r));
        f.next_ca = Some(next.into_bytes());
        let e = check(Stage::Announce, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("compromised"), "{e}");
    }

    /// The same announce again, the record naming this exact file, is the
    /// resume of the stage under way, not another rotation.
    #[test]
    fn announce_with_the_file_the_record_names_resumes_it() {
        let next = cert("next", false, 400);
        let mut r = record("announced", Some(&fp(&next)));
        r.next_cert_sha256 = Some(sha256_of(next.as_bytes()));
        let mut f = facts(true, Some(r));
        f.next_ca = Some(next.clone().into_bytes());
        assert_eq!(check(Stage::Announce, &f).unwrap(), Some(fp(&next)));
    }

    #[test]
    fn announce_refuses_a_next_ca_that_is_not_one_ca_certificate() {
        let a = cert("a", false, 400);
        let b = cert("b", false, 400);
        let cases: Vec<(Option<String>, &str)> = vec![
            (None, "--next-ca"),
            (Some(format!("{a}{b}")), "exactly one certificate"),
            (
                Some(format!(
                    "{a}{}",
                    [
                        "-----BEGIN ",
                        "PRIVATE KEY-----\nAAAA\n-----END ",
                        "PRIVATE KEY-----\n"
                    ]
                    .concat()
                )),
                "private key",
            ),
            (Some(cert("leaf", true, 400)), "not a CA"),
            (Some(cert("short", false, 0)), "valid for"),
            (Some("not a certificate".into()), "exactly one certificate"),
        ];
        for (pem, want) in cases {
            let mut f = facts(true, None);
            f.next_ca = pem.map(String::into_bytes);
            let e = check(Stage::Announce, &f).unwrap_err();
            assert_eq!(code(&e), "GB-318", "{want}: {e}");
            assert!(e.to_string().contains(want), "{want}: {e}");
        }
    }

    #[test]
    fn announce_refuses_our_current_ca_or_a_retired_one() {
        let next = cert("next", false, 400);
        let mut f = facts(true, None);
        f.current = fp(&next);
        f.next_ca = Some(next.clone().into_bytes());
        let e = check(Stage::Announce, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("our current CA"), "{e}");
        let mut r = record("retired", None);
        r.retired.push(fp(&next));
        let mut f = facts(true, Some(r));
        f.next_ca = Some(next.into_bytes());
        let e = check(Stage::Announce, &f).unwrap_err();
        assert_eq!(code(&e), "GB-319");
        assert!(e.to_string().contains("retired"), "{e}");
    }

    // --- switch -------------------------------------------------------------------

    #[test]
    fn switch_needs_the_record_the_agreement_and_announces_phase_14() {
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let e = check(Stage::Switch, &facts(true, None)).unwrap_err();
        assert_eq!(code(&e), "GB-319");
        let e = check(Stage::Switch, &facts(true, Some(record("retired", None)))).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("announce"), "{e}");
        let mut f = facts(true, Some(record("announced", Some(next))));
        f.agreement_our_next =
            Some("sha256:3333333333333333333333333333333333333333333333333333333333333333".into());
        f.phase_14_since_stage = true;
        let e = check(Stage::Switch, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("agreement"), "{e}");
        f.agreement_our_next = Some(next.into());
        f.phase_14_since_stage = false;
        let e = check(Stage::Switch, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("phase 14"), "{e}");
        f.phase_14_since_stage = true;
        assert_eq!(check(Stage::Switch, &f).unwrap(), Some(next.to_string()));
    }

    /// A switch whose phase 8 has not passed since it was recorded resumes,
    /// before phase 14 passes since; once phase 8 has passed, switch is refused.
    #[test]
    fn switch_resumes_until_its_phase_8_passes() {
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let mut f = facts(true, Some(record("switched", Some(next))));
        f.agreement_our_next = Some(next.into());
        assert_eq!(check(Stage::Switch, &f).unwrap(), Some(next.to_string()));
        f.phase_8_since_stage = true;
        let e = check(Stage::Switch, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("--from 9"), "{e}");
    }

    /// After --back the rotation is announced again in effect: switch may run again.
    #[test]
    fn switch_may_run_again_after_switching_back() {
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let mut f = facts(true, Some(record("switched-back", Some(next))));
        f.agreement_our_next = Some(next.into());
        f.phase_14_since_stage = true;
        assert_eq!(check(Stage::Switch, &f).unwrap(), Some(next.to_string()));
    }

    /// Phase 14 passing ends a switch's way back: the old pairs kept aside
    /// are removed, only while the record says switched.
    #[test]
    fn phase_14_passing_after_a_switch_removes_the_kept_pairs() {
        let d = tempfile::tempdir().unwrap();
        let work = d.path().join("work");
        let mut paths = crate::federate::run::Paths::new(&work.display().to_string());
        let place = d.path().join("state/xab-ca-rotation.json");
        paths.ca_rotation = Some(place.clone());
        let kept = paths.pki.join(KEPT_PAIRS);
        std::fs::create_dir_all(&kept).unwrap();
        std::fs::write(kept.join("peering-outward-key.pem"), "OLD").unwrap();
        for (stage, gone) in [("announced", false), ("switched", true)] {
            crate::federate::ca_rotation::write(&place, &record(stage, Some("sha256:22"))).unwrap();
            after_phase_14(&paths);
            assert_eq!(!kept.exists(), gone, "{stage}");
        }
    }

    // --- retire -------------------------------------------------------------------

    const NEXT: &str = "sha256:2222222222222222222222222222222222222222222222222222222222222222";

    /// retire moves the next CA to current and retires the CA it replaces,
    /// whichever CA our package names: the next CA is never retired, and our
    /// current CA is never one the record lists as retired.
    #[test]
    fn retire_retires_the_replaced_ca_and_never_the_next_one() {
        for package_names in [OURS, NEXT, ""] {
            let mut f = facts(true, Some(record("switched", Some(NEXT))));
            f.current = package_names.into();
            let (r, old) = retire_record(&f);
            assert_eq!(old, OURS, "package names {package_names:?}");
            assert_eq!(r.current, NEXT, "package names {package_names:?}");
            assert_eq!(
                r.retired,
                vec![OURS.to_string()],
                "package names {package_names:?}"
            );
            assert!(!r.is_retired(&r.current), "package names {package_names:?}");
        }
    }

    /// `switch --back` undoes the whole switch, retire included: a later
    /// plain switch runs the plain retire, which runs phases 3 to 14.
    #[test]
    fn switch_back_clears_the_retire_of_a_switch_and_retire() {
        let mut r = record("switched", Some(NEXT));
        r.retire = true;
        let r = back_record(r);
        assert_eq!(r.stage, "switched-back");
        assert!(!r.retire);
    }

    /// retire after a switch --and-retire runs no phase, so it needs that
    /// switch's phase 6 (the agreement naming the next CA alone) passed since
    /// its record, as well as its phase 14.
    #[test]
    fn retire_after_a_switch_and_retire_needs_its_phase_6_passed_since_the_record() {
        let mut r = record("switched", Some(NEXT));
        r.retire = true;
        let mut f = facts(true, Some(r));
        f.profile_ca = Ok(NEXT.into());
        f.phase_14_since_stage = true;
        f.leaves = Some(vec![
            ("edge outward".into(), NEXT.into()),
            ("core republisher".into(), NEXT.into()),
        ]);
        let e = check(Stage::Retire, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(
            e.to_string().contains("phase 6") && e.to_string().contains("Nothing ran"),
            "{e}"
        );
        f.phase_6_since_stage = true;
        assert_eq!(check(Stage::Retire, &f).unwrap(), Some(NEXT.to_string()));
    }

    #[test]
    fn retire_needs_every_leaf_read_back_under_the_next_ca() {
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let e = check(
            Stage::Retire,
            &facts(true, Some(record("announced", Some(next)))),
        )
        .unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("switch"), "{e}");
        let mut f = facts(true, Some(record("switched", Some(next))));
        f.profile_ca = Ok(next.into());
        f.phase_14_since_stage = true;
        let e = check(Stage::Retire, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("read back"), "{e}");
        f.leaves = Some(vec![
            ("edge outward".into(), next.into()),
            ("core republisher".into(), OURS.into()),
        ]);
        let e = check(Stage::Retire, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("core republisher"), "{e}");
        f.leaves = Some(vec![
            ("edge outward".into(), next.into()),
            ("core republisher".into(), next.into()),
        ]);
        assert_eq!(check(Stage::Retire, &f).unwrap(), Some(next.to_string()));
    }

    // --- distrust -----------------------------------------------------------------

    const THEIRS: &str = "sha256:3333333333333333333333333333333333333333333333333333333333333333";
    const THEIRS_NEXT: &str =
        "sha256:4444444444444444444444444444444444444444444444444444444444444444";

    /// The facts of a distrust of `fp`, on a v2 peering whose agreement names
    /// their current and next CA.
    fn distrust_facts(fp: Option<&str>, record: Option<Record>) -> Facts {
        let mut f = facts(true, record);
        f.their_set = vec![THEIRS.into(), THEIRS_NEXT.into()];
        f.distrust = fp.map(String::from);
        f
    }

    /// distrust names the partner's CA it distrusts: without --fingerprint,
    /// GB-318 and nothing runs.
    #[test]
    fn distrust_needs_the_fingerprint_of_their_ca() {
        let e = check(Stage::Distrust, &distrust_facts(None, None)).unwrap_err();
        assert_eq!(code(&e), "GB-318", "{e}");
        assert!(e.to_string().contains("--fingerprint"), "{e}");
    }

    /// Only a CA of the partner's confirmed set is distrusted: one the
    /// agreement does not name for them, or one of ours, is refused (GB-318).
    #[test]
    fn distrust_refuses_a_ca_the_agreement_does_not_name_for_them_or_one_of_ours() {
        let e = check(
            Stage::Distrust,
            &distrust_facts(
                Some("sha256:5555555555555555555555555555555555555555555555555555555555555555"),
                None,
            ),
        )
        .unwrap_err();
        assert_eq!(code(&e), "GB-318", "{e}");
        assert!(e.to_string().contains("does not name"), "{e}");
        let e = check(Stage::Distrust, &distrust_facts(Some(OURS), None)).unwrap_err();
        assert_eq!(code(&e), "GB-318", "{e}");
        assert!(e.to_string().contains("our own"), "{e}");
        let mut f = distrust_facts(
            Some(THEIRS_NEXT),
            Some(record("announced", Some(THEIRS_NEXT))),
        );
        f.their_set = vec![THEIRS.into()];
        let e = check(Stage::Distrust, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318", "{e}");
    }

    /// Distrusting their next CA leaves their current one trusted; the
    /// fingerprint is matched whatever its case.
    #[test]
    fn distrust_of_one_ca_of_two_moves_to_it() {
        let upper = THEIRS_NEXT.to_uppercase().replacen("SHA256:", "sha256:", 1);
        assert_eq!(
            check(Stage::Distrust, &distrust_facts(Some(&upper), None)).unwrap(),
            Some(THEIRS_NEXT.to_string())
        );
        // Under a rotation of our own CA, too: distrust leaves our stage alone.
        let f = distrust_facts(
            Some(THEIRS_NEXT),
            Some(record("announced", Some("sha256:22"))),
        );
        assert_eq!(
            check(Stage::Distrust, &f).unwrap(),
            Some(THEIRS_NEXT.to_string())
        );
    }

    /// A distrust that leaves no CA of theirs trusted stops the data from them:
    /// refused (GB-318, naming it and the flag) unless --data-from-partner-stops
    /// says so; a CA distrusted before counts as gone.
    #[test]
    fn distrust_that_leaves_them_no_ca_is_refused_without_the_flag_that_names_it() {
        let mut r = record("retired", None);
        r.distrust_partner(THEIRS_NEXT, "2026-12-05T00:00:00Z");
        let f = distrust_facts(Some(THEIRS), Some(r.clone()));
        let e = check(Stage::Distrust, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318", "{e}");
        assert!(e.to_string().contains("data from xab stops"), "{e}");
        assert!(e.to_string().contains("--data-from-partner-stops"), "{e}");
        let mut f = distrust_facts(Some(THEIRS), Some(r));
        f.data_from_partner_stops = true;
        assert_eq!(
            check(Stage::Distrust, &f).unwrap(),
            Some(THEIRS.to_string())
        );
    }

    /// The same distrust again resumes it: a CA already distrusted is taken.
    #[test]
    fn distrust_of_a_ca_already_distrusted_resumes() {
        let mut r = record("retired", None);
        r.distrust_partner(THEIRS_NEXT, "2026-12-05T00:00:00Z");
        assert_eq!(
            check(Stage::Distrust, &distrust_facts(Some(THEIRS_NEXT), Some(r))).unwrap(),
            Some(THEIRS_NEXT.to_string())
        );
    }

    /// Their CA file without the distrusted CAs: every other block kept, in
    /// its order and bytes.
    #[test]
    fn their_ca_file_loses_exactly_the_distrusted_cas() {
        let (a, b) = (
            cert("their current", false, 400),
            cert("their next", false, 400),
        );
        let both = format!("{a}{b}");
        let kept = without_cas(both.as_bytes(), &[fp(&b)]).unwrap();
        assert_eq!(String::from_utf8(kept).unwrap(), a);
        let none = without_cas(both.as_bytes(), &[fp(&a), fp(&b)]).unwrap();
        assert!(none.is_empty());
        assert_eq!(without_cas(both.as_bytes(), &[]).unwrap(), both.as_bytes());
    }

    // --- gap ----------------------------------------------------------------------

    #[test]
    fn gap_is_for_a_v1_peering_or_a_compromised_ca() {
        let next = cert("next", false, 400);
        let mut f = facts(true, None);
        f.next_ca = Some(next.clone().into_bytes());
        let e = check(Stage::Gap, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("announce"), "{e}");
        let mut f = facts(false, None);
        f.next_ca = Some(next.clone().into_bytes());
        f.profile_ca = Ok(fp(&next));
        assert_eq!(check(Stage::Gap, &f).unwrap(), Some(fp(&next)));
        // Compromised: even during a planned rotation.
        let mut f = facts(true, Some(record("announced", Some("sha256:22"))));
        f.next_ca = Some(next.clone().into_bytes());
        f.compromised = true;
        f.profile_ca = Ok(fp(&next));
        assert_eq!(check(Stage::Gap, &f).unwrap(), Some(fp(&next)));
        // A planned gap on v1 during another rotation is refused.
        let mut f = facts(false, Some(record("gap", Some("sha256:22"))));
        f.next_ca = Some(next.into_bytes());
        assert_eq!(code(&check(Stage::Gap, &f).unwrap_err()), "GB-318");
    }

    // --- retire and gap wait for the profile's CA (profile-driven) -------------------

    /// retire is refused (GB-318) until the goat profile derives our next CA
    /// (the site's CA has rotated), and accepted once it does: a profile that
    /// cannot be read, or that still derives another CA, is named.
    #[test]
    fn retire_waits_until_the_profile_derives_our_next_ca() {
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let mut f = facts(true, Some(record("switched", Some(next))));
        f.phase_14_since_stage = true;
        f.leaves = Some(vec![
            ("edge outward".into(), next.into()),
            ("core republisher".into(), next.into()),
        ]);
        let e = check(Stage::Retire, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(
            e.to_string().contains("profile")
                && e.to_string().contains("no goat profile in this test"),
            "{e}"
        );
        f.profile_ca = Ok(OURS.into());
        let e = check(Stage::Retire, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(
            e.to_string().contains(OURS)
                && e.to_string().contains(next)
                && e.to_string().contains("Nothing ran"),
            "{e}"
        );
        f.profile_ca = Ok(next.into());
        assert_eq!(check(Stage::Retire, &f).unwrap(), Some(next.to_string()));
    }

    /// gap is refused (GB-318) until the goat profile derives the CA given as
    /// --next-ca (our CA rotates first, the gap follows), and accepted once it
    /// does.
    #[test]
    fn gap_waits_until_the_profile_derives_the_next_ca() {
        let next = cert("next", false, 400);
        let mut f = facts(false, None);
        f.next_ca = Some(next.clone().into_bytes());
        let e = check(Stage::Gap, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("profile"), "{e}");
        f.profile_ca = Ok(OURS.into());
        let e = check(Stage::Gap, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(
            e.to_string().contains(OURS) && e.to_string().contains(&fp(&next)),
            "{e}"
        );
        f.profile_ca = Ok(fp(&next));
        assert_eq!(check(Stage::Gap, &f).unwrap(), Some(fp(&next)));
    }

    // --- retire's read-back of our leaves -------------------------------------------

    /// A CA (certificate PEM, key) and a leaf it signs, PEM.
    fn ca_and_leaf(cn: &str) -> (String, String) {
        let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
        p.distinguished_name.push(rcgen::DnType::CommonName, cn);
        p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
        let ca = p.self_signed(&key).unwrap();
        let leaf_key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut lp = rcgen::CertificateParams::new(vec!["fed.xaa.xab.01".into()]).unwrap();
        lp.distinguished_name
            .push(rcgen::DnType::CommonName, "fed.xaa.xab.01");
        let leaf = lp
            .signed_by(&leaf_key, &rcgen::Issuer::from_params(&p, &key))
            .unwrap();
        (ca.pem(), leaf.pem())
    }

    fn row(which: &str, leaf: &str) -> ReadBack {
        use base64::Engine;
        let digest = sha256_of(leaf.as_bytes())
            .trim_start_matches("sha256:")
            .to_string();
        ReadBack {
            which: which.into(),
            host: "edge-1".into(),
            container: "goat-zenoh-edge-xab".into(),
            path: "/etc/goat-zenoh-edge-xab/tls/peering-outward.pem".into(),
            read_rc: 0,
            read_error: String::new(),
            inside_sha256: digest.clone(),
            inside_b64: base64::engine::general_purpose::STANDARD.encode(leaf.as_bytes()),
            host_sha256: digest,
            host_mtime: 1_000_000_000.25,
            started_at: "2026-01-01T00:00:00.123456789Z".into(),
            started_error: String::new(),
            restart_pending: false,
        }
    }

    /// Every leaf read back from its running container, equal to the host's
    /// file and signed by our next CA: no fault, each issued by the next CA.
    #[test]
    fn leaves_read_back_under_the_next_ca_are_judged_issued_by_it() {
        let (next, leaf) = ca_and_leaf("our next CA");
        let next_fp = fp(&next);
        let rows: Vec<ReadBack> = LEAVES.iter().map(|w| row(w, &leaf)).collect();
        let (leaves, faults) = judge_readback(&rows, next.as_bytes(), &next_fp);
        assert!(faults.is_empty(), "{faults:?}");
        assert_eq!(leaves.len(), 3);
        assert!(leaves.iter().all(|(_, by)| *by == next_fp), "{leaves:?}");
        assert!(
            leaves[0].0.contains("edge outward") && leaves[0].0.contains("edge-1"),
            "{leaves:?}"
        );
    }

    /// A leaf another CA signed is judged issued by another CA, named.
    #[test]
    fn a_leaf_another_ca_signed_is_not_judged_issued_by_the_next_ca() {
        let (next, leaf) = ca_and_leaf("our next CA");
        let (_, old_leaf) = ca_and_leaf("our current CA");
        let rows = vec![
            row("edge outward", &leaf),
            row("edge inward", &old_leaf),
            row("core republisher", &leaf),
        ];
        let (leaves, faults) = judge_readback(&rows, next.as_bytes(), &fp(&next));
        assert!(faults.is_empty(), "{faults:?}");
        let inward = leaves
            .iter()
            .find(|(w, _)| w.contains("edge inward"))
            .unwrap();
        assert_ne!(inward.1, fp(&next));
        assert!(inward.1.contains("our current CA"), "{inward:?}");
    }

    /// A failed read, bytes that differ from the host's file, a damaged
    /// read-back, or a leaf no host answered for are faults, each named; retire
    /// refuses on any (GB-318) and never falls back to the host's file.
    #[test]
    fn a_failed_read_a_differing_file_or_a_missing_leaf_refuses_retire() {
        let (next, leaf) = ca_and_leaf("our next CA");
        let next_fp = fp(&next);
        let mut failed = row("edge outward", &leaf);
        failed.read_rc = 1;
        failed.read_error =
            "Error response from daemon: No such container: goat-zenoh-edge-xab".into();
        failed.inside_b64.clear();
        failed.inside_sha256.clear();
        let mut differs = row("edge inward", &leaf);
        differs.host_sha256 = "0".repeat(64);
        let mut damaged = row("core republisher", &leaf);
        damaged.inside_sha256 = "1".repeat(64);
        let (_, faults) = judge_readback(&[failed, differs, damaged], next.as_bytes(), &next_fp);
        assert_eq!(faults.len(), 3, "{faults:?}");
        assert!(
            faults[0].contains("edge outward") && faults[0].contains("No such container"),
            "{faults:?}"
        );
        assert!(
            faults[1].contains("edge inward") && faults[1].contains("differs from the host"),
            "{faults:?}"
        );
        assert!(faults[2].contains("core republisher"), "{faults:?}");
        let (_, faults) = judge_readback(
            &[row("edge outward", &leaf), row("edge inward", &leaf)],
            next.as_bytes(),
            &next_fp,
        );
        assert!(
            faults.len() == 1
                && faults[0].contains("core republisher")
                && faults[0].contains("not read back"),
            "{faults:?}"
        );

        let mut f = facts(true, Some(record("switched", Some(&next_fp))));
        f.profile_ca = Ok(next_fp.clone());
        f.phase_14_since_stage = true;
        f.leaves = Some(
            LEAVES
                .iter()
                .map(|w| (w.to_string(), next_fp.clone()))
                .collect(),
        );
        f.leaf_faults = vec!["edge inward on edge-1: differs from the host's file".into()];
        let e = check(Stage::Retire, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(
            e.to_string().contains("differs from the host")
                && e.to_string().contains("Nothing ran"),
            "{e}"
        );
        f.leaf_faults.clear();
        assert_eq!(check(Stage::Retire, &f).unwrap(), Some(next_fp));
    }

    /// retire requires each container started after its leaf file was written
    /// and no restart pending: a pending restart, a start before the leaf's
    /// mtime, a start time or an mtime not read is a fault naming the leaf.
    #[test]
    fn a_pending_restart_or_a_container_started_before_its_leaf_refuses_retire() {
        let (next, leaf) = ca_and_leaf("our next CA");
        let next_fp = fp(&next);
        let mut pending = row("edge outward", &leaf);
        pending.restart_pending = true;
        let mut early = row("edge inward", &leaf);
        early.started_at = "2001-09-09T01:46:40.2Z".into();
        let mut unread = row("core republisher", &leaf);
        unread.started_at.clear();
        unread.started_error = "Error: No such object: goat-fed-republisher-xab".into();
        let (_, faults) = judge_readback(&[pending, early, unread], next.as_bytes(), &next_fp);
        assert_eq!(faults.len(), 3, "{faults:?}");
        assert!(
            faults[0].contains("edge outward") && faults[0].contains("restart"),
            "{faults:?}"
        );
        assert!(
            faults[1].contains("edge inward")
                && faults[1].contains("started at 2001-09-09T01:46:40.2Z"),
            "{faults:?}"
        );
        assert!(
            faults[2].contains("core republisher") && faults[2].contains("No such object"),
            "{faults:?}"
        );
        let mut no_mtime = row("edge outward", &leaf);
        no_mtime.host_mtime = 0.0;
        let mut later = row("edge inward", &leaf);
        later.started_at = "2001-09-09T01:46:40.3Z".into();
        let (_, faults) = judge_readback(
            &[no_mtime, later, row("core republisher", &leaf)],
            next.as_bytes(),
            &next_fp,
        );
        assert!(
            faults.len() == 1
                && faults[0].contains("edge outward")
                && faults[0].contains("was not read"),
            "{faults:?}"
        );
    }

    /// retire requires phase 14 passed since the switch.
    #[test]
    fn retire_requires_phase_14_since_the_switch() {
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let mut f = facts(true, Some(record("switched", Some(next))));
        f.profile_ca = Ok(next.into());
        f.leaves = Some(
            LEAVES
                .iter()
                .map(|w| (w.to_string(), next.to_string()))
                .collect(),
        );
        let e = check(Stage::Retire, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("phase 14"), "{e}");
        f.phase_14_since_stage = true;
        assert_eq!(check(Stage::Retire, &f).unwrap(), Some(next.to_string()));
    }

    // --- the gap run completes when phase 14 passes ---------------------------------

    /// Phase 14 passing while the record says gap completes the rotation: the
    /// record says retired, its current CA is the gap's new CA, no next, and
    /// the old CA stays retired. Any other stage is left as it is.
    #[test]
    fn phase_14_passing_after_a_gap_completes_it() {
        let d = tempfile::tempdir().unwrap();
        let work = d.path().join("work");
        let mut paths = crate::federate::run::Paths::new(&work.display().to_string());
        let place = d.path().join("state/xab-ca-rotation.json");
        paths.ca_rotation = Some(place.clone());
        let new = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let mut r = record("gap", Some(new));
        r.retired = vec![OURS.into()];
        crate::federate::ca_rotation::write(&place, &r).unwrap();
        after_phase_14(&paths);
        let got = crate::federate::ca_rotation::read(&place).unwrap().unwrap();
        assert_eq!(
            (
                got.stage.as_str(),
                got.current.as_str(),
                got.next.as_deref()
            ),
            ("retired", new, None)
        );
        assert_eq!(got.retired, vec![OURS.to_string()]);
        crate::federate::ca_rotation::write(&place, &record("announced", Some(new))).unwrap();
        after_phase_14(&paths);
        assert_eq!(
            crate::federate::ca_rotation::read(&place)
                .unwrap()
                .unwrap()
                .stage,
            "announced"
        );
    }

    /// Phase 14 passing after a gap clears the pairs a switch kept.
    #[test]
    fn phase_14_passing_after_a_gap_clears_the_kept_pairs() {
        let d = tempfile::tempdir().unwrap();
        let work = d.path().join("work");
        let mut paths = crate::federate::run::Paths::new(&work.display().to_string());
        let place = d.path().join("state/xab-ca-rotation.json");
        paths.ca_rotation = Some(place.clone());
        let kept = paths.pki.join(KEPT_PAIRS);
        std::fs::create_dir_all(&kept).unwrap();
        std::fs::write(kept.join("peering-outward.pem"), "a kept pair").unwrap();
        crate::federate::ca_rotation::write(&place, &record("gap", Some("sha256:22"))).unwrap();
        after_phase_14(&paths);
        assert!(!kept.exists(), "the kept pairs are cleared");
    }

    /// Kept pairs that cannot be removed after phase 14 are named (GB-254),
    /// never passed over.
    #[test]
    fn kept_pairs_that_cannot_be_removed_after_phase_14_are_named() {
        use std::os::unix::fs::PermissionsExt;
        let d = tempfile::tempdir().unwrap();
        let work = d.path().join("work");
        let mut paths = crate::federate::run::Paths::new(&work.display().to_string());
        let place = d.path().join("state/xab-ca-rotation.json");
        paths.ca_rotation = Some(place.clone());
        let kept = paths.pki.join(KEPT_PAIRS);
        std::fs::create_dir_all(&kept).unwrap();
        std::fs::write(kept.join("peering-outward.pem"), "a kept pair").unwrap();
        crate::federate::ca_rotation::write(&place, &record("switched", Some("sha256:22")))
            .unwrap();
        std::fs::set_permissions(&paths.pki, std::fs::Permissions::from_mode(0o500)).unwrap();
        std::fs::set_permissions(&kept, std::fs::Permissions::from_mode(0o500)).unwrap();
        let root = std::fs::write(kept.join("probe"), "").is_ok();
        let said = after_phase_14(&paths);
        std::fs::set_permissions(&paths.pki, std::fs::Permissions::from_mode(0o700)).unwrap();
        std::fs::set_permissions(&kept, std::fs::Permissions::from_mode(0o700)).unwrap();
        if root {
            // Running as root: a read-only folder is still writable, so the case cannot be made.
            return;
        }
        assert!(
            said.len() == 1 && said[0].contains("GB-254") && said[0].contains(".switch-previous"),
            "{said:?}"
        );
        assert!(kept.exists());
    }

    // --- --next-ca outlives the agreement's term and a leaf -------------------------

    /// --next-ca must be valid for the agreement's term plus a leaf's lifetime:
    /// one that ends inside the term is refused naming both, an agreement whose
    /// term cannot be read is refused, and one valid long enough is taken.
    #[test]
    fn the_next_ca_must_outlive_the_agreements_term_and_a_leaf() {
        let short = cert("next", false, 300);
        let mut f = facts(true, None);
        f.next_ca = Some(short.clone().into_bytes());
        f.term_seconds = Ok(400 * 86_400);
        let e = check(Stage::Announce, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(
            e.to_string().contains("term")
                && e.to_string().contains(&(400 * 86_400 + 86_400).to_string()),
            "{e}"
        );
        f.term_seconds = Err("no agreement at /w/agreement.json".into());
        let e = check(Stage::Announce, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(
            e.to_string().contains("no agreement at /w/agreement.json"),
            "{e}"
        );
        f.term_seconds = Ok(200 * 86_400);
        assert_eq!(check(Stage::Announce, &f).unwrap(), Some(fp(&short)));
    }

    /// The next CA must also outlive the term the next agreement is offered
    /// for: with 28 days left, term_days 365 and a 90-day leaf, a 120-day next
    /// CA is refused and a 460-day one taken; a declaration whose term_days
    /// cannot be read is refused, naming why.
    #[test]
    fn the_next_ca_must_outlive_the_declared_term_and_a_leaf() {
        let short = cert("next", false, 120);
        let mut f = facts(true, None);
        f.next_ca = Some(short.into_bytes());
        f.term_seconds = Ok(28 * 86_400);
        f.term_days = Ok(365);
        f.min_valid_seconds = 90 * 86_400;
        let e = check(Stage::Announce, &f).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(
            e.to_string().contains("term_days")
                && e.to_string().contains(&((365 + 90) * 86_400).to_string()),
            "{e}"
        );
        f.term_days = Err("no declaration at /c/federation.toml".into());
        let e = check(Stage::Announce, &f).unwrap_err();
        assert!(
            e.to_string()
                .contains("no declaration at /c/federation.toml"),
            "{e}"
        );
        let long = cert("next", false, 460);
        f.next_ca = Some(long.clone().into_bytes());
        f.term_days = Ok(365);
        assert_eq!(check(Stage::Announce, &f).unwrap(), Some(fp(&long)));
    }

    /// The term is read from the agreement's `expires` (YYYY-MM-DD, the end of
    /// that day UTC); a missing file, a missing member or a malformed date is
    /// named, and a term already past counts as none left.
    #[test]
    fn the_agreements_term_is_read_from_its_expires() {
        let d = tempfile::tempdir().unwrap();
        let ag = d.path().join("agreement.json");
        assert!(term_left(&ag).unwrap_err().contains("no agreement"));
        std::fs::write(&ag, r#"{"parties":[]}"#).unwrap();
        assert!(term_left(&ag).unwrap_err().contains("expires"));
        std::fs::write(&ag, r#"{"expires":"31/12/2099"}"#).unwrap();
        assert!(term_left(&ag).unwrap_err().contains("31/12/2099"));
        std::fs::write(&ag, r#"{"expires":"2000-01-01"}"#).unwrap();
        assert_eq!(term_left(&ag).unwrap(), 0);
        let in_ten = (chrono::Utc::now() + chrono::Duration::days(10))
            .format("%Y-%m-%d")
            .to_string();
        std::fs::write(&ag, format!(r#"{{"expires":"{in_ten}"}}"#)).unwrap();
        let left = term_left(&ag).unwrap();
        assert!(left > 10 * 86_400 - 86_400 && left <= 11 * 86_400, "{left}");
    }

    /// Model-based property test of our CA's rotation record (ADR 1314
    /// decision 7, docs/design/fuzzing-and-property-tests.md). Random
    /// sequences of stage runs (announce, switch, switch --and-retire, switch
    /// --back, retire, gap, distrust), each with random inputs (the next CA
    /// given, the agreement, the phases passed since the stage, the CA the goat
    /// profile derives, the CA our package names, the leaves read back),
    /// phase 14 passing, and record writes killed part way, run through the
    /// real `preconditions`, `retire_leaves`, `next_record`,
    /// `ca_rotation::write` and `read`, and `after_phase_14`. After every
    /// step:
    ///
    /// - the record read back is the record written, and a write killed
    ///   after its temporary file leaves the previous record;
    /// - a refused stage is refused with GB-318 or GB-319;
    /// - the stage moves only announced -> switched (-> switched-back ->
    ///   switched) -> retired, gap -> retired, and to gap from any stage;
    ///   distrust keeps the stage;
    /// - our CAs retired stay retired: the list only grows, and a CA in it
    ///   never becomes our next CA or our current CA again;
    /// - compromised, once set, is never cleared, and gap sets it exactly
    ///   when given --compromised; the partner's distrusted
    ///   CAs and replaced sets only grow;
    /// - a resumed stage keeps its record and id; a new stage takes an id
    ///   other than the one before it;
    /// - retire makes the next CA current, never retires it, and clears
    ///   retire; switch --back clears retire; a retire that runs no phase
    ///   (after a switch --and-retire) runs only once that switch's phase 6
    ///   has passed since its record.
    ///
    /// When `switch --back` may run is modelled here (the record checks of
    /// `switch_back`, which reads its kept pairs from disk).
    mod model {
        use super::*;
        use proptest::prelude::*;
        use std::sync::OnceLock;

        /// Four CA certificates, PEM and fingerprint; the first is our CA when
        /// there is no record.
        fn pool() -> &'static [(String, String)] {
            static POOL: OnceLock<Vec<(String, String)>> = OnceLock::new();
            POOL.get_or_init(|| {
                (0..4)
                    .map(|i| {
                        let pem = cert(&format!("ca {i}"), false, 400);
                        let f = fp(&pem);
                        (pem, f)
                    })
                    .collect()
            })
        }

        #[derive(Debug, Clone, Copy)]
        enum Run {
            Announce,
            Switch,
            SwitchAndRetire,
            Back,
            Retire,
            Gap,
            Distrust,
        }

        #[derive(Debug, Clone)]
        struct Inputs {
            run: Run,
            /// `--next-ca`: a CA of the pool, or none.
            ca: Option<usize>,
            compromised: bool,
            agreement_names_next: bool,
            phase_14: bool,
            phase_8: bool,
            phase_6: bool,
            profile_derives_next: bool,
            /// While switched or gap: phase 3 ran after the site's CA rotated,
            /// so our package names our next CA.
            package_names_next: bool,
            /// `--fingerprint`: theirs, their next, our current, or none.
            distrust: usize,
            data_stops: bool,
            leaves_issued_by_next: bool,
        }

        #[derive(Debug, Clone)]
        enum Op {
            Stage(Inputs),
            Phase14,
            /// A record write killed after its temporary file was written.
            Killed,
        }

        fn inputs() -> impl Strategy<Value = Inputs> {
            let run = prop_oneof![
                3 => Just(Run::Announce),
                3 => Just(Run::Switch),
                1 => Just(Run::SwitchAndRetire),
                1 => Just(Run::Back),
                3 => Just(Run::Retire),
                2 => Just(Run::Gap),
                1 => Just(Run::Distrust),
            ];
            (
                run,
                prop::option::weighted(0.9, 0usize..4),
                prop::bool::weighted(0.3),
                prop::bool::weighted(0.85),
                (any::<bool>(), any::<bool>(), any::<bool>()),
                prop::bool::weighted(0.85),
                prop::bool::weighted(0.3),
                0usize..4,
                any::<bool>(),
                prop::bool::weighted(0.85),
            )
                .prop_map(
                    |(
                        run,
                        ca,
                        compromised,
                        agreement_names_next,
                        (phase_14, phase_8, phase_6),
                        profile_derives_next,
                        package_names_next,
                        distrust,
                        data_stops,
                        leaves_issued_by_next,
                    )| Inputs {
                        run,
                        ca,
                        compromised,
                        agreement_names_next,
                        phase_14,
                        phase_8,
                        phase_6,
                        profile_derives_next,
                        package_names_next,
                        distrust,
                        data_stops,
                        leaves_issued_by_next,
                    },
                )
        }

        fn op() -> impl Strategy<Value = Op> {
            prop_oneof![
                10 => inputs().prop_map(Op::Stage),
                3 => Just(Op::Phase14),
                1 => Just(Op::Killed),
            ]
        }

        /// The facts a stage run decides on, from the record and the inputs.
        fn facts_for(v2: bool, record: &Option<Record>, i: &Inputs) -> Facts {
            let pool = pool();
            let next = record.as_ref().and_then(|r| r.next.clone());
            let recorded = record
                .as_ref()
                .map(|r| r.current.clone())
                .unwrap_or_else(|| pool[0].1.clone());
            let in_use = record
                .as_ref()
                .is_some_and(|r| r.stage == "switched" || r.stage == "gap");
            let current = match &next {
                Some(n) if i.package_names_next && in_use => n.clone(),
                _ => recorded,
            };
            let given = i.ca.map(|k| pool[k].clone());
            // The CA the stage moves to: the one given for gap, else the record's next.
            let target = if matches!(i.run, Run::Gap) {
                given.as_ref().map(|g| g.1.clone())
            } else {
                next.clone()
            };
            let mut f = facts(v2, record.clone());
            f.current = current.clone();
            f.next_ca = given.map(|g| g.0.into_bytes());
            f.compromised = i.compromised;
            f.agreement_our_next = if i.agreement_names_next {
                next.clone()
            } else {
                None
            };
            f.phase_14_since_stage = i.phase_14;
            f.phase_8_since_stage = i.phase_8;
            f.phase_6_since_stage = i.phase_6;
            f.and_retire = matches!(i.run, Run::SwitchAndRetire);
            f.min_valid_seconds = 86_400;
            f.profile_ca = match target {
                Some(t) if i.profile_derives_next => Ok(t),
                _ => Ok(current.clone()),
            };
            f.their_set = vec![THEIRS.into(), THEIRS_NEXT.into()];
            f.ours_set = vec![current.clone()];
            f.distrust = match i.distrust {
                0 => Some(THEIRS.into()),
                1 => Some(THEIRS_NEXT.into()),
                2 => Some(current),
                _ => None,
            };
            f.data_from_partner_stops = i.data_stops;
            f
        }

        fn stage_of(r: &Option<Record>) -> &str {
            r.as_ref().map(|r| r.stage.as_str()).unwrap_or("none")
        }

        /// What holds between every record and the next.
        fn holds(prev: &Option<Record>, r: &Record) -> Result<(), TestCaseError> {
            let (from, to) = (stage_of(prev), r.stage.as_str());
            let edge = from == to
                || matches!(
                    (from, to),
                    ("none" | "retired", "announced")
                        | ("announced" | "switched-back", "switched")
                        | ("switched", "switched-back" | "retired")
                        | (_, "gap")
                        | ("gap", "retired")
                        | ("none", "retired")
                );
            prop_assert!(edge, "the stage moved {} -> {}", from, to);
            if let Some(n) = &r.next {
                prop_assert!(
                    !r.is_retired(n),
                    "our next CA {} is a retired CA of ours: {:?}",
                    n,
                    r
                );
            }
            let Some(p) = prev else { return Ok(()) };
            for old in &p.retired {
                prop_assert!(
                    r.is_retired(old),
                    "{} was retired and is no longer: {:?}",
                    old,
                    r
                );
            }
            if r.current != p.current {
                prop_assert!(
                    !r.is_retired(&r.current),
                    "{} became our current CA and is retired: {:?} -> {:?}",
                    r.current,
                    p,
                    r
                );
            }
            prop_assert!(!p.compromised || r.compromised, "compromised was cleared");
            prop_assert!(
                r.partner_retired.starts_with(&p.partner_retired),
                "a distrusted CA of theirs was dropped"
            );
            prop_assert!(
                r.partner_replaced.starts_with(&p.partner_replaced),
                "a replaced set was dropped"
            );
            Ok(())
        }

        proptest! {
            #[test]
            fn the_ca_rotation_record_agrees_with_its_model_after_every_step(
                v2 in prop::bool::weighted(0.7),
                ops in prop::collection::vec(op(), 1..40),
            ) {
                let d = tempfile::tempdir().unwrap();
                let work = d.path().join("work");
                let mut paths = crate::federate::run::Paths::new(&work.display().to_string());
                let place = d.path().join("state/xab-ca-rotation.json");
                paths.ca_rotation = Some(place.clone());
                let mut prev: Option<Record> = None;
                for op in ops {
                    match op {
                        Op::Killed => {
                            // Another process's temporary file, killed before its rename.
                            let name = place.file_name().unwrap().to_string_lossy().to_string();
                            std::fs::create_dir_all(place.parent().unwrap()).unwrap();
                            std::fs::write(place.with_file_name(format!(".{name}.{}.tmp", std::process::id() + 1)), b"{\"schema\":\"goatbuilder.ca-rot").unwrap();
                            prop_assert_eq!(&ca_rotation::read(&place).unwrap(), &prev);
                        }
                        Op::Phase14 => {
                            let _ = after_phase_14(&paths);
                            let got = ca_rotation::read(&place).unwrap();
                            match (&prev, &got) {
                                (Some(p), Some(r)) if p.stage == "gap" => {
                                    prop_assert_eq!((r.stage.as_str(), Some(&r.current), r.next.as_ref()), ("retired", p.next.as_ref(), None));
                                    holds(&prev, r)?;
                                }
                                _ => prop_assert_eq!(&got, &prev, "phase 14 changed a record that is not a gap"),
                            }
                            prev = got;
                        }
                        Op::Stage(i) => {
                            let f = facts_for(v2, &prev, &i);
                            let (stage, change) = match i.run {
                                Run::Announce => (Stage::Announce, Change::Announce),
                                Run::Switch => (Stage::Switch, Change::Switch),
                                Run::SwitchAndRetire => (Stage::Switch, Change::SwitchAndRetire),
                                Run::Back => (Stage::Switch, Change::Back),
                                Run::Retire if prev.as_ref().is_some_and(|r| r.retire) => (Stage::Retire, Change::CompleteRetire),
                                Run::Retire => (Stage::Retire, Change::Retire),
                                Run::Gap => (Stage::Gap, Change::Gap),
                                Run::Distrust => (Stage::Distrust, Change::Distrust),
                            };
                            let to = if let Run::Back = i.run {
                                match &prev {
                                    Some(r) if r.stage == "switched" && !(r.retire && i.phase_6) => Ok(None),
                                    _ => continue,
                                }
                            } else {
                                preconditions(stage, &f).and_then(|to| {
                                    if stage == Stage::Retire {
                                        let next = to.clone().unwrap_or_default();
                                        let by = if i.leaves_issued_by_next { next.clone() } else { "sha256:other".into() };
                                        let f = Facts { leaves: Some(LEAVES.iter().map(|w| (w.to_string(), by.clone())).collect()), ..f.clone() };
                                        retire_leaves(&f, &next)?;
                                    }
                                    Ok(to)
                                })
                            };
                            let to = match to {
                                Ok(to) => to.unwrap_or_default(),
                                Err(e) => {
                                    prop_assert!(matches!(code(&e), "GB-318" | "GB-319"), "{:?} refused without GB-318 or GB-319: {}", i.run, e);
                                    continue;
                                }
                            };
                            let digest = f.next_ca.as_deref().map(sha256_of);
                            let same_file = prev.as_ref().is_some_and(|r| r.next_cert_sha256.is_some() && r.next_cert_sha256 == digest);
                            let resumes = match change {
                                Change::Announce => stage_of(&prev) == "announced" && same_file,
                                Change::Switch => stage_of(&prev) == "switched",
                                Change::SwitchAndRetire => stage_of(&prev) == "switched" && prev.as_ref().is_some_and(|r| r.retire),
                                _ => false,
                            };
                            let Some(r) = next_record(change, &f, &to) else {
                                prop_assert!(resumes, "{:?} kept the record without resuming: {:?}", change, prev);
                                continue;
                            };
                            prop_assert!(!resumes, "{:?} resumes and wrote a record: {:?} -> {:?}", change, prev, r);
                            ca_rotation::write(&place, &r).unwrap();
                            let back = ca_rotation::read(&place).unwrap();
                            prop_assert_eq!(back.as_ref(), Some(&r), "the record read back differs");
                            holds(&prev, &r)?;
                            let old_id = prev.as_ref().map(|p| p.id.clone()).unwrap_or_default();
                            match change {
                                Change::Distrust => {
                                    prop_assert_eq!(&r.id, &old_id, "distrust started no rotation of ours");
                                    prop_assert!(r.is_partner_retired(&to));
                                    prop_assert_eq!(r.stage.as_str(), if prev.is_some() { stage_of(&prev) } else { "retired" });
                                }
                                Change::Gap if stage_of(&prev) == "gap" && same_file => {
                                    prop_assert_eq!(&r.id, &old_id, "a resumed gap keeps its id");
                                }
                                _ => {
                                    prop_assert!(!r.id.is_empty() && r.id != old_id, "{:?} took the id before it: {}", change, r.id);
                                }
                            }
                            match change {
                                Change::Retire | Change::CompleteRetire => {
                                    let p = prev.as_ref().unwrap();
                                    prop_assert_eq!((Some(&r.current), r.next.as_ref(), r.retire), (p.next.as_ref(), None, false));
                                    prop_assert!(!r.is_retired(&r.current), "retire retired the CA it made current: {:?} -> {:?}", p, r);
                                    prop_assert!(change == Change::Retire || i.phase_6, "a retire that runs no phase ran without phase 6 since the switch --and-retire: {:?}", p);
                                }
                                Change::Gap => {
                                    prop_assert_eq!(r.next.as_deref(), Some(to.as_str()));
                                    let was = prev.as_ref().is_some_and(|p| p.compromised);
                                    prop_assert_eq!(r.compromised, was || i.compromised, "gap sets compromised exactly when --compromised is given or it was set");
                                }
                                Change::SwitchAndRetire => prop_assert!(r.retire),
                                Change::Back => prop_assert!(!r.retire, "switch --back kept retire: {:?}", r),
                                _ => {}
                            }
                            prev = back;
                        }
                    }
                }
            }
        }
    }
}
