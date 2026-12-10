//! The stand-up's graph (ops/goatbuilder/standup-dag.yaml,
//! docs/design/goatbuilder-run-graph.md) has a node for every step: each step
//! of every recorded stand-up plan (tests/fixtures/full-plans.golden.json, and
//! the stand-up plans in tests/fixtures/target-type-plans.golden.json) matches
//! exactly one node of its phase, or of its leg, by the start of its label
//! after any "[...] " tag. The shape of the file itself is
//! `ops/goatbuilder/standup-dag.py --check`'s, run here too.

use std::path::{Path, PathBuf};

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

#[derive(Debug)]
struct Node {
    id: String,
    phase: u64,
    label: String,
    leg: Option<String>,
}

fn nodes() -> Vec<Node> {
    let text = std::fs::read_to_string(repo().join("ops/goatbuilder/standup-dag.yaml")).unwrap();
    let doc: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
    doc["steps"]
        .as_sequence()
        .unwrap()
        .iter()
        .map(|s| Node {
            id: s["id"].as_str().unwrap().to_string(),
            phase: s["phase"].as_u64().unwrap_or(0),
            label: s["label"].as_str().unwrap().to_string(),
            leg: s["leg"].as_str().map(String::from),
        })
        .collect()
}

/// A step of a plan: its phase, or the leg it runs in, and its label.
#[derive(Debug, PartialEq)]
enum Step {
    Phase(u64, String),
    Leg(String, String),
}

/// The steps of a plan, read from its `phase` and `leg` rows.
fn steps(plan: &serde_json::Value) -> Vec<Step> {
    let rows = plan.as_array().cloned().unwrap_or_default();
    let mut out = Vec::new();
    for r in rows {
        let (Some(name), Some(d)) = (r["name"].as_str(), r["detail"].as_str()) else {
            continue;
        };
        if name != "phase" && name != "leg" {
            continue;
        }
        let Some(d) = d.strip_prefix("=== ").and_then(|d| d.strip_suffix(" ===")) else {
            continue;
        };
        if let Some(rest) = d.strip_prefix("Phase ") {
            let (n, rest) = rest.split_once(' ').unwrap();
            let Ok(n) = n.parse() else { continue };
            let label = rest.split_once("] ").map(|x| x.1).unwrap_or(rest);
            out.push(Step::Phase(n, untagged(label)));
        } else if let Some(rest) = d.strip_prefix("Image pull [A ∥] ") {
            out.push(Step::Leg("pull".into(), untagged(rest)));
        } else if let Some(rest) = d.strip_prefix("Observability leg \"") {
            let (leg, rest) = rest.split_once('"').unwrap();
            let label = rest.split_once("] ").map(|x| x.1).unwrap_or(rest);
            out.push(Step::Leg(format!("obs-{leg}"), untagged(label)));
        }
    }
    out
}

/// A label without the tags a plan puts before it: "[internet] ", "[joiner] ",
/// "[obs] ", "[signal federation] " and the like.
fn untagged(label: &str) -> String {
    let mut l = label;
    while l.starts_with('[') {
        match l.split_once("] ") {
            Some((_, rest)) => l = rest,
            None => break,
        }
    }
    l.to_string()
}

/// A node's label names a step's: its start, or, when the node's label starts
/// with "*", anywhere in it (a step whose label starts with a site's name).
fn labelled(step: &str, node: &str) -> bool {
    match node.strip_prefix('*') {
        Some(rest) => step.contains(rest),
        None => step.starts_with(node),
    }
}

fn recorded_plans() -> Vec<(String, serde_json::Value)> {
    let mut out = Vec::new();
    for (file, all) in [
        ("full-plans.golden.json", true),
        ("target-type-plans.golden.json", false),
    ] {
        let text = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("tests/fixtures")
                .join(file),
        )
        .unwrap();
        let doc: serde_json::Value = serde_json::from_str(&text).unwrap();
        for (k, v) in doc.as_object().unwrap() {
            if all || k.starts_with("standup") {
                out.push((format!("{file}: {k}"), v.clone()));
            }
        }
    }
    out
}

