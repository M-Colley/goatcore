//! The checks `pins validate` runs on a pin table: null pins, refs and releases,
//! member deviations, storage TLS and cutover.

use super::*;

/// The one-core-host example site's absent list, the block a new goatnet copies.
pub const EXAMPLE_ABSENT: &str =
    "ops/ansible/group_vars/_examples/zagros_hosts/absent-components.yaml";

/// (component, member, goatnet) for each `fleet: null` component a listed goatnet
/// neither deviates from nor opts out of, in table order (as resolve.py).
pub fn unresolved_null_pins(t: &Table) -> Vec<(String, String, String)> {
    let mut out = Vec::new();
    for (cname, spec) in &t.components {
        if !matches!(get(spec, "fleet"), Some(Value::Null)) {
            continue;
        }
        let devs = get(spec, "deviations")
            .and_then(|d| d.as_object())
            .cloned()
            .unwrap_or_default();
        for (gn, spec_gn) in &t.goatnets {
            if opted_out(spec, gn) {
                continue;
            }
            for m in members_of(spec_gn) {
                if !devs.contains_key(&m) && !devs.contains_key(gn) {
                    out.push((cname.clone(), m, gn.clone()));
                }
            }
        }
    }
    out
}

/// The refusal for unresolved_null_pins: every component, and the block that
/// declares each absent for its goatnet under the component's `deviations:`.
pub fn null_pins_refusal(missing: &[(String, String, String)]) -> String {
    let mut lines = vec![format!(
        "{} component(s) have `fleet: null` and no deviation for a goatnet that lists them, so their pins are unresolvable:",
        missing.len()
    )];
    for (cname, m, gn) in missing {
        lines.push(format!(
            "  {cname}: '{m}' (goatnet '{gn}') carries no deviation"
        ));
    }
    lines.push("For each component this goatnet does not run, add under its `deviations:` in ops/pins/fleet-pins.yaml:".into());
    let goatnets: BTreeSet<&String> = missing.iter().map(|(_, _, gn)| gn).collect();
    for gn in goatnets {
        lines.push(format!(
            "      {gn}:\n        absent: true\n        reason: <why this goatnet does not run it>"
        ));
    }
    lines.push(format!(
        "A one-core-host site also declares absent the components no standup phase deploys on one host; {EXAMPLE_ABSENT} lists them all (a scaffold from the example prints the block for the new goatnet)."
    ));
    lines.join("\n")
}

pub(super) fn check_ref(
    cname: &str,
    where_: &str,
    reference: &Value,
    allow_mutable: bool,
) -> Result<()> {
    let r = match reference.as_str() {
        Some(r) if !r.trim().is_empty() => r,
        _ => {
            return die(format!(
                "component '{cname}' {where_}: image ref must be a non-empty string"
            ))
        }
    };
    if is_digest(r) {
        return Ok(());
    }
    if !allow_mutable {
        return die(format!("component '{cname}' {where_}: '{r}' is a mutable/bare tag. Pins must carry a multi-arch INDEX digest (@sha256:…, F-245). A mutable tag is legal only inside a deviation stanza whose reason says why."));
    }
    Ok(())
}

/// A play's path inside an archive, plain and relative.
fn release_play_path(p: &str) -> bool {
    regex::Regex::new(r"\A[A-Za-z0-9_][A-Za-z0-9_./-]*\.ya?ml\z")
        .unwrap()
        .is_match(p)
        && !p.split('/').any(|x| ["", ".", ".."].contains(&x))
}

/// A file name of a release: one path segment of `[A-Za-z0-9._+-]`, the names
/// the `release-file` role accepts on the host, so a name it would refuse is
/// refused here, before anything is fetched.
fn release_file_name(v: &Value) -> bool {
    matches!(v.as_str(), Some(s) if !s.is_empty() && s != "." && s != ".." && !s.ends_with(".attestations.json") && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(&b)))
}

