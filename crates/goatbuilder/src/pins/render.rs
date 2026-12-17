//! Rendering the generated pins file and the signed intent's body.

use super::*;

// --- rendering 1: pins.yml -----------------------------------------------------------

const HEADER: &str = "---
# {member} image pins. GENERATED FILE — do not hand-edit; regenerate via
# ops/pins/generate-pins.py.
#
# Rendered from ops/pins/fleet-pins.yaml, which is the ONE home for every
# governed `*_image` / release-tag pin of the `{goatnet}` goatnet. Rationale,
# rollback targets and deviation reasons live there, next to the value.
# Canon: docs/design/environment-parity.md §3.
#
# To bump an image: edit fleet-pins.yaml, rerun the generator, commit both. The
# `fleet-pins` CI job refuses drift between the table and this file, and refuses
# a governed pin defined anywhere else in this goatnet's group_vars.
#
# WHY the copies are generated rather than hand-kept:
{members_block}
#
# PRECEDENCE HAZARD (the reason a hand pin must not come back): within one
# group_vars directory ansible loads files alphabetically and the later file
# WINS on a key conflict. `vars.yml` sorts after `pins.yml`, so a pin re-added
# to vars.yml would silently shadow this file. That is what the CI job's
# outside-pins.yml scan exists to catch.

";

pub fn wrap_comment(text: &str) -> Vec<String> {
    let (width, indent) = (76usize, "# ");
    let mut out = Vec::new();
    let mut line = indent.to_string();
    for word in text.split_whitespace() {
        if line.chars().count() + word.chars().count() + 1 > width && line.trim() != indent.trim() {
            out.push(line.trim_end().to_string());
            line = format!("{indent}{word} ");
        } else {
            line.push_str(word);
            line.push(' ');
        }
    }
    if line.trim() != indent.trim() {
        out.push(line.trim_end().to_string());
    }
    out
}

