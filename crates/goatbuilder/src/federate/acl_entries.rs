//! The entries of a goat-zenoh core configuration (config.json5) that
//! decide who may do what: `access_control.rules`, `access_control.subjects`
//! and `access_control.policies`, and the stores in
//! `plugins.storage_manager.storages`. Admission on a slot-pool role core
//! (`admit.rs`) reads them on both sides of the role's dry run, the live
//! configuration and the render, and decides by parsed entry, never by the
//! lines a change sits on: which entries this partner can reach (its own, the
//! rules its policies name, subjects that name no certificate CN and what
//! their policies link, and the access-control settings: bound by the
//! approval), which are another sovereign's (refused when they differ), and
//! which are neither (shown, not bound).
//!
//! The file is JSON5 as the role's template renders it: comments, unquoted
//! keys, single or double quoted strings with escapes, trailing commas. The
//! parser follows the JSON5 grammar where it decides what a value is (a `//`
//! comment ends at any line terminator, a backslash before one continues a
//! string), and refuses a duplicate key. Text that the router's JSON5 reader,
//! Ansible's diff and this parser could split or read differently is refused
//! before it is parsed ([`check_text`]).

use std::collections::{BTreeMap, BTreeSet};

/// The id suffixes the role's template (config.json5.j2) gives a sovereign's
/// rules, longest first so a strip takes the whole suffix.
pub const RULE_SUFFIXES: &[&str] = &[
    "-rp-w-interest",
    "-rp-r-interest",
    "-w-interest",
    "-r-interest",
    "-rp-r",
    "-rp-w",
    "-w",
    "-r",
];

/// The id suffix the template gives a sovereign's republisher subject.
pub const SUBJECT_SUFFIXES: &[&str] = &["-republisher"];

/// A sovereign id as the federation package rule has it: 2 to 16 of a-z, 0-9
/// and '-'.
pub fn valid_sovereign(id: &str) -> bool {
    (2..=16).contains(&id.len())
        && id
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// A certificate CN admission writes into a peering entry: A-Z, a-z, 0-9, '.'
/// and '-' only, so the template renders it into a JSON5 string unchanged.
pub fn valid_cn(cn: &str) -> bool {
    !cn.is_empty()
        && cn
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-')
}

/// The `zenoh_sovereign_peerings` fields the role's template renders as key
/// expressions, each raw between double quotes.
pub const KEY_EXPR_FIELDS: &[&str] = &[
    "release_key_exprs",
    "release_interest_key_exprs",
    "republisher_release_key_exprs",
];

/// A key expression a peering entry may hold: printable ASCII other than
/// space, quotes and backslash, so the template renders it into one JSON5
/// string unchanged.
pub fn valid_key_expr(k: &str) -> bool {
    !k.is_empty()
        && k.bytes()
            .all(|c| c.is_ascii_graphic() && !matches!(c, b'"' | b'\'' | b'\\'))
}

/// A parsed value with the lines (1-based, inclusive) it spans.
#[derive(Debug, Clone)]
pub struct Node {
    pub lines: (usize, usize),
    pub kind: Kind,
}

#[derive(Debug, Clone)]
pub enum Kind {
    Object(Vec<(String, Node)>),
    Array(Vec<Node>),
    Scalar(serde_json::Value),
}

impl Node {
    pub fn get(&self, key: &str) -> Option<&Node> {
        match &self.kind {
            Kind::Object(m) => m.iter().find(|(k, _)| k == key).map(|(_, v)| v),
            _ => None,
        }
    }

    pub fn str(&self) -> Option<&str> {
        match &self.kind {
            Kind::Scalar(serde_json::Value::String(s)) => Some(s),
            _ => None,
        }
    }

    pub fn to_json(&self) -> serde_json::Value {
        match &self.kind {
            Kind::Object(m) => {
                serde_json::Value::Object(m.iter().map(|(k, v)| (k.clone(), v.to_json())).collect())
            }
            Kind::Array(a) => serde_json::Value::Array(a.iter().map(Node::to_json).collect()),
            Kind::Scalar(v) => v.clone(),
        }
    }

    fn strings(&self) -> Vec<String> {
        match &self.kind {
            Kind::Array(a) => a.iter().filter_map(|n| n.str().map(String::from)).collect(),
            _ => Vec::new(),
        }
    }
}

/// The deepest nesting of objects and arrays read; a rendered configuration
/// nests a few levels, and deeper text is refused before it can exhaust the
/// stack.
pub const MAX_DEPTH: usize = 64;

struct Parser<'a> {
    s: &'a [u8],
    i: usize,
    line: usize,
    depth: usize,
}

