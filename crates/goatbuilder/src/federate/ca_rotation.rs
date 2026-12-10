//! The CA rotation record of one peering (ADR 1242 decision 5, key-rotation design §4): a
//! library. Phase 5 writes it when it places a partner's changed CA set; no
//! `rotate … ca` stage calls it yet.
//!
//! It lives beside our CA state, `<deploy.state_dir>/<site>-ca/<partner>-ca-rotation.json`,
//! one place and one rule for CA custody records, with the leaf key record. An
//! override path (FED_CA_ROTATION_RECORD) that resolves inside the peering's
//! working folder, links followed, is refused (GB-319): the working folder is
//! cleaned and rebuilt by the phases, and the record must outlive it.
//!
//! The record is read only as a regular file that is not a link, and written
//! whole, under a lock, to a temporary file in its folder that is then renamed
//! over it (mode 0600, folder 0700). It is written BEFORE anything a stage
//! places or mints, so a killed stage is finished from it, never decided again.
//! A missing record is refused for the stages that need one (GB-319). Of the
//! stages, only those that start a rotation and distrust create it; phase 5
//! creates it too when it places a partner's changed CA set, with the stage
//! `retired`, the word for no rotation of ours under way.
// The `rotate … ca` stages that call it come in the next steps; until then
// phase 5 and the tests are its only callers.
#![allow(dead_code)]

use std::io::Write;
use std::path::{Path, PathBuf};

use anyhow::Result;
use serde::{Deserialize, Serialize};

/// The stages that create a record; every other stage needs one.
pub const CREATES: &[&str] = &["announce", "gap", "distrust"];

/// The record's schema word.
pub const SCHEMA: &str = "goatbuilder.ca-rotation/v1";

fn refuse(msg: impl Into<String>) -> anyhow::Error {
    goat_errors::coded("GB-319", msg.into()).into()
}

/// A partner CA we distrusted, and when.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PartnerRetired {
    pub fingerprint: String,
    pub at: String,
}

/// One automatic replacement of `theirs-ca.pem` (ADR 1242 decisions 4 and 5): the set
/// moved aside, the set placed, and where the old file was kept.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PartnerReplaced {
    pub at: String,
    pub from: Vec<String>,
    pub to: Vec<String>,
    pub kept_at: String,
}

/// The rotation record of one peering.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Record {
    pub schema: String,
    /// announced, switched, retired, gap or distrusted.
    pub stage: String,
    /// A nonce, once per stage, so a resumed stage keeps its id.
    #[serde(default)]
    pub id: String,
    /// When the record entered its stage (UTC, RFC 3339): a stage's phase 14
    /// counts only after it.
    #[serde(default)]
    pub since: String,
    /// Our CA issuing our leaves now.
    pub current: String,
    /// Our next CA, during a rotation.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub next: Option<String>,
    /// The SHA-256 of the exact next-CA file given (`--next-ca`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub next_cert_sha256: Option<String>,
    /// Set only by `gap --compromised`, never cleared.
    #[serde(default)]
    pub compromised: bool,
    /// Our CAs this peering retired: never announced or placed again.
    #[serde(default)]
    pub retired: Vec<String>,
    /// The agreement digest confirmed at each stage's phase 6, by stage.
    #[serde(default)]
    pub agreement_digest: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    pub partner_retired: Vec<PartnerRetired>,
    #[serde(default)]
    pub partner_replaced: Vec<PartnerReplaced>,
    /// Set by `switch --and-retire`: this switch also retires our old CA in
    /// the same run (phases 3 to 14, the agreement naming the next CA alone);
    /// `retire` completes it on the leaves read back, running no phase, once
    /// that run's phases 6 and 14 have passed. `switch --back` clears it.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub retire: bool,
}

impl Record {
    pub fn new(stage: &str, current: &str) -> Self {
        Record {
            schema: SCHEMA.into(),
            stage: stage.into(),
            id: String::new(),
            since: super::state::now(),
            current: current.into(),
            next: None,
            next_cert_sha256: None,
            compromised: false,
            retired: Vec::new(),
            agreement_digest: Default::default(),
            partner_retired: Vec::new(),
            partner_replaced: Vec::new(),
            retire: false,
        }
    }

    pub fn is_retired(&self, fp: &str) -> bool {
        self.retired.iter().any(|r| r == fp)
    }

    pub fn is_partner_retired(&self, fp: &str) -> bool {
        self.partner_retired
            .iter()
            .any(|r| super::prompt::same_value(&r.fingerprint, fp))
    }

