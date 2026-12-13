// `goat decoy check` — is a name, path or credential one of this goatnet's
// decoys (ADR 1247, docs/design/deception-layer.md "Recognizing our own
// decoys")? The same computation as `ops/decoy/decoy.py check`, so an
// operator needs no checkout: the seed is resolved for this one command into
// GOAT_DECOY_SEED, two keys are derived from it, and every token of the input
// is tested against the keyed tag, the issued-identifier digests and the decoy
// namespaces the declaration names. No list of decoys exists to read; the
// answer is computed.
//
// Honesty: a keyed tag is checked on every run. Issued identifiers and the
// decoy zone and Zenoh prefix live in the goatnet's declaration, so without
// `--declaration` those rules are reported as not checked, and "not a decoy"
// says which rules it rests on.

use crate::errors::GoatError;
use clap::{Args, Subcommand};
use hmac::{Hmac, Mac};
use serde::Serialize;
use sha2::Sha256;
use std::collections::BTreeMap;
use std::path::PathBuf;

pub const SEED_ENV: &str = "GOAT_DECOY_SEED";
pub const SEED_MIN_LEN: usize = 32;
const INFO_RECOGNIZE: &[u8] = b"goat-decoy-recognize-v1";
const INFO_RESPOND: &[u8] = b"goat-decoy-respond-v1";
const TAG_LEN: usize = 8;

#[derive(Subcommand, Debug)]
pub enum DecoyCmd {
    /// Which names in a text are this goatnet's decoys. Reads TEXT, --file,
    /// or standard input; the seed comes from GOAT_DECOY_SEED, resolved from
    /// the goatnet's secret store for this one command.
    Check(CheckArgs),
}

#[derive(Args, Debug)]
pub struct CheckArgs {
    /// Text to check: names, paths, tokens, or a whole note. `-` or nothing
    /// reads standard input.
    #[arg(value_name = "TEXT", num_args = 0..)]
    pub text: Vec<String>,

    /// Check the contents of this file instead.
    #[arg(long, value_name = "PATH")]
    pub file: Option<PathBuf>,

    /// The goatnet's deception declaration (group_vars/<site>_hosts/
    /// deception.yml). Adds the issued-identifier digests and the decoy zone
    /// and Zenoh prefix to the check.
    #[arg(long, value_name = "PATH")]
    pub declaration: Option<PathBuf>,

    /// Machine output: the decoys found and which rules were checked.
    #[arg(long)]
    pub json: bool,
}

pub async fn run(_ctx: &super::Ctx, op: DecoyCmd) -> anyhow::Result<()> {
    match op {
        DecoyCmd::Check(args) => check_cmd(args),
    }
}

fn check_cmd(args: CheckArgs) -> anyhow::Result<()> {
    let seed = seed_from(std::env::var(SEED_ENV).ok())?;
    let decl = match &args.declaration {
        Some(p) => Declaration::load(p)?,
        None => Declaration::default(),
    };
    let text = if let Some(f) = &args.file {
        let bytes =
            std::fs::read(f).map_err(|e| anyhow::anyhow!("cannot read {}: {e}", f.display()))?;
        String::from_utf8_lossy(&bytes).into_owned()
    } else if args.text.is_empty() || args.text == ["-"] {
        let mut s = String::new();
        std::io::Read::read_to_string(&mut std::io::stdin(), &mut s)?;
        s
    } else {
        args.text.join(" ")
    };
    let report = Report::new(&seed, &text, &decl, args.declaration.is_some());
    if args.json {
        println!("{}", serde_json::to_string_pretty(&report)?);
    } else {
        print!("{}", report.render());
    }
    Ok(())
}