impl Parser<'_> {
    fn err(&self, what: &str) -> String {
        format!("line {}: {what}", self.line)
    }

    fn bump(&mut self) -> Option<u8> {
        let c = *self.s.get(self.i)?;
        self.i += 1;
        if c == b'\n' {
            self.line += 1;
        }
        Some(c)
    }

    fn peek(&self) -> Option<u8> {
        self.s.get(self.i).copied()
    }

    /// U+2028 or U+2029 at the cursor: JSON5 line terminators.
    fn at_ls_ps(&self) -> bool {
        let r = &self.s[self.i.min(self.s.len())..];
        r.starts_with(&[0xE2, 0x80, 0xA8]) || r.starts_with(&[0xE2, 0x80, 0xA9])
    }

    fn skip(&mut self) -> Result<(), String> {
        loop {
            match self.peek() {
                Some(c) if c.is_ascii_whitespace() => {
                    self.bump();
                }
                _ if self.at_ls_ps() => self.i += 3,
                // A line comment ends at any JSON5 line terminator: LF, CR,
                // U+2028 and U+2029.
                Some(b'/') if self.s.get(self.i + 1) == Some(&b'/') => {
                    while !matches!(self.peek(), None | Some(b'\n' | b'\r')) && !self.at_ls_ps() {
                        self.bump();
                    }
                }
                Some(b'/') if self.s.get(self.i + 1) == Some(&b'*') => {
                    self.bump();
                    self.bump();
                    loop {
                        match self.bump() {
                            None => return Err(self.err("an unterminated comment")),
                            Some(b'*') if self.peek() == Some(b'/') => {
                                self.bump();
                                break;
                            }
                            _ => {}
                        }
                    }
                }
                _ => return Ok(()),
            }
        }
    }

    fn string(&mut self, q: u8) -> Result<String, String> {
        let mut out: Vec<u8> = Vec::new();
        loop {
            match self.bump() {
                None => return Err(self.err("an unterminated string")),
                Some(c) if c == q => break,
                Some(b'\n' | b'\r') => return Err(self.err("a line break inside a string")),
                // A backslash before a line terminator continues the string.
                Some(b'\\') if self.at_ls_ps() => self.i += 3,
                Some(b'\\') => match self.bump() {
                    Some(b'n') => out.push(b'\n'),
                    Some(b't') => out.push(b'\t'),
                    Some(b'r') => out.push(b'\r'),
                    Some(b'b') => out.push(8),
                    Some(b'f') => out.push(12),
                    Some(b'v') => out.push(11),
                    Some(b'0') => out.push(0),
                    Some(b'\n') => {}
                    Some(b'\r') => {
                        if self.peek() == Some(b'\n') {
                            self.bump();
                        }
                    }
                    Some(b'x') => {
                        let h = self.hex(2)?;
                        let mut b = [0; 4];
                        out.extend(
                            char::from_u32(h)
                                .ok_or_else(|| self.err("a bad escape"))?
                                .encode_utf8(&mut b)
                                .as_bytes(),
                        );
                    }
                    Some(b'u') => {
                        let h = self.hex(4)?;
                        let mut b = [0; 4];
                        out.extend(
                            char::from_u32(h)
                                .ok_or_else(|| self.err("a \\u escape that is not one character"))?
                                .encode_utf8(&mut b)
                                .as_bytes(),
                        );
                    }
                    Some(c) => out.push(c),
                    None => return Err(self.err("an unterminated string")),
                },
                // An id, CN, key expression or name is printable ASCII.
                Some(c) if !(0x20..0x7f).contains(&c) => {
                    return Err(self.err(&format!(
                        "a byte 0x{c:02X} inside a string, which holds printable ASCII only here"
                    )))
                }
                Some(c) => out.push(c),
            }
        }
        // What an escape decodes to is held to the same: an id, CN or name
        // is the text shown and bound, split on tab and newline nowhere.
        if let Some(c) = out.iter().find(|c| !(0x20..0x7f).contains(*c)) {
            return Err(self.err(&format!(
                "a string whose escape decodes to the byte 0x{c:02X}, outside the printable ASCII a string holds here"
            )));
        }
        String::from_utf8(out).map_err(|_| self.err("a string that is not UTF-8"))
    }

    fn hex(&mut self, n: usize) -> Result<u32, String> {
        let mut v = 0u32;
        for _ in 0..n {
            let c = self.bump().ok_or_else(|| self.err("a short escape"))?;
            v = v * 16
                + (c as char)
                    .to_digit(16)
                    .ok_or_else(|| self.err("a bad escape"))?;
        }
        Ok(v)
    }

    fn word(&mut self) -> String {
        let st = self.i;
        while matches!(self.peek(), Some(c) if c.is_ascii_alphanumeric() || b"_$+-.".contains(&c)) {
            self.bump();
        }
        String::from_utf8_lossy(&self.s[st..self.i]).into_owned()
    }

    fn value(&mut self) -> Result<Node, String> {
        self.skip()?;
        let start = self.line;
        if matches!(self.peek(), Some(b'{' | b'[')) {
            if self.depth >= MAX_DEPTH {
                return Err(self.err(&format!(
                    "objects and arrays nested deeper than {MAX_DEPTH} levels, deeper than any rendered configuration"
                )));
            }
            self.depth += 1;
        }
        let nested = matches!(self.peek(), Some(b'{' | b'['));
        let kind = self.kind();
        if nested {
            self.depth -= 1;
        }
        Ok(Node {
            lines: (start, self.line),
            kind: kind?,
        })
    }

    fn kind(&mut self) -> Result<Kind, String> {
        Ok(match self.peek() {
            None => return Err(self.err("the file ends where a value is expected")),
            Some(b'{') => {
                self.bump();
                let mut m = Vec::new();
                loop {
                    self.skip()?;
                    if self.peek() == Some(b'}') {
                        self.bump();
                        break;
                    }
                    let k = match self.peek() {
                        Some(q @ (b'"' | b'\'')) => {
                            self.bump();
                            self.string(q)?
                        }
                        _ => {
                            let w = self.word();
                            if w.is_empty() {
                                return Err(self.err("a key is expected"));
                            }
                            w
                        }
                    };
                    if m.iter().any(|(x, _): &(String, Node)| *x == k) {
                        return Err(
                            self.err(&format!("a duplicate key '{k}', which the router refuses"))
                        );
                    }
                    self.skip()?;
                    if self.bump() != Some(b':') {
                        return Err(self.err("':' is expected after a key"));
                    }
                    let v = self.value()?;
                    m.push((k, v));
                    self.skip()?;
                    match self.peek() {
                        Some(b',') => {
                            self.bump();
                        }
                        Some(b'}') => {}
                        _ => return Err(self.err("',' or '}' is expected")),
                    }
                }
                Kind::Object(m)
            }
            Some(b'[') => {
                self.bump();
                let mut a = Vec::new();
                loop {
                    self.skip()?;
                    if self.peek() == Some(b']') {
                        self.bump();
                        break;
                    }
                    a.push(self.value()?);
                    self.skip()?;
                    match self.peek() {
                        Some(b',') => {
                            self.bump();
                        }
                        Some(b']') => {}
                        _ => return Err(self.err("',' or ']' is expected")),
                    }
                }
                Kind::Array(a)
            }
            Some(q @ (b'"' | b'\'')) => {
                self.bump();
                Kind::Scalar(serde_json::Value::String(self.string(q)?))
            }
            _ => {
                let w = self.word();
                Kind::Scalar(self.bare(&w)?)
            }
        })
    }

    /// A value written without quotes, as JSON5 reads it: true, false, null,
    /// a number (decimal or hex, with a sign), Infinity or NaN. Infinity and
    /// NaN have no JSON number: they are kept as their word after a NUL,
    /// which no string holds ([`Parser::string`]), so they never equal a
    /// quoted string. Any other word is refused, as the router refuses it.
    fn bare(&self, w: &str) -> Result<serde_json::Value, String> {
        if w.is_empty() {
            return Err(self.err("a value is expected"));
        }
        let (neg, body) = match w.as_bytes()[0] {
            b'-' => (true, &w[1..]),
            b'+' => (false, &w[1..]),
            _ => (false, w),
        };
        let signed = w.starts_with(['-', '+']);
        Ok(match body {
            "true" | "false" | "null" if signed => {
                return Err(self.err(&format!("a bare word '{w}', which is not a JSON5 value")))
            }
            "true" => serde_json::Value::Bool(true),
            "false" => serde_json::Value::Bool(false),
            "null" => serde_json::Value::Null,
            "Infinity" | "NaN" => {
                serde_json::Value::String(format!("\0{}{body}", if neg { "-" } else { "" }))
            }
            _ if regex::Regex::new(r"^0[xX][0-9a-fA-F]+$")
                .expect("regex")
                .is_match(body) =>
            {
                let v = i128::from_str_radix(&body[2..], 16).map_err(|_| {
                    self.err(&format!("the number '{w}', outside the range read here"))
                })?;
                let v = if neg { -v } else { v };
                serde_json::Number::from_i128(v)
                    .map(serde_json::Value::Number)
                    .ok_or_else(|| {
                        self.err(&format!("the number '{w}', outside the range read here"))
                    })?
            }
            // JSON5's decimal literal: no leading zero, digits on at least one
            // side of the point, an optional exponent.
            _ if regex::Regex::new(
                r"^(?:(?:0|[1-9][0-9]*)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$",
            )
            .expect("regex")
            .is_match(body) =>
            {
                let text = if neg {
                    format!("-{body}")
                } else {
                    body.to_string()
                };
                match serde_json::from_str::<serde_json::Value>(&text) {
                    Ok(v @ serde_json::Value::Number(_)) => v,
                    _ => text
                        .parse::<f64>()
                        .ok()
                        .and_then(serde_json::Number::from_f64)
                        .map(serde_json::Value::Number)
                        .ok_or_else(|| {
                            self.err(&format!("the number '{w}', outside the range read here"))
                        })?,
                }
            }
            _ => return Err(self.err(&format!("a bare word '{w}', which is not a JSON5 value"))),
        })
    }
}

/// Refuse text that the router's JSON5 reader, Ansible's diff (Python's
/// `splitlines`) and this parser could split or read differently: any control
/// character but tab and newline (a carriage return, VT, FF, FS, GS, RS,
/// NEL...), any whitespace but space, tab and newline (U+2028, U+2029, a
/// no-break space...), and the invisible format characters (a byte-order mark,
/// zero-width and direction marks) that make a shown line read otherwise.
/// Other text outside ASCII (the template's comments hold dashes) reads the
/// same for all three and is kept; inside a string only printable ASCII is
/// read ([`parse`]).
pub fn check_text(text: &str, what: &str) -> Result<(), String> {
    for (n, line) in text.split('\n').enumerate() {
        for c in line.chars() {
            let bad = (c.is_control() && c != '\t')
                || (c.is_whitespace() && c != ' ' && c != '\t')
                || matches!(
                    c,
                    '\u{feff}'
                        | '\u{200b}'..='\u{200f}'
                        | '\u{202a}'..='\u{202e}'
                        | '\u{2060}'..='\u{2069}'
                );
            if bad {
                return Err(format!(
                    "{what} holds the character U+{:04X} on line {}, which the router's JSON5 reader, Ansible's diff and this check could read differently",
                    c as u32,
                    n + 1
                ));
            }
        }
    }
    Ok(())
}

/// Parse a JSON5 document.
pub fn parse(text: &str) -> Result<Node, String> {
    let mut p = Parser {
        s: text.as_bytes(),
        i: 0,
        line: 1,
        depth: 0,
    };
    let v = p.value()?;
    p.skip()?;
    if p.peek().is_some() {
        return Err(p.err("text after the document"));
    }
    Ok(v)
}

/// Whose an entry is.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub enum Owner {
    /// A sovereign's, by the template's id grammar or its CN.
    Sovereign(String),
    /// Named like a sovereign's (`sovereign-…`, `sovereign_from_…`) but not
    /// by the grammar, or claimed by two: never anyone's to admit.
    Unclear(String),
    /// Not a sovereign's.
    Nobody,
}

/// One entry of the configuration.
#[derive(Debug, Clone)]
pub struct Entry {
    /// `rule <id>`, `subject <id>`, `policy <subjects> -> <rules>`,
    /// `storage <name>`, `setting <name>` (access_control.enabled and
    /// default_permission), and `document` (everything else in the file).
    pub key: String,
    /// The entry as JSON, the same for the same parsed value.
    pub canon: String,
    pub owner: Owner,
    /// A rule's or subject's id.
    pub id: String,
    /// A subject that names no certificate CN: Zenoh matches it against
    /// every certificate, this partner's and every sovereign's.
    pub wildcard: bool,
    /// The sovereigns whose CN a subject names, whatever else it names.
    pub named: BTreeSet<String>,
    /// A policy's subjects and rules.
    pub subjects: Vec<String>,
    pub rules: Vec<String>,
}