/// A `release` component (gate J23): its `release:` declaration and every pin
/// it carries. Mirrors goat_consistency.resolve.check_release word for word.
fn check_release(
    cname: &str,
    spec: &Value,
    fleet: &Value,
    devs: &Map<String, Value>,
) -> Result<()> {
    let rel = match get(spec, "release") {
        Some(Value::Object(o)) => o,
        _ => return die(format!("component '{cname}' is artifact_type 'release' but has no `release:` mapping (checksums, files, signer)")),
    };
    let mut unknown: Vec<&String> = rel
        .keys()
        .filter(|k| !RELEASE_KEYS.contains(&k.as_str()))
        .collect();
    unknown.sort();
    if let Some(k) = unknown.first() {
        return die(format!(
            "component '{cname}': `release:` has an unknown key '{k}' (known: {})",
            RELEASE_KEYS.join(", ")
        ));
    }
    if !rel.get("checksums").map(release_file_name).unwrap_or(false) {
        return die(format!("component '{cname}': `release.checksums:` must name the release's checksums file, one file name"));
    }
    if rel
        .get("bundle")
        .is_some_and(|b| !b.as_str().is_some_and(|b| RELEASE_BUNDLES.contains(&b)))
    {
        return die(format!("component '{cname}': `release.bundle:` must be one of {} (the signature beside the checksums file)", RELEASE_BUNDLES.join(", ")));
    }
    if let Some(p) = rel.get("play") {
        if !p.as_str().is_some_and(release_play_path) {
            return die(format!("component '{cname}': `release.play:` is a play's path inside the release's archive"));
        }
        if ["deploy_playbook", "source"]
            .iter()
            .any(|k| get(spec, k).is_some())
        {
            return die(format!("component '{cname}' declares `release.play` and deploy_playbook or source; its play is in one place"));
        }
    }
    let files = match rel.get("files") {
        Some(Value::Object(f)) if !f.is_empty() => f,
        _ => return die(format!("component '{cname}': `release.files:` must map each architecture ({}) to its file name", RELEASE_ARCHES.join(", "))),
    };
    let mut arches: Vec<&String> = files.keys().collect();
    arches.sort();
    for arch in arches {
        if !RELEASE_ARCHES.contains(&arch.as_str()) {
            return die(format!(
                "component '{cname}': `release.files:` names architecture '{arch}' (known: {})",
                RELEASE_ARCHES.join(", ")
            ));
        }
        if !release_file_name(&files[arch.as_str()]) {
            return die(format!(
                "component '{cname}': `release.files.{arch}:` must be one file name"
            ));
        }
    }
    if !is_release_signer(&s_of(rel.get("signer").filter(|v| v.is_string()))) {
        return die(format!("component '{cname}': `release.signer:` is the workflow that signs the release, https://github.com/<owner>/<repository>/.github/workflows/<file>.yml, with no ref: the pin's tag is its ref"));
    }
    let mut refs: Vec<(String, &Value)> = Vec::new();
    if !fleet.is_null() {
        refs.push(("fleet".into(), fleet));
    }
    for (scope, dev) in devs {
        if let Some(v) = get(dev, "value") {
            refs.push((format!("deviation '{scope}'"), v));
        }
    }
    for (where_, v) in refs {
        let r = v.as_str().unwrap_or_default();
        if !is_release_ref(r) {
            return die(format!("component '{cname}' {where_}: '{}' is not a release pin <owner>/<repository>@<tag>@sha256:<digest of its checksums file>", py_str(v)));
        }
        let repo = r.split_once('@').map(|(repo, _)| repo).unwrap_or_default();
        let signer = rel
            .get("signer")
            .and_then(Value::as_str)
            .unwrap_or_default();
        if !pin_repository_is_signers(repo, signer) {
            return die(format!("component '{cname}' {where_}: the pin's repository '{repo}' is not the repository of `release.signer:` ('{}'): a release pin's repository must be its signer's repository", signer_repository(signer).unwrap_or_default()));
        }
    }
    Ok(())
}

