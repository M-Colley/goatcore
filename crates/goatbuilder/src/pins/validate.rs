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
        let shown = if rendered.is_empty() {
            "none".to_string()
        } else {
            format!("'{rendered}'")
        };
        for m in &members {
            for (place, setting) in registry_settings(p, m, &members)? {
                let value = match setting {
                    RegistrySetting::Vaulted => {
                        return die(format!("{place} sets docker_engine_image_registry to a vault-encrypted value: goatnet '{gn}' names `image_registry: {registry}`, which renders {shown} in {GENERATED_BASENAME}, and a vaulted value cannot be compared with it. Remove the line from {place}, or write the value in plain text"));
                    }
                    RegistrySetting::Value(v) => v,
                };
                let Value::String(set) = value else {
                    // The setting's type, never its content: a collection may hold a vaulted value.
                    let kind = match value {
                        Value::Null => "null",
                        Value::Bool(_) => "a boolean",
                        Value::Number(_) => "a number",
                        Value::Array(_) => "a list",
                        _ => "a mapping",
                    };
                    return die(format!("{place} sets docker_engine_image_registry to {kind}, which is not text: the docker-engine role reads the registry as <host>:<port>, or empty for none. Remove the line from {place}"));
                };
                if set != rendered {
                    return die(format!("{place} sets docker_engine_image_registry: '{set}', but goatnet '{gn}' names `image_registry: {registry}`, which renders {shown} in {GENERATED_BASENAME}: the hosts would trust one registry and pull from another. Remove the line from {place}"));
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

/// The host_vars directory beside the plays, relative to ops/ansible; each INI
/// inventory has its own beside it.
const HOST_VARS_DIR: &str = "host_vars";

/// A value of docker_engine_image_registry as a vars file or inventory line gives it.
#[derive(Debug, PartialEq)]
pub enum RegistrySetting {
    /// An inline `!vault` value: present, and not readable here.
    Vaulted,
    Value(Value),
}

/// The host names an INI host pattern stands for, as Ansible's
/// expand_hostname_range expands it: `[beg:end]` or `[beg:end:step]`, numbers
/// (a leading zero fixes the width) or letters, every range in the name. A
/// pattern Ansible would refuse is taken as one name (as resolve.py's
/// expand_host_range).
pub fn expand_host_range(pattern: &str) -> Vec<String> {
    const LETTERS: &str = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";
    let literal = || vec![pattern.to_string()];
    let Some(open) = pattern.find('[') else {
        return literal();
    };
    let head = &pattern[..open];
    let rest = &pattern[open + 1..];
    let Some(close) = rest.find(']') else {
        return literal();
    };
    let (nrange, tail) = (&rest[..close], &rest[close + 1..]);
    if tail.contains('[') && !tail.contains(']') {
        return literal();
    }
    let bounds: Vec<&str> = nrange.split(':').collect();
    if !(bounds.len() == 2 || bounds.len() == 3) || bounds[1].is_empty() {
        return literal();
    }
    let beg = if bounds[0].is_empty() { "0" } else { bounds[0] };
    let end = bounds[1];
    let step: i64 = if bounds.len() == 3 {
        match bounds[2].parse() {
            Ok(n) => n,
            Err(_) => return literal(),
        }
    } else {
        1
    };
    let width = if beg.starts_with('0') && beg.len() > 1 {
        beg.len()
    } else {
        0
    };
    if width > 0 && end.len() != width {
        return literal();
    }
    if step == 0 {
        return literal();
    }
    let seq: Vec<String> = match (LETTERS.find(beg), LETTERS.find(end)) {
        (Some(i), Some(j)) => {
            if i > j {
                return literal();
            }
            if step < 0 {
                Vec::new()
            } else {
                LETTERS[i..=j]
                    .chars()
                    .step_by(step as usize)
                    .map(String::from)
                    .collect()
            }
        }
        _ => {
            let (Ok(b), Ok(e)) = (beg.parse::<i64>(), end.parse::<i64>()) else {
                return literal();
            };
            let mut out = Vec::new();
            let mut x = b;
            while (step > 0 && x < e + 1) || (step < 0 && x > e + 1) {
                let digits = x.unsigned_abs().to_string();
                let sign = if x < 0 { "-" } else { "" };
                let pad = width.saturating_sub(sign.len() + digits.len());
                out.push(format!("{sign}{}{digits}", "0".repeat(pad)));
                x += step;
            }
            out
        }
    };
    seq.iter()
        .flat_map(|x| expand_host_range(&format!("{head}{x}{tail}")))
        .collect()
}

/// A line split as Python's `shlex.split(line, comments=True)` splits it, as
/// Ansible's ini plugin reads a host line. None for an unclosed quote or a
/// trailing backslash.
fn shlex_split(line: &str) -> Option<Vec<String>> {
    let mut out = Vec::new();
    let mut tok = String::new();
    let mut in_tok = false;
    let mut chars = line.chars();
    while let Some(c) = chars.next() {
        match c {
            ' ' | '\t' | '\r' | '\n' => {
                if in_tok {
                    out.push(std::mem::take(&mut tok));
                    in_tok = false;
                }
            }
            '#' => break,
            '\'' => {
                in_tok = true;
                loop {
                    match chars.next()? {
                        '\'' => break,
                        x => tok.push(x),
                    }
                }
            }
            '"' => {
                in_tok = true;
                loop {
                    match chars.next()? {
                        '"' => break,
                        '\\' => match chars.next()? {
                            x @ ('"' | '\\') => tok.push(x),
                            x => {
                                tok.push('\\');
                                tok.push(x);
                            }
                        },
                        x => tok.push(x),
                    }
                }
            }
            '\\' => {
                in_tok = true;
                tok.push(chars.next()?);
            }
            x => {
                in_tok = true;
                tok.push(x);
            }
        }
    }
    if in_tok {
        out.push(tok);
    }
    Some(out)
}

/// An inline INI host variable as Ansible reads it: a Python literal when it
/// is one (True, False, None, a number, a quoted string), else the text (as
/// resolve.py's ini_value).
pub fn ini_value(v: &str) -> Value {
    match v {
        "True" => return Value::Bool(true),
        "False" => return Value::Bool(false),
        "None" => return Value::Null,
        _ => {}
    }
    let int = regex::Regex::new(r"\A[-+]?(0+|[1-9][0-9]*)\z").unwrap();
    if int.is_match(v) {
        if let Ok(i) = v.parse::<i64>() {
            return Value::from(i);
        }
    }
    let float = regex::Regex::new(
        r"\A[-+]?(([0-9]+\.[0-9]*|\.[0-9]+)([eE][-+]?[0-9]+)?|[0-9]+[eE][-+]?[0-9]+)\z",
    )
    .unwrap();
    if float.is_match(v) {
        if let Ok(f) = v.parse::<f64>() {
            return Value::from(f);
        }
    }
    let b = v.as_bytes();
    if b.len() >= 2 && b[0] == b[b.len() - 1] && (b[0] == b'"' || b[0] == b'\'') {
        return Value::String(v[1..v.len() - 1].to_string());
    }
    Value::String(v.to_string())
}

/// The INI inventories under ops/ansible/inventory/, read as Ansible's ini
/// plugin reads them (as resolve.py's read_inventories).
#[derive(Default)]
pub struct Inventories {
    /// group -> its hosts, in file order.
    pub hosts: BTreeMap<String, Vec<String>>,
    /// group -> its :children groups, in file order.
    pub children: BTreeMap<String, Vec<String>>,
    /// host -> its inline variables, one map per line naming it.
    pub inline: BTreeMap<String, Vec<BTreeMap<String, Value>>>,
    /// host -> the directories of the inventory files naming it, relative to ops/ansible.
    pub dirs: BTreeMap<String, Vec<String>>,
}

pub fn read_inventories(p: &Paths) -> Inventories {
    fn ini_files(d: &Path, out: &mut Vec<String>) {
        let Ok(rd) = std::fs::read_dir(d) else {
            return;
        };
        for e in rd.flatten() {
            let path = e.path();
            if e.file_name().to_string_lossy().starts_with('.') {
                continue;
            }
            if path.is_dir() {
                ini_files(&path, out);
            } else if path.extension().is_some_and(|x| x == "ini") {
                out.push(path.to_string_lossy().into_owned());
            }
        }
    }
    let ansible = p.repo.join("ops/ansible");
    let mut files = Vec::new();
    ini_files(&ansible.join("inventory"), &mut files);
    files.sort();
    let section = regex::Regex::new(r"\A\[([^:\]\s]+)(?::(\w+))?\]\s*(?:#.*)?\z").unwrap();
    let group_name = regex::Regex::new(r"\A([^:\]\s]+)\s*(?:#.*)?\z").unwrap();
    let port = regex::Regex::new(r"\A(.+):([0-9]+)\z").unwrap();
    let brackets = regex::Regex::new(r"\[[^\]]*\]").unwrap();
    let mut inv = Inventories::default();
    for f in files {
        let Ok(bytes) = std::fs::read(&f) else {
            continue;
        };
        let dir = Path::new(&f)
            .parent()
            .and_then(|d| d.strip_prefix(&ansible).ok())
            .map(|d| d.to_string_lossy().into_owned())
            .unwrap_or_default();
        let text = String::from_utf8_lossy(&bytes);
        let (mut group, mut state) = ("ungrouped".to_string(), "hosts".to_string());
        for line in text.lines() {
            let t = line.trim();
            if t.is_empty() || t.starts_with('#') || t.starts_with(';') {
                continue;
            }
            if let Some(c) = section.captures(t) {
                group = c[1].to_string();
                state = c.get(2).map_or("hosts", |m| m.as_str()).to_string();
                continue;
            }
            if state == "children" {
                if let Some(c) = group_name.captures(t) {
                    inv.children
                        .entry(group.clone())
                        .or_default()
                        .push(c[1].to_string());
                }
                continue;
            }
            if state != "hosts" {
                continue;
            }
            let Some(tokens) = shlex_split(t) else {
                continue;
            };
            let Some(first) = tokens.first() else {
                continue;
            };
            let mut pattern = first.as_str();
            if let Some(c) = port.captures(first) {
                if !brackets.replace_all(&c[1], "").contains(':') {
                    pattern = c.get(1).unwrap().as_str();
                }
            }
            let vars: BTreeMap<String, Value> = tokens[1..]
                .iter()
                .filter_map(|tok| tok.split_once('='))
                .map(|(k, v)| (k.to_string(), ini_value(v)))
                .collect();
            for host in expand_host_range(pattern) {
                inv.hosts
                    .entry(group.clone())
                    .or_default()
                    .push(host.clone());
                inv.inline
                    .entry(host.clone())
                    .or_default()
                    .push(vars.clone());
                let dirs = inv.dirs.entry(host).or_default();
                if !dirs.contains(&dir) {
                    dirs.push(dir.clone());
                }
            }
        }
    }
    inv
}

/// (where, value) for each setting of docker_engine_image_registry in these
/// places, where the member's hosts are those the INI inventories place in the
/// member or its :children groups, at any depth: the plain-text vars files of group_vars/<group>/ for the member, its
/// :children groups, and every group holding one of those hosts together with
/// that group's ancestors, except the member's own ancestors and the pins.yml
/// of each member of the same goatnet; then for each host every inventory line
/// naming it, and its plain-text vars files in host_vars/ beside the plays and
/// beside each inventory file naming it (as resolve.py's registry_settings).
pub fn registry_settings(
    p: &Paths,
    member: &str,
    goatnet_members: &[String],
) -> Result<Vec<(String, RegistrySetting)>> {
    let inv = read_inventories(p);
    let mut parents: BTreeMap<String, Vec<String>> = BTreeMap::new();
    for (g, kids) in &inv.children {
        for k in kids {
            parents.entry(k.clone()).or_default().push(g.clone());
        }
    }
    let walk = |start: &str, edges: &BTreeMap<String, Vec<String>>| -> Vec<String> {
        let mut out: Vec<String> = Vec::new();
        let mut todo: std::collections::VecDeque<String> =
            edges.get(start).cloned().unwrap_or_default().into();
        while let Some(g) = todo.pop_front() {
            if !out.contains(&g) && g != start {
                todo.extend(edges.get(&g).cloned().unwrap_or_default());
                out.push(g);
            }
        }
        out
    };
    let below = walk(member, &inv.children);
    let mut member_hosts: Vec<String> = Vec::new();
    for g in std::iter::once(member.to_string()).chain(below.iter().cloned()) {
        for h in inv.hosts.get(&g).into_iter().flatten() {
            if !member_hosts.contains(h) {
                member_hosts.push(h.clone());
            }
        }
    }
    let mut groups: BTreeSet<String> = below.iter().cloned().collect();
    for h in &member_hosts {
        for (g, hs) in &inv.hosts {
            if hs.contains(h) {
                groups.insert(g.clone());
                groups.extend(walk(g, &parents));
            }
        }
    }
    for g in walk(member, &parents) {
        groups.remove(&g);
    }
    groups.remove("all");
    groups.remove(member);
    let paths = |dir: &str, name: &str| {
        crate::ansible_yaml::vars_paths(&p.repo, dir, name)
            .map_err(|e| anyhow::Error::from(goat_errors::coded("GB-254", e)))
    };
    let mut out = Vec::new();
    for g in std::iter::once(member.to_string()).chain(groups) {
        let generated = p.group_vars().join(&g).join(GENERATED_BASENAME);
        for path in paths("group_vars", &g)? {
            if goatnet_members.contains(&g) && path == generated {
                continue;
            }
            out.extend(registry_value(p, &path)?);
        }
    }
    for h in &member_hosts {
        for vars in inv.inline.get(h).into_iter().flatten() {
            if let Some(v) = vars.get("docker_engine_image_registry") {
                out.push((
                    format!("the inventory line of host '{h}'"),
                    RegistrySetting::Value(v.clone()),
                ));
            }
        }
        let mut dirs: Vec<String> = inv
            .dirs
            .get(h)
            .into_iter()
            .flatten()
            .map(|d| {
                if d.is_empty() {
                    HOST_VARS_DIR.to_string()
                } else {
                    format!("{d}/{HOST_VARS_DIR}")
                }
            })
            .collect();
        dirs.sort();
        for dir in std::iter::once(HOST_VARS_DIR.to_string()).chain(dirs) {
            for path in paths(&dir, h)? {
                out.extend(registry_value(p, &path)?);
            }
        }
    }
    Ok(out)
}

/// A YAML value with every merge key (`<<`) applied as PyYAML applies it,
/// from the inside out: each nested value first, the value of `<<` included,
/// then the mapping's own `<<`. A key written in the mapping wins over a merged
/// one, and of a list of mappings the earlier one wins. A `<<` whose value is
/// not a mapping or a list of mappings is an error.
fn resolve_merges(v: serde_yaml::Value) -> std::result::Result<serde_yaml::Value, String> {
    use serde_yaml::Value as Y;
    match v {
        Y::Mapping(m) => {
            let mut sources: Vec<serde_yaml::Mapping> = Vec::new();
            let mut own = serde_yaml::Mapping::new();
            for (k, val) in m {
                let val = resolve_merges(val)?;
                if k.as_str() == Some("<<") {
                    match val {
                        Y::Mapping(sub) => sources.push(sub),
                        Y::Sequence(seq) => {
                            for item in seq {
                                match item {
                                    Y::Mapping(sub) => sources.push(sub),
                                    _ => {
                                        return Err(
                                            "a merge key (<<) lists a value that is not a mapping"
                                                .into(),
                                        )
                                    }
                                }
                            }
                        }
                        _ => {
                            return Err(
                                "a merge key (<<) is not a mapping or a list of mappings".into()
                            )
                        }
                    }
                } else {
                    own.insert(k, val);
                }
            }
            let mut out = serde_yaml::Mapping::new();
            for sub in sources.into_iter().rev() {
                for (k, val) in sub {
                    out.insert(k, val);
                }
            }
            for (k, val) in own {
                out.insert(k, val);
            }
            Ok(Y::Mapping(out))
        }
        Y::Sequence(seq) => Ok(Y::Sequence(
            seq.into_iter()
                .map(resolve_merges)
                .collect::<std::result::Result<_, _>>()?,
        )),
        Y::Tagged(t) => {
            let t = *t;
            Ok(Y::Tagged(Box::new(serde_yaml::value::TaggedValue {
                tag: t.tag,
                value: resolve_merges(t.value)?,
            })))
        }
        other => Ok(other),
    }
}

/// docker_engine_image_registry in one vars file, read as Ansible reads it:
/// merge keys (`<<: *anchor`) are applied as [`resolve_merges`] applies them, a
/// repeated key keeps its last value, `!vault` is Vaulted and any other tag
/// (`!unsafe` included) is the value under it, a scalar read as a plain one
/// whatever its quoting ([`goatbuilder::pins_table::ansible_tagged`]). A file
/// that is not a mapping (a whole-file vault) sets nothing.
fn registry_value(p: &Paths, path: &Path) -> Result<Option<(String, RegistrySetting)>> {
    let text = std::fs::read_to_string(path).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-254",
            format!("{}: {e}", path.display()),
        ))
    })?;
    let coded = |e: serde_yaml::Error| {
        anyhow::Error::from(goat_errors::coded(
            "GB-329",
            format!("{}: {e}", path.display()),
        ))
    };
    let doc = crate::ansible_yaml::parse(&text).map_err(coded)?;
    let doc = resolve_merges(doc).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-329",
            format!("{}: {e}", path.display()),
        ))
    })?;
    let Some(v) = doc
        .as_mapping()
        .and_then(|m| m.get(serde_yaml::Value::from("docker_engine_image_registry")))
    else {
        return Ok(None);
    };
    let setting = match v {
        serde_yaml::Value::Tagged(t) if t.tag == serde_yaml::value::Tag::new("vault") => {
            RegistrySetting::Vaulted
        }
        serde_yaml::Value::Tagged(t) => {
            RegistrySetting::Value(goatbuilder::pins_table::yaml_to_json(&t.value))
        }
        other => RegistrySetting::Value(goatbuilder::pins_table::yaml_to_json(other)),
    };
    Ok(Some((p.rel(path), setting)))
}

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

