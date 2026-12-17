// SPDX-License-Identifier: Apache-2.0
//! Gate 5 of ADR 1315, its second check: the hand-written prost structs that
//! encode and decode the event messages agree with the canonical `.proto`
//! files under `proto/events/`.
//!
//! goatcore compiles no `.proto` (no protoc, no build.rs), so nothing else ties
//! a struct to its schema. This test parses both: each `.proto` with a small
//! parser for the proto3 subset these files use, and each Rust source that
//! derives `prost::Message` with `syn`. A struct whose name is a message in
//! these files is compared with that message by field tag, and every message
//! it reaches through a field or `oneof` arm is compared the same way, whatever
//! the Rust type is called. The test refuses a struct field or arm that the
//! message does not declare, and a declared one whose name, type or label
//! (`repeated`, `optional`) differs. A struct may leave out fields and arms:
//! a reader skips what it does not know, and `goat-consistency-wire` declares
//! only its own arm.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};

/// The canonical schemas, relative to the repository root.
const PROTOS: &[&str] = &[
    "proto/events/env_health_v1.proto",
    "proto/events/fabric_health_v1.proto",
    "proto/events/operator_action_v1.proto",
    "proto/events/crypto_posture_v1.proto",
];

/// Every Rust source in goatcore that derives prost structs for these
/// messages, with the messages it must declare a struct for by that name: the
/// ones published on a topic, from which the check follows every field and
/// arm. A root renamed or removed fails the check, so a renamed struct cannot
/// drop out of it. Beyond the list, every prost struct in a listed source must
/// be compared with some message, by its name or through a field or arm, so a
/// published struct missing from the list fails too. The other readers use
/// these crates' structs. A new source must be added here;
/// `every_prost_source_is_listed` refuses one that is not.
const SOURCES: &[(&str, &[&str])] = &[
    (
        "crates/goat-cli/src/health_wire.rs",
        &[
            "EnvHealthV1",
            "FabricHealthV1",
            "ProducerFootprintV1",
            "CryptoPostureV1",
        ],
    ),
    ("crates/goat-cli/src/cmd/audit.rs", &["OperatorActionV1"]),
    (
        "ops/consistency/rust/goat-consistency-wire/src/lib.rs",
        &["EnvHealthV1", "ConsistencyReportV1"],
    ),
];

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

// ---------------------------------------------------------------- proto side

#[derive(Debug, Clone, PartialEq)]
enum Label {
    Singular,
    Optional,
    Repeated,
}

#[derive(Debug, Clone)]
struct ProtoField {
    name: String,
    ty: String,
    label: Label,
    /// The `oneof` it belongs to, if any.
    oneof: Option<String>,
}

#[derive(Debug, Default)]
struct ProtoMessage {
    fields: BTreeMap<u32, ProtoField>,
}

#[derive(Debug, Default)]
struct ProtoFile {
    messages: BTreeMap<String, ProtoMessage>,
    /// enum name -> number -> value name
    enums: BTreeMap<String, BTreeMap<i32, String>>,
}

fn strip_comments(src: &str) -> String {
    let mut out = String::new();
    let mut rest = src;
    while !rest.is_empty() {
        if let Some(r) = rest.strip_prefix("//") {
            rest = r.find('\n').map_or("", |i| &r[i..]);
        } else if let Some(r) = rest.strip_prefix("/*") {
            rest = r.find("*/").map_or("", |i| &r[i + 2..]);
        } else if rest.starts_with('"') {
            let end = rest[1..].find('"').map_or(rest.len(), |i| i + 2);
            out.push_str(&rest[..end]);
            rest = &rest[end..];
        } else {
            let c = rest.chars().next().unwrap();
            out.push(c);
            rest = &rest[c.len_utf8()..];
        }
    }
    out
}

fn tokens(src: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    for c in src.chars() {
        if c.is_alphanumeric() || c == '_' || c == '.' || c == '-' {
            cur.push(c);
        } else {
            if !cur.is_empty() {
                out.push(std::mem::take(&mut cur));
            }
            if c == '"' {
                // strings appear only in syntax/package/option lines
                out.push("\"".into());
            } else if !c.is_whitespace() {
                out.push(c.to_string());
            }
        }
    }
    if !cur.is_empty() {
        out.push(cur);
    }
    out
}

