//! Resolving a pinned variable for a host: the scopes it is read from and its value.

use super::*;

/// member deviation → goatnet deviation → fleet. Returns (value, deviation|None);
/// value None = declared absent (or `fleet: null`).
pub fn resolve(spec: &Value, member: &str, goatnet: &str) -> (Option<Value>, Option<Value>) {
    if opted_out(spec, goatnet) {
        return (None, None);
    }
    let registry = registry_for(spec, goatnet);
    let serve = |v: Value| match (registry, &v) {
        (Some(r), Value::String(s)) => Value::String(served_from(s, r)),
        _ => v,
    };
    let devs = deviations(spec);
    for scope in [member, goatnet] {
        if let Some(dev) = devs.get(scope) {
            let dev = if dev.is_object() {
                dev.clone()
            } else {
                Value::Object(Map::new())
            };
            if truthy(get(&dev, "absent")) {
                return (None, Some(dev));
            }
            let v = get(&dev, "value").cloned().unwrap_or(Value::Null);
            return (Some(serve(v)), Some(dev));
        }
    }
    let fleet = get(spec, "fleet").cloned().unwrap_or(Value::Null);
    (
        if fleet.is_null() {
            None
        } else {
            Some(serve(fleet))
        },
        None,
    )
}

/// The goatnet whose table leaves `cname` off member group `member`: the
/// component is declared `absent: true` for the member or its goatnet, or it is
/// opt-in and the goatnet did not opt in. None when the member is in no goatnet,
/// the component is not in the table, or it resolves to a value (a `fleet: null`
/// with no deviation is unresolvable, which is a different refusal).
pub fn declared_absent(t: &Table, cname: &str, member: &str) -> Option<String> {
    let spec = t.components.get(cname)?;
    let (gn, _) = t
        .goatnets
        .iter()
        .find(|(_, g)| members_of(g).iter().any(|m| m == member))?;
    let (value, dev) = resolve(spec, member, gn);
    let absent =
        value.is_none() && (opted_out(spec, gn) || dev.is_some_and(|d| truthy(get(&d, "absent"))));
    absent.then(|| gn.clone())
}

/// Whether deviation scope `scope` belongs to the lite sidecar: a goatnet it
/// declares, or a member group of one (what `goatlite-render.py` writes).
pub fn lite_scope(t: &Table, scope: &str) -> bool {
    t.lite.iter().any(|gn| {
        gn == scope
            || t.goatnets
                .get(gn)
                .is_some_and(|g| members_of(g).iter().any(|m| m == scope))
    })
}

pub fn deviation_scope(spec: &Value, member: &str, goatnet: &str) -> Option<String> {
    let devs = deviations(spec);
    for scope in [member, goatnet] {
        if devs.contains_key(scope) {
            return Some(scope.to_string());
        }
    }
    None
}

/// The vars the table governs for `goatnet`'s members (resolve.py
/// governed_vars_for): an opt-in component's var only where the goatnet opted in.
pub fn governed_vars_for(components: &Map<String, Value>, goatnet: &str) -> BTreeSet<String> {
    components
        .iter()
        .filter(|(_, spec)| !opted_out(spec, goatnet))
        .filter_map(|(_, spec)| get(spec, "var").filter(|v| truthy(Some(v))).map(py_str))
        .collect()
}

pub fn artifact_type(spec: &Value) -> String {
    match get(spec, "artifact_type") {
        Some(v) if truthy(Some(v)) => py_str(v),
        _ => DEFAULT_ARTIFACT_TYPE.into(),
    }
}

// --- the group_vars tree ---------------------------------------------------------

#[derive(Debug, Clone)]
pub struct Resolution {
    pub key: Option<String>,
    pub state: &'static str,
    pub source: Option<String>,
    pub detail: Option<String>,
}

pub(super) fn sorted_yml(dir: &Path) -> Vec<PathBuf> {
    let mut out: Vec<PathBuf> = std::fs::read_dir(dir)
        .map(|rd| {
            rd.flatten()
                .map(|e| e.path())
                .filter(|p| p.extension().map(|e| e == "yml").unwrap_or(false) && p.is_file())
                .collect()
        })
        .unwrap_or_default();
    out.sort();
    out
}

/// key -> (value, source path). Ansible loads a group_vars dir alphabetically
/// and the LATER file wins on a key conflict; this mirrors that.
pub fn scope_vars(p: &Paths, directory: &Path) -> Result<BTreeMap<String, (Value, String)>> {
    let mut out = BTreeMap::new();
    for path in sorted_yml(directory) {
        if let Value::Object(m) = read_yaml(&path)? {
            for (k, v) in m {
                out.insert(k, (v, p.rel(&path)));
            }
        }
    }
    Ok(out)
}