/// Schema + policy validation. Returns member -> goatnet (in the table's order).
pub fn validate(p: &Paths, t: &Table) -> Result<Vec<(String, String)>> {
    let mut member_of: Vec<(String, String)> = Vec::new();
    let claimed = |member_of: &Vec<(String, String)>, m: &str| {
        member_of
            .iter()
            .find(|(x, _)| x == m)
            .map(|(_, g)| g.clone())
    };
    for (gn, spec) in &t.goatnets {
        let members = members_of(spec);
        if members.is_empty() {
            return die(format!("goatnet '{gn}' declares no members"));
        }
        for m in members {
            if let Some(prev) = claimed(&member_of, &m) {
                return die(format!(
                    "member '{m}' is claimed by both '{prev}' and '{gn}'"
                ));
            }
            if !p.group_vars().join(&m).is_dir() {
                return die(format!(
                    "goatnet '{gn}' lists member '{m}', but {}/{m}/ does not exist",
                    p.rel(&p.group_vars())
                ));
            }
            member_of.push((m, gn.clone()));
        }
    }
    for (name, _) in &member_of {
        if t.goatnets.contains_key(name) {
            return die(format!("name '{name}' is both a goatnet and a member host-group; deviation keys would be ambiguous"));
        }
    }
    let mut seen_vars: BTreeMap<String, String> = BTreeMap::new();
    for (cname, spec) in &t.components {
        let var = get(spec, "var");
        let var = match var {
            Some(v) if truthy(Some(v)) => py_str(v),
            _ => return die(format!("component '{cname}' has no `var:`")),
        };
        if let Some(prev) = seen_vars.get(&var) {
            return die(format!(
                "var '{var}' is declared by both component '{prev}' and '{cname}'"
            ));
        }
        seen_vars.insert(var, cname.clone());
        let fleet = match get(spec, "fleet") {
            Some(f) => f,
            None => return die(format!("component '{cname}' has no `fleet:` (use `fleet: null` when there is no value of record yet)")),
        };
        if !fleet.is_null() {
            check_ref(cname, "fleet", fleet, false)?;
        }
        let devs = match get(spec, "deviations") {
            None | Some(Value::Null) => Map::new(),
            Some(Value::Object(o)) => o.clone(),
            Some(_) => {
                return die(format!(
                    "component '{cname}': `deviations:` must be a mapping"
                ))
            }
        };
        check_one_host(cname, spec)?;
        check_replicated_standby(cname, spec)?;
        check_storage_tls(cname, spec)?;
        check_cutover(cname, spec)?;
        if let Some(o) = get(spec, "opt_in") {
            if !o.is_boolean() {
                return die(format!(
                    "component '{cname}': `opt_in:` must be true or false"
                ));
            }
        }
        for (scope, dev) in &devs {
            let dev = if dev.is_object() {
                dev.clone()
            } else {
                Value::Object(Map::new())
            };
            let owner = if t.goatnets.contains_key(scope) {
                Some(scope.clone())
            } else {
                claimed(&member_of, scope)
            };
            if let Some(owner) = owner {
                if opted_out(spec, &owner) && !truthy(get(&dev, "absent")) {
                    return die(format!("component '{cname}' is opt-in (`opt_in: true`), and '{scope}' sets a value for goatnet '{owner}', which does not list it under `opt_in:`. Add it to that goatnet's `opt_in:` list, or drop the deviation"));
                }
            }
            if !t.goatnets.contains_key(scope) && !member_of.iter().any(|(m, _)| m == scope) {
                return die(format!("component '{cname}': deviation scope '{scope}' is neither a listed goatnet nor a member host-group"));
            }
            if s_of(get(&dev, "reason").filter(|v| truthy(Some(v))))
                .trim()
                .is_empty()
            {
                return die(format!("component '{cname}': deviation '{scope}' has no `reason:` — a deviation without a reason is a schema error (design doc §2 principle 2)"));
            }
            if truthy(get(&dev, "absent")) {
                if get(&dev, "value").is_some() {
                    return die(format!(
                        "component '{cname}': deviation '{scope}' sets both `absent:` and `value:`"
                    ));
                }
                continue;
            }
            match get(&dev, "value") {
                None => return die(format!("component '{cname}': deviation '{scope}' has neither `value:` nor `absent: true`")),
                Some(v) => check_ref(cname, &format!("deviation '{scope}'"), v, true)?,
            }
        }
        if let Some(watch) = get(spec, "render_watch") {
            if !watch.is_null() {
                let list = match watch.as_array() {
                    Some(l) if !l.is_empty() => l,
                    _ => return die(format!("component '{cname}': `render_watch:` must be a non-empty list of on-host file paths")),
                };
                for pth in list {
                    match pth.as_str() {
                        Some(s) if !s.trim().is_empty() => {}
                        _ => return die(format!("component '{cname}': `render_watch:` entries must be non-empty path strings")),
                    }
                }
                let set: BTreeSet<String> = list.iter().map(py_str).collect();
                if set.len() != list.len() {
                    return die(format!(
                        "component '{cname}': `render_watch:` lists a path twice"
                    ));
                }
                if matches!(get(spec, "ledger_component"), Some(Value::Null)) {
                    return die(format!("component '{cname}' declares `render_watch:` but `ledger_component: null` — the render manifest lives under /var/lib/goat/<ledger_component>/, so a component with no ledger home has nowhere to record its renders. Give it a deploying role (ADR 1060 coverage) first."));
                }
            }
        }
        let atype = artifact_type(spec);
        if !ARTIFACT_TYPES.contains(&atype.as_str()) {
            return die(format!("component '{cname}': artifact_type '{atype}' is not one of {} (ADR 1060's dispatch set — the artifact type decides whether undo means rollback, restore, rotate or refuse)", ARTIFACT_TYPES.join(", ")));
        }
        if let Some(why) = crate::source::problem(cname, spec) {
            return die(why);
        }
        if atype == "release" {
            check_release(cname, spec, fleet, &devs)?;
        } else if get(spec, "release").is_some() {
            return die(format!("component '{cname}' declares `release:` but its artifact_type is '{atype}'; only a release component names a release"));
        }
    }
    // `fleet: null` is only resolvable if every listed goatnet deviates. All of
    // them are named in one refusal: a new goatnet lacks several at once.
    let missing = unresolved_null_pins(t);
    if !missing.is_empty() {
        return die(null_pins_refusal(&missing));
    }
    check_member_over(t, &member_of)?;
    check_image_registry(p, t)?;
    Ok(member_of)
}

