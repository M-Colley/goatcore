//! `goatbuilder endpoint-evidence verify <FILE>... --env <ENV> --extract <FILE>
//! --scope <SITE,...> --compromised-since <TIME>`: the evidence a machine
//! needs before it re-enrols in an eviction rebuild (ADR 1319 decision 6,
//! docs/design/phoenix-endpoints.md).
//!
//! Each file is a `goat-endpoint-evidence/v1` record, signed beside it with
//! `ssh-keygen -Y sign -n goat-endpoint-evidence` by a person on
//! `goatnet_rebuild_approvers` (`recorder`), for this eviction (`env`, `scope`,
//! `compromised_since`) and made after it, as every rebuild record is
//! (crate::rebuild_record). It names one machine of the extract and how it was
//! made clean:
//!
//! - `fresh_install`: installed from media whose SHA-256 is on
//!   `goatnet_known_good_media` (group_vars/all), after compromised_since.
//! - `tpm_quote`: a TPM 2.0 quote over measured-boot PCRs. Not built, so held.
//!
//! The verdict is `accepted` or `held` with the reason. The verb exits 0 only
//! when every record given is accepted; otherwise it refuses with GB-676.

use std::path::{Path, PathBuf};

use anyhow::Result;
use chrono::{DateTime, Utc};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

use crate::rebuild_record::{self, Bound, Kind};
use crate::{extract, Check, Report, EXIT_REFUSED};

pub const SCHEMA: &str = "goat-endpoint-verdicts/v1";
const REFUSED: &str = "GB-676";

pub struct Options<'a> {
    pub env: &'a str,
    pub files: &'a [PathBuf],
    pub extract: &'a Path,
    pub scope: &'a [String],
    pub compromised_since: &'a str,
    pub json: bool,
    pub table: Option<crate::output::ColorChoice>,
}

/// One record's verdict.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Verdict {
    pub file: String,
    /// `<kind>:<id>` of the machine, or empty when the record could not be read.
    pub element: String,
    pub accepted: bool,
    pub reason: String,
}

/// A key's value in a group's files, read in group_value's precedence,
/// highest first. A file that cannot be read or parsed, or a group directory
/// that cannot be listed, is an error: skipping it, as group_value does, could
/// fall through to an older value in a lower file.
fn group_value_strict(
    repo: &Path,
    group: &str,
    key: &str,
) -> Result<Option<serde_yaml::Value>, String> {
    let gv = repo.join("ops/ansible/group_vars");
    let mut files = vec![
        gv.join(format!("{group}.yml")),
        gv.join(format!("{group}.yaml")),
    ];
    // The group's directory is optional; one that is there and cannot be
    // listed, or an entry that cannot be read, refuses: a file it hides
    // could hold the value that overrides a lower one.
    let dir = gv.join(group);
    match std::fs::read_dir(&dir) {
        Ok(rd) => {
            let mut more = Vec::new();
            for e in rd {
                let p = e.map_err(|e| format!("{}: {e}", dir.display()))?.path();
                if p.extension().is_some_and(|x| x == "yml" || x == "yaml") {
                    more.push(p);
                }
            }
            more.sort();
            files.extend(more);
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("{}: {e}", dir.display())),
    }
    for f in files.iter().rev() {
        let t = match std::fs::read_to_string(f) {
            Ok(t) => t,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(format!("{}: {e}", f.display())),
        };
        let d: serde_yaml::Value =
            serde_yaml::from_str(&t).map_err(|e| format!("{} is not YAML: {e}", f.display()))?;
        if let Some(v) = d.get(key) {
            return Ok(Some(v.clone()));
        }
    }
    Ok(None)
}

/// The approvers of a site group: `goatnet_rebuild_approvers` in the group's
/// files, else group_vars/all's, as extract::approvers reads them, except
/// that a file that cannot be read or parsed refuses (GB-676).
fn site_approvers(repo: &Path, site_group: &str) -> Result<Vec<(String, String)>> {
    const KEY: &str = "goatnet_rebuild_approvers";
    let strict =
        |g: &str| group_value_strict(repo, g, KEY).map_err(|e| goat_errors::coded(REFUSED, e));
    let v = match strict(site_group)? {
        Some(v) => Some(v),
        None => strict("all")?,
    };
    extract::approvers_from(v, site_group)
}