#[cfg(test)]
mod registry_settings_tests {
    use super::*;

    fn tree(files: &[(&str, &str)]) -> (tempfile::TempDir, Paths) {
        let d = tempfile::tempdir().unwrap();
        for (path, text) in files {
            let full = d.path().join("ops/ansible").join(path);
            std::fs::create_dir_all(full.parent().unwrap()).unwrap();
            std::fs::write(full, text).unwrap();
        }
        let p = Paths {
            repo: d.path().to_path_buf(),
        };
        (d, p)
    }

    fn settings(p: &Paths, member: &str) -> Vec<(String, Value)> {
        registry_settings(p, member, &["m".to_string()])
            .unwrap()
            .into_iter()
            .map(|(w, v)| {
                let v = match v {
                    RegistrySetting::Value(v) => v,
                    RegistrySetting::Vaulted => Value::String("!vault".into()),
                };
                (w.rsplit('/').next().unwrap().to_string(), v)
            })
            .collect()
    }

    #[test]
    fn the_member_settings_read_every_vars_file_ansible_loads_after_pins() {
        let (_d, p) = tree(&[
            ("group_vars/m/pins.yml", "docker_engine_image_registry: rendered\n"),
            ("group_vars/m/site.yml", "docker_engine_image_registry: a\n"),
            ("group_vars/m/zz.yaml", "docker_engine_image_registry: b\n"),
            ("group_vars/m/nested/later", "docker_engine_image_registry: c\n"),
            ("group_vars/m/notes.txt", "docker_engine_image_registry: never\n"),
            ("inventory/site.ini", "[m:children]\nm_core\n[m_core]\nh1 x=1 docker_engine_image_registry='d'\n[m:vars]\ndocker_engine_image_registry=never\n"),
            ("group_vars/m_core/x.yml", "docker_engine_image_registry: g\n"),
            ("group_vars/unrelated/x.yml", "docker_engine_image_registry: never\n"),
            ("host_vars/h1.yml", "docker_engine_image_registry: e\n"),
            ("inventory/host_vars/h1/registry.yml", "docker_engine_image_registry: f\n"),
            ("host_vars/other.yml", "docker_engine_image_registry: never\n"),
        ]);
        let s = |w: &str, v: &str| (w.to_string(), Value::String(v.into()));
        assert_eq!(
            settings(&p, "m"),
            vec![
                s("later", "c"),
                s("site.yml", "a"),
                s("zz.yaml", "b"),
                s("x.yml", "g"),
                s("the inventory line of host 'h1'", "d"),
                s("h1.yml", "e"),
                s("registry.yml", "f"),
            ]
        );
    }

