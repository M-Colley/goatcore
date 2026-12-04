//! `goatbuilder federate rotate <partner> ca [<stage>]`: the stages of our
//! CA's rotation (ADR 1242; docs/design/federation-key-rotation.md §4).
//!
//! Built: the stage word (an unknown one is GB-282), the status a run with no
//! stage word prints (changing nothing), and each stage's preconditions
//! (GB-318; the CA rotation record's own refusals are GB-319). Not built:
//! the runs of the stages. A stage whose preconditions hold is refused with
//! GB-189, naming that its run is designed and not built, and nothing runs.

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
    /// The leaves our hosts present for this peering, read back: (which, the
    /// fingerprint of the CA that issued it). `None`: not read back.
    pub leaves: Option<Vec<(String, String)>>,
    /// How long `--next-ca` must still be valid.
    pub min_valid_seconds: i64,
}

fn refuse(code: &str, msg: String) -> anyhow::Error {
    goat_errors::coded(code, msg).into()
}

/// GB-318, in the one shape its catalog entry matches.
fn not_yet(partner: &str, stage: &str, msg: String) -> anyhow::Error {
    refuse("GB-318", format!("`rotate {partner} ca {stage}` cannot run yet: {msg}"))
}

/// The stage `word` names, `None` for none (the status). An unknown word is
/// GB-282.
pub fn stage_of(partner: &str, word: Option<&str>) -> Result<Option<Stage>> {
    let Some(w) = word else { return Ok(None) };
    for s in [Stage::Announce, Stage::Switch, Stage::Retire, Stage::Gap, Stage::Distrust] {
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

/// Where the rotation stands and the stage that comes next, changing nothing.
pub fn status(f: &Facts) -> String {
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
                "announced" => format!("next: goatbuilder federate rotate {p} ca switch, once the agreement both sides confirmed names {next} as our next CA and the announce run's phase 14 has passed"),
                "switched" => format!("next: goatbuilder federate rotate {p} ca retire, once every leaf our hosts present is read back as issued by {next}"),
                "gap" => format!("next: the gap rotation completes when the partner has confirmed the agreement naming {next}"),
                other => format!("the record's stage '{other}' is not one this goatbuilder runs"),
            };
            format!("our CA's rotation on {p} is {}: current {}, next {next}. {then}.", r.stage, r.current)
        }
    }
}

/// The fingerprint of `--next-ca`, checked: exactly one certificate and no
/// private key, a CA, not our current CA, never retired, valid long enough.
fn next_ca(f: &Facts, w: &str) -> Result<String> {
    let p = &f.partner;
    let Some(bytes) = f.next_ca.as_ref() else {
        return Err(not_yet(p, w, format!("`rotate {p} ca` needs --next-ca <pem>, our next CA's certificate alone; nothing ran")));
    };
    let text = String::from_utf8_lossy(bytes);
    if text.contains("PRIVATE KEY") {
        return Err(not_yet(p, w, "--next-ca holds a private key; give our next CA's certificate alone, never its key. Nothing ran".to_string()));
    }
    let blocks: Vec<x509_parser::pem::Pem> = x509_parser::pem::Pem::iter_from_buffer(bytes.as_slice()).filter_map(|b| b.ok()).collect();
    let certs: Vec<_> = blocks.iter().filter(|b| b.label == "CERTIFICATE").collect();
    if certs.len() != 1 || blocks.len() != 1 {
        return Err(not_yet(p, w, format!("--next-ca must hold exactly one certificate, our next CA's (it holds {} PEM blocks, {} of them certificates); nothing ran", blocks.len(), certs.len())));
    }
    let der = certs[0].contents.as_slice();
    let (_, cert) = x509_parser::parse_x509_certificate(der)
        .map_err(|e| not_yet(p, w, format!("--next-ca is not a readable certificate ({e}); nothing ran")))?;
    let is_ca = cert.basic_constraints().ok().flatten().is_some_and(|b| b.value.ca);
    if !is_ca {
        return Err(not_yet(p, w, "--next-ca is not a CA certificate (basicConstraints CA:TRUE); our next CA issues our leaves. Nothing ran".to_string()));
    }
    let left = cert.validity().not_after.timestamp() - chrono::Utc::now().timestamp();
    if left < f.min_valid_seconds {
        return Err(not_yet(p, w, format!("--next-ca is valid for {left} more seconds; it must be valid for at least {} (the agreement's term and a leaf's lifetime). Nothing ran", f.min_valid_seconds)));
    }
    use sha2::{Digest, Sha256};
    let fp = format!("sha256:{}", Sha256::digest(der).iter().map(|b| format!("{b:02x}")).collect::<String>());
    if fp == f.current {
        return Err(not_yet(p, w, format!("--next-ca is our current CA ({fp}); a next CA is a different CA. Nothing ran")));
    }
    if f.record.as_ref().is_some_and(|r| r.is_retired(&fp)) {
        return Err(refuse("GB-319", format!("--next-ca is {fp}, a CA this peering retired; a retired CA is never announced, switched to or placed again. Nothing ran")));
    }
    Ok(fp)
}