// --- ADR 1350: a goatnet's own image registry -------------------------------------
// Mirrors goat_consistency.resolve.check_image_registry word for word.

/// What a member host needs to reach a non-loopback image_registry: the
/// docker-engine role's certs.d files (ADR 1350 decision 5).
const REGISTRY_TRUST_VARS: [&str; 3] = [
    "docker_engine_image_registry_ca_src",
    "docker_engine_image_registry_client_cert_src",
    "docker_engine_image_registry_client_key_src",
];

/// A goatnet's image_registry holds digests only, and a non-loopback one needs
/// every member's client-certificate settings.
pub fn check_image_registry(p: &Paths, t: &Table) -> Result<()> {
    let mut all_scope: Option<BTreeMap<String, (Value, String)>> = None;
    for (gn, gspec) in &t.goatnets {
        let registry = image_registry_of(&t.goatnets, gn);
        if registry.is_empty() {
            continue;
        }
        let members = members_of(gspec);
        for (cname, spec) in &t.components {
            if registry_for(spec, gn).is_none() {
                continue;
            }
            for m in &members {
                if let (Some(v), _) = resolve(spec, m, gn) {
                    let v = py_str(&v);
                    if !is_digest(&v) {
                        return die(format!("component '{cname}' resolves to '{v}' for '{m}', a tag: goatnet '{gn}' names `image_registry:`, which is filled by digest only. Pin the deviation by digest (@sha256:...)"));
                    }
                    let upstream = v.get(registry.len() + 1..).unwrap_or("");
                    let first = upstream.split('/').next().unwrap_or("");
                    if first == registry_host(&registry) {
                        return die(format!("component '{cname}' names '{upstream}' for '{m}', already under goatnet '{gn}''s `image_registry: {registry}`: the table names the upstream reference, and the render puts it under the registry"));
                    }
                    if first.contains(':') {
                        return die(format!("component '{cname}' names '{upstream}' for '{m}', an upstream registry with a port: under goatnet '{gn}''s `image_registry:` it would not be a valid image reference"));
                    }
                }
            }
        }
        let rendered = if registry_is_loopback(&registry) {
            ""
        } else {
            registry_host(&registry)
        };
        for m in &members {
            for path in sorted_yml(&p.group_vars().join(m)) {
                if path.file_name().is_some_and(|n| n == GENERATED_BASENAME) {
                    continue;
                }
                let data = read_yaml(&path)?;
                let Some(set) = get(&data, "docker_engine_image_registry") else {
                    continue;
                };
                let set = if set.is_null() {
                    String::new()
                } else {
                    py_str(set)
                };
                if set != rendered {
                    let shown = if rendered.is_empty() {
                        "none".to_string()
                    } else {
                        format!("'{rendered}'")
                    };
                    let file = p.rel(&path);
                    return die(format!("{file} sets docker_engine_image_registry: '{set}', but goatnet '{gn}' names `image_registry: {registry}`, which renders {shown} in {GENERATED_BASENAME}: the hosts would trust one registry and pull from another. Remove the line from {file}"));
                }
            }
        }
        if registry_is_loopback(&registry) {
            continue;
        }
        if all_scope.is_none() {
            all_scope = Some(all_scope_vars(p)?);
        }
        let all = all_scope.as_ref().unwrap();
        for m in &members {
            let scope = scope_vars(p, &p.group_vars().join(m))?;
            let unset: Vec<&str> = REGISTRY_TRUST_VARS
                .iter()
                .copied()
                .filter(|v| {
                    !scope
                        .get(*v)
                        .or_else(|| all.get(*v))
                        .and_then(|(val, _)| val.as_str())
                        .is_some_and(|s| !s.trim().is_empty())
                })
                .collect();
            if !unset.is_empty() {
                return die(format!(
                    "goatnet '{gn}' names `image_registry: {registry}`, and member '{m}' sets no {} in {}/{m}/ or group_vars/all.yml: its hosts could not present a client certificate to the registry (docs/design/goat-image-registry.md section 5)",
                    unset.join(", "),
                    p.rel(&p.group_vars())
                ));
            }
        }
    }
    Ok(())
}

// --- ADR 1256: a member deviation names the goatnet value it overrides ----------
// `over:` must equal what the member's goatnet resolves the component to without
// the member deviation: a ref, `absent`, or `none` (`fleet: null`, no goatnet
// deviation). Mirrors goat_consistency.resolve.check_member_over word for word
// (ops/goatbuilder/parity-pins-member-over.sh holds the two equal).

const OVER_ABSENT: &str = "absent";
const OVER_NONE: &str = "none";