/// The seed as GOAT_DECOY_SEED holds it, refused when absent or short.
pub fn seed_from(value: Option<String>) -> Result<Vec<u8>, GoatError> {
    let v = value.unwrap_or_default();
    if v.is_empty() {
        return Err(GoatError::DecoySeedMissing {
            hint: format!(
                "{SEED_ENV} is not set: resolve the goatnet's decoy seed from its secret store \
                 into {SEED_ENV} for this one command; it is never an argument"
            ),
        });
    }
    let chars = v.chars().count();
    if chars < SEED_MIN_LEN {
        return Err(GoatError::DecoySeedMissing {
            hint: format!(
                "{SEED_ENV} is {} characters; a seed is at least {SEED_MIN_LEN}: resolve the \
                 goatnet's decoy seed from its secret store",
                chars
            ),
        });
    }
    Ok(v.into_bytes())
}

// ---- keys, tags, digests (decoy.py: _mac, hkdf, tag, issued_digest) ----------

fn mac(key: &[u8], parts: &[&[u8]]) -> [u8; 32] {
    let mut m = <Hmac<Sha256> as Mac>::new_from_slice(key).expect("HMAC takes any key length");
    for p in parts {
        m.update(p);
    }
    m.finalize().into_bytes().into()
}

/// HKDF-SHA-256 (RFC 5869), no salt, one 32-byte output block.
fn hkdf(seed: &[u8], info: &[u8]) -> [u8; 32] {
    let prk = mac(&[0u8; 32], &[seed]);
    mac(&prk, &[info, &[1u8]])
}

pub struct Keys {
    recognize: [u8; 32],
    respond: [u8; 32],
}

impl Keys {
    pub fn from_seed(seed: &[u8]) -> Self {
        Self {
            recognize: hkdf(seed, INFO_RECOGNIZE),
            respond: hkdf(seed, INFO_RESPOND),
        }
    }
}

/// RFC 4648 base32 of five bytes: eight characters, lower case, no padding.
fn base32_5(b: &[u8]) -> String {
    const ALPHABET: &[u8; 32] = b"abcdefghijklmnopqrstuvwxyz234567";
    let mut n: u64 = 0;
    for &x in &b[..5] {
        n = (n << 8) | u64::from(x);
    }
    (0..TAG_LEN)
        .map(|i| ALPHABET[((n >> (35 - 5 * i)) & 31) as usize] as char)
        .collect()
}

pub fn tag(key: &[u8], body: &str) -> String {
    base32_5(&mac(key, &[b"tag\0", body.as_bytes()]))
}

pub fn issued_digest(key: &[u8], identifier: &str) -> String {
    mac(key, &[b"issued\0", identifier.as_bytes()])[..8]
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// `<body>-<tag>` or `<body>_<tag>`, where body starts with a letter or digit.
fn split_tagged(name: &str) -> Option<(&str, &str)> {
    if !name.is_ascii() || name.len() < TAG_LEN + 2 {
        return None;
    }
    let (head, t) = name.split_at(name.len() - TAG_LEN);
    let body = head.strip_suffix(['-', '_'])?;
    let first = body.chars().next()?;
    let body_ok = first.is_ascii_alphanumeric()
        && body
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_');
    let tag_ok = t
        .chars()
        .all(|c| c.is_ascii_lowercase() || ('2'..='7').contains(&c));
    (body_ok && tag_ok).then_some((body, t))
}

fn ct_eq(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0u8, |acc, (x, y)| acc | (x ^ y))
            == 0
}

pub fn is_tagged(keys: &Keys, name: &str) -> bool {
    split_tagged(name).is_some_and(|(body, t)| {
        ct_eq(&tag(&keys.recognize, body), t) | ct_eq(&tag(&keys.respond, body), t)
    })
}

// A mark is the same 40-bit tag written in more than one shape, as the decoy
// role draws names: 8 base32 or 10 hex characters, after one of `-_.!@#` or
// no separator (`decoy.py` `is_marked`).
const MARK_SEPARATORS: &str = "-_.!@#";
const HEX_MARK_LEN: usize = 10;

fn mark_value(key: &[u8], body: &str, hex: bool) -> String {
    let d = mac(key, &[b"tag\0", body.as_bytes()]);
    if hex {
        d[..5].iter().map(|b| format!("{b:02x}")).collect()
    } else {
        base32_5(&d)
    }
}

