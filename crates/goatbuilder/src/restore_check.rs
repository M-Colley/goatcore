//! `goatbuilder restore-check <PATH> --kind files`: the check an eviction
//! rebuild runs on a restored object or file store before loading it, so that
//! the restore carries data only (ADR 1319 decision 9,
//! docs/design/phoenix-restore-check.md).
//!
//! It walks a directory (or reads one file) and refuses, naming each path:
//! executables and scripts (ELF, Mach-O and PE headers, a `#!` line); PEM or
//! OpenSSH private keys and certificates; SSH public keys and `authorized_keys`
//! files; container images (an OCI layout, and any tar, zip or other archive
//! it cannot look inside); systemd units; cron entries; and anything that is
//! not a plain file or directory (a symbolic link, a device, a pipe), or that
//! is setuid or setgid. A gzip file is read through: its content is checked
//! as if it were the file. A file that cannot be read cannot be shown to be
//! data, so it is refused too.
//!
//! The check passes only when nothing is refused; otherwise it refuses with
//! GB-674. `--json` prints one canonical (RFC 8785) `goat-restore-check/v1`
//! object for the import's validation record.

use std::fs;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use anyhow::Result;
use regex::bytes::Regex;
use serde_json::{json, Value};

use crate::{extract, Check, Report, EXIT_REFUSED};

pub const SCHEMA: &str = "goat-restore-check/v1";
const REFUSED: &str = "GB-674";
/// How much of a file is read at a time.
const CHUNK: usize = 64 * 1024;
/// Bytes kept from the previous chunk, so a marker split across two chunks is
/// still found. Longer than any pattern below can match.
const OVERLAP: usize = 256;
/// How deep gzip is read through (a gzip inside a gzip is read once more).
const GZIP_DEPTH: u32 = 2;
const UNPACK: &str = ", which is not looked inside: unpack it into the restore and check again";

pub struct Options<'a> {
    pub path: &'a Path,
    pub kind: &'a str,
    pub json: bool,
    /// The table's colour choice, or None when stdout carries a document.
    pub table: Option<crate::output::ColorChoice>,
}

/// One refused path and why.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Finding {
    pub path: String,
    pub why: String,
}

/// What the walk saw.
#[derive(Debug, Default)]
pub struct Walk {
    pub files: u64,
    pub bytes: u64,
    pub refused: Vec<Finding>,
}

/// Content patterns that may appear anywhere in a file.
fn patterns() -> &'static [(Regex, &'static str)] {
    static P: OnceLock<Vec<(Regex, &'static str)>> = OnceLock::new();
    P.get_or_init(|| {
        let r = |s: &str| Regex::new(s).expect("static regex");
        vec![
            (
                r(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----"),
                "a PEM or OpenSSH private key",
            ),
            (
                r(r"-----BEGIN [A-Z0-9 ]{0,20}CERTIFICATE-----"),
                "a PEM certificate",
            ),
            (
                r(r"[a-z0-9-]{3,40}-cert-v01@openssh\.com"),
                "an OpenSSH certificate",
            ),
            (
                r(r"(?:^|[\s,;\x22'])(?:ssh-(?:rsa|dss|ed25519)|ecdsa-sha2-nistp(?:256|384|521)|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com) AAAA[0-9A-Za-z+/]{16}"),
                "an SSH public key (authorized_keys material)",
            ),
            (
                r(r"(?m)^[ \t]*Exec(?:Start|StartPre|StartPost|Condition|Stop|StopPost|Reload)="),
                "a systemd unit (an Exec line)",
            ),
            (
                r(r"(?m)^@(?:reboot|yearly|annually|monthly|weekly|daily|hourly|midnight)[ \t]"),
                "a cron entry",
            ),
        ]
    })
}

/// What a file's first bytes say it is, when that is not data. `None` for
/// data; gzip is reported by `is_gzip` and read through by the caller.
fn magic(head: &[u8]) -> Option<String> {
    let starts = |m: &[u8]| head.starts_with(m);
    if starts(b"\x7fELF") {
        return Some("an ELF executable or library".into());
    }
    for m in [
        &b"\xfe\xed\xfa\xce"[..],
        b"\xfe\xed\xfa\xcf",
        b"\xce\xfa\xed\xfe",
        b"\xcf\xfa\xed\xfe",
        b"\xca\xfe\xba\xbe",
        b"\xbe\xba\xfe\xca",
    ] {
        if starts(m) {
            return Some("a Mach-O executable or library".into());
        }
    }
    if starts(b"MZ") && head.len() >= 0x40 {
        let at = u32::from_le_bytes([head[0x3c], head[0x3d], head[0x3e], head[0x3f]]) as usize;
        if head.get(at..at + 4) == Some(b"PE\0\0") {
            return Some("a PE (Windows) executable or library".into());
        }
    }
    if starts(b"\xac\xed\x00\x05") {
        return Some("Java serialized objects, which run code when loaded".into());
    }
    if head.len() >= 2 && head[0] == 0x80 && (2..=5).contains(&head[1]) {
        return Some("a Python pickle, which runs code when loaded".into());
    }
    if starts(b"#!") {
        return Some("a script (a #! line)".into());
    }
    if head.get(257..262) == Some(b"ustar") {
        return Some(format!("a tar archive{UNPACK}"));
    }
    for (m, what) in [
        (&b"PK\x03\x04"[..], "a zip archive"),
        (b"\xfd7zXZ\x00", "an xz archive"),
        (b"\x28\xb5\x2f\xfd", "a zstd archive"),
        (b"7z\xbc\xaf\x27\x1c", "a 7z archive"),
        (b"BZh", "a bzip2 archive"),
    ] {
        if starts(m) {
            return Some(format!("{what}{UNPACK}"));
        }
    }
    None
}

fn is_gzip(head: &[u8]) -> bool {
    head.starts_with(b"\x1f\x8b")
}

/// What a path's name says it is, when that is not data.
fn by_name(rel: &Path) -> Option<&'static str> {
    let name = rel.file_name().and_then(|n| n.to_str()).unwrap_or("");
    if matches!(name, "authorized_keys" | "authorized_keys2") {
        return Some("an SSH authorized_keys file");
    }
    if name == "oci-layout" {
        return Some("a container image (an OCI image layout)");
    }
    if matches!(name, "crontab" | "anacrontab")
        || rel.components().any(|c| {
            matches!(
                c.as_os_str().to_str(),
                Some(
                    "cron.d"
                        | "cron.hourly"
                        | "cron.daily"
                        | "cron.weekly"
                        | "cron.monthly"
                        | "crontabs"
                )
            )
        })
    {
        return Some("a cron entry (by its name or directory)");
    }
    const UNITS: [&str; 10] = [
        ".service",
        ".socket",
        ".timer",
        ".path",
        ".mount",
        ".automount",
        ".swap",
        ".target",
        ".slice",
        ".scope",
    ];
    if UNITS
        .iter()
        .any(|s| name.ends_with(s) && name.len() > s.len())
    {
        return Some("a systemd unit (by its name)");
    }
    None
}

/// Every reason a stream's content is not data, each once, in the order found.
fn scan(r: &mut dyn Read, depth: u32) -> io::Result<Vec<String>> {
    let mut found: Vec<String> = Vec::new();
    let add = |w: &str, found: &mut Vec<String>| {
        if !found.iter().any(|f| f == w) {
            found.push(w.to_string());
        }
    };
    let mut buf = vec![0u8; CHUNK];
    // The first chunk decides the file's kind from its header.
    let mut head = Vec::with_capacity(CHUNK);
    while head.len() < CHUNK {
        let n = r.read(&mut buf[..CHUNK - head.len()])?;
        if n == 0 {
            break;
        }
        head.extend_from_slice(&buf[..n]);
    }
    if is_gzip(&head) {
        if depth == 0 {
            add("gzip nested deeper than is read through", &mut found);
            return Ok(found);
        }
        let mut inner = flate2::read::MultiGzDecoder::new(io::Cursor::new(head).chain(r));
        return scan(&mut inner, depth - 1);
    }
    if let Some(w) = magic(&head) {
        add(&w, &mut found);
    }
    let mut window = head;
    loop {
        for (re, w) in patterns() {
            if re.is_match(&window) {
                add(w, &mut found);
            }
        }
        let keep = window.len().saturating_sub(OVERLAP);
        window.drain(..keep);
        let n = r.read(&mut buf)?;
        if n == 0 {
            break;
        }
        window.extend_from_slice(&buf[..n]);
    }
    Ok(found)
}

fn shown(rel: &Path) -> String {
    let s = rel.to_string_lossy();
    if s.is_empty() {
        ".".into()
    } else {
        s.into_owned()
    }
}

fn refuse(w: &mut Walk, rel: &Path, why: impl Into<String>) {
    w.refused.push(Finding {
        path: shown(rel),
        why: why.into(),
    });
}

fn file(w: &mut Walk, abs: &Path, rel: &Path, meta: &fs::Metadata) {
    w.files += 1;
    w.bytes += meta.len();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = meta.permissions().mode();
        if mode & 0o4000 != 0 {
            refuse(w, rel, "setuid");
        }
        if mode & 0o2000 != 0 {
            refuse(w, rel, "setgid");
        }
        if mode & 0o111 != 0 {
            refuse(w, rel, "an executable mode bit");
        }
    }
    if let Some(why) = by_name(rel) {
        refuse(w, rel, why);
    }
    match fs::File::open(abs).and_then(|mut f| scan(&mut f, GZIP_DEPTH)) {
        Ok(found) => {
            for why in found {
                refuse(w, rel, why);
            }
        }
        Err(e) => refuse(
            w,
            rel,
            format!("could not be read, so cannot be shown to be data: {e}"),
        ),
    }
}

