//! The registry read token a deploy's hosts pull private images with: a GitHub
//! App installation token that expires within the hour, minted here on the
//! controller for each play (docs/design/ghcr-private-pull.md).
//!
//! The App's private key stays with the operator's secret store; a host only
//! ever holds the minted token, in RAM, for the docker credential helper the
//! docker-engine role installs (roles/docker-engine/tasks/ghcr-login.yml).
//! The token is asked for with `packages: read` alone, whatever else the App
//! is granted, and is withheld from every line of output (crate::redact).
//!
//! Nothing is minted when no App is configured: a deploy that pulls only public
//! images, or one still supplying GHCR_READ_TOKEN, runs as before.

use std::collections::HashMap;
use std::path::Path;
use std::process::Stdio;
use std::sync::Mutex;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use base64::Engine as _;

use crate::runner::Cmd;

/// The App's numeric id.
pub(crate) const APP_ID: &str = "GOAT_REGISTRY_APP_ID";
/// The App's installation on the organization that owns the image packages.
pub(crate) const INSTALLATION_ID: &str = "GOAT_REGISTRY_APP_INSTALLATION_ID";
/// The App's private key, PEM (the store resolves it for the one command).
pub(crate) const APP_KEY: &str = "GOAT_REGISTRY_APP_KEY";
/// The GitHub API the token is asked of; GitHub Enterprise Server sets its own.
pub(crate) const API_URL: &str = "GOAT_REGISTRY_APP_API";
/// The variable a play reads the minted token from (ghcr-login.yml).
pub(crate) const TOKEN_ENV: &str = "GOAT_REGISTRY_READ_TOKEN";
/// When that token expires, in seconds since the epoch, as GitHub said. The
/// host keeps it beside the token, and its credential helper stops serving the
/// token from then, so a pull after the hour goes anonymous instead of
/// presenting an expired credential.
pub(crate) const EXPIRES_ENV: &str = "GOAT_REGISTRY_READ_TOKEN_EXPIRES";

const DEFAULT_API: &str = "https://api.github.com";

/// GitHub issues an installation token for one hour. A held token is replaced
/// before the next play once less than this is left, so a play starts with at
/// least 30 minutes of it.
const KEEP_WHILE_LEFT: Duration = Duration::from_secs(30 * 60);

/// The App as the controller's environment declares it.
pub(crate) struct App {
    id: String,
    installation: String,
    key: ring::signature::RsaKeyPair,
    api: String,
}

/// What the environment says about the App: nothing, all of it, or a part
/// (a refusal naming what is missing).
pub(crate) fn from_env(get: &dyn Fn(&str) -> Option<String>) -> Option<Result<App, String>> {
    // A reference (op://, bao://, bw://) is where a value is kept, not the value:
    // it is resolved through the secret store, never parsed here.
    let val = |k: &str| get(k).filter(|v| !v.trim().is_empty() && !is_reference(v));
    let (id, inst, key) = (val(APP_ID), val(INSTALLATION_ID), val(APP_KEY));
    if id.is_none() && inst.is_none() && key.is_none() {
        return None;
    }
    let missing: Vec<&str> = [(APP_ID, &id), (INSTALLATION_ID, &inst), (APP_KEY, &key)]
        .iter()
        .filter(|(_, v)| v.is_none())
        .map(|(k, _)| *k)
        .collect();
    if !missing.is_empty() {
        return Some(Err(format!(
            "GB-685: the registry App is configured in part: {} not set",
            missing.join(", ")
        )));
    }
    let (id, inst, key) = (id?, inst?, key?);
    for (name, v) in [(APP_ID, &id), (INSTALLATION_ID, &inst)] {
        if !v.trim().chars().all(|c| c.is_ascii_digit()) {
            return Some(Err(format!("GB-685: {name} is not a number")));
        }
    }
    let api = val(API_URL)
        .map(|a| a.trim().trim_end_matches('/').to_string())
        .unwrap_or_else(|| DEFAULT_API.to_string());
    // The JWT and the token cross this connection: TLS, or this machine's own
    // loopback (a stand-in API in a test).
    let loopback = ["http://127.0.0.1:", "http://localhost:", "http://[::1]:"]
        .iter()
        .any(|p| api.starts_with(p));
    if !api.starts_with("https://") && !loopback {
        return Some(Err(format!(
            "GB-685: {API_URL} is {api}: the App's JWT and the token it mints cross it, so it must be https://"
        )));
    }
    Some(parse_key(&key).map(|key| App {
        id: id.trim().to_string(),
        installation: inst.trim().to_string(),
        key,
        api,
    }))
}

