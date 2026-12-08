//! goat-errors — the one error catalog goat and goatbuilder share.
//!
//! Design of record: docs/design/error-interpretation.md (ADR 1199). The
//! catalog is ops/errors/catalog.yaml plus one file per code under
//! ops/errors/catalog.d/ (ADR 1281), compiled in at build time so a lookup
//! works offline. Two entry points:
//!
//! * [`explain`] — one code → its entry.
//! * [`interpret`] — any text → every entry it matches, through three layers
//!   in order: the exact codes the text carries, the catalog's `matches:`
//!   patterns over the whole text (so a tool's stderr carried inside a goat
//!   error is found too), and a lexical nearest-neighbour over the catalog
//!   for text no pattern knows. A fourth, semantic layer is a documented slot
//!   ([`Matcher`]), not built.
//!
//! Hits are ordered innermost first: a tool's own words before the goat verb
//! that carried them, so the first fix printed is the one closest to the
//! cause.

use regex::Regex;
pub mod phases;

use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::OnceLock;

/// The catalog source, embedded at build time. Re-bake by rebuilding.
pub const CATALOG_YAML: &str = include_str!("../../../ops/errors/catalog.yaml");

// CATALOG_D: the per-code files of ops/errors/catalog.d/, embedded by build.rs.
include!(concat!(env!("OUT_DIR"), "/catalog_d.rs"));

/// Where `--report` writes, under the operator's home.
pub const REPORT_DIR: &str = ".goat/error-reports";

/// Lexical hits below this score are not reported (see [`Lexical`]).
pub const LEXICAL_THRESHOLD: f64 = 0.45;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Entry {
    pub code: String,
    pub tool: String,
    pub title: String,
    pub what: String,
    #[serde(default)]
    pub causes: Vec<String>,
    #[serde(default)]
    pub fixes: Vec<String>,
    /// The fixes for a step that ran before the goatnet existed (standup's
    /// phases 1 to 12), where `fixes` names something only a goatnet has.
    /// Empty: `fixes` hold whenever the error comes.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub fixes_before_goatnet: Vec<String>,
    #[serde(default)]
    pub read: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exit: Option<i32>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub matches: Vec<String>,
    /// `"<release tag>: <why>"` (`goatbuilder/vX.Y.Z` or `goat-cli-vX.Y.Z`) for a
    /// code no binary raises any more. The entry stays,
    /// so an old log's code still explains (ops/ci/check-error-codes-kept.py).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub retired: Option<String>,
}

/// The version of a catalog entry printed as a document (`explain <code> -o json`).
pub const ENTRY_SCHEMA: &str = "goat-errors.entry/v1";

/// One catalog entry as a document a program reads: `schema`, then the entry's
/// own fields unchanged. `explain <code> -o json|yaml` prints this, so the
/// document carries its version like every other the binaries print.
#[derive(Debug, Serialize)]
pub struct EntryDocument<'a> {
    pub schema: &'static str,
    #[serde(flatten)]
    pub entry: &'a Entry,
}

pub fn entry_document(entry: &Entry) -> EntryDocument<'_> {
    EntryDocument {
        schema: ENTRY_SCHEMA,
        entry,
    }
}

impl Entry {
    /// Our own binary's error, as opposed to a tool's words carried through.
    pub fn is_internal(&self) -> bool {
        matches!(self.tool.as_str(), "goat" | "goatbuilder")
    }
}

#[derive(Debug, Deserialize)]
struct CatalogFile {
    schema: String,
    entries: Vec<Entry>,
}

/// The loaded catalog with its compiled patterns.
pub struct Catalog {
    pub schema: String,
    pub entries: Vec<Entry>,
    patterns: Vec<(usize, Regex)>,
    idf: BTreeMap<String, f64>,
    docs: Vec<BTreeSet<String>>,
}

impl Catalog {
    /// Parse a catalog from YAML; every `matches:` pattern must compile.
    pub fn parse(yaml: &str) -> Result<Catalog, String> {
        Catalog::parse_files(yaml, &[])
    }

    /// Parse catalog.yaml's text plus the per-code files, each `(file name,
    /// YAML of one entry)`; a file is named for its entry's code.
    pub fn parse_files(yaml: &str, entry_files: &[(&str, &str)]) -> Result<Catalog, String> {
        let mut file: CatalogFile =
            serde_yaml::from_str(yaml).map_err(|e| format!("catalog: {e}"))?;
        for (name, text) in entry_files {
            let e: Entry =
                serde_yaml::from_str(text).map_err(|err| format!("catalog: {name}: {err}"))?;
            if name.strip_suffix(".yaml") != Some(e.code.as_str()) {
                return Err(format!(
                    "catalog: {name} holds {}; a file is named for its code",
                    e.code
                ));
            }
            file.entries.push(e);
        }
        if file.schema != "goat-errors/v1" {
            return Err(format!(
                "catalog: schema {} is not goat-errors/v1",
                file.schema
            ));
        }
        let mut patterns = Vec::new();
        let mut seen = BTreeSet::new();
        for (i, e) in file.entries.iter().enumerate() {
            if !seen.insert(e.code.clone()) {
                return Err(format!("catalog: code {} appears twice", e.code));
            }
            for m in &e.matches {
                let re = Regex::new(m)
                    .map_err(|err| format!("catalog: {}: pattern {m:?}: {err}", e.code))?;
                patterns.push((i, re));
            }
        }
        let docs: Vec<BTreeSet<String>> = file.entries.iter().map(entry_tokens).collect();
        let mut df: BTreeMap<String, usize> = BTreeMap::new();
        for d in &docs {
            for t in d {
                *df.entry(t.clone()).or_default() += 1;
            }
        }
        let n = docs.len().max(1) as f64;
        let idf = df
            .into_iter()
            .map(|(t, c)| (t, (1.0 + n / (c as f64)).ln()))
            .collect();
        Ok(Catalog {
            schema: file.schema,
            entries: file.entries,
            patterns,
            idf,
            docs,
        })
    }