fn walk(w: &mut Walk, root: &Path, rel: &Path) {
    let abs = root.join(rel);
    let meta = match fs::symlink_metadata(&abs) {
        Ok(m) => m,
        Err(e) => {
            return refuse(
                w,
                rel,
                format!("could not be read, so cannot be shown to be data: {e}"),
            )
        }
    };
    let t = meta.file_type();
    if t.is_symlink() {
        return refuse(w, rel, "a symbolic link");
    }
    if t.is_file() {
        return file(w, &abs, rel, &meta);
    }
    if !t.is_dir() {
        return refuse(
            w,
            rel,
            "not a plain file or directory (a device, pipe or socket)",
        );
    }
    // An entry the listing cannot return leaves the directory unchecked, so
    // the directory is refused, as an unreadable one is.
    let mut names: Vec<PathBuf> = match fs::read_dir(&abs).and_then(|it| {
        it.map(|e| e.map(|e| PathBuf::from(e.file_name())))
            .collect()
    }) {
        Ok(names) => names,
        Err(e) => {
            return refuse(
                w,
                rel,
                format!("could not be read, so cannot be shown to be data: {e}"),
            )
        }
    };
    names.sort();
    for n in names {
        walk(w, root, &rel.join(n));
    }
}

/// Walk `path`: a directory, or one file.
pub fn check_files(path: &Path) -> Walk {
    let mut w = Walk::default();
    match fs::symlink_metadata(path) {
        Ok(m) if m.is_file() => {
            let rel = PathBuf::from(path.file_name().unwrap_or_default());
            file(&mut w, path, &rel, &m);
        }
        _ => walk(&mut w, path, Path::new("")),
    }
    w
}

/// The `goat-restore-check/v1` object.
pub fn document(kind: &str, w: &Walk) -> Value {
    json!({
        "schema": SCHEMA,
        "kind": kind,
        "files": w.files,
        "bytes": w.bytes,
        "refused": w.refused.iter().map(|f| json!({"path": f.path, "why": f.why})).collect::<Vec<_>>(),
        "passed": w.refused.is_empty(),
    })
}

/// "1 path", "2 paths".
fn count(n: u64, what: &str) -> String {
    format!("{n} {what}{}", if n == 1 { "" } else { "s" })
}

fn refusal(w: &Walk) -> Option<anyhow::Error> {
    (!w.refused.is_empty()).then(|| {
        let mut paths: Vec<&str> = w.refused.iter().map(|f| f.path.as_str()).collect();
        paths.dedup();
        goat_errors::coded(
            REFUSED,
            format!(
                "the restore holds something other than data: {} refused, {} read ({}). In an eviction rebuild a restore is loaded only when it holds data only (ADR 1319 decision 9)",
                count(paths.len() as u64, "path"),
                count(w.files, "file"),
                paths.join(", ")
            ),
        )
        .into()
    })
}

fn checks(w: &Walk) -> Vec<Check> {
    if w.refused.is_empty() {
        return vec![Check {
            name: "data only".into(),
            ok: true,
            detail: format!("{} files, {} bytes: nothing but data", w.files, w.bytes),
            fix: None,
        }];
    }
    w.refused
        .iter()
        .map(|f| Check {
            name: f.path.clone(),
            ok: false,
            detail: f.why.clone(),
            fix: None,
        })
        .collect()
}