/// What `goatnet` resolves a component to with no member deviation, as the `over:` token.
pub fn goatnet_resolution(spec: &Value, goatnet: &str) -> String {
    if let Some(dev) = deviations(spec).get(goatnet) {
        let dev = if dev.is_object() {
            dev.clone()
        } else {
            Value::Object(Map::new())
        };
        if truthy(get(&dev, "absent")) {
            return OVER_ABSENT.into();
        }
        return py_str(get(&dev, "value").unwrap_or(&Value::Null));
    }
    match get(spec, "fleet") {
        None | Some(Value::Null) => OVER_NONE.into(),
        Some(f) => py_str(f),
    }
}

/// The line an operator pastes under the member deviation.
pub fn over_line(token: &str) -> String {
    if token == OVER_ABSENT || token == OVER_NONE {
        format!("over: {token}")
    } else {
        format!("over: \"{token}\"")
    }
}

fn refuse<T>(code: &str, msg: String) -> Result<T> {
    Err(anyhow::Error::from(goat_errors::coded(code, msg)))
}

/// GB-358: a member `value:` deviation must carry `over:`, and only it may.
/// GB-357: `over:` must name what the member's goatnet resolves to now.
pub fn check_member_over(t: &Table, member_of: &[(String, String)]) -> Result<()> {
    for (cname, spec) in &t.components {
        for (scope, dev) in &deviations(spec) {
            let dev = if dev.is_object() {
                dev.clone()
            } else {
                Value::Object(Map::new())
            };
            let over = get(&dev, "over");
            if t.goatnets.contains_key(scope) {
                if over.is_some() {
                    return refuse("GB-358", format!("GB-358 pins: component '{cname}': `over:` is on the goatnet deviation '{scope}'. Only a member deviation names what it overrides; a goatnet deviation overrides fleet. Delete the `over:` line."));
                }
                continue;
            }
            if truthy(get(&dev, "absent")) {
                if over.is_some() {
                    return refuse("GB-358", format!("GB-358 pins: component '{cname}': member deviation '{scope}' is `absent: true` and also carries `over:`. A member that does not run the component shadows nothing. Delete the `over:` line."));
                }
                continue;
            }
            let goatnet = match member_of.iter().find(|(m, _)| m == scope) {
                Some((_, g)) => g.clone(),
                None => continue,
            };
            let now = goatnet_resolution(spec, &goatnet);
            let value = py_str(get(&dev, "value").unwrap_or(&Value::Null));
            let line = over_line(&now);
            match over {
                None => {
                    return refuse("GB-358", format!("GB-358 pins: component '{cname}': member deviation '{scope}' pins {value} but does not name what it overrides. Goatnet '{goatnet}' resolves '{cname}' to {now} without it. To keep {value} on {scope} deliberately, add under deviations.{scope}:  {line}  Or delete the deviation, and {scope} takes {now}."));
                }
                Some(o) if py_str(o) != now => {
                    let was = py_str(o);
                    return refuse("GB-357", format!("GB-357 pins: component '{cname}': member deviation '{scope}' was written over {was}, but goatnet '{goatnet}' now resolves '{cname}' to {now}, so {scope} would silently keep {value}. Delete the deviation, and {scope} takes {now}. Or, to keep {value} on {scope} deliberately, set under deviations.{scope}:  {line}"));
                }
                Some(_) => {}
            }
        }
    }
    Ok(())
}

/// Member value deviations that pin what their goatnet already resolves to: a
/// warning, not a refusal.
pub fn redundant_member_deviations(t: &Table, member_of: &[(String, String)]) -> Vec<String> {
    let mut out = Vec::new();
    let mut comps: Vec<(&String, &Value)> = t.components.iter().collect();
    comps.sort_by(|a, b| a.0.cmp(b.0));
    for (cname, spec) in comps {
        let devs = deviations(spec);
        let mut scopes: Vec<(&String, &Value)> = devs.iter().collect();
        scopes.sort_by(|a, b| a.0.cmp(b.0));
        for (scope, dev) in scopes {
            let dev = if dev.is_object() {
                dev.clone()
            } else {
                Value::Object(Map::new())
            };
            if t.goatnets.contains_key(scope) || truthy(get(&dev, "absent")) {
                continue;
            }
            let goatnet = match member_of.iter().find(|(m, _)| m == scope) {
                Some((_, g)) => g.clone(),
                None => continue,
            };
            let now = goatnet_resolution(spec, &goatnet);
            if py_str(get(&dev, "value").unwrap_or(&Value::Null)) == now {
                out.push(format!("WARN pins: component '{cname}': member deviation '{scope}' pins {now}, which goatnet '{goatnet}' already resolves to. It changes nothing today and would hold {scope} back from the goatnet's next value. Delete it."));
            }
        }
    }
    out
}

pub(super) fn deviations(spec: &Value) -> Map<String, Value> {
    match get(spec, "deviations") {
        Some(Value::Object(o)) => o.clone(),
        _ => Map::new(),
    }
}