/// key -> list of (role, value), for the last-resort resolution layer.
pub fn role_defaults(p: &Paths) -> Result<BTreeMap<String, Vec<(String, Value)>>> {
    let mut paths: Vec<PathBuf> = std::fs::read_dir(p.roles())
        .map(|rd| {
            rd.flatten()
                .map(|e| e.path().join("defaults/main.yml"))
                .filter(|f| f.is_file())
                .collect()
        })
        .unwrap_or_default();
    paths.sort();
    let mut out: BTreeMap<String, Vec<(String, Value)>> = BTreeMap::new();
    for path in paths {
        let role = path
            .parent()
            .and_then(|d| d.parent())
            .and_then(|r| r.file_name())
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        if let Value::Object(m) = read_yaml(&path)? {
            for (k, v) in m {
                out.entry(k).or_default().push((role.clone(), v));
            }
        }
    }
    Ok(out)
}

pub fn all_scope_vars(p: &Paths) -> Result<BTreeMap<String, (Value, String)>> {
    let all = p.group_vars().join("all.yml");
    if !all.exists() {
        return Ok(BTreeMap::new());
    }
    let mut out = BTreeMap::new();
    if let Value::Object(m) = read_yaml(&all)? {
        for (k, v) in m {
            out.insert(k, (v, p.rel(&all)));
        }
    }
    Ok(out)
}

pub fn resolve_var_full(
    var: &str,
    member_scope: &BTreeMap<String, (Value, String)>,
    all_scope: &BTreeMap<String, (Value, String)>,
    defaults: &BTreeMap<String, Vec<(String, Value)>>,
) -> Resolution {
    if let Some((value, source)) = member_scope.get(var) {
        return render_value(value, source);
    }
    if let Some((value, _)) = all_scope.get(var) {
        return render_value(value, "group_vars/all.yml");
    }
    let hits = defaults.get(var).cloned().unwrap_or_default();
    if hits.len() == 1 {
        return render_value(&hits[0].1, &format!("role default: {}", hits[0].0));
    }
    if hits.len() > 1 {
        let mut roles: Vec<&str> = hits.iter().map(|(r, _)| r.as_str()).collect();
        roles.sort();
        return Resolution {
            key: None,
            state: "unreadable",
            source: None,
            detail: Some(format!(
                "defined as a default by {} roles ({}) — no single default to attribute",
                hits.len(),
                roles.join(", ")
            )),
        };
    }
    Resolution {
        key: None,
        state: "unset",
        source: None,
        detail: Some("no group_vars entry, no role default".into()),
    }
}

