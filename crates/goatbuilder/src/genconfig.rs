//! Whether `ops/goatbuilder/goatbuilder.yaml` is what `ops/goatbuilder/gen-config.py`
//! generates from its sources of record: the components and goatnet members in
//! ops/pins/fleet-pins.yaml, the live rungs and hops in ops/release/ladder.yaml,
//! and the deploy values in ops/goatbuilder/project.yml and posture.yml.
//!
//! The file is generated, never kept by hand; a hand edit (an environment whose
//! `groups:` lists a site the pins `members:` do not) leaves goatbuilder acting
//! on a goatnet the pins and intents do not describe. `validate` and `doctor`
//! compare the file with the generation, value for value (`generate` here is
//! gen-config.py's `generate`, same rules), and refuse a difference with
//! [`DRIFT_CODE`] and the line that regenerates it.

use std::path::Path;

use anyhow::Result;
use serde_json::{json, Map, Value};

use crate::pins::{read_yaml, yaml_to_json};

/// The committed config differs from what its sources generate.
pub const DRIFT_CODE: &str = "GB-613";

pub const CONFIG: &str = "ops/goatbuilder/goatbuilder.yaml";
const PINS: &str = "ops/pins/fleet-pins.yaml";
const LADDER: &str = "ops/release/ladder.yaml";
const PROJECT: &str = "ops/goatbuilder/project.yml";
const POSTURE: &str = "ops/goatbuilder/posture.yml";

/// The line a refusal gives: regenerate, and change the sources, never the file.
pub const REGENERATE: &str = "run `python3 ops/goatbuilder/gen-config.py` and commit the result; change ops/pins/fleet-pins.yaml (members:), ops/release/ladder.yaml, ops/goatbuilder/project.yml or posture.yml, never goatbuilder.yaml itself";

const REPO_KEYS: [&str; 5] = [
    "source",
    "image_namespace",
    "release_source",
    "signing",
    "forge",
];
const DEPLOY_KEYS: [&str; 3] = ["aws_profile", "ssh_user", "state_dir"];

/// A source of the config that cannot be read as gen-config.py reads it.
fn bad(message: String) -> anyhow::Error {
    anyhow::Error::from(goat_errors::coded(DRIFT_CODE, message))
}

fn get<'a>(v: &'a Value, k: &str) -> Option<&'a Value> {
    v.as_object().and_then(|o| o.get(k))
}

fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
        Some(Value::Number(_)) => true,
    }
}

fn is_live(v: &Value) -> bool {
    get(v, "status").and_then(|s| s.as_str()) == Some("live")
}

/// A YAML file's mapping; None when the file does not exist.
fn mapping(repo: &Path, rel: &str, what: &str) -> Result<Option<Map<String, Value>>> {
    let path = repo.join(rel);
    let text = match std::fs::read_to_string(&path) {
        Ok(t) => t,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(bad(format!("{rel}: cannot read {what}: {e}"))),
    };
    let parsed: serde_yaml::Value =
        serde_yaml::from_str(&text).map_err(|e| bad(format!("{rel}: cannot read {what}: {e}")))?;
    match yaml_to_json(&parsed) {
        Value::Null => Ok(Some(Map::new())),
        Value::Object(o) => Ok(Some(o)),
        _ => Err(bad(format!("{rel} must be a mapping of {what}"))),
    }
}

/// A block of project.yml, its empty values left out (gen-config.py `_block`).
fn block(declared: &Map<String, Value>, name: &str, keys: &[&str]) -> Result<Map<String, Value>> {
    let b = match declared.get(name) {
        None | Some(Value::Null) => Map::new(),
        Some(Value::Object(o)) => o.clone(),
        Some(_) => return Err(bad(format!("{PROJECT}: `{name}:` must be a mapping"))),
    };
    let mut unknown: Vec<&String> = b.keys().filter(|k| !keys.contains(&k.as_str())).collect();
    unknown.sort();
    if !unknown.is_empty() {
        return Err(bad(format!(
            "{PROJECT}: `{name}:` has unknown keys {unknown:?}; known: {keys:?}"
        )));
    }
    Ok(keys
        .iter()
        .filter_map(|k| {
            b.get(*k)
                .filter(|v| !matches!(v, Value::Null) && v.as_str() != Some(""))
                .map(|v| (k.to_string(), v.clone()))
        })
        .collect())
}

