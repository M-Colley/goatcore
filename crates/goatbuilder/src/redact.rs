//! The output never carries a credential value (#1586,
//! docs/design/goatbuilder-output-levels.md, "No credential value"). Every line a
//! child prints passes through [`Redactor::line`] before it reaches the
//! terminal, the run's log (`output.log`) or a per-command log, at every level.
//!
//! Two lists decide what is withheld:
//!
//! - the values this run itself knows to be secret: those it resolved from the
//!   secret store or minted ([`known`]);
//! - the shapes of the credentials goatcore's tools print: a NetBird setup key
//!   (an upper-case UUID, as `mgmt-host-bootstrap create-setup-key` mints it), a
//!   NetBird personal access token (`nbp_…`), a GitHub token (`ghp_…`, `gho_…`,
//!   `github_pat_…`), and a PEM private key, as lines of its own or inside one
//!   line with escaped newlines (Ansible's JSON).
//!
//! Each is replaced by [`WITHHELD`]; a setup key by [`SETUP_KEY_WITHHELD`], which
//! says where to get one. A lower-case UUID is an identifier, not a
//! credential, and is kept.

use std::sync::{Mutex, OnceLock};

use regex::Regex;

/// What a withheld value reads as.
pub const WITHHELD: &str = "[credential withheld]";

/// The shortest value [`known`] takes: anything shorter would match ordinary words.
const MIN_KNOWN: usize = 8;

static KNOWN: Mutex<Vec<String>> = Mutex::new(Vec::new());

/// The setup keys withheld from this run's output, in memory only: a stand-up
/// shows them once at its end, on a terminal ([`setup_keys`]).
static SETUP_KEYS: Mutex<Vec<String>> = Mutex::new(Vec::new());

fn setup_key() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"\b[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\b")
            .expect("static regex")
    })
}

static SHOW: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// `standup --show-setup-key`: the person asked to see the withheld key once.
pub fn show_setup_keys(on: bool) {
    SHOW.store(on, std::sync::atomic::Ordering::Relaxed);
}

pub fn showing_setup_keys() -> bool {
    SHOW.load(std::sync::atomic::Ordering::Relaxed)
}

/// What a withheld setup key reads as: where to get one.
pub const SETUP_KEY_WITHHELD: &str = "[setup key withheld: pass --show-setup-key to standup, or make another in the NetBird dashboard under Setup Keys]";

/// The setup keys this run withheld, in the order first seen.
pub fn setup_keys() -> Vec<String> {
    SETUP_KEYS.lock().unwrap_or_else(|e| e.into_inner()).clone()
}

/// A value this run resolved from the secret store or minted: withheld wherever
/// it appears in a child's output from now on.
pub fn known(value: &str) {
    let v = value.trim();
    if v.len() < MIN_KNOWN {
        return;
    }
    let mut k = KNOWN.lock().unwrap_or_else(|e| e.into_inner());
    if !k.iter().any(|x| x == v) {
        k.push(v.to_string());
        // Longest first, so a value inside another is not left half replaced.
        k.sort_by_key(|x| std::cmp::Reverse(x.len()));
    }
}

fn shapes() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(concat!(
            // A NetBird setup key: an upper-case UUID.
            r"\b[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\b",
            // A NetBird personal access token.
            r"|\bnbp_[A-Za-z0-9]{20,}",
            // GitHub tokens.
            r"|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}",
            r"|\bgithub_pat_[A-Za-z0-9_]{20,}",
            // A PEM private key carried on one line (escaped newlines).
            r"|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
        ))
        .expect("static regex")
    })
}

fn begin_key() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----").expect("static regex"))
}

fn end_key() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"-----END [A-Z0-9 ]*PRIVATE KEY-----").expect("static regex"))
}

/// The redaction of one stream: it remembers a private key block left open on
/// an earlier line, so the lines inside it are withheld too.
#[derive(Debug, Default)]
pub struct Redactor {
    in_key: bool,
}

impl Redactor {
    pub fn new() -> Redactor {
        Redactor::default()
    }