pub fn is_marked(keys: &Keys, token: &str) -> bool {
    if !token.is_ascii() {
        return false;
    }
    for (n, hex) in [(TAG_LEN, false), (HEX_MARK_LEN, true)] {
        if token.len() <= n + 1 {
            continue;
        }
        let (body, val) = token.split_at(token.len() - n);
        let bare = body.strip_suffix(|c| MARK_SEPARATORS.contains(c));
        for b in std::iter::once(body).chain(bare) {
            if !b.is_empty()
                && (ct_eq(&mark_value(&keys.recognize, b, hex), val)
                    | ct_eq(&mark_value(&keys.respond, b, hex), val))
            {
                return true;
            }
        }
    }
    false
}

// ---- the declaration ----------------------------------------------------------

#[derive(Default, Debug)]
pub struct Declaration {
    pub issued: Vec<String>,
    pub zone: Option<String>,
    pub zenoh_prefix: Option<String>,
}

impl Declaration {
    pub fn load(path: &std::path::Path) -> anyhow::Result<Self> {
        let text = std::fs::read_to_string(path)
            .map_err(|e| anyhow::anyhow!("cannot read the declaration {}: {e}", path.display()))?;
        Self::parse(&text, &path.display().to_string())
    }

    pub fn parse(text: &str, shown: &str) -> anyhow::Result<Self> {
        let doc: serde_yaml::Value = serde_yaml::from_str(text)
            .map_err(|e| anyhow::anyhow!("the declaration {shown} is not YAML: {e}"))?;
        let get = |k: &str| doc.get(k).filter(|v| !v.is_null());
        let scalar = |v: &serde_yaml::Value| match v {
            serde_yaml::Value::String(s) => s.clone(),
            other => serde_yaml::to_string(other)
                .unwrap_or_default()
                .trim()
                .to_string(),
        };
        if let Some(z) = get("deception_service_zone") {
            if scalar(z).contains("{{") {
                anyhow::bail!(
                    "`deception_service_zone` in {shown} is a template; write the literal value"
                );
            }
        }
        let issued = match get("deception_issued") {
            Some(serde_yaml::Value::Sequence(s)) => {
                s.iter().map(|v| scalar(v).to_lowercase()).collect()
            }
            Some(_) => anyhow::bail!("`deception_issued` in {shown} is not a list"),
            None => Vec::new(),
        };
        let nonempty = |k: &str| get(k).map(scalar).filter(|s| !s.is_empty());
        Ok(Self {
            issued,
            zone: nonempty("deception_zone"),
            zenoh_prefix: nonempty("deception_zenoh_prefix")
                .map(|p| p.trim_matches('/').to_string())
                .filter(|p| !p.is_empty()),
        })
    }
}

// ---- check (decoy.py: check) ------------------------------------------------------

pub const RULE_TAG: &str = "carries a valid keyed tag";
pub const RULE_ISSUED: &str = "an issued decoy identifier";
pub const RULE_ZONE: &str = "under the decoy zone";
pub const RULE_ZENOH: &str = "under the decoy Zenoh prefix";

fn runs(text: &str, keep: impl Fn(char) -> bool) -> impl Iterator<Item = &str> {
    text.split(move |c: char| !keep(c))
        .filter(|s| !s.is_empty())
}