fn parse_proto(path: &str, src: &str) -> ProtoFile {
    let toks = tokens(&strip_comments(src));
    let mut file = ProtoFile::default();
    let mut i = 0;
    let at = |i: usize| toks.get(i).map(String::as_str).unwrap_or("");
    let skip_statement = |mut i: usize| {
        while at(i) != ";" && i < toks.len() {
            i += 1;
        }
        i + 1
    };
    while i < toks.len() {
        match at(i) {
            "syntax" | "package" | "import" | "option" => i = skip_statement(i),
            "message" => {
                let name = at(i + 1).to_string();
                assert_eq!(at(i + 2), "{", "{path}: message {name}: expected {{");
                i += 3;
                let mut msg = ProtoMessage::default();
                let mut oneof: Option<String> = None;
                loop {
                    match at(i) {
                        "}" if oneof.is_some() => {
                            oneof = None;
                            i += 1;
                        }
                        "}" => {
                            i += 1;
                            break;
                        }
                        "reserved" | "option" => i = skip_statement(i),
                        "oneof" => {
                            oneof = Some(at(i + 1).to_string());
                            assert_eq!(at(i + 2), "{", "{path}: {name}: oneof");
                            i += 3;
                        }
                        "message" | "enum" | "map" | "" => {
                            panic!(
                                "{path}: {name}: `{}` is outside the subset this parser reads",
                                at(i)
                            )
                        }
                        _ => {
                            let label = match at(i) {
                                "repeated" => {
                                    i += 1;
                                    Label::Repeated
                                }
                                "optional" => {
                                    i += 1;
                                    Label::Optional
                                }
                                _ => Label::Singular,
                            };
                            let (ty, fname) = (at(i).to_string(), at(i + 1).to_string());
                            assert_eq!(at(i + 2), "=", "{path}: {name}.{fname}: expected =");
                            let tag: u32 = at(i + 3)
                                .parse()
                                .unwrap_or_else(|_| panic!("{path}: {name}.{fname}: tag"));
                            let next = skip_statement(i);
                            assert!(
                                msg.fields
                                    .insert(
                                        tag,
                                        ProtoField {
                                            name: fname,
                                            ty,
                                            label,
                                            oneof: oneof.clone()
                                        }
                                    )
                                    .is_none(),
                                "{path}: {name}: tag {tag} declared twice"
                            );
                            i = next;
                        }
                    }
                }
                assert!(
                    file.messages.insert(name.clone(), msg).is_none(),
                    "{path}: {name} twice"
                );
            }
            "enum" => {
                let name = at(i + 1).to_string();
                assert_eq!(at(i + 2), "{", "{path}: enum {name}");
                i += 3;
                let mut values = BTreeMap::new();
                while at(i) != "}" {
                    if at(i) == "option" || at(i) == "reserved" {
                        i = skip_statement(i);
                        continue;
                    }
                    let vname = at(i).to_string();
                    assert_eq!(at(i + 1), "=", "{path}: {name}.{vname}");
                    let n: i32 = at(i + 2).parse().expect("enum number");
                    values.insert(n, vname);
                    i = skip_statement(i);
                }
                i += 1;
                file.enums.insert(name, values);
            }
            other => panic!("{path}: unexpected `{other}` at top level"),
        }
    }
    file
}

// ----------------------------------------------------------------- Rust side

#[derive(Debug)]
enum RustField {
    Plain {
        name: String,
        tag: u32,
        ty: String,
        label: Label,
        target: Option<String>,
    },
    Oneof {
        name: String,
        target: String,
        tags: BTreeSet<u32>,
    },
}

/// A oneof's arms: tag -> (variant, prost kind, message or enum type).
type Arms = BTreeMap<u32, (String, String, Option<String>)>;

#[derive(Debug, Default)]
struct RustSide {
    /// struct name -> (source, fields)
    structs: BTreeMap<String, Vec<(String, Vec<RustField>)>>,
    /// oneof enum name -> (source, arms: tag -> (variant, type, message type))
    oneofs: BTreeMap<String, Vec<(String, Arms)>>,
    /// enumeration name -> number -> variant
    enums: BTreeMap<String, BTreeMap<i32, String>>,
}

fn derives(attrs: &[syn::Attribute], what: &str) -> bool {
    attrs.iter().any(|a| {
        a.path().is_ident("derive")
            && a.meta
                .require_list()
                .map(|l| {
                    l.tokens
                        .to_string()
                        .split(',')
                        .any(|d| d.trim().ends_with(what))
                })
                .unwrap_or(false)
    })
}

