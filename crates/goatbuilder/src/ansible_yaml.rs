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
    /// A tagged value (`!unsafe x`, `!vault |`): serde_yaml gives it as an
    /// enum whose variant is the tag. `!unsafe` marks a value Ansible does not
    /// template: it is that value, read as Ansible reads it
    /// ([`goatbuilder::pins_table::ansible_tagged`]). Any other tag is kept
    /// with its value.
    fn visit_enum<A: de::EnumAccess<'de>>(self, data: A) -> Result<LastWins, A::Error> {
        use de::VariantAccess;
        let (tag, value): (String, A::Variant) = data.variant()?;
        let LastWins(inner) = value.newtype_variant()?;
        let name = tag.trim_start_matches('!');
        if name == "unsafe" {
            return Ok(LastWins(goatbuilder::pins_table::ansible_tagged(&inner)));
        }
        Ok(LastWins(Value::Tagged(Box::new(
            serde_yaml::value::TaggedValue {
                tag: serde_yaml::value::Tag::new(name),
                value: inner,
            },
        ))))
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

/// A group's vars as Ansible's `host_group_vars` plugin loads them from
/// `repo/ops/ansible/group_vars`: the first of `<group>`, `<group>.yml`,
/// `<group>.yaml` and `<group>.json` that exists, and nothing after it. A
/// directory is read whole: every file in it with no extension or a `.yml`,
/// `.yaml` or `.json` one, and every subdirectory whose name has no
/// extension, at any depth, in sorted order. Each file is read as [`parse`]
/// reads it; a later file's top-level key replaces an earlier one's. Hidden
/// names and names ending `~` are skipped. Nothing declared is an empty
/// mapping; a file or directory that cannot be read, a file that is not YAML,
/// or one that is not a mapping is an error that names it.
///
/// A file whose content is a vault (`$ANSIBLE_VAULT;`) is an error that ends
/// with [`VAULT_ENCRYPTED`].
pub fn group_vars(repo: &Path, group: &str) -> Result<Mapping, String> {
    Ok(merged(vars_by_file(repo, "group_vars", group)?))
}

/// The end of the error for a vars file that is vault-encrypted as a whole.
pub const VAULT_ENCRYPTED: &str = "is vault-encrypted";

/// The vars files of `name` under `repo/ops/ansible/<dir>` (`group_vars`, or
/// `host_vars` for a host's), in the order Ansible loads them, each as (its path relative
/// to `repo`, its variables), by the rules of [`group_vars`].
pub fn vars_by_file(repo: &Path, dir: &str, name: &str) -> Result<Vec<(String, Mapping)>, String> {
    let mut out = Vec::new();
    for f in vars_paths(repo, dir, name)? {
        let rel = f.strip_prefix(repo).unwrap_or(&f).display().to_string();
        let text = std::fs::read_to_string(&f).map_err(|e| format!("{rel} cannot be read: {e}"))?;
        if text.trim_start().starts_with("$ANSIBLE_VAULT;") {
            return Err(format!("{rel} {VAULT_ENCRYPTED}"));
        }
        match parse(&text).map_err(|e| format!("{rel} is not readable YAML: {e}"))? {
            Value::Mapping(m) => out.push((rel, m)),
            Value::Null => out.push((rel, Mapping::new())),
            _ => return Err(format!("{rel} is not a mapping of variables")),
        }
    }
    Ok(out)
}

/// The paths of the vars files [`vars_by_file`] reads, in its order.
pub fn vars_paths(repo: &Path, dir: &str, name: &str) -> Result<Vec<std::path::PathBuf>, String> {
    let base = repo.join("ops/ansible").join(dir);
    let mut files = Vec::new();
    for ext in ["", ".yml", ".yaml", ".json"] {
        let f = base.join(format!("{name}{ext}"));
        if f.is_dir() {
            vars_files(&f, &mut files)?;
            break;
        }
        if f.exists() {
            files.push(f);
            break;
        }
    }
    Ok(files)
}

fn merged(files: Vec<(String, Mapping)>) -> Mapping {
    let mut out = Mapping::new();
    for (_, m) in files {
        for (k, v) in m {
            out.insert(k, v);
        }
    }
    out
}

