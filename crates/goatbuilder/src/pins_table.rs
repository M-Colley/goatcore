//! The fleet pin table as text: fleet-pins.yaml and its lite sidecar read as
//! the Python package reads them (resolve.py), merged and checked for shape.
//! pins.rs reads the files and re-exports these. Fuzzed by `fuzz/` targets
//! `pins_yaml` and `pins_table`.

use std::collections::BTreeSet;

use std::sync::LazyLock;

use anyhow::Result;
use regex::Regex;
use serde_json::{Map, Value};

/// The code of an authoring surface that is not usable as one (the package's
/// SchemaError): fleet-pins.yaml, its sidecar, parity-capabilities.yaml, the
/// unmigrated-pins list or an intent breaks the pins schema or its rules. It
/// exits 2, as the uncoded error did.
pub const SCHEMA_REFUSED: &str = "GB-365";

/// Refuse a pins file that breaks the schema, with [`SCHEMA_REFUSED`].
pub fn die<T>(msg: String) -> Result<T> {
    Err(anyhow::Error::from(goat_errors::coded(SCHEMA_REFUSED, msg)))
}

static YAML11_BOOL: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(?:yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF)$")
        .unwrap()
});
static YAML11_FLOAT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?",
        r"|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?",
        r"|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*",
        r"|[-+]?\.(?:inf|Inf|INF)",
        r"|\.(?:nan|NaN|NAN))$"
    ))
    .unwrap()
});
static YAML11_INT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"^(?:[-+]?0b[0-1_]+",
        r"|[-+]?0[0-7_]+",
        r"|[-+]?(?:0|[1-9][0-9_]*)",
        r"|[-+]?0x[0-9a-fA-F_]+",
        r"|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$"
    ))
    .unwrap()
});
static YAML11_NULL: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:~|null|Null|NULL|)$").unwrap());

/// A scalar's text read as PyYAML reads a plain scalar, and so as Ansible reads
/// a tagged one (`!unsafe '5'` is the number 5): YAML 1.1's null, bool, int
/// (binary, octal by a leading 0, hex, base 60) and float, by PyYAML's
/// resolver patterns; any other text is itself. As with Python's `re`, a pattern
/// may end before one final newline.
pub fn yaml11_scalar(text: &str) -> serde_yaml::Value {
    let t = text.strip_suffix('\n').unwrap_or(text);
    let first = t.chars().next();
    let starts = |set: &str| first.is_some_and(|c| set.contains(c));
    if (t.is_empty() || starts("~nN")) && YAML11_NULL.is_match(t) {
        return serde_yaml::Value::Null;
    }
    if starts("yYnNtTfFoO") && YAML11_BOOL.is_match(t) {
        let low = t.to_ascii_lowercase();
        return serde_yaml::Value::Bool(matches!(low.as_str(), "yes" | "true" | "on"));
    }
    if starts("-+0123456789.") && YAML11_FLOAT.is_match(t) {
        if let Some(f) = yaml11_float(t) {
            return serde_yaml::Value::Number(f.into());
        }
    }
    if starts("-+0123456789") && YAML11_INT.is_match(t) {
        if let Some(i) = yaml11_int(t) {
            return match (i64::try_from(i), u64::try_from(i)) {
                (Ok(v), _) => serde_yaml::Value::Number(v.into()),
                (_, Ok(v)) => serde_yaml::Value::Number(v.into()),
                _ => serde_yaml::Value::String(i.to_string()),
            };
        }
    }
    serde_yaml::Value::String(text.to_string())
}

/// The sign of a YAML 1.1 number and its text without sign or underscores.
fn yaml11_sign(t: &str) -> (i8, String) {
    let v: String = t.chars().filter(|c| *c != '_').collect();
    match v.strip_prefix('-') {
        Some(rest) => (-1, rest.to_string()),
        None => (1, v.strip_prefix('+').unwrap_or(&v).to_string()),
    }
}