/// The `#[prost(...)]` attribute as `key` / `key = "value"` parts.
fn prost_parts(attrs: &[syn::Attribute]) -> Option<Vec<(String, Option<String>)>> {
    let a = attrs.iter().find(|a| a.path().is_ident("prost"))?;
    let body = a.meta.require_list().ok()?.tokens.to_string();
    // Split on the commas outside quotes: `tags = "10, 11"` is one part.
    let mut parts = vec![String::new()];
    let mut quoted = false;
    for c in body.chars() {
        match c {
            '"' => {
                quoted = !quoted;
                parts.last_mut().unwrap().push(c);
            }
            ',' if !quoted => parts.push(String::new()),
            _ => parts.last_mut().unwrap().push(c),
        }
    }
    Some(
        parts
            .iter()
            .filter(|p| !p.trim().is_empty())
            .map(|p| match p.split_once('=') {
                Some((k, v)) => (
                    k.trim().to_string(),
                    Some(v.trim().trim_matches('"').to_string()),
                ),
                None => (p.trim().to_string(), None),
            })
            .collect(),
    )
}

/// The innermost named type: `Option<Vec<T>>` -> `T`.
fn inner_type(ty: &syn::Type) -> String {
    if let syn::Type::Path(p) = ty {
        let seg = p.path.segments.last().unwrap();
        if let syn::PathArguments::AngleBracketed(args) = &seg.arguments {
            if let Some(syn::GenericArgument::Type(t)) = args.args.first() {
                return inner_type(t);
            }
        }
        return seg.ident.to_string();
    }
    String::new()
}

fn last_segment(path: &str) -> String {
    path.rsplit("::").next().unwrap_or(path).trim().to_string()
}

fn plain_field(name: String, parts: &[(String, Option<String>)], rust_ty: &syn::Type) -> RustField {
    let get = |k: &str| {
        parts
            .iter()
            .find(|(pk, _)| pk == k)
            .and_then(|(_, v)| v.clone())
    };
    let has = |k: &str| parts.iter().any(|(pk, _)| pk == k);
    let tag: u32 = get("tag").and_then(|t| t.parse().ok()).expect("prost tag");
    let label = if has("repeated") {
        Label::Repeated
    } else if has("optional") {
        Label::Optional
    } else {
        Label::Singular
    };
    let (ty, target) = if let Some(e) = get("enumeration") {
        ("enum".to_string(), Some(last_segment(&e)))
    } else if has("message") {
        ("message".to_string(), Some(inner_type(rust_ty)))
    } else {
        let scalar = parts
            .iter()
            .find(|(k, v)| {
                v.is_none() && !["repeated", "optional", "packed", "required"].contains(&k.as_str())
            })
            .map(|(k, _)| k.clone())
            .expect("prost scalar type");
        (scalar, None)
    };
    RustField::Plain {
        name,
        tag,
        ty,
        label,
        target,
    }
}