/// The known-good media: `goatnet_known_good_media` in group_vars/all, each
/// `{name, sha256}`. The files are read in group_value's precedence, highest
/// first, and one that cannot be read or parsed is an error: skipping it
/// could fall through to an older list in a lower file.
pub fn known_good_media(repo: &Path) -> Result<Vec<(String, String)>, String> {
    let found = group_value_strict(repo, "all", "goatnet_known_good_media")?;
    let Some(v) = found else {
        return Ok(Vec::new());
    };
    let serde_yaml::Value::Sequence(list) = v else {
        return Err("goatnet_known_good_media is not a list of {name, sha256}".into());
    };
    list.iter()
        .map(|e| {
            let f = |k: &str| e.get(k).and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
            let (name, sha) = (f("name"), f("sha256"));
            if name.is_empty() || !rebuild_record::is_sha256(&sha) {
                Err(format!(
                    "goatnet_known_good_media holds an entry that is not {{name, sha256: <64 lowercase hex>}}: {}",
                    serde_yaml::to_string(e).unwrap_or_default().trim()
                ))
            } else {
                Ok((name, sha))
            }
        })
        .collect()
}

/// The machines the extract names, as `<kind>:<id>`: an extract entry keeps
/// its kind under `fields` (crate::extract::document), as the import reads it.
fn machines(extract: &Value) -> Vec<String> {
    extract["machines"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|m| {
                    let kind = m["fields"]["kind"].as_str().unwrap_or("").trim();
                    let id = m["id"].as_str().unwrap_or("").trim();
                    // An entry with no kind or no id names no machine; kept,
                    // it would match a record naming the empty element.
                    (!kind.is_empty() && !id.is_empty()).then(|| format!("{kind}:{id}"))
                })
                .collect()
        })
        .unwrap_or_default()
}

/// The verdict on one record, its signature already checked.
pub fn judge(
    s: &rebuild_record::Signed,
    extract_sha: &str,
    machines: &[String],
    media: &[(String, String)],
) -> (String, Result<String, String>) {
    let f = |k: &str| {
        s.body
            .get(k)
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string()
    };
    let element = format!(
        "{}:{}",
        s.body["element"]["kind"].as_str().unwrap_or(""),
        s.body["element"]["id"].as_str().unwrap_or("")
    );
    let verdict = (|| {
        if f("extract_sha256") != extract_sha {
            return Err(format!(
                "made for extract {:?}, not this one ({extract_sha})",
                f("extract_sha256")
            ));
        }
        if !machines.contains(&element) {
            return Err(format!("{element} is not a machine of the extract"));
        }
        match f("evidence").as_str() {
            "fresh_install" => {
                let sha = f("media_sha256");
                match media.iter().find(|(_, d)| *d == sha) {
                    Some((name, _)) => Ok(format!(
                        "freshly installed from {name} ({}…), recorded by {} at {}",
                        &sha[..12],
                        s.signer,
                        s.time
                    )),
                    None if media.is_empty() => Err(
                        "goatnet_known_good_media is empty: no installation media is known-good"
                            .into(),
                    ),
                    None => Err(format!(
                        "installed from media {sha:?}, which is not on goatnet_known_good_media"
                    )),
                }
            }
            "tpm_quote" => {
                Err("a TPM quote: attestation is not built, so the machine is held".into())
            }
            other => Err(format!(
                "evidence {other:?} is not fresh_install or tpm_quote"
            )),
        }
    })();
    (element, verdict)
}

fn sha256_hex(b: &[u8]) -> String {
    format!("{:x}", Sha256::digest(b))
}