    pub fn distrust_partner(&mut self, fp: &str, at: &str) {
        if !self.is_partner_retired(fp) {
            self.partner_retired.push(PartnerRetired {
                fingerprint: fp.into(),
                at: at.into(),
            });
        }
    }

    pub fn replaced_partner_set(
        &mut self,
        from: &[String],
        to: &[String],
        kept_at: &str,
        at: &str,
    ) {
        self.partner_replaced.push(PartnerReplaced {
            at: at.into(),
            from: from.to_vec(),
            to: to.to_vec(),
            kept_at: kept_at.into(),
        });
    }
}

/// The real path of `p`, its last existing ancestor resolved with links
/// followed and the rest appended: a path not created yet still resolves.
fn resolved(p: &Path) -> PathBuf {
    let mut tail = Vec::new();
    let mut cur = p.to_path_buf();
    loop {
        if let Ok(r) = std::fs::canonicalize(&cur) {
            return tail.iter().rev().fold(r, |acc: PathBuf, c| acc.join(c));
        }
        match (cur.file_name().map(|n| n.to_os_string()), cur.parent()) {
            (Some(n), Some(parent)) => {
                tail.push(n);
                cur = parent.to_path_buf();
            }
            _ => return p.to_path_buf(),
        }
    }
}

/// Where the record of `partner` lives: beside our CA state, or `over` when
/// the deployment names one outside the working folder `work`.
pub fn record_path(
    state_dir: &Path,
    site: &str,
    partner: &str,
    over: Option<&Path>,
    work: &Path,
) -> Result<PathBuf> {
    let Some(p) = over else {
        return Ok(state_dir.join(format!("{site}-ca/{partner}-ca-rotation.json")));
    };
    if resolved(p).starts_with(resolved(work)) {
        return Err(refuse(format!(
            "the CA rotation record {} is inside the working folder {} (links followed); it must outlive the folder the phases clean, so keep it beside the CA state ({}/{site}-ca/) or anywhere outside {}",
            p.display(),
            work.display(),
            state_dir.display(),
            work.display()
        )));
    }
    Ok(p.to_path_buf())
}

/// The record at `p`: `None` when there is none. A link, a file that is not
/// regular, or one that is not a record is refused.
pub fn read(p: &Path) -> Result<Option<Record>> {
    let meta = match std::fs::symlink_metadata(p) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => {
            return Err(refuse(format!(
                "the CA rotation record {} cannot be read ({e})",
                p.display()
            )))
        }
    };
    if meta.file_type().is_symlink() {
        return Err(refuse(format!(
            "the CA rotation record {} is a link; it is read only as a file of its own",
            p.display()
        )));
    }
    if !meta.is_file() {
        return Err(refuse(format!(
            "the CA rotation record {} is not a regular file",
            p.display()
        )));
    }
    let bytes = std::fs::read(p).map_err(|e| {
        refuse(format!(
            "the CA rotation record {} cannot be read ({e})",
            p.display()
        ))
    })?;
    let r: Record = serde_json::from_slice(&bytes).map_err(|e| {
        refuse(format!(
            "the CA rotation record {} is not a record ({e}); nothing was changed",
            p.display()
        ))
    })?;
    if r.schema != SCHEMA {
        return Err(refuse(format!(
            "the CA rotation record {} is {:?}, not {SCHEMA}",
            p.display(),
            r.schema
        )));
    }
    Ok(Some(r))
}

/// The record a stage runs from. `stage` must be able to create one when
/// there is none.
pub fn require(p: &Path, stage: &str) -> Result<Option<Record>> {
    match read(p)? {
        Some(r) => Ok(Some(r)),
        None if CREATES.contains(&stage) => Ok(None),
        None => Err(refuse(format!(
            "`rotate … ca {stage}` needs the peering's CA rotation record, and there is none at {}; it is never rebuilt from the package or the agreement. Of the stages, only announce, gap or distrust creates one",
            p.display()
        ))),
    }
}