/// `one_host_var:` names the group variable that names the one host of each
/// member group the component runs on (push::placement); resolve.py
/// check_one_host, same words.
pub fn check_one_host(cname: &str, spec: &Value) -> Result<()> {
    let Some(v) = get(spec, "one_host_var") else {
        return Ok(());
    };
    if !v.as_str().is_some_and(|v| {
        regex::Regex::new(r"^[a-z_][a-z0-9_]*$")
            .unwrap()
            .is_match(v)
    }) {
        return die(format!("component '{cname}': `one_host_var:` is the name of a group variable that names one host, such as example_host"));
    }
    if truthy(get(spec, "single_homed_role")) {
        return die(format!("component '{cname}' declares both `one_host_var:` and `single_homed_role:`; a component runs on one host of each group by one of them"));
    }
    Ok(())
}

/// `replicated_standby:` is true or false (GB-373): a string such as "yes" would
/// leave every streaming standby counted not converged, or read as on where it is not.
pub fn check_replicated_standby(cname: &str, spec: &Value) -> Result<()> {
    match get(spec, "replicated_standby") {
        None | Some(Value::Bool(_)) => Ok(()),
        Some(_) => die(format!("component '{cname}': `replicated_standby:` is true or false: true when its primary carries it to a streaming standby by physical replication, so the standby writes no ledger row of its own")),
    }
}

/// The variable whose pinned image must say whether it reads audit storage over
/// verified HTTPS only (`storage_tls:`, issue #1555).
pub const STORAGE_TLS_VAR: &str = "portal_image";

/// The reason line a tool adds when it copies the row's `storage_tls:` into a
/// deviation it writes (rc.sh and the promote templates say the same).
pub const STORAGE_TLS_COPIED: &str =
    "storage_tls copied from the fleet row: check the image label.";

/// `storage_tls:` says whether the pinned image reads its audit storage over
/// verified HTTPS only: `required` or `none`, from the image's
/// io.goat.zenoh-portal.storage-tls label. The portal row must declare it, so a
/// person moving that pin has to look; standup's phase-1 inputs gate reads it.
/// resolve.py check_storage_tls, same words.
/// A deviation may declare its own `storage_tls:` beside its value (it pins a
/// different image); one that does not inherits the row's. The tools that write a
/// deviation copy the row's value with a reason that says to check the label.
pub fn check_storage_tls(cname: &str, spec: &Value) -> Result<()> {
    let ok =
        |v: Option<&Value>| matches!(v, Some(Value::String(s)) if s == "required" || s == "none");
    let bad = || {
        die(format!("component '{cname}': `storage_tls:` is required or none, from the pinned image's io.goat.zenoh-portal.storage-tls label"))
    };
    let needed = get(spec, "var").and_then(|v| v.as_str()) == Some(STORAGE_TLS_VAR);
    match get(spec, "storage_tls") {
        Some(_) if !ok(get(spec, "storage_tls")) => return bad(),
        None if needed => {
            return die(format!(
                "component '{cname}' pins {STORAGE_TLS_VAR} and declares no `storage_tls:`; set it to required or none, from the pinned image's io.goat.zenoh-portal.storage-tls label, in ops/pins/fleet-pins.yaml"
            ))
        }
        None => return Ok(()),
        Some(_) => {}
    }
    for (_scope, dev) in deviations(spec) {
        if let Some(v) = get(&dev, "storage_tls") {
            if !ok(Some(v)) {
                return bad();
            }
        }
    }
    Ok(())
}

/// The variable whose pinned image must say whether it is the metadata-only
/// (V2) audit writer (`cutover:`).
pub const CUTOVER_VAR: &str = "audit_subscriber_image";

