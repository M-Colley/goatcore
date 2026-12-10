//! The drift report `goatbuilder extract` writes beside the extract (ADR 1319
//! decision 5, docs/design/phoenix-site-extract.md §4.1): every NetBird setting in
//! the replicated store that the goatnet's configuration does not declare.
//! Nothing in it is applied by anything; an item returns only through a
//! reviewed change to the configuration. Its line count is the site's drift
//! count.

use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

pub const SCHEMA: &str = "goat-site-drift/v1";

/// What the configuration at the rebuild's commit declares, as site-extract.yml
/// read it (`declared.json`).
#[derive(Debug, Default)]
pub struct Declared {
    /// The NetBird ACL site the taxonomy and matrix are keyed by: the founder's
    /// site (a joiner's `join_founder_site`).
    pub acl_site: String,
    /// Whether netbird_acl_taxonomy.yml has an entry for `acl_site`.
    pub in_taxonomy: bool,
    pub groups: BTreeSet<String>,
    pub policies: BTreeSet<String>,
    pub name_server_groups: BTreeSet<String>,
}

fn strs(v: &Value) -> BTreeSet<String> {
    v.as_array()
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

impl Declared {
    pub fn from_value(v: &Value) -> Option<Declared> {
        Some(Declared {
            acl_site: v.get("acl_site")?.as_str()?.to_string(),
            in_taxonomy: v.get("in_taxonomy")?.as_bool()?,
            groups: strs(v.get("groups")?),
            policies: strs(v.get("policies")?),
            name_server_groups: strs(v.get("name_server_groups")?),
        })
    }
}

/// Tables every NetBird this deploys has; one absent means the read reached
/// another database or schema, so no drift count is claimed over it.
pub const CORE_TABLES: &[&str] = &[
    "accounts",
    "groups",
    "policies",
    "policy_rules",
    "setup_keys",
];

/// The settings tables the read could not find. An absent core table is an
/// error naming them; any other absent table (one an older NetBird lacks) is
/// returned, and the report lists it as unread.
pub fn unread_tables(config: &Value) -> Result<Vec<String>, String> {
    let Some(absent) = config.get("absent").and_then(Value::as_array) else {
        return Err("netbird-config.sql's rows name no \"absent\" list: the play and this goatbuilder differ".into());
    };
    let absent: Vec<String> = absent
        .iter()
        .filter_map(Value::as_str)
        .map(str::to_string)
        .collect();
    let core: Vec<&String> = absent
        .iter()
        .filter(|t| CORE_TABLES.contains(&t.as_str()))
        .collect();
    if !core.is_empty() {
        return Err(format!(
            "the netbird database read has no {} table: the read reached another database or schema, so no drift can be counted over it. Nothing was written. Check spock_mesh_postgres_container and the netbird database at the read site",
            core.iter().map(|t| t.as_str()).collect::<Vec<_>>().join(", ")
        ));
    }
    Ok(absent)
}

/// NetBird keeps several list columns as JSON text; read either form.
fn list(v: Option<&Value>) -> Vec<String> {
    let parsed;
    let v = match v {
        Some(Value::String(t)) => {
            parsed = serde_json::from_str::<Value>(t).unwrap_or(Value::Null);
            &parsed
        }
        Some(v) => v,
        None => return Vec::new(),
    };
    v.as_array()
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

fn text(v: &Value, k: &str) -> String {
    v.get(k).and_then(Value::as_str).unwrap_or("").to_string()
}

fn truthy(v: Option<&Value>) -> bool {
    match v {
        Some(Value::Bool(b)) => *b,
        Some(Value::String(s)) => matches!(s.as_str(), "t" | "true" | "1"),
        Some(Value::Number(n)) => n.as_i64().unwrap_or(0) != 0,
        _ => false,
    }
}

fn line(kind: &str, id: &str, name: &str, detail: String) -> Value {
    json!({ "kind": kind, "id": id, "name": name, "detail": detail })
}

/// A group NetBird made itself (`All`) or one a sign-in or an integration
/// issues is not a setting, so it is never a drift line.
fn is_setting_group(g: &Value) -> bool {
    let issued = text(g, "issued");
    text(g, "name") != "All" && !matches!(issued.as_str(), "jwt" | "integration")
}

/// The drift lines, sorted by kind then id. `config` is the play's
/// `netbird_config` rows; `peers` the site's mesh peers as read (each with its
/// `groups` names), so a membership of an undeclared group is a line too.
pub fn lines(d: &Declared, config: &Value, peers: &[Value]) -> Vec<Value> {
    let rows = |k: &str| {
        config
            .get(k)
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default()
    };
    let taxonomy = if d.in_taxonomy {
        format!("netbird_acl_taxonomy.yml (entry {})", d.acl_site)
    } else {
        format!(
            "netbird_acl_taxonomy.yml, which has no entry {}",
            d.acl_site
        )
    };
    let mut out = Vec::new();
    let groups = rows("groups");
    let group_name: BTreeMap<String, String> = groups
        .iter()
        .map(|g| (text(g, "id"), text(g, "name")))
        .collect();
    for g in groups.iter().filter(|g| is_setting_group(g)) {
        let name = text(g, "name");
        if !d.groups.contains(&name) {
            out.push(line(
                "group",
                &text(g, "id"),
                &name,
                format!("not declared in {taxonomy}"),
            ));
        }
    }
    let issued_elsewhere: BTreeSet<String> = groups
        .iter()
        .filter(|g| !is_setting_group(g))
        .map(|g| text(g, "name"))
        .collect();
    for p in peers {
        for g in list(p.get("groups")) {
            if !issued_elsewhere.contains(&g) && g != "All" && !d.groups.contains(&g) {
                out.push(line("group_membership", &text(p, "id"), &g, format!("peer {} is in a group not declared in {taxonomy}; the membership is not carried", text(p, "name"))));
            }
        }
    }
    for p in rows("policies") {
        let name = text(&p, "name");
        if !d.policies.contains(&name) {
            out.push(line(
                "policy",
                &text(&p, "id"),
                &name,
                format!(
                    "not a rule of netbird_acl_matrix.yml (entry {})",
                    d.acl_site
                ),
            ));
        }
    }
    for n in rows("name_server_groups") {
        let name = text(&n, "name");
        if !d.name_server_groups.contains(&name) {
            out.push(line("name_server_group", &text(&n, "id"), &name, "not a site's mesh nameserver group (<site_id>-mesh-dns, or mesh_dns_nameserver_group in its group_vars)".into()));
        }
    }
    // The deploy writes none of these: each one present was made outside it.
    for (key, kind) in [
        ("routes", "route"),
        ("networks", "network"),
        ("network_routers", "network_router"),
        ("network_resources", "network_resource"),
        ("posture_checks", "posture_check"),
        ("zones", "dns_zone"),
        ("records", "dns_record"),
    ] {
        for r in rows(key) {
            let name = match text(&r, "name") {
                n if n.is_empty() => text(&r, "network_id"),
                n => n,
            };
            out.push(line(
                kind,
                &text(&r, "id"),
                &name,
                format!(
                    "no configuration this deploy applies declares a NetBird {}",
                    kind.replace('_', " ")
                ),
            ));
        }
    }
    for k in rows("setup_keys") {
        if truthy(k.get("revoked")) {
            continue;
        }
        let raw = k.get("auto_groups");
        let readable = match raw {
            Some(Value::String(t)) => serde_json::from_str::<Value>(t)
                .map(|v| v.is_array())
                .unwrap_or(false),
            Some(v) => v.is_array() || v.is_null(),
            None => true,
        };
        if !readable {
            out.push(line("setup_key", &text(&k, "id"), &text(&k, "name"), "an unrevoked setup key whose auto_groups cannot be read: the groups it puts its peers in are unknown".into()));
            continue;
        }
        let undeclared: Vec<String> = list(k.get("auto_groups"))
            .iter()
            .map(|id| group_name.get(id).cloned().unwrap_or_else(|| id.clone()))
            .filter(|n| n != "All" && !d.groups.contains(n))
            .collect();
        if !undeclared.is_empty() {
            out.push(line("setup_key", &text(&k, "id"), &text(&k, "name"), format!("an unrevoked setup key puts its peers in groups not declared in {taxonomy}: {}", undeclared.join(", "))));
        }
    }
    for a in rows("dns_settings") {
        let off: Vec<String> = list(a.get("disabled_management_groups"))
            .iter()
            .map(|id| group_name.get(id).cloned().unwrap_or_else(|| id.clone()))
            .collect();
        if !off.is_empty() {
            out.push(line("dns_setting", &text(&a, "id"), "disabled_management_groups", format!("DNS management is turned off for {}; no configuration this deploy applies declares that", off.join(", "))));
        }
    }
    out.sort_by(|a, b| {
        (text(a, "kind"), text(a, "id"), text(a, "name")).cmp(&(
            text(b, "kind"),
            text(b, "id"),
            text(b, "name"),
        ))
    });
    out
}

/// Keep a peer's declared groups only (ADR 1319 decision 5).
pub fn declared_groups(d: &Declared, groups: &Value) -> Value {
    Value::Array(
        list(Some(groups))
            .into_iter()
            .filter(|g| d.groups.contains(g))
            .map(Value::String)
            .collect(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn declared() -> Declared {
        Declared {
            acl_site: "zagros".into(),
            in_taxonomy: true,
            groups: ["ZAGROS-INFRA".to_string()].into(),
            policies: BTreeSet::new(),
            name_server_groups: ["zagros-mesh-dns".to_string()].into(),
        }
    }

    #[test]
    fn a_group_a_sign_in_or_an_integration_issues_is_no_setting() {
        let c = json!({"groups": [
            {"id": "1", "name": "All", "issued": "api"},
            {"id": "2", "name": "idp-team", "issued": "jwt"},
            {"id": "3", "name": "scim", "issued": "integration"},
            {"id": "4", "name": "ZAGROS-INFRA", "issued": "api"},
            {"id": "5", "name": "made-by-hand", "issued": "api"}
        ]});
        let l = lines(&declared(), &c, &[]);
        assert_eq!(l.len(), 1);
        assert_eq!(l[0]["name"], "made-by-hand");
    }

    #[test]
    fn a_setting_the_deploy_never_writes_is_always_a_line() {
        let c = json!({
            "posture_checks": [{"id": "pc", "name": "os-version"}],
            "network_routers": [{"id": "nr", "network_id": "n1", "peer": "p"}],
            "zones": [{"id": "z", "name": "example.org"}],
            "name_server_groups": [{"id": "a", "name": "zagros-mesh-dns"}, {"id": "b", "name": "public-dns"}]
        });
        let kinds: Vec<_> = lines(&declared(), &c, &[])
            .iter()
            .map(|l| {
                (
                    l["kind"].as_str().unwrap().to_string(),
                    l["name"].as_str().unwrap().to_string(),
                )
            })
            .collect();
        assert_eq!(
            kinds,
            [
                ("dns_zone", "example.org"),
                ("name_server_group", "public-dns"),
                ("network_router", "n1"),
                ("posture_check", "os-version")
            ]
            .map(|(a, b)| (a.to_string(), b.to_string()))
        );
    }

    #[test]
    fn an_unreadable_key_is_a_line_and_an_issued_groups_membership_is_not() {
        let c = json!({
            "groups": [{"id": "j", "name": "idp-team", "issued": "jwt"}],
            "setup_keys": [{"id": "k", "name": "bad", "revoked": false, "auto_groups": "not json"}]
        });
        let peers = [json!({"id": "p1", "name": "laptop", "groups": ["idp-team"]})];
        let l = lines(&declared(), &c, &peers);
        assert_eq!(l.len(), 1);
        assert_eq!(
            (l[0]["kind"].as_str(), l[0]["id"].as_str()),
            (Some("setup_key"), Some("k"))
        );
    }

    #[test]
    fn list_columns_read_as_json_text_or_arrays() {
        assert_eq!(list(Some(&json!("[\"a\",\"b\"]"))), ["a", "b"]);
        assert_eq!(list(Some(&json!(["a"]))), ["a"]);
        assert!(list(Some(&json!("not json"))).is_empty());
        assert!(list(None).is_empty());
        let c = json!({"dns_settings": [{"id": "acct", "disabled_management_groups": "[\"9\"]"}], "groups": [{"id": "9", "name": "ZAGROS-INFRA", "issued": "api"}]});
        let l = lines(&declared(), &c, &[]);
        assert_eq!(l.len(), 1);
        assert!(l[0]["detail"].as_str().unwrap().contains("ZAGROS-INFRA"));
    }
}