    pub fn get(&self, code: &str) -> Option<&Entry> {
        let want = normalize_code(code);
        self.entries.iter().find(|e| e.code == want)
    }

    pub fn codes(&self) -> Vec<&str> {
        self.entries.iter().map(|e| e.code.as_str()).collect()
    }
}

/// The embedded catalog, parsed once. A catalog that does not parse is a
/// build defect the CI gate refuses; here it is a panic with the reason.
pub fn catalog() -> &'static Catalog {
    static CAT: OnceLock<Catalog> = OnceLock::new();
    CAT.get_or_init(|| {
        Catalog::parse_files(CATALOG_YAML, CATALOG_D)
            .expect("the embedded error catalog must parse")
    })
}

/// `profile-missing` → `E_PROFILE_MISSING`; `gb-7` → `GB-007`; `x-ssh-1` → `X-SSH-001`.
pub fn normalize_code(input: &str) -> String {
    let s = input.trim().to_ascii_uppercase();
    if let Some(rest) = s.strip_prefix("GB-") {
        return format!("GB-{:0>3}", rest);
    }
    if s.starts_with("X-") {
        let mut parts: Vec<&str> = s.split('-').collect();
        if parts.len() == 3 {
            let n = parts.pop().unwrap_or("");
            return format!("{}-{}-{:0>3}", parts[0], parts[1], n);
        }
        return s;
    }
    let s = s.replace('-', "_");
    if s.starts_with("E_") {
        s
    } else {
        format!("E_{s}")
    }
}

/// One code looked up.
pub fn explain(code: &str) -> Option<&'static Entry> {
    catalog().get(code)
}

/// Which layer produced a hit.
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum Layer {
    /// The text carries the code itself.
    Code,
    /// A `matches:` pattern of the entry matched somewhere in the text.
    Pattern,
    /// No pattern matched; this entry's words are the nearest in the catalog.
    Lexical,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Hit {
    pub code: String,
    pub layer: Layer,
    /// The line of the text the hit came from (pattern/code), or the overlap score (lexical).
    pub evidence: String,
    /// Where in the text the evidence starts; orders hits of one layer.
    pub at: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub score: Option<f64>,
    pub entry: Entry,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Interpretation {
    pub schema: &'static str,
    /// The first non-empty line of the text, for the headline.
    pub summary: String,
    /// Innermost first: a tool's words before the goat verb that carried them.
    pub hits: Vec<Hit>,
    /// True when no code and no pattern matched; any hits are lexical guesses.
    pub unrecognised: bool,
}

/// A matching layer. The three built ones are [`ExactCode`], [`Pattern`] and
/// [`Lexical`]; a semantic (embedding) layer would implement this same trait
/// and slot in after `Lexical` — deferred, see the ADR.
pub trait Matcher {
    fn name(&self) -> &'static str;
    fn find(&self, cat: &Catalog, text: &str) -> Vec<Hit>;
}

pub struct ExactCode;
pub struct Pattern;
pub struct Lexical;

fn code_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"\b(GB-\d{3}|X-[A-Z]+-\d{3}|E_[A-Z][A-Z_]+)\b").expect("static regex")
    })
}

fn line_at(text: &str, at: usize) -> String {
    let start = text[..at].rfind('\n').map(|i| i + 1).unwrap_or(0);
    let end = text[at..].find('\n').map(|i| at + i).unwrap_or(text.len());
    text[start..end].trim().chars().take(200).collect()
}

impl Matcher for ExactCode {
    fn name(&self) -> &'static str {
        "code"
    }
    fn find(&self, cat: &Catalog, text: &str) -> Vec<Hit> {
        let mut out = Vec::new();
        let mut seen = BTreeSet::new();
        for m in code_regex().find_iter(text) {
            // An Ansible task header names the check the task makes; the task is
            // not the failure (a_code_in_a_task_name_is_not_a_hit).
            if line_at(text, m.start()).starts_with("TASK [") {
                continue;
            }
            if let Some(e) = cat.get(m.as_str()) {
                if seen.insert(e.code.clone()) {
                    out.push(Hit {
                        code: e.code.clone(),
                        layer: Layer::Code,
                        evidence: line_at(text, m.start()),
                        at: m.start(),
                        score: None,
                        entry: e.clone(),
                    });
                }
            }
        }
        out
    }
}

impl Matcher for Pattern {
    fn name(&self) -> &'static str {
        "pattern"
    }
    fn find(&self, cat: &Catalog, text: &str) -> Vec<Hit> {
        let mut best: BTreeMap<usize, usize> = BTreeMap::new(); // entry index → earliest match
        for (i, re) in &cat.patterns {
            if let Some(m) = re.find(text) {
                let at = best.entry(*i).or_insert(m.start());
                if m.start() < *at {
                    *at = m.start();
                }
            }
        }
        best.into_iter()
            .map(|(i, at)| {
                let e = &cat.entries[i];
                Hit {
                    code: e.code.clone(),
                    layer: Layer::Pattern,
                    evidence: line_at(text, at),
                    at,
                    score: None,
                    entry: e.clone(),
                }
            })
            .collect()
    }
}