pub fn render_value(value: &Value, source: &str) -> Resolution {
    let resolved = |key: String| Resolution {
        key: Some(key),
        state: "resolved",
        source: Some(source.to_string()),
        detail: None,
    };
    match value {
        Value::Bool(b) => resolved(b.to_string()),
        Value::String(s) => {
            if s.contains("{{") || s.contains("lookup(") {
                return Resolution {
                    key: None,
                    state: "unreadable",
                    source: Some(source.to_string()),
                    detail: Some("templated".into()),
                };
            }
            let low = s.trim().to_lowercase();
            if TRUTHY.contains(&low.as_str()) || FALSY.contains(&low.as_str()) {
                let norm = if TRUTHY.contains(&low.as_str()) {
                    "true"
                } else {
                    "false"
                };
                return resolved(norm.into());
            }
            resolved(s.clone())
        }
        Value::Null => resolved("null".into()),
        other => resolved(py_str(other)),
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;
    use goatbuilder::pins_table::apply_opt_in;

    #[test]
    fn a_component_is_declared_absent_only_by_absent_or_an_opt_in_not_taken() {
        let comps = json!({
            "gone": {"var": "gone_image", "fleet": "g@sha256:1", "deviations": {"meadow": {"absent": true, "reason": "r"}}},
            "gone-here": {"var": "gone_here_image", "fleet": "h@sha256:1", "deviations": {"meadow_b_hosts": {"absent": true, "reason": "r"}}},
            "moved": {"var": "moved_image", "fleet": "m@sha256:1", "deviations": {"meadow": {"value": "m@sha256:2", "reason": "r"}}},
            "extra": {"var": "extra_image", "fleet": "e@sha256:1", "opt_in": true},
            "unpinned": {"var": "unpinned_image", "fleet": null},
            "kept": {"var": "kept_image", "fleet": "k@sha256:1"},
        });
        let goatnets = json!({"meadow": {"members": ["meadow_hosts", "meadow_b_hosts"]}});
        let t = Table {
            goatnets: goatnets.as_object().unwrap().clone(),
            components: comps.as_object().unwrap().clone(),
            lite: BTreeSet::new(),
            placement: Placement::default(),
        };
        assert_eq!(
            declared_absent(&t, "gone", "meadow_hosts").as_deref(),
            Some("meadow"),
            "absent for the goatnet"
        );
        assert_eq!(
            declared_absent(&t, "gone-here", "meadow_b_hosts").as_deref(),
            Some("meadow"),
            "absent for the member"
        );
        assert_eq!(
            declared_absent(&t, "gone-here", "meadow_hosts"),
            None,
            "the other member runs it"
        );
        assert_eq!(
            declared_absent(&t, "moved", "meadow_hosts"),
            None,
            "a value deviation runs it"
        );
        assert_eq!(
            declared_absent(&t, "extra", "meadow_hosts").as_deref(),
            Some("meadow"),
            "opt-in the goatnet did not take"
        );
        assert_eq!(
            declared_absent(&t, "unpinned", "meadow_hosts"),
            None,
            "unresolvable is not absent"
        );
        assert_eq!(declared_absent(&t, "kept", "meadow_hosts"), None);
        assert_eq!(
            declared_absent(&t, "gone", "elsewhere_hosts"),
            None,
            "in no goatnet"
        );
        assert_eq!(
            declared_absent(&t, "nothing", "meadow_hosts"),
            None,
            "not in the table"
        );
    }

    #[test]
    fn render_value_normalises_as_the_package_does() {
        assert_eq!(render_value(&json!(true), "s").key.as_deref(), Some("true"));
        assert_eq!(
            render_value(&json!("Yes"), "s").key.as_deref(),
            Some("true")
        );
        assert_eq!(
            render_value(&json!("off"), "s").key.as_deref(),
            Some("false")
        );
        assert_eq!(render_value(&json!(null), "s").key.as_deref(), Some("null"));
        assert_eq!(render_value(&json!(5), "s").key.as_deref(), Some("5"));
        let r = render_value(&json!("{{ x }}"), "s");
        assert_eq!(
            (r.state, r.detail.as_deref()),
            ("unreadable", Some("templated"))
        );
        let r = render_value(&json!("a lookup('env', 'X') b"), "s");
        assert_eq!(r.state, "unreadable");
    }

    #[test]
    fn resolve_precedence_is_member_then_goatnet_then_fleet() {
        let spec = json!({"fleet": "f@sha256:0", "deviations": {"g": {"value": "gv", "reason": "r"}, "m": {"absent": true, "reason": "r"}}});
        assert_eq!(resolve(&spec, "m", "g").0, None);
        assert_eq!(resolve(&spec, "other", "g").0, Some(json!("gv")));
        assert_eq!(resolve(&spec, "other", "h").0, Some(json!("f@sha256:0")));
        assert_eq!(deviation_scope(&spec, "other", "g").as_deref(), Some("g"));
    }

    /// An opt-in component resolves only for a goatnet whose row lists it
    /// (resolve.py apply_opt_in / opted_out, same words).
    #[test]
    fn an_opt_in_component_resolves_only_where_a_goatnet_opts_in() {
        let goatnets: Map<String, Value> = serde_json::from_value(json!({
            "g": {"members": ["m"], "opt_in": ["map"]}, "h": {"members": ["n"]}}))
        .unwrap();
        let mut comps: Map<String, Value> = serde_json::from_value(json!({
            "map": {"var": "map_image", "opt_in": true, "fleet": "f@sha256:0"},
            "plain": {"var": "plain_image", "fleet": "p@sha256:0"}}))
        .unwrap();
        apply_opt_in(&goatnets, &mut comps).unwrap();
        assert_eq!(
            resolve(&comps["map"], "m", "g").0,
            Some(json!("f@sha256:0"))
        );
        assert_eq!(resolve(&comps["map"], "n", "h"), (None, None));
        assert!(
            opted_out(&comps["map"], "h")
                && !opted_out(&comps["map"], "g")
                && !opted_out(&comps["plain"], "h")
        );
        assert_eq!(
            resolve(&comps["plain"], "n", "h").0,
            Some(json!("p@sha256:0"))
        );
        // Its var is governed only where a goatnet opted in (resolve.py governed_vars_for).
        let names = |g: &str| governed_vars_for(&comps, g).into_iter().collect::<Vec<_>>();
        assert_eq!(
            (names("g"), names("h")),
            (
                vec!["map_image".to_string(), "plain_image".to_string()],
                vec!["plain_image".to_string()]
            )
        );
        let refused = |g: Value| {
            let g: Map<String, Value> = serde_json::from_value(g).unwrap();
            apply_opt_in(&g, &mut comps.clone())
                .err()
                .map(coded_text)
                .unwrap_or_default()
        };
        assert!(refused(json!({"g": {"members": ["m"], "opt_in": ["plain"]}})).contains("goatnet 'g': `opt_in:` names 'plain', which is not an opt-in component (`opt_in: true`)"));
        assert!(
            refused(json!({"g": {"members": ["m"], "opt_in": ["nope"]}}))
                .contains("which is not a component")
        );
        assert!(refused(json!({"g": {"members": ["m"], "opt_in": "map"}}))
            .contains("`opt_in:` must be a list of component names"));
    }
}