/// The sovereign a rule id (`subject` false) or subject id names by the
/// template's grammar: `sovereign-<id>` + one of the suffixes, exactly.
fn id_owner(id: &str, subject: bool) -> Owner {
    let Some(tail) = id.strip_prefix("sovereign-") else {
        return Owner::Nobody;
    };
    let base = if subject {
        SUBJECT_SUFFIXES
            .iter()
            .find_map(|s| tail.strip_suffix(s))
            .unwrap_or(tail)
    } else {
        match RULE_SUFFIXES.iter().find_map(|s| tail.strip_suffix(s)) {
            Some(b) => b,
            None => return Owner::Unclear(id.to_string()),
        }
    };
    if valid_sovereign(base) {
        Owner::Sovereign(base.to_string())
    } else {
        Owner::Unclear(id.to_string())
    }
}

fn join(a: Owner, b: Owner, what: &str) -> Owner {
    match (a, b) {
        (Owner::Nobody, o) | (o, Owner::Nobody) => o,
        (a, b) if a == b => a,
        (Owner::Unclear(x), _) | (_, Owner::Unclear(x)) => Owner::Unclear(x),
        _ => Owner::Unclear(what.to_string()),
    }
}

/// Every entry of the configuration `text`. `cns` maps each certificate CN
/// the peering declarations give (`cn`, `republisher_cn`) to its sovereign:
/// a subject that names one is that sovereign's whatever its id. A rule or a
/// subject without an id is refused, as Zenoh refuses the file.
pub fn entries(text: &str, cns: &BTreeMap<String, String>) -> Result<Vec<Entry>, String> {
    let root = parse(text)?;
    let mut out: Vec<Entry> = Vec::new();
    let mut push = |key: String,
                    n: &Node,
                    owner: Owner,
                    id: &str,
                    extra: (bool, Vec<String>, Vec<String>),
                    named: BTreeSet<String>| {
        let n_same = out
            .iter()
            .filter(|e| e.key == key || e.key.starts_with(&format!("{key} #")))
            .count();
        let key = if n_same == 0 {
            key
        } else {
            format!("{key} #{}", n_same + 1)
        };
        out.push(Entry {
            key,
            canon: n.to_json().to_string(),
            owner,
            id: id.to_string(),
            wildcard: extra.0,
            named,
            subjects: extra.1,
            rules: extra.2,
        });
    };
    let ac = root.get("access_control");
    let id_of = |n: &Node, what: &str| -> Result<String, String> {
        n.get("id")
            .and_then(Node::str)
            .map(String::from)
            .ok_or_else(|| {
                format!(
                    "a {what} without an id (line {}), which the router refuses",
                    n.lines.0
                )
            })
    };
    let mut subject_owner: BTreeMap<String, Owner> = BTreeMap::new();
    // Zenoh refuses two rules or two subjects with one id.
    let mut ids: BTreeSet<String> = BTreeSet::new();
    let mut once = |what: &str, id: &str, line: usize| -> Result<(), String> {
        if ids.insert(format!("{what} {id}")) {
            Ok(())
        } else {
            Err(format!(
                "a duplicate {what} id '{id}' (line {line}), which the router refuses"
            ))
        }
    };
    if let Some(Kind::Array(a)) = ac.and_then(|a| a.get("subjects")).map(|n| &n.kind) {
        for n in a {
            let id = id_of(n, "subject")?;
            once("subject", &id, n.lines.0)?;
            let mut o = id_owner(&id, true);
            let names = n
                .get("cert_common_names")
                .map(Node::strings)
                .unwrap_or_default();
            let mut named = BTreeSet::new();
            for cn in &names {
                if let Some(s) = cns.get(cn) {
                    o = join(o, Owner::Sovereign(s.clone()), &format!("subject {id}"));
                    named.insert(s.clone());
                }
            }
            subject_owner.insert(id.clone(), o.clone());
            push(
                format!("subject {id}"),
                n,
                o,
                &id,
                (names.is_empty(), Vec::new(), Vec::new()),
                named,
            );
        }
    }
    if let Some(Kind::Array(a)) = ac.and_then(|a| a.get("rules")).map(|n| &n.kind) {
        for n in a {
            let id = id_of(n, "rule")?;
            once("rule", &id, n.lines.0)?;
            push(
                format!("rule {id}"),
                n,
                id_owner(&id, false),
                &id,
                (false, Vec::new(), Vec::new()),
                BTreeSet::new(),
            );
        }
    }
    if let Some(Kind::Array(a)) = ac.and_then(|a| a.get("policies")).map(|n| &n.kind) {
        for n in a {
            let subjects = n.get("subjects").map(Node::strings).unwrap_or_default();
            let rules = n.get("rules").map(Node::strings).unwrap_or_default();
            // Known by what it links, not by its place in the list: each list
            // as JSON, so no id can make two lists read alike.
            let json = |l: &Vec<String>| serde_json::to_string(l).unwrap_or_default();
            let what = format!("policy {} -> {}", json(&subjects), json(&rules));
            if let Some(id) = n.get("id").and_then(Node::str) {
                once("policy", id, n.lines.0)?;
            }
            let mut o = Owner::Nobody;
            for s in &subjects {
                let so = subject_owner
                    .get(s)
                    .cloned()
                    .unwrap_or_else(|| id_owner(s, true));
                o = join(o, so, &what);
            }
            for r in &rules {
                o = join(o, id_owner(r, false), &what);
            }
            push(what, n, o, "", (false, subjects, rules), BTreeSet::new());
        }
    }
    for k in ["enabled", "default_permission"] {
        if let Some(n) = ac.and_then(|a| a.get(k)) {
            push(
                format!("setting {k}"),
                n,
                Owner::Nobody,
                "",
                (false, Vec::new(), Vec::new()),
                BTreeSet::new(),
            );
        }
    }
    if let Some(Kind::Object(m)) = root
        .get("plugins")
        .and_then(|p| p.get("storage_manager"))
        .and_then(|p| p.get("storages"))
        .map(|n| &n.kind)
    {
        for (name, n) in m {
            let o = match name.strip_prefix("sovereign_from_") {
                Some(s) if valid_sovereign(s) => Owner::Sovereign(s.to_string()),
                Some(_) => Owner::Unclear(name.clone()),
                None => Owner::Nobody,
            };
            push(
                format!("storage {name}"),
                n,
                o,
                name,
                (false, Vec::new(), Vec::new()),
                BTreeSet::new(),
            );
        }
    }
    // Everything else in the file, as one entry.
    let mut rest = root.to_json();
    if let Some(a) = rest
        .get_mut("access_control")
        .and_then(|v| v.as_object_mut())
    {
        for k in [
            "rules",
            "subjects",
            "policies",
            "enabled",
            "default_permission",
        ] {
            a.remove(k);
        }
    }
    if let Some(s) = rest
        .get_mut("plugins")
        .and_then(|v| v.get_mut("storage_manager"))
        .and_then(|v| v.as_object_mut())
    {
        s.remove("storages");
    }
    out.push(Entry {
        key: "document".into(),
        canon: rest.to_string(),
        owner: Owner::Nobody,
        id: String::new(),
        wildcard: false,
        named: BTreeSet::new(),
        subjects: Vec::new(),
        rules: Vec::new(),
    });
    Ok(out)
}

/// The keys of the entries of `es` this partner (`them`) can reach: its own;
/// every subject that names one of its CNs, whatever else it names; every
/// subject that names no certificate CN (it matches the partner's); every
/// policy that links one of those subjects, or is the partner's; every rule
/// such a policy names; and the access-control settings.
fn reach(es: &[Entry], them: &str) -> BTreeSet<String> {
    let mine = &Owner::Sovereign(them.to_string());
    let mut keys: BTreeSet<String> = BTreeSet::new();
    let mut subjects: BTreeSet<&str> = BTreeSet::new();
    for e in es {
        if e.owner == *mine || e.key.starts_with("setting ") {
            keys.insert(e.key.clone());
        }
        if e.key.starts_with("subject ")
            && (e.owner == *mine || e.wildcard || e.named.contains(them))
        {
            keys.insert(e.key.clone());
            subjects.insert(&e.id);
        }
    }
    let mut rules: BTreeSet<&str> = BTreeSet::new();
    for e in es.iter().filter(|e| e.key.starts_with("policy ")) {
        if e.owner == *mine || e.subjects.iter().any(|s| subjects.contains(s.as_str())) {
            keys.insert(e.key.clone());
            rules.extend(e.rules.iter().map(String::as_str));
        }
    }
    for e in es.iter().filter(|e| e.key.starts_with("rule ")) {
        if rules.contains(e.id.as_str()) {
            keys.insert(e.key.clone());
        }
    }
    keys
}

