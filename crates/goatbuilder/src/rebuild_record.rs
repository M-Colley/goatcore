//! The signed records an eviction rebuild's root-of-trust check reads (ADR 1319
//! decision 8, docs/design/phoenix-root-of-trust.md): the administrative
//! workstation record, the offline CA custody record and each approver's token
//! statement.
//!
//! Each record is a JSON file signed beside it (`<file>.sig`) with
//! `ssh-keygen -Y sign -n <namespace>` by a person on
//! `goatnet_rebuild_approvers`, in that record's own namespace, so a signature
//! made for one kind of record never verifies as another. The signer named in
//! the record must be the one whose key verifies it.

use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use serde_json::Value;
use sha2::{Digest, Sha256};

/// One kind of signed record.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Workstation,
    Custody,
    Token,
    /// An endpoint's evidence (crate::endpoint_evidence).
    Endpoint,
}

impl Kind {
    pub fn schema(self) -> &'static str {
        match self {
            Kind::Workstation => "goat-rebuild-workstation/v1",
            Kind::Custody => "goat-rebuild-custody/v1",
            Kind::Token => "goat-rebuild-token/v1",
            Kind::Endpoint => "goat-endpoint-evidence/v1",
        }
    }

    /// The ssh-keygen -Y namespace the record is signed in.
    pub fn namespace(self) -> &'static str {
        match self {
            Kind::Workstation => "goat-rebuild-workstation",
            Kind::Custody => "goat-rebuild-custody",
            Kind::Token => "goat-rebuild-token",
            Kind::Endpoint => "goat-endpoint-evidence",
        }
    }

    /// The field that names the person who signs it.
    fn signer_field(self) -> &'static str {
        match self {
            Kind::Workstation => "operator",
            Kind::Custody => "custodian",
            Kind::Token => "approver",
            Kind::Endpoint => "recorder",
        }
    }
}

/// A record whose signature verified, with the fields every kind carries.
#[derive(Debug, Clone)]
pub struct Signed {
    pub signer: String,
    pub time: DateTime<Utc>,
    pub body: Value,
}