/// The `repo:` and `deploy:` blocks (gen-config.py `project`).
fn project(repo: &Path) -> Result<(Map<String, Value>, Map<String, Value>)> {
    let Some(declared) = mapping(repo, PROJECT, "project values")? else {
        let r = json!({"source": "example-org/example-repo", "image_namespace": "ghcr.io/example-org", "signing": "intent-sign"});
        return Ok((r.as_object().cloned().unwrap_or_default(), Map::new()));
    };
    let mut unknown: Vec<&String> = declared
        .keys()
        .filter(|k| k.as_str() != "repo" && k.as_str() != "deploy")
        .collect();
    unknown.sort();
    if !unknown.is_empty() {
        return Err(bad(format!(
            "{PROJECT}: unknown top-level keys {unknown:?}; known: [\"repo\", \"deploy\"]"
        )));
    }
    let mut r = block(&declared, "repo", &REPO_KEYS)?;
    let missing: Vec<&str> = ["source", "image_namespace"]
        .into_iter()
        .filter(|k| !r.contains_key(*k))
        .collect();
    if !missing.is_empty() {
        return Err(bad(format!(
            "{PROJECT}: `repo:` must declare {missing:?} (the release source and image namespace)"
        )));
    }
    r.entry("signing").or_insert(json!("intent-sign"));
    Ok((r, block(&declared, "deploy", &DEPLOY_KEYS)?))
}

/// The `secrets:` block (gen-config.py `posture`).
fn posture(repo: &Path) -> Result<Value> {
    let Ok(text) = std::fs::read_to_string(repo.join(POSTURE)) else {
        return Ok(json!({"store": "env-file"}));
    };
    let parsed: serde_yaml::Value =
        serde_yaml::from_str(&text).map_err(|e| bad(format!("{POSTURE}: {e}")))?;
    let declared = match yaml_to_json(&parsed) {
        Value::Null => Map::new(),
        Value::Object(o) => o,
        _ => Map::new(),
    };
    if !truthy(declared.get("store")) {
        return Err(bad(format!(
            "{POSTURE} declares no secrets store: add `store: <name>` (ADR 1204)"
        )));
    }
    Ok(Value::Object(
        declared
            .into_iter()
            .filter(|(_, v)| !v.is_null() && v.as_str() != Some(""))
            .collect(),
    ))
}

