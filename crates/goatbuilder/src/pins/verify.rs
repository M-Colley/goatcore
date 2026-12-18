//! Reading and verifying the committed intent: schema, signature and diff.

use super::*;

/// The committed artifact, or {} when there isn't a usable one.
pub fn read_committed(path: &Path) -> Map<String, Value> {
    std::fs::read_to_string(path)
        .map(|t| parse_committed(&t))
        .unwrap_or_default()
}

pub fn validate_schema(p: &Paths, doc: &Map<String, Value>, where_: &str) -> Result<()> {
    let schema_path = p.intent_schema();
    let text = std::fs::read_to_string(&schema_path).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-254",
            format!("{}: {e}", schema_path.display()),
        ))
    })?;
    // Read, but not JSON, or not a draft 7 schema: the checkout's file is damaged (GB-329).
    let schema: Value = serde_json::from_str(&text).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-329",
            format!("{} is not JSON: {e}", p.rel(&schema_path)),
        ))
    })?;
    let compiled = jsonschema::Validator::options()
        .with_draft(jsonschema::Draft::Draft7)
        .build(&schema)
        .map_err(|e| {
            anyhow::Error::from(goat_errors::coded(
                "GB-329",
                format!(
                    "{} does not compile as a draft 7 schema: {e}",
                    p.rel(&schema_path)
                ),
            ))
        })?;
    let value = Value::Object(doc.clone());
    if let Some(e) = compiled.iter_errors(&value).next() {
        let loc = e.instance_path().to_string();
        let loc = if loc.is_empty() {
            "(document root)".to_string()
        } else {
            loc.trim_start_matches('/').to_string()
        };
        return die(format!(
            "{where_} fails {} at {loc}: {e}",
            p.rel(&schema_path)
        ));
    }
    Ok(())
}

// --- verify-at-read for the detached signature (signing.py) --------------------------

pub struct Verification {
    pub state: &'static str,
    pub detail: String,
    /// The openssl command that was started, as a dry run prints it (C11).
    pub ran: Option<String>,
}

pub(super) fn clean_spki_pem(path: &Path) -> Option<String> {
    let text = std::fs::read_to_string(path).ok()?;
    let mut body = Vec::new();
    let mut inside = false;
    for line in text.lines() {
        let line = line.trim();
        if line == "-----BEGIN PUBLIC KEY-----" {
            inside = true;
        } else if line == "-----END PUBLIC KEY-----" {
            break;
        } else if inside && !line.is_empty() && !line.contains(':') {
            body.push(line.to_string());
        }
    }
    if body.is_empty() {
        return None;
    }
    Some(format!(
        "-----BEGIN PUBLIC KEY-----\n{}\n-----END PUBLIC KEY-----\n",
        body.join("\n")
    ))
}

pub fn verify_file(p: &Paths, path: &Path, doc: &Map<String, Value>) -> Verification {
    use base64::Engine;
    let failed = |d: String| Verification {
        state: "failed",
        detail: d,
        ran: None,
    };
    let raw = match std::fs::read(path) {
        Ok(r) => r,
        Err(e) => return failed(format!("cannot read {}: {e}", path.display())),
    };
    let sig_path = PathBuf::from(format!("{}.sig", path.display()));
    if !sig_path.exists() {
        return failed(format!("{} has no detached signature at {} — an unsigned intent is refused, never graded ({SIGNER_HINT})", p.rel(path), p.rel(&sig_path)));
    }
    let ca_id = doc.get("ca_id").and_then(|c| c.as_str()).unwrap_or("");
    if ca_id.is_empty() || ca_id.contains('/') {
        return failed(format!("{} declares no usable ca_id — the verification key is resolved from the committed SPKI set by CA id, so an artifact naming none (or a path-shaped one) cannot be verified", p.rel(path)));
    }
    let pubkey_path = p.pubkey_dir().join(format!("{ca_id}.pem"));
    if !pubkey_path.exists() {
        return failed(format!("{} declares ca_id={ca_id} but {} is not committed — the key is never taken on the artifact's word alone", p.rel(path), p.rel(&pubkey_path)));
    }
    let pem = match clean_spki_pem(&pubkey_path) {
        Some(x) => x,
        None => {
            return failed(format!(
                "{} carries no PUBLIC KEY block",
                p.rel(&pubkey_path)
            ))
        }
    };
    let openssl = match find_openssl() {
        Some(o) => o,
        None => return Verification { state: "unavailable", detail: format!("cannot verify {}: openssl is not on PATH in this context. Refusing to treat an unverifiable intent as verified (fail closed)", p.rel(path)), ran: None },
    };
    let sig_der = match std::fs::read_to_string(&sig_path)
        .map_err(|e| e.to_string())
        .and_then(|t| {
            base64::engine::general_purpose::STANDARD
                .decode(t.trim())
                .map_err(|e| e.to_string())
        }) {
        Ok(b) => b,
        Err(e) => return failed(format!("{} is not base64: {e}", p.rel(&sig_path))),
    };
    let unavailable = |e: String| {
        Verification { state: "unavailable", detail: format!("cannot verify {}: openssl did not run ({e}). Refusing to treat an unverifiable intent as verified (fail closed)", p.rel(path)), ran: None }
    };
    let (ran, outcome) = openssl_verify(&openssl, ca_id, &raw, &sig_der, &pem);
    let result = match outcome {
        Err(e) => unavailable(e),
        Ok(false) => failed(format!("{} FAILED signature verification against {} — the file changed after signing, or the signature is not this artifact's. Refusing to grade against an intent nobody signed ({SIGNER_HINT})", p.rel(path), p.rel(&pubkey_path))),
        Ok(true) => Verification { state: "verified", detail: format!("signature valid (ca {ca_id}, {})", p.rel(&pubkey_path)), ran: None },
    };
    Verification { ran, ..result }
}