/// Every decoy in `text`, name → the rule that recognized it, sorted by name.
pub fn check(keys: &Keys, text: &str, decl: &Declaration) -> BTreeMap<String, &'static str> {
    let mut hits = BTreeMap::new();
    // Two splits, as `decoy.py check`: the second keeps marks drawn with a
    // `.`, `!`, `@` or `#` separator as one token.
    let toks: std::collections::BTreeSet<&str> =
        runs(text, |c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
            .chain(runs(text, |c| {
                c.is_ascii_alphanumeric() || "_.!@#-".contains(c)
            }))
            .collect();
    for tok in toks {
        if is_tagged(keys, tok) || is_marked(keys, tok) {
            hits.insert(tok.to_string(), RULE_TAG);
        } else if !decl.issued.is_empty()
            && decl.issued.contains(&issued_digest(&keys.recognize, tok))
        {
            hits.insert(tok.to_string(), RULE_ISSUED);
        }
    }
    if let Some(zone) = &decl.zone {
        let suffix = format!(".{zone}");
        for run in runs(text, |c| c.is_ascii_alphanumeric() || c == '.' || c == '-') {
            let host = run.trim_matches('.').to_lowercase();
            if host == *zone || host.ends_with(&suffix) {
                hits.insert(host, RULE_ZONE);
            }
        }
    }
    if let Some(zp) = &decl.zenoh_prefix {
        let keep = |c: char| c.is_ascii_alphanumeric() || "_./*$-".contains(c);
        for run in runs(text, keep) {
            let run = run.trim_matches('/');
            let mut from = 0;
            while let Some(off) = run[from..].find(zp.as_str()) {
                let i = from + off;
                let end = i + zp.len();
                let starts = i == 0 || run.as_bytes()[i - 1] == b'/';
                let ends = end == run.len() || run.as_bytes()[end] == b'/';
                if starts && ends {
                    hits.insert(run[i..].to_string(), RULE_ZENOH);
                    break;
                }
                from = i + 1;
            }
        }
    }
    hits
}

// ---- the report -----------------------------------------------------------------

#[derive(Serialize, Debug)]
pub struct Hit {
    pub name: String,
    pub rule: &'static str,
}

#[derive(Serialize, Debug)]
pub struct Rule {
    pub rule: &'static str,
    pub checked: bool,
    pub why: String,
}

#[derive(Serialize, Debug)]
pub struct Report {
    /// `decoy` when anything matched; otherwise `not a decoy`, which rests
    /// only on the rules whose `checked` is true.
    pub verdict: &'static str,
    pub decoys: Vec<Hit>,
    pub rules: Vec<Rule>,
}

impl Report {
    pub fn new(seed: &[u8], text: &str, decl: &Declaration, declared: bool) -> Self {
        let keys = Keys::from_seed(seed);
        let decoys: Vec<Hit> = check(&keys, text, decl)
            .into_iter()
            .map(|(name, rule)| Hit { name, rule })
            .collect();
        let no_decl = "not checked: no --declaration".to_string();
        let rule = |rule, present: Option<String>, absent: &str| match (declared, present) {
            (false, _) => Rule {
                rule,
                checked: false,
                why: no_decl.clone(),
            },
            (true, Some(why)) => Rule {
                rule,
                checked: true,
                why,
            },
            (true, None) => Rule {
                rule,
                checked: false,
                why: absent.to_string(),
            },
        };
        let rules = vec![
            Rule {
                rule: RULE_TAG,
                checked: true,
                why: "recognition and responder keys, derived from the seed".into(),
            },
            rule(
                RULE_ISSUED,
                (!decl.issued.is_empty())
                    .then(|| format!("{} digests in deception_issued", decl.issued.len())),
                "the declaration lists no deception_issued",
            ),
            rule(
                RULE_ZONE,
                decl.zone.as_ref().map(|z| format!("deception_zone {z}")),
                "the declaration sets no deception_zone",
            ),
            rule(
                RULE_ZENOH,
                decl.zenoh_prefix
                    .as_ref()
                    .map(|p| format!("deception_zenoh_prefix {p}")),
                "the declaration sets no deception_zenoh_prefix",
            ),
        ];
        let verdict = if decoys.is_empty() {
            "not a decoy"
        } else {
            "decoy"
        };
        Self {
            verdict,
            decoys,
            rules,
        }
    }