fn collect_items(src_name: &str, items: &[syn::Item], side: &mut RustSide) {
    for item in items {
        match item {
            syn::Item::Mod(m) => {
                if let Some((_, inner)) = &m.content {
                    collect_items(src_name, inner, side);
                }
            }
            syn::Item::Struct(s) if derives(&s.attrs, "Message") => {
                let mut fields = Vec::new();
                for f in &s.fields {
                    let Some(parts) = prost_parts(&f.attrs) else {
                        continue;
                    };
                    let name = f
                        .ident
                        .as_ref()
                        .unwrap()
                        .to_string()
                        .trim_start_matches("r#")
                        .to_string();
                    let get = |k: &str| {
                        parts
                            .iter()
                            .find(|(pk, _)| pk == k)
                            .and_then(|(_, v)| v.clone())
                    };
                    if let Some(target) = get("oneof") {
                        let tags = get("tags")
                            .expect("oneof tags")
                            .split(',')
                            .map(|t| t.trim().parse().expect("oneof tag"))
                            .collect();
                        fields.push(RustField::Oneof {
                            name,
                            target: last_segment(&target),
                            tags,
                        });
                    } else {
                        fields.push(plain_field(name, &parts, &f.ty));
                    }
                }
                side.structs
                    .entry(s.ident.to_string())
                    .or_default()
                    .push((src_name.to_string(), fields));
            }
            syn::Item::Enum(e) if derives(&e.attrs, "Oneof") => {
                let mut arms = BTreeMap::new();
                for v in &e.variants {
                    let parts = prost_parts(&v.attrs).expect("oneof arm attribute");
                    let syn::Fields::Unnamed(u) = &v.fields else {
                        panic!("oneof arm shape")
                    };
                    let ty = &u.unnamed.first().unwrap().ty;
                    let RustField::Plain {
                        tag, ty, target, ..
                    } = plain_field(v.ident.to_string(), &parts, ty)
                    else {
                        unreachable!()
                    };
                    arms.insert(tag, (v.ident.to_string(), ty, target));
                }
                side.oneofs
                    .entry(e.ident.to_string())
                    .or_default()
                    .push((src_name.to_string(), arms));
            }
            syn::Item::Enum(e) if derives(&e.attrs, "Enumeration") => {
                let mut values = BTreeMap::new();
                for v in &e.variants {
                    let Some((_, syn::Expr::Lit(lit))) = &v.discriminant else {
                        panic!(
                            "{src_name}: {}::{} needs an explicit number",
                            e.ident, v.ident
                        )
                    };
                    let syn::Lit::Int(n) = &lit.lit else {
                        panic!("enum number")
                    };
                    values.insert(n.base10_parse().unwrap(), v.ident.to_string());
                }
                side.enums.insert(e.ident.to_string(), values);
            }
            _ => {}
        }
    }
}

fn rust_side() -> RustSide {
    let mut side = RustSide::default();
    for (src, _) in SOURCES {
        let text =
            fs::read_to_string(repo_root().join(src)).unwrap_or_else(|e| panic!("{src}: {e}"));
        let file = syn::parse_file(&text).unwrap_or_else(|e| panic!("{src}: {e}"));
        collect_items(src, &file.items, &mut side);
    }
    side
}

// ---------------------------------------------------------------- comparison

fn snake(upper_camel: &str) -> String {
    let mut out = String::new();
    for (i, c) in upper_camel.chars().enumerate() {
        if c.is_uppercase() && i > 0 {
            out.push('_');
        }
        out.extend(c.to_lowercase());
    }
    out
}

/// What prost-build names a proto3 scalar or message field in `#[prost(...)]`.
fn proto_kind(ty: &str, protos: &ProtoFile) -> String {
    match ty {
        "double" | "float" | "int32" | "int64" | "uint32" | "uint64" | "sint32" | "sint64"
        | "fixed32" | "fixed64" | "sfixed32" | "sfixed64" | "bool" | "string" | "bytes" => {
            ty.to_string()
        }
        t if protos.enums.contains_key(t) => "enum".to_string(),
        _ => "message".to_string(),
    }
}

struct Checker<'a> {
    protos: &'a ProtoFile,
    rust: &'a RustSide,
    errors: Vec<String>,
    seen: BTreeSet<(String, String, String)>,
}

