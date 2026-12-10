//! The fleet pin table as text: fleet-pins.yaml and its lite sidecar read as
//! the Python package reads them (resolve.py), merged and checked for shape.
//! pins.rs reads the files and re-exports these. Fuzzed by `fuzz/` targets
//! `pins_yaml` and `pins_table`.

use std::collections::BTreeSet;

use anyhow::Result;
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

/// A YAML document as a JSON value, with PyYAML's shapes where they differ from
/// serde_yaml's: a tagged node is its inner value, a non-string key is its
/// text. Bool-words (`yes`, `on`) stay strings — every consumer below
/// normalises them exactly as the package normalises the bool they would be.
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
                let key = match k {
                    serde_yaml::Value::String(s) => s.clone(),
                    serde_yaml::Value::Bool(b) => b.to_string(),
                    serde_yaml::Value::Number(n) => n.to_string(),
                    serde_yaml::Value::Null => "null".into(),
                    other => serde_yaml::to_string(other)
                        .unwrap_or_default()
                        .trim()
                        .to_string(),
                };
                out.insert(key, yaml_to_json(val));
            }
            Value::Object(out)
        }
        serde_yaml::Value::Tagged(t) => yaml_to_json(&t.value),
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
        if get(spec, OPTED_KEY).is_some() {
            return die(format!(
                "component '{cname}': `{OPTED_KEY}:` is not a key a table may set"
            ));
        }
    }
    let lite = match lite()? {
        Some(sidecar) => merge_lite(sidecar, &mut goatnets, &mut components)?,
        None => BTreeSet::new(),
    };
    apply_opt_in(&goatnets, &mut components)?;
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
    use super::template_matches;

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
}