const STOP: &[&str] = &[
    "the",
    "and",
    "for",
    "that",
    "this",
    "with",
    "from",
    "not",
    "was",
    "were",
    "are",
    "its",
    "has",
    "have",
    "had",
    "but",
    "you",
    "your",
    "one",
    "all",
    "any",
    "can",
    "into",
    "run",
    "when",
    "then",
    "than",
    "see",
    "error",
    "failed",
    "fail",
    "cannot",
    "could",
    "does",
    "did",
    "goat",
    "goatbuilder",
    "ops",
    "docs",
];

fn tokens(text: &str) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    let mut cur = String::new();
    for ch in text.chars() {
        if ch.is_ascii_alphanumeric() || ch == '_' {
            cur.push(ch.to_ascii_lowercase());
        } else {
            flush(&mut cur, &mut out);
        }
    }
    flush(&mut cur, &mut out);
    out
}

fn flush(cur: &mut String, out: &mut BTreeSet<String>) {
    if cur.len() >= 3
        && !cur.chars().all(|c| c.is_ascii_digit())
        && !cur.chars().all(|c| c.is_ascii_hexdigit())
        && !STOP.contains(&cur.as_str())
    {
        out.insert(cur.clone());
    }
    cur.clear();
}

fn entry_tokens(e: &Entry) -> BTreeSet<String> {
    let mut s = String::new();
    s.push_str(&e.title);
    s.push(' ');
    s.push_str(&e.what);
    s.push(' ');
    s.push_str(&e.tool);
    for c in &e.causes {
        s.push(' ');
        s.push_str(c);
    }
    for m in &e.matches {
        s.push(' ');
        s.push_str(m);
    }
    tokens(&s)
}

impl Matcher for Lexical {
    fn name(&self) -> &'static str {
        "lexical"
    }
    /// IDF-weighted overlap: the weight of the query tokens the entry shares,
    /// over the weight of all query tokens. Deterministic; ties break on code.
    fn find(&self, cat: &Catalog, text: &str) -> Vec<Hit> {
        let q = tokens(text);
        let q_weight: f64 = q
            .iter()
            .map(|t| cat.idf.get(t).copied().unwrap_or(0.0))
            .sum();
        if q.is_empty() || q_weight == 0.0 {
            return Vec::new();
        }
        let mut scored: Vec<(f64, usize, usize)> = cat
            .docs
            .iter()
            .enumerate()
            .map(|(i, d)| {
                let shared: Vec<&String> = q.intersection(d).collect();
                let w: f64 = shared
                    .iter()
                    .map(|t| cat.idf.get(*t).copied().unwrap_or(0.0))
                    .sum();
                (w / q_weight, shared.len(), i)
            })
            .filter(|(s, n, _)| *s >= LEXICAL_THRESHOLD && *n >= 2)
            .collect();
        scored.sort_by(|a, b| {
            b.0.partial_cmp(&a.0)
                .unwrap_or(std::cmp::Ordering::Equal)
                .then(cat.entries[a.2].code.cmp(&cat.entries[b.2].code))
        });
        scored
            .into_iter()
            .take(3)
            .enumerate()
            .map(|(rank, (s, n, i))| {
                let e = &cat.entries[i];
                // `at` carries the rank so the final ordering keeps best-first.
                Hit {
                    code: e.code.clone(),
                    layer: Layer::Lexical,
                    evidence: format!("{n} shared words, score {s:.2}"),
                    at: rank,
                    score: Some(s),
                    entry: e.clone(),
                }
            })
            .collect()
    }
}

/// Interpret any error text against the embedded catalog.
pub fn interpret(text: &str) -> Interpretation {
    interpret_with(catalog(), text)
}

pub fn interpret_with(cat: &Catalog, text: &str) -> Interpretation {
    let summary = text
        .lines()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .unwrap_or("")
        .chars()
        .take(200)
        .collect();
    let mut hits = ExactCode.find(cat, text);
    for h in Pattern.find(cat, text) {
        if !hits.iter().any(|x| x.code == h.code) {
            hits.push(h);
        }
    }
    let unrecognised = hits.is_empty();
    if unrecognised {
        hits = Lexical.find(cat, text);
    }
    // Innermost first: external tools' words before our own verbs; within a
    // group, the order they appear in the text.
    hits.sort_by(|a, b| {
        a.entry
            .is_internal()
            .cmp(&b.entry.is_internal())
            .then(a.at.cmp(&b.at))
            .then(a.code.cmp(&b.code))
    });
    Interpretation {
        schema: "goat-errors.interpretation/v1",
        summary,
        hits,
        unrecognised,
    }
}

// ---------------------------------------------------------------- languages
//
// The entries' prose (title, what, each cause) localizes; codes, fixes (the
// commands an operator types), read paths, exit codes, labels and every JSON
// field never do (docs/design/goat-cli-i18n.md §"The error catalog"). The
// English arbiter is the catalog itself (ops/errors/catalog.yaml); no English
// .ftl is kept, and ops/scripts/translate-ftl.py renders one from the catalog
// when it fills the locales.
// A non-English render is bilingual: the localized line, then `(en: …)` with
// the binding English, as goat renders its own errors (ADR 1024 decision 7).

type Bundle = fluent_bundle::concurrent::FluentBundle<fluent_bundle::FluentResource>;

#[derive(rust_embed::RustEmbed)]
#[folder = "i18n/"]
struct Locales;

static LANG: OnceLock<String> = OnceLock::new();
static BUNDLE: OnceLock<Option<Bundle>> = OnceLock::new();

/// Tell the catalog which language the binary negotiated (goat's or
/// goatbuilder's `--lang` / `GOAT_LANG` / OS locale). Set once, before the
/// first render; unset means English.
pub fn set_language(tag: &str) {
    let _ = LANG.set(tag.to_string());
}