/// PyYAML's construct_yaml_int for text its int pattern matched.
fn yaml11_int(t: &str) -> Option<i128> {
    let (sign, v) = yaml11_sign(t);
    let n = if v == "0" {
        0
    } else if let Some(b) = v.strip_prefix("0b") {
        i128::from_str_radix(b, 2).ok()?
    } else if let Some(h) = v.strip_prefix("0x") {
        i128::from_str_radix(h, 16).ok()?
    } else if v.starts_with('0') {
        i128::from_str_radix(&v, 8).ok()?
    } else if v.contains(':') {
        v.split(':')
            .try_fold(0i128, |acc, d| Some(acc * 60 + d.parse::<i128>().ok()?))?
    } else {
        v.parse().ok()?
    };
    Some(i128::from(sign) * n)
}

/// PyYAML's construct_yaml_float for text its float pattern matched.
fn yaml11_float(t: &str) -> Option<f64> {
    let (sign, v) = yaml11_sign(&t.to_ascii_lowercase());
    let n = if v == ".inf" {
        f64::INFINITY
    } else if v == ".nan" {
        return Some(f64::NAN);
    } else if v.contains(':') {
        v.split(':')
            .try_fold(0f64, |acc, d| Some(acc * 60.0 + d.parse::<f64>().ok()?))?
    } else {
        v.parse().ok()?
    };
    Some(f64::from(sign) * n)
}

/// A tagged value's inner value as Ansible reads it: a scalar serde_yaml kept as
/// text (it was quoted, or plain and not a YAML 1.2 number) is read by
/// [`yaml11_scalar`]; a sequence, a mapping, or a scalar serde_yaml already
/// read as a number, bool or null is itself. serde_yaml reads a plain scalar by
/// YAML 1.2 before this sees it, so a plain tagged `0o12` or `1e3`, which YAML
/// 1.1 reads as text, is a number here.
pub fn ansible_tagged(inner: &serde_yaml::Value) -> serde_yaml::Value {
    match inner {
        serde_yaml::Value::String(s) => yaml11_scalar(s),
        other => other.clone(),
    }
}

/// A mapping key as text, as [`yaml_to_json`] writes it.
fn key_text(k: &serde_yaml::Value) -> String {
    match k {
        serde_yaml::Value::String(s) => s.clone(),
        serde_yaml::Value::Bool(b) => b.to_string(),
        serde_yaml::Value::Number(n) => n.to_string(),
        serde_yaml::Value::Null => "null".into(),
        serde_yaml::Value::Tagged(t) => key_text(&ansible_tagged(&t.value)),
        other => serde_yaml::to_string(other)
            .unwrap_or_default()
            .trim()
            .to_string(),
    }
}

/// A YAML document as a JSON value, with PyYAML's shapes where they differ from
/// serde_yaml's: a tagged node is its inner value read by [`ansible_tagged`], a
/// non-string key is its text. Untagged bool-words (`yes`, `on`) stay strings —
/// every consumer below normalises them exactly as the package normalises the
/// bool they would be.
pub fn yaml_to_json(v: &serde_yaml::Value) -> Value {
    match v {
        serde_yaml::Value::Null => Value::Null,
        serde_yaml::Value::Bool(b) => Value::Bool(*b),
        serde_yaml::Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Value::from(i)
            } else if let Some(u) = n.as_u64() {
                Value::from(u)
            } else {
                n.as_f64().map(Value::from).unwrap_or(Value::Null)
            }
        }
        serde_yaml::Value::String(s) => Value::String(s.clone()),
        serde_yaml::Value::Sequence(seq) => Value::Array(seq.iter().map(yaml_to_json).collect()),
        serde_yaml::Value::Mapping(m) => {
            let mut out = Map::new();
            for (k, val) in m {
                out.insert(key_text(k), yaml_to_json(val));
            }
            Value::Object(out)
        }
        serde_yaml::Value::Tagged(t) => yaml_to_json(&ansible_tagged(&t.value)),
    }
}