/// Archive entry types that carry data or the shape of a table, and nothing
/// that runs. Every other entry type is refused.
const PG_ALLOWED: &[&str] = &[
    "TABLE",
    "TABLE DATA",
    "SEQUENCE",
    "SEQUENCE OWNED BY",
    "SEQUENCE SET",
    "CONSTRAINT",
    "FK CONSTRAINT",
    "INDEX",
    "DEFAULT",
    "SCHEMA",
    "COMMENT",
    "ENCODING",
    "STDSTRINGS",
    "SEARCHPATH",
    "TYPE",
    "DOMAIN",
];

/// Entry types of more than one word, or not in PG_ALLOWED. The longest type
/// a line starts with is taken, so "TABLE DATA" is not read
/// as "TABLE" with a schema called DATA.
const PG_DESCS: &[&str] = &[
    "MATERIALIZED VIEW DATA",
    "TABLE ATTACH",
    "INDEX ATTACH",
    "SEQUENCE OWNED BY",
    "PUBLICATION TABLES IN SCHEMA",
    "PUBLICATION TABLE",
    "MATERIALIZED VIEW",
    "FOREIGN DATA WRAPPER",
    "FOREIGN TABLE",
    "TEXT SEARCH CONFIGURATION",
    "TEXT SEARCH DICTIONARY",
    "TEXT SEARCH PARSER",
    "TEXT SEARCH TEMPLATE",
    "EVENT TRIGGER",
    "FK CONSTRAINT",
    "DEFAULT ACL",
    "SEQUENCE SET",
    "SERVER",
    "USER MAPPING",
    "SUBSCRIPTION",
    "PUBLICATION",
    "TABLE DATA",
    "BLOB DATA",
    "LARGE OBJECT",
    "BLOBS",
    "BLOB",
    "OPERATOR",
    "CONVERSION",
    "COLLATION",
    "AGGREGATE",
    "PROCEDURE",
    "FUNCTION",
    "TRIGGER",
    "POLICY",
    "RULE",
    "EXTENSION",
];

/// The identity tables ADR 1319 decision 9 names: Kratos, NetBird, Hydra and
/// the portal registry. Their rows come back only through the comb. Matched by
/// table name in any schema.
const PG_IDENTITY_TABLES: &[&str] = &[
    "identities",
    "identity_credentials",
    "users",
    "peers",
    "setup_keys",
    "hydra_client",
    "hydra_jwk",
    "hydra_oauth2_trusted_jwt_bearer_issuer",
    "slots",
    "slot_leaves",
    "goat_revocations",
];

/// One entry of a `pg_restore --list`: its type, schema and name.
#[derive(Debug, PartialEq, Eq)]
struct PgEntry {
    desc: String,
    schema: String,
    name: String,
}

/// Parse one line of `pg_restore --list`: `<id>; <tableoid> <oid> <TYPE>
/// <schema> <name...> <owner>`. Comment and empty lines are None.
fn pg_entry(line: &str) -> Option<PgEntry> {
    // The end is kept: an entry without an owner ends in a space.
    let line = line.trim_start().trim_end_matches(['\r', '\n']);
    if line.trim().is_empty() || line.starts_with(';') {
        return None;
    }
    let (_, rest) = line.split_once("; ")?;
    let mut w = rest.splitn(3, ' ');
    let (_, _, rest) = (w.next()?, w.next()?, w.next()?);
    let desc = PG_DESCS
        .iter()
        .chain(PG_ALLOWED.iter())
        .filter(|d| rest == **d || rest.starts_with(&format!("{d} ")))
        .max_by_key(|d| d.len())
        .map(|d| d.to_string())
        .unwrap_or_else(|| rest.split(' ').next().unwrap_or("").to_string());
    // `<schema> <name...> <owner>`; the owner may be empty, and a name may
    // hold spaces (a function's argument list).
    let tail: Vec<&str> = rest[desc.len()..]
        .trim_start_matches(' ')
        .split(' ')
        .collect();
    let (schema, name) = match tail.len() {
        0 | 1 => ("-".to_string(), tail.join(" ")),
        n => (tail[0].to_string(), tail[1..n - 1].join(" ")),
    };
    Some(PgEntry { desc, schema, name })
}

/// Every refused entry of a listing, as (path, why).
fn pg_refusals(listing: &str) -> (u64, Vec<(String, String)>) {
    let mut n = 0;
    let mut out = Vec::new();
    for e in listing.lines().filter_map(pg_entry) {
        n += 1;
        let path = if e.schema == "-" {
            format!("{} {}", e.desc, e.name)
        } else {
            format!("{} {}.{}", e.desc, e.schema, e.name)
        };
        if !PG_ALLOWED.contains(&e.desc.as_str()) {
            out.push((path, format!("a {} entry, which is not data", e.desc)));
        } else if matches!(e.desc.as_str(), "TABLE" | "TABLE DATA")
            && PG_IDENTITY_TABLES.contains(&e.name.as_str())
        {
            out.push((
                path,
                "an identity table, whose rows come back only through the comb (ADR 1319 decision 9)".into(),
            ));
        }
    }
    (n, out)
}

/// Session settings pg_dump writes at the top of its script.
const PG_SETTINGS: &[&str] = &[
    "statement_timeout",
    "lock_timeout",
    "idle_in_transaction_session_timeout",
    "transaction_timeout",
    "client_encoding",
    "standard_conforming_strings",
    "check_function_bodies",
    "xmloption",
    "client_min_messages",
    "row_security",
    "default_tablespace",
    "default_table_access_method",
    "default_with_oids",
];

/// Names that may stand before a `(` in a statement: type modifiers
/// (`numeric(10,2)`), and the functions a table of data needs for its
/// defaults and sequences. Any other call is refused, since a function called
/// by a default, a check or an index runs when the restore loads.
const PG_CALLS: &[&str] = &[
    "varchar",
    "varying",
    "character",
    "char",
    "bpchar",
    "numeric",
    "decimal",
    "timestamp",
    "timestamptz",
    "time",
    "timetz",
    "interval",
    "bit",
    "varbit",
    "float",
    "nextval",
    "now",
    "gen_random_uuid",
];

/// Words pg_dump writes before a `(` that is not a call: key and index
/// column lists, an enum's labels, a type's attributes, storage options,
/// index methods, and the keywords before a parenthesised expression (whose
/// own calls are still checked).
const PG_PAREN_WORDS: &[&str] = &[
    "key", "unique", "enum", "as", "default", "with", "where", "and", "or", "not", "include",
    "btree", "hash", "gist", "gin", "brin", "spgist",
];