/// The config the sources generate, or None when this checkout does not
/// generate one: its ladder declares no live rung (the public tree, a goatlite).
pub fn generate(repo: &Path) -> Result<Option<Value>> {
    if !repo.join(LADDER).is_file() {
        return Ok(None);
    }
    let ladder = read_yaml(&repo.join(LADDER))?;
    let rungs: Vec<Value> = get(&ladder, "rungs")
        .and_then(|r| r.as_array())
        .map(|a| a.iter().filter(|r| is_live(r)).cloned().collect())
        .unwrap_or_default();
    if rungs.is_empty() {
        return Ok(None);
    }
    let pins = read_yaml(&repo.join(PINS))?;

    let mut components = Map::new();
    if let Some(Value::Object(comps)) = get(&pins, "components") {
        for (name, c) in comps {
            let wf = get(c, "image_workflow")
                .filter(|w| truthy(Some(w)))
                .and_then(|w| w.as_str())
                .map(|w| w.rsplit('/').next().unwrap_or(w).to_string());
            let mut comp = Map::new();
            comp.insert(
                "image_workflow".into(),
                wf.map(Value::String).unwrap_or(Value::Null),
            );
            comp.insert("declared_in".into(), json!(PINS));
            if truthy(get(c, "var")) {
                comp.insert("var".into(), get(c, "var").cloned().unwrap_or(Value::Null));
            }
            let ledger = get(c, "ledger_component")
                .filter(|l| truthy(Some(l)))
                .cloned()
                .unwrap_or_else(|| json!(name));
            if ledger != json!(name) {
                comp.insert("ledger".into(), ledger);
            }
            components.insert(name.clone(), Value::Object(comp));
        }
    }

    let goatnets = get(&pins, "goatnets")
        .and_then(|g| g.as_object())
        .cloned()
        .unwrap_or_default();
    let members_of = |gn: &str| -> Vec<Value> {
        goatnets
            .get(gn)
            .and_then(|g| get(g, "members"))
            .and_then(|m| m.as_array())
            .cloned()
            .unwrap_or_default()
    };
    let rung_goatnet = |r: &Value| {
        get(r, "goatnet")
            .and_then(|g| g.as_str())
            .unwrap_or_default()
            .to_string()
    };
    let mut environments = Vec::new();
    for r in &rungs {
        let gn = rung_goatnet(r);
        let mut env = Map::new();
        env.insert("name".into(), json!(gn));
        env.insert("converger".into(), json!("push-ansible"));
        let members = members_of(&gn);
        if !members.is_empty() {
            env.insert("groups".into(), Value::Array(members));
        }
        environments.push(Value::Object(env));
    }
    let on_ladder: Vec<String> = rungs.iter().map(rung_goatnet).collect();
    for name in goatnets.keys() {
        let members = members_of(name);
        if on_ladder.contains(name) || members.is_empty() {
            continue;
        }
        environments.push(json!({"name": name, "converger": "push-ansible", "groups": members}));
    }
    // An environment's `sites:` is the deployment's own declaration (tutorial 2
    // writes the founder and its joiners there), not a fact of these sources:
    // kept as the committed config writes it (gen-config.py `carried_sites`).
    let committed = read_yaml(&repo.join(CONFIG)).ok();
    for env in environments.iter_mut() {
        let name = get(env, "name")
            .and_then(|n| n.as_str())
            .unwrap_or_default()
            .to_string();
        if let (Some(sites), Value::Object(env)) = (
            env_named(
                committed.as_ref().and_then(|c| get(c, "environments")),
                &name,
            )
            .and_then(|e| get(e, "sites"))
            .cloned(),
            env,
        ) {
            env.insert("sites".into(), sites);
        }
    }

    let mut gates_into: Map<String, Value> = Map::new();
    for hop in get(&ladder, "hops")
        .and_then(|h| h.as_array())
        .into_iter()
        .flatten()
        .filter(|h| is_live(h))
    {
        let mut gates = Vec::new();
        for g in get(hop, "gates")
            .and_then(|g| g.as_array())
            .into_iter()
            .flatten()
        {
            let mut gate = Map::new();
            gate.insert("id".into(), get(g, "id").cloned().unwrap_or(Value::Null));
            if let Some(d) = get(g, "min_days") {
                let days = d
                    .as_i64()
                    .or_else(|| d.as_str().and_then(|s| s.trim().parse().ok()))
                    .ok_or_else(|| {
                        bad(format!("{LADDER}: a gate's min_days is not a whole number"))
                    })?;
                gate.insert("min_days".into(), json!(days));
            }
            gates.push(Value::Object(gate));
        }
        let to = get(hop, "to")
            .and_then(|t| t.as_str())
            .unwrap_or_default()
            .to_string();
        gates_into.insert(to, Value::Array(gates));
    }
    let path: Vec<Value> = rungs
        .iter()
        .map(|r| {
            let name = get(r, "name").and_then(|n| n.as_str()).unwrap_or_default();
            let mut stage = Map::new();
            stage.insert("name".into(), json!(name));
            stage.insert("kind".into(), json!("rung"));
            stage.insert("environment".into(), json!(rung_goatnet(r)));
            if let Some(g) = gates_into.get(name).filter(|g| truthy(Some(g))) {
                stage.insert("gates".into(), g.clone());
            }
            Value::Object(stage)
        })
        .collect();

    let (repo_block, deploy) = project(repo)?;
    let mut config = Map::new();
    config.insert("schema".into(), json!("goatbuilder/v1"));
    config.insert("preset".into(), json!("full"));
    config.insert("repo".into(), Value::Object(repo_block));
    if !deploy.is_empty() {
        config.insert("deploy".into(), Value::Object(deploy));
    }
    config.insert("components".into(), Value::Object(components));
    config.insert("environments".into(), Value::Array(environments));
    config.insert("promotion".into(), json!({"path": path}));
    config.insert("secrets".into(), posture(repo)?);
    Ok(Some(Value::Object(config)))
}

fn env_named<'a>(envs: Option<&'a Value>, name: &str) -> Option<&'a Value> {
    envs?
        .as_array()?
        .iter()
        .find(|e| get(e, "name").and_then(|n| n.as_str()) == Some(name))
}

fn names(envs: Option<&Value>) -> Vec<String> {
    envs.and_then(|e| e.as_array())
        .into_iter()
        .flatten()
        .filter_map(|e| get(e, "name").and_then(|n| n.as_str()).map(String::from))
        .collect()
}