/// One hunk of a unified diff, with the lines it changes on each side.
#[derive(Debug, Clone)]
pub struct Hunk {
    pub text: String,
    /// Each line after the `@@` line: its tag (' ', '-', '+'), its text,
    /// its before-side line number (0 for '+') and its after-side line
    /// number (0 for '-').
    pub lines: Vec<(char, String, usize, usize)>,
    /// Before-side line numbers of its `-` lines.
    pub removed: Vec<usize>,
    /// After-side line numbers of its `+` lines.
    pub added: Vec<usize>,
}

/// The hunks of `diff` (a `--- before` / `+++ after` header and its hunks),
/// and the after side: `before` with the hunks applied. Refused when a hunk's
/// context or removed lines are not `before`'s at that place, when a hunk does
/// not hold exactly the lines its `@@` header counts, and when a line stands
/// outside every hunk and is not a file header.
pub fn apply(before: &str, diff: &str) -> Result<(String, Vec<Hunk>), String> {
    let at = regex::Regex::new(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@").expect("regex");
    let old: Vec<&str> = before.lines().collect();
    let mut new: Vec<String> = Vec::new();
    let mut hunks: Vec<Hunk> = Vec::new();
    let mut next = 0usize; // index into `old` not yet copied
    let mut lines = diff.lines().peekable();
    while let Some(l) = lines.next() {
        let Some(c) = at.captures(l) else {
            if l.starts_with("--- ") || l.starts_with("+++ ") || l.starts_with('\\') || l.is_empty()
            {
                continue;
            }
            return Err(format!(
                "a line of the diff ({l}) stands outside the lines its hunk's header counts"
            ));
        };
        let o_start: usize = c[1].parse().unwrap_or(0);
        let o_len: usize = c.get(2).map_or(1, |m| m.as_str().parse().unwrap_or(0));
        let n_len: usize = c.get(4).map_or(1, |m| m.as_str().parse().unwrap_or(0));
        let first = if o_len == 0 {
            o_start
        } else {
            o_start.saturating_sub(1)
        };
        if first < next || first > old.len() {
            return Err(format!("a hunk ({l}) does not fit the live configuration"));
        }
        new.extend(old[next..first].iter().map(|s| s.to_string()));
        next = first;
        let mut h = Hunk {
            text: format!("{l}\n"),
            lines: Vec::new(),
            removed: Vec::new(),
            added: Vec::new(),
        };
        let (mut o_seen, mut n_seen) = (0usize, 0usize);
        while o_seen < o_len || n_seen < n_len {
            let Some(b) = lines.next() else {
                return Err(format!(
                    "a hunk ({l}) ends before the lines its header counts"
                ));
            };
            h.text.push_str(b);
            h.text.push('\n');
            let (tag, body) = b.split_at(b.len().min(1));
            match tag {
                " " | "" => {
                    if old.get(next) != Some(&body) {
                        return Err(format!("a context line of a hunk ({l}) is not the live configuration's line {}", next + 1));
                    }
                    new.push(body.to_string());
                    next += 1;
                    o_seen += 1;
                    n_seen += 1;
                    h.lines.push((' ', body.to_string(), next, new.len()));
                }
                "-" => {
                    if old.get(next) != Some(&body) {
                        return Err(format!("a removed line of a hunk ({l}) is not the live configuration's line {}", next + 1));
                    }
                    h.removed.push(next + 1);
                    next += 1;
                    o_seen += 1;
                    h.lines.push(('-', body.to_string(), next, 0));
                }
                "+" => {
                    new.push(body.to_string());
                    n_seen += 1;
                    h.added.push(new.len());
                    h.lines.push(('+', body.to_string(), 0, new.len()));
                }
                "\\" => {}
                _ => return Err(format!("a hunk ({l}) holds a line that is not a diff line")),
            }
            if o_seen > o_len || n_seen > n_len {
                return Err(format!(
                    "a hunk ({l}) holds more lines than its header counts"
                ));
            }
        }
        hunks.push(h);
    }
    new.extend(old[next..].iter().map(|s| s.to_string()));
    let mut after = new.join("\n");
    if !after.is_empty() {
        after.push('\n');
    }
    Ok((after, hunks))
}

/// What the dry run changes, by entry.
#[derive(Debug, Clone, Default)]
pub struct Changes {
    /// Every entry this partner can reach ([`reach`] on either side):
    /// `key\t<state>\t<entry as rendered>` per entry, sorted; state is
    /// added, removed, changed or same.
    pub bound: String,
    /// How many of those entries change.
    pub partner_changed: usize,
    /// Every other entry that changes: `key\t<state>\t<entry as rendered,
    /// or as it was when removed>`, sorted.
    pub other: Vec<String>,
    /// The diff's hunks, each whole, as shown.
    pub hunks: Vec<String>,
    /// The rendered configuration: the live one with the diff applied.
    pub after: String,
}

impl Changes {
    /// The other changes, one line each, as shown and checked.
    pub fn other_text(&self) -> String {
        self.other.iter().map(|l| format!("{l}\n")).collect()
    }
}

/// The dry run read by entry: `before` (the live configuration) and its diff.
/// Refused when either side holds text the router could read otherwise
/// ([`check_text`]), does not parse or holds what the router refuses
/// ([`entries`]); when an entry of another sovereign (or one named like a
/// sovereign's outside the grammar) differs between the two sides, which is
/// another admission's change, never carried in this one; and when the diff
/// changes lines but no parsed value.
pub fn changes(
    before: &str,
    diff: &str,
    them: &str,
    cns: &BTreeMap<String, String>,
) -> Result<Changes, String> {
    check_text(before, "the live configuration")?;
    let (after, hunks) = apply(before, diff)?;
    check_text(&after, "the rendered configuration")?;
    let b =
        entries(before, cns).map_err(|e| format!("the live configuration does not parse: {e}"))?;
    let a = entries(&after, cns)
        .map_err(|e| format!("the rendered configuration does not parse: {e}"))?;
    let bm: BTreeMap<&str, &Entry> = b.iter().map(|e| (e.key.as_str(), e)).collect();
    let am: BTreeMap<&str, &Entry> = a.iter().map(|e| (e.key.as_str(), e)).collect();
    let mut keys: Vec<&str> = bm.keys().chain(am.keys()).copied().collect();
    keys.sort();
    keys.dedup();
    let mine = Owner::Sovereign(them.to_string());
    let mut reached = reach(&b, them);
    reached.extend(reach(&a, them));
    // A subject that names no certificate CN matches every certificate: one
    // the render adds (or turns into one) changes what every sovereign can
    // reach, which no admission of one partner carries. One already live
    // stays bound and shown.
    for e in a
        .iter()
        .filter(|e| e.key.starts_with("subject ") && e.wildcard)
    {
        if !bm.get(e.key.as_str()).is_some_and(|x| x.wildcard) {
            return Err(format!(
                "the dry run adds {}, a subject with no certificate CN, which matches every certificate and so changes what every sovereign can reach; no admission of one partner carries that",
                e.key
            ));
        }
    }
    // What a subject with no CN already live reaches changes what every
    // sovereign can reach just the same: a policy linking it, or a rule such
    // a policy names, that the render adds, removes or changes is refused.
    let wild: BTreeSet<&str> = b
        .iter()
        .chain(a.iter())
        .filter(|e| e.key.starts_with("subject ") && e.wildcard)
        .map(|e| e.id.as_str())
        .collect();
    let mut via: BTreeMap<String, String> = BTreeMap::new();
    for e in b
        .iter()
        .chain(a.iter())
        .filter(|e| e.key.starts_with("policy "))
    {
        if let Some(s) = e.subjects.iter().find(|s| wild.contains(s.as_str())) {
            via.entry(e.key.clone())
                .or_insert_with(|| format!("subject {s}"));
            for r in &e.rules {
                via.entry(format!("rule {r}"))
                    .or_insert_with(|| format!("subject {s}"));
            }
        }
    }
    for (k, s) in &via {
        if bm.get(k.as_str()).map(|e| &e.canon) != am.get(k.as_str()).map(|e| &e.canon) {
            return Err(format!(
                "the dry run changes {k}, which {s}, a subject with no certificate CN, reaches: it matches every certificate, so the change alters what every sovereign can reach; no admission of one partner carries that"
            ));
        }
    }
    // access_control.enabled and default_permission decide what every
    // sovereign can reach: a render that adds, removes or changes either is
    // refused, as an added subject with no CN is.
    for k in ["setting enabled", "setting default_permission"] {
        let (was, now) = (bm.get(k).map(|e| &e.canon), am.get(k).map(|e| &e.canon));
        if was != now {
            return Err(format!(
                "the dry run changes {k} ({} to {}), which decides what every sovereign can reach; no admission of one partner carries that",
                was.map_or("unset", |s| s.as_str()),
                now.map_or("unset", |s| s.as_str())
            ));
        }
    }
    let mut out = Changes::default();
    let mut others: Vec<String> = Vec::new();
    for k in keys {
        let (x, y) = (bm.get(k), am.get(k));
        let owners: Vec<&Owner> = x.iter().chain(y.iter()).map(|e| &e.owner).collect();
        let differs = x.map(|e| &e.canon) != y.map(|e| &e.canon);
        if owners.contains(&&mine) && owners.iter().any(|o| **o != mine) {
            return Err(format!(
                "{k} is this partner's on one side of the dry run and not on the other"
            ));
        }
        if differs {
            for o in &owners {
                match o {
                    Owner::Sovereign(s) if *s != them => others.push(s.clone()),
                    Owner::Unclear(w) => others.push(format!(
                        "{w} (not a sovereign's by the template's id grammar)"
                    )),
                    _ => {}
                }
            }
        }
        let state = match (x, y) {
            (None, Some(_)) => "added",
            (Some(_), None) => "removed",
            _ if differs => "changed",
            _ => "same",
        };
        let shown = y.or(x).map(|e| e.canon.as_str()).unwrap_or("-");
        if reached.contains(k) {
            if state != "same" {
                out.partner_changed += 1;
            }
            out.bound.push_str(&format!(
                "{k}\t{state}\t{}\n",
                y.map(|e| e.canon.as_str()).unwrap_or("-")
            ));
        } else if differs {
            out.other.push(format!("{k}\t{state}\t{shown}"));
        }
    }
    others.sort();
    others.dedup();
    if !others.is_empty() {
        return Err(format!(
            "the dry run also changes the rules of {}, which is another admission's change and never carried in this one",
            others.join(", ")
        ));
    }
    let changed_lines = hunks.iter().any(|h| h.lines.iter().any(|l| l.0 != ' '));
    if changed_lines && out.partner_changed == 0 && out.other.is_empty() {
        return Err("the dry run's diff changes lines of the configuration but no parsed value (a comment or the layout only); such a diff cannot be told from one that hides a change".into());
    }
    out.hunks = hunks.into_iter().map(|h| h.text).collect();
    out.after = after;
    Ok(out)
}

/// The live configuration `text` read after the restart against `approved`,
/// the rendered side of the dry run after placing ([`Changes::after`]): every
/// entry, the partner's, every other and the rest of the document, must be
/// the one approved, but for the portal's slot and carry subjects that reach
/// no sovereign (below). `Err` names the entries that differ, or why the text
/// could not be read.
pub fn held(text: &str, approved: &str, cns: &BTreeMap<String, String>) -> Result<(), String> {
    check_text(text, "the live configuration")?;
    let now =
        entries(text, cns).map_err(|e| format!("the live configuration does not parse: {e}"))?;
    let want =
        entries(approved, cns).map_err(|e| format!("the approved render does not parse: {e}"))?;
    // The portal splices its slot and carry subjects into the live file on
    // every slot change, the restart's wait included. One of those is left
    // out when, on both sides, it names certificate CNs but none a sovereign
    // or the partner holds, and no policy links it with a subject that does,
    // or with one that names no CN.
    let reaching: BTreeSet<&str> = now
        .iter()
        .chain(want.iter())
        .filter(|e| e.key.starts_with("subject "))
        .filter(|e| e.wildcard || !e.named.is_empty() || e.owner != Owner::Nobody)
        .map(|e| e.id.as_str())
        .collect();
    let linked: BTreeSet<&str> = now
        .iter()
        .chain(want.iter())
        .filter(|e| {
            e.key.starts_with("policy ") && e.subjects.iter().any(|s| reaching.contains(s.as_str()))
        })
        .flat_map(|e| e.subjects.iter().map(String::as_str))
        .collect();
    let portal = |e: &Entry| {
        e.key.starts_with("subject ")
            && (e.id.starts_with("slot-") || e.id.starts_with("carry-"))
            && !e.wildcard
            && e.named.is_empty()
            && e.owner == Owner::Nobody
            && !linked.contains(e.id.as_str())
    };
    let left_out: BTreeSet<String> = now
        .iter()
        .chain(want.iter())
        .map(|e| e.key.clone())
        .filter(|k| {
            now.iter()
                .chain(want.iter())
                .filter(|e| &e.key == k)
                .all(&portal)
        })
        .collect();
    let map = |es: &[Entry]| -> BTreeMap<String, String> {
        es.iter()
            .filter(|e| !left_out.contains(&e.key))
            .map(|e| (e.key.clone(), e.canon.clone()))
            .collect()
    };
    let (now, want) = (map(&now), map(&want));
    let mut differ: Vec<&str> = now
        .keys()
        .chain(want.keys())
        .map(String::as_str)
        .filter(|k| now.get(*k) != want.get(*k))
        .collect();
    differ.sort();
    differ.dedup();
    if differ.is_empty() {
        Ok(())
    } else {
        Err(differ.join(", "))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const CONFIG: &str = r#"// a core
{
  plugins: {
    storage_manager: {
      storages: {
        audit: { key_expr: "ops/**", },
        "sovereign_from_xab": {
          key_expr: "from/xab/**",
          time_to_live: 1000,
        },
      },
    },
  },
  access_control: {
    rules: [
      {
        id: "sovereign-xab-r",
        messages: ["put"],
        flows: ["egress"],
        permission: "allow",
        key_exprs: ["from/xaa/rel-a/**"],
      },
      /* another */ { id: 'operator-w', key_exprs: ["ops/**"], },
    ],
    subjects: [
      { id: "sovereign-xab", cert_common_names: ["fed.xab.xaa.01"] },
      { id: "sovereign-xab-republisher", cert_common_names: ["fed.xaa.xab.republisher.01"] },
      { id: "operator", cert_common_names: ["op"] },
    ],
    policies: [
      { rules: ["sovereign-xab-r"], subjects: ["sovereign-xab"] },
    ],
  },
}
"#;

    fn cns() -> BTreeMap<String, String> {
        [
            ("fed.xab.xaa.01", "xab"),
            ("fed.xaa.xab.republisher.01", "xab"),
            ("fed.xac.xaa.01", "xac"),
        ]
        .iter()
        .map(|(a, b)| (a.to_string(), b.to_string()))
        .collect()
    }

    fn diff(before: &str, after: &str) -> String {
        // A one-hunk diff of the whole file, as `--- before` / `+++ after`.
        let (b, a): (Vec<&str>, Vec<&str>) = (before.lines().collect(), after.lines().collect());
        let mut d = format!(
            "--- before: /c\n+++ after\n@@ -1,{} +1,{} @@\n",
            b.len(),
            a.len()
        );
        for l in &b {
            d.push_str(&format!("-{l}\n"));
        }
        for l in &a {
            d.push_str(&format!("+{l}\n"));
        }
        d
    }

    #[test]
    fn entries_are_read_by_id_with_their_owner() {
        let e = entries(CONFIG, &cns()).unwrap();
        let get = |k: &str| e.iter().find(|x| x.key == k).unwrap();
        assert_eq!(
            get("rule sovereign-xab-r").owner,
            Owner::Sovereign("xab".into())
        );
        assert_eq!(get("rule operator-w").owner, Owner::Nobody);
        assert_eq!(
            get("subject sovereign-xab-republisher").owner,
            Owner::Sovereign("xab".into())
        );
        assert_eq!(
            get(r#"policy ["sovereign-xab"] -> ["sovereign-xab-r"]"#).owner,
            Owner::Sovereign("xab".into())
        );
        assert_eq!(
            get("storage sovereign_from_xab").owner,
            Owner::Sovereign("xab".into())
        );
        assert_eq!(get("storage audit").owner, Owner::Nobody);
    }

    #[test]
    fn the_id_grammar_is_exact() {
        assert_eq!(
            id_owner("sovereign-xab-w", false),
            Owner::Sovereign("xab".into())
        );
        assert_eq!(
            id_owner("sovereign-xab-rp-w-interest", false),
            Owner::Sovereign("xab".into())
        );
        // An id that merely extends the partner's prefix is another sovereign's.
        assert_eq!(
            id_owner("sovereign-xab-old-w", false),
            Owner::Sovereign("xab-old".into())
        );
        assert_eq!(
            id_owner("sovereign-xab", true),
            Owner::Sovereign("xab".into())
        );
        assert_eq!(
            id_owner("sovereign-Xab", true),
            Owner::Unclear("sovereign-Xab".into())
        );
        assert_eq!(
            id_owner("sovereign-xab-x", false),
            Owner::Unclear("sovereign-xab-x".into())
        );
        assert_eq!(id_owner("operator", true), Owner::Nobody);
        assert!(
            valid_sovereign("xab-two")
                && !valid_sovereign("x")
                && !valid_sovereign("Xab")
                && !valid_sovereign("x.b")
        );
        assert!(valid_cn("fed.xab.xaa.01") && !valid_cn("fed\\.x") && !valid_cn(""));
    }

    /// Every suffix the role's template gives a sovereign's rule or subject id
    /// is in the lists: a new one fails this test until it is added.
    #[test]
    fn the_suffix_lists_hold_every_suffix_the_template_renders() {
        let t = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../ops/ansible/roles/goat-zenoh/templates/config.json5.j2"),
        )
        .unwrap();
        let re = regex::Regex::new(r#"id: "sovereign-\{\{ _p\.sovereign \}\}([^"]*)""#).unwrap();
        let found: Vec<String> = re.captures_iter(&t).map(|c| c[1].to_string()).collect();
        assert!(found.len() >= 10, "{found:?}");
        for s in found {
            assert!(
                s.is_empty()
                    || RULE_SUFFIXES.contains(&s.as_str())
                    || SUBJECT_SUFFIXES.contains(&s.as_str()),
                "the template renders sovereign-<id>{s}, which the lists lack"
            );
        }
    }

    #[test]
    fn a_change_inside_a_partner_entry_is_the_partners_wherever_the_line_is() {
        // ADV1: the release set widened, four lines below the rule's id.
        let after = CONFIG.replace(
            r#"key_exprs: ["from/xaa/rel-a/**"]"#,
            r#"key_exprs: ["**"]"#,
        );
        let c = changes(CONFIG, &diff(CONFIG, &after), "xab", &cns()).unwrap();
        assert_eq!(c.partner_changed, 1);
        assert!(
            c.bound.contains("rule sovereign-xab-r\tchanged\t") && c.bound.contains(r#"["**"]"#),
            "{}",
            c.bound
        );
        // ADV2: the republisher CN changed.
        let after = CONFIG.replace("fed.xaa.xab.republisher.01", "fed.xaa.xab.republisher.02");
        let c = changes(CONFIG, &diff(CONFIG, &after), "xab", &cns()).unwrap();
        assert_eq!(c.partner_changed, 1, "{}", c.bound);
    }

    #[test]
    fn another_sovereigns_change_is_refused_by_name() {
        let with_xac = CONFIG.replace(
            "    policies: [",
            "    policies: [\n      { rules: [\"sovereign-xac-w\"], subjects: [\"sovereign-xac\"] },",
        );
        let widened = with_xac.replace(
            r#"rules: ["sovereign-xac-w"]"#,
            r#"rules: ["sovereign-xac-w", "sovereign-xac-r"]"#,
        );
        let e = changes(&with_xac, &diff(&with_xac, &widened), "xab", &cns()).unwrap_err();
        assert!(e.contains("xac") && e.contains("another admission"), "{e}");
        // An id extending the partner's prefix is another's, never the partner's.
        let old = CONFIG.replace("id: 'operator-w'", "id: 'sovereign-xab-old-w'");
        let e = changes(CONFIG, &diff(CONFIG, &old), "xab", &cns()).unwrap_err();
        assert!(e.contains("xab-old"), "{e}");
        // ADV3: an uppercase id is nobody's to admit, and refused.
        let up = CONFIG.replace("id: 'operator-w'", "id: 'sovereign-Xac-w'");
        let e = changes(CONFIG, &diff(CONFIG, &up), "xab", &cns()).unwrap_err();
        assert!(e.contains("sovereign-Xac-w"), "{e}");
        // ADV4: a CN written with an escape is the parsed CN: another's.
        let esc = CONFIG.replace(
            r#"cert_common_names: ["op"]"#,
            r#"cert_common_names: ["fed.xac.xaa.01"]"#,
        );
        let e = changes(CONFIG, &diff(CONFIG, &esc), "xab", &cns()).unwrap_err();
        assert!(e.contains("xac"), "{e}");
    }

    #[test]
    fn other_changes_are_kept_apart_and_a_hunk_must_fit() {
        let after = CONFIG.replace(
            r#"cert_common_names: ["op"]"#,
            r#"cert_common_names: ["op2"]"#,
        );
        let line = CONFIG
            .lines()
            .position(|l| l.contains(r#"["op"]"#))
            .unwrap()
            + 1;
        let d = format!(
            "--- before: /c\n+++ after\n@@ -{line},1 +{line},1 @@\n-{}\n+{}\n",
            CONFIG.lines().nth(line - 1).unwrap(),
            after.lines().nth(line - 1).unwrap()
        );
        let c = changes(CONFIG, &d, "xab", &cns()).unwrap();
        assert_eq!((c.partner_changed, c.other.len(), c.hunks.len()), (0, 1, 1));
        assert!(
            c.other_text().starts_with("subject operator\tchanged\t"),
            "{}",
            c.other_text()
        );
        assert!(
            c.bound.contains("rule sovereign-xab-r\tsame\t"),
            "{}",
            c.bound
        );
        let bad = d.replace(
            &format!("-{}", CONFIG.lines().nth(line - 1).unwrap()),
            "-not this line",
        );
        assert!(apply(CONFIG, &bad).is_err());
    }

    /// The router's JSON5 reader ends a `//` comment at a carriage return,
    /// U+2028 and U+2029 as well as a newline, and a backslash before any of
    /// them continues a string on the next line: this reads them the same.
    #[test]
    fn line_terminators_end_a_comment_and_continue_a_string_as_json5_does() {
        for sep in ["\r", "\u{2028}", "\u{2029}"] {
            let t =
                format!("{{\n  a: [\"op\", // n{sep}\"evil\",\n  ],\n  b: \"ab\\{sep}cd\",\n}}\n");
            let v = parse(&t).unwrap().to_json();
            assert_eq!(v["a"], serde_json::json!(["op", "evil"]), "{sep:?}: {v}");
            assert_eq!(v["b"], serde_json::json!("abcd"), "{sep:?}: {v}");
        }
        let v = parse("{b: \"ab\\\r\ncd\"}").unwrap().to_json();
        assert_eq!(v["b"], serde_json::json!("abcd"), "{v}");
    }

    /// Text the router may read otherwise than this parser (a carriage
    /// return, U+2028, U+2029, other whitespace or control characters) is
    /// refused on either side of the dry run, by its code point and line.
    #[test]
    fn a_configuration_with_a_character_json5_reads_otherwise_is_refused() {
        let cns = BTreeMap::new();
        for (c, code) in [
            ("\r", "U+000D"),
            ("\u{2028}", "U+2028"),
            ("\u{2029}", "U+2029"),
            ("\u{a0}", "U+00A0"),
            ("\u{feff}", "U+FEFF"),
            ("\u{b}", "U+000B"),
        ] {
            let live = CONFIG.replacen("// a core", &format!("// a core{c}x"), 1);
            let e = changes(&live, "", "xab", &cns).unwrap_err();
            assert!(e.contains(code) && e.contains("line 1"), "{code}: {e}");
            let diff = format!("@@ -1,1 +1,1 @@\n-// a core\n+// a core{c}x\n");
            let e = changes(CONFIG, &diff, "xab", &cns).unwrap_err();
            assert!(e.contains(code), "{code} in the render: {e}");
        }
        // Other text outside ASCII (the template's own comments hold dashes)
        // reads the same for both.
        let live = CONFIG.replacen("// a core", "// a core \u{2014} \u{a7}1", 1);
        assert!(changes(&live, "", "xab", &cns).is_ok());
    }

    /// A hunk must hold the lines its `@@` header counts.
    #[test]
    fn a_hunk_must_hold_the_lines_its_header_counts() {
        let before = "a\nb\nc\n";
        assert!(apply(before, "@@ -1,2 +1,2 @@\n a\n-b\n+B\n").is_ok());
        for bad in [
            "@@ -1,2 +1,2 @@\n a\n-b\n+B\n+C\n",
            "@@ -1,2 +1,2 @@\n a\n-b\n",
            "@@ -1,3 +1,3 @@\n a\n-b\n+B\n",
        ] {
            let e = apply(before, bad).unwrap_err();
            assert!(e.contains("header"), "{bad}: {e}");
        }
    }

    /// A change is read by parsed entry, never by the lines it sits on: a new
    /// allow-everything rule, a subject with no CN (every certificate) and a
    /// policy linking them, each written on the line of an unchanged entry
    /// or of the partner's, are read and bound (the subject with no CN reaches
    /// the partner), never lost.
    #[test]
    fn a_change_on_another_entrys_line_is_read_by_entry() {
        let base = CONFIG.replace(
            "    policies: [\n",
            "    policies: [\n      { rules: [\"operator-w\"], subjects: [\"operator\"] },\n",
        );
        let rule = r#" { id: "all", messages: ["put"], flows: ["ingress"], permission: "allow", key_exprs: ["**"] },"#;
        let op_rule = r#"      /* another */ { id: 'operator-w', key_exprs: ["ops/**"], },"#;
        let op_subject = r#"      { id: "operator", cert_common_names: ["op"] },"#;
        let op_policy = r#"      { rules: ["operator-w"], subjects: ["operator"] },"#;
        let xab_policy = r#"      { rules: ["sovereign-xab-r"], subjects: ["sovereign-xab"] },"#;
        for (subject, policy_on) in [
            // A subject with no CN, added: it reaches every sovereign, refused.
            (r#" { id: "any", link_protocols: ["tls"] },"#, op_policy),
            (r#" { id: "any", link_protocols: ["tls"] },"#, xab_policy),
            // A subject with another CN: read and shown, wherever its lines are.
            (r#" { id: "any", cert_common_names: ["op2"] },"#, op_policy),
            (r#" { id: "any", cert_common_names: ["op2"] },"#, xab_policy),
        ] {
            let policy = r#" { rules: ["all"], subjects: ["any"] },"#;
            let after = base
                .replacen(op_rule, &format!("{op_rule}{rule}"), 1)
                .replacen(op_subject, &format!("{op_subject}{subject}"), 1)
                .replacen(policy_on, &format!("{policy_on}{policy}"), 1);
            let r = changes(&base, &diff(&base, &after), "xab", &cns());
            if subject.contains("link_protocols") {
                let e = r.unwrap_err();
                assert!(
                    e.contains("subject any") && e.contains("no certificate CN"),
                    "{e}"
                );
                continue;
            }
            let c = r.unwrap();
            let other = c.other_text();
            for k in ["rule all\tadded\t", "subject any\tadded\t"] {
                assert!(other.contains(k), "{k}: {other}");
            }
            assert!(
                other.lines().any(|l| l.starts_with("policy ")
                    && l.contains("any")
                    && l.contains("\tadded\t")),
                "{other}"
            );
        }
    }

    /// What the partner can reach is bound: a rule a partner policy names, a
    /// subject with no CN and what its policies link, and the access-control
    /// settings.
    #[test]
    fn what_the_partner_can_reach_is_bound() {
        let named = CONFIG.replace(
            r#"{ rules: ["sovereign-xab-r"], subjects: ["sovereign-xab"] }"#,
            r#"{ rules: ["sovereign-xab-r", "operator-w"], subjects: ["sovereign-xab"] }"#,
        );
        let wild = CONFIG
            .replace(
                r#"      { id: "operator", cert_common_names: ["op"] },"#,
                "      { id: \"operator\", cert_common_names: [\"op\"] },\n      { id: \"any\", link_protocols: [\"tls\"] },",
            )
            .replace(
                "    policies: [\n",
                "    policies: [\n      { rules: [\"operator-w\"], subjects: [\"any\"] },\n",
            );
        // Through a subject with no CN the same change is refused
        // (a_grant_reached_through_a_live_subject_without_a_cn_is_refused).
        let after = wild.replace(r#"key_exprs: ["ops/**"]"#, r#"key_exprs: ["**"]"#);
        assert!(changes(&wild, &diff(&wild, &after), "xab", &cns()).is_err());
        let after = named.replace(r#"key_exprs: ["ops/**"]"#, r#"key_exprs: ["**"]"#);
        let c = changes(&named, &diff(&named, &after), "xab", &cns()).unwrap();
        assert!(
            c.bound.contains("rule operator-w\tchanged\t"),
            "{}",
            c.bound
        );
        assert!(!c.other_text().contains("operator-w"), "{}", c.other_text());
        let set = CONFIG.replace(
            "  access_control: {\n",
            "  access_control: {\n    enabled: true,\n    default_permission: \"deny\",\n",
        );
        // Unchanged, they are bound and shown with the partner's entries
        // (a change to either is refused:
        // a_change_to_the_access_control_settings_is_refused).
        let after = set.replace(r#"key_exprs: ["ops/**"]"#, r#"key_exprs: ["ops/a/**"]"#);
        let c = changes(&set, &diff(&set, &after), "xab", &cns()).unwrap();
        for k in [
            "setting default_permission\tsame\t",
            "setting enabled\tsame\t",
        ] {
            assert!(c.bound.contains(k), "{k}: {}", c.bound);
        }
    }

    /// `access_control.enabled` and `default_permission` decide every
    /// sovereign's reach: a render that adds, removes or changes either is
    /// refused, as an added subject with no CN is.
    #[test]
    fn a_change_to_the_access_control_settings_is_refused() {
        let set = CONFIG.replace(
            "  access_control: {\n",
            "  access_control: {\n    enabled: true,\n    default_permission: \"deny\",\n",
        );
        for (from, to, k) in [
            (
                "default_permission: \"deny\"",
                "default_permission: \"allow\"",
                "setting default_permission",
            ),
            (
                "    default_permission: \"deny\",\n",
                "",
                "setting default_permission",
            ),
            ("enabled: true", "enabled: false", "setting enabled"),
            ("    enabled: true,\n", "", "setting enabled"),
        ] {
            let after = set.replace(from, to);
            let e = changes(&set, &diff(&set, &after), "xab", &cns()).unwrap_err();
            assert!(e.contains(k) && e.contains("every sovereign"), "{k}: {e}");
        }
        let e = changes(CONFIG, &diff(CONFIG, &set), "xab", &cns()).unwrap_err();
        assert!(e.contains("setting "), "{e}");
    }

    /// Zenoh refuses a configuration with a duplicate key or an access-control
    /// rule or subject without an id: refused here, before anything is placed.
    #[test]
    fn duplicate_keys_and_entries_without_an_id_are_refused() {
        assert!(parse("{a: 1, a: 2}").unwrap_err().contains("duplicate"));
        assert!(parse("{a: {b: 1, 'b': 2}}")
            .unwrap_err()
            .contains("duplicate"));
        let dup = CONFIG.replace(
            r#"cert_common_names: ["op"]"#,
            r#"cert_common_names: ["op"], cert_common_names: ["fed.xac.xaa.01"]"#,
        );
        let e = changes(CONFIG, &diff(CONFIG, &dup), "xab", &cns()).unwrap_err();
        assert!(e.contains("duplicate"), "{e}");
        let noid = CONFIG.replace("id: 'operator-w', ", "");
        let e = changes(CONFIG, &diff(CONFIG, &noid), "xab", &cns()).unwrap_err();
        assert!(e.contains("without an id"), "{e}");
    }

    /// A policy is known by its subjects and rules, not its place: one
    /// inserted before another with the same subjects is read as added.
    #[test]
    fn a_policy_inserted_before_another_with_the_same_subjects_is_added() {
        let base = CONFIG.replace(
            "    policies: [\n",
            "    policies: [\n      { rules: [\"operator-w\"], subjects: [\"operator\"] },\n",
        );
        let after = base.replace(
            "    policies: [\n",
            "    policies: [\n      { rules: [\"sovereign-xab-r\"], subjects: [\"operator\"] },\n",
        );
        let c = changes(&base, &diff(&base, &after), "xab", &cns()).unwrap();
        assert!(
            c.bound.lines().any(|l| l.starts_with("policy ")
                && l.contains("sovereign-xab-r")
                && l.contains("operator")
                && l.contains("\tadded\t")),
            "{}",
            c.bound
        );
        assert!(
            !c.other_text().contains("operator-w"),
            "the other policy is the same: {}",
            c.other_text()
        );
    }

    /// A diff that changes lines but no parsed value (a comment) cannot be
    /// told from one that hides a change: refused.
    #[test]
    fn a_diff_that_changes_no_parsed_value_is_refused() {
        let after = CONFIG.replacen("// a core", "// a core, again", 1);
        let e = changes(CONFIG, &diff(CONFIG, &after), "xab", &cns()).unwrap_err();
        assert!(e.contains("no parsed value"), "{e}");
    }

    /// JSON5 refuses a raw newline inside a string; so does this.
    #[test]
    fn a_raw_newline_inside_a_string_is_refused() {
        assert!(parse("{a: \"x\ny\"}").is_err());
    }

    /// A policy is keyed by its subject and rule lists as JSON, so lists that
    /// read alike joined by commas are two policies.
    #[test]
    fn policy_keys_are_their_lists_as_json() {
        let t = r#"{ access_control: { policies: [
          { subjects: ["a,b"], rules: ["x"] },
          { subjects: ["a", "b"], rules: ["x"] },
        ] } }"#;
        let keys: Vec<String> = entries(t, &BTreeMap::new())
            .unwrap()
            .into_iter()
            .map(|e| e.key)
            .filter(|k| k.starts_with("policy "))
            .collect();
        assert_eq!(keys.len(), 2, "{keys:?}");
        assert!(keys.iter().all(|k| !k.contains(" #")), "{keys:?}");
        assert_ne!(keys[0], keys[1]);
    }

    /// Zenoh refuses two rules or two subjects with one id.
    #[test]
    fn a_duplicate_rule_or_subject_id_is_refused() {
        for t in [
            r#"{ access_control: { rules: [ { id: "a" }, { id: "a" } ] } }"#,
            r#"{ access_control: { subjects: [ { id: "s", cert_common_names: ["x"] }, { id: "s", cert_common_names: ["y"] } ] } }"#,
        ] {
            let e = entries(t, &BTreeMap::new()).unwrap_err();
            assert!(e.contains("duplicate"), "{e}");
        }
    }

    /// A string decodes to printable ASCII only: an escape that decodes to a
    /// control character or anything outside ASCII is refused, so an id, CN
    /// or name is the text shown and bound.
    #[test]
    fn a_string_that_decodes_outside_printable_ascii_is_refused() {
        for t in [
            r#"{a: "x\nb"}"#,
            r#"{a: "x\u0001"}"#,
            r#"{a: 'x\x7f'}"#,
            r#"{a: "\u202e"}"#,
            r#"{"a\tb": 1}"#,
        ] {
            assert!(parse(t).is_err(), "{t}");
        }
        assert_eq!(
            parse(r#"{a: "fed\u002exab"}"#).unwrap().to_json()["a"],
            "fed.xab"
        );
    }

    /// A bare word is its JSON5 value: a hex number is the number, and
    /// Infinity, NaN and other words never equal a quoted string.
    #[test]
    fn a_bare_word_is_never_a_string() {
        let v = parse(r#"{a: 0x10, b: Infinity, c: "<Infinity>", d: "Infinity", e: +1}"#)
            .unwrap()
            .to_json();
        assert_eq!(v["a"], serde_json::json!(16));
        assert_eq!(v["e"], serde_json::json!(1));
        assert_ne!(v["b"], v["c"]);
        assert_ne!(v["b"], v["d"]);
    }

    /// A subject that names this partner's CN reaches the partner whatever
    /// else it names: its policies and their rules are bound.
    #[test]
    fn a_subject_naming_the_partners_cn_beside_another_is_reached() {
        let base = CONFIG
            .replace(
                r#"cert_common_names: ["op"]"#,
                r#"cert_common_names: ["op", "fed.xab.xaa.01", "fed.xac.xaa.01"]"#,
            )
            .replace(
                "    policies: [\n",
                "    policies: [\n      { rules: [\"operator-w\"], subjects: [\"operator\"] },\n",
            );
        let after = base.replace(r#"key_exprs: ["ops/**"]"#, r#"key_exprs: ["**"]"#);
        let c = changes(&base, &diff(&base, &after), "xab", &cns()).unwrap();
        assert!(
            c.bound.contains("rule operator-w\tchanged\t"),
            "{}",
            c.bound
        );
        assert!(c.bound.contains("subject operator\tsame\t"), "{}", c.bound);
    }

    /// Nesting deeper than any rendered configuration is refused, never a
    /// stack overflow.
    #[test]
    fn nesting_deeper_than_the_limit_is_refused() {
        let deep = |n: usize| format!("{}{}", "[".repeat(n), "]".repeat(n));
        let e = parse(&deep(200)).unwrap_err();
        assert!(e.contains("deep"), "{e}");
        assert!(parse(&deep(1_000_000)).unwrap_err().contains("deep"));
        assert!(parse(&deep(20)).is_ok());
    }

    /// A subject that names no certificate CN matches every certificate, so
    /// one an admission adds changes every sovereign's reach: refused.
    #[test]
    fn a_subject_without_a_cn_added_by_the_render_is_refused() {
        for any in [
            r#"{ id: "any", link_protocols: ["tls"] },"#,
            r#"{ id: "any", cert_common_names: [] },"#,
        ] {
            let after = CONFIG.replace(
                "    subjects: [\n",
                &format!("    subjects: [\n      {any}\n"),
            );
            let e = changes(CONFIG, &diff(CONFIG, &after), "xab", &cns()).unwrap_err();
            assert!(
                e.contains("subject any") && e.contains("no certificate CN"),
                "{e}"
            );
        }
        // Already live, a policy added to it: refused as well (see
        // a_grant_reached_through_a_live_subject_without_a_cn_is_refused).
    }

    /// Numbers follow JSON5's grammar exactly: no leading zero, a hex number
    /// needs a digit, a sign once.
    #[test]
    fn numbers_follow_the_json5_grammar() {
        for ok in [
            "0", "7", "-7", "+7", "0.5", ".5", "5.", "1e3", "1.5E-2", "0x1F", "-0xa", "Infinity",
            "-NaN",
        ] {
            assert!(parse(&format!("{{a: {ok}}}")).is_ok(), "{ok}");
        }
        for bad in [
            "007", "01", "00.5", "0x", "1e", "--1", "+-1", ".", "1.2.3", "0b1", "1_000", "Inf",
        ] {
            assert!(parse(&format!("{{a: {bad}}}")).is_err(), "{bad}");
        }
    }

    /// Two policies with one id: Zenoh refuses the access control.
    #[test]
    fn a_duplicate_policy_id_is_refused() {
        let t = r#"{ access_control: { policies: [
          { id: "p", subjects: ["a"], rules: ["x"] },
          { id: "p", subjects: ["b"], rules: ["y"] },
        ] } }"#;
        let e = entries(t, &BTreeMap::new()).unwrap_err();
        assert!(e.contains("duplicate policy id 'p'"), "{e}");
    }

    /// A subject with no CN already live matches every certificate: a policy
    /// the render adds to it, or a change to a rule its policies name,
    /// changes what every sovereign can reach, and is refused.
    #[test]
    fn a_grant_reached_through_a_live_subject_without_a_cn_is_refused() {
        let live = CONFIG.replace(
            "    subjects: [\n",
            "    subjects: [\n      { id: \"any\", interfaces: [\"eth0\"] },\n",
        );
        // A new policy (and rule) on it.
        let rule = r#"      { id: "all", messages: ["put"], flows: ["ingress"], permission: "allow", key_exprs: ["**"] },"#;
        let after = live
            .replace("    rules: [\n", &format!("    rules: [\n{rule}\n"))
            .replace(
                "    policies: [\n",
                "    policies: [\n      { rules: [\"all\"], subjects: [\"any\"] },\n",
            );
        let e = changes(&live, &diff(&live, &after), "xab", &cns()).unwrap_err();
        assert!(
            e.contains("subject any") && e.contains("no certificate CN"),
            "{e}"
        );
        // A rule its live policy names, widened.
        let linked = live.replace(
            "    policies: [\n",
            "    policies: [\n      { rules: [\"operator-w\"], subjects: [\"any\"] },\n",
        );
        let after = linked.replace(r#"key_exprs: ["ops/**"]"#, r#"key_exprs: ["**"]"#);
        let e = changes(&linked, &diff(&linked, &after), "xab", &cns()).unwrap_err();
        assert!(
            e.contains("rule operator-w") && e.contains("no certificate CN"),
            "{e}"
        );
        // Unchanged, with another change elsewhere, it stays bound and shown.
        let after = linked.replace(
            r#"audit: { key_expr: "ops/**", },"#,
            r#"audit: { key_expr: "ops/a/**", },"#,
        );
        let c = changes(&linked, &diff(&linked, &after), "xab", &cns()).unwrap();
        assert!(c.bound.contains("subject any\tsame\t"), "{}", c.bound);
    }

    /// The read-back leaves out the portal's slot and carry subjects that
    /// name no sovereign's CN and that no policy reaching a sovereign links:
    /// the portal changes them on every slot change, the restart's wait
    /// included. One that names a sovereign's CN, or no CN at all, is
    /// compared.
    #[test]
    fn the_read_back_leaves_out_the_portals_unnamed_slot_subjects() {
        let base = CONFIG.replace(
            "    subjects: [\n",
            "    subjects: [\n      { id: \"slot-0a\", cert_common_names: [\"u-1\"] },\n      { id: \"carry-0a\", cert_common_names: [\"unassigned\"] },\n",
        );
        let moved = base
            .replace(
                r#""slot-0a", cert_common_names: ["u-1"]"#,
                r#""slot-0a", cert_common_names: ["u-2"]"#,
            )
            .replace(
                r#""carry-0a", cert_common_names: ["unassigned"]"#,
                r#""carry-0a", cert_common_names: ["c-1"]"#,
            );
        assert_eq!(held(&moved, &base, &cns()), Ok(()));
        let named = base.replace(
            r#""slot-0a", cert_common_names: ["u-1"]"#,
            r#""slot-0a", cert_common_names: ["fed.xac.xaa.01"]"#,
        );
        assert_eq!(held(&named, &base, &cns()), Err("subject slot-0a".into()));
        // Another entry still counts.
        let other = moved.replace(r#"key_exprs: ["ops/**"]"#, r#"key_exprs: ["**"]"#);
        assert_eq!(held(&other, &base, &cns()), Err("rule operator-w".into()));
    }
}