/// The statement shapes pg_dump writes for tables and their rows. A statement
/// of any other shape is refused.
fn pg_statement_shapes() -> &'static [Regex] {
    static P: OnceLock<Vec<Regex>> = OnceLock::new();
    P.get_or_init(|| {
        let id = r#"(?:[A-Za-z_][A-Za-z0-9_$]*|q)"#;
        let name = format!(r"{id}(?:\.{id})?");
        let alter = format!(r"(?s)^ALTER TABLE (?:ONLY )?{name} ");
        [
            format!(r"(?s)^CREATE SCHEMA {id}$"),
            format!(r"(?s)^CREATE (?:UNLOGGED )?TABLE {name} \(.*\)$"),
            format!(r"(?s)^CREATE SEQUENCE {name}(?: AS [a-z]+)?(?: (?:START WITH|INCREMENT BY|MINVALUE|MAXVALUE|CACHE) -?\d+| NO MINVALUE| NO MAXVALUE| NO CYCLE| CYCLE)*$"),
            format!(r"(?s)^ALTER SEQUENCE {name} OWNED BY {name}\.{id}$"),
            format!(r"{alter}ALTER COLUMN {id} SET DEFAULT .*$"),
            format!(r"{alter}ADD CONSTRAINT {id} (?:PRIMARY KEY|UNIQUE|FOREIGN KEY) .*$"),
            format!(r"(?s)^CREATE (?:UNIQUE )?INDEX {id} ON (?:ONLY )?{name} USING [a-z]+ \(.*\)$"),
            r"(?s)^COMMENT ON (?:TABLE|COLUMN|SCHEMA|SEQUENCE|INDEX|TYPE|DOMAIN|CONSTRAINT) .* IS ''$".to_string(),
            format!(r"(?s)^CREATE TYPE {name} AS (?:ENUM )?\(.*\)$"),
            format!(r"(?s)^CREATE DOMAIN {name} AS .*$"),
            format!(r"(?s)^COPY {name} \([^()]*\) FROM stdin$"),
            r"^SELECT pg_catalog\.setval\('', \d+, (?:true|false)\)$".to_string(),
            r"^SELECT pg_catalog\.set_config\('', '', false\)$".to_string(),
        ]
        .iter()
        .map(|s| Regex::new(s).expect("static regex"))
        .collect()
    })
}

/// Why one statement of a rendered pg_dump script is not data, or None.
/// `s` has its string literals emptied (`''`) and its quoted identifiers
/// replaced by `q`, so neither can hide or fake a keyword or a call.
fn pg_statement_refusal(s: &str, raw: &str) -> Option<String> {
    static CALL: OnceLock<Regex> = OnceLock::new();
    static WORD: OnceLock<Regex> = OnceLock::new();
    static HEAD: OnceLock<Regex> = OnceLock::new();
    // A name followed by `(`, with or without space between (Postgres takes
    // both), and whether REFERENCES stands before it (a column list).
    let call = CALL.get_or_init(|| {
        Regex::new(
            r"(REFERENCES\s+)?([A-Za-z_][A-Za-z0-9_$]*(?:\.[A-Za-z_][A-Za-z0-9_$]*)?|q)\s*\(",
        )
        .expect("static regex")
    });
    let word = WORD
        .get_or_init(|| Regex::new(r"(?i)\b(CHECK|GENERATED|PROGRAM)\b").expect("static regex"));
    // The table a CREATE TABLE or COPY names stands before its column list.
    let head = HEAD.get_or_init(|| {
        Regex::new(r"^(?:CREATE (?:UNLOGGED )?TABLE|COPY) \S+ ").expect("static regex")
    });
    if let Some(set) = raw.strip_prefix("SET ") {
        let mut w = set.splitn(2, '=');
        let name = w.next().unwrap_or("").trim();
        let value = w.next().unwrap_or("").trim();
        if !PG_SETTINGS.contains(&name) {
            return Some(format!("sets {name}, which a data dump does not"));
        }
        // Off, the server reads a backslash before a quote as an escape and
        // the split would no longer see the statements the server sees.
        if name == "standard_conforming_strings" && value != "on" {
            return Some(format!(
                "sets standard_conforming_strings = {value}; only on is read"
            ));
        }
        return None;
    }
    if s.starts_with("SELECT pg_catalog.set_config(") {
        return (raw != "SELECT pg_catalog.set_config('search_path', '', false)")
            .then(|| "a set_config other than pg_dump's empty search_path".into());
    }
    if !pg_statement_shapes()
        .iter()
        .any(|r| r.is_match(s.as_bytes()))
    {
        return Some("a statement that is not one of the table, row or sequence statements pg_dump writes for data".into());
    }
    if let Some(m) = word.find(s.as_bytes()) {
        return Some(format!(
            "holds {}, which runs code when the restore loads",
            String::from_utf8_lossy(m.as_bytes()).to_uppercase()
        ));
    }
    if s.starts_with("SELECT pg_catalog.setval(") {
        return None;
    }
    let body = match head.find(s.as_bytes()) {
        Some(m) => &s[m.end()..],
        None => s,
    };
    for c in call.captures_iter(body.as_bytes()) {
        if c.get(1).is_some() {
            continue;
        }
        let f = String::from_utf8_lossy(&c[2]).to_lowercase();
        let last = f.rsplit('.').next().unwrap_or("");
        let bare = f == last;
        let ours = bare || f.starts_with("pg_catalog.");
        if (ours && PG_CALLS.contains(&last)) || (bare && PG_PAREN_WORDS.contains(&last)) {
            continue;
        }
        return Some(format!("calls {f}(), which runs when the restore loads"));
    }
    None
}

/// Split a pg_dump script into statements, with string literals emptied,
/// quoted identifiers replaced by `q`, comments dropped and COPY data skipped.
/// Refuses (Err) a dollar-quoted body, which a data dump never holds.
#[derive(Default)]
struct PgSplit {
    stmt: String,
    /// The statement as written, strings kept, for the few checks that read a
    /// literal (a setting's value, set_config's arguments).
    raw: String,
    quote: Option<char>,
    in_copy: bool,
    /// Each statement: (masked, raw), whitespace collapsed.
    out: Vec<(String, String)>,
}

