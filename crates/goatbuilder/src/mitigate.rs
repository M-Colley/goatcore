//! `mitigate`: the switch that takes one component off the network while its fix is built
//! (ADR 1340 decision 2, docs/design/rapid-vulnerability-response.md §3).
//!
//! Built: `mitigate --list`, every component's `mitigation:` stanza from
//! ops/pins/fleet-pins.yaml: its exposure, its switch and what the switch breaks. Reads only.
//! Throwing and lifting a switch on every goatnet (`mitigate <component> --reason --ack`,
//! `--lift`) are designed, not built.

use std::path::Path;

use anyhow::Result;
use serde_json::Value;

use crate::pins::read_yaml;
use crate::{Check, Report, EXIT_REFUSED};

const PINS: &str = "ops/pins/fleet-pins.yaml";

/// One component's `mitigation:` stanza, as `--list` shows it.
#[derive(Debug, PartialEq, Eq)]
pub struct Stanza {
    pub exposure: String,
    pub switch: Option<String>,
    /// What the switch acts on: ports, a systemd unit, a route, a setting or a credential.
    pub target: Option<String>,
    pub degrades: Option<String>,
}

/// A stanza value as text. The schema check accepts any non-empty value, so a
/// number (a port written `7447`) or a bool prints as written; a list or map
/// where text belongs prints as its JSON, so the page shows what the stanza
/// holds instead of leaving it out.
fn text(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Number(_) | Value::Bool(_) => v.to_string(),
        Value::Null => "(empty)".to_string(),
        other => format!("{other} (not text)"),
    }
}

/// The stanza of one fleet-pins component, or None when it declares none.
pub fn stanza(component: &Value) -> Option<Stanza> {
    let m = component.get("mitigation")?.as_object()?;
    let s = |k: &str| m.get(k).map(text);
    let target = match m.get("ports") {
        Some(Value::Array(ports)) => {
            (!ports.is_empty()).then(|| ports.iter().map(text).collect::<Vec<_>>().join(" "))
        }
        Some(other) => Some(text(other)),
        None => ["service", "route", "setting", "credential"]
            .iter()
            .find_map(|k| s(k)),
    };
    Some(Stanza {
        exposure: s("exposure").unwrap_or_else(|| "(missing)".to_string()),
        switch: s("switch"),
        target,
        degrades: s("degrades"),
    })
}

/// The `--list` row of one component.
pub fn row(name: &str, st: Option<&Stanza>) -> Check {
    let detail = match st {
        None => "no mitigation stanza (ADR 1340 decision 1)".to_string(),
        Some(st) if st.exposure == "none" => "exposure none: no listener to close".to_string(),
        Some(st) => {
            let mut d = format!(
                "exposure {} · switch {}",
                st.exposure,
                st.switch.as_deref().unwrap_or("(none)")
            );
            if let Some(t) = &st.target {
                d.push_str(&format!(" ({t})"));
            }
            if let Some(g) = &st.degrades {
                d.push_str(&format!(" · degrades: {g}"));
            }
            d
        }
    };
    Check {
        name: name.to_string(),
        ok: true,
        detail,
        fix: None,
    }
}

/// `goatbuilder mitigate --list`.
pub fn list(repo: &Path) -> Result<Report> {
    let pins = read_yaml(&repo.join(PINS))?;
    let comps = pins
        .get("components")
        .and_then(Value::as_object)
        .ok_or_else(|| {
            anyhow::Error::from(goat_errors::coded(
                "GB-329",
                format!("{}: no `components:` map", repo.join(PINS).display()),
            ))
        })?;
    let mut checks = Vec::with_capacity(comps.len() + 1);
    let mut declared = 0;
    for (name, comp) in comps {
        let st = stanza(comp);
        declared += usize::from(st.is_some());
        checks.push(row(name, st.as_ref()));
    }
    checks.push(Check {
        name: "summary".into(),
        ok: true,
        // Short enough for an 80-column page: the help text says throw and
        // lift are designed, not built.
        detail: format!(
            "{declared} of {} components declare a mitigation",
            comps.len()
        ),
        fix: None,
    });
    Ok(Report::new("mitigate", checks, EXIT_REFUSED))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_firewall_stanza_lists_its_ports_and_what_it_breaks() {
        let c = json!({"mitigation": {"exposure": "partner", "switch": "firewall-close",
            "ports": ["7447/tcp", "7448/tcp"], "degrades": "Peers stop receiving data."}});
        let st = stanza(&c).unwrap();
        assert_eq!(st.target.as_deref(), Some("7447/tcp 7448/tcp"));
        assert_eq!(
            row("zenoh-router", Some(&st)).detail,
            "exposure partner · switch firewall-close (7447/tcp 7448/tcp) · degrades: Peers stop receiving data."
        );
    }

    #[test]
    fn a_stop_stanza_names_its_unit() {
        let c = json!({"mitigation": {"exposure": "mesh", "switch": "stop",
            "service": "example.service", "degrades": "The example page is down."}});
        assert_eq!(
            stanza(&c).unwrap().target.as_deref(),
            Some("example.service")
        );
    }

    #[test]
    fn a_value_that_is_not_text_is_shown_not_dropped() {
        let c = json!({"mitigation": {"exposure": "partner", "switch": "firewall-close",
            "ports": [7447, "7448/tcp", {"port": 1}], "degrades": "Peers stop receiving data."}});
        assert_eq!(
            stanza(&c).unwrap().target.as_deref(),
            Some(r#"7447 7448/tcp {"port":1} (not text)"#)
        );
        let odd = json!({"mitigation": {"exposure": ["mesh"], "switch": "firewall-close",
            "ports": 7447}});
        let st = stanza(&odd).unwrap();
        assert_eq!(st.exposure, r#"["mesh"] (not text)"#);
        assert_eq!(st.target.as_deref(), Some("7447"));
        let bare = stanza(&json!({"mitigation": {"switch": "stop"}})).unwrap();
        assert_eq!(bare.exposure, "(missing)");
        let empty = stanza(&json!({"mitigation": {"exposure": null, "switch": "stop",
            "service": null}}))
        .unwrap();
        assert_eq!(empty.exposure, "(empty)");
        assert_eq!(empty.target.as_deref(), Some("(empty)"));
    }

    #[test]
    fn exposure_none_and_no_stanza_say_so() {
        let none = stanza(&json!({"mitigation": {"exposure": "none"}})).unwrap();
        assert_eq!(
            row("a", Some(&none)).detail,
            "exposure none: no listener to close"
        );
        assert!(stanza(&json!({"rollback": "pin-revert"})).is_none());
        let r = row("b", None);
        assert!(r.ok && r.detail.starts_with("no mitigation stanza"));
    }

    #[test]
    fn list_reads_the_pin_file_and_counts() {
        let dir = std::env::temp_dir().join(format!("gb-mitigate-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("ops/pins")).unwrap();
        std::fs::write(
            dir.join(PINS),
            "components:\n  a:\n    mitigation:\n      exposure: none\n  b:\n    rollback: pin-revert\n",
        )
        .unwrap();
        let r = list(&dir).unwrap();
        std::fs::remove_dir_all(&dir).unwrap();
        assert!(r.ok);
        assert_eq!(r.exit, crate::EXIT_OK);
        let names: Vec<&str> = r.checks.iter().map(|c| c.name.as_str()).collect();
        assert_eq!(names, ["a", "b", "summary"]);
        assert!(r.checks[2].detail.starts_with("1 of 2 components"));
    }
}