/// Write `r` at `p` whole: under a lock in its folder, to a temporary file
/// (0600) that is renamed over it. The folder is made 0700.
pub fn write(p: &Path, r: &Record) -> Result<()> {
    use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
    if std::fs::symlink_metadata(p).is_ok_and(|m| m.file_type().is_symlink()) {
        return Err(refuse(format!(
            "the CA rotation record {} is a link; it is written only as a file of its own",
            p.display()
        )));
    }
    let dir = p
        .parent()
        .ok_or_else(|| refuse(format!("{} has no folder", p.display())))?;
    let io = |what: &str, e: std::io::Error| {
        refuse(format!(
            "the CA rotation record {}: {what} ({e}); nothing was changed",
            p.display()
        ))
    };
    std::fs::create_dir_all(dir).map_err(|e| io("cannot make its folder", e))?;
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700))
        .map_err(|e| io("cannot make its folder private", e))?;
    let name = p
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let lock = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .mode(0o600)
        .open(dir.join(format!(".{name}.lock")))
        .map_err(|e| io("cannot open its lock", e))?;
    lock.lock().map_err(|e| io("cannot take its lock", e))?;
    let tmp = dir.join(format!(".{name}.{}.tmp", std::process::id()));
    let body = serde_json::to_vec_pretty(r)
        .map_err(|e| refuse(format!("cannot encode the CA rotation record ({e})")))?;
    let mut f = std::fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(&tmp)
        .map_err(|e| io("cannot write its temporary file", e))?;
    let done = f
        .write_all(&body)
        .and_then(|_| f.write_all(b"\n"))
        .and_then(|_| f.sync_all())
        .and_then(|_| std::fs::rename(&tmp, p));
    if let Err(e) = done {
        let _ = std::fs::remove_file(&tmp);
        return Err(io("cannot write it", e));
    }
    // The lock file stays: removing it would let a waiter lock a file no
    // later writer sees.
    drop(lock);
    Ok(())
}

/// Where announce keeps a copy of our next CA's certificate (public, the
/// certificate alone): beside the record, so every later run of the peering
/// reads the same bytes (FED_NEXT_CA_CERT).
pub fn next_cert_path(record: &Path) -> PathBuf {
    record.with_extension("next-ca.pem")
}