/// A PEM RSA key as GitHub hands it out (PKCS#1), or as PKCS#8.
fn parse_key(pem: &str) -> Result<ring::signature::RsaKeyPair, String> {
    let b64: String = pem
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with("-----"))
        .collect();
    let der = base64::engine::general_purpose::STANDARD
        .decode(b64)
        .map_err(|_| format!("GB-685: {APP_KEY} is not a PEM key"))?;
    ring::signature::RsaKeyPair::from_der(&der)
        .or_else(|_| ring::signature::RsaKeyPair::from_pkcs8(&der))
        .map_err(|_| format!("GB-685: {APP_KEY} is not an RSA private key ring can sign with"))
}

fn b64url(b: &[u8]) -> String {
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(b)
}

/// The App's JWT: issued a minute in the past for clock skew, valid nine
/// minutes (GitHub refuses more than ten).
pub(crate) fn jwt(app: &App, now: u64) -> Result<String, String> {
    let header = b64url(br#"{"alg":"RS256","typ":"JWT"}"#);
    let claims = serde_json::json!({
        "iat": now.saturating_sub(60),
        "exp": now + 540,
        "iss": app.id,
    });
    let input = format!("{header}.{}", b64url(claims.to_string().as_bytes()));
    let mut sig = vec![0u8; app.key.public().modulus_len()];
    app.key
        .sign(
            &ring::signature::RSA_PKCS1_SHA256,
            &ring::rand::SystemRandom::new(),
            input.as_bytes(),
            &mut sig,
        )
        .map_err(|_| "GB-685: could not sign the App's JWT".to_string())?;
    Ok(format!("{input}.{}", b64url(&sig)))
}

/// An installation token and when it expires (seconds since the epoch).
#[derive(Clone)]
pub(crate) struct Minted {
    pub(crate) token: String,
    pub(crate) expires: u64,
}

/// The expiry only: the token is never formatted.
impl std::fmt::Debug for Minted {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Minted")
            .field("token", &"<withheld>")
            .field("expires", &self.expires)
            .finish()
    }
}

/// One installation token, read-only on packages.
pub(crate) fn mint(app: &App, now: u64) -> Result<Minted, String> {
    let url = format!(
        "{}/app/installations/{}/access_tokens",
        app.api, app.installation
    );
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(15))
        .timeout_read(Duration::from_secs(30))
        .build();
    let resp = agent
        .post(&url)
        .set("Authorization", &format!("Bearer {}", jwt(app, now)?))
        .set("Accept", "application/vnd.github+json")
        .set("X-GitHub-Api-Version", "2022-11-28")
        .set("Content-Type", "application/json")
        .send_string(r#"{"permissions":{"packages":"read"}}"#);
    let json = |r: ureq::Response| -> Option<serde_json::Value> {
        serde_json::from_str(&r.into_string().ok()?).ok()
    };
    let body: serde_json::Value = match resp {
        Ok(r) => json(r).ok_or_else(|| format!("GB-685: {url} answered with no JSON body"))?,
        Err(ureq::Error::Status(code, r)) => {
            let msg = json(r)
                .and_then(|v| v.get("message").and_then(|m| m.as_str()).map(String::from))
                .unwrap_or_default();
            return Err(format!("GB-685: {url} answered {code} {msg}")
                .trim_end()
                .to_string());
        }
        Err(e) => return Err(format!("GB-685: {url}: {e}")),
    };
    let token = body
        .get("token")
        .and_then(|t| t.as_str())
        .filter(|t| !t.is_empty())
        .map(String::from)
        .ok_or_else(|| format!("GB-685: {url} answered with no token"))?;
    let expires = body
        .get("expires_at")
        .and_then(|t| t.as_str())
        .and_then(|t| chrono::DateTime::parse_from_rfc3339(t).ok())
        .and_then(|t| u64::try_from(t.timestamp()).ok())
        .ok_or_else(|| format!("GB-685: {url} answered with no expires_at time"))?;
    Ok(Minted { token, expires })
}

struct Held {
    minted: Minted,
}

static HELD: Mutex<Option<Held>> = Mutex::new(None);
static REPORTED: Mutex<bool> = Mutex::new(false);

fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Whether `v` is a secret-store reference: op://, bao://, bw://, or the
/// prefix a custom store declares (GOAT_SECRET_REF_PREFIX), as with-secrets reads it.
pub(crate) fn is_reference(v: &str) -> bool {
    let v = v.trim();
    ["op://", "bao://", "bw://"]
        .iter()
        .any(|p| v.starts_with(p))
        || std::env::var("GOAT_SECRET_REF_PREFIX").is_ok_and(|p| !p.is_empty() && v.starts_with(&p))
}

/// The App's variables, wherever the operator keeps them: values in
/// goatbuilder's own environment (a run under ops/scripts/with-secrets, or
/// exported), else the secret store, which `store` reads (it answers `None`
/// when the store declares no App). The store is not asked when the
/// environment holds the whole App as values.
pub(crate) fn resolve_app(
    get: &dyn Fn(&str) -> Option<String>,
    store: &dyn Fn() -> Option<HashMap<String, String>>,
) -> Option<Result<App, String>> {
    let here = from_env(get);
    if matches!(here, Some(Ok(_))) {
        return here;
    }
    match store() {
        Some(held) => from_env(&|k| held.get(k).cloned()).or(here),
        None => here,
    }
}