/// A YAML file's text as a JSON value ([`yaml_to_json`]); an empty file, or one
/// whose top level is not a mapping, is an empty mapping.
pub fn parse_yaml(text: &str) -> std::result::Result<Value, serde_yaml::Error> {
    if text.trim().is_empty() {
        return Ok(Value::Object(Map::new()));
    }
    let v: serde_yaml::Value = serde_yaml::from_str(text)?;
    let j = yaml_to_json(&v);
    Ok(if j.is_object() {
        j
    } else {
        Value::Object(Map::new())
    })
}

/// Python `str(value)` for a scalar YAML value.
pub fn py_str(v: &Value) -> String {
    match v {
        Value::Null => "None".into(),
        Value::Bool(b) => {
            if *b {
                "True".into()
            } else {
                "False".into()
            }
        }
        Value::Number(n) => n.to_string(),
        Value::String(s) => s.clone(),
        other => other.to_string(),
    }
}

/// A mapping's entries, when the value is one.
pub fn obj(v: &Value) -> Option<&Map<String, Value>> {
    v.as_object()
}

/// A mapping's value under `k`, when the value is a mapping.
pub fn get<'a>(v: &'a Value, k: &str) -> Option<&'a Value> {
    v.as_object().and_then(|m| m.get(k))
}

/// A goatnet row's `members:`, each as Python `str`.
pub fn members_of(spec: &Value) -> Vec<String> {
    get(spec, "members")
        .and_then(|m| m.as_array())
        .map(|a| a.iter().map(py_str).collect())
        .unwrap_or_default()
}

/// The merged pin table: fleet-pins.yaml plus the lite sidecar beside it.
/// `lite` is the set of goatnets the sidecar declared — `build_body` needs it to
/// know which `sources` a goatnet's generation was rendered from.
pub struct Table {
    pub goatnets: Map<String, Value>,
    pub components: Map<String, Value>,
    pub lite: BTreeSet<String>,
    /// Which components each member group carries, from the target types
    /// (ADR 1257 decision 2); empty until a caller with the tree fills it.
    pub placement: Placement,
}

/// Which components a member group carries. A member group that is the group
/// of a target type declaring components (its `services:` and its phases'
/// `component:`) carries exactly those: a goat-processors machine's group is
/// not expected to run the core set. An opt-in component some type declares
/// lands only in the groups of a type that lists it, so a goatnet opting in to
/// it does not put it on its core groups. Every other group carries every
/// component of its goatnet, as before.
#[derive(Debug, Clone, Default)]
pub struct Placement {
    /// (each type's group template, with `{site_us}` or `{site}`; its
    /// components, empty for a type that declares none)
    types: Vec<(String, BTreeSet<String>)>,
    /// Every component some type declares.
    declared: BTreeSet<String>,
}

impl Placement {
    /// From every type's group template and the components it declares.
    pub fn new(types: impl IntoIterator<Item = (String, BTreeSet<String>)>) -> Self {
        let types: Vec<(String, BTreeSet<String>)> = types.into_iter().collect();
        let declared = types.iter().flat_map(|(_, c)| c.iter().cloned()).collect();
        Placement { types, declared }
    }

    /// The components a member group carries when it is a typed group. A group
    /// name can fit several templates (core's `{site_us}_hosts` fits
    /// `beta_goat_processors_hosts`), so the templates with the most literal
    /// text decide. Types that share that template (core and phone share
    /// `{site_us}_hosts`) share the group, which carries the components of all
    /// of them; a group whose types declare none is not a typed group.
    pub fn group_components(&self, member: &str) -> Option<BTreeSet<String>> {
        let literal = |t: &str| t.replace("{site_us}", "").replace("{site}", "").len();
        let fits: Vec<&(String, BTreeSet<String>)> = self
            .types
            .iter()
            .filter(|(t, _)| template_matches(t, member))
            .collect();
        let best = fits.iter().map(|(t, _)| literal(t)).max()?;
        let comps: BTreeSet<String> = fits
            .iter()
            .filter(|(t, _)| literal(t) == best)
            .flat_map(|(_, c)| c.iter().cloned())
            .collect();
        if comps.is_empty() {
            None
        } else {
            Some(comps)
        }
    }