/// Write `bytes` (our next CA's certificate) beside the record at `p`: a
/// temporary file (0600, created new) renamed over it; a link there is
/// refused.
pub fn write_next_cert(p: &Path, bytes: &[u8]) -> Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let to = next_cert_path(p);
    let io = |what: &str, e: std::io::Error| {
        refuse(format!(
            "our next CA's certificate beside {}: {what} ({e}); nothing else was changed",
            p.display()
        ))
    };
    if std::fs::symlink_metadata(&to).is_ok_and(|m| m.file_type().is_symlink()) {
        return Err(refuse(format!(
            "{} is a link; it is written only as a file of its own",
            to.display()
        )));
    }
    let tmp = to.with_extension(format!("pem.{}.tmp", std::process::id()));
    let mut f = std::fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        // create_new is O_CREAT|O_EXCL: it never follows a link at `tmp`.
        .open(&tmp)
        .map_err(|e| io("cannot write its temporary file", e))?;
    let done = f
        .write_all(bytes)
        .and_then(|_| f.sync_all())
        .and_then(|_| std::fs::rename(&tmp, &to));
    if let Err(e) = done {
        let _ = std::fs::remove_file(&tmp);
        return Err(io("cannot write it", e));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn code(e: &anyhow::Error) -> &str {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.as_str())
            .unwrap_or_default()
    }

    const FP_A: &str = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const FP_B: &str = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";

    #[test]
    fn the_record_lives_beside_the_ca_state() {
        let d = tempfile::tempdir().unwrap();
        let state = d.path().join("state");
        let work = d.path().join("work/xab");
        let p = record_path(&state, "zagros", "xab", None, &work).unwrap();
        assert_eq!(p, state.join("zagros-ca/xab-ca-rotation.json"));
    }

    #[test]
    fn an_override_inside_the_working_folder_is_refused_links_followed() {
        let d = tempfile::tempdir().unwrap();
        let state = d.path().join("state");
        let work = d.path().join("work/xab");
        std::fs::create_dir_all(work.join("pki")).unwrap();
        for inside in [work.join("r.json"), work.join("pki/r.json")] {
            let e = record_path(&state, "zagros", "xab", Some(&inside), &work).unwrap_err();
            assert_eq!(code(&e), "GB-319", "{e}");
            assert!(e.to_string().contains("inside the working folder"), "{e}");
        }
        // A folder outside that is a link into the working folder counts as inside.
        let link = d.path().join("elsewhere");
        std::os::unix::fs::symlink(work.join("pki"), &link).unwrap();
        let e =
            record_path(&state, "zagros", "xab", Some(&link.join("r.json")), &work).unwrap_err();
        assert_eq!(code(&e), "GB-319", "{e}");
        let ok = d.path().join("custody/xab.json");
        assert_eq!(
            record_path(&state, "zagros", "xab", Some(&ok), &work).unwrap(),
            ok
        );
    }

    /// A distrusted CA is matched as fingerprints are compared everywhere:
    /// case and the sha256: prefix do not matter.
    #[test]
    fn a_distrusted_ca_matches_whatever_its_case_or_prefix() {
        let hex = "ab".repeat(32);
        let mut r = Record::new("retired", "sha256:00");
        r.partner_retired.push(PartnerRetired {
            fingerprint: format!("sha256:{}", hex.to_uppercase()),
            at: "2026-11-15T00:00:00Z".into(),
        });
        assert!(r.is_partner_retired(&format!("sha256:{hex}")));
        assert!(r.is_partner_retired(&hex));
        assert!(!r.is_partner_retired(&format!("sha256:{}", "cd".repeat(32))));
    }

    #[test]
    fn a_missing_record_is_refused_except_by_a_stage_that_creates_one() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("zagros-ca/xab-ca-rotation.json");
        assert!(read(&p).unwrap().is_none());
        for stage in ["switch", "retire"] {
            let e = require(&p, stage).unwrap_err();
            assert_eq!(code(&e), "GB-319", "{e}");
            assert!(
                e.to_string().contains("announce, gap or distrust"),
                "{stage}: {e}"
            );
        }
        for stage in ["announce", "gap", "distrust"] {
            assert!(
                require(&p, stage).unwrap().is_none(),
                "{stage} creates the record"
            );
        }
    }

    #[test]
    fn a_record_is_written_whole_for_the_owner_only_and_read_back() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("zagros-ca/xab-ca-rotation.json");
        let mut r = Record::new("announced", FP_A);
        r.next = Some(FP_B.into());
        r.retired.push("sha256:cc".into());
        write(&p, &r).unwrap();
        use std::os::unix::fs::PermissionsExt;
        let mode = |q: &std::path::Path| std::fs::metadata(q).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode(&p), 0o600);
        assert_eq!(mode(p.parent().unwrap()), 0o700);
        let back = read(&p).unwrap().unwrap();
        assert_eq!(back, r);
        assert!(back.is_retired("sha256:cc") && !back.is_retired(FP_A));
        let left: Vec<_> = std::fs::read_dir(p.parent().unwrap())
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
            .collect();
        assert!(
            left.contains(&"xab-ca-rotation.json".to_string()),
            "{left:?}"
        );
        assert!(
            !left.iter().any(|n| n.ends_with(".tmp")),
            "no temporary file is left: {left:?}"
        );
        // A second write replaces it whole.
        r.stage = "switched".into();
        write(&p, &r).unwrap();
        assert_eq!(read(&p).unwrap().unwrap().stage, "switched");
    }

    #[test]
    fn a_record_that_is_a_link_or_not_a_record_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let dir = d.path().join("zagros-ca");
        std::fs::create_dir_all(&dir).unwrap();
        let real = d.path().join("real.json");
        write(&real, &Record::new("announced", FP_A)).unwrap();
        let p = dir.join("xab-ca-rotation.json");
        std::os::unix::fs::symlink(&real, &p).unwrap();
        let e = read(&p).unwrap_err();
        assert_eq!(code(&e), "GB-319", "{e}");
        assert!(e.to_string().contains("link"), "{e}");
        let e = write(&p, &Record::new("announced", FP_A)).unwrap_err();
        assert_eq!(code(&e), "GB-319", "{e}");
        std::fs::remove_file(&p).unwrap();
        std::fs::write(&p, "{not json").unwrap();
        assert_eq!(code(&read(&p).unwrap_err()), "GB-319");
    }

    #[test]
    fn partner_side_entries_are_kept() {
        let mut r = Record::new("distrusted", FP_A);
        r.distrust_partner(FP_B, "2026-11-15T18:00:00Z");
        r.replaced_partner_set(
            &[FP_A.into()],
            &[FP_A.into(), FP_B.into()],
            "/w/theirs-ca.pem.replaced-x",
            "2026-11-15T18:01:00Z",
        );
        assert!(r.is_partner_retired(FP_B) && !r.is_partner_retired(FP_A));
        assert_eq!(r.partner_replaced.len(), 1);
        assert_eq!(r.partner_replaced[0].from, [FP_A.to_string()]);
        assert_eq!(r.partner_replaced[0].kept_at, "/w/theirs-ca.pem.replaced-x");
    }
}