    pub fn render(&self) -> String {
        let mut out = String::new();
        if self.decoys.is_empty() {
            out.push_str("not a decoy: no name in the input is one of this goatnet's decoys\n");
        } else {
            for h in &self.decoys {
                out.push_str(&format!("decoy  {}  ({})\n", h.name, h.rule));
            }
            out.push_str(
                "Never use and never trust a decoy. A decoy whose content changed is a touch: \
                 report it.\n",
            );
        }
        let unchecked: Vec<&Rule> = self.rules.iter().filter(|r| !r.checked).collect();
        if !unchecked.is_empty() {
            out.push_str("not checked:\n");
            for r in unchecked {
                out.push_str(&format!("  {}: {}\n", r.rule, r.why));
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // Vectors from ops/decoy/decoy.py with this seed (test_vectors_match_decoy_py).
    const SEED: &[u8] = b"zagros-test-seed-0123456789abcdef0123";

    #[test]
    fn test_vectors_match_decoy_py() {
        let keys = Keys::from_seed(SEED);
        let hex = |b: &[u8]| b.iter().map(|x| format!("{x:02x}")).collect::<String>();
        assert_eq!(
            hex(&keys.recognize),
            "9ff2431c9f46504cf5e84a196c2f282b50d5d1e32dcafe61dfc338ce2a9d8d0d"
        );
        assert_eq!(
            hex(&keys.respond),
            "54d0415562de1e552b2896e8baed61a177583c56af14cf8b3f89047d0da3c76a"
        );
        assert_eq!(tag(&keys.recognize, "backup-old"), "oioo42hz");
        assert_eq!(tag(&keys.respond, "replica-3f2a"), "wbw7pe5j");
        assert_eq!(
            issued_digest(&keys.recognize, "AKIAEXAMPLEDECOY01"),
            "7d89e183f470956e"
        );
    }

    #[test]
    fn base32_matches_rfc4648() {
        // RFC 4648 section 10: BASE32("fooba") = "MZXW6YTB".
        assert_eq!(base32_5(b"fooba"), "mzxw6ytb");
    }

    #[test]
    fn a_name_tagged_by_either_key_is_a_decoy_and_a_wrong_tag_is_not() {
        let keys = Keys::from_seed(SEED);
        let planted = format!("backup-old-{}", tag(&keys.recognize, "backup-old"));
        let served = format!("replica-3f2a_{}", tag(&keys.respond, "replica-3f2a"));
        assert!(is_tagged(&keys, &planted));
        assert!(is_tagged(&keys, &served));
        assert!(!is_tagged(&keys, "backup-old-aaaaaaaa"));
        assert!(!is_tagged(&keys, "backup-old"));
        let other = Keys::from_seed(b"another-goatnet-seed-0123456789abcdef");
        assert!(!is_tagged(&other, &planted));
    }

    #[test]
    fn a_mark_in_every_drawn_shape_is_a_decoy() {
        let keys = Keys::from_seed(SEED);
        // decoy.py: mark_value(recognition_key(SEED), "backup-old", "hex"),
        // the hex of the 5 bytes whose base32 is the tag vector "oioo42hz".
        assert_eq!(
            mark_value(&keys.recognize, "backup-old", true),
            "721cee68f9"
        );
        assert_eq!(mark_value(&keys.recognize, "backup-old", false), "oioo42hz");
        for sep in ["", "-", "_", ".", "!", "@", "#"] {
            for m in ["oioo42hz", "721cee68f9"] {
                let name = format!("backup-old{sep}{m}");
                assert!(is_marked(&keys, &name), "{name}");
                let hits = check(
                    &keys,
                    &format!("see /srv/{name}/x"),
                    &Declaration::default(),
                );
                assert_eq!(hits.get(&name), Some(&RULE_TAG), "{name}: {hits:?}");
            }
        }
        let served = format!(
            "replica-3f2a.{}",
            mark_value(&keys.respond, "replica-3f2a", true)
        );
        assert!(is_marked(&keys, &served));
        assert!(!is_marked(&keys, "backup-old.721cee68f8"));
        assert!(!is_marked(&keys, "backup-old~oioo42hz"));
        assert!(!is_marked(&keys, "x721cee68f9"));
        let other = Keys::from_seed(b"another-goatnet-seed-0123456789abcdef");
        assert!(!is_marked(&other, "backup-old.721cee68f9"));
    }

    #[test]
    fn check_finds_tagged_issued_zone_and_zenoh_names_and_nothing_else() {
        let keys = Keys::from_seed(SEED);
        let planted = format!("backup-old-{}", tag(&keys.recognize, "backup-old"));
        let decl = Declaration::parse(
            &format!(
                "deception_issued: [\"{}\"]\ndeception_zone: decoy.zagros.example\n\
                 deception_zenoh_prefix: /zagros/_decoy/\n",
                issued_digest(&keys.recognize, "AKIAEXAMPLEDECOY01")
            ),
            "t",
        )
        .unwrap();
        let text = format!(
            "see /srv/{planted}/README.md, key AKIAEXAMPLEDECOY01, host api.decoy.zagros.example, \
             query zagros/_decoy/feeds/**, real host portal.zagros.example, zagros/_decoyx/a"
        );
        let hits = check(&keys, &text, &decl);
        assert_eq!(hits.get(&planted), Some(&RULE_TAG));
        assert_eq!(hits.get("AKIAEXAMPLEDECOY01"), Some(&RULE_ISSUED));
        assert_eq!(hits.get("api.decoy.zagros.example"), Some(&RULE_ZONE));
        assert_eq!(hits.get("zagros/_decoy/feeds/**"), Some(&RULE_ZENOH));
        assert_eq!(hits.len(), 4, "{hits:?}");
    }

    #[test]
    fn without_a_declaration_only_the_tag_rule_is_checked() {
        let r = Report::new(
            SEED,
            "portal.zagros.example",
            &Declaration::default(),
            false,
        );
        assert_eq!(r.verdict, "not a decoy");
        assert!(r.rules[0].checked);
        assert!(r.rules[1..].iter().all(|x| !x.checked));
        assert!(r.render().contains("not checked:"));
    }

    #[test]
    fn a_missing_or_short_seed_is_refused_with_its_code() {
        let e = seed_from(None).unwrap_err();
        assert_eq!(e.code(), "E_DECOY_SEED_MISSING");
        let e = seed_from(Some("short".into())).unwrap_err();
        assert_eq!(e.code(), "E_DECOY_SEED_MISSING");
        assert!(seed_from(Some("x".repeat(SEED_MIN_LEN))).is_ok());
    }

    /// The length rule counts characters, as decoy.py's `len(seed)` does:
    /// 16 two-byte characters are 16, not 32.
    #[test]
    fn the_seed_length_counts_characters_not_bytes() {
        let e = seed_from(Some("\u{e9}".repeat(SEED_MIN_LEN / 2))).unwrap_err();
        assert_eq!(e.code(), "E_DECOY_SEED_MISSING");
        assert!(seed_from(Some("\u{e9}".repeat(SEED_MIN_LEN))).is_ok());
    }

    /// Options after TEXT are parsed as options, not swallowed into TEXT.
    #[test]
    fn options_after_text_reach_the_parser() {
        use clap::Parser;
        #[derive(Parser)]
        struct T {
            #[command(subcommand)]
            c: DecoyCmd,
        }
        let t = T::try_parse_from([
            "decoy",
            "check",
            "portal.zagros.example",
            "--json",
            "--declaration",
            "deception.yml",
        ])
        .unwrap();
        let DecoyCmd::Check(a) = t.c;
        assert_eq!(a.text, ["portal.zagros.example"]);
        assert!(a.json);
        assert_eq!(
            a.declaration.as_deref(),
            Some(std::path::Path::new("deception.yml"))
        );
    }

    #[test]
    fn a_templated_zone_is_refused() {
        assert!(Declaration::parse("deception_service_zone: \"{{ x }}\"\n", "t").is_err());
    }
}