    /// Whether `member` carries `cname` (an opt-in component the goatnet did
    /// not opt in to is not carried anywhere: [`opted_out`]).
    pub fn carries(&self, cname: &str, spec: &Value, member: &str) -> bool {
        match self.group_components(member) {
            Some(c) => c.contains(cname),
            None => {
                !(get(spec, "opt_in") == Some(&Value::Bool(true)) && self.declared.contains(cname))
            }
        }
    }
}

/// Whether a group name is a type's group template at some site: the parts
/// around `{site_us}` (or `{site}`) match and the site part is not empty.
fn template_matches(template: &str, group: &str) -> bool {
    let Some((pre, post)) = template
        .split_once("{site_us}")
        .or_else(|| template.split_once("{site}"))
    else {
        return template == group;
    };
    group.len() > pre.len() + post.len() && group.starts_with(pre) && group.ends_with(post)
}

pub const LITE_BASENAME: &str = "lite-pins.yaml";

/// The merged pin table from fleet-pins.yaml as read ([`parse_yaml`]), and its
/// lite sidecar, read by `lite` only after the fleet table's shape is checked
/// (`None`: no sidecar, an empty one).
pub fn table_from_values(
    data: Value,
    lite: impl FnOnce() -> Result<Option<Value>>,
) -> Result<Table> {
    let goatnets = get(&data, "goatnets").and_then(obj).cloned();
    let components = get(&data, "components").and_then(obj).cloned();
    let mut goatnets = match goatnets {
        Some(g) => g,
        None => return die("fleet-pins.yaml: `goatnets:` must be a mapping".into()),
    };
    let mut components = match components {
        Some(c) if !c.is_empty() => c,
        _ => return die("fleet-pins.yaml: `components:` must be a non-empty mapping".into()),
    };
    for (cname, spec) in &components {
        for private in [OPTED_KEY, REGISTRY_KEY] {
            if get(spec, private).is_some() {
                return die(format!(
                    "component '{cname}': `{private}:` is not a key a table may set"
                ));
            }
        }
    }
    let lite = match lite()? {
        Some(sidecar) => merge_lite(sidecar, &mut goatnets, &mut components)?,
        None => BTreeSet::new(),
    };
    apply_opt_in(&goatnets, &mut components)?;
    apply_image_registry(&goatnets, &mut components)?;
    // A checkout whose only goatnet is a goatlite (an open-source export) declares
    // none in fleet-pins.yaml and one in the sidecar; the merged table must not be empty.
    if goatnets.is_empty() {
        return die(
            "fleet-pins.yaml + lite-pins.yaml: no goatnet is declared in either table".into(),
        );
    }
    Ok(Table {
        goatnets,
        components,
        lite,
        placement: Placement::default(),
    })
}

/// An opt-in component (`opt_in: true`) runs only on a goatnet that names it in
/// its own row's `opt_in:` list (resolve.py `apply_opt_in`, same words). Every
/// other goatnet does not resolve, deploy or verify it, and leaves it out of its
/// intent. The loader records the goatnets that opted in under this key, which
/// no table may write itself.
pub const OPTED_KEY: &str = "_opted_in";

pub fn apply_opt_in(
    goatnets: &Map<String, Value>,
    components: &mut Map<String, Value>,
) -> Result<()> {
    for (gn, gspec) in goatnets {
        let Some(listed) = get(gspec, "opt_in") else {
            continue;
        };
        if listed.is_null() {
            continue;
        }
        let Some(names) = listed
            .as_array()
            .filter(|a| a.iter().all(|v| v.is_string()))
        else {
            return die(format!(
                "goatnet '{gn}': `opt_in:` must be a list of component names"
            ));
        };
        for n in names {
            let cname = py_str(n);
            match components.get(&cname) {
                Some(spec) if spec.is_object() => {
                    if get(spec, "opt_in") != Some(&Value::Bool(true)) {
                        return die(format!("goatnet '{gn}': `opt_in:` names '{cname}', which is not an opt-in component (`opt_in: true`)"));
                    }
                }
                _ => {
                    return die(format!(
                        "goatnet '{gn}': `opt_in:` names '{cname}', which is not a component"
                    ))
                }
            }
        }
    }
    for (cname, spec) in components.iter_mut() {
        if get(spec, "opt_in") != Some(&Value::Bool(true)) {
            continue;
        }
        let opted: Vec<Value> = goatnets
            .iter()
            .filter(|(_, g)| {
                get(g, "opt_in")
                    .and_then(|l| l.as_array())
                    .is_some_and(|a| a.iter().any(|v| v.as_str() == Some(cname.as_str())))
            })
            .map(|(gn, _)| Value::String(gn.clone()))
            .collect();
        if let Some(o) = spec.as_object_mut() {
            o.insert(OPTED_KEY.into(), Value::Array(opted));
        }
    }
    Ok(())
}