/// Refuses (GB-676) an extract that is not authentic or not this eviction's,
/// before it decides which machines are eligible: it must be a site extract
/// read at the hub, signed beside it (`<extract>.sig`) by an approver of its
/// site in the extract's namespace over these exact bytes, as the import
/// verifies it, and signed for this eviction (mode, scope and
/// compromised_since), with its site in that scope.
fn authenticate(
    o: &Options,
    doc: &Value,
    site: &str,
    approvers: &[(String, String)],
    since: DateTime<Utc>,
) -> Result<()> {
    let refuse = |why: String| -> anyhow::Error {
        goat_errors::coded(REFUSED, format!("--extract {}: {why}", o.extract.display())).into()
    };
    let s = |k: &str| doc[k].as_str().unwrap_or("").trim().to_string();
    if s("schema") != extract::SCHEMA {
        return Err(refuse(format!(
            "its schema is {:?}, not {}",
            s("schema"),
            extract::SCHEMA
        )));
    }
    if s("source") != "hub" {
        return Err(refuse(format!(
            "it was read at {:?} (source {:?}): a site's own extract is evidence only (ADR 1237 D2); give the hub's",
            s("read_at"),
            s("source")
        )));
    }
    let signer = s("signer");
    if signer.is_empty() {
        return Err(refuse("it names no signer".into()));
    }
    let sig = PathBuf::from(format!("{}.sig", o.extract.display()));
    let allowed = extract::allowed_signers(approvers, extract::NAMESPACE);
    extract::verify_in(o.extract, &sig, &signer, &allowed, extract::NAMESPACE).map_err(|e| {
        refuse(format!(
            "it does not verify as signed by {signer} on goatnet_rebuild_approvers ({}): {e:#}",
            sig.display()
        ))
    })?;
    if s("mode") != "eviction" {
        return Err(refuse(format!(
            "it was signed for mode {:?}, not an eviction: endpoint evidence is for an eviction rebuild",
            s("mode")
        )));
    }
    let mut scope: Vec<String> = doc["scope"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(|x| x.trim().to_string())
                .collect()
        })
        .unwrap_or_default();
    scope.sort();
    scope.dedup();
    if scope != o.scope {
        return Err(refuse(format!(
            "it was signed for scope {scope:?}, not this eviction's {:?}",
            o.scope
        )));
    }
    if !scope.iter().any(|x| x == site) {
        return Err(refuse(format!(
            "its site {site} is not in the scope it was signed for ({scope:?})"
        )));
    }
    let signed_since =
        DateTime::parse_from_rfc3339(&s("compromised_since")).map(|t| t.with_timezone(&Utc));
    if signed_since != Ok(since) {
        return Err(refuse(format!(
            "it was signed for compromised_since {:?}, not this eviction's {since}",
            s("compromised_since")
        )));
    }
    Ok(())
}

/// Every verdict, in the order the files were given.
pub fn verdicts(repo: &Path, o: &Options, since: DateTime<Utc>) -> Result<Vec<Verdict>> {
    let bytes = std::fs::read(o.extract).map_err(|e| {
        goat_errors::coded("GB-242", format!("--extract {}: {e}", o.extract.display()))
    })?;
    let doc: Value = serde_json::from_slice(&bytes).map_err(|e| {
        goat_errors::coded(
            "GB-242",
            format!("--extract {} is not JSON: {e}", o.extract.display()),
        )
    })?;
    // The records are bound to --env; the extract must be that goatnet's.
    let goatnet = doc["goatnet"].as_str().unwrap_or("").trim();
    if goatnet != o.env {
        return Err(goat_errors::coded(
            "GB-242",
            format!(
                "--extract {} is goatnet {goatnet:?}, and this check is for {}: give that goatnet's extract",
                o.extract.display(),
                o.env
            ),
        )
        .into());
    }
    let extract_sha = sha256_hex(&bytes);
    let machines = machines(&doc);
    let media = known_good_media(repo).map_err(|e| goat_errors::coded(REFUSED, e))?;
    // The approvers of the extract's site, as the import reads them:
    // group_vars/<site>_hosts, else group_vars/all; an unreadable or
    // unparseable file refuses.
    let site = doc["site"].as_str().unwrap_or("").trim();
    if site.is_empty() {
        return Err(goat_errors::coded(
            "GB-242",
            format!(
                "--extract {} names no site: give the extract goatbuilder extract wrote",
                o.extract.display()
            ),
        )
        .into());
    }
    // The site names a group_vars directory, so it is a plain name: nothing
    // that could reach outside group_vars.
    if !site
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
        || !site.starts_with(|c: char| c.is_ascii_alphanumeric())
    {
        return Err(goat_errors::coded(
            "GB-242",
            format!(
                "--extract {} names site {site:?}, which is not a site name (letters, digits, '-' and '_'): give the extract goatbuilder extract wrote",
                o.extract.display()
            ),
        )
        .into());
    }
    let approvers = site_approvers(repo, &format!("{}_hosts", site.replace('-', "_")))?;
    // The extract decides which machines are eligible, so it is
    // authenticated, as the import verifies it, before it is used.
    authenticate(o, &doc, site, &approvers, since)?;
    let bound = Bound {
        env: o.env,
        scope: o.scope,
        since,
    };
    Ok(o.files
        .iter()
        .map(|f| {
            let file = f.display().to_string();
            match rebuild_record::read(f, Kind::Endpoint, &bound, &approvers) {
                Err(e) => Verdict {
                    file,
                    element: String::new(),
                    accepted: false,
                    reason: e,
                },
                Ok(s) => {
                    let (element, v) = judge(&s, &extract_sha, &machines, &media);
                    Verdict {
                        file,
                        element,
                        accepted: v.is_ok(),
                        reason: v.unwrap_or_else(|e| e),
                    }
                }
            }
        })
        .collect())
}