impl Checker<'_> {
    fn struct_vs_message(
        &mut self,
        src: &str,
        fields: &[RustField],
        rust_name: &str,
        msg_name: &str,
    ) {
        if !self
            .seen
            .insert((src.into(), rust_name.into(), msg_name.into()))
        {
            return;
        }
        let Some(msg) = self.protos.messages.get(msg_name) else {
            self.errors.push(format!(
                "{src}: {rust_name}: no message {msg_name} in proto/events"
            ));
            return;
        };
        for f in fields {
            match f {
                RustField::Plain {
                    name,
                    tag,
                    ty,
                    label,
                    target,
                } => {
                    let at = format!("{src}: {rust_name}.{name} (tag {tag}) vs {msg_name}");
                    let Some(p) = msg.fields.get(tag) else {
                        self.errors
                            .push(format!("{at}: the message declares no tag {tag}"));
                        continue;
                    };
                    if let Some(group) = &p.oneof {
                        self.errors
                            .push(format!("{at}: tag {tag} is an arm of oneof {group}"));
                        continue;
                    }
                    self.field(&at, name, ty, label, target.as_deref(), p, src);
                }
                RustField::Oneof { name, target, tags } => {
                    let at = format!("{src}: {rust_name}.{name} vs {msg_name}");
                    let groups: BTreeSet<_> = tags
                        .iter()
                        .map(|t| msg.fields.get(t).and_then(|p| p.oneof.clone()))
                        .collect();
                    match groups.iter().next() {
                        Some(Some(g)) if groups.len() == 1 => {
                            if g != name {
                                self.errors
                                    .push(format!("{at}: oneof is `{g}` in the proto"));
                            }
                        }
                        _ => {
                            let missing: Vec<_> = tags
                                .iter()
                                .filter(|t| msg.fields.get(t).is_none_or(|p| p.oneof.is_none()))
                                .collect();
                            self.errors.push(format!(
                                "{at}: tags {tags:?} are not all arms of one oneof in the proto (no arm {missing:?})"
                            ));
                            continue;
                        }
                    }
                    let Some(defs) = self.rust.oneofs.get(target) else {
                        self.errors
                            .push(format!("{at}: no `prost::Oneof` enum {target}"));
                        continue;
                    };
                    for (osrc, arms) in defs
                        .iter()
                        .filter(|(s, _)| s == src)
                        .chain(defs.iter())
                        .take(1)
                    {
                        let arm_tags: BTreeSet<u32> = arms.keys().copied().collect();
                        if &arm_tags != tags {
                            self.errors.push(format!(
                                "{osrc}: {target}: arms {arm_tags:?} but `tags` names {tags:?}"
                            ));
                        }
                        for (tag, (variant, ty, inner)) in arms {
                            let at =
                                format!("{osrc}: {target}::{variant} (tag {tag}) vs {msg_name}");
                            match msg.fields.get(tag) {
                                Some(p) => self.field(
                                    &at,
                                    &snake(variant),
                                    ty,
                                    &Label::Singular,
                                    inner.as_deref(),
                                    p,
                                    osrc,
                                ),
                                None => self
                                    .errors
                                    .push(format!("{at}: the message declares no tag {tag}")),
                            }
                        }
                    }
                }
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn field(
        &mut self,
        at: &str,
        name: &str,
        ty: &str,
        label: &Label,
        target: Option<&str>,
        p: &ProtoField,
        src: &str,
    ) {
        if name != p.name {
            self.errors
                .push(format!("{at}: named `{}` in the proto", p.name));
        }
        let pk = proto_kind(&p.ty, self.protos);
        if ty != pk {
            self.errors
                .push(format!("{at}: `{ty}` here, `{}` in the proto", p.ty));
            return;
        }
        if *label != p.label {
            self.errors
                .push(format!("{at}: {label:?} here, {:?} in the proto", p.label));
        }
        match (ty, target) {
            ("message", Some(t)) => {
                let defs = self.rust.structs.get(t).map(|d| {
                    d.iter()
                        .find(|(s, _)| s == src)
                        .or_else(|| d.first())
                        .map(|(s, f)| (s.clone(), f))
                });
                match defs.flatten() {
                    Some((s, f)) => self.struct_vs_message(&s, f, t, &p.ty),
                    None => self
                        .errors
                        .push(format!("{at}: no `prost::Message` struct {t}")),
                }
            }
            ("enum", Some(t)) => self.enum_vs_enum(at, t, &p.ty),
            _ => {}
        }
    }

    fn enum_vs_enum(&mut self, at: &str, rust_enum: &str, proto_enum: &str) {
        let (Some(r), Some(p)) = (
            self.rust.enums.get(rust_enum),
            self.protos.enums.get(proto_enum),
        ) else {
            self.errors.push(format!(
                "{at}: enum {rust_enum} / {proto_enum} not found on both sides"
            ));
            return;
        };
        for (n, variant) in r {
            match p.get(n) {
                Some(pv) if snake(variant).to_uppercase() == *pv => {}
                Some(pv) => self.errors.push(format!(
                    "{at}: {rust_enum} {n} is {variant} here, {pv} in the proto"
                )),
                None => self.errors.push(format!(
                    "{at}: {proto_enum} declares no value {n} ({variant})"
                )),
            }
        }
    }
}

fn proto_side() -> ProtoFile {
    let mut all = ProtoFile::default();
    for path in PROTOS {
        let src =
            fs::read_to_string(repo_root().join(path)).unwrap_or_else(|e| panic!("{path}: {e}"));
        let f = parse_proto(path, &src);
        for (k, v) in f.messages {
            assert!(
                all.messages.insert(k.clone(), v).is_none(),
                "{k} declared in two files"
            );
        }
        all.enums.extend(f.enums);
    }
    all
}

fn check(
    protos: &ProtoFile,
    rust: &RustSide,
    required: &[(&str, &[&str])],
) -> (Vec<String>, usize) {
    let mut c = Checker {
        protos,
        rust,
        errors: Vec::new(),
        seen: BTreeSet::new(),
    };
    for (src, roots) in required {
        for root in *roots {
            let declared = rust
                .structs
                .get(*root)
                .is_some_and(|d| d.iter().any(|(s, _)| s == src));
            if !declared {
                c.errors.push(format!(
                    "{src}: declares no prost struct {root}, a message it must decode by that name \
                     (a renamed root would drop out of this check): rename it back, or change SOURCES"
                ));
            }
            if !protos.messages.contains_key(*root) {
                c.errors.push(format!(
                    "{src}: required root {root} is no message in proto/events"
                ));
            }
        }
    }
    let mut roots = 0;
    for (name, defs) in &rust.structs {
        if !protos.messages.contains_key(name) {
            continue;
        }
        for (src, fields) in defs {
            roots += 1;
            c.struct_vs_message(src, fields, name, name);
        }
    }
    let compared: BTreeSet<(&str, &str)> = c
        .seen
        .iter()
        .map(|(s, r, _)| (s.as_str(), r.as_str()))
        .collect();
    let mut stray = Vec::new();
    for (name, defs) in &rust.structs {
        for (src, _) in defs {
            if !compared.contains(&(src.as_str(), name.as_str())) {
                stray.push(format!(
                    "{src}: prost struct {name} is compared with no message in proto/events: \
                     name it after its message, or reach it from one"
                ));
            }
        }
    }
    c.errors.extend(stray);
    (c.errors, roots)
}

#[test]
fn every_struct_agrees_with_its_proto() {
    let protos = proto_side();
    let rust = rust_side();
    let (errors, roots) = check(&protos, &rust, SOURCES);
    assert!(
        roots > 0,
        "no struct is named after a message in proto/events"
    );
    assert!(
        errors.is_empty(),
        "prost structs differ from proto/events (bring the .proto and the struct into agreement):\n  {}",
        errors.join("\n  ")
    );
}

#[test]
fn each_listed_source_still_derives_prost_structs() {
    let rust = rust_side();
    let used: BTreeSet<&str> = rust
        .structs
        .values()
        .flatten()
        .map(|(s, _)| s.as_str())
        .chain(rust.oneofs.values().flatten().map(|(s, _)| s.as_str()))
        .collect();
    for (src, _) in SOURCES {
        assert!(
            used.contains(src),
            "{src} derives no prost struct any more: drop it from SOURCES"
        );
    }
}

#[test]
fn every_prost_source_is_listed() {
    fn walk(dir: &Path, out: &mut Vec<PathBuf>) {
        for e in fs::read_dir(dir).unwrap().flatten() {
            let p = e.path();
            let name = e.file_name();
            if p.is_dir() {
                if !["target", ".git", "node_modules", "vendor"]
                    .iter()
                    .any(|n| name == *n)
                {
                    walk(&p, out);
                }
            } else if p.extension().is_some_and(|x| x == "rs") {
                out.push(p);
            }
        }
    }
    let root = repo_root();
    let mut files = Vec::new();
    walk(&root, &mut files);
    let protos = proto_side();
    let listed: BTreeSet<PathBuf> = SOURCES.iter().map(|(s, _)| root.join(s)).collect();
    for f in files {
        let text = fs::read_to_string(&f).unwrap_or_default();
        if !text.contains("prost::Message") || listed.contains(&f) {
            continue;
        }
        let Ok(parsed) = syn::parse_file(&text) else {
            continue;
        };
        let mut side = RustSide::default();
        collect_items("", &parsed.items, &mut side);
        let names: Vec<_> = side
            .structs
            .keys()
            .filter(|n| protos.messages.contains_key(*n))
            .collect();
        assert!(
            names.is_empty(),
            "{} derives {names:?}, messages in proto/events: add it to SOURCES",
            f.display()
        );
    }
}

// ----------------------------------------------------------------- wire bytes

/// The committed `.proto` files as a descriptor pool, built without protoc.
fn descriptor_pool(protos: &ProtoFile) -> prost_reflect::DescriptorPool {
    use prost_reflect::prost_types::{
        field_descriptor_proto::{Label as L, Type as T},
        DescriptorProto, EnumDescriptorProto, EnumValueDescriptorProto, FieldDescriptorProto,
        FileDescriptorProto, FileDescriptorSet, OneofDescriptorProto,
    };
    let message = |name: &String, msg: &ProtoMessage| {
        let mut oneofs: Vec<String> = Vec::new();
        for f in msg.fields.values() {
            if let Some(o) = f.oneof.as_ref().filter(|o| !oneofs.contains(o)) {
                oneofs.push(o.clone());
            }
        }
        // proto3 `optional` is a oneof of one field, declared after the real ones.
        for f in msg.fields.values().filter(|f| f.label == Label::Optional) {
            oneofs.push(format!("_{}", f.name));
        }
        let field = |(tag, f): (&u32, &ProtoField)| {
            let ty = match f.ty.as_str() {
                "string" => T::String,
                "bool" => T::Bool,
                "double" => T::Double,
                "int32" => T::Int32,
                "int64" => T::Int64,
                "uint32" => T::Uint32,
                "uint64" => T::Uint64,
                t if protos.messages.contains_key(t) => T::Message,
                t if protos.enums.contains_key(t) => T::Enum,
                t => panic!("{name}.{}: type {t}", f.name),
            };
            let optional = f.label == Label::Optional;
            let oneof = match &f.oneof {
                Some(o) => Some(o.clone()),
                None => optional.then(|| format!("_{}", f.name)),
            };
            FieldDescriptorProto {
                name: Some(f.name.clone()),
                number: Some(*tag as i32),
                label: Some(match f.label {
                    Label::Repeated => L::Repeated as i32,
                    _ => L::Optional as i32,
                }),
                r#type: Some(ty as i32),
                type_name: matches!(ty, T::Message | T::Enum).then(|| format!(".{}", f.ty)),
                oneof_index: oneof.map(|o| oneofs.iter().position(|n| *n == o).unwrap() as i32),
                proto3_optional: optional.then_some(true),
                ..Default::default()
            }
        };
        DescriptorProto {
            name: Some(name.clone()),
            field: msg.fields.iter().map(field).collect(),
            oneof_decl: oneofs
                .iter()
                .map(|n| OneofDescriptorProto {
                    name: Some(n.clone()),
                    ..Default::default()
                })
                .collect(),
            ..Default::default()
        }
    };
    let file = FileDescriptorProto {
        name: Some("events.proto".into()),
        syntax: Some("proto3".into()),
        message_type: protos.messages.iter().map(|(n, m)| message(n, m)).collect(),
        enum_type: protos
            .enums
            .iter()
            .map(|(name, values)| EnumDescriptorProto {
                name: Some(name.clone()),
                value: values
                    .iter()
                    .map(|(number, value)| EnumValueDescriptorProto {
                        name: Some(value.clone()),
                        number: Some(*number),
                        ..Default::default()
                    })
                    .collect(),
                ..Default::default()
            })
            .collect(),
        ..Default::default()
    };
    prost_reflect::DescriptorPool::from_file_descriptor_set(FileDescriptorSet { file: vec![file] })
        .expect("descriptor pool")
}

/// `goat mock --payload-template` turns JSON into a message of the operator's
/// schema and sends it. For every message in `proto/events` that gives the
/// bytes Google's protobuf makes, and those bytes read back as that message.
#[test]
fn json_templates_encode_to_the_golden_wire_bytes() {
    use prost::Message as _;
    use prost_reflect::DynamicMessage;

    let pool = descriptor_pool(&proto_side());
    let path = repo_root().join("proto/events/golden/event-wire.tsv");
    let text = fs::read_to_string(path).unwrap();
    let mut cases = 0;
    for line in text.lines().filter(|l| !l.starts_with('#')) {
        let cols: Vec<&str> = line.split('\t').collect();
        let [case, message, want, json] = cols[..] else {
            panic!("event-wire.tsv: not four columns: {line}");
        };
        let desc = pool.get_message_by_name(message).expect(message);
        let mut de = serde_json::Deserializer::from_str(json);
        let sent = DynamicMessage::deserialize(desc.clone(), &mut de).expect(case);
        let bytes = sent.encode_to_vec();
        let got: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
        assert_eq!(got, want, "{case}");
        let read = DynamicMessage::decode(desc, bytes.as_slice()).unwrap();
        assert_eq!(read, sent, "{case}");
        cases += 1;
    }
    assert!(cases > 0, "event-wire.tsv holds no case");
}

// ------------------------------------------------------------------ self-test

/// The comparer refuses each kind of difference and accepts a subset.
#[test]
fn the_comparer_refuses_each_difference() {
    let proto = r#"
        syntax = "proto3";
        enum KindV1 { KIND_UNSPECIFIED = 0; CLOCK_AHEAD = 1; }
        message InnerV1 { string a = 1; optional int64 b = 2; }
        message RootV1 {
          string name = 1;
          repeated InnerV1 inner = 2;
          KindV1 kind = 3;
          oneof detail { InnerV1 x = 10; InnerV1 y = 11; }
        }"#;
    let good = r#"
        #[derive(Clone, PartialEq, prost::Message)]
        pub struct RootV1 {
            #[prost(string, tag = "1")] pub name: String,
            #[prost(message, repeated, tag = "2")] pub inner: Vec<Renamed>,
            #[prost(enumeration = "KindV1", tag = "3")] pub kind: i32,
            #[prost(oneof = "Detail", tags = "10")] pub detail: Option<Detail>,
        }
        #[derive(Clone, PartialEq, prost::Message)]
        pub struct Renamed { #[prost(string, tag = "1")] pub a: String }
        #[derive(Clone, PartialEq, prost::Oneof)]
        pub enum Detail { #[prost(message, tag = "10")] X(Renamed) }
        #[derive(Clone, Copy, prost::Enumeration)]
        #[repr(i32)]
        pub enum KindV1 { KindUnspecified = 0, ClockAhead = 1 }
    "#;
    let run = |rust_src: &str| {
        let protos = parse_proto("t.proto", proto);
        let mut side = RustSide::default();
        collect_items("t.rs", &syn::parse_file(rust_src).unwrap().items, &mut side);
        check(&protos, &side, &[("t.rs", &["RootV1"])]).0
    };
    assert_eq!(run(good), Vec::<String>::new());
    let cases = [
        (
            "pub struct RootV1 {",
            "pub struct Envelope {",
            "declares no prost struct RootV1",
        ),
        (
            r#"tag = "1")] pub name"#,
            r#"tag = "4")] pub name"#,
            "declares no tag 4",
        ),
        (
            r#"#[prost(string, tag = "1")] pub name"#,
            r#"#[prost(bytes, tag = "1")] pub name"#,
            "`bytes` here",
        ),
        (
            r#"(string, tag = "1")] pub a"#,
            r#"(string, repeated, tag = "1")] pub a"#,
            "Repeated here",
        ),
        (
            r#"pub name: String"#,
            r#"pub title: String"#,
            "named `name`",
        ),
        (
            r#"tags = "10")"#,
            r#"tags = "10, 12")"#,
            "not all arms of one oneof",
        ),
        (
            r#"X(Renamed) }"#,
            r#"X(Renamed), #[prost(message, tag = "12")] Z(Renamed) }"#,
            "declares no tag 12",
        ),
        (
            r#"ClockAhead = 1"#,
            r#"ClockAhead = 1, Later = 2"#,
            "declares no value 2",
        ),
        (
            r#"ClockAhead = 1"#,
            r#"ClockBehind = 1"#,
            "is ClockBehind here",
        ),
        (
            r#"pub a: String }"#,
            r#"pub a: String, #[prost(int64, tag = "2")] pub b: i64 }"#,
            "Singular here, Optional",
        ),
        (
            // A second published struct, renamed off its message and listed
            // nowhere: nothing compares it.
            r#"pub enum KindV1 { KindUnspecified = 0, ClockAhead = 1 }"#,
            r#"pub enum KindV1 { KindUnspecified = 0, ClockAhead = 1 }
            #[derive(Clone, PartialEq, prost::Message)]
            pub struct Report { #[prost(uint32, tag = "1")] pub a: u32 }"#,
            "prost struct Report is compared with no message",
        ),
    ];
    for (from, to, expect) in cases {
        assert!(good.contains(from), "case source missing: {from}");
        let errors = run(&good.replacen(from, to, 1));
        assert!(
            errors.iter().any(|e| e.contains(expect)),
            "`{to}`: expected `{expect}`, got {errors:?}"
        );
    }
}