/// A goatnet whose row names `image_registry: <host>:<port>/<namespace>` pulls
/// every image pin from its own registry (ADR 1350; resolve.py
/// `apply_image_registry`, same words): the pin keeps its fully qualified
/// upstream name and digest under the namespace. The loader records the
/// registry on each image component under this key, which no table may write
/// itself; `resolve` rewrites the value it returns. The port is required unless
/// the host is loopback: Docker reads a first path part with no dot or port as a
/// Docker Hub namespace, and the docker-engine role's certs.d directory is named
/// `<host>:<port>`.
pub const REGISTRY_KEY: &str = "_image_registry";

fn image_registry_shape_ok(reg: &str) -> bool {
    regex::Regex::new(r"^[a-z0-9][a-z0-9.-]*(:[0-9]{1,5})?(/[a-z0-9][a-z0-9._-]*)+$")
        .unwrap()
        .is_match(reg)
}

/// Why `reg` is not a usable image_registry value, or `None` (resolve.py
/// `image_registry_problem`, same words).
pub fn image_registry_problem(reg: &str) -> Option<String> {
    if !image_registry_shape_ok(reg) {
        return Some("must be <host>:<port>/<namespace>".into());
    }
    match registry_host(reg).split_once(':') {
        Some((_, port)) => {
            let port: u32 = port.parse().unwrap_or(0);
            if !(1..=65535).contains(&port) {
                return Some(format!("names port {port}, outside 1-65535"));
            }
        }
        None if !registry_is_loopback(reg) => {
            return Some(
                "names no port; a registry that is not loopback must be <host>:<port>/<namespace>"
                    .into(),
            )
        }
        None => {}
    }
    None
}

/// The `<host>:<port>` of an image_registry value: the certs.d directory name.
pub fn registry_host(registry: &str) -> &str {
    registry.split('/').next().unwrap_or(registry)
}

/// Docker reaches a loopback registry over plain HTTP with no certs.d entry:
/// localhost, or an IPv4 address in 127.0.0.0/8.
pub fn registry_is_loopback(registry: &str) -> bool {
    let host = registry_host(registry).split(':').next().unwrap_or("");
    host == "localhost"
        || regex::Regex::new(r"^127(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}$")
            .unwrap()
            .is_match(host)
}

/// `reference` with `registry`'s prefix taken off, when it is under it: the
/// upstream reference a pin table names (`goatbuilder adopt` reads running refs
/// that a registry goatnet writes under its registry).
pub fn upstream_of(reference: &str, registry: &str) -> String {
    if registry.is_empty() {
        return reference.to_string();
    }
    match reference.strip_prefix(&format!("{registry}/")) {
        Some(rest) => rest.to_string(),
        None => reference.to_string(),
    }
}

/// `reference` as `registry` serves it: the fully qualified upstream name and
/// the digest under the registry's namespace (a Docker Hub short name is
/// qualified first: `postgres@...` is `docker.io/library/postgres@...`).
pub fn served_from(reference: &str, registry: &str) -> String {
    let first = reference.split('/').next().unwrap_or("");
    let qualified = if !reference.contains('/')
        || !(first.contains('.') || first.contains(':') || first == "localhost")
    {
        if reference.contains('/') {
            format!("docker.io/{reference}")
        } else {
            format!("docker.io/library/{reference}")
        }
    } else {
        reference.to_string()
    };
    format!("{registry}/{qualified}")
}

