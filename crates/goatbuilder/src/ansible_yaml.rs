//! Ansible's own files (group_vars, the NetBird taxonomy and ACL matrix) read as
//! Ansible reads them: a key repeated in one mapping takes its last value, as
//! PyYAML gives it to the plays. serde_yaml refuses such a file outright, and a
//! goatlite's render appends its own block for its goatnet after any entry the
//! checkout already has under that name, so a strict read saw no file at all.
//!
//! A file that is not YAML is an error that names the file and the parser's
//! words; a missing file is `Ok(None)`. Nothing here turns a broken file into an
//! empty one.

use serde::de::{self, Deserializer, MapAccess, SeqAccess, Visitor};
use serde_yaml::{Mapping, Value};
use std::fmt;
use std::path::Path;

/// A YAML value whose mappings keep the last value of a repeated key.
struct LastWins(Value);

impl<'de> de::Deserialize<'de> for LastWins {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        d.deserialize_any(LastWinsVisitor)
    }
}

struct LastWinsVisitor;

impl<'de> Visitor<'de> for LastWinsVisitor {
    type Value = LastWins;

    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("any YAML value")
    }
    fn visit_bool<E>(self, v: bool) -> Result<LastWins, E> {
        Ok(LastWins(Value::Bool(v)))
    }
    fn visit_i64<E>(self, v: i64) -> Result<LastWins, E> {
        Ok(LastWins(Value::Number(v.into())))
    }
    fn visit_u64<E>(self, v: u64) -> Result<LastWins, E> {
        Ok(LastWins(Value::Number(v.into())))
    }
    fn visit_f64<E>(self, v: f64) -> Result<LastWins, E> {
        Ok(LastWins(Value::Number(v.into())))
    }
    fn visit_str<E>(self, v: &str) -> Result<LastWins, E> {
        Ok(LastWins(Value::String(v.to_string())))
    }
    fn visit_string<E>(self, v: String) -> Result<LastWins, E> {
        Ok(LastWins(Value::String(v)))
    }
    fn visit_unit<E>(self) -> Result<LastWins, E> {
        Ok(LastWins(Value::Null))
    }
    fn visit_none<E>(self) -> Result<LastWins, E> {
        Ok(LastWins(Value::Null))
    }
    fn visit_some<D: Deserializer<'de>>(self, d: D) -> Result<LastWins, D::Error> {
        de::Deserialize::deserialize(d)
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<LastWins, A::Error> {
        let mut out = Vec::new();
        while let Some(LastWins(v)) = seq.next_element()? {
            out.push(v);
        }
        Ok(LastWins(Value::Sequence(out)))
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<LastWins, A::Error> {
        let mut out = Mapping::new();
        while let Some((LastWins(k), LastWins(v))) = map.next_entry()? {
            out.insert(k, v);
        }
        Ok(LastWins(Value::Mapping(out)))
    }
}

/// Parse `text` as Ansible does: a repeated key keeps its last value.
pub fn parse(text: &str) -> Result<Value, serde_yaml::Error> {
    let LastWins(v) = serde_yaml::from_str(text)?;
    Ok(v)
}

/// Read `repo/rel` as Ansible does. `Ok(None)` when the file is absent; an error
/// naming the file when it cannot be read or is not YAML.
pub fn read(repo: &Path, rel: &str) -> Result<Option<Value>, String> {
    let text = match std::fs::read_to_string(repo.join(rel)) {
        Ok(t) => t,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("{rel} cannot be read: {e}")),
    };
    parse(&text)
        .map(Some)
        .map_err(|e| format!("{rel} is not readable YAML: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_repeated_key_keeps_its_last_value_where_serde_yaml_refuses_it() {
        let text = "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: OLD\n  # BEGIN goatlite zagros\n  zagros:\n    site_prefix: ZAGROS\n    groups:\n    - suffix: INFRA\n";
        assert!(
            serde_yaml::from_str::<Value>(text).is_err(),
            "the strict read refuses it"
        );
        let v = parse(text).unwrap();
        let z = &v["netbird_acl_taxonomy"]["zagros"];
        assert_eq!(z["site_prefix"].as_str(), Some("ZAGROS"));
        assert_eq!(z["groups"][0]["suffix"].as_str(), Some("INFRA"));
    }

    #[test]
    fn a_file_without_repeats_reads_as_before() {
        let text = "a: 1\nb: [x, {c: true}]\nd: ~\n";
        assert_eq!(
            parse(text).unwrap(),
            serde_yaml::from_str::<Value>(text).unwrap()
        );
    }

    #[test]
    fn a_broken_file_is_an_error_that_names_it_and_a_missing_one_is_none() {
        let t = tempfile::tempdir().unwrap();
        std::fs::write(t.path().join("bad.yml"), "a: [1, 2\n").unwrap();
        let e = read(t.path(), "bad.yml").unwrap_err();
        assert!(e.starts_with("bad.yml is not readable YAML: "), "{e}");
        assert_eq!(read(t.path(), "absent.yml").unwrap(), None);
    }
}