impl PgSplit {
    fn line(&mut self, line: &str) -> Result<(), String> {
        if self.in_copy {
            if line == "\\." {
                self.in_copy = false;
            }
            return Ok(());
        }
        let collapse = |t: &str| t.split_whitespace().collect::<Vec<_>>().join(" ");
        let mut chars = line.chars().peekable();
        while let Some(c) = chars.next() {
            match self.quote {
                Some(q) => {
                    self.raw.push(c);
                    // With standard_conforming_strings on (the only value
                    // allowed) a backslash is literal; pg_dump writes none in a
                    // definition, and refusing it keeps the split and the
                    // server reading quotes alike.
                    if q == '\'' && c == '\\' {
                        return Err("a backslash inside a string, which could hide a quote".into());
                    }
                    if c == q {
                        if chars.peek() == Some(&q) {
                            chars.next();
                            self.raw.push(q);
                        } else {
                            self.quote = None;
                            self.stmt.push_str(if q == '\'' { "'" } else { "q" });
                        }
                    }
                }
                None => match c {
                    '\'' => {
                        // An E'' string's backslashes could hide a quote; refuse.
                        if self.stmt.ends_with(['E', 'e']) {
                            return Err("an escaped string (E'...'), which pg_dump does not write for data".into());
                        }
                        self.quote = Some('\'');
                        self.stmt.push('\'');
                        self.raw.push(c);
                    }
                    '"' => {
                        self.quote = Some('"');
                        self.raw.push(c);
                    }
                    '$' => return Err("a dollar-quoted body, which only code has".into()),
                    '/' if chars.peek() == Some(&'*') => {
                        return Err("a block comment, which pg_dump does not write and which could hide a quote".into())
                    }
                    '-' if chars.peek() == Some(&'-') => break,
                    ';' => {
                        let (s, r) = (collapse(&self.stmt), collapse(&self.raw));
                        self.stmt.clear();
                        self.raw.clear();
                        if !s.is_empty() {
                            if s.starts_with("COPY ") && s.ends_with(" FROM stdin") {
                                self.in_copy = true;
                            }
                            self.out.push((s, r));
                        }
                        if self.in_copy {
                            return Ok(());
                        }
                    }
                    _ => {
                        self.stmt.push(c);
                        self.raw.push(c);
                    }
                },
            }
        }
        // A line break between words is a space; inside a string literal it is
        // part of the literal.
        if self.quote.is_none() {
            self.stmt.push(' ');
            self.raw.push(' ');
        } else {
            self.raw.push('\n');
        }
        Ok(())
    }
}

/// Every refused statement of a rendered pg_dump script, as (path, why):
/// the script is the SQL pg_restore would run, whatever the archive's labels
/// say.
fn pg_script_refusals(script: impl io::BufRead) -> io::Result<Vec<(String, String)>> {
    let mut split = PgSplit::default();
    let mut out = Vec::new();
    let mut n = 0usize;
    let mut stopped = false;
    for line in script.lines() {
        let line = line?;
        // After a refusal that stops the split, the rest is read and dropped,
        // so pg_restore is never left blocked on a full pipe.
        if stopped {
            continue;
        }
        if let Err(why) = split.line(&line) {
            out.push((format!("SQL statement {}", n + split.out.len() + 1), why));
            stopped = true;
            continue;
        }
        for (s, raw) in split.out.drain(..) {
            n += 1;
            if let Some(why) = pg_statement_refusal(&s, &raw) {
                let shown: String = s.chars().take(60).collect();
                out.push((format!("SQL statement {n} ({shown})"), why));
            }
        }
    }
    if !stopped && (split.quote.is_some() || split.in_copy || !split.stmt.trim().is_empty()) {
        out.push((
            "SQL script".into(),
            "ends inside a statement, a string or COPY data".into(),
        ));
    }
    Ok(out)
}

/// Render the archive's script with pg_restore and refuse each statement that
/// is not data, streaming it (a dump's rows can be large).
fn pg_script(path: &Path, w: &mut Walk) -> Result<(), String> {
    let mut child = crate::runner::Cmd::new("pg_restore")
        .args(["--no-owner", "--no-privileges"])
        .arg(path)
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| {
            format!("pg_restore could not be started, so the archive cannot be checked: {e}")
        })?;
    let stdout = child.stdout.take().ok_or("pg_restore gave no output")?;
    let refused = pg_script_refusals(io::BufReader::new(stdout))
        .map_err(|e| format!("pg_restore's script could not be read: {e}"))?;
    let out = child
        .wait_with_output()
        .map_err(|e| format!("pg_restore did not finish: {e}"))?;
    if !out.status.success() {
        return Err(format!(
            "pg_restore could not write the archive's script, so it cannot be shown to be data: {}",
            String::from_utf8_lossy(&out.stderr).trim()
        ));
    }
    for (path, why) in refused {
        w.refused.push(Finding { path, why });
    }
    Ok(())
}

/// Check a pg_dump archive (custom format, or a directory-format dump): it
/// must be listable by `pg_restore --list`, and every entry must be data.
pub fn check_postgres(path: &Path) -> Walk {
    let mut w = Walk::default();
    let rel = PathBuf::from(path.file_name().unwrap_or_default());
    let meta = match fs::metadata(path) {
        Ok(m) => m,
        Err(e) => {
            refuse(
                &mut w,
                &rel,
                format!("could not be read, so cannot be shown to be data: {e}"),
            );
            return w;
        }
    };
    w.files = 1;
    w.bytes = meta.len();
    let archive = if meta.is_dir() {
        path.join("toc.dat")
    } else {
        path.to_path_buf()
    };
    let mut head = [0u8; 5];
    let is_archive = fs::File::open(&archive)
        .and_then(|mut f| f.read_exact(&mut head))
        .is_ok()
        && &head == b"PGDMP";
    if !is_archive {
        refuse(
            &mut w,
            &rel,
            "not a pg_dump custom-format or directory-format archive: a plain SQL dump can run anything when loaded, so it is refused; make the dump with pg_dump -Fc",
        );
        return w;
    }
    let out = crate::runner::Cmd::new("pg_restore")
        .arg("--list")
        .arg(path)
        .output();
    match out {
        Ok(o) if o.status.success() => {
            let (_, refused) = pg_refusals(&String::from_utf8_lossy(&o.stdout));
            for (p, why) in refused {
                w.refused.push(Finding { path: p, why });
            }
            // The labels come from the archive too: check the SQL pg_restore
            // would run. With no database it writes the script and runs nothing.
            if let Err(why) = pg_script(path, &mut w) {
                refuse(&mut w, &rel, why);
            }
        }
        Ok(o) => refuse(
            &mut w,
            &rel,
            format!(
                "pg_restore --list could not list it, so it cannot be shown to be data: {}",
                String::from_utf8_lossy(&o.stderr).trim()
            ),
        ),
        Err(e) => refuse(
            &mut w,
            &rel,
            format!("pg_restore could not be started, so the archive cannot be checked: {e}"),
        ),
    }
    w
}