/// The locales this build renders the catalog in: English (the entries
/// themselves) and every locale it carries a translation for.
pub fn locales() -> Vec<String> {
    let mut v: Vec<String> = Locales::iter()
        .filter_map(|p| p.strip_suffix("/errors.ftl").map(str::to_string))
        .collect();
    v.push("en".to_string());
    v.sort();
    v.dedup();
    v
}

/// Load one locale's catalog. `None` for English (the entries are the
/// English) and for a locale this build does not carry.
pub fn load_bundle(tag: &str) -> Option<Bundle> {
    let li: unic_langid::LanguageIdentifier = tag.parse().ok()?;
    let lang = li.language.as_str().to_string();
    if lang == "en" {
        return None;
    }
    let file = Locales::get(&format!("{tag}/errors.ftl"))
        .or_else(|| Locales::get(&format!("{lang}/errors.ftl")))?;
    let src = String::from_utf8(file.data.into_owned()).ok()?;
    // A file with one bad entry still serves the rest; the bad one falls back.
    let res = fluent_bundle::FluentResource::try_new(src).unwrap_or_else(|(r, _)| r);
    let mut b = Bundle::new_concurrent(vec![li]);
    b.set_use_isolating(false);
    b.add_resource_overriding(res);
    Some(b)
}

fn active_bundle() -> Option<&'static Bundle> {
    BUNDLE
        .get_or_init(|| LANG.get().and_then(|t| load_bundle(t)))
        .as_ref()
}

fn message(b: &Bundle, id: &str) -> Option<String> {
    let pattern = b.get_message(id)?.value()?;
    let mut errs = vec![];
    let out = b.format_pattern(pattern, None, &mut errs).into_owned();
    if errs.is_empty() && !out.trim().is_empty() {
        Some(out)
    } else {
        None
    }
}

fn ftl_id(code: &str) -> String {
    code.to_lowercase().replace('_', "-")
}

/// One prose line, bilingual when a translation exists and differs.
fn line(s: &mut String, indent: &str, label: &str, english: &str, localized: Option<String>) {
    match localized {
        Some(l) if l != english => {
            s.push_str(&format!("{indent}  {label} {l}\n"));
            s.push_str(&format!(
                "{indent}  {}(en: {english})\n",
                " ".repeat(label.chars().count() + 1)
            ));
        }
        _ => s.push_str(&format!("{indent}  {label} {english}\n")),
    }
}

/// Render one entry the way both binaries print it: title, what, why, fix, read.
pub fn render_entry(e: &Entry, indent: &str) -> String {
    render_entry_with(e, indent, active_bundle())
}

/// [`render_entry`] against an explicit locale catalog (`None` = English).
pub fn render_entry_with(e: &Entry, indent: &str, b: Option<&Bundle>) -> String {
    let id = ftl_id(&e.code);
    let tr = |key: String| b.and_then(|b| message(b, &key));
    let mut s = String::new();
    match tr(format!("{id}-title")) {
        Some(t) if t != e.title => {
            s.push_str(&format!("{indent}{} — {t}\n", e.code));
            s.push_str(&format!("{indent}  (en: {})\n", e.title));
        }
        _ => s.push_str(&format!("{indent}{} — {}\n", e.code, e.title)),
    }
    line(&mut s, indent, "what:", &e.what, tr(format!("{id}-what")));
    for (i, c) in e.causes.iter().enumerate() {
        line(
            &mut s,
            indent,
            if i == 0 { "why: " } else { "     " },
            c,
            tr(format!("{id}-cause-{}", i + 1)),
        );
    }
    for (i, f) in e.fixes.iter().enumerate() {
        s.push_str(&format!(
            "{indent}  {} {}\n",
            if i == 0 { "fix: " } else { "     " },
            f
        ));
    }
    if !e.fixes_before_goatnet.is_empty() {
        s.push_str(&format!(
            "{indent}  before the goatnet exists (standup phases 1 to 12):\n"
        ));
        for f in &e.fixes_before_goatnet {
            s.push_str(&format!("{indent}        {f}\n"));
        }
    }
    if !e.read.is_empty() {
        s.push_str(&format!("{indent}  read: {}\n", e.read));
    }
    if let Some(x) = e.exit {
        s.push_str(&format!("{indent}  exit: {x}\n"));
    }
    s
}

/// Render an interpretation for a person. `program` names the binary for the
/// report hint ("goat" or "goatbuilder").
pub fn render_human(i: &Interpretation, program: &str) -> String {
    let mut s = String::new();
    if i.unrecognised && i.hits.is_empty() {
        s.push_str("  not recognised: no catalog entry matches this text.\n");
        s.push_str(&format!("  share it: {program} explain --report -   (reads the text from stdin, writes ~/{REPORT_DIR}/<stamp>.txt)\n"));
        return s;
    }
    if i.unrecognised {
        s.push_str("  not recognised exactly; the nearest catalog entries:\n");
    }
    for h in &i.hits {
        let how = match h.layer {
            Layer::Code => "code".to_string(),
            Layer::Pattern => format!("matched: {}", h.evidence),
            Layer::Lexical => format!("nearest: {}", h.evidence),
        };
        s.push_str(&format!("  [{how}]\n"));
        s.push_str(&render_entry(&h.entry, "  "));
    }
    if i.unrecognised {
        s.push_str(&format!("  if none of these is it: {program} explain --report -   (writes ~/{REPORT_DIR}/<stamp>.txt to share)\n"));
    }
    s
}