/// The goatnet's image_registry, or "" when its row names none.
pub fn image_registry_of(goatnets: &Map<String, Value>, goatnet: &str) -> String {
    match goatnets.get(goatnet).and_then(|g| get(g, "image_registry")) {
        None | Some(Value::Null) => String::new(),
        Some(v) => py_str(v),
    }
}

pub fn apply_image_registry(
    goatnets: &Map<String, Value>,
    components: &mut Map<String, Value>,
) -> Result<()> {
    let mut regs = Map::new();
    for (gn, gspec) in goatnets {
        let Some(reg) = get(gspec, "image_registry") else {
            continue;
        };
        let why = match reg.as_str() {
            Some(r) => image_registry_problem(r),
            None => Some("must be <host>:<port>/<namespace>".into()),
        };
        match why {
            None => {
                regs.insert(gn.clone(), reg.clone());
            }
            Some(why) => {
                return die(format!(
                    "goatnet '{gn}': `image_registry:` '{}' {why}, such as registry.example.internal:5443/goat (docs/design/goat-image-registry.md)",
                    py_str(reg)
                ))
            }
        }
    }
    for spec in components.values_mut() {
        let image = match get(spec, "artifact_type") {
            None | Some(Value::Null) => true,
            Some(v) => v.as_str() == Some("image") || v.as_str() == Some(""),
        };
        if let Some(o) = spec.as_object_mut() {
            o.remove(REGISTRY_KEY);
            if !regs.is_empty() && image {
                o.insert(REGISTRY_KEY.into(), Value::Object(regs.clone()));
            }
        }
    }
    Ok(())
}

/// The image_registry `goatnet` serves `spec` from, when it names one.
pub fn registry_for<'a>(spec: &'a Value, goatnet: &str) -> Option<&'a str> {
    get(spec, REGISTRY_KEY)
        .and_then(|m| get(m, goatnet))
        .and_then(|v| v.as_str())
}

/// True when `spec` is an opt-in component that `goatnet` did not opt in to.
pub fn opted_out(spec: &Value, goatnet: &str) -> bool {
    get(spec, "opt_in") == Some(&Value::Bool(true))
        && !get(spec, OPTED_KEY)
            .and_then(|v| v.as_array())
            .is_some_and(|a| a.iter().any(|v| v.as_str() == Some(goatnet)))
}