    #[test]
    fn a_vault_encrypted_or_absent_vars_file_names_no_registry() {
        let (_d, p) = tree(&[(
            "group_vars/m/vault.yml",
            "$ANSIBLE_VAULT;1.1;AES256\n6162\n",
        )]);
        assert!(settings(&p, "m").is_empty());
        assert!(settings(&p, "nobody").is_empty());
    }

    #[test]
    fn a_setting_that_is_not_text_is_kept_as_its_value_for_the_refusal() {
        let (_d, p) = tree(&[
            (
                "group_vars/m/a.yml",
                "docker_engine_image_registry: false\n",
            ),
            ("group_vars/m/b.yml", "docker_engine_image_registry: ~\n"),
            ("group_vars/m/c.yml", "docker_engine_image_registry: ''\n"),
        ]);
        let got: Vec<Value> = settings(&p, "m").into_iter().map(|(_, v)| v).collect();
        assert_eq!(
            got,
            vec![
                Value::Bool(false),
                Value::Null,
                Value::String(String::new())
            ]
        );
    }

    #[test]
    fn host_ranges_expand_as_ansible_expands_them() {
        let e = |p: &str| expand_host_range(p);
        assert_eq!(e("h"), vec!["h"]);
        assert_eq!(e("h-[1:3]"), vec!["h-1", "h-2", "h-3"]);
        assert_eq!(e("h[01:05:2]x"), vec!["h01x", "h03x", "h05x"]);
        assert_eq!(e("h[a:c]"), vec!["ha", "hb", "hc"]);
        assert_eq!(
            e("d[01:02]-[a:b]"),
            vec!["d01-a", "d01-b", "d02-a", "d02-b"]
        );
        assert_eq!(e("h[:1]"), vec!["h0", "h1"]);
        for refused in ["h[01:3]", "h[a:]", "h[1:2:0]", "h[c:a]", "h[1]"] {
            assert_eq!(e(refused), vec![refused], "{refused}");
        }
    }

