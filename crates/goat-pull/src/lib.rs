//! The pull converger's contract (docs/design/goatbuilder-pull-converger-stages.md,
//! stage 2): what a machine does with its goatnet's signed intent, and the line
//! it writes after each attempt. The on-host agent (`goat-pull-agent`) and
//! goatbuilder's `converger::Pull` both use it, so a machine and goatbuilder
//! apply one rule (ADR 1109 D6 and D7, Accepted; ADR 1198).
//!
//! - [`accept`]: the acceptance rule. The signature is checked over the raw
//!   bytes, by the [`Verify`] the caller passes, before anything in the
//!   document is read.
//! - [`StatusLine`]: the one line a machine appends after each attempt.

use std::collections::BTreeMap;
use std::path::Path;

use anyhow::Result;
use serde::{Deserialize, Serialize};
use serde_json::Value;

/// What a signature check over the raw bytes found.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verification {
    /// The signature verifies against the CA key.
    Verified,
    /// It does not: the bytes changed after signing, or another key signed them.
    Failed,
    /// It could not be checked (no verifier, or the verifier did not run). An
    /// intent that cannot be checked is refused, never applied.
    Unavailable(String),
}

/// The signature check [`accept`] runs first: `(raw, signature DER, CA public
/// key PEM)`. goatbuilder passes its OpenSSL check; the agent passes its own.
pub type Verify<'a> = &'a dyn Fn(&[u8], &[u8], &str) -> Verification;

/// The intent format [`accept`] reads (IntentV1).
const INTENT_FORMAT: &str = "goat-intent-v1";

/// The format of a machine's status line.
pub const STATUS_FORMAT: &str = "goat-pull-status-v1";

/// Why a machine does not apply a fetched intent. The machine keeps running
/// what it last applied and writes the refusal into its status line.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Refusal {
    /// The signature does not verify against the CA key the machine holds, or
    /// could not be checked. Nothing in the document was read.
    Unverified(String),
    /// Signed, but not an IntentV1 this rule can read.
    Malformed(String),
    /// The intent names another goatnet than the machine's own.
    OtherGoatnet { intent: String, machine: String },
    /// The intent does not list the machine's member group.
    NotAMember { goatnet: String, member: String },
    /// A serial lower than the last one this machine applied (D6: a revert is
    /// a new, higher serial, never an older document replayed).
    Older { serial: u64, last: u64 },
}

impl std::fmt::Display for Refusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Refusal::Unverified(d) => write!(f, "not applied: the signature does not verify ({d})"),
            Refusal::Malformed(d) => write!(
                f,
                "not applied: signed, but not an intent this machine reads ({d})"
            ),
            Refusal::OtherGoatnet { intent, machine } => write!(
                f,
                "not applied: the intent is goatnet {intent}'s, and this machine is in goatnet {machine}"
            ),
            Refusal::NotAMember { goatnet, member } => write!(
                f,
                "not applied: goatnet {goatnet}'s intent does not list member group {member}"
            ),
            Refusal::Older { serial, last } => write!(
                f,
                "not applied: serial {serial} is lower than serial {last}, the last applied"
            ),
        }
    }
}

/// What a verified intent declares for one member group.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Accepted {
    pub goatnet: String,
    pub serial: u64,
    pub content_hash: String,
    /// Component name to the ref the member group runs. A component absent for
    /// the member is not in the map.
    pub components: BTreeMap<String, String>,
    /// For each component in `components` that names one, the play variable
    /// its ref is passed in (IntentV1's `var`, for example `portal_image`).
    pub vars: BTreeMap<String, String>,
}

/// The outcome of [`accept`]: apply this intent, or it is the one already applied.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verdict {
    Apply(Accepted),
    AlreadyApplied(Accepted),
}

impl Verdict {
    pub fn accepted(&self) -> &Accepted {
        match self {
            Verdict::Apply(a) | Verdict::AlreadyApplied(a) => a,
        }
    }
}