/// Merge the lite sidecar, as read, into the fleet table IN PLACE (resolve.py
/// `load_lite`, same words). A lite goatnet (ADR 1213) is declared there and
/// never in fleet-pins.yaml, so rendering one changes no byte of that table;
/// each intent's `sources` hashes only its own part of a table (pins.rs `goatnet_slice`). The sidecar carries `goatnets:` rows and, under
/// `components:`, `deviations:` blocks for those goatnets or their members —
/// component DEFINITIONS live in fleet-pins.yaml and a sidecar carrying one is
/// refused. Goatnets union (a name in both is an error); deviations union per
/// component (a scope in both is an error).
pub fn merge_lite(
    data: Value,
    goatnets: &mut Map<String, Value>,
    components: &mut Map<String, Value>,
) -> Result<BTreeSet<String>> {
    let mut declared = BTreeSet::new();
    let where_ = format!("ops/pins/{LITE_BASENAME}");
    let table = "ops/pins/fleet-pins.yaml";
    let Some(top) = obj(&data) else {
        return die(format!(
            "{where_}: must be a mapping with `goatnets:` and `components:`"
        ));
    };
    let extra: Vec<&String> = top
        .keys()
        .filter(|k| k.as_str() != "goatnets" && k.as_str() != "components")
        .collect();
    if !extra.is_empty() {
        return die(format!("{where_}: unknown top-level key(s) {} — the sidecar carries `goatnets:` and `components:` (deviations only)", extra.iter().map(|k| k.to_string()).collect::<Vec<_>>().join(", ")));
    }
    let lite_goatnets = match top.get("goatnets") {
        None | Some(Value::Null) => Map::new(),
        Some(Value::Object(g)) => g.clone(),
        Some(_) => return die(format!("{where_}: `goatnets:` must be a mapping")),
    };
    let lite_components = match top.get("components") {
        None | Some(Value::Null) => Map::new(),
        Some(Value::Object(c)) => c.clone(),
        Some(_) => return die(format!("{where_}: `components:` must be a mapping")),
    };
    let mut scopes: BTreeSet<String> = BTreeSet::new();
    for (gn, spec) in &lite_goatnets {
        if goatnets.contains_key(gn) {
            return die(format!("{where_}: goatnet '{gn}' is also declared in {table} — a goatnet lives in one table"));
        }
        goatnets.insert(gn.clone(), spec.clone());
        declared.insert(gn.clone());
        scopes.insert(gn.clone());
        scopes.extend(members_of(spec));
    }
    for (cname, spec) in &lite_components {
        let spec = match spec {
            Value::Null => Map::new(),
            Value::Object(o) => o.clone(),
            _ => return die(format!("{where_}: component '{cname}' must be a mapping")),
        };
        if !components.contains_key(cname) {
            return die(format!("{where_}: component '{cname}' is not declared in {table} — component definitions live in fleet-pins.yaml; the sidecar carries deviations only"));
        }
        let other: Vec<String> = spec
            .keys()
            .filter(|k| k.as_str() != "deviations")
            .map(|k| format!("`{k}:`"))
            .collect();
        if !other.is_empty() {
            return die(format!("{where_}: component '{cname}' carries {} — component definitions live in fleet-pins.yaml; the sidecar carries `deviations:` only", other.join(", ")));
        }
        let devs = match spec.get("deviations") {
            None | Some(Value::Null) => Map::new(),
            Some(Value::Object(d)) => d.clone(),
            Some(_) => {
                return die(format!(
                    "{where_}: component '{cname}': `deviations:` must be a mapping"
                ))
            }
        };
        let Some(target) = components.get_mut(cname).and_then(|c| c.as_object_mut()) else {
            return die(format!("{table}: component '{cname}' is not a mapping"));
        };
        if !matches!(target.get("deviations"), Some(Value::Object(_))) {
            target.insert("deviations".into(), Value::Object(Map::new()));
        }
        let target_devs = target
            .get_mut("deviations")
            .and_then(|d| d.as_object_mut())
            .expect("deviations map just ensured");
        for (scope, dev) in devs {
            if !scopes.contains(&scope) {
                return die(format!("{where_}: component '{cname}': deviation scope '{scope}' is neither a goatnet declared in this sidecar nor one of its members"));
            }
            if target_devs.contains_key(&scope) {
                return die(format!("{where_}: component '{cname}': deviation '{scope}' is also declared in {table}"));
            }
            target_devs.insert(scope, dev);
        }
    }
    Ok(declared)
}

#[cfg(test)]
mod tests {
    use super::{
        image_registry_problem, registry_is_loopback, served_from, template_matches, upstream_of,
    };

    const REG: &str = "registry.example.internal:5443/goat";

    #[test]
    fn loopback_is_localhost_or_an_address_in_127_0_0_0_8() {
        for r in [
            "127.0.0.1:5000/goat",
            "127.1.2.254:5000/goat",
            "localhost:5000/goat",
        ] {
            assert!(registry_is_loopback(r), "{r}");
        }
        for r in [
            REG,
            "127.example.internal:5443/goat",
            "127.0.0.256:5443/goat",
            "127.0.0:5443/goat",
            "localhost.example.internal:5443/goat",
        ] {
            assert!(!registry_is_loopback(r), "{r}");
        }
    }