fn sha256_hex(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

pub fn is_sha256(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

/// Check `<file>.sig` over `file` for `signer` in `kind`'s namespace, against
/// the approvers.
fn verify_signature(
    file: &Path,
    bytes: &[u8],
    signer: &str,
    kind: Kind,
    approvers: &[(String, String)],
) -> Result<(), String> {
    let sig = PathBuf::from(format!("{}.sig", file.display()));
    if !sig.is_file() {
        return Err(format!("no signature beside it ({})", sig.display()));
    }
    let ns = kind.namespace();
    let allowed: String = approvers
        .iter()
        .map(|(h, k)| format!("{h} namespaces=\"{ns}\" {k}\n"))
        .collect();
    // The allowed-signers text goes in through a process substitution, so
    // nothing is written beside the operator's record, and the record's bytes
    // through stdin, so the bytes verified are the bytes already parsed.
    let child = crate::runner::Cmd::new("bash")
        .arg("-c")
        .arg("ssh-keygen -Y verify -f <(printf '%s' \"$1\") -I \"$2\" -n \"$3\" -s \"$4\"")
        .args(["bash", &allowed, signer, ns, &sig.display().to_string()])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn();
    let out = child.and_then(|mut c| {
        use std::io::Write;
        if let Some(mut i) = c.stdin.take() {
            i.write_all(bytes)?;
        }
        c.wait_with_output()
    });
    match out {
        Ok(o) if o.status.success() => Ok(()),
        Ok(o) => Err(format!(
            "the signature does not verify for {signer} on goatnet_rebuild_approvers in namespace {ns}: {}",
            String::from_utf8_lossy(&o.stderr).trim()
        )),
        Err(e) => Err(format!("could not start ssh-keygen -Y verify: {e}")),
    }
}

/// The eviction a record must be made for: the environment, the sites
/// presumed compromised (sorted, unique) and when the compromise began.
pub struct Bound<'a> {
    pub env: &'a str,
    pub scope: &'a [String],
    pub since: DateTime<Utc>,
}

/// Read `file` as a `kind` record for the eviction `b`, check its signature,
/// that it names this eviction's scope and compromised_since, and that it was
/// made after compromised_since.
pub fn read(
    file: &Path,
    kind: Kind,
    b: &Bound,
    approvers: &[(String, String)],
) -> Result<Signed, String> {
    let (env, since) = (b.env, b.since);
    let bytes =
        std::fs::read(file).map_err(|e| format!("{} cannot be read: {e}", file.display()))?;
    let body: Value = serde_json::from_slice(&bytes)
        .map_err(|e| format!("{} is not JSON: {e}", file.display()))?;
    let field = |k: &str| {
        body.get(k)
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string()
    };
    if field("schema") != kind.schema() {
        return Err(format!(
            "{} is not a {} record (schema {:?})",
            file.display(),
            kind.schema(),
            field("schema")
        ));
    }
    if field("env") != env {
        return Err(format!(
            "{} is for environment {:?}, not {env:?}",
            file.display(),
            field("env")
        ));
    }
    let mut scope: Vec<String> = body
        .get("scope")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default();
    scope.sort();
    scope.dedup();
    if scope != b.scope {
        return Err(format!(
            "{} was made for scope {scope:?}, not this eviction's {:?}: a record holds only for the eviction it names",
            file.display(),
            b.scope
        ));
    }
    let made_for =
        DateTime::parse_from_rfc3339(&field("compromised_since")).map(|t| t.with_timezone(&Utc));
    if made_for != Ok(since) {
        return Err(format!(
            "{} was made for compromised_since {:?}, not this eviction's {since}: a record holds only for the eviction it names",
            file.display(),
            field("compromised_since")
        ));
    }
    let signer = field(kind.signer_field());
    if signer.is_empty() {
        return Err(format!(
            "{} names no {}",
            file.display(),
            kind.signer_field()
        ));
    }
    let time = DateTime::parse_from_rfc3339(&field("time"))
        .map_err(|e| {
            format!(
                "{}: time {:?} is not an RFC 3339 time: {e}",
                file.display(),
                field("time")
            )
        })?
        .with_timezone(&Utc);
    if time <= since {
        return Err(format!(
            "{} was made at {time}, not after compromised_since {since}",
            file.display()
        ));
    }
    verify_signature(file, &bytes, &signer, kind, approvers)
        .map_err(|e| format!("{}: {e}", file.display()))?;
    Ok(Signed { signer, time, body })
}

/// The workstation record's own checks, once its signature verified: never
/// joined, a media digest, and the goatbuilder it records is the one running.
pub fn workstation(
    s: &Signed,
    running: &[u8],
    verified: Option<&[String]>,
) -> Result<String, String> {
    if s.body.get("never_joined").and_then(Value::as_bool) != Some(true) {
        return Err(format!("{} does not record that the workstation never joined the goatnet's mesh (never_joined: true)", s.signer));
    }
    let media = s
        .body
        .get("media_sha256")
        .and_then(Value::as_str)
        .unwrap_or("");
    if !is_sha256(media) {
        return Err(
            "media_sha256 is not the SHA-256 (64 lowercase hex) of the installation media".into(),
        );
    }
    if running.is_empty() {
        return Err(
            "the running goatbuilder could not be read, so it cannot be matched to the record"
                .into(),
        );
    }
    let recorded = s
        .body
        .get("goatbuilder_sha256")
        .and_then(Value::as_str)
        .unwrap_or("");
    let ours = sha256_hex(running);
    if recorded != ours {
        return Err(format!(
            "the record names goatbuilder {recorded:?}, but the goatbuilder running is {ours}: run the verified goatbuilder the record names"
        ));
    }
    match verified {
        None => {
            return Err(
                "the release row did not verify the release, so the running goatbuilder cannot be shown to be one it verified".into(),
            )
        }
        Some(v) if !v.iter().any(|d| d == &ours) => {
            return Err(format!(
                "the goatbuilder running ({ours}) is not one of the binaries the release row verified: run the goatbuilder from that release"
            ))
        }
        Some(_) => {}
    }
    Ok(format!(
        "{} recorded at {}: installed from media {}…, never joined the mesh, running this goatbuilder ({}…)",
        s.signer,
        s.time,
        &media[..12],
        &ours[..12]
    ))
}

/// The custody record's own checks: the CA was never on a host in scope, or
/// it was rotated after `since`.
pub fn custody(s: &Signed, since: DateTime<Utc>) -> Result<String, String> {
    let fp = s
        .body
        .get("ca_sha256")
        .and_then(Value::as_str)
        .unwrap_or("");
    if !is_sha256(fp) {
        return Err(
            "ca_sha256 is not the SHA-256 (64 lowercase hex) of the offline CA's certificate"
                .into(),
        );
    }
    if s.body
        .get("never_on_host_in_scope")
        .and_then(Value::as_bool)
        == Some(true)
    {
        return Ok(format!(
            "{} recorded at {}: the offline CA ({}…) was never on a host in scope",
            s.signer,
            s.time,
            &fp[..12]
        ));
    }
    match s.body.get("rotated_at").and_then(Value::as_str) {
        Some(t) => match DateTime::parse_from_rfc3339(t) {
            Ok(r) if r.with_timezone(&Utc) > since => Ok(format!(
                "{} recorded at {}: the offline CA was rotated at {t}, after compromised_since; the new CA is {}…",
                s.signer,
                s.time,
                &fp[..12]
            )),
            Ok(_) => Err(format!("the offline CA was rotated at {t}, not after compromised_since {since}: rotate it again before the rebuild")),
            Err(e) => Err(format!("rotated_at {t:?} is not an RFC 3339 time: {e}")),
        },
        None => Err("the record says neither never_on_host_in_scope: true nor a rotated_at after compromised_since: rotate the offline CA before the rebuild".into()),
    }
}

/// A token statement's own check.
pub fn token(s: &Signed) -> Result<(), String> {
    if s.body
        .get("token_not_used_in_scope")
        .and_then(Value::as_bool)
        == Some(true)
    {
        Ok(())
    } else {
        Err(format!(
            "{}'s statement does not say token_not_used_in_scope: true",
            s.signer
        ))
    }
}