pub fn render_pins(member: &str, goatnet: &str, t: &Table) -> String {
    let members = members_of(&t.goatnets[goatnet]);
    let peers: Vec<&String> = members.iter().filter(|m| m.as_str() != member).collect();
    let members_sentence = if !peers.is_empty() {
        let mut all = vec![member.to_string()];
        all.extend(peers.iter().map(|s| s.to_string()));
        format!("the `{goatnet}` goatnet's mgmt nodes are one fabric (design doc §7 node-parity rule). {} render from the same table row, so bumping one and missing the other is structurally impossible.", all.join(" and "))
    } else {
        format!("the `{goatnet}` goatnet has one member today; the table row is still the single home so a second node inherits the pins by existing.")
    };
    let body = HEADER
        .replace("{member}", member)
        .replace("{goatnet}", goatnet)
        .replace(
            "{members_block}",
            &wrap_comment(&members_sentence).join("\n"),
        );

    let mut lines: Vec<String> = vec![
        "# --- consistency: which generation governs this node (CF-3) ---".into(),
        format!("consistency_goatnet: \"{goatnet}\""),
        format!("consistency_member_group: \"{member}\""),
        String::new(),
    ];
    // The goatnet's own image registry (ADR 1350; generate-pins.py, same lines):
    // every image pin below names it, and docker-engine trusts it with this
    // host's client certificate. A loopback registry needs no certs.d entry.
    let registry = image_registry_of(&t.goatnets, goatnet);
    if !registry.is_empty() && !registry_is_loopback(&registry) {
        lines.push("# --- image registry: the goatnet row's image_registry (ADR 1350) ---".into());
        lines.push(format!(
            "docker_engine_image_registry: \"{}\"",
            registry_host(&registry)
        ));
        lines.push(String::new());
    }
    let mut watch: BTreeMap<String, Vec<String>> = BTreeMap::new();
    for (cname, spec) in &t.components {
        let paths: Vec<String> = match get(spec, "render_watch") {
            Some(Value::Array(a)) => a.iter().map(py_str).collect(),
            _ => Vec::new(),
        };
        if paths.is_empty() {
            continue;
        }
        if !t.placement.carries(cname, spec, member) {
            continue;
        }
        let (value, _dev) = resolve(spec, member, goatnet);
        if value.is_none() {
            continue;
        }
        let key = match get(spec, "ledger_component") {
            Some(v) if truthy(Some(v)) => py_str(v),
            _ => cname.clone(),
        };
        watch.insert(key, paths);
    }
    if !watch.is_empty() {
        lines.push("# --- consistency: declared config render watch-sets (CF-4) ---".into());
        lines.push("# Consumed by rollback-ledger/tasks/render-manifest.yml (default-off:".into());
        lines.push("# consistency_render_manifest_enabled). Declared in fleet-pins.yaml;".into());
        lines.push("# see docs/design/consistency-foundation.md §5.2a.".into());
        lines.push("consistency_render_watch:".into());
        for (key, paths) in &watch {
            lines.push(format!("  \"{key}\":"));
            for pth in paths {
                lines.push(format!("    - \"{pth}\""));
            }
        }
        lines.push(String::new());
    }
    for (cname, spec) in &t.components {
        if opted_out(spec, goatnet) {
            continue; // an opt-in component this goatnet did not opt in to: not named
        }
        if !t.placement.carries(cname, spec, member) {
            continue; // another type's component, or not this typed group's: not named
        }
        let (value, dev) = resolve(spec, member, goatnet);
        let reason = |d: &Value| s_of(get(d, "reason")).trim().to_string();
        match value {
            None => {
                lines.push(format!(
                    "# {cname} — NOT DEPLOYED here (declared `absent` in fleet-pins.yaml)."
                ));
                let d = dev.unwrap_or(Value::Object(Map::new()));
                lines.extend(wrap_comment(&format!("Reason: {}", reason(&d))));
                lines.push(String::new());
                continue;
            }
            Some(v) => {
                lines.push(format!("# {cname}"));
                if let Some(d) = &dev {
                    lines.extend(wrap_comment(&format!(
                        "DEVIATION from the fleet value. Reason: {}",
                        reason(d)
                    )));
                    if truthy(get(d, "until")) {
                        lines.push(format!("# until: {}", s_of(get(d, "until"))));
                    }
                }
                if truthy(get(spec, "note")) {
                    lines.extend(wrap_comment(s_of(get(spec, "note")).trim()));
                }
                lines.push(format!("{}: \"{}\"", s_of(get(spec, "var")), py_str(&v)));
                lines.push(String::new());
            }
        }
    }
    format!("{body}{}\n", lines.join("\n").trim_end_matches('\n'))
}

// --- rendering 2: IntentV1 (intent.py) ---------------------------------------------

pub fn sha256_of_file(path: &Path) -> Result<String> {
    Ok(sha256_of(&std::fs::read(path).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-254",
            format!("{}: {e}", path.display()),
        ))
    })?))
}

pub(super) fn declared_block(scope: &str, dev: &Value) -> Value {
    let mut out = Map::new();
    out.insert("scope".into(), Value::String(scope.into()));
    out.insert("reason".into(), Value::String(one_line(get(dev, "reason"))));
    if truthy(get(dev, "until")) {
        out.insert("until".into(), Value::String(s_of(get(dev, "until"))));
    }
    Value::Object(out)
}

pub(super) fn var_cell(r: &Resolution) -> Value {
    let mut cell = Map::new();
    match r.state {
        "resolved" => {
            cell.insert("state".into(), json!("resolved"));
            cell.insert(
                "value".into(),
                r.key.clone().map(Value::String).unwrap_or(Value::Null),
            );
            cell.insert(
                "source".into(),
                r.source.clone().map(Value::String).unwrap_or(Value::Null),
            );
        }
        "unreadable" => {
            cell.insert("state".into(), json!("unreadable"));
            cell.insert(
                "detail".into(),
                r.detail.clone().map(Value::String).unwrap_or(Value::Null),
            );
            if let Some(s) = &r.source {
                if !s.is_empty() {
                    cell.insert("source".into(), Value::String(s.clone()));
                }
            }
        }
        _ => {
            cell.insert("state".into(), json!("unset"));
            cell.insert(
                "detail".into(),
                r.detail.clone().map(Value::String).unwrap_or(Value::Null),
            );
        }
    }
    Value::Object(cell)
}