/// The acceptance rule, in order: (1) the detached signature (`sig_b64`, base64
/// DER, as `intent-sign` writes `intent.json.sig`) verifies over `raw` against
/// `spki_pem`, the goatnet CA's public key the machine holds, by `verify`,
/// before the document is parsed (D7); a signature that could not be checked
/// is refused like one that failed; (2) the document is an IntentV1 with a
/// serial; (3) it names `goatnet`, the machine's own; (4) it lists `member`;
/// (5) its serial is not lower than `last`, the serial this machine last
/// applied, and equal to it is already applied (D6); (6) the refs read are
/// `member`'s alone.
pub fn accept(
    raw: &[u8],
    sig_b64: &str,
    spki_pem: &str,
    own_goatnet: &str,
    last: Option<u64>,
    member: &str,
    verify: Verify<'_>,
) -> std::result::Result<Verdict, Refusal> {
    use base64::Engine;
    let sig_der = base64::engine::general_purpose::STANDARD
        .decode(sig_b64.trim())
        .map_err(|e| Refusal::Unverified(format!("the signature is not base64: {e}")))?;
    if !spki_pem.contains("-----BEGIN PUBLIC KEY-----") {
        return Err(Refusal::Unverified(
            "the CA key carries no PUBLIC KEY block".into(),
        ));
    }
    match verify(raw, &sig_der, spki_pem) {
        Verification::Verified => {}
        Verification::Failed => {
            return Err(Refusal::Unverified(
                "the bytes changed after signing, or another key signed them".into(),
            ))
        }
        Verification::Unavailable(d) => {
            return Err(Refusal::Unverified(format!(
                "the signature could not be checked, and an intent that cannot be checked is not applied: {d}"
            )))
        }
    }

    let doc: Value =
        serde_json::from_slice(raw).map_err(|e| Refusal::Malformed(format!("not JSON: {e}")))?;
    let format = doc.get("format").and_then(Value::as_str).unwrap_or("");
    if format != INTENT_FORMAT {
        return Err(Refusal::Malformed(format!(
            "format is '{format}', not {INTENT_FORMAT}"
        )));
    }
    let goatnet = doc
        .get("goatnet")
        .and_then(Value::as_str)
        .ok_or_else(|| Refusal::Malformed("no goatnet".into()))?
        .to_string();
    let serial = doc
        .get("serial")
        .and_then(Value::as_u64)
        .ok_or_else(|| Refusal::Malformed("no serial".into()))?;
    if goatnet != own_goatnet {
        return Err(Refusal::OtherGoatnet {
            intent: goatnet,
            machine: own_goatnet.to_string(),
        });
    }
    let content_hash = doc
        .get("content_hash")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let listed = doc
        .get("members")
        .and_then(Value::as_array)
        .map(|m| m.iter().any(|x| x.as_str() == Some(member)))
        .unwrap_or(false);
    if !listed {
        return Err(Refusal::NotAMember {
            goatnet,
            member: member.to_string(),
        });
    }
    if let Some(last) = last {
        if serial < last {
            return Err(Refusal::Older { serial, last });
        }
    }

    let (mut components, mut vars) = (BTreeMap::new(), BTreeMap::new());
    for c in doc
        .get("components")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        let Some(name) = c.get("name").and_then(Value::as_str) else {
            continue;
        };
        let cell = c.get("members").and_then(|m| m.get(member));
        let resolved =
            cell.and_then(|x| x.get("state")).and_then(Value::as_str) == Some("resolved");
        if let Some(reference) = cell
            .and_then(|x| x.get("value"))
            .and_then(Value::as_str)
            .filter(|_| resolved)
        {
            components.insert(name.to_string(), reference.to_string());
            if let Some(var) = c.get("var").and_then(Value::as_str) {
                vars.insert(name.to_string(), var.to_string());
            }
        }
    }
    let a = Accepted {
        goatnet,
        serial,
        content_hash,
        components,
        vars,
    };
    Ok(if last == Some(serial) {
        Verdict::AlreadyApplied(a)
    } else {
        Verdict::Apply(a)
    })
}