/// Whether the App is declared as references: in goatbuilder's environment, or
/// in the checkout's reference files that ops/scripts/with-secrets loads
/// (GOAT_REFS_DIR, default .envrc.local.d, *.refs; GOAT_SECRETS_LOAD_REFS=0
/// turns that off). Only names are read here, never a value.
pub(crate) fn declared_as_references(repo: &Path, get: &dyn Fn(&str) -> Option<String>) -> bool {
    if NAMES[..3]
        .iter()
        .any(|n| get(n).is_some_and(|v| is_reference(&v)))
    {
        return true;
    }
    if get("GOAT_SECRETS_LOAD_REFS").as_deref() == Some("0") {
        return false;
    }
    let dir = get("GOAT_REFS_DIR")
        .filter(|d| !d.is_empty())
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| repo.join(".envrc.local.d"));
    let Ok(entries) = std::fs::read_dir(&dir) else {
        return false;
    };
    entries
        .flatten()
        .filter(|e| e.path().extension().is_some_and(|x| x == "refs"))
        .filter_map(|e| std::fs::read_to_string(e.path()).ok())
        .any(|text| {
            text.lines().any(|l| {
                let l = l.trim_start().trim_start_matches("export ");
                l.split_once('=').is_some_and(|(n, v)| {
                    NAMES[..3].contains(&n)
                        && is_reference(v.trim().trim_matches(|c| c == '"' || c == '\''))
                })
            })
        })
}

/// The App's variable names, in the order [`store_read_cmd`] prints them.
const NAMES: [&str; 4] = [APP_ID, INSTALLATION_ID, APP_KEY, API_URL];

/// The command that reads the App's variables from the declared store:
/// ops/scripts/with-secrets resolves the checkout's references for one `sh`,
/// which prints the four values NUL-separated to this process over a pipe. No
/// value is in an argument, a file or the output.
pub(crate) fn store_read_cmd(repo: &Path) -> Cmd {
    let script = NAMES
        .iter()
        .map(|n| format!("\"${{{n}:-}}\""))
        .collect::<Vec<_>>()
        .join(" ");
    let mut c = Cmd::new(repo.join("ops/scripts/with-secrets"));
    c.args(["sh", "-c", &format!("printf '%s\\0' {script}")])
        .current_dir(repo)
        // `op run` conceals resolved values in a command's output; these are
        // read over the pipe, so they are asked for as they are.
        .env("GOAT_SECRETS_NO_MASKING", "1");
    c
}

/// The NUL-separated values [`store_read_cmd`] prints, by name; an empty one is
/// left out.
pub(crate) fn parse_store_read(out: &[u8]) -> HashMap<String, String> {
    NAMES
        .iter()
        .zip(out.split(|b| *b == 0))
        .filter_map(|(n, v)| {
            let v = String::from_utf8_lossy(v).to_string();
            (!v.is_empty()).then(|| (n.to_string(), v))
        })
        .collect()
}

static STORE: Mutex<Option<Option<HashMap<String, String>>>> = Mutex::new(None);

/// The App's variables from the declared store, read once per run: `None` when
/// the store declares none of them (nothing is resolved then) or the read failed
/// (said once, as GB-685).
fn from_store(repo: &Path) -> Option<HashMap<String, String>> {
    let mut held = STORE.lock().unwrap_or_else(|p| p.into_inner());
    if let Some(done) = held.as_ref() {
        return done.clone();
    }
    let names: Vec<String> = NAMES[..3].iter().map(|n| n.to_string()).collect();
    let declared = declared_as_references(repo, &|k| std::env::var(k).ok())
        || !crate::secrets::available(repo, &names).is_empty();
    let got = if !declared {
        None
    } else {
        match store_read_cmd(repo)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .output()
        {
            Ok(o) if o.status.success() => {
                let vals = parse_store_read(&o.stdout);
                for v in vals.values() {
                    crate::redact::known(v);
                }
                Some(vals)
            }
            Ok(o) => {
                let why = String::from_utf8_lossy(&o.stderr);
                report_once(&format!(
                    "GB-685: the secret store declares the registry App, and ops/scripts/with-secrets could not read it ({})",
                    why.trim().lines().last().unwrap_or("no message")
                ));
                None
            }
            Err(e) => {
                report_once(&format!(
                    "GB-685: could not start ops/scripts/with-secrets to read the registry App: {e}"
                ));
                None
            }
        }
    };
    *held = Some(got.clone());
    got
}