pub(super) struct Tree {
    pub(super) all_scope: BTreeMap<String, (Value, String)>,
    pub(super) defaults: BTreeMap<String, Vec<(String, Value)>>,
    pub(super) scopes: BTreeMap<String, BTreeMap<String, (Value, String)>>,
}

pub(super) fn var_row(
    row: &Value,
    members: &[String],
    goatnet: &str,
    tree: &Tree,
    cap_devs: &Map<String, Value>,
) -> Value {
    let var = s_of(get(row, "var"));
    let mut out = Map::new();
    out.insert("var".into(), Value::String(var.clone()));
    out.insert("why".into(), Value::String(one_line(get(row, "why"))));
    let mut cells = Map::new();
    for m in members {
        cells.insert(
            m.clone(),
            var_cell(&resolve_var_full(
                &var,
                &tree.scopes[m],
                &tree.all_scope,
                &tree.defaults,
            )),
        );
    }
    out.insert("members".into(), Value::Object(cells));
    let mut declared = Map::new();
    if let Some(Value::Object(scopes)) = cap_devs.get(&var) {
        for (scope, dev) in scopes {
            if members.contains(scope) || scope == goatnet {
                let dev = if dev.is_object() {
                    dev.clone()
                } else {
                    Value::Object(Map::new())
                };
                declared.insert(scope.clone(), declared_block(scope, &dev));
            }
        }
    }
    if !declared.is_empty() {
        out.insert("declared".into(), Value::Object(declared));
    }
    Value::Object(out)
}

/// The group_vars key a goatnet's row names for its CA id when it names none:
/// the key tutorial 1 has a founder set (intent.py `DEFAULT_CA_ID_VAR`).
const DEFAULT_CA_ID_VAR: &str = "goat_ca_id";

pub(super) fn resolve_ca_id(spec: &Value, members: &[String], tree: &Tree) -> Value {
    let var = match get(spec, "ca_id_var") {
        Some(v) if truthy(Some(v)) => py_str(v),
        _ => DEFAULT_CA_ID_VAR.to_string(),
    };
    let mut values: BTreeSet<String> = BTreeSet::new();
    for m in members {
        let r = resolve_var_full(&var, &tree.scopes[m], &tree.all_scope, &tree.defaults);
        let key = match &r.key {
            Some(k) if r.state == "resolved" && !k.is_empty() => k.clone(),
            _ => continue,
        };
        if r.source
            .as_deref()
            .unwrap_or("")
            .starts_with("role default:")
        {
            continue;
        }
        values.insert(key);
    }
    if values.len() == 1 {
        Value::String(values.into_iter().next().unwrap())
    } else {
        Value::Null
    }
}