/// One line of `status/<env>/<machine>.jsonl`, written by the machine after
/// each attempt; the newest line is last.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct StatusLine {
    pub format: String,
    /// ISO 8601 UTC.
    pub ts: String,
    pub goatnet: String,
    pub member: String,
    /// The serial of the intent this attempt read.
    pub serial: u64,
    #[serde(default)]
    pub content_hash: String,
    /// `applied`, `refused` (the acceptance rule said no) or `failed` (accepted,
    /// and the play did not finish).
    pub action: String,
    /// What the machine runs after this attempt, component to ref. Present on
    /// `applied`; a `refused` or `failed` line leaves the last applied in force.
    #[serde(default)]
    pub components: BTreeMap<String, String>,
    /// The catalog code of a `refused` or `failed` line (ops/errors/catalog.d/).
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub code: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub detail: String,
}

impl StatusLine {
    /// The line for an applied intent.
    pub fn applied(ts: &str, member: &str, a: &Accepted) -> Self {
        StatusLine {
            format: STATUS_FORMAT.into(),
            ts: ts.into(),
            goatnet: a.goatnet.clone(),
            member: member.into(),
            serial: a.serial,
            content_hash: a.content_hash.clone(),
            action: "applied".into(),
            components: a.components.clone(),
            code: String::new(),
            detail: String::new(),
        }
    }

    /// The line for an intent the acceptance rule refused; `serial` is the
    /// intent's when the rule read it, else 0.
    pub fn refused(
        ts: &str,
        goatnet: &str,
        member: &str,
        serial: u64,
        code: &str,
        detail: &str,
    ) -> Self {
        StatusLine {
            format: STATUS_FORMAT.into(),
            ts: ts.into(),
            goatnet: goatnet.into(),
            member: member.into(),
            serial,
            content_hash: String::new(),
            action: "refused".into(),
            components: BTreeMap::new(),
            code: code.into(),
            detail: detail.into(),
        }
    }

    /// The line for an accepted intent whose play did not finish.
    pub fn failed(ts: &str, member: &str, a: &Accepted, code: &str, detail: &str) -> Self {
        StatusLine {
            action: "failed".into(),
            components: BTreeMap::new(),
            code: code.into(),
            detail: detail.into(),
            ..StatusLine::applied(ts, member, a)
        }
    }
}

/// Every line of a status file, oldest first. A line that does not parse, or
/// is not this format, makes the file unreadable (C7: unknown, never done).
pub fn read_status(path: &Path) -> Result<Vec<StatusLine>> {
    let text = std::fs::read_to_string(path)
        .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", path.display())))?;
    let mut lines = Vec::new();
    for (n, l) in text
        .lines()
        .enumerate()
        .filter(|(_, l)| !l.trim().is_empty())
    {
        let s: StatusLine = serde_json::from_str(l).map_err(|e| {
            goat_errors::coded(
                "GB-024",
                format!("{} line {}: record unreadable: {e}", path.display(), n + 1),
            )
        })?;
        if s.format != STATUS_FORMAT {
            return Err(goat_errors::coded(
                "GB-024",
                format!(
                    "{} line {}: record unreadable: format '{}', not {STATUS_FORMAT}",
                    path.display(),
                    n + 1,
                    s.format
                ),
            )
            .into());
        }
        lines.push(s);
    }
    Ok(lines)
}

#[cfg(test)]
mod tests {
    use super::*;

    const KEY: &str = "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n";
    const NEW: &str = "ghcr.io/o/portal:v2@sha256:2222";