#[test]
fn every_recorded_step_is_one_node_of_the_graph() {
    let nodes = nodes();
    let plans = recorded_plans();
    assert!(plans.len() >= 10, "{} plans", plans.len());
    let mut problems = Vec::new();
    let mut seen = 0;
    for (name, plan) in &plans {
        for step in steps(plan) {
            seen += 1;
            let matched: Vec<&str> = nodes
                .iter()
                .filter(|n| match &step {
                    Step::Phase(p, l) => n.leg.is_none() && n.phase == *p && labelled(l, &n.label),
                    Step::Leg(leg, l) => {
                        n.leg.as_deref() == Some(leg.as_str()) && labelled(l, &n.label)
                    }
                })
                .map(|n| n.id.as_str())
                .collect();
            if matched.len() != 1 {
                problems.push(format!("{name}: {step:?} matches {matched:?}"));
            }
        }
    }
    assert!(seen > 300, "{seen} steps read");
    problems.sort();
    problems.dedup();
    assert!(
        problems.is_empty(),
        "each step must match exactly one node:\n{}",
        problems.join("\n")
    );
}

#[test]
fn the_graph_file_passes_its_own_check() {
    let o = std::process::Command::new("python3")
        .arg(repo().join("ops/goatbuilder/standup-dag.py"))
        .arg("--check")
        .output()
        .unwrap();
    assert!(
        o.status.success(),
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    );
}

#[test]
fn the_tag_and_row_readers_read_what_a_plan_prints() {
    assert_eq!(
        untagged("[internet, joiner] [obs] mesh CoreDNS"),
        "mesh CoreDNS"
    );
    assert!(labelled(
        "zagros's relays: the zagros-b backend",
        "*'s relays: the "
    ));
    assert!(!labelled(
        "zagros's relays: the zagros-b backend",
        "relays: the "
    ));
    let plan = serde_json::json!([
        {"name": "phase", "detail": "=== Phase 7 [A] [internet] relay tier (goat-relay + coturn + rathole + TLS renewal) ==="},
        {"name": "leg", "detail": "=== Observability leg \"host\" [A ∥] observability host: baseline + LUKS, then utility (Forgejo) ==="},
        {"name": "cmd", "detail": "true"}
    ]);
    assert_eq!(
        steps(&plan),
        vec![
            Step::Phase(
                7,
                "relay tier (goat-relay + coturn + rathole + TLS renewal)".into()
            ),
            Step::Leg(
                "obs-host".into(),
                "observability host: baseline + LUKS, then utility (Forgejo)".into()
            )
        ]
    );
}

/// join-node's graph (ops/goatbuilder/join-node-dag.yaml) has a node for every
/// phase of every recorded join-node plan, and starts as a chain.
#[test]
fn every_recorded_join_node_phase_is_a_node_of_its_graph() {
    let text = std::fs::read_to_string(repo().join("ops/goatbuilder/join-node-dag.yaml")).unwrap();
    let doc: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
    let phases: Vec<u64> = doc["steps"]
        .as_sequence()
        .unwrap()
        .iter()
        .map(|s| s["phase"].as_u64().unwrap())
        .collect();
    let golden = std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/target-type-plans.golden.json"),
    )
    .unwrap();
    let doc: serde_json::Value = serde_json::from_str(&golden).unwrap();
    let mut seen = 0;
    for (k, v) in doc.as_object().unwrap() {
        if !k.starts_with("join-node") {
            continue;
        }
        for r in v.as_array().cloned().unwrap_or_default() {
            let Some(d) = r["detail"]
                .as_str()
                .and_then(|d| d.strip_prefix("=== Phase "))
            else {
                continue;
            };
            let Some(n) = d
                .split_whitespace()
                .next()
                .and_then(|n| n.parse::<u64>().ok())
            else {
                continue;
            };
            seen += 1;
            assert!(phases.contains(&n), "{k}: phase {n} has no node");
        }
    }
    assert!(seen > 100, "{seen} join-node steps read");
}