/// The `openssl` on PATH, if there is one.
pub fn find_openssl() -> Option<PathBuf> {
    std::env::var("PATH").ok().and_then(|pth| {
        std::env::split_paths(&pth)
            .map(|d| d.join("openssl"))
            .find(|f| f.is_file())
    })
}

/// Verifies a detached SHA-256 signature (DER) over `body` against an SPKI PEM
/// public key with `openssl dgst -verify`. Returns the command line it started
/// (C11) and `Ok(true)` verified, `Ok(false)` a signature that does not verify,
/// or `Err` when openssl could not be run (fail closed: never verified), a new
/// directory for its inputs included. openssl reads its inputs from a directory
/// made for this one verification (crate::scratch): a new name, this user only,
/// never one that already exists; `tag` starts its name.
pub fn openssl_verify(
    openssl: &Path,
    tag: &str,
    body: &[u8],
    sig_der: &[u8],
    spki_pem: &str,
) -> (Option<String>, std::result::Result<bool, String>) {
    let scratch = match verify_scratch(&std::env::temp_dir(), tag) {
        Ok(d) => d,
        Err(e) => {
            return (
                None,
                Err(format!("no scratch directory for openssl's inputs ({e})")),
            )
        }
    };
    let tmp = scratch.path();
    let (tp, ts, tb) = (tmp.join("spki.pem"), tmp.join("sig.der"), tmp.join("body"));
    let written = std::fs::write(&tp, spki_pem)
        .and(std::fs::write(&ts, sig_der))
        .and(std::fs::write(&tb, body));
    // Run in the scratch directory, by file name: the line is the same each run.
    let mut cmd = Cmd::new(openssl);
    cmd.current_dir(tmp).args([
        "dgst",
        "-sha256",
        "-verify",
        "spki.pem",
        "-signature",
        "sig.der",
        "body",
    ]);
    let ran = written.is_ok().then(|| cmd.line());
    let outcome = match written {
        Err(e) => Err(e.to_string()),
        Ok(()) => match cmd.output() {
            Err(e) => Err(e.to_string()),
            Ok(o) => Ok(o.status.success()),
        },
    };
    drop(scratch);
    (ran, outcome)
}

/// The directory openssl reads its inputs from (see crate::scratch).
fn verify_scratch(parent: &Path, tag: &str) -> std::io::Result<tempfile::TempDir> {
    crate::scratch::private_dir_in(&format!("intent-verify-{tag}-"), parent)
}

// --- the verb ------------------------------------------------------------------------

/// The one resolution pass, as data: every member's rendered pins.yml and every
/// goatnet's rendered intent, for callers (release, fastlane) that regenerate.
pub struct Rendered {
    pub pins: Vec<(String, PathBuf, String)>,
    pub intents: Vec<RenderedIntent>,
}

/// (goatnet, path, text, document, changed-against-the-committed-file)
pub type RenderedIntent = (String, PathBuf, String, Map<String, Value>, bool);

pub(super) fn unified_diff(current: &str, text: &str, from: &str, to: &str) -> Vec<String> {
    let diff = similar::TextDiff::from_lines(current, text);
    let out = diff
        .unified_diff()
        .context_radius(3)
        .header(from, to)
        .to_string();
    out.lines().map(|l| l.to_string()).collect()
}