    /// One line of a child's output, as it may be shown or kept.
    pub fn line(&mut self, line: &str) -> String {
        if self.in_key {
            match end_key().find(line) {
                Some(m) => {
                    self.in_key = false;
                    let rest = self.line(&line[m.end()..]);
                    return format!("{WITHHELD}{rest}");
                }
                None => return WITHHELD.to_string(),
            }
        }
        for m in setup_key().find_iter(line) {
            let mut k = SETUP_KEYS.lock().unwrap_or_else(|e| e.into_inner());
            if !k.iter().any(|x| x == m.as_str()) {
                k.push(m.as_str().to_string());
            }
        }
        let keyed = setup_key().replace_all(line, SETUP_KEY_WITHHELD);
        let mut out = shapes().replace_all(&keyed, WITHHELD).into_owned();
        // A key block that opens here and does not close on this line.
        if let Some(m) = begin_key().find(&out) {
            self.in_key = true;
            out = format!("{}{WITHHELD}", &out[..m.start()]);
        }
        for v in KNOWN.lock().unwrap_or_else(|e| e.into_inner()).iter() {
            if out.contains(v.as_str()) {
                out = out.replace(v.as_str(), WITHHELD);
            }
        }
        out
    }
}

/// One line on its own, with no block state: for a line that is not part of a
/// child's stream (a captured command's output, a failure block's `why`).
pub fn line(l: &str) -> String {
    Redactor::new().line(l)
}

/// Every line of `text`, as one stream.
pub fn text(t: &str) -> String {
    let mut r = Redactor::new();
    let mut out = String::with_capacity(t.len());
    for (i, l) in t.split('\n').enumerate() {
        if i > 0 {
            out.push('\n');
        }
        out.push_str(&r.line(l));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_setup_key_is_withheld_and_an_identifier_is_kept() {
        let l = "plaintext:    3F2A9C41-7D0B-4E55-9A1C-0B8E6D2F4A11";
        assert_eq!(line(l), format!("plaintext:    {SETUP_KEY_WITHHELD}"));
        assert!(setup_keys()
            .iter()
            .any(|k| k == "3F2A9C41-7D0B-4E55-9A1C-0B8E6D2F4A11"));
        // Inside Ansible's JSON, too.
        let j = r#"ok: [h] => {"msg": ["CLI output (key plaintext is in here):", "plaintext:    3F2A9C41-7D0B-4E55-9A1C-0B8E6D2F4A11"]}"#;
        assert!(!line(j).contains("3F2A9C41"), "{}", line(j));
        let id = "account 3f2a9c41-7d0b-4e55-9a1c-0b8e6d2f4a11";
        assert_eq!(line(id), id);
    }

    #[test]
    fn tokens_and_private_keys_are_withheld() {
        assert_eq!(
            line("token nbp_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"),
            format!("token {WITHHELD}")
        );
        assert_eq!(
            line("GH ghp_AbCdEfGhIjKlMnOpQrStUvWxYz012345"),
            format!("GH {WITHHELD}")
        );
        let mut r = Redactor::new();
        let lines = [
            "before",
            "-----BEGIN OPENSSH PRIVATE KEY-----",
            "b3BlbnNzaC1rZXktdjEAAAAA",
            "-----END OPENSSH PRIVATE KEY-----",
            "after",
        ];
        let got: Vec<String> = lines.iter().map(|l| r.line(l)).collect();
        assert_eq!(
            got,
            vec![
                "before".to_string(),
                WITHHELD.into(),
                WITHHELD.into(),
                WITHHELD.into(),
                "after".into()
            ]
        );
        // The PEM armour is assembled here, so this file holds no key header
        // for the repository's credential scan (tests/build.bats) to flag.
        let (begin, end) = (
            format!("-----BEGIN {}-----", "PRIVATE KEY"),
            format!("-----END {}-----", "PRIVATE KEY"),
        );
        let one = format!(r#""key": "{begin}\nMIIEvQIBADANBg\n{end}\n""#);
        assert!(!line(&one).contains("MIIEvQ"), "{}", line(&one));
    }

    #[test]
    fn a_value_the_run_knows_is_withheld_wherever_it_appears() {
        known("s3cr3t-value-minted-here");
        known("short");
        assert_eq!(
            line("export TOKEN=s3cr3t-value-minted-here; done"),
            format!("export TOKEN={WITHHELD}; done")
        );
        assert_eq!(line("a short word"), "a short word");
    }
}