/// A stage's preconditions (design §2.2): `Ok` with the CA the stage moves
/// to, or the refusal. Nothing is written.
pub fn check(stage: Stage, f: &Facts) -> Result<Option<String>> {
    let p = &f.partner;
    let w = stage.word();
    match stage {
        Stage::Announce => {
            if !f.v2 {
                return Err(not_yet(p, w, format!("`rotate {p} ca announce` is for a package v2 peering; {p} runs package v1, whose package carries one CA, so our CA rotates with a gap: goatbuilder federate rotate {p} ca gap --next-ca <pem> (ADR 1242 decision 6). Nothing ran")));
            }
            if let Some(r) = under_way(&f.record) {
                return Err(not_yet(p, w, format!("a rotation of our CA is under way on {p} (stage {}); finish it before announcing another. `rotate {p} ca` names the next stage. Nothing ran", r.stage)));
            }
            if f.record.as_ref().is_some_and(|r| r.compromised) {
                return Err(not_yet(p, w, format!("the CA rotation record of {p} marks our CA compromised (gap --compromised); a compromised CA is never overlapped, so announce is refused (ADR 1242 decision 7). Nothing ran")));
            }
            next_ca(f, w).map(Some)
        }
        Stage::Switch => {
            let Some(r) = f.record.as_ref() else {
                ca_rotation::require(Path::new("<the CA rotation record>"), "switch")?;
                unreachable!("switch never runs without a record");
            };
            if r.stage != "announced" {
                return Err(not_yet(p, w, format!("switch follows announce, and the CA rotation record of {p} is at stage '{}'; start with goatbuilder federate rotate {p} ca announce --next-ca <pem>. Nothing ran", r.stage)));
            }
            let next = r.next.clone().unwrap_or_default();
            if f.agreement_our_next.as_deref() != Some(next.as_str()) {
                return Err(not_yet(p, w, format!("switch is refused until the agreement both sides confirmed names our next CA {next} as ca_fingerprint_next; the agreement on disk names {}. Nothing ran", f.agreement_our_next.as_deref().unwrap_or("none"))));
            }
            if !f.phase_14_since_stage {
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
                return Err(not_yet(p, w, format!("retire follows switch, and the CA rotation record of {p} is at stage '{}'. Nothing ran", r.stage)));
            }
            let next = r.next.clone().unwrap_or_default();
            let Some(leaves) = f.leaves.as_ref() else {
                return Err(not_yet(p, w, format!("the leaves our hosts present for {p} were not read back; retire is decided on the leaves read back from the hosts, never on the controller's copy. Nothing ran")));
            };
            let old: Vec<String> = leaves.iter().filter(|(_, by)| *by != next).map(|(w, by)| format!("{w} (issued by {by})")).collect();
            if !old.is_empty() || leaves.is_empty() {
                return Err(not_yet(p, w, format!("retire waits until every leaf our hosts present for {p} is issued by our next CA {next}; read back still under another CA: {}. Nothing ran", if old.is_empty() { "no leaf read back".into() } else { old.join(", ") })));
            }
            Ok(Some(next))
        }
        Stage::Gap => {
            if f.v2 && !f.compromised {
                return Err(not_yet(p, w, format!("on a package v2 peering our CA rotates without a gap: announce, switch, retire (goatbuilder federate rotate {p} ca announce --next-ca <pem>). gap is for a package v1 peering, or with --compromised for a CA that may be compromised. Nothing ran")));
            }
            if let Some(r) = under_way(&f.record) {
                if !f.compromised {
                    return Err(not_yet(p, w, format!("a rotation of our CA is under way on {p} (stage {}); finish it first, or pass --compromised if the CA may be compromised. Nothing ran", r.stage)));
                }
            }
            next_ca(f, w).map(Some)
        }
        Stage::Distrust => Err(refuse("GB-189", format!("`rotate {p} ca distrust` is designed, not built (docs/design/federation-key-rotation.md §4, the P6 design §2.3); nothing ran"))),
    }
}