    #[test]
    fn a_host_line_splits_as_python_shlex_with_comments() {
        let s = |l: &str| shlex_split(l).unwrap();
        assert_eq!(s("a#b c"), vec!["a"]);
        assert_eq!(s("h1 x=1 # c"), vec!["h1", "x=1"]);
        assert_eq!(s(r#"h1 x="a b" y=2#z"#), vec!["h1", "x=a b", "y=2"]);
        assert_eq!(s("h 'q#r'"), vec!["h", "q#r"]);
        assert_eq!(s(r#"h x="a\"b\c""#), vec!["h", r#"x=a"b\c"#]);
        assert_eq!(shlex_split("h x='open"), None);
    }

    #[test]
    fn an_inline_inventory_value_is_a_python_literal_when_it_is_one() {
        assert_eq!(ini_value("False"), Value::Bool(false));
        assert_eq!(ini_value("None"), Value::Null);
        assert_eq!(ini_value("5000"), Value::from(5000));
        assert_eq!(ini_value("007"), Value::String("007".into()));
        assert_eq!(
            ini_value("127.0.0.1:5000"),
            Value::String("127.0.0.1:5000".into())
        );
    }

    #[test]
    fn every_group_of_a_member_host_is_read_except_the_members_ancestors() {
        let inv = "[m] # the member\nh1 # a host\n[p:children]\nm\n[top:children]\np\nzz_parent\n[aa_other]\nh1\n[zz_parent:children]\nzz_child\n[zz_child]\nh1\n[n]\nh1\n[unrelated]\nh9\n";
        let mut files = vec![("inventory/site.ini".to_string(), inv.to_string())];
        for g in [
            "m/site",
            "p/x",
            "top/x",
            "aa_other/x",
            "zz_parent/x",
            "zz_child/x",
            "n/pins",
            "n/x",
            "unrelated/x",
            "all/x",
        ] {
            files.push((
                format!("group_vars/{g}.yml"),
                format!(
                    "docker_engine_image_registry: {}\n",
                    g.split('/').next().unwrap()
                ),
            ));
        }
        let refs: Vec<(&str, &str)> = files
            .iter()
            .map(|(a, b)| (a.as_str(), b.as_str()))
            .collect();
        let (_d, p) = tree(&refs);
        let values = |members: &[&str]| -> Vec<Value> {
            let members: Vec<String> = members.iter().map(|m| m.to_string()).collect();
            registry_settings(&p, "m", &members)
                .unwrap()
                .into_iter()
                .map(|(_, v)| match v {
                    RegistrySetting::Value(v) => v,
                    RegistrySetting::Vaulted => Value::Null,
                })
                .collect()
        };
        let v = |xs: &[&str]| -> Vec<Value> {
            xs.iter().map(|x| Value::String(x.to_string())).collect()
        };
        assert_eq!(
            values(&["m", "n"]),
            v(&["m", "aa_other", "n", "zz_child", "zz_parent"])
        );
        assert_eq!(
            values(&["m"]),
            v(&["m", "aa_other", "n", "n", "zz_child", "zz_parent"])
        );
    }

    #[test]
    fn an_inline_vault_value_is_read_and_a_vaulted_registry_is_vaulted() {
        let vault = "!vault |\n  $ANSIBLE_VAULT;1.1;AES256\n  6162\n";
        let secret = format!("secret: {vault}");
        let reg = format!("docker_engine_image_registry: {vault}");
        let (_d, p) = tree(&[
            ("inventory/site.ini", "[m]\nh1\nh2\nh3\n"),
            ("host_vars/h1.yml", secret.as_str()),
            ("host_vars/h2.yml", reg.as_str()),
            (
                "host_vars/h3.yml",
                "docker_engine_image_registry: !unsafe r:1\n",
            ),
        ]);
        let got: Vec<RegistrySetting> = registry_settings(&p, "m", &["m".to_string()])
            .unwrap()
            .into_iter()
            .map(|(_, v)| v)
            .collect();
        assert_eq!(
            got,
            vec![
                RegistrySetting::Vaulted,
                RegistrySetting::Value(Value::String("r:1".into()))
            ]
        );
    }

    #[test]
    fn a_merge_key_is_applied_and_a_written_key_wins() {
        let (_d, p) = tree(&[
            ("inventory/site.ini", "[m]\nh1\nh2\n"),
            (
                "host_vars/h1.yml",
                "base: &b\n  docker_engine_image_registry: merged\n<<: *b\n",
            ),
            (
                "host_vars/h2.yml",
                "base: &b\n  docker_engine_image_registry: merged\n<<: *b\ndocker_engine_image_registry: written\n",
            ),
        ]);
        let s = |w: &str, v: &str| (w.to_string(), Value::String(v.into()));
        assert_eq!(
            settings(&p, "m"),
            vec![s("h1.yml", "merged"), s("h2.yml", "written")]
        );
    }

    #[test]
    fn merges_resolve_inside_out_and_the_earlier_listed_mapping_wins() {
        let (_d, p) = tree(&[
            ("inventory/site.ini", "[m]\nh1\nh2\nh3\n"),
            (
                "host_vars/h1.yml",
                "a: &a\n  docker_engine_image_registry: chained\nb: &b\n  <<: *a\n<<: *b\n",
            ),
            (
                "host_vars/h2.yml",
                "x: &x\n  docker_engine_image_registry: first\ny: &y\n  docker_engine_image_registry: second\n<<: [*x, *y]\n",
            ),
            (
                "host_vars/h3.yml",
                "x: &x\n  docker_engine_image_registry: merged\n<<: [*x]\ndocker_engine_image_registry: written\n",
            ),
        ]);
        let s = |w: &str, v: &str| (w.to_string(), Value::String(v.into()));
        assert_eq!(
            settings(&p, "m"),
            vec![
                s("h1.yml", "chained"),
                s("h2.yml", "first"),
                s("h3.yml", "written")
            ]
        );
        let bad = resolve_merges(crate::ansible_yaml::parse("<<: 5\n").unwrap());
        assert!(bad.unwrap_err().contains("merge key"));
    }

    #[test]
    fn a_tagged_registry_value_reads_as_ansible_reads_it() {
        let (_d, p) = tree(&[
            ("inventory/site.ini", "[m]\nh1\nh2\nh3\nh4\n"),
            (
                "host_vars/h1.yml",
                "docker_engine_image_registry: !unsafe 5\n",
            ),
            (
                "host_vars/h2.yml",
                "docker_engine_image_registry: !unsafe\n",
            ),
            (
                "host_vars/h3.yml",
                "docker_engine_image_registry: !unsafe '5'\n",
            ),
            (
                "host_vars/h4.yml",
                "docker_engine_image_registry: !unsafe 'reg.example:5443'\n",
            ),
        ]);
        let got: Vec<Value> = settings(&p, "m").into_iter().map(|(_, v)| v).collect();
        assert_eq!(
            got,
            vec![
                Value::from(5),
                Value::Null,
                Value::from(5),
                Value::String("reg.example:5443".into())
            ]
        );
    }
}