/// Each way the committed config differs from what its sources generate,
/// one line per difference; empty when it is current. None when this
/// checkout does not generate its config (see [`generate`]).
pub fn drift(repo: &Path) -> Result<Option<Vec<String>>> {
    let Some(want) = generate(repo)? else {
        return Ok(None);
    };
    let path = repo.join(CONFIG);
    if !path.is_file() {
        return Ok(Some(vec![format!(
            "{CONFIG} is missing; the sources generate one"
        )]));
    }
    let have = read_yaml(&path)?;
    let mut out = Vec::new();
    let (want_envs, have_envs) = (get(&want, "environments"), get(&have, "environments"));
    for name in names(want_envs) {
        let w = env_named(want_envs, &name);
        match env_named(have_envs, &name) {
            None => out.push(format!(
                "environment '{name}' is missing; the pins and the ladder declare it"
            )),
            Some(h) if Some(h) != w => {
                let (wg, hg) = (w.and_then(|w| get(w, "groups")), get(h, "groups"));
                if wg != hg {
                    let show = |g: Option<&Value>| {
                        g.map(|g| g.to_string()).unwrap_or_else(|| "none".into())
                    };
                    out.push(format!(
                        "environment '{name}': groups {} here, the pins members: give {}",
                        show(hg),
                        show(wg)
                    ));
                } else {
                    out.push(format!(
                        "environment '{name}' differs from what the pins and the ladder generate"
                    ));
                }
            }
            Some(_) => {}
        }
    }
    let wanted = names(want_envs);
    for name in names(have_envs).into_iter().filter(|n| !wanted.contains(n)) {
        out.push(format!(
            "environment '{name}' is in no live rung and has no members in the pins"
        ));
    }
    if out.is_empty() && want_envs != have_envs {
        out.push("environments: their order differs from the ladder's".into());
    }
    let keys: std::collections::BTreeSet<&String> = want
        .as_object()
        .into_iter()
        .flatten()
        .chain(have.as_object().into_iter().flatten())
        .map(|(k, _)| k)
        .filter(|k| k.as_str() != "environments")
        .collect();
    for k in keys {
        if get(&want, k) != get(&have, k) {
            out.push(format!("`{k}:` differs from what its sources generate"));
        }
    }
    Ok(Some(out))
}