/// `cutover:` says whether the pinned audit-subscriber image is the
/// metadata-only writer: `v2` or `none`, from the image's
/// io.goat.audit-subscriber.cutover label. The row must declare it, so a person
/// moving that pin has to look; the config preflight compares it with the
/// site's audit_subscriber_v2_enabled before the node changes (GB-612).
/// resolve.py check_cutover, same words. A deviation may declare its own
/// `cutover:` beside its value (it pins a different image); one that does not
/// inherits the row's.
pub fn check_cutover(cname: &str, spec: &Value) -> Result<()> {
    let ok = |v: Option<&Value>| matches!(v, Some(Value::String(s)) if s == "v2" || s == "none");
    let bad = || {
        die(format!("component '{cname}': `cutover:` is v2 or none, from the pinned image's io.goat.audit-subscriber.cutover label"))
    };
    let needed = get(spec, "var").and_then(|v| v.as_str()) == Some(CUTOVER_VAR);
    match get(spec, "cutover") {
        Some(_) if !ok(get(spec, "cutover")) => return bad(),
        None if needed => {
            return die(format!(
                "component '{cname}' pins {CUTOVER_VAR} and declares no `cutover:`; set it to v2 or none, from the pinned image's io.goat.audit-subscriber.cutover label, in ops/pins/fleet-pins.yaml"
            ))
        }
        None => return Ok(()),
        Some(_) => {}
    }
    for (_scope, dev) in deviations(spec) {
        if let Some(v) = get(&dev, "cutover") {
            if !ok(Some(v)) {
                return bad();
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;

    #[test]
    fn one_refusal_names_every_null_component_a_goatnet_lacks_and_points_at_the_example() {
        let comps = json!({
            "a-one": {"var": "a_one_image", "fleet": null},
            "b-two": {"var": "b_two_image", "fleet": null},
            "c-three": {"var": "c_three_image", "fleet": null, "deviations": {"meadow": {"absent": true, "reason": "r"}}},
        });
        let goatnets = json!({"meadow": {"members": ["meadow_hosts"]}});
        let t = Table {
            goatnets: goatnets.as_object().unwrap().clone(),
            components: comps.as_object().unwrap().clone(),
            lite: BTreeSet::new(),
            placement: Placement::default(),
        };
        let missing = unresolved_null_pins(&t);
        let want: Vec<(String, String, String)> = ["a-one", "b-two"]
            .iter()
            .map(|c| (c.to_string(), "meadow_hosts".into(), "meadow".into()))
            .collect();
        assert_eq!(missing, want);
        let msg = null_pins_refusal(&missing);
        for needle in [
            "a-one",
            "b-two",
            "      meadow:\n        absent: true",
            EXAMPLE_ABSENT,
        ] {
            assert!(msg.contains(needle), "{needle} missing from {msg}");
        }
    }

    #[test]
    fn a_redundant_member_deviation_is_one_warning() {
        let (t, m) = over_table(
            serde_json::json!({"zagros_b_hosts": {"value": OLD, "over": OLD, "reason": "r"}}),
            Value::String(OLD.into()),
        );
        assert!(check_member_over(&t, &m).is_ok());
        let w = redundant_member_deviations(&t, &m);
        assert!(
            w.len() == 1 && w[0].starts_with("WARN pins") && w[0].contains("zagros_b_hosts"),
            "{w:?}"
        );
    }

    #[test]
    fn the_audit_subscriber_row_says_whether_its_image_is_the_v2_writer() {
        let c = |v: Value| {
            check_cutover("audit-subscriber", &v)
                .err()
                .map(coded_text)
                .unwrap_or_default()
        };
        assert_eq!(
            c(json!({"var": "audit_subscriber_image", "cutover": "v2"})),
            ""
        );
        assert_eq!(
            c(json!({"var": "audit_subscriber_image", "cutover": "none"})),
            ""
        );
        assert_eq!(
            c(json!({"var": "other_image"})),
            "",
            "only the audit subscriber's row must say"
        );
        assert!(c(json!({"var": "audit_subscriber_image"})).contains("component 'audit-subscriber' pins audit_subscriber_image and declares no `cutover:`; set it to v2 or none"));
        for bad in [json!("V2"), json!(true), json!("yes")] {
            assert!(c(json!({"var": "audit_subscriber_image", "cutover": bad}))
                .contains("`cutover:` is v2 or none"));
        }
        let row = |dev: Value| json!({"var": "audit_subscriber_image", "cutover": "none", "deviations": {"net1": dev}});
        assert_eq!(
            c(row(
                json!({"value": "x@sha256:2", "reason": "r", "cutover": "v2"})
            )),
            ""
        );
        assert_eq!(
            c(row(json!({"value": "x@sha256:1", "reason": "r"}))),
            "",
            "a deviation without one inherits the row's"
        );
        assert!(c(row(
            json!({"value": "x@sha256:2", "reason": "r", "cutover": "on"})
        ))
        .contains("`cutover:` is v2 or none"));
    }

    #[test]
    fn the_portal_row_says_whether_its_image_needs_storage_tls() {
        let c = |v: Value| {
            check_storage_tls("portal", &v)
                .err()
                .map(coded_text)
                .unwrap_or_default()
        };
        assert_eq!(
            c(json!({"var": "portal_image", "storage_tls": "required"})),
            ""
        );
        assert_eq!(c(json!({"var": "portal_image", "storage_tls": "none"})), "");
        assert_eq!(c(json!({"var": "other_image"})), "");
        assert!(c(json!({"var": "portal_image"})).contains("component 'portal' pins portal_image and declares no `storage_tls:`; set it to required or none"));
        for bad in [json!("yes"), json!(true), json!("")] {
            assert!(c(json!({"var": "portal_image", "storage_tls": bad}))
                .contains("component 'portal': `storage_tls:` is required or none"));
        }
        // A deviation that sets a value pins a different image and says so too.
        let row = |dev: Value| json!({"var": "portal_image", "storage_tls": "none", "deviations": {"net1": dev}});
        assert_eq!(
            c(row(
                json!({"value": "x@sha256:1", "reason": "r", "storage_tls": "required"})
            )),
            ""
        );
        assert_eq!(c(row(json!({"absent": true, "reason": "r"}))), "");
        // A deviation that says nothing inherits the row's.
        assert_eq!(c(row(json!({"value": "x@sha256:1", "reason": "r"}))), "");
        assert!(c(row(
            json!({"value": "x@sha256:1", "reason": "r", "storage_tls": "on"})
        ))
        .contains("`storage_tls:` is required or none"));
    }

    #[test]
    fn replicated_standby_is_true_or_false() {
        let c = |v: Value| {
            check_replicated_standby("hub-authority", &v)
                .err()
                .map(coded_text)
                .unwrap_or_default()
        };
        assert_eq!(c(json!({})), "");
        assert_eq!(c(json!({"replicated_standby": true})), "");
        assert_eq!(c(json!({"replicated_standby": false})), "");
        for bad in [
            json!({"replicated_standby": "yes"}),
            json!({"replicated_standby": 1}),
        ] {
            assert!(c(bad)
                .contains("component 'hub-authority': `replicated_standby:` is true or false"));
        }
    }

    #[test]
    fn one_host_var_is_a_variable_name_and_not_beside_a_single_homed_role() {
        let c = |v: Value| {
            check_one_host("map", &v)
                .err()
                .map(coded_text)
                .unwrap_or_default()
        };
        assert_eq!(c(json!({"one_host_var": "map_host"})), "");
        assert_eq!(c(json!({})), "");
        for bad in [
            json!({"one_host_var": "Map-Host"}),
            json!({"one_host_var": 3}),
            json!({"one_host_var": ""}),
        ] {
            assert!(c(bad).contains("component 'map': `one_host_var:` is the name of a group variable that names one host, such as example_host"));
        }
        assert!(c(json!({"one_host_var": "map_host", "single_homed_role": "A"})).contains("component 'map' declares both `one_host_var:` and `single_homed_role:`; a component runs on one host of each group by one of them"));
    }

    /// The signer names the workflow, and its repository is the pin's: a pin
    /// of another repository is refused even when the signer is unchanged.
    #[test]
    fn a_release_pin_s_repository_must_be_its_signer_s_repository() {
        let mut other = release_comp();
        other["fleet"] = json!(REL.replace("example-org/example-tool@", "other-org/example-tool@"));
        let msg = release_refusal(other).unwrap_or_default();
        assert!(msg.starts_with("GB-365") && msg.contains("the pin's repository 'other-org/example-tool' is not the repository of `release.signer:` ('example-org/example-tool')"), "{msg}");
        let mut fork = release_comp();
        fork["fleet"] = json!(REL.replace("/example-tool@", "/example-tool-fork@"));
        assert!(release_refusal(fork)
            .unwrap_or_default()
            .contains("a release pin's repository must be its signer's repository"));
        let mut devs = Map::new();
        devs.insert(
            "zagros".into(),
            json!({"value": REL.replace("example-org/", "other-org/"), "reason": "r"}),
        );
        let c = release_comp();
        let msg = check_release("tool", &c, &c["fleet"], &devs)
            .err()
            .map(coded_text)
            .unwrap_or_default();
        assert!(
            msg.contains("deviation 'zagros'") && msg.contains("must be its signer's repository"),
            "{msg}"
        );
        let mut case = release_comp();
        case["fleet"] =
            json!(REL.replace("example-org/example-tool@", "Example-Org/Example-Tool@"));
        assert_eq!(
            release_refusal(case),
            None,
            "GitHub's names are not case-sensitive"
        );
    }

    #[test]
    fn a_release_deviation_carries_a_release_pin_too() {
        let mut devs = Map::new();
        devs.insert(
            "zagros".into(),
            json!({"value": "example-org/example-tool@v1.3.0-rc.1", "reason": "r"}),
        );
        let c = release_comp();
        let msg = check_release("tool", &c, &c["fleet"], &devs)
            .err()
            .map(coded_text)
            .unwrap_or_default();
        assert!(
            msg.starts_with("GB-365")
                && msg.contains("deviation 'zagros'")
                && msg.contains("is not a release pin"),
            "{msg}"
        );
        devs.insert(
            "zagros".into(),
            json!({"value": REL.replace("v1.2.0", "v1.3.0"), "reason": "r"}),
        );
        assert!(check_release("tool", &c, &c["fleet"], &devs).is_ok());
        devs.insert("zagros".into(), json!({"absent": true, "reason": "r"}));
        assert!(check_release("tool", &c, &c["fleet"], &devs).is_ok());
    }
}