fn vars_files(dir: &Path, out: &mut Vec<std::path::PathBuf>) -> Result<(), String> {
    let rd =
        std::fs::read_dir(dir).map_err(|e| format!("{} cannot be read: {e}", dir.display()))?;
    let mut entries = Vec::new();
    for e in rd {
        entries.push(
            e.map_err(|e| format!("{} cannot be read: {e}", dir.display()))?
                .path(),
        );
    }
    entries.sort();
    for p in entries {
        let name = p
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        if name.starts_with('.') || name.ends_with('~') {
            continue;
        }
        let ext = p.extension().and_then(|x| x.to_str());
        if p.is_dir() {
            if ext.is_none() {
                vars_files(&p, out)?;
            }
        } else if matches!(ext, None | Some("yml" | "yaml" | "json")) {
            out.push(p);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_groups_vars_are_its_directory_when_it_has_one_and_never_also_its_file() {
        let t = tempfile::tempdir().unwrap();
        let gv = t.path().join("ops/ansible/group_vars");
        std::fs::create_dir_all(gv.join("site_hosts/nested")).unwrap();
        std::fs::create_dir_all(gv.join("site_hosts/sub.d")).unwrap();
        std::fs::write(gv.join("site_hosts.yml"), "a: file\nb: file\n").unwrap();
        std::fs::write(
            gv.join("site_hosts/vars.yml"),
            "b: vars\nc: one\nc: repeated\n",
        )
        .unwrap();
        std::fs::write(gv.join("site_hosts/z.json"), "{\"d\": true}").unwrap();
        std::fs::write(gv.join("site_hosts/nested/later"), "e: deep\n").unwrap();
        std::fs::write(gv.join("site_hosts/sub.d/x.yml"), "f: dotted\n").unwrap();
        std::fs::write(gv.join("site_hosts/.hidden.yml"), "a: hidden\n").unwrap();
        std::fs::write(gv.join("site_hosts/vars.yml~"), "a: backup\n").unwrap();
        std::fs::write(gv.join("site_hosts/notes.txt"), "a: text\n").unwrap();
        let m = group_vars(t.path(), "site_hosts").unwrap();
        assert_eq!(
            m.get("a"),
            None,
            "site_hosts.yml is not read beside site_hosts/"
        );
        assert_eq!(m.get("b").and_then(Value::as_str), Some("vars"));
        assert_eq!(m.get("c").and_then(Value::as_str), Some("repeated"));
        assert_eq!(m.get("d").and_then(Value::as_bool), Some(true));
        assert_eq!(m.get("e").and_then(Value::as_str), Some("deep"));
        assert_eq!(
            m.get("f"),
            None,
            "a subdirectory with an extension is not read"
        );
        assert!(group_vars(t.path(), "absent_hosts").unwrap().is_empty());
        std::fs::write(gv.join("site_hosts/broken.yml"), "a: [\n").unwrap();
        let err = group_vars(t.path(), "site_hosts").unwrap_err();
        assert!(err.contains("broken.yml is not readable YAML"), "{err}");
    }

    #[test]
    fn a_groups_vars_file_is_the_first_of_no_extension_yml_yaml_json() {
        let t = tempfile::tempdir().unwrap();
        let gv = t.path().join("ops/ansible/group_vars");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(gv.join("site_hosts.json"), "{\"a\": \"json\", \"j\": 1}").unwrap();
        std::fs::write(gv.join("site_hosts.yaml"), "a: yaml\ny: 1\n").unwrap();
        let m = group_vars(t.path(), "site_hosts").unwrap();
        assert_eq!(m.get("a").and_then(Value::as_str), Some("yaml"));
        assert_eq!(m.get("j"), None, "only the first file found is read");
        std::fs::write(gv.join("site_hosts.yml"), "a: yml\n").unwrap();
        let m = group_vars(t.path(), "site_hosts").unwrap();
        assert_eq!(m.get("a").and_then(Value::as_str), Some("yml"));
        assert_eq!(m.get("y"), None);
        std::fs::write(gv.join("site_hosts"), "a: bare\n").unwrap();
        let m = group_vars(t.path(), "site_hosts").unwrap();
        assert_eq!(m.get("a").and_then(Value::as_str), Some("bare"));
    }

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
    fn a_tagged_value_is_read_an_unsafe_string_as_its_string() {
        let v = parse(
            "a: !unsafe gamma\nb: !vault |\n  $ANSIBLE_VAULT;1.1;AES256\n  61626364\nc: plain\n",
        )
        .unwrap();
        assert_eq!(v["a"].as_str(), Some("gamma"));
        assert!(
            matches!(&v["b"], Value::Tagged(t) if t.tag == "vault"),
            "{:?}",
            v["b"]
        );
        assert_eq!(v["c"].as_str(), Some("plain"));
    }

    #[test]
    fn a_hosts_vars_are_read_as_a_groups_and_a_vault_file_is_an_error() {
        let t = tempfile::tempdir().unwrap();
        let hv = t.path().join("ops/ansible/host_vars");
        std::fs::create_dir_all(hv.join("node-1/sub")).unwrap();
        std::fs::write(hv.join("node-1.yml"), "a: file\n").unwrap();
        std::fs::write(hv.join("node-1/hub"), "a: dir\n").unwrap();
        std::fs::write(hv.join("node-1/sub/b.yaml"), "b: deep\n").unwrap();
        let m = merged(vars_by_file(t.path(), "host_vars", "node-1").unwrap());
        assert_eq!(m.get("a").and_then(Value::as_str), Some("dir"));
        assert_eq!(m.get("b").and_then(Value::as_str), Some("deep"));
        std::fs::write(
            hv.join("node-1/vault.yml"),
            "$ANSIBLE_VAULT;1.1;AES256\n6162\n",
        )
        .unwrap();
        let e = vars_by_file(t.path(), "host_vars", "node-1").unwrap_err();
        assert!(
            e.ends_with(&format!("host_vars/node-1/vault.yml {VAULT_ENCRYPTED}")),
            "{e}"
        );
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