/// The token for the next play: the held one while it has 30 minutes left,
/// else a new one. `None` with no App configured. A failure is reported once
/// per run on stderr and leaves the play without a minted token; the host's
/// read check then stops the deploy before it changes anything (GB-683).
pub(crate) fn for_play(repo: &Path) -> Option<Minted> {
    let app = match resolve_app(&|k| std::env::var(k).ok(), &|| from_store(repo))? {
        Ok(app) => app,
        Err(why) => {
            report_once(&why);
            return None;
        }
    };
    let mut held = HELD.lock().unwrap_or_else(|p| p.into_inner());
    if let Some(h) = held.as_ref() {
        if h.minted.expires > now_secs() + KEEP_WHILE_LEFT.as_secs() {
            return Some(h.minted.clone());
        }
    }
    match mint(&app, now_secs()) {
        Ok(minted) => {
            crate::redact::known(&minted.token);
            *held = Some(Held {
                minted: minted.clone(),
            });
            Some(minted)
        }
        Err(why) => {
            report_once(&why);
            None
        }
    }
}

fn report_once(why: &str) {
    let mut done = REPORTED.lock().unwrap_or_else(|p| p.into_inner());
    if !*done {
        eprintln!("{why}. The play runs without a minted registry token; a host that must pull a private image stops at its read check (GB-683).");
        *done = true;
    }
}

/// The probes a real run starts before its first play when goatbuilder's own
/// environment holds no App: the secret store's presence probe, and the read
/// through ops/scripts/with-secrets when the store declares the App. A dry run
/// prints them where the real run starts them, before its first play (C11).
/// Nothing is run here.
pub(crate) fn dry_run_probes(repo: &Path) -> Vec<String> {
    if matches!(from_env(&|k| std::env::var(k).ok()), Some(Ok(_))) {
        return Vec::new();
    }
    let names: Vec<String> = NAMES[..3].iter().map(|n| n.to_string()).collect();
    vec![
        crate::secrets::available_cmd(repo, &names).line(),
        store_read_cmd(repo).line(),
    ]
}

/// Hand a play's command the token, when an App is configured. Called where the
/// play is started, never where its command is built to be printed: a dry run
/// mints nothing.
pub(crate) fn apply(repo: &Path, c: &mut Cmd) {
    if let Some(m) = for_play(repo) {
        c.env(TOKEN_ENV, m.token);
        c.env(EXPIRES_ENV, m.expires.to_string());
    }
}

