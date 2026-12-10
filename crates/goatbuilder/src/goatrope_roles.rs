//! A goatrope machine's roles beyond the tap (docs/design/goatbuilder-build-targets.md,
//! the goatrope type). A machine of a type that `declares: [decode-and-send]`
//! states, beside its `tap:`, the rest of goatrope's declaration as TOML:
//!
//! ```yaml
//! goatrope_extra_toml: |
//!   [[send]]
//!   name = "feed-a"
//!   port = "tap0"
//!   match = { protocol = "udp", dst_port = 5000 }
//!   to = ["udp://192.0.2.20:5000"]
//! ```
//!
//! goatrope's own play (roles/goatrope-tap in goatrope's release) renders
//! `schema`, `[tap]` and `[tap.record]` from `tap:` and `goatrope_record:` and
//! appends this text after them unread. goatrope checks each entry's keys when
//! it starts; what is read here is what the type itself requires: at least one
//! role beyond the tap (`[[send]]` or `[[decode]]`; a machine that only
//! records is a network-tap), no relay (designed, not built in goatbuilder),
//! and nothing the play renders itself. Only the checkout is read.

use std::path::Path;

use anyhow::Result;
use toml::Value;

/// The host_vars key the declaration is in.
pub(crate) const KEY: &str = "goatrope_extra_toml";

/// What a type lists in `declares:` for it.
pub(crate) const DECLARES: &str = "decode-and-send";

const CODE: &str = "GB-605";

/// The tables of goatrope's declaration a goatrope machine may carry here.
const ROLES: [&str; 2] = ["send", "decode"];

fn refused(node: &str, at: &str, why: String) -> anyhow::Error {
    goat_errors::coded(
        CODE,
        format!("{node}'s {KEY} ({at}) is not a goatrope machine's declaration: {why}"),
    )
    .into()
}

/// The machine's roles line and the file it is in: GB-605 when it declares
/// none, or what it declares is not a goatrope machine's.
pub(crate) fn required(repo: &Path, type_name: &str, node: &str) -> Result<(String, String)> {
    let Some((v, at)) =
        crate::tap::one_host_var(repo, node, KEY, |at, why| refused(node, at, why))?
    else {
        return Err(goat_errors::coded(CODE, format!("{node} is a {type_name}, and its host_vars declare no {KEY}: a {type_name} machine decodes or sends what it records, as [[send]] or [[decode]] tables of goatrope's declaration. Write {KEY}: in ops/ansible/host_vars/{node}.yml (ops/goatbuilder/targets/README.md); a machine that only records is a network-tap")).into());
    };
    let serde_yaml::Value::String(text) = v else {
        return Err(refused(
            node,
            &at,
            format!("{KEY} is TOML text (a YAML block scalar, {KEY}: |)"),
        ));
    };
    line(&text)
        .map(|l| (l, at.clone()))
        .map_err(|why| refused(node, &at, why))
}

/// The roles line of a declaration, or why it is not a goatrope machine's.
fn line(text: &str) -> std::result::Result<String, String> {
    if text.contains("{{") || text.contains("{%") {
        return Err("it is templated; the checkout is read as it is, so write the TOML out".into());
    }
    let doc: toml::Table = text
        .parse()
        .map_err(|e: toml::de::Error| format!("it is not TOML: {}", e.message()))?;
    // goatrope's play appends this after [tap.record], so a key before the
    // first table is read as one of [tap.record]'s.
    for (k, v) in &doc {
        let table = matches!(v, Value::Table(_))
            || matches!(v, Value::Array(a) if !a.is_empty() && a.iter().all(|x| matches!(x, Value::Table(_))));
        if !table {
            return Err(format!("{k} is a key before its first table, which would land in [tap.record] (goatrope's play writes schema, [tap] and [tap.record] above it)"));
        }
    }
    if doc.contains_key("tap") {
        return Err("[tap] is rendered by goatrope's play from tap: and goatrope_record:, so it is declared there and not here".into());
    }
    if doc.contains_key("relay") {
        return Err("it declares [relay], and a relay lets mesh peers put traffic onto the link: [relay] is not built in goatbuilder (designed; its own type and NetBird group), so this machine is refused rather than joined with it".into());
    }
    if let Some(k) = doc.keys().find(|k| !ROLES.contains(&k.as_str())) {
        return Err(format!(
            "[{k}] is not a table of goatrope's declaration (known: {})",
            ROLES.join(", ")
        ));
    }
    let entries = |k: &str| -> Vec<toml::Table> {
        match doc.get(k) {
            Some(Value::Array(a)) => a.iter().filter_map(|x| x.as_table().cloned()).collect(),
            Some(Value::Table(t)) => vec![t.clone()],
            _ => Vec::new(),
        }
    };
    let word = |t: &toml::Table, k: &str| {
        t.get(k)
            .and_then(|v| v.as_str())
            .unwrap_or("(none)")
            .to_string()
    };
    let mut roles: Vec<String> = Vec::new();
    for s in entries("send") {
        let n = s
            .get("to")
            .and_then(|v| v.as_array())
            .map_or(0, |a| a.len());
        roles.push(format!(
            "send {} on {} to {n} destination{}",
            word(&s, "name"),
            word(&s, "port"),
            if n == 1 { "" } else { "s" }
        ));
    }
    for d in entries("decode") {
        roles.push(format!(
            "decode {} with {} {}",
            word(&d, "name"),
            word(&d, "component"),
            word(&d, "version")
        ));
    }
    if roles.is_empty() {
        return Err("it declares no role beyond the tap ([[send]] or [[decode]]): a machine that only records is a network-tap".into());
    }
    Ok(format!("decode-and-send: {}", roles.join("; ")))
}