    fn intent(serial: u64) -> Vec<u8> {
        serde_json::to_vec(&serde_json::json!({
            "format": "goat-intent-v1",
            "goatnet": "dev",
            "members": ["dev_core", "dev_obs"],
            "serial": serial,
            "content_hash": "sha256:00",
            "components": [{
                "name": "portal",
                "var": "portal_image",
                "members": {
                    "dev_core": {"state": "resolved", "value": NEW},
                    "dev_obs": {"state": "absent"}
                }
            }]
        }))
        .unwrap()
    }

    fn sig() -> String {
        use base64::Engine;
        base64::engine::general_purpose::STANDARD.encode(b"signature-bytes")
    }

    fn verified(_: &[u8], _: &[u8], _: &str) -> Verification {
        Verification::Verified
    }

    #[test]
    fn an_unavailable_check_refuses_and_never_applies() {
        let raw = intent(7);
        let unavailable =
            |_: &[u8], _: &[u8], _: &str| Verification::Unavailable("no verifier".into());
        let r = accept(&raw, &sig(), KEY, "dev", None, "dev_core", &unavailable).unwrap_err();
        assert!(
            matches!(&r, Refusal::Unverified(d) if d.contains("no verifier")),
            "{r}"
        );
        assert!(r.to_string().contains("could not be checked"), "{r}");
        // The same intent with a verifier that verifies is applied, with the
        // play variable of each component it runs.
        let Ok(Verdict::Apply(a)) = accept(&raw, &sig(), KEY, "dev", None, "dev_core", &verified)
        else {
            panic!("not applied")
        };
        assert_eq!(
            a.vars,
            BTreeMap::from([("portal".into(), "portal_image".into())])
        );
    }

    #[test]
    fn a_failed_check_refuses_before_the_document_is_read() {
        let failed = |_: &[u8], _: &[u8], _: &str| Verification::Failed;
        for raw in [intent(7), b"not json".to_vec()] {
            assert!(matches!(
                accept(&raw, &sig(), KEY, "dev", None, "dev_core", &failed),
                Err(Refusal::Unverified(_))
            ));
        }
        // Verified but not JSON: refused as malformed, after the check.
        assert!(matches!(
            accept(b"not json", &sig(), KEY, "dev", None, "dev_core", &verified),
            Err(Refusal::Malformed(_))
        ));
    }

    #[test]
    fn the_verifier_gets_the_raw_bytes_the_decoded_signature_and_the_key() {
        let raw = intent(7);
        let seen = std::cell::RefCell::new(None);
        let record = |r: &[u8], s: &[u8], k: &str| {
            *seen.borrow_mut() = Some((r.to_vec(), s.to_vec(), k.to_string()));
            Verification::Verified
        };
        accept(&raw, &sig(), KEY, "dev", None, "dev_core", &record).unwrap();
        assert_eq!(
            seen.into_inner(),
            Some((raw, b"signature-bytes".to_vec(), KEY.to_string()))
        );
    }

    #[test]
    fn a_status_line_round_trips_and_a_foreign_line_is_unreadable() {
        let t = tempfile::tempdir().unwrap();
        let a = Accepted {
            goatnet: "dev".into(),
            serial: 3,
            content_hash: "sha256:00".into(),
            components: BTreeMap::from([("portal".into(), NEW.into())]),
            vars: BTreeMap::new(),
        };
        let line = StatusLine::applied("2026-12-08T00:00:00Z", "dev_core", &a);
        let p = t.path().join("m.jsonl");
        std::fs::write(&p, serde_json::to_string(&line).unwrap() + "\n").unwrap();
        assert_eq!(read_status(&p).unwrap(), vec![line]);
        std::fs::write(&p, "{\"format\":\"goat-ledger-v1\",\"ts\":\"x\",\"goatnet\":\"dev\",\"member\":\"m\",\"serial\":1,\"action\":\"applied\"}\n").unwrap();
        assert!(read_status(&p).is_err());
    }
}