pub fn run(o: &Options) -> Result<Report> {
    if fs::symlink_metadata(o.path).is_err() {
        return Err(goat_errors::coded(
            "GB-242",
            format!("restore-check: {} does not exist", o.path.display()),
        )
        .into());
    }
    let w = match o.kind {
        "postgres" => check_postgres(o.path),
        _ => check_files(o.path),
    };
    if o.json {
        println!("{}", extract::canonical(&document(o.kind, &w))?);
    }
    let shown = if o.json { Vec::new() } else { checks(&w) };
    match refusal(&w) {
        None => Ok(Report::new("restore-check", shown, EXIT_REFUSED)),
        Some(e) => {
            if let (false, Some(color)) = (o.json, o.table) {
                let r = Report::new("restore-check", shown, EXIT_REFUSED);
                println!(
                    "{}",
                    crate::output::render(&r, crate::OutputFormat::Table, color)
                );
            }
            Err(e)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    fn put(root: &Path, rel: &str, bytes: &[u8]) {
        let f = root.join(rel);
        fs::create_dir_all(f.parent().unwrap()).unwrap();
        fs::write(f, bytes).unwrap();
    }

    fn gz(bytes: &[u8]) -> Vec<u8> {
        let mut e = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
        e.write_all(bytes).unwrap();
        e.finish().unwrap()
    }

    fn why(w: &Walk, path: &str) -> Vec<String> {
        w.refused
            .iter()
            .filter(|f| f.path == path)
            .map(|f| f.why.clone())
            .collect()
    }

    fn pe() -> Vec<u8> {
        let mut b = vec![0u8; 0x100];
        b[0] = b'M';
        b[1] = b'Z';
        b[0x3c] = 0x80;
        b[0x80..0x84].copy_from_slice(b"PE\0\0");
        b
    }

    fn tar_header() -> Vec<u8> {
        let mut b = vec![0u8; 1024];
        b[..8].copy_from_slice(b"data.csv");
        b[257..263].copy_from_slice(b"ustar\0");
        b
    }

    /// A tree of CSV, JSON, Parquet-like bytes and gzip'd CSV passes.
    #[test]
    fn data_passes() {
        let t = tempfile::tempdir().unwrap();
        put(t.path(), "a/rows.csv", b"id,name\n1,ana\n2,ben\n");
        put(
            t.path(),
            "a/b/doc.json",
            br#"{"k":"v","note":"MZ is two letters"}"#,
        );
        put(
            t.path(),
            "p/part-0.parquet",
            b"PAR1\x15\x00\x15\x1c\x15\x1cPAR1",
        );
        put(t.path(), "rows.csv.gz", &gz(b"id\n1\n"));
        put(t.path(), "MZ.txt", b"MZ but no PE header");
        let w = check_files(t.path());
        assert!(w.refused.is_empty(), "{:?}", w.refused);
        assert_eq!(w.files, 5);
        assert!(refusal(&w).is_none());
        let doc = document("files", &w);
        assert_eq!(doc["passed"], true);
        assert_eq!(doc["schema"], SCHEMA);
    }

    /// Each kind ADR 1319 decision 9 names is refused, and named.
    #[test]
    fn each_non_data_kind_is_refused() {
        let t = tempfile::tempdir().unwrap();
        let r = t.path();
        let key = ["-----BEGIN OPENSSH ", "PRIVATE KEY-----\nb3Blbg==\n"].concat();
        let rsa = ["-----BEGIN RSA ", "PRIVATE KEY-----\nMIIE\n"].concat();
        let cert = ["-----BEGIN ", "CERTIFICATE-----\nMIIB\n"].concat();
        let cases: Vec<(&str, Vec<u8>, &str)> = vec![
            ("bin/elf", b"\x7fELF\x02\x01\x01".to_vec(), "ELF"),
            ("bin/macho", b"\xcf\xfa\xed\xfe\x07".to_vec(), "Mach-O"),
            ("bin/app.exe", pe(), "PE"),
            ("run.sh", b"#!/bin/sh\necho hi\n".to_vec(), "script"),
            ("k/id", key.into_bytes(), "private key"),
            ("k/rsa.txt", rsa.into_bytes(), "private key"),
            ("k/ca.crt", cert.into_bytes(), "certificate"),
            (
                "k/id-cert.pub",
                b"ssh-ed25519-cert-v01@openssh.com AAAAIHNzaC1lZDI1NTE5LWNlcnQ".to_vec(),
                "OpenSSH certificate",
            ),
            (
                "home/x/.ssh/authorized_keys",
                b"# none\n".to_vec(),
                "authorized_keys",
            ),
            (
                "keys.txt",
                b"ana,ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample\n".to_vec(),
                "SSH public key",
            ),
            (
                "img/oci-layout",
                br#"{"imageLayoutVersion":"1.0.0"}"#.to_vec(),
                "OCI",
            ),
            ("img/layer.tar", tar_header(), "tar archive"),
            ("z.zip", b"PK\x03\x04rest".to_vec(), "zip archive"),
            ("units/goat.service", b"[Unit]\n".to_vec(), "systemd unit"),
            (
                "units/x.conf",
                b"[Service]\nExecStart=/bin/true\n".to_vec(),
                "systemd unit",
            ),
            ("etc/cron.d/job", b"* * * * * root true\n".to_vec(), "cron"),
            ("jobs.txt", b"@reboot /usr/bin/true\n".to_vec(), "cron"),
            ("rows.csv.gz", gz(b"#!/bin/sh\n"), "script"),
            ("double.gz", gz(&gz(&gz(b"x"))), "gzip nested"),
            ("obj.ser", b"\xac\xed\x00\x05sr".to_vec(), "Java serialized"),
            (
                "model.pkl",
                b"\x80\x04\x95\x10\x00".to_vec(),
                "Python pickle",
            ),
            (
                "units/c.conf",
                b"[Service]\nExecCondition=/bin/true\n".to_vec(),
                "systemd unit",
            ),
        ];
        for (p, b, _) in &cases {
            put(r, p, b);
        }
        let w = check_files(r);
        for (p, _, want) in &cases {
            let got = why(&w, p);
            assert!(
                got.iter().any(|g| g.contains(want)),
                "{p}: want {want}, got {got:?}"
            );
        }
        let e = refusal(&w).expect("refused");
        let c = e.downcast_ref::<goat_errors::Coded>().unwrap();
        assert_eq!(c.code, "GB-674");
        assert!(
            c.message.contains(&format!(
                "{} paths refused, {} files read",
                cases.len(),
                cases.len()
            )),
            "{}",
            c.message
        );
        assert_eq!(document("files", &w)["passed"], false);
    }

    /// A marker split across two read chunks is still found.
    #[test]
    fn a_marker_across_a_chunk_boundary_is_found() {
        let t = tempfile::tempdir().unwrap();
        let mut b = vec![b'a'; CHUNK - 10];
        b.extend_from_slice(["-----BEGIN EC ", "PRIVATE KEY-----"].concat().as_bytes());
        put(t.path(), "big.txt", &b);
        let w = check_files(t.path());
        assert_eq!(
            why(&w, "big.txt"),
            vec!["a PEM or OpenSSH private key".to_string()]
        );
    }

    /// Links, setuid files and unreadable entries are refused.
    #[cfg(unix)]
    #[test]
    fn links_and_setuid_are_refused() {
        use std::os::unix::fs::PermissionsExt;
        let t = tempfile::tempdir().unwrap();
        put(t.path(), "rows.csv", b"1\n");
        std::os::unix::fs::symlink("/etc/passwd", t.path().join("link")).unwrap();
        put(t.path(), "s.csv", b"1\n");
        fs::set_permissions(t.path().join("s.csv"), fs::Permissions::from_mode(0o4644)).unwrap();
        let w = check_files(t.path());
        assert_eq!(why(&w, "link"), vec!["a symbolic link".to_string()]);
        assert_eq!(why(&w, "s.csv"), vec!["setuid".to_string()]);
        put(t.path(), "x.csv", b"1\n");
        fs::set_permissions(t.path().join("x.csv"), fs::Permissions::from_mode(0o755)).unwrap();
        let w = check_files(t.path());
        assert_eq!(why(&w, "x.csv"), vec!["an executable mode bit".to_string()]);
        assert!(why(&w, "rows.csv").is_empty());
    }

    /// One file can be checked on its own.
    #[test]
    fn one_file_is_checked() {
        let t = tempfile::tempdir().unwrap();
        put(t.path(), "x.sh", b"#!/bin/bash\n");
        let w = check_files(&t.path().join("x.sh"));
        assert_eq!(w.files, 1);
        assert_eq!(why(&w, "x.sh"), vec!["a script (a #! line)".to_string()]);
    }

    /// A `pg_restore --list` of a dump holding tables, rows, sequences,
    /// constraints and indexes, and nothing that runs.
    const PG_DATA: &str = ";\n; Archive created at 2026-02-01 09:00:00 UTC\n;     dbname: app\n;\n; Selected TOC Entries:\n;\n3350; 0 0 ENCODING - ENCODING \n3351; 0 0 STDSTRINGS - STDSTRINGS \n3352; 0 0 SEARCHPATH - SEARCHPATH \n6; 2615 16384 SCHEMA - app app\n218; 1259 16385 TABLE app readings app\n219; 1259 16390 SEQUENCE app readings_id_seq app\n3353; 0 0 SEQUENCE OWNED BY app readings_id_seq app\n3200; 2604 16391 DEFAULT app readings id app\n3340; 0 16385 TABLE DATA app readings app\n3354; 0 0 SEQUENCE SET app readings_id_seq app\n3201; 2606 16392 CONSTRAINT app readings readings_pkey app\n3202; 1259 16393 INDEX app readings_at_idx app\n3203; 2606 16394 FK CONSTRAINT app readings readings_site_fkey app\n3355; 0 0 COMMENT app TABLE readings app\n";

    #[test]
    fn a_listing_of_tables_and_rows_passes() {
        let (n, refused) = pg_refusals(PG_DATA);
        assert!(refused.is_empty(), "{refused:?}");
        assert_eq!(n, 14);
    }

    #[test]
    fn functions_triggers_grants_extensions_views_and_identity_rows_are_refused() {
        let listing = format!(
            "{PG_DATA}217; 1255 16384 FUNCTION app f(integer, text) app\n\
             3204; 2620 16395 TRIGGER app readings t_audit app\n\
             3356; 0 0 ACL app TABLE readings app\n\
             3357; 0 0 DEFAULT ACL app DEFAULT PRIVILEGES FOR TABLES app\n\
             2; 3079 16400 EXTENSION - pgcrypto \n\
             220; 1259 16401 VIEW app v app\n\
             3205; 2618 16402 RULE app readings r app\n\
             221; 1259 16403 TABLE public identities kratos\n\
             3341; 0 16403 TABLE DATA public identities kratos\n\
             3342; 0 16404 TABLE DATA netbird peers netbird\n\
             3343; 0 16405 TABLE DATA app slot_leaves app\n\
             3206; 1255 16406 EVENT TRIGGER - on_ddl app\n"
        );
        let (_, refused) = pg_refusals(&listing);
        let paths: Vec<&str> = refused.iter().map(|(p, _)| p.as_str()).collect();
        assert_eq!(
            paths,
            [
                "FUNCTION app.f(integer, text)",
                "TRIGGER app.readings t_audit",
                "ACL app.TABLE readings",
                "DEFAULT ACL app.DEFAULT PRIVILEGES FOR TABLES",
                "EXTENSION pgcrypto",
                "VIEW app.v",
                "RULE app.readings r",
                "TABLE public.identities",
                "TABLE DATA public.identities",
                "TABLE DATA netbird.peers",
                "TABLE DATA app.slot_leaves",
                "EVENT TRIGGER on_ddl",
            ]
        );
        assert!(
            refused[0].1.contains("a FUNCTION entry"),
            "{:?}",
            refused[0]
        );
        assert!(refused[8].1.contains("identity table"), "{:?}", refused[8]);
    }

    /// A plain SQL dump, or anything that is not a pg_dump archive, is
    /// refused before pg_restore runs.
    #[test]
    fn a_plain_sql_dump_is_refused() {
        let t = tempfile::tempdir().unwrap();
        put(t.path(), "dump.sql", b"COPY t FROM PROGRAM 'id';\n");
        let w = check_postgres(&t.path().join("dump.sql"));
        assert_eq!(w.refused.len(), 1);
        assert!(
            w.refused[0].why.contains("plain SQL dump"),
            "{:?}",
            w.refused
        );
        let w = check_postgres(t.path());
        assert!(
            w.refused[0].why.contains("plain SQL dump"),
            "{:?}",
            w.refused
        );
    }

    /// A pg_dump script of a table, its sequence, rows, keys, an index and a
    /// comment, as `pg_restore --no-owner --no-privileges` writes it.
    const PG_SCRIPT: &str = "--\n-- PostgreSQL database dump\n--\n\nSET statement_timeout = 0;\nSET client_encoding = 'UTF8';\nSET standard_conforming_strings = on;\nSELECT pg_catalog.set_config('search_path', '', false);\nSET check_function_bodies = false;\nSET client_min_messages = warning;\n\nCREATE SCHEMA app;\n\nSET default_tablespace = '';\nSET default_table_access_method = heap;\n\nCREATE TABLE app.readings (\n    id bigint NOT NULL,\n    site text NOT NULL,\n    \"check\" text DEFAULT 'a; CHECK (lo_export(1))'::text,\n    at timestamp with time zone DEFAULT now() NOT NULL,\n    value numeric(10,2),\n    note character varying(200)\n);\n\nCREATE SEQUENCE app.readings_id_seq\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;\n\nALTER SEQUENCE app.readings_id_seq OWNED BY app.readings.id;\n\nALTER TABLE ONLY app.readings ALTER COLUMN id SET DEFAULT nextval('app.readings_id_seq'::regclass);\n\nCOPY app.readings (id, site, \"check\", at, value, note) FROM stdin;\n1\tzagros\tCHECK (x)\t2026-01-01 00:00:00+00\t1.50\tlower(x); $$\n\\.\n\nSELECT pg_catalog.setval('app.readings_id_seq', 1, true);\n\nALTER TABLE ONLY app.readings\n    ADD CONSTRAINT readings_pkey PRIMARY KEY (id);\n\nCREATE INDEX readings_at_idx ON app.readings USING btree (at);\n\nALTER TABLE ONLY app.readings\n    ADD CONSTRAINT readings_site_fkey FOREIGN KEY (site) REFERENCES app.sites(name);\n\nCOMMENT ON TABLE app.readings IS 'one reading;\nper site, made by lower(x)';\n\n--\n-- PostgreSQL database dump complete\n--\n";

    fn script(extra: &str) -> Vec<(String, String)> {
        pg_script_refusals(io::Cursor::new(format!("{PG_SCRIPT}{extra}"))).unwrap()
    }

    /// Strings, quoted identifiers, comments and COPY rows hide nothing and
    /// fake nothing: the data script passes.
    #[test]
    fn a_data_script_passes() {
        assert_eq!(script(""), Vec::<(String, String)>::new());
    }

    /// The SQL is what runs, whatever the archive's labels say: code in any
    /// statement is refused.
    #[test]
    fn code_in_the_script_is_refused_whatever_its_label() {
        for (extra, want) in [
            ("CREATE TABLE app.t (\n    x integer,\n    CONSTRAINT c CHECK ((x > 0))\n);\n", "holds CHECK"),
            ("CREATE TABLE app.t (\n    x integer CHECK ((lo_export(lo_from_bytea(0, 'x00'), '/tmp/x') > 0))\n);\n", "holds CHECK"),
            ("CREATE TABLE app.t (\n    x integer DEFAULT pg_read_file('/etc/shadow')::integer\n);\n", "calls pg_read_file()"),
            ("CREATE TABLE app.t (\n    x integer GENERATED ALWAYS AS ((y * 2)) STORED\n);\n", "holds GENERATED"),
            ("ALTER TABLE ONLY app.t ALTER COLUMN x SET DEFAULT app.f();\n", "calls app.f()"),
            ("CREATE INDEX t_idx ON app.t USING btree (lower(name));\n", "calls lower()"),
            ("ALTER TABLE ONLY app.t\n    ADD CONSTRAINT t_x CHECK ((x > 0));\n", "not one of the table"),
            ("CREATE DOMAIN app.d AS integer CONSTRAINT d_check CHECK ((VALUE > 0));\n", "holds CHECK"),
            ("COPY app.t (x) FROM PROGRAM 'id';\n", "not one of the table"),
            ("COPY app.t (x) FROM '/etc/passwd';\n", "not one of the table"),
            ("CREATE FUNCTION app.f() RETURNS integer\n    LANGUAGE sql\n    AS 'SELECT 1';\n", "not one of the table"),
            ("CREATE TRIGGER t AFTER INSERT ON app.t FOR EACH ROW EXECUTE FUNCTION app.f();\n", "not one of the table"),
            ("GRANT ALL ON TABLE app.t TO PUBLIC;\n", "not one of the table"),
            ("SET session_replication_role = replica;\n", "sets session_replication_role"),
            ("SELECT app.f();\n", "not one of the table"),
            ("CREATE TABLE pg_catalog.x (\n    y integer DEFAULT pg_catalog.pg_terminate_backend(1)\n);\n", "calls pg_catalog.pg_terminate_backend()"),
            ("CREATE TABLE app.t (\n    y integer DEFAULT \"lower\"(1)\n);\n", "calls q()"),
            ("DO $$ BEGIN PERFORM 1; END $$;\n", "dollar-quoted"),
            ("CREATE TABLE app.t (\n    y text DEFAULT E'\\\\'\n);\n", "escaped string"),
            ("ALTER TABLE ONLY app.parent ATTACH PARTITION app.child FOR VALUES IN (1);\n", "not one of the table"),
            ("CREATE TABLE app.t (\n    y text\n", "ends inside a statement"),
            ("SET standard_conforming_strings = off;\nCOMMENT ON TABLE app.t IS '\\''; SELECT lo_export(1, 2); -- ';\n;\n", "standard_conforming_strings = off"),
            ("COMMENT ON TABLE app.t IS '\\''; SELECT lo_export(1, 2); -- ';\n", "backslash inside a string"),
            ("CREATE TABLE app.t (a integer /* ' */ ); SELECT lo_export(1, 2); /* ' */ );\n", "block comment"),
            ("ALTER TABLE ONLY app.t ALTER COLUMN b SET DEFAULT lo_export (1, 2);\nCOPY app.t (a) FROM stdin;\n1\n\\.\n", "calls lo_export()"),
            ("CREATE INDEX t_idx ON app.t USING btree (lower (name));\n", "calls lower()"),
            ("SELECT pg_catalog.set_config('session_replication_role', 'replica', false);\n", "set_config other than"),
        ] {
            let got = script(extra);
            assert!(got.iter().any(|(_, w)| w.contains(want)), "{extra:?}: want {want}: {got:?}");
        }
    }

    /// After a statement that stops the split, the rest of the script is still
    /// read, so pg_restore is never left blocked on a full pipe.
    #[test]
    fn the_script_is_read_to_its_end_after_a_refusal() {
        let mut rest = String::from("DO $$ x $$;\n");
        for _ in 0..10_000 {
            rest.push_str("CREATE SCHEMA s;\n");
        }
        let mut r = io::Cursor::new(format!("{PG_SCRIPT}{rest}"));
        let got = pg_script_refusals(&mut r).unwrap();
        assert_eq!(got.len(), 1, "{got:?}");
        assert_eq!(r.position() as usize, r.get_ref().len());
    }

    #[test]
    fn partition_attach_entries_are_refused() {
        let (_, refused) = pg_refusals(&format!(
            "{PG_DATA}3207; 0 0 TABLE ATTACH app readings_2026 app\n3208; 0 0 INDEX ATTACH app readings_2026_pkey app\n"
        ));
        let paths: Vec<&str> = refused.iter().map(|(p, _)| p.as_str()).collect();
        assert_eq!(
            paths,
            [
                "TABLE ATTACH app.readings_2026",
                "INDEX ATTACH app.readings_2026_pkey"
            ]
        );
    }
}