/// The CA rotation record's place: FED_CA_ROTATION_RECORD, else the edge
/// group's goat_federation_ca_rotation_record, else beside our CA state. One
/// inside the working folder is refused (GB-319).
fn record_place(repo: &Path, o: &super::Options, site: &str, work: &Path) -> Result<std::path::PathBuf> {
    let edge_group = o.edge_group.map(String::from).unwrap_or_else(|| format!("{}_edge", o.with));
    let named = super::runenv::var("FED_CA_ROTATION_RECORD")
        .ok()
        .filter(|v| !v.is_empty())
        .or_else(|| super::preflight::group_var(repo, &edge_group, "goat_federation_ca_rotation_record"))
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
    let Some(peering) = cfg.peerings.iter().find(|p| p.with == o.with && o.env.map(|e| p.environment == e).unwrap_or(true)) else {
        return Err(refuse("GB-149", format!("peering '{}' is not declared in {} peerings — declare it first (C1)", o.with, cfg_path.display())));
    };
    let work = std::path::PathBuf::from(super::work_dir(o));
    let place = record_place(repo, o, &peering.site, &work)?;
    let record = ca_rotation::read(&place)?;
    let ours = json_at(&work.join("ours.canonical.json"));
    let us = ours.as_ref().and_then(|v| v["sovereign_id"].as_str().map(String::from));
    let current = ours
        .as_ref()
        .and_then(|v| v["identity"]["ca_fingerprint"].as_str().map(String::from))
        .or_else(|| record.as_ref().map(|r| r.current.clone()))
        .unwrap_or_default();
    let agreement_our_next = json_at(&work.join("agreement.json")).and_then(|a| {
        a["parties"].as_array()?.iter().find(|p| Some(p["sovereign_id"].as_str().unwrap_or_default().to_string()) == us)?["ca_fingerprint_next"]
            .as_str()
            .map(String::from)
    });
    let phase_14_since_stage = match (super::state::State::load(&work, o.with), record.as_ref()) {
        (Ok(st), Some(r)) => st
            .phases
            .get(&14)
            .is_some_and(|ph| ph.outcome == super::state::Outcome::Passed && ph.at > r.since),
        _ => false,
    };
    let next_ca = match ca.next_ca.as_ref() {
        Some(path) => Some(std::fs::read(path).map_err(|e| not_yet(o.with, ca.stage.as_deref().unwrap_or("?"), format!("--next-ca {} cannot be read ({e}); nothing ran", path.display())))?),
        None => None,
    };
    let leaf_days: i64 = super::runenv::var("FED_LEAF_DAYS").ok().and_then(|d| d.parse().ok()).unwrap_or(90);
    let f = Facts {
        partner: o.with.to_string(),
        v2: peering.package_version() == "v2",
        record,
        current,
        next_ca,
        compromised: ca.compromised,
        agreement_our_next,
        phase_14_since_stage,
        // The read-back of the leaves our hosts present is not built.
        leaves: None,
        min_valid_seconds: leaf_days * 86_400,
    };
    let Some(stage) = stage else {
        let checks = vec![crate::Check { name: "ca rotation".into(), ok: true, detail: format!("{} (record: {})", status(&f), place.display()), fix: None }];
        return Ok(crate::Report::new("federate-rotate", checks, crate::EXIT_REFUSED));
    };
    let to = check(stage, &f)?;
    Err(refuse(
        "GB-189",
        format!(
            "`rotate {} ca {}` is designed, not built (docs/design/federation-key-rotation.md §4): its preconditions hold{}, and the stage's run is not in this goatbuilder. Nothing ran",
            o.with,
            stage.word(),
            to.map(|t| format!(" (it would move to {t})")).unwrap_or_default()
        ),
    ))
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
            leaves: None,
            min_valid_seconds: 86_400,
        }
    }

    fn record(stage: &str, next: Option<&str>) -> Record {
        let mut r = Record::new(stage, OURS);
        r.next = next.map(String::from);
        r
    }

    // --- the stage word (GB-282) ----------------------------------------------------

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
        assert!(m.contains("`rotate xab ca annouce` names no stage of the CA rotation"), "{m}");
        for w in STAGES {
            assert!(m.contains(w), "{m} names {w}");
        }
        assert!(m.contains("nothing ran"), "{m}");
    }

    // --- the status, no stage word ------------------------------------------------

    #[test]
    fn the_status_names_the_next_stage() {
        let s = status(&facts(true, None));
        assert!(s.contains("no rotation of our CA is under way") && s.contains("announce"), "{s}");
        let s = status(&facts(false, None));
        assert!(s.contains("gap") && s.contains("package v1"), "{s}");
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let s = status(&facts(true, Some(record("announced", Some(next)))));
        assert!(s.contains("announced") && s.contains(next) && s.contains("switch"), "{s}");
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

    #[test]
    fn announce_refuses_a_next_ca_that_is_not_one_ca_certificate() {
        let a = cert("a", false, 400);
        let b = cert("b", false, 400);
        let cases: Vec<(Option<String>, &str)> = vec![
            (None, "--next-ca"),
            (Some(format!("{a}{b}")), "exactly one certificate"),
            (Some(format!("{a}{}", ["-----BEGIN ", "PRIVATE KEY-----\nAAAA\n-----END ", "PRIVATE KEY-----\n"].concat())), "private key"),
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
        f.agreement_our_next = Some("sha256:3333333333333333333333333333333333333333333333333333333333333333".into());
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

    // --- retire -------------------------------------------------------------------

    #[test]
    fn retire_needs_every_leaf_read_back_under_the_next_ca() {
        let next = "sha256:2222222222222222222222222222222222222222222222222222222222222222";
        let e = check(Stage::Retire, &facts(true, Some(record("announced", Some(next))))).unwrap_err();
        assert_eq!(code(&e), "GB-318");
        assert!(e.to_string().contains("switch"), "{e}");
        let mut f = facts(true, Some(record("switched", Some(next))));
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
        f.leaves = Some(vec![("edge outward".into(), next.into()), ("core republisher".into(), next.into())]);
        assert_eq!(check(Stage::Retire, &f).unwrap(), Some(next.to_string()));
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
        assert_eq!(check(Stage::Gap, &f).unwrap(), Some(fp(&next)));
        // Compromised: even during a planned rotation.
        let mut f = facts(true, Some(record("announced", Some("sha256:22"))));
        f.next_ca = Some(next.clone().into_bytes());
        f.compromised = true;
        assert_eq!(check(Stage::Gap, &f).unwrap(), Some(fp(&next)));
        // A planned gap on v1 during another rotation is refused.
        let mut f = facts(false, Some(record("gap", Some("sha256:22"))));
        f.next_ca = Some(next.into_bytes());
        assert_eq!(code(&check(Stage::Gap, &f).unwrap_err()), "GB-318");
    }
}