/// Write the text and its interpretation to `~/.goat/error-reports/<stamp>.txt`
/// and return the path. The file carries no secret the text did not.
pub fn write_report(
    text: &str,
    i: &Interpretation,
    program: &str,
) -> std::io::Result<std::path::PathBuf> {
    let home = std::env::var_os("HOME")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| std::path::PathBuf::from("."));
    let dir = home.join(REPORT_DIR);
    std::fs::create_dir_all(&dir)?;
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let path = dir.join(format!("{program}-{stamp}.txt"));
    let mut body = String::new();
    body.push_str(&format!(
        "# {program} error report\n# interpreted by goat-errors ({}); catalog {}\n\n",
        i.schema,
        catalog().schema
    ));
    body.push_str("## text\n\n");
    body.push_str(text.trim_end());
    body.push_str("\n\n## interpretation\n\n");
    body.push_str(&render_human(i, program));
    std::fs::write(&path, body)?;
    Ok(path)
}

/// An error with a catalog code, for the binaries' own refusal sites:
/// `Err(coded("GB-002", format!(...)))`. Displays as the message alone — the
/// words stay the script's words the parity gates compare — and the binary
/// reads the code back with `downcast_ref::<Coded>()` to interpret it
/// ([`interpret_coded`]). Every `GB-` entry also carries a `matches:` pattern
/// for its own message, so the text is recognised wherever it travels.
#[derive(Debug)]
pub struct Coded {
    pub code: String,
    pub message: String,
}