/// The doctor's row for the registry App. `stored` is whether the operator's
/// secret store declares the App's three variables (resolved per command, so
/// absent from this process); `pat` whether GHCR_READ_TOKEN is supplied.
pub(crate) fn doctor_row(
    get: &dyn Fn(&str) -> Option<String>,
    stored: bool,
    pat: bool,
) -> crate::Check {
    const NAME: &str = "secret:registry-app";
    let configure = format!(
        "set {APP_ID}, {INSTALLATION_ID} and {APP_KEY} in the secret store (docs/design/ghcr-private-pull.md)"
    );
    match from_env(get) {
        Some(Err(why)) => crate::shared::refused(NAME, why, &configure),
        Some(Ok(app)) => crate::shared::ok(
            NAME,
            format!(
                "configured (App {}, installation {}): each play's hosts pull with a packages:read token minted for it, valid one hour",
                app.id, app.installation
            ),
        ),
        None if stored => crate::shared::ok(
            NAME,
            "declared in the secret store: goatbuilder reads it from the store once a run and mints each play's packages:read token, valid one hour".to_string(),
        ),
        None if pat => crate::shared::check(
            NAME,
            true,
            "deprecated: GHCR_READ_TOKEN is a long-lived token; it is accepted for this release only, and the registry App replaces it".to_string(),
            Some(configure),
        ),
        None => crate::shared::ok(
            NAME,
            "not configured: hosts pull public images only; a private image needs the registry App".to_string(),
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;
    use std::io::{BufRead, BufReader, Read, Write};
    use std::net::TcpListener;
    use std::process::Command;

    /// A throwaway RSA key as PEM, and its public half. `pkcs1` gives GitHub's
    /// format (an RSA private key); otherwise PKCS#8. Made with commands OpenSSL
    /// and LibreSSL both have: PKCS#8 first, then its inner RSA key cut out with
    /// asn1parse (for a 2048-bit key the inner key's OCTET STRING is at offset 22).
    fn key_as(pkcs1: bool) -> (tempfile::TempDir, String, std::path::PathBuf) {
        let dir = tempfile::tempdir().unwrap();
        let p = |n: &str| dir.path().join(n).to_str().unwrap().to_string();
        let ok = |args: &[&str]| {
            let o = Command::new("openssl").args(args).output().unwrap();
            assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
        };
        ok(&["genrsa", "-out", &p("any.pem"), "2048"]);
        ok(&[
            "pkcs8",
            "-topk8",
            "-nocrypt",
            "-in",
            &p("any.pem"),
            "-out",
            &p("p8.pem"),
        ]);
        ok(&[
            "rsa",
            "-in",
            &p("any.pem"),
            "-pubout",
            "-out",
            &p("app.pub"),
        ]);
        let pem = if pkcs1 {
            ok(&[
                "asn1parse",
                "-in",
                &p("p8.pem"),
                "-strparse",
                "22",
                "-noout",
                "-out",
                &p("p1.der"),
            ]);
            let der = std::fs::read(p("p1.der")).unwrap();
            assert_eq!(der[0], 0x30, "the cut is the inner RSA key's SEQUENCE");
            // The banner is assembled: the repository's credential scan refuses
            // a literal one in a tracked file (tests/build.bats).
            let kind = format!("RSA {} KEY", "PRIVATE");
            let body = base64::engine::general_purpose::STANDARD.encode(der);
            format!("-----BEGIN {kind}-----\n{body}\n-----END {kind}-----\n")
        } else {
            std::fs::read_to_string(p("p8.pem")).unwrap()
        };
        let public = dir.path().join("app.pub");
        (dir, pem, public)
    }

    fn key() -> (tempfile::TempDir, String, std::path::PathBuf) {
        key_as(true)
    }

    #[test]
    fn both_key_formats_sign() {
        for pkcs1 in [true, false] {
            let (_d, pem, _) = key_as(pkcs1);
            assert_eq!(pem.contains("BEGIN RSA"), pkcs1, "{pem:.40}");
            let app = from_env(&env(&[
                (APP_ID, "1"),
                (INSTALLATION_ID, "2"),
                (APP_KEY, &pem),
            ]))
            .unwrap()
            .unwrap();
            assert_eq!(jwt(&app, 1_000).unwrap().split('.').count(), 3);
        }
    }

    fn env(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let m: HashMap<String, String> = pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect();
        move |k| m.get(k).cloned()
    }

    #[test]
    fn nothing_configured_mints_nothing() {
        assert!(from_env(&env(&[])).is_none());
        assert!(resolve_app(&env(&[]), &|| None).is_none());
    }

    #[test]
    fn an_app_only_in_the_secret_store_is_found_there() {
        let (_d, pem, _) = key();
        let store: HashMap<String, String> = [
            (APP_ID, "41"),
            (INSTALLATION_ID, "9"),
            (APP_KEY, pem.as_str()),
        ]
        .iter()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
        let asked = std::cell::Cell::new(0);
        let found = resolve_app(&env(&[]), &|| {
            asked.set(asked.get() + 1);
            Some(store.clone())
        });
        assert!(matches!(found, Some(Ok(ref a)) if a.id == "41" && a.installation == "9"));
        assert_eq!(asked.get(), 1);
        // The environment, when it holds the App, wins and the store is not asked.
        asked.set(0);
        let found = resolve_app(
            &env(&[(APP_ID, "7"), (INSTALLATION_ID, "8"), (APP_KEY, &pem)]),
            &|| {
                asked.set(asked.get() + 1);
                Some(store.clone())
            },
        );
        assert!(matches!(found, Some(Ok(ref a)) if a.id == "7"));
        assert_eq!(
            asked.get(),
            0,
            "the store is not read when the environment answers"
        );
    }

    #[test]
    fn a_reference_is_not_a_value() {
        // References for the whole App: nothing here to parse, so the store is read.
        let refs = env(&[
            (APP_ID, "op://v/app/id"),
            (INSTALLATION_ID, "op://v/app/inst"),
            (APP_KEY, "op://v/app/key"),
        ]);
        assert!(
            from_env(&refs).is_none(),
            "a reference is never parsed as a value"
        );
        let asked = std::cell::Cell::new(false);
        let (_d, pem, _) = key();
        let store: HashMap<String, String> = [
            (APP_ID, "5"),
            (INSTALLATION_ID, "6"),
            (APP_KEY, pem.as_str()),
        ]
        .iter()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
        let got = resolve_app(&refs, &|| {
            asked.set(true);
            Some(store.clone())
        });
        assert!(asked.get());
        assert!(
            matches!(got, Some(Ok(ref a)) if a.id == "5"),
            "resolved from the store"
        );
        for r in ["bao://goat/app/id", "bw://item/field"] {
            assert!(is_reference(r), "{r}");
        }
        assert!(!is_reference("12345"));
    }

    #[test]
    fn reference_files_declare_the_app_by_name_only() {
        let repo = tempfile::tempdir().unwrap();
        let d = repo.path().join(".envrc.local.d");
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("other.refs"), "SOMETHING_ELSE=op://v/x/y\n").unwrap();
        assert!(!declared_as_references(repo.path(), &env(&[])));
        std::fs::write(
            d.join("registry.refs"),
            format!("export {APP_KEY}='op://v/app/key'\n"),
        )
        .unwrap();
        assert!(declared_as_references(repo.path(), &env(&[])));
        assert!(!declared_as_references(
            repo.path(),
            &env(&[("GOAT_SECRETS_LOAD_REFS", "0")])
        ));
        let other = tempfile::tempdir().unwrap();
        let dir = other.path().to_str().unwrap().to_string();
        assert!(
            !declared_as_references(repo.path(), &env(&[("GOAT_REFS_DIR", dir.as_str())])),
            "GOAT_REFS_DIR replaces the default"
        );
        assert!(
            declared_as_references(
                Path::new("/nonexistent"),
                &env(&[(APP_ID, "op://v/app/id")])
            ),
            "a reference in the environment"
        );
    }

    /// Through the real ops/scripts/with-secrets, with a stand-in `op` that, as
    /// the real one does, conceals resolved values in the command's output unless
    /// given --no-masking. The references come from a reference file.
    #[test]
    fn the_store_read_through_with_secrets_returns_values_unmasked() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let t = tempfile::tempdir().unwrap();
        let (bin, refs) = (t.path().join("bin"), t.path().join("refs"));
        std::fs::create_dir_all(&bin).unwrap();
        std::fs::create_dir_all(&refs).unwrap();
        std::fs::write(
            refs.join("registry.refs"),
            format!("{APP_ID}=op://vault/app/41\n{INSTALLATION_ID}=op://vault/app/9\nexport {APP_KEY}='op://vault/app/the-key'\n"),
        )
        .unwrap();
        let op = bin.join("op");
        std::fs::write(
            &op,
            "#!/usr/bin/env python3\n\
             import os, subprocess, sys\n\
             a = sys.argv[1:]\n\
             assert a[0] == 'run' and '--' in a, a\n\
             opts, cmd = a[1:a.index('--')], a[a.index('--') + 1:]\n\
             env = {k: (v.rsplit('/', 1)[1] if v.startswith('op://') else v) for k, v in os.environ.items()}\n\
             out = subprocess.run(cmd, env=env, stdout=subprocess.PIPE).stdout\n\
             if '--no-masking' not in opts:\n\
             \x20   for k, v in env.items():\n\
             \x20       if os.environ.get(k, '').startswith('op://'):\n\
             \x20           out = out.replace(v.encode(), b'<concealed by 1Password>')\n\
             sys.stdout.buffer.write(out)\n",
        )
        .unwrap();
        std::fs::set_permissions(&op, std::os::unix::fs::PermissionsExt::from_mode(0o755)).unwrap();
        let path = format!("{}:/usr/local/bin:/usr/bin:/bin", bin.display());
        let run = |c: &Cmd| {
            let mut p = Command::new(c.get_program());
            p.args(c.get_args()).current_dir(&repo).env_clear();
            for (k, v) in c.get_envs() {
                if let Some(v) = v {
                    p.env(k, v);
                }
            }
            p.env("PATH", &path)
                .env("HOME", t.path())
                .env("GOAT_SECRET_STORE", "1password")
                .env("OP_ACCOUNT", "stand-in")
                .env("GOAT_SECRETS_SESSION", "0")
                .env("GOAT_REFS_DIR", &refs)
                .output()
                .unwrap()
        };
        let o = run(&store_read_cmd(&repo));
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
        let got = parse_store_read(&o.stdout);
        assert_eq!(got.get(APP_ID).map(String::as_str), Some("41"));
        assert_eq!(got.get(INSTALLATION_ID).map(String::as_str), Some("9"));
        assert_eq!(got.get(APP_KEY).map(String::as_str), Some("the-key"));
        // The control: the same read without the switch comes back concealed.
        let mut masked = store_read_cmd(&repo);
        masked.env("GOAT_SECRETS_NO_MASKING", "0");
        let o = run(&masked);
        assert_eq!(
            parse_store_read(&o.stdout).get(APP_ID).map(String::as_str),
            Some("<concealed by 1Password>"),
            "the stand-in conceals as op run does, so the unmasked answer above is the switch's doing"
        );
    }

    #[test]
    fn the_store_read_carries_no_value_and_its_answer_parses_by_name() {
        let c = store_read_cmd(Path::new("/r"));
        let line = format!("{c:?}");
        assert!(line.contains("/r/ops/scripts/with-secrets"), "{line}");
        for n in NAMES {
            assert!(line.contains(&format!("${{{n}:-}}")), "{n}: {line}");
        }
        // Run the same sh line against a stand-in environment.
        let argv: Vec<String> = c
            .get_args()
            .map(|a| a.to_string_lossy().into_owned())
            .collect();
        let o = Command::new(&argv[0])
            .args(&argv[1..])
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .env(APP_ID, "12")
            .env(INSTALLATION_ID, "34")
            .env(APP_KEY, "line one\nline two")
            .output()
            .unwrap();
        assert!(o.status.success());
        let got = parse_store_read(&o.stdout);
        assert_eq!(got.get(APP_ID).map(String::as_str), Some("12"));
        assert_eq!(got.get(INSTALLATION_ID).map(String::as_str), Some("34"));
        assert_eq!(
            got.get(APP_KEY).map(String::as_str),
            Some("line one\nline two"),
            "a PEM's newlines survive"
        );
        assert!(!got.contains_key(API_URL), "an unset value is left out");
    }

    #[test]
    fn a_part_configured_is_refused_by_name() {
        let Some(Err(why)) = from_env(&env(&[(APP_ID, "12")])) else {
            panic!("a partial App must be refused")
        };
        assert!(why.starts_with("GB-685: "), "{why}");
        assert!(
            why.contains(INSTALLATION_ID) && why.contains(APP_KEY),
            "{why}"
        );
        assert!(!why.contains(&format!("{APP_ID},")), "{why}");
        let Some(Err(why)) = from_env(&env(&[
            (APP_ID, "x"),
            (INSTALLATION_ID, "3"),
            (APP_KEY, "k"),
        ])) else {
            panic!("a non-numeric id must be refused")
        };
        assert!(why.contains(APP_ID), "{why}");
        let Some(Err(why)) = from_env(&env(&[
            (APP_ID, "1"),
            (INSTALLATION_ID, "3"),
            (APP_KEY, "not a key"),
        ])) else {
            panic!("a key that is not PEM must be refused")
        };
        assert!(why.contains(APP_KEY), "{why}");
        let (_d, pem, _) = key();
        for api in [
            "http://api.example.org",
            "ftp://api.example.org",
            "http://127.0.0.2.example.org:80",
        ] {
            let Some(Err(why)) = from_env(&env(&[
                (APP_ID, "1"),
                (INSTALLATION_ID, "3"),
                (APP_KEY, &pem),
                (API_URL, api),
            ])) else {
                panic!("{api}: an API without TLS must be refused")
            };
            assert!(why.contains("must be https://"), "{why}");
        }
        for api in ["https://ghe.example.org/api/v3", "http://127.0.0.1:8080"] {
            assert!(
                matches!(
                    from_env(&env(&[
                        (APP_ID, "1"),
                        (INSTALLATION_ID, "3"),
                        (APP_KEY, &pem),
                        (API_URL, api)
                    ])),
                    Some(Ok(_))
                ),
                "{api}"
            );
        }
        let m = Minted {
            token: "ghs_never_shown".into(),
            expires: 7,
        };
        assert!(!format!("{m:?}").contains("ghs_never_shown"));
    }

    #[test]
    fn the_jwt_is_rs256_names_the_app_and_verifies_under_its_public_key() {
        let (dir, pem, public) = key();
        let app = from_env(&env(&[
            (APP_ID, "4242"),
            (INSTALLATION_ID, "7"),
            (APP_KEY, &pem),
        ]))
        .unwrap()
        .unwrap();
        let t = jwt(&app, 1_000_000).unwrap();
        let parts: Vec<&str> = t.split('.').collect();
        assert_eq!(parts.len(), 3);
        let dec = |s: &str| {
            base64::engine::general_purpose::URL_SAFE_NO_PAD
                .decode(s)
                .unwrap()
        };
        let header: serde_json::Value = serde_json::from_slice(&dec(parts[0])).unwrap();
        assert_eq!(header["alg"], "RS256");
        let claims: serde_json::Value = serde_json::from_slice(&dec(parts[1])).unwrap();
        assert_eq!(claims["iss"], "4242");
        assert_eq!(claims["iat"], 999_940);
        assert_eq!(
            claims["exp"], 1_000_540,
            "GitHub refuses a JWT valid over ten minutes"
        );
        // Checked by openssl, not by the code that signed it.
        let msg = dir.path().join("msg");
        let sig = dir.path().join("sig");
        std::fs::write(&msg, format!("{}.{}", parts[0], parts[1])).unwrap();
        std::fs::write(&sig, dec(parts[2])).unwrap();
        let o = Command::new("openssl")
            .args(["dgst", "-sha256", "-verify"])
            .arg(&public)
            .arg("-signature")
            .arg(&sig)
            .arg(&msg)
            .output()
            .unwrap();
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stdout));
    }

    /// A stand-in GitHub API answering one request; returns what it was asked.
    fn stand_in(status: &str, body: &'static str) -> (String, std::thread::JoinHandle<String>) {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = format!("http://{}", l.local_addr().unwrap());
        let status = status.to_string();
        let h = std::thread::spawn(move || {
            let (s, _) = l.accept().unwrap();
            let mut r = BufReader::new(s.try_clone().unwrap());
            let mut head = String::new();
            let mut len = 0usize;
            loop {
                let mut line = String::new();
                r.read_line(&mut line).unwrap();
                if let Some(v) = line.to_ascii_lowercase().strip_prefix("content-length:") {
                    len = v.trim().parse().unwrap();
                }
                if line == "\r\n" {
                    break;
                }
                head.push_str(&line);
            }
            let mut b = vec![0; len];
            r.read_exact(&mut b).unwrap();
            let mut s = s;
            write!(
                s,
                "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            )
            .unwrap();
            format!("{head}\n{}", String::from_utf8(b).unwrap())
        });
        (addr, h)
    }

    #[test]
    fn mint_asks_the_installation_for_packages_read_only() {
        let (_d, pem, _) = key();
        let (api, asked) = stand_in(
            "201 Created",
            r#"{"token":"ghs_standin","expires_at":"2026-12-16T15:00:00Z"}"#,
        );
        let app = from_env(&env(&[
            (APP_ID, "4242"),
            (INSTALLATION_ID, "77"),
            (APP_KEY, &pem),
            (API_URL, &format!("{api}/")),
        ]))
        .unwrap()
        .unwrap();
        let m = mint(&app, now_secs()).unwrap();
        assert_eq!(m.token, "ghs_standin");
        assert_eq!(
            m.expires, 1_797_433_200,
            "GitHub's expires_at, as seconds since the epoch"
        );
        let asked = asked.join().unwrap();
        assert!(
            asked.starts_with("POST /app/installations/77/access_tokens "),
            "{asked}"
        );
        assert!(
            asked
                .to_ascii_lowercase()
                .contains("authorization: bearer ey"),
            "{asked}"
        );
        let body: serde_json::Value =
            serde_json::from_str(asked.rsplit('\n').next().unwrap()).unwrap();
        assert_eq!(
            body,
            serde_json::json!({"permissions": {"packages": "read"}})
        );
    }

    #[test]
    fn a_refusal_is_gb685_with_githubs_message() {
        let (_d, pem, _) = key();
        let (api, _asked) = stand_in(
            "401 Unauthorized",
            r#"{"message":"A JSON web token could not be decoded"}"#,
        );
        let app = from_env(&env(&[
            (APP_ID, "1"),
            (INSTALLATION_ID, "2"),
            (APP_KEY, &pem),
            (API_URL, &api),
        ]))
        .unwrap()
        .unwrap();
        let why = mint(&app, now_secs()).unwrap_err();
        assert!(why.starts_with("GB-685: "), "{why}");
        assert!(
            why.contains("401 A JSON web token could not be decoded"),
            "{why}"
        );
    }

    #[test]
    fn an_answer_without_a_token_is_refused() {
        let (_d, pem, _) = key();
        let (api, _asked) = stand_in("201 Created", r#"{"expires_at":"2026-12-16T15:00:00Z"}"#);
        let app = from_env(&env(&[
            (APP_ID, "1"),
            (INSTALLATION_ID, "2"),
            (APP_KEY, &pem),
            (API_URL, &api),
        ]))
        .unwrap()
        .unwrap();
        assert!(mint(&app, now_secs()).is_err_and(|e| e.contains("no token")));
        let (api, _asked) = stand_in("201 Created", r#"{"token":"ghs_x"}"#);
        let app = from_env(&env(&[
            (APP_ID, "1"),
            (INSTALLATION_ID, "2"),
            (APP_KEY, &pem),
            (API_URL, &api),
        ]))
        .unwrap()
        .unwrap();
        assert!(
            mint(&app, now_secs()).is_err_and(|e| e.contains("no expires_at")),
            "a token with no expiry would be served past it"
        );
    }
    #[test]
    fn the_doctor_row_says_which_credential_the_hosts_pull_with() {
        let none = doctor_row(&env(&[]), false, false);
        assert!(
            none.ok && none.fix.is_none() && none.detail.starts_with("not configured"),
            "{none:?}"
        );
        let pat = doctor_row(&env(&[]), false, true);
        assert!(
            pat.ok && pat.detail.starts_with("deprecated: GHCR_READ_TOKEN"),
            "{pat:?}"
        );
        assert!(pat.fix.as_deref().unwrap().contains(APP_KEY), "{pat:?}");
        let stored = doctor_row(&env(&[]), true, true);
        assert!(
            stored.ok && stored.fix.is_none() && stored.detail.starts_with("declared"),
            "{stored:?}"
        );
        let part = doctor_row(&env(&[(APP_ID, "1")]), false, false);
        assert!(!part.ok && part.detail.starts_with("GB-685: "), "{part:?}");
        let (_d, pem, _) = key();
        let full = doctor_row(
            &env(&[(APP_ID, "41"), (INSTALLATION_ID, "9"), (APP_KEY, &pem)]),
            false,
            true,
        );
        assert!(
            full.ok && full.detail.contains("App 41, installation 9"),
            "{full:?}"
        );
        assert!(!full.detail.contains("BEGIN"), "the key is never shown");
    }
}