/// The `goat-endpoint-verdicts/v1` object, for the import's validation record.
pub fn document(env: &str, vs: &[Verdict]) -> Value {
    json!({
        "schema": SCHEMA,
        "env": env,
        "verdicts": vs.iter().map(|v| json!({
            "file": v.file,
            "element": v.element,
            "verdict": if v.accepted { "accepted" } else { "held" },
            "reason": v.reason,
        })).collect::<Vec<_>>(),
        "accepted": vs.iter().all(|v| v.accepted),
    })
}

fn refusal(vs: &[Verdict]) -> Option<anyhow::Error> {
    let held: Vec<String> = vs
        .iter()
        .filter(|v| !v.accepted)
        .map(|v| {
            if v.element.is_empty() {
                v.file.clone()
            } else {
                v.element.clone()
            }
        })
        .collect();
    (!held.is_empty()).then(|| {
        goat_errors::coded(
            REFUSED,
            format!(
                "{} of {} endpoint records did not hold, so those machines stay held: {}. In an eviction rebuild a machine re-enrols only on accepted evidence (ADR 1319 decision 6)",
                held.len(),
                vs.len(),
                held.join(", ")
            ),
        )
        .into()
    })
}

pub fn run(repo: &Path, o: &Options) -> Result<Report> {
    let since = DateTime::parse_from_rfc3339(o.compromised_since)
        .map_err(|e| {
            goat_errors::coded(
                "GB-242",
                format!(
                    "--compromised-since {:?} is not an RFC 3339 time: {e}",
                    o.compromised_since
                ),
            )
        })?
        .with_timezone(&Utc);
    let vs = verdicts(repo, o, since)?;
    if o.json {
        println!("{}", extract::canonical(&document(o.env, &vs))?);
    }
    let shown: Vec<Check> = if o.json {
        Vec::new()
    } else {
        vs.iter()
            .map(|v| Check {
                name: if v.element.is_empty() {
                    v.file.clone()
                } else {
                    v.element.clone()
                },
                ok: v.accepted,
                detail: v.reason.clone(),
                fix: None,
            })
            .collect()
    };
    match refusal(&vs) {
        None => Ok(Report::new("endpoint-evidence", shown, EXIT_REFUSED)),
        Some(e) => {
            if let (false, Some(color)) = (o.json, o.table) {
                let r = Report::new("endpoint-evidence", shown, EXIT_REFUSED);
                println!(
                    "{}",
                    crate::output::render(&r, crate::OutputFormat::Table, color)
                );
            }
            Err(e)
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;

    const SINCE: &str = "2026-01-01T00:00:00Z";
    const MEDIA: &str = "0f0e0d0c0b0a09080706050403020100f0e0d0c0b0a090807060504030201000";

    fn keygen(dir: &Path, name: &str) -> (PathBuf, String) {
        let k = dir.join(name);
        let st = std::process::Command::new("ssh-keygen")
            .args(["-q", "-t", "ed25519", "-N", "", "-C", name, "-f"])
            .arg(&k)
            .status()
            .unwrap();
        assert!(st.success());
        let public = std::fs::read_to_string(dir.join(format!("{name}.pub"))).unwrap();
        (k, public.trim().to_string())
    }

    fn signed(dir: &Path, name: &str, body: &Value, key: &Path) -> PathBuf {
        let f = dir.join(name);
        std::fs::write(&f, serde_json::to_vec(body).unwrap()).unwrap();
        let st = std::process::Command::new("ssh-keygen")
            .args(["-q", "-Y", "sign", "-n", Kind::Endpoint.namespace(), "-f"])
            .arg(key)
            .arg(&f)
            .status()
            .unwrap();
        assert!(st.success());
        f
    }

    /// A checkout with ana as the approver and one known-good image, and the
    /// extract `goatbuilder extract` writes for the zagros-b fixture rows
    /// (slot f00 and mesh peer pb1) in this eviction, signed by ana beside it.
    fn tree(ana: &Path, ana_pub: &str, media: &str) -> (tempfile::TempDir, PathBuf, String) {
        let t = tempfile::tempdir().unwrap();
        let w = |p: &str, s: &str| {
            let f = t.path().join(p);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, s).unwrap();
        };
        w(
            "ops/ansible/group_vars/all/vars.yml",
            &format!(
                "goatnet_rebuild_approvers:\n- handle: ana\n  ssh_key: \"{ana_pub}\"\n{media}"
            ),
        );
        let x = t.path().join("zagros-b.extract.json");
        let sha = write_extract(&x, &eviction_extract(), ana);
        (t, x, sha)
    }

    /// The fixture extract, as an eviction of zagros-b since SINCE.
    fn eviction_extract() -> Value {
        let mode = Box::leak(Box::new(extract::Mode::Eviction {
            scope: vec!["zagros-b".to_string()],
            compromised_since: SINCE.to_string(),
        }));
        let head = extract::Head {
            mode,
            ..extract::tests::head()
        };
        extract::document(&head, &extract::tests::rows()).unwrap()
    }

    /// Write `doc` canonically to `x`, sign it beside it as `<x>.sig` with
    /// `key` in the extract's namespace, and return its SHA-256.
    fn write_extract(x: &Path, doc: &Value, key: &Path) -> String {
        let bytes = extract::canonical(doc).unwrap().into_bytes();
        std::fs::write(x, &bytes).unwrap();
        let _ = std::fs::remove_file(format!("{}.sig", x.display()));
        let st = std::process::Command::new("ssh-keygen")
            .args(["-q", "-Y", "sign", "-n", extract::NAMESPACE, "-f"])
            .arg(key)
            .arg(x)
            .status()
            .unwrap();
        assert!(st.success());
        sha256_hex(&bytes)
    }

    fn media_list() -> String {
        format!(
            "goatnet_known_good_media:\n- name: ubuntu-24.04.3-desktop-amd64\n  sha256: {MEDIA}\n"
        )
    }

    fn record(extract_sha: &str, id: &str, evidence: &str, media: &str) -> Value {
        json!({"schema": "goat-endpoint-evidence/v1", "env": "zagros", "scope": ["zagros-b"],
               "compromised_since": SINCE, "recorder": "ana", "time": "2026-02-01T00:00:00Z",
               "extract_sha256": extract_sha, "element": {"kind": "slot", "id": id},
               "evidence": evidence, "media_sha256": media,
               "device": {"name": "ana-laptop", "model": "example 14"}})
    }

    fn opts<'a>(files: &'a [PathBuf], extract: &'a Path) -> Options<'a> {
        Options {
            env: "zagros",
            files,
            extract,
            scope: Box::leak(vec!["zagros-b".to_string()].into_boxed_slice()),
            compromised_since: SINCE,
            json: false,
            table: None,
        }
    }

    fn since() -> DateTime<Utc> {
        DateTime::parse_from_rfc3339(SINCE)
            .unwrap()
            .with_timezone(&Utc)
    }

    /// A fresh install from listed media, recorded by an approver for this
    /// eviction and this extract, is accepted; each departure is held with
    /// its reason.
    #[test]
    fn a_fresh_install_from_known_good_media_is_accepted_and_the_rest_held() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, sha) = tree(&ana, &ana_pub, &media_list());
        let other = "1".repeat(64);
        let files = vec![
            signed(
                d.path(),
                "ok.json",
                &record(&sha, "f00", "fresh_install", MEDIA),
                &ana,
            ),
            signed(
                d.path(),
                "media.json",
                &record(&sha, "f00", "fresh_install", &other),
                &ana,
            ),
            signed(
                d.path(),
                "extract.json",
                &record(&other, "f00", "fresh_install", MEDIA),
                &ana,
            ),
            signed(
                d.path(),
                "stranger.json",
                &record(&sha, "f09", "fresh_install", MEDIA),
                &ana,
            ),
            signed(
                d.path(),
                "tpm.json",
                &record(&sha, "f00", "tpm_quote", ""),
                &ana,
            ),
            signed(
                d.path(),
                "kind.json",
                &record(&sha, "f00", "said_so", MEDIA),
                &ana,
            ),
        ];
        let vs = verdicts(t.path(), &opts(&files, &x), since()).unwrap();
        let got: Vec<(bool, &str)> = vs.iter().map(|v| (v.accepted, v.reason.as_str())).collect();
        assert!(
            got[0].0
                && got[0]
                    .1
                    .starts_with("freshly installed from ubuntu-24.04.3-desktop-amd64"),
            "{got:?}"
        );
        for (i, want) in [
            (1, "not on goatnet_known_good_media"),
            (2, "not this one"),
            (3, "is not a machine of the extract"),
            (4, "attestation is not built"),
            (5, "is not fresh_install or tpm_quote"),
        ] {
            assert!(
                !got[i].0 && got[i].1.contains(want),
                "{i}: want {want}: {got:?}"
            );
        }
        assert_eq!(vs[0].element, "slot:f00");
        let e = refusal(&vs).unwrap();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>().unwrap().code,
            "GB-676"
        );
        assert!(refusal(&vs[..1]).is_none());
        let doc = document("zagros", &vs[..1]);
        assert_eq!(doc["accepted"], true);
        assert_eq!(doc["verdicts"][0]["verdict"], "accepted");
    }

    /// The record must be signed by an approver for this eviction: the shared
    /// reader refuses another scope, and an unsigned file.
    #[test]
    fn a_record_for_another_eviction_or_unsigned_is_held() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, sha) = tree(&ana, &ana_pub, &media_list());
        let mut body = record(&sha, "f00", "fresh_install", MEDIA);
        body["scope"] = json!(["zagros", "other"]);
        let scoped = signed(d.path(), "scope.json", &body, &ana);
        let unsigned = d.path().join("unsigned.json");
        std::fs::write(
            &unsigned,
            serde_json::to_vec(&record(&sha, "f00", "fresh_install", MEDIA)).unwrap(),
        )
        .unwrap();
        let files = [scoped, unsigned];
        let vs = verdicts(t.path(), &opts(&files, &x), since()).unwrap();
        assert!(vs[0].reason.contains("not this eviction's"), "{vs:?}");
        assert!(vs[1].reason.contains("no signature beside it"), "{vs:?}");
        assert!(vs.iter().all(|v| !v.accepted && v.element.is_empty()));
    }

    /// A mesh peer of the extract is a machine too, and the approvers are
    /// read from the extract's site group before group_vars/all.
    #[test]
    fn a_mesh_peer_counts_and_the_sites_approvers_are_read() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, sha) = tree(&ana, &ana_pub, &media_list());
        let (bo, bo_pub) = keygen(d.path(), "bo");
        std::fs::create_dir_all(t.path().join("ops/ansible/group_vars/zagros_b_hosts")).unwrap();
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
            format!("goatnet_rebuild_approvers:\n- handle: ana\n  ssh_key: \"{bo_pub}\"\n"),
        )
        .unwrap();
        // The site group lists bo, so bo signs its extract.
        write_extract(&x, &eviction_extract(), &bo);
        let mut peer = record(&sha, "pb1", "fresh_install", MEDIA);
        peer["element"]["kind"] = json!("mesh_peer");
        let files = [
            signed(d.path(), "peer.json", &peer, &bo),
            signed(
                d.path(),
                "all.json",
                &record(&sha, "f00", "fresh_install", MEDIA),
                &ana,
            ),
        ];
        let vs = verdicts(t.path(), &opts(&files, &x), since()).unwrap();
        assert!(vs[0].accepted && vs[0].element == "mesh_peer:pb1", "{vs:?}");
        assert!(
            !vs[1].accepted && vs[1].element.is_empty(),
            "group_vars/all's key was used over the site's: {vs:?}"
        );
    }

    /// An extract's site names a group_vars directory, so anything but a
    /// plain site name is refused before any group_vars is read.
    #[test]
    fn an_extract_whose_site_is_not_a_plain_name_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, _) = tree(&ana, &ana_pub, &media_list());
        for (i, site) in ["../all", "/tmp/x", "zagros/b", ".hidden", "-x"]
            .into_iter()
            .enumerate()
        {
            let mut doc: Value = serde_json::from_slice(&std::fs::read(&x).unwrap()).unwrap();
            doc["site"] = json!(site);
            let bytes = extract::canonical(&doc).unwrap().into_bytes();
            std::fs::write(&x, &bytes).unwrap();
            let files = [signed(
                d.path(),
                &format!("ok{i}.json"),
                &record(&sha256_hex(&bytes), "f00", "fresh_install", MEDIA),
                &ana,
            )];
            let e = verdicts(t.path(), &opts(&files, &x), since()).unwrap_err();
            assert!(
                format!("{e:#}").contains("not a site name"),
                "{site}: {e:#}"
            );
        }
    }

    /// A higher-precedence group_vars/all file that cannot be parsed refuses
    /// the check; it never falls through to an older list in a lower file.
    #[test]
    fn a_malformed_media_file_refuses_rather_than_falling_through() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, sha) = tree(&ana, &ana_pub, &media_list());
        std::fs::write(
            t.path().join("ops/ansible/group_vars/all/zz-media.yml"),
            "goatnet_known_good_media: [\n",
        )
        .unwrap();
        let files = [signed(
            d.path(),
            "ok.json",
            &record(&sha, "f00", "fresh_install", MEDIA),
            &ana,
        )];
        let e = verdicts(t.path(), &opts(&files, &x), since()).unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>().unwrap().code,
            "GB-676",
            "{e:#}"
        );
    }

    /// A higher-precedence site approver file that cannot be parsed refuses
    /// the check; it never falls through to an older list in a lower file.
    /// A valid replacement list authorizes only its own keys.
    #[test]
    fn a_malformed_site_approver_file_refuses_rather_than_falling_through() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, sha) = tree(&ana, &ana_pub, &media_list());
        let (bo, bo_pub) = keygen(d.path(), "bo");
        let site = t.path().join("ops/ansible/group_vars/zagros_b_hosts");
        std::fs::create_dir_all(&site).unwrap();
        std::fs::write(
            site.join("vars.yml"),
            format!("goatnet_rebuild_approvers:\n- handle: ana\n  ssh_key: \"{ana_pub}\"\n"),
        )
        .unwrap();
        std::fs::write(
            site.join("zz-approvers.yml"),
            "goatnet_rebuild_approvers: [\n",
        )
        .unwrap();
        let old = signed(
            d.path(),
            "old.json",
            &record(&sha, "f00", "fresh_install", MEDIA),
            &ana,
        );
        let e = verdicts(t.path(), &opts(std::slice::from_ref(&old), &x), since()).unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>().unwrap().code,
            "GB-676",
            "{e:#}"
        );
        assert!(format!("{e:#}").contains("zz-approvers.yml"), "{e:#}");
        std::fs::write(
            site.join("zz-approvers.yml"),
            format!("goatnet_rebuild_approvers:\n- handle: ana\n  ssh_key: \"{bo_pub}\"\n"),
        )
        .unwrap();
        write_extract(&x, &eviction_extract(), &bo);
        let new = signed(
            d.path(),
            "new.json",
            &record(&sha, "f00", "fresh_install", MEDIA),
            &bo,
        );
        let vs = verdicts(t.path(), &opts(&[old, new], &x), since()).unwrap();
        assert!(!vs[0].accepted, "the replaced key passed: {vs:?}");
        assert!(vs[1].accepted, "{vs:?}");
    }

    /// An extract of another goatnet is refused before its machines are read.
    #[test]
    fn an_extract_of_another_goatnet_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, _) = tree(&ana, &ana_pub, &media_list());
        let mut doc: Value = serde_json::from_slice(&std::fs::read(&x).unwrap()).unwrap();
        doc["goatnet"] = json!("other");
        let bytes = extract::canonical(&doc).unwrap().into_bytes();
        std::fs::write(&x, &bytes).unwrap();
        let files = [signed(
            d.path(),
            "ok.json",
            &record(&sha256_hex(&bytes), "f00", "fresh_install", MEDIA),
            &ana,
        )];
        let e = verdicts(t.path(), &opts(&files, &x), since()).unwrap_err();
        assert!(format!("{e:#}").contains("is goatnet \"other\""), "{e:#}");
    }

    /// An extract entry with no kind or no id names no machine, so a record
    /// naming the empty element is not a machine of the extract.
    #[test]
    fn an_entry_with_no_kind_or_id_names_no_machine() {
        let x = json!({"machines": [{"id": "", "fields": {}}, {"id": "f00", "fields": {}},
                                    {"id": "", "fields": {"kind": "slot"}},
                                    {"id": "f01", "fields": {"kind": "slot"}}]});
        assert_eq!(machines(&x), vec!["slot:f01".to_string()]);
    }

    /// No known-good media means no fresh install can be accepted; a
    /// malformed list refuses outright.
    #[test]
    fn the_media_list_is_required_and_checked() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, sha) = tree(&ana, &ana_pub, "");
        let files = [signed(
            d.path(),
            "ok.json",
            &record(&sha, "f00", "fresh_install", MEDIA),
            &ana,
        )];
        let vs = verdicts(t.path(), &opts(&files, &x), since()).unwrap();
        assert!(
            vs[0].reason.contains("goatnet_known_good_media is empty"),
            "{vs:?}"
        );
        let (t, x, _) = tree(
            &ana,
            &ana_pub,
            "goatnet_known_good_media:\n- name: x\n  sha256: ABC\n",
        );
        let e = verdicts(t.path(), &opts(&files, &x), since()).unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>().unwrap().code,
            "GB-676"
        );
    }

    /// The extract is authenticated before it decides anything: it must be
    /// signed beside it by an approver of its site, in the extract's
    /// namespace, over these exact bytes. A record that matches a replacement
    /// extract is not accepted on that extract's word.
    #[test]
    fn an_extract_not_signed_by_an_approver_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (mallory, _) = keygen(d.path(), "mallory");
        let (t, x, _) = tree(&ana, &ana_pub, &media_list());
        let sig = PathBuf::from(format!("{}.sig", x.display()));
        // A machine the authentic extract does not hold.
        let mut doc = eviction_extract();
        doc["machines"]
            .as_array_mut()
            .unwrap()
            .push(json!({"kind": "slot", "id": "f99", "fields": {"kind": "slot"}}));
        type Make<'a> = Box<dyn Fn() -> String + 'a>;
        let cases: [(&str, Make); 3] = [
            (
                "unsigned",
                Box::new(|| {
                    let sha = write_extract(&x, &doc, &ana);
                    std::fs::remove_file(&sig).unwrap();
                    sha
                }),
            ),
            (
                "signed by someone not on the list",
                Box::new(|| write_extract(&x, &doc, &mallory)),
            ),
            (
                "changed after it was signed",
                Box::new(|| {
                    write_extract(&x, &eviction_extract(), &ana);
                    let bytes = extract::canonical(&doc).unwrap().into_bytes();
                    std::fs::write(&x, &bytes).unwrap();
                    sha256_hex(&bytes)
                }),
            ),
        ];
        for (what, make) in cases {
            let sha = make();
            let files = [signed(
                d.path(),
                &format!("{}.json", what.replace(' ', "-")),
                &record(&sha, "f99", "fresh_install", MEDIA),
                &ana,
            )];
            let e = verdicts(t.path(), &opts(&files, &x), since())
                .expect_err(&format!("an extract {what} decided a verdict"));
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>().unwrap().code,
                "GB-676",
                "{what}: {e:#}"
            );
            assert!(
                format!("{e:#}").contains("does not verify"),
                "{what}: {e:#}"
            );
        }
    }

    /// A signed extract counts only for the eviction it was signed for: a
    /// hygiene extract, a site's own extract, or one signed for another
    /// scope or start time is refused.
    #[test]
    fn a_signed_extract_of_another_mode_source_or_eviction_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, _) = tree(&ana, &ana_pub, &media_list());
        // What is changed, how, and what the refusal names.
        type Edit = (&'static str, fn(&mut Value), &'static str);
        let edits: [Edit; 5] = [
            (
                "hygiene",
                |v| {
                    v["mode"] = json!("hygiene");
                    let o = v.as_object_mut().unwrap();
                    o.remove("scope");
                    o.remove("compromised_since");
                },
                "not an eviction",
            ),
            ("site source", |v| v["source"] = json!("site"), "read at"),
            (
                "other scope",
                |v| v["scope"] = json!(["zagros-b", "zagros-c"]),
                "scope",
            ),
            (
                "other start",
                |v| v["compromised_since"] = json!("2025-06-01T00:00:00Z"),
                "compromised_since",
            ),
            (
                "other schema",
                |v| v["schema"] = json!("goat-site-extract/v0"),
                "schema",
            ),
        ];
        for (what, edit, says) in edits {
            let mut doc = eviction_extract();
            edit(&mut doc);
            let sha = write_extract(&x, &doc, &ana);
            let files = [signed(
                d.path(),
                &format!("{}.json", what.replace(' ', "-")),
                &record(&sha, "f00", "fresh_install", MEDIA),
                &ana,
            )];
            let e = verdicts(t.path(), &opts(&files, &x), since())
                .expect_err(&format!("a {what} extract decided a verdict"));
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>().unwrap().code,
                "GB-676",
                "{what}: {e:#}"
            );
            assert!(format!("{e:#}").contains(says), "{what}: {e:#}");
        }
    }

    /// A group directory that is there but cannot be listed refuses the
    /// check; it never falls through to the group's .yml file.
    #[test]
    fn a_group_directory_that_cannot_be_listed_refuses() {
        let d = tempfile::tempdir().unwrap();
        let (ana, ana_pub) = keygen(d.path(), "ana");
        let (t, x, sha) = tree(&ana, &ana_pub, &media_list());
        let gv = t.path().join("ops/ansible/group_vars");
        // zagros_b_hosts is a file, so listing it as a directory fails.
        std::fs::write(gv.join("zagros_b_hosts"), "").unwrap();
        std::fs::write(
            gv.join("zagros_b_hosts.yml"),
            format!("goatnet_rebuild_approvers:\n- handle: ana\n  ssh_key: \"{ana_pub}\"\n"),
        )
        .unwrap();
        let files = [signed(
            d.path(),
            "ok.json",
            &record(&sha, "f00", "fresh_install", MEDIA),
            &ana,
        )];
        let e = verdicts(t.path(), &opts(&files, &x), since()).unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>().unwrap().code,
            "GB-676",
            "{e:#}"
        );
        assert!(format!("{e:#}").contains("zagros_b_hosts"), "{e:#}");
    }
}