/// Everything except serial / generated_at / content_hash — exactly the part that is hashed.
#[allow(clippy::too_many_arguments)]
pub fn build_body(
    p: &Paths,
    goatnet: &str,
    t: &Table,
    caps: &Value,
    member_of: &[(String, String)],
    allow: &BTreeSet<String>,
    outside: &[(String, String, String)],
) -> Result<Map<String, Value>> {
    let spec = &t.goatnets[goatnet];
    let members = members_of(spec);
    let mut scopes = BTreeMap::new();
    for m in &members {
        scopes.insert(m.clone(), scope_vars(p, &p.group_vars().join(m))?);
    }
    let tree = Tree {
        all_scope: all_scope_vars(p)?,
        defaults: role_defaults(p)?,
        scopes,
    };
    let cap_devs = match get(caps, "deviations") {
        Some(Value::Object(o)) => o.clone(),
        _ => Map::new(),
    };

    let mut comps = Vec::new();
    for (cname, cspec) in &t.components {
        // An opt-in component this goatnet did not opt in to is not in its intent.
        if opted_out(cspec, goatnet) {
            continue;
        }
        let mut entry = Map::new();
        entry.insert("name".into(), Value::String(cname.clone()));
        entry.insert(
            "var".into(),
            get(cspec, "var").cloned().unwrap_or(Value::Null),
        );
        entry.insert("artifact_type".into(), Value::String(artifact_type(cspec)));
        entry.insert("members".into(), Value::Object(Map::new()));
        if let Some(l) = get(cspec, "ledger_component") {
            entry.insert("ledger_component".into(), l.clone());
        }
        if truthy(get(cspec, "render_watch")) {
            entry.insert(
                "render_watch".into(),
                get(cspec, "render_watch").cloned().unwrap_or(Value::Null),
            );
        }
        if truthy(get(cspec, "note")) {
            entry.insert("note".into(), Value::String(one_line(get(cspec, "note"))));
        }
        let mut cells = Map::new();
        for m in &members {
            let (value, dev) = resolve(cspec, m, goatnet);
            let scope = deviation_scope(cspec, m, goatnet).unwrap_or_default();
            match value {
                None => {
                    let mut c = Map::new();
                    c.insert("state".into(), json!("absent"));
                    c.insert(
                        "declared".into(),
                        declared_block(&scope, &dev.unwrap_or(Value::Object(Map::new()))),
                    );
                    cells.insert(m.clone(), Value::Object(c));
                }
                Some(v) => {
                    let mut c = Map::new();
                    c.insert("state".into(), json!("resolved"));
                    c.insert("value".into(), v);
                    if let Some(d) = dev {
                        c.insert("declared".into(), declared_block(&scope, &d));
                    }
                    cells.insert(m.clone(), Value::Object(c));
                }
            }
        }
        entry.insert("members".into(), Value::Object(cells));
        comps.push(Value::Object(entry));
    }

    let mut retired = Vec::new();
    if let Some(Value::Array(rows)) = get(caps, "retired") {
        for row in rows {
            let var = s_of(get(row, "var"));
            let mut present: Vec<Value> = members
                .iter()
                .filter(|m| tree.scopes[*m].contains_key(&var))
                .map(|m| Value::String(m.clone()))
                .collect();
            if tree.all_scope.contains_key(&var) {
                present.push(json!("group_vars/all.yml"));
            }
            retired
                .push(json!({"var": var, "why": one_line(get(row, "why")), "present_in": present}));
        }
    }

    let mut sorted_outside: Vec<&(String, String, String)> = outside.iter().collect();
    sorted_outside.sort();
    let ungoverned: Vec<Value> = sorted_outside
        .iter()
        .filter(|(m, _, _)| member_of.iter().any(|(mm, g)| mm == m && g == goatnet))
        .map(|(m, k, path)| json!({"member": m, "var": k, "source": path, "allowlisted": allow.contains(&format!("{m}:{k}"))}))
        .collect();

    let rows = |section: &str| -> Vec<Value> {
        match get(caps, section) {
            Some(Value::Array(a)) => a
                .iter()
                .map(|r| var_row(r, &members, goatnet, &tree, &cap_devs))
                .collect(),
            _ => Vec::new(),
        }
    };

    // The input files this generation was rendered from (intent.py `sources_of`).
    // A goatnet declared in fleet-pins.yaml: the fleet table and the capabilities
    // file. A goatnet declared in the lite sidecar (ADR 1213): the fleet table,
    // the sidecar and the capabilities file. A pin table is recorded as the hash
    // of this goatnet's own part of it ([`goatnet_slice`]), so another goatnet's
    // rows leave this intent and its signature current.
    let mut scopes: BTreeSet<String> = members.iter().cloned().collect();
    scopes.insert(goatnet.to_string());
    let mut sources = Map::new();
    sources.insert(
        p.rel(&p.table()),
        Value::String(slice_hash(&p.table(), goatnet, &scopes)?),
    );
    if t.lite.contains(goatnet) {
        sources.insert(
            p.rel(&p.lite_table()),
            Value::String(slice_hash(&p.lite_table(), goatnet, &scopes)?),
        );
    }
    for caps_file in p.caps_files() {
        sources.insert(
            p.rel(&caps_file),
            Value::String(sha256_of_file(&caps_file)?),
        );
    }

    let mut body = Map::new();
    body.insert("format".into(), json!(INTENT_FORMAT));
    body.insert("goatnet".into(), json!(goatnet));
    body.insert(
        "members".into(),
        Value::Array(members.iter().map(|m| Value::String(m.clone())).collect()),
    );
    body.insert("ttl_seconds".into(), json!(TTL_SECONDS));
    body.insert("ca_id".into(), resolve_ca_id(spec, &members, &tree));
    body.insert("sources".into(), Value::Object(sources));
    body.insert("components".into(), Value::Array(comps));
    body.insert("capabilities".into(), Value::Array(rows("capabilities")));
    body.insert("node_shape".into(), Value::Array(rows("node_shape")));
    body.insert("retired".into(), Value::Array(retired));
    body.insert("ungoverned".into(), Value::Array(ungoverned));
    Ok(body)
}