/// The rows `validate` and `doctor` add: none when this checkout does not
/// generate its config, else one ok row or one refused row per difference.
pub fn checks(repo: &Path) -> Vec<crate::Check> {
    match drift(repo) {
        Ok(None) => Vec::new(),
        Ok(Some(d)) if d.is_empty() => vec![crate::Check {
            name: "config-generated".into(),
            ok: true,
            detail: format!("{CONFIG} matches what gen-config.py generates from its sources"),
            fix: None,
        }],
        Ok(Some(d)) => d
            .into_iter()
            .map(|line| crate::Check {
                name: "config-generated".into(),
                ok: false,
                detail: format!("{DRIFT_CODE}: {CONFIG} was edited by hand: {line}"),
                fix: Some(REGENERATE.into()),
            })
            .collect(),
        Err(e) => {
            let code = e
                .downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.clone())
                .unwrap_or_else(|| DRIFT_CODE.into());
            vec![crate::Check {
                name: "config-generated".into(),
                ok: false,
                detail: format!("{code}: the sources of {CONFIG} cannot be read: {e:#}"),
                fix: Some(REGENERATE.into()),
            }]
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const PINS_YAML: &str = "goatnets:\n  zagros:\n    members: [zagros_hosts]\ncomponents:\n  alpha:\n    var: alpha_image\n    image_workflow: .github/workflows/alpha.yml\n    ledger_component: alpha-ledger\n    fleet: x\n";
    const LADDER_YAML: &str = "rungs:\n  - {name: prod, goatnet: zagros, status: live}\nhops: []\n";
    /// What gen-config.py writes for PINS_YAML and LADDER_YAML with no project.yml or posture.yml.
    const GENERATED: &str = "schema: goatbuilder/v1\npreset: full\nrepo:\n  source: example-org/example-repo\n  image_namespace: ghcr.io/example-org\n  signing: intent-sign\ncomponents:\n  alpha:\n    image_workflow: alpha.yml\n    declared_in: ops/pins/fleet-pins.yaml\n    var: alpha_image\n    ledger: alpha-ledger\nenvironments:\n- name: zagros\n  converger: push-ansible\n  groups:\n  - zagros_hosts\npromotion:\n  path:\n  - name: prod\n    kind: rung\n    environment: zagros\nsecrets:\n  store: env-file\n";

    fn tree(
        name: &str,
        config: Option<&str>,
        ladder: &str,
    ) -> crate::testdir::Held<std::path::PathBuf> {
        let d = crate::testdir::path(&format!("goatbuilder-genconfig-{name}-"));
        for dir in ["ops/pins", "ops/release", "ops/goatbuilder"] {
            std::fs::create_dir_all(d.join(dir)).unwrap();
        }
        std::fs::write(d.join(PINS), PINS_YAML).unwrap();
        std::fs::write(d.join(LADDER), ladder).unwrap();
        if let Some(c) = config {
            std::fs::write(d.join(CONFIG), c).unwrap();
        }
        d
    }

    #[test]
    fn a_generated_config_passes() {
        let d = tree("current", Some(GENERATED), LADDER_YAML);
        assert_eq!(drift(&d).unwrap(), Some(vec![]));
        let rows = checks(&d);
        assert!(
            rows.len() == 1 && rows[0].ok,
            "{:?}",
            rows.iter().map(|c| &c.detail).collect::<Vec<_>>()
        );
    }

    /// The joiner-site case: groups: lists a site the pins members: do not.
    #[test]
    fn groups_edited_by_hand_are_refused_with_the_regenerate_line() {
        let edited = GENERATED.replace(
            "  - zagros_hosts\n",
            "  - zagros_hosts\n  - zagros_b_hosts\n",
        );
        let d = tree("groups", Some(&edited), LADDER_YAML);
        let lines = drift(&d)
            .unwrap()
            .expect("this checkout generates its config");
        assert_eq!(lines.len(), 1, "{lines:?}");
        assert!(
            lines[0].contains("environment 'zagros'") && lines[0].contains("zagros_b_hosts"),
            "{}",
            lines[0]
        );
        let rows = checks(&d);
        assert!(
            !rows[0].ok && rows[0].detail.starts_with("GB-613: "),
            "{}",
            rows[0].detail
        );
        assert!(rows[0]
            .fix
            .as_deref()
            .is_some_and(|f| f.contains("gen-config.py")));
    }

    #[test]
    fn a_component_or_an_environment_edited_by_hand_is_refused() {
        let d = tree(
            "component",
            Some(&GENERATED.replace("ledger: alpha-ledger", "ledger: other")),
            LADDER_YAML,
        );
        assert_eq!(
            drift(&d).unwrap(),
            Some(vec![
                "`components:` differs from what its sources generate".to_string()
            ])
        );
        let extra = GENERATED.replace(
            "promotion:",
            "- name: bench\n  converger: push-ansible\n  groups:\n  - bench_hosts\npromotion:",
        );
        let d = tree("extra-env", Some(&extra), LADDER_YAML);
        let lines = drift(&d).unwrap().unwrap();
        assert!(
            lines.len() == 1 && lines[0].contains("'bench'"),
            "{lines:?}"
        );
        let d = tree("missing", None, LADDER_YAML);
        assert!(drift(&d).unwrap().unwrap()[0].contains("is missing"));
    }

    /// An environment's `sites:` is the deployment's own (tutorial 2 declares the
    /// founder and the joiner there): gen-config.py keeps it as written, so it is
    /// not drift, while a hand edit beside it still is.
    #[test]
    fn an_environment_s_sites_are_kept_as_written_and_not_drift() {
        let sites = "  sites:\n  - name: zagros\n    role: founder\n    classes:\n      core: {}\n  - name: zagros-b\n    role: joiner\n    joins: zagros\n    classes:\n      core: {}\n";
        let with_sites = GENERATED.replace(
            "  - zagros_hosts\npromotion:",
            &format!("  - zagros_hosts\n{sites}promotion:"),
        );
        let d = tree("sites", Some(&with_sites), LADDER_YAML);
        assert_eq!(drift(&d).unwrap(), Some(vec![]));
        let edited = with_sites.replace(
            "  - zagros_hosts\n  sites:",
            "  - zagros_hosts\n  - zagros_b_hosts\n  sites:",
        );
        let d = tree("sites-and-groups", Some(&edited), LADDER_YAML);
        let lines = drift(&d).unwrap().unwrap();
        assert!(
            lines.len() == 1 && lines[0].contains("zagros_b_hosts"),
            "{lines:?}"
        );
    }

    /// The public tree and a goatlite generate no config: no row.
    #[test]
    fn a_checkout_with_no_live_rung_generates_nothing_and_gets_no_row() {
        let d = tree("no-rungs", None, "rungs: []\nhops: []\n");
        assert_eq!(drift(&d).unwrap(), None);
        assert!(checks(&d).is_empty());
    }
}