#[cfg(test)]
mod tests {
    use super::*;

    const SEND: &str =
        "[[send]]\nname = \"feed-a\"\nport = \"tap0\"\nto = [\"udp://192.0.2.20:5000\"]\n";

    #[test]
    fn a_send_and_a_decode_are_shown() {
        assert_eq!(
            line(SEND).unwrap(),
            "decode-and-send: send feed-a on tap0 to 1 destination"
        );
        let both = format!(
            "{SEND}[[decode]]\nname = \"d\"\ncomponent = \"first-bite\"\nversion = \"1.2.3\"\n"
        );
        assert_eq!(
            line(&both).unwrap(),
            "decode-and-send: send feed-a on tap0 to 1 destination; decode d with first-bite 1.2.3"
        );
    }

    #[test]
    fn what_is_not_a_goatrope_machines_declaration_is_refused() {
        for (text, why) in [
            ("", "no role beyond the tap"),
            ("# only a comment\n", "no role beyond the tap"),
            ("[[send]\n", "it is not TOML"),
            (
                "file_mb = 9\n[[send]]\nname = \"a\"\n",
                "file_mb is a key before its first table",
            ),
            (
                "schema = 1\n[[send]]\nname = \"a\"\n",
                "schema is a key before its first table",
            ),
            (
                "ports = []\n[[send]]\nname = \"a\"\n",
                "ports is a key before its first table",
            ),
            (
                "[tap]\nmode = \"listen\"\n",
                "[tap] is rendered by goatrope's play",
            ),
            (
                "[tap.record]\nfile_mb = 1\n",
                "[tap] is rendered by goatrope's play",
            ),
            (
                &format!("{SEND}[relay]\nover = \"mesh\"\n"),
                "[relay] is not built in goatbuilder",
            ),
            (
                &format!("{SEND}[[relay]]\nover = \"mesh\"\n"),
                "[relay] is not built in goatbuilder",
            ),
            (
                &format!("{SEND}[extra]\nx = 1\n"),
                "[extra] is not a table of goatrope's declaration",
            ),
            ("[[send]]\nname = \"{{ feed }}\"\n", "it is templated"),
        ] {
            let e = line(text).expect_err(text);
            assert!(e.contains(why), "{text:?}: {e}");
        }
    }

    #[test]
    fn no_declaration_and_a_non_text_one_are_refused_with_the_code() {
        let t = tempfile::tempdir().unwrap();
        let hv = t.path().join("ops/ansible/host_vars");
        std::fs::create_dir_all(&hv).unwrap();
        std::fs::write(hv.join("a.yml"), "tap: {}\n").unwrap();
        std::fs::write(hv.join("b.yml"), format!("{KEY}: [1]\n")).unwrap();
        std::fs::write(
            hv.join("c.yml"),
            format!("{KEY}: |\n  [[send]]\n  name = \"x\"\n  port = \"p\"\n  to = []\n"),
        )
        .unwrap();
        let refusal = |node: &str| {
            let e = required(t.path(), "goatrope", node).unwrap_err();
            (
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.clone()),
                e.to_string(),
            )
        };
        let (code, e) = refusal("a");
        assert!(
            code.as_deref() == Some(CODE) && e.contains("declare no goatrope_extra_toml"),
            "{e}"
        );
        let (code, e) = refusal("b");
        assert!(
            code.as_deref() == Some(CODE) && e.contains("is TOML text"),
            "{e}"
        );
        assert_eq!(
            required(t.path(), "goatrope", "c").unwrap(),
            (
                "decode-and-send: send x on p to 0 destinations".to_string(),
                "ops/ansible/host_vars/c.yml".to_string()
            )
        );
    }
}