    #[test]
    fn an_image_registry_names_its_port_unless_loopback() {
        for bad in [
            "https://r.example.internal/goat",
            "r.example.internal",
            "registry.example.internal:5443/goat\n",
        ] {
            assert_eq!(
                image_registry_problem(bad).as_deref(),
                Some("must be <host>:<port>/<namespace>"),
                "{bad:?}"
            );
        }
        for bad in [
            "registry/goat",
            "registry.example.internal/goat",
            "127.example.internal/goat",
        ] {
            assert!(
                image_registry_problem(bad)
                    .unwrap()
                    .contains("names no port"),
                "{bad}"
            );
        }
        for bad in [
            "registry.example.internal:99999/goat",
            "registry.example.internal:0/goat",
        ] {
            assert!(
                image_registry_problem(bad)
                    .unwrap()
                    .contains("outside 1-65535"),
                "{bad}"
            );
        }
        for ok in [
            "localhost/goat",
            "127.0.0.1/goat",
            REG,
            "registry.example.internal:65535/goat",
        ] {
            assert_eq!(image_registry_problem(ok), None, "{ok}");
        }
    }

    #[test]
    fn adopt_names_the_upstream_reference_of_a_running_ref_under_the_registry() {
        let d = "@sha256:aaaa";
        let up = format!("ghcr.io/o/x{d}");
        assert_eq!(upstream_of(&served_from(&up, REG), REG), up);
        assert_eq!(
            upstream_of(&served_from(&format!("redis{d}"), REG), REG),
            format!("docker.io/library/redis{d}")
        );
        assert_eq!(upstream_of(&up, REG), up);
        assert_eq!(upstream_of(&up, ""), up);
    }

    #[test]
    fn a_template_matches_only_with_a_non_empty_site() {
        assert!(template_matches("{site_us}_hosts", "a_hosts"));
        assert!(!template_matches("{site_us}_hosts", "_hosts"));
        assert!(!template_matches("{site}_x", "a_y"));
        assert!(template_matches("pre_{site}_post", "pre_a_post"));
        assert!(!template_matches("pre_{site}_post", "xre_a_post"));
        assert!(!template_matches("pre_{site}_post", "pre_a_xost"));
        assert!(template_matches("lit", "lit"));
        assert!(!template_matches("lit", "other"));
    }

    /// A tagged scalar reads as ansible-core 2.20.11's DataLoader reads it,
    /// whatever its quoting.
    #[test]
    fn a_tagged_scalar_reads_as_ansible_reads_it() {
        let doc = super::parse_yaml(concat!(
            "a: !unsafe 5\n",
            "b: !unsafe '5'\n",
            "c: !unsafe \"true\"\n",
            "d: !unsafe true\n",
            "e: !unsafe\n",
            "f: !unsafe 012\n",
            "h: !unsafe 0x1f\n",
            "i: !unsafe 1_000\n",
            "k: !unsafe ~\n",
            "l: !unsafe yes\n",
            "m: !unsafe 'off'\n",
            "n: !unsafe '1.5'\n",
            "s: !unsafe [5, '5']\n",
            "u: !unsafe |\n  5\n",
            "v: !unsafe -012\n",
            "x: !unsafe '1:30'\n",
            "y: !unsafe '0b101'\n",
            "z: !unsafe 'text'\n",
            "q: '5'\n",
        ))
        .unwrap();
        assert_eq!(
            doc,
            serde_json::json!({
                "a": 5, "b": 5, "c": true, "d": true, "e": null, "f": 10, "h": 31,
                "i": 1000, "k": null, "l": true, "m": false, "n": 1.5, "s": [5, "5"],
                "u": 5, "v": -10, "x": 90, "y": 5, "z": "text", "q": "5"
            })
        );
    }

    /// A tagged mapping key is its value's text, so a vaulted key keeps the
    /// vault header the unreadable check looks for.
    #[test]
    fn a_tagged_key_is_its_value_text() {
        let doc = super::parse_yaml(
            "m:\n  ? !vault |\n    $ANSIBLE_VAULT;1.1;AES256\n    6162\n  : v\n  !unsafe '5': w\n",
        )
        .unwrap();
        let keys: Vec<&String> = doc["m"].as_object().unwrap().keys().collect();
        assert_eq!(keys, ["$ANSIBLE_VAULT;1.1;AES256\n6162\n", "5"]);
    }
}