impl std::fmt::Display for Coded {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

/// Interpret a text whose code the binary already knows (a [`Coded`] error):
/// the code's entry leads, then whatever else the text matches.
pub fn interpret_coded(code: &str, text: &str) -> Interpretation {
    let mut i = interpret(text);
    if let Some(e) = explain(code) {
        i.hits.retain(|h| h.code != e.code);
        i.hits.push(Hit {
            code: e.code.clone(),
            layer: Layer::Code,
            evidence: i.summary.clone(),
            at: 0,
            score: None,
            entry: e.clone(),
        });
        i.unrecognised = false;
        if i.hits.iter().any(|h| h.layer == Layer::Lexical) {
            i.hits.retain(|h| h.layer != Layer::Lexical);
        }
        i.hits.sort_by(|a, b| {
            a.entry
                .is_internal()
                .cmp(&b.entry.is_internal())
                .then(a.at.cmp(&b.at))
                .then(a.code.cmp(&b.code))
        });
    }
    i
}

/// Whether to print an interpretation under an error on stderr: `GOAT_EXPLAIN=1`
/// always, `GOAT_EXPLAIN=0` never, else when stderr is a terminal — so a
/// piped or captured run (a parity gate, a golden test, a log) keeps the
/// one-line error and a person at a terminal gets the whole of it.
pub fn explain_on_stderr() -> bool {
    match std::env::var("GOAT_EXPLAIN").as_deref() {
        Ok("1") | Ok("always") => true,
        Ok("0") | Ok("never") => false,
        _ => std::io::IsTerminal::is_terminal(&std::io::stderr()),
    }
}

impl std::error::Error for Coded {}

pub fn coded(code: &str, message: impl Into<String>) -> Coded {
    Coded {
        code: code.to_string(),
        message: message.into(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn embedded_catalog_parses_and_every_pattern_compiles() {
        let c = catalog();
        assert!(c.entries.len() > 50, "{} entries", c.entries.len());
        for e in &c.entries {
            assert!(
                !e.title.is_empty()
                    && !e.what.is_empty()
                    && !e.fixes.is_empty()
                    && !e.causes.is_empty(),
                "{} incomplete",
                e.code
            );
        }
    }

    /// A per-code file of ops/errors/catalog.d/ joins catalog.yaml's entries;
    /// a file named for another code, or a code both carry, is refused. (Codes
    /// are built with format! so the catalog gate does not read them as cited.)
    #[test]
    fn per_code_files_join_the_catalog() {
        let base = "schema: goat-errors/v1\nentries:\n  - {code: E_BASE_ONE, tool: goat, title: t, what: w, causes: [c], fixes: [f], read: r}\n";
        let code = format!("GB-{}", 901);
        let name = format!("{code}.yaml");
        let one = format!("code: {code}\ntool: goatbuilder\ntitle: t\nwhat: w\ncauses: [c]\nfixes: [f]\nread: r\nmatches: [\"{code}: \"]\n");
        let c = Catalog::parse_files(base, &[(name.as_str(), one.as_str())]).unwrap();
        assert_eq!(c.codes(), vec!["E_BASE_ONE", code.as_str()]);
        assert_eq!(c.get(&code).unwrap().title, "t");
        let other = format!("GB-{}.yaml", 902);
        let e = Catalog::parse_files(base, &[(other.as_str(), one.as_str())])
            .err()
            .unwrap();
        assert!(e.contains("named for its code"), "{e}");
        let twice = one.replace(&code, "E_BASE_ONE");
        let e = Catalog::parse_files(base, &[("E_BASE_ONE.yaml", twice.as_str())])
            .err()
            .unwrap();
        assert!(e.contains("appears twice"), "{e}");
    }

    #[test]
    fn embedded_catalog_carries_every_per_code_file() {
        let c = catalog();
        for (name, _) in CATALOG_D {
            let code = name.strip_suffix(".yaml").unwrap();
            assert!(
                c.get(code).is_some(),
                "{name} is not in the embedded catalog"
            );
        }
    }

    #[test]
    fn exact_code_in_any_form() {
        assert_eq!(
            explain("profile-missing").unwrap().code,
            "E_PROFILE_MISSING"
        );
        assert_eq!(explain("gb-7").unwrap().code, "GB-007");
        assert_eq!(explain("x-ssh-1").unwrap().code, "X-SSH-001");
        assert!(explain(&format!("GB-{}", 999)).is_none());
    }

    /// A code in an Ansible task's name labels the check that task makes; the
    /// task ran (skipped, ok) and is not the failure. A play's log carries every
    /// task's header, so reading a code there blamed a guard that passed.
    #[test]
    fn a_code_in_a_task_name_is_not_a_hit() {
        let named = format!("GB-{}", 351);
        let text = format!(
            "TASK [Refuse Spock subscriptions with forward_origins set ({named})] ***\n\
             skipping: [mgmt-alpha-01]\n\
             TASK [spock-mesh-peering : local-side: ensure subscription pulling FROM each peer] ***\n\
             failed: [mgmt-alpha-01] (item=(censored due to no_log)) => {{\"changed\": true}}\n"
        );
        let i = interpret(&text);
        let codes: Vec<&str> = i.hits.iter().map(|h| h.code.as_str()).collect();
        assert!(!codes.contains(&named.as_str()), "{codes:?}");
        // The same code in a failure's own words is still read.
        let said = format!("fatal: [mgmt-alpha-01]: FAILED! => {{\"msg\": \"{named} refusing to wire Spock: forward_origins\"}}");
        let codes: Vec<String> = interpret(&said)
            .hits
            .iter()
            .map(|h| h.code.clone())
            .collect();
        assert!(codes.contains(&named), "{codes:?}");
    }

    #[test]
    fn pattern_matches_anywhere_in_the_text() {
        let i = interpret("goatbuilder: deploy FAILED — log /tmp/x.log\n  fatal: [thor]: FAILED! => {\"msg\": \"Missing sudo password\"}");
        let codes: Vec<&str> = i.hits.iter().map(|h| h.code.as_str()).collect();
        assert!(codes.contains(&"GB-029"), "{codes:?}");
        assert!(codes.contains(&"X-ANSIBLE-002"), "{codes:?}");
        assert!(codes.contains(&"X-ANSIBLE-004"), "{codes:?}");
        assert!(!i.unrecognised);
    }

    #[test]
    fn passthrough_reports_inner_tool_before_outer_verb() {
        let text = "goatbuilder: GB-029: deploy FAILED — log /var/folders/x/goat-deploy-netvis.log\n\
                    zagros_dev_hosts | UNREACHABLE! => {\"changed\": false, \"msg\": \"Failed to connect to the host via ssh: goat@100.127.0.155: Permission denied (publickey).\", \"unreachable\": true}";
        let i = interpret(text);
        let codes: Vec<&str> = i.hits.iter().map(|h| h.code.as_str()).collect();
        assert!(codes.contains(&"GB-029"), "{codes:?}");
        assert!(codes.contains(&"X-ANSIBLE-001"), "{codes:?}");
        assert!(codes.contains(&"X-SSH-001"), "{codes:?}");
        let first_internal = codes.iter().position(|c| c.starts_with("GB-")).unwrap();
        let last_external = codes.iter().rposition(|c| c.starts_with("X-")).unwrap();
        assert!(last_external < first_internal, "innermost first: {codes:?}");
        assert_eq!(i.hits[0].layer, Layer::Pattern);
        assert!(i.hits.iter().find(|h| h.code == "GB-029").unwrap().layer == Layer::Code);
    }

    #[test]
    fn op_run_malformed_reference_is_catalogued() {
        let i = interpret("[ERROR] 2026/10/28 08:34:15 invalid secret reference 'op://vault/incomplete-item': too few '/': secret references should have at least vault, item and field specified");
        assert_eq!(i.hits[0].code, "X-OP-002");
        assert!(i.hits[0].entry.fixes.iter().any(|f| f.contains("env -u")));
    }

    /// ansible-preflight's refusal of an unresolved secret reference is its own
    /// error (GB-368), not the stale-checkout refusal (X-ANSIBLE-005) its
    /// `ansible-preflight: REFUSE` prefix used to make it read as.
    #[test]
    fn the_preflights_unresolved_reference_refusal_is_gb_368() {
        let text = "\nansible-preflight: GB-368 REFUSE — unresolved secret references in the environment:\n    SITE_PROXY_COOKIE\n\n  The play would render each one as a literal string (a container password,\n  an oauth2-proxy cookie secret). Run through the injector so they resolve:\n    ops/scripts/with-secrets ops/scripts/ansible-preflight.sh <args>\n  or unset any variable this play does not need.\n";
        let i = interpret(text);
        assert_eq!(
            i.hits.iter().map(|h| h.code.as_str()).collect::<Vec<_>>(),
            vec!["GB-368"]
        );
        assert_eq!(i.hits[0].layer, Layer::Code);
        assert!(
            i.hits[0]
                .entry
                .fixes
                .iter()
                .any(|f| f.contains("with-secrets")),
            "{:?}",
            i.hits[0].entry.fixes
        );
        // The preflight's other refusals still read as the stale checkout.
        let stale =
            interpret("ansible-preflight: REFUSE — local main is 2 commit(s) behind origin/main.");
        assert_eq!(stale.hits[0].code, "X-ANSIBLE-005");
    }

    /// A file of an assembled tree that differs from the overlay commit (a
    /// stand-up rendered it, or a hand edited it) is its own refusal (GB-607),
    /// whose fix is to commit it to the overlay: not the stale checkout
    /// (X-ANSIBLE-005) the preflight's following line used to make it read as.
    #[test]
    fn a_tree_edited_after_assembly_is_gb_607_not_a_stale_checkout() {
        let text = "fresh-source: GB-607 REFUSE — 1 file(s) this tree deploys from differ from overlay commit 0123456789ab (edited after assembly); refusing before any host is touched (contract C3).\n  changed or missing:\n    ops/ansible/inventory/doors-groupvars.ini\nansible-preflight: stopped — fresh-source refused above; its code names the fix. Bypass only with a reason: GOAT_SKIP_ANSIBLE_PREFLIGHT=1 <your command>\n";
        let i = interpret(text);
        let codes = i.hits.iter().map(|h| h.code.as_str()).collect::<Vec<_>>();
        assert_eq!(codes[0], "GB-607", "{codes:?}");
        assert!(!codes.contains(&"X-ANSIBLE-005"), "{codes:?}");
        assert!(
            i.hits[0].entry.fixes.iter().any(|f| f.contains("overlay")),
            "{:?}",
            i.hits[0].entry.fixes
        );
        assert!(
            !i.hits[0].entry.fixes.iter().any(|f| f.contains("pull")),
            "{:?}",
            i.hits[0].entry.fixes
        );
    }

    /// bash -u's own words when a command reads a variable that is not set:
    /// the one line a phase leaves when it stops before its program starts.
    #[test]
    fn bash_unbound_variable_is_gb_369() {
        let i = interpret("bash: line 1: OWNER_EMAIL: unbound variable\n");
        assert_eq!(
            i.hits.iter().map(|h| h.code.as_str()).collect::<Vec<_>>(),
            vec!["GB-369"]
        );
        assert_eq!(i.hits[0].layer, Layer::Pattern);
        assert!(
            i.hits[0].evidence.contains("OWNER_EMAIL"),
            "{}",
            i.hits[0].evidence
        );
        // The shell named by its path, and bash 3.2, which leaves out the line.
        for t in [
            "/bin/bash: line 1: OWNER_EMAIL: unbound variable\n",
            "bash: OWNER_EMAIL: unbound variable\n",
        ] {
            assert!(interpret(t).hits.iter().any(|h| h.code == "GB-369"), "{t}");
        }
    }

    /// A start-up file's own `unbound variable` is not the phase's command: a
    /// bash that sshd starts reads /etc/bash.bashrc, whose PS1 test under -u
    /// prints it on every phase, so whatever stopped the phase is what to read.
    #[test]
    fn a_start_up_files_unbound_variable_is_not_gb_369() {
        for rc in [
            "/etc/bash.bashrc: line 7: PS1: unbound variable",
            "/home/operator/.bashrc: line 3: PS1: unbound variable",
        ] {
            let text = format!("{rc}\n[ERROR]: Specified inventory, host pattern and/or --limit leaves us with no hosts to target.\n");
            let i = interpret(&text);
            assert!(
                !i.hits.iter().any(|h| h.code == "GB-369"),
                "{text}: {:?}",
                i.hits.iter().map(|h| h.code.as_str()).collect::<Vec<_>>()
            );
            // With the phase's own unbound variable beside it, that one is read.
            let both = format!("{rc}\nbash: line 1: OWNER_EMAIL: unbound variable\n");
            let i = interpret(&both);
            let h = i.hits.iter().find(|h| h.code == "GB-369").expect("GB-369");
            assert!(h.evidence.contains("OWNER_EMAIL"), "{}", h.evidence);
        }
    }

    /// A NetBird management 404 (a token that control plane does not know) is
    /// X-NETBIRD-003, never X-GH-001: the 404 did not come from GitHub, and
    /// GitHub's fix sends the reader to the wrong system (#1526).
    #[test]
    fn a_netbird_service_identity_404_is_not_github() {
        let text = "NetBird service identities: zagros (https://netbird.zagros.example.org), group_vars/zagros_hosts\n\
                    identity     required             service user   token variable        state\n\
                    peer-sync    yes: peer inventory  svc-peer-sync  NETBIRD_SYNC_TOKEN    UNVERIFIED, token does not authenticate (HTTP 404)\n\
                    \n\
                    FAIL: a required identity is missing or unverified. Create what is missing with\n  \
                    ops/scripts/netbird-service-identities.py zagros --mint\n";
        let i = interpret(text);
        let codes: Vec<&str> = i.hits.iter().map(|h| h.code.as_str()).collect();
        assert!(!codes.contains(&"X-GH-001"), "{codes:?}");
        assert_eq!(codes, vec!["X-NETBIRD-003"]);
        assert_eq!(i.hits[0].layer, Layer::Pattern);
        assert!(
            i.hits[0].evidence.contains("HTTP 404"),
            "{}",
            i.hits[0].evidence
        );
        assert!(
            i.hits[0]
                .entry
                .fixes
                .iter()
                .any(|f| f.contains("netbird-service-identities.py")),
            "{:?}",
            i.hits[0].entry.fixes
        );
    }

    /// The gh CLI's own 404 lines still read as X-GH-001.
    #[test]
    fn a_gh_cli_404_is_still_x_gh_001() {
        for t in [
            "HTTP 404: Not Found (https://api.github.com/repos/example-org/example-repo/releases/tags/v9.9.9)",
            "gh: Not Found (HTTP 404)",
            "GraphQL: Could not resolve to a Repository with the name 'example-org/example-repo'. (repository)",
        ] {
            let i = interpret(t);
            assert_eq!(i.hits.first().map(|h| h.code.as_str()), Some("X-GH-001"), "{t}: {:?}", i.hits.iter().map(|h| &h.code).collect::<Vec<_>>());
            assert_eq!(i.hits[0].layer, Layer::Pattern, "{t}");
        }
        // A bare 404 that names no GitHub is not GitHub's.
        assert!(!interpret("GET /api/groups: HTTP 404")
            .hits
            .iter()
            .any(|h| h.code == "X-GH-001"));
    }

    #[test]
    fn lexical_nearest_neighbour_hits_above_threshold() {
        let i = interpret(
            "ssh: the host refused the key, permission denied for publickey when connecting",
        );
        assert!(i.unrecognised);
        assert!(!i.hits.is_empty(), "expected a lexical neighbour");
        assert_eq!(i.hits[0].layer, Layer::Lexical);
        assert_eq!(
            i.hits[0].code,
            "X-SSH-001",
            "{:?}",
            i.hits.iter().map(|h| &h.code).collect::<Vec<_>>()
        );
    }

    #[test]
    fn lexical_miss_below_threshold_is_unrecognised_with_no_hits() {
        let i = interpret("zzqx vrbl plonk 9931 kettle drum");
        assert!(i.unrecognised);
        assert!(
            i.hits.is_empty(),
            "{:?}",
            i.hits.iter().map(|h| &h.code).collect::<Vec<_>>()
        );
        let s = render_human(&i, "goat");
        assert!(s.contains("not recognised"));
        assert!(s.contains("goat explain --report"));
    }

    #[test]
    fn coded_error_keeps_the_scripts_words_and_is_interpreted_by_its_code() {
        let e = coded(
            "GB-002",
            "unknown goatnet \"zagros-dev\"; known: [\"zagros\", \"zagros_dev\"]",
        );
        assert_eq!(
            e.to_string(),
            "unknown goatnet \"zagros-dev\"; known: [\"zagros\", \"zagros_dev\"]"
        );
        let i = interpret_coded(&e.code, &e.to_string());
        assert_eq!(
            i.hits.len(),
            1,
            "{:?}",
            i.hits.iter().map(|h| &h.code).collect::<Vec<_>>()
        );
        assert_eq!(i.hits[0].code, "GB-002");
        assert_eq!(i.hits[0].layer, Layer::Code);
        // The same words with no code in hand are still recognised, by pattern.
        let j = interpret(&e.to_string());
        assert_eq!(j.hits[0].code, "GB-002");
        assert_eq!(j.hits[0].layer, Layer::Pattern);
    }

    #[test]
    fn an_unpublished_recipient_key_is_recognised_from_goats_words() {
        // `goat access key` bails with this text (crates/goat-cli/src/cmd/access.rs);
        // no GoatError variant carries it, so the pattern is the only way in.
        let text = "recipient key for 0123456789abcdef0123456789abcdef is NOT published — \
                    no persisted recipient cert for this anchor";
        let i = interpret(text);
        assert_eq!(
            i.hits.iter().map(|h| h.code.as_str()).collect::<Vec<_>>(),
            vec!["E_RECIPIENT_KEY_UNPUBLISHED"]
        );
        assert_eq!(i.hits[0].layer, Layer::Pattern);
        // The success line matches no pattern (a lexical guess is all it can get).
        assert!(interpret("recipient key for 0123 is PUBLISHED").unrecognised);
    }

    #[test]
    fn every_locale_resolves_every_entry_without_a_raw_key() {
        let cat = catalog();
        let locs = locales();
        assert!(
            locs.contains(&"en".to_string()),
            "English is always a locale"
        );
        for tag in locs.iter().filter(|t| t.as_str() != "en") {
            let b = load_bundle(tag).unwrap_or_else(|| panic!("{tag}: catalog does not load"));
            for e in cat.codes() {
                let e = cat.get(e).unwrap();
                let out = render_entry_with(e, "", Some(&b));
                let id = ftl_id(&e.code);
                assert!(
                    !out.contains(&format!("{id}-")),
                    "{tag}/{}: a raw message id leaked into the render",
                    e.code
                );
                assert!(
                    out.contains(&e.code) && out.contains("fix:"),
                    "{tag}/{}: code and fix lines must survive",
                    e.code
                );
                for f in &e.fixes {
                    assert!(
                        out.contains(f.as_str()),
                        "{tag}/{}: a fix command must render verbatim",
                        e.code
                    );
                }
            }
        }
    }

    #[test]
    fn a_translated_entry_renders_bilingual_and_english_renders_plain() {
        let e = catalog().get("GB-002").unwrap();
        assert!(
            !render_entry_with(e, "", None).contains("(en: "),
            "English is never doubled"
        );
        if let Some(b) = load_bundle("fr") {
            let out = render_entry_with(e, "", Some(&b));
            assert!(
                out.contains(&format!("(en: {})", e.what)),
                "the binding English follows the localized line:\n{out}"
            );
        }
    }

    #[test]
    fn render_carries_what_why_fix_read() {
        let s = render_entry(explain("GB-007").unwrap(), "");
        for k in ["what:", "why:", "fix:", "read:", "op run"] {
            assert!(s.contains(k), "missing {k} in {s}");
        }
        let j = serde_json::to_string(&interpret("GB-007: NOT SET: X")).unwrap();
        assert!(j.contains("\"schema\":\"goat-errors.interpretation/v1\""));
    }

    /// `explain <code> -o json` is a document a program reads, so it carries its
    /// version like every other (docs/design/goatbuilder-output.md): the entry's
    /// fields, unchanged, after `schema`.
    #[test]
    fn an_entry_document_carries_its_version_and_every_field() {
        let e = explain("GB-017").unwrap();
        let doc: serde_json::Value = serde_json::to_value(entry_document(e)).unwrap();
        assert_eq!(doc["schema"], "goat-errors.entry/v1");
        let bare: serde_json::Value = serde_json::to_value(e).unwrap();
        for (k, v) in bare.as_object().unwrap() {
            assert_eq!(&doc[k], v, "{k}");
        }
        assert_eq!(
            doc.as_object().unwrap().len(),
            bare.as_object().unwrap().len() + 1
        );
        let text = serde_json::to_string_pretty(&entry_document(e)).unwrap();
        assert!(
            text.starts_with("{\n  \"schema\": \"goat-errors.entry/v1\",\n  \"code\": \"GB-017\""),
            "{text}"
        );
    }
}