/// One goatnet's part of a pin table (intent.py `goatnet_slice`, same rule): its
/// own `goatnets:` row, every component definition with its `deviations:` cut
/// to the goatnet and its members, and any other top-level key whole. A
/// component left with nothing (a sidecar entry for another goatnet) is dropped.
pub fn goatnet_slice(data: &Value, goatnet: &str, scopes: &BTreeSet<String>) -> Value {
    let mut out = Map::new();
    for (key, value) in obj(data).into_iter().flatten() {
        let part = match (key.as_str(), value) {
            ("goatnets", Value::Object(g)) => Value::Object(
                g.iter()
                    .filter(|(gn, _)| gn.as_str() == goatnet)
                    .map(|(k, v)| (k.clone(), v.clone()))
                    .collect(),
            ),
            ("components", Value::Object(c)) => {
                let mut comps = Map::new();
                for (cname, spec) in c {
                    let Value::Object(spec) = spec else {
                        comps.insert(cname.clone(), spec.clone());
                        continue;
                    };
                    let mut spec = spec.clone();
                    if let Some(Value::Object(devs)) = spec.remove("deviations") {
                        let own: Map<String, Value> = devs
                            .into_iter()
                            .filter(|(scope, _)| scopes.contains(scope))
                            .collect();
                        if !own.is_empty() {
                            spec.insert("deviations".into(), Value::Object(own));
                        }
                    }
                    if !spec.is_empty() {
                        comps.insert(cname.clone(), Value::Object(spec));
                    }
                }
                Value::Object(comps)
            }
            _ => value.clone(),
        };
        out.insert(key.clone(), part);
    }
    Value::Object(out)
}

/// The sha256 of the canonical JSON of `goatnet`'s part of the pin table at `path`.
pub(super) fn slice_hash(path: &Path, goatnet: &str, scopes: &BTreeSet<String>) -> Result<String> {
    Ok(sha256_of(
        canonical_json(&goatnet_slice(&read_yaml(path)?, goatnet, scopes)).as_bytes(),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wrap_comment_matches_the_generator() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let got = wrap_comment("the `zagros` goatnet's mgmt nodes are one fabric (design doc §7 node-parity rule). zagros_hosts and zagros_b_hosts and zagros_cloud_hosts render from the same table row, so bumping one and missing the other is structurally impossible.");
        // the generator counts the trailing space before it decides to wrap
        assert_eq!(
            got,
            vec![
                "# the `zagros` goatnet's mgmt nodes are one fabric (design doc §7 node-parity",
                "# rule). zagros_hosts and zagros_b_hosts and zagros_cloud_hosts render from the",
                "# same table row, so bumping one and missing the other is structurally",
                "# impossible.",
            ]
        );
        assert!(wrap_comment("   ").is_empty());
    }
}
