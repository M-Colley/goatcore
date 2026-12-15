//! Where the user-space half gets a cgroup's SPIFFE ID.
//!
//! The design's source is the site's SPIRE agent, through its Delegated
//! Identity API, shared with `goat-edr`'s resolver (stage 2, designed, not
//! built). Until then the sensor reads a file: cgroup path prefixes and the
//! SPIFFE ID each one runs as. The differential-test harness writes that file
//! for the cgroups it creates.

use std::path::Path;

use anyhow::{bail, Context, Result};
use serde::Deserialize;

/// Answers "which SPIFFE ID does this cgroup run as".
pub trait SpiffeSource {
    /// `cgroup` is the cgroup's path below the cgroup v2 root, without a
    /// leading slash, e.g. `system.slice/docker-<id>.scope`.
    fn spiffe_id(&self, cgroup: &str) -> Option<String>;
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Entry {
    /// A cgroup path below the root; it matches itself and every cgroup below it.
    cgroup: String,
    spiffe_id: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct FileDoc {
    entries: Vec<Entry>,
}

/// Whether `id` is `spiffe://<trust domain>` with an optional path, and a
/// trust domain that is not empty.
pub fn is_spiffe_id(id: &str) -> bool {
    id.strip_prefix("spiffe://")
        .and_then(|rest| rest.split('/').next())
        .is_some_and(|domain| !domain.is_empty())
}

/// The file source: `{"entries": [{"cgroup": "...", "spiffe_id": "spiffe://..."}]}`.
/// The longest matching cgroup path wins.
#[derive(Debug, Default)]
pub struct FileSource {
    entries: Vec<(String, String)>,
}

impl FileSource {
    pub fn parse(text: &str) -> Result<FileSource> {
        let doc: FileDoc = serde_json::from_str(text).context("not a SPIFFE map document")?;
        let mut entries = Vec::new();
        for e in doc.entries {
            let cg = e.cgroup.trim_matches('/').to_string();
            if cg.is_empty() {
                bail!("an entry names the cgroup root; name a cgroup below it");
            }
            if !is_spiffe_id(&e.spiffe_id) {
                bail!("entry for {cg}: {:?} is not a SPIFFE ID", e.spiffe_id);
            }
            if e.spiffe_id.len() > goat_edr_sensor_common::SPIFFE_ID_MAX {
                bail!(
                    "entry for {cg}: the SPIFFE ID is {} bytes; the kernel map holds {}",
                    e.spiffe_id.len(),
                    goat_edr_sensor_common::SPIFFE_ID_MAX
                );
            }
            entries.push((cg, e.spiffe_id));
        }
        entries.sort_by_key(|e| std::cmp::Reverse(e.0.len()));
        Ok(FileSource { entries })
    }

    pub fn load(path: &Path) -> Result<FileSource> {
        let text =
            std::fs::read_to_string(path).with_context(|| format!("read {}", path.display()))?;
        FileSource::parse(&text).with_context(|| format!("{}", path.display()))
    }
}

impl SpiffeSource for FileSource {
    fn spiffe_id(&self, cgroup: &str) -> Option<String> {
        let cg = cgroup.trim_matches('/');
        self.entries
            .iter()
            .find(|(p, _)| {
                cg == p
                    || cg
                        .strip_prefix(p.as_str())
                        .is_some_and(|r| r.starts_with('/'))
            })
            .map(|(_, id)| id.clone())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const DOC: &str = r#"{"entries": [
        {"cgroup": "goat.slice", "spiffe_id": "spiffe://zagros.example/host"},
        {"cgroup": "/goat.slice/portal.service/", "spiffe_id": "spiffe://zagros.example/portal"}
    ]}"#;

    #[test]
    fn the_longest_matching_cgroup_path_wins() {
        let s = FileSource::parse(DOC).unwrap();
        assert_eq!(
            s.spiffe_id("goat.slice/portal.service").as_deref(),
            Some("spiffe://zagros.example/portal")
        );
        assert_eq!(
            s.spiffe_id("goat.slice/portal.service/worker").as_deref(),
            Some("spiffe://zagros.example/portal")
        );
        assert_eq!(
            s.spiffe_id("goat.slice/other.service").as_deref(),
            Some("spiffe://zagros.example/host")
        );
    }

    #[test]
    fn a_spiffe_id_needs_a_trust_domain() {
        assert!(is_spiffe_id("spiffe://zagros.example/portal"));
        assert!(is_spiffe_id("spiffe://zagros.example"));
        assert!(!is_spiffe_id("spiffe:///portal"));
        assert!(!is_spiffe_id("spiffe://"));
        assert!(!is_spiffe_id("https://zagros.example/portal"));
    }

    #[test]
    fn a_path_that_only_shares_a_prefix_of_characters_does_not_match() {
        let s = FileSource::parse(DOC).unwrap();
        assert_eq!(s.spiffe_id("goat.slice2/x"), None);
        assert_eq!(s.spiffe_id("system.slice"), None);
    }

    #[test]
    fn an_entry_that_is_not_a_spiffe_id_is_too_long_or_names_the_root_is_refused() {
        assert!(
            FileSource::parse(r#"{"entries":[{"cgroup":"a","spiffe_id":"https://x"}]}"#).is_err()
        );
        assert!(
            FileSource::parse(r#"{"entries":[{"cgroup":"/","spiffe_id":"spiffe://x"}]}"#).is_err()
        );
        assert!(FileSource::parse(r#"{"entries":[],"extra":1}"#).is_err());
        assert!(
            FileSource::parse(r#"{"entries":[{"cgroup":"a","spiffe_id":"spiffe:///portal"}]}"#)
                .is_err(),
            "no trust domain"
        );
        assert!(
            FileSource::parse(r#"{"entries":[{"cgroup":"a","spiffe_id":"spiffe://"}]}"#).is_err()
        );
        let long = format!(
            "spiffe://x/{}",
            "a".repeat(goat_edr_sensor_common::SPIFFE_ID_MAX)
        );
        let doc = format!(r#"{{"entries":[{{"cgroup":"a","spiffe_id":"{long}"}}]}}"#);
        let e = FileSource::parse(&doc).unwrap_err().to_string();
        assert!(e.contains("the kernel map holds"), "{e}");
    }
}
