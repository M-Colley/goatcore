//! `goatbuilder extract <env> --site <site> --signer HANDLE --key PATH`: one
//! site's people, machines and processes as a signed `goat-site-extract/v1`
//! file, the only thing a rebuilt site carries over (ADR 1237 D1/D2,
//! docs/design/phoenix-site-extract.md).
//!
//! The verb names the hub from the site's group_vars (`goatnet_hub_site`, else
//! group_vars/all's) and runs `ops/ansible/site-extract.yml` at the hub's
//! group: one read-only transaction per store, named columns only
//! (files/site-extract/*.sql), rows written to a private directory on this
//! machine. With `--at-site` it reads the site's own stores instead and the
//! file says `"source": "site"`: evidence only for the import (ADR 1237 D2).
//! It then writes `<site>-<UTC time>.extract.json` in canonical bytes (RFC
//! 8785) and signs it with `ssh-keygen -Y sign -n goat-site-extract` and the
//! signer's hardware key, checked back against the goatnet's
//! `goatnet_rebuild_approvers` before the verb reports it written.
//!
//! Refused before anything runs: an undeclared environment or site (GB-241,
//! GB-247), a site that names no hub an inventory group is (GB-646), and a
//! signer not on `goatnet_rebuild_approvers`, a key that is not theirs or not a
//! hardware key (GB-652). Refused after the read, writing nothing (GB-651):
//! a goatnet where any live mesh peer has no `goat_peer_provenance` row, named
//! with the fix, and in a goatnet of one site (no Spock node) any site but the
//! hub, whose extract carries every peer (docs/design/phoenix-provenance.md §3).

use std::path::{Path, PathBuf};

use anyhow::Result;
use serde_json::{json, Map, Value};

use crate::config;
use crate::drift;
use crate::standup::{sh_quote, sh_word};
use crate::{Check, Report, EXIT_REFUSED};

pub const SCHEMA: &str = "goat-site-extract/v1";
pub const NAMESPACE: &str = "goat-site-extract";
/// The key types a signer may use: the FIDO2 types goatbuilder already takes
/// for an image's authorized keys (authorized_keys.rs).
pub(crate) const SK_TYPES: &[&str] = &[
    "sk-ssh-ed25519@openssh.com",
    "sk-ecdsa-sha2-nistp256@openssh.com",
];

/// Whether a public key line is one of the FIDO2 types a signer may use.
pub(crate) fn hardware_key(line: &str) -> bool {
    key_words(line).is_some_and(|(t, _)| SK_TYPES.contains(&t.as_str()))
}

pub struct Options<'a> {
    pub env: &'a str,
    pub site: &'a str,
    pub signer: &'a str,
    pub key: &'a Path,
    pub out: Option<&'a Path>,
    pub at_site: bool,
    pub via: &'a str,
    pub dry_run: bool,
    /// `hygiene` or `eviction` (ADR 1319 decision 1); signed into the file.
    pub mode: &'a str,
    /// For an eviction: the sites presumed compromised.
    pub scope: &'a [String],
    /// For an eviction: the earliest time the compromise is presumed to have begun (RFC 3339).
    pub compromised_since: Option<&'a str>,
}

/// The rebuild's mode, as the extract signs it (ADR 1319 decision 1).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Mode {
    Hygiene,
    /// `scope` sorted and unique; `compromised_since` in UTC, `YYYY-MM-DDTHH:MM:SSZ`.
    Eviction {
        scope: Vec<String>,
        compromised_since: String,
    },
}

impl Mode {
    /// The fields the document carries for this mode.
    fn fields(&self) -> Vec<(&'static str, Value)> {
        match self {
            Mode::Hygiene => vec![("mode", json!("hygiene"))],
            Mode::Eviction {
                scope,
                compromised_since,
            } => vec![
                ("mode", json!("eviction")),
                ("scope", json!(scope)),
                ("compromised_since", json!(compromised_since)),
            ],
        }
    }
}

/// The mode a run asks for, refused (GB-672) when it cannot be signed: no mode or
/// another word, an eviction with no scope or no start time or one whose scope
/// leaves out the site being rebuilt or names a site the goatnet does not
/// declare, and a hygiene run given either.
fn mode_of(o: &Options, known_sites: &[String]) -> Result<Mode> {
    let refuse = |why: String| Err(coded("GB-672", why));
    match o.mode {
        "hygiene" => {
            if !o.scope.is_empty() || o.compromised_since.is_some() {
                return refuse("a hygiene rebuild presumes no compromise: --scope and --compromised-since belong to --mode eviction".into());
            }
            Ok(Mode::Hygiene)
        }
        "eviction" => {
            let mut scope: Vec<String> = o
                .scope
                .iter()
                .map(|x| x.trim().to_string())
                .filter(|x| !x.is_empty())
                .collect();
            scope.sort();
            scope.dedup();
            if scope.is_empty() {
                return refuse("--mode eviction needs --scope: the sites presumed compromised (ADR 1319 decision 1)".into());
            }
            if !scope.iter().any(|x| x == o.site) {
                return refuse(format!("--scope {} leaves out {}, the site being rebuilt: an eviction rebuild is of a site presumed compromised", scope.join(","), o.site));
            }
            if let Some(unknown) = scope.iter().find(|x| !known_sites.iter().any(|k| k == *x)) {
                return refuse(format!(
                    "--scope names {unknown}, which this goatnet does not declare (declared: {})",
                    known_sites.join(", ")
                ));
            }
            let Some(since) = o.compromised_since else {
                return refuse("--mode eviction needs --compromised-since: the earliest time the compromise is presumed to have begun, RFC 3339".into());
            };
            let t = chrono::DateTime::parse_from_rfc3339(since.trim()).map_err(|e| {
                coded(
                    "GB-672",
                    format!("--compromised-since {since}: not an RFC 3339 time ({e})"),
                )
            })?;
            Ok(Mode::Eviction {
                scope,
                compromised_since: t
                    .with_timezone(&chrono::Utc)
                    .format("%Y-%m-%dT%H:%M:%SZ")
                    .to_string(),
            })
        }
        other => refuse(format!(
            "--mode {other}: a rebuild is hygiene or eviction (ADR 1319 decision 1)"
        )),
    }
}

/// What the verb decided before reading anything.
#[derive(Debug)]
pub struct Plan {
    /// The extracted site's Spock node name.
    pub node: String,
    /// The hub's Spock node name (goatnet_hub_site).
    pub hub: String,
    /// The inventory group read at: the hub's, or with --at-site the site's.
    pub read_group: String,
    /// The site id of the site read at.
    pub read_at: String,
    /// The signer's public key, as listed in goatnet_rebuild_approvers.
    pub signer_key: String,
    /// Every approver, as an allowed-signers file for ssh-keygen -Y verify.
    pub allowed_signers: String,
    /// The play's command, with `{dest}` where the rows directory goes.
    pub cmd: String,
    /// The rebuild's mode, signed into the file.
    pub mode: Mode,
    /// Each site's Spock node name and its site id, from group_vars: how a
    /// site a store recorded by node name is reported (`site_field`).
    pub sites: Vec<(String, String)>,
}

pub(crate) fn coded(code: &str, what: String) -> anyhow::Error {
    goat_errors::coded(code, what).into()
}

pub(crate) fn row(name: &str, ok: bool, detail: String) -> Check {
    Check {
        name: name.to_string(),
        ok,
        detail,
        fix: None,
    }
}

fn declared(repo: &Path, o: &Options) -> Result<Vec<String>> {
    let cfg = config::load(&repo.join("ops/goatbuilder/goatbuilder.yaml"))?;
    let Some(env) = cfg.environments.iter().find(|e| e.name == o.env) else {
        return Err(coded(
            "GB-241",
            format!(
                "unknown environment \"{}\"; declared: {:?}",
                o.env,
                cfg.environments
                    .iter()
                    .map(|e| e.name.as_str())
                    .collect::<Vec<_>>()
            ),
        ));
    };
    if !env.sites.is_empty() && !env.sites.iter().any(|s| s.name == o.site) {
        return Err(coded(
            "GB-247",
            format!(
                "site '{}' is not declared for environment '{}' (declared: {})",
                o.site,
                o.env,
                env.sites
                    .iter()
                    .map(|s| s.name.as_str())
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        ));
    }
    Ok(env.sites.iter().map(|s| s.name.clone()).collect())
}

/// The endings `-<id>` of the goatnet's other site ids that end in `-<site>`:
/// their OAuth clients end in `-<site>` too, and are not the site's. The ids are
/// the environment's declared sites and each `<group>_hosts` group_vars
/// directory's `site_id` (else the group name with `-` for `_`).
/// The goatnet's site ids: the environment's declared sites and each
/// `<group>_hosts` group_vars directory's `site_id` (else the group name with
/// `-` for `_`), sorted.
fn site_ids(repo: &Path, declared: &[String]) -> Vec<String> {
    let mut ids: std::collections::BTreeSet<String> = declared.iter().cloned().collect();
    if let Ok(dirs) = std::fs::read_dir(repo.join("ops/ansible/group_vars")) {
        for d in dirs.flatten() {
            let name = d.file_name().to_string_lossy().to_string();
            if let Some(stem) = name.strip_suffix("_hosts") {
                let id = crate::joinnode::group_value(repo, &name, "site_id")
                    .and_then(|v| v.as_str().map(str::to_string))
                    .unwrap_or_else(|| stem.replace('_', "-"));
                ids.insert(id);
            }
        }
    }
    ids.into_iter().collect()
}

/// Each site's Spock node name, derived as spock-mesh-peering derives it, and
/// its site id: one pair per site id with a `<site>_hosts` group_vars file.
fn site_nodes(repo: &Path, declared: &[String]) -> Vec<(String, String)> {
    site_ids(repo, declared)
        .into_iter()
        .filter_map(|id| {
            let us = id.replace('-', "_");
            let vars = repo
                .join("ops/ansible/group_vars")
                .join(format!("{us}_hosts"))
                .join("vars.yml");
            vars.is_file()
                .then(|| (crate::joinnode::spock_node_name(&vars, &us), id))
        })
        .collect()
}

fn longer_site_endings(repo: &Path, declared: &[String], site: &str) -> Vec<String> {
    let ids = site_ids(repo, declared);
    let end = format!("-{site}");
    ids.into_iter()
        .filter(|id| id != site && id.ends_with(&end))
        .map(|id| format!("-{id}"))
        .collect()
}

/// `type base64` of a public key line, or None when the line is not one.
pub(crate) fn key_words(line: &str) -> Option<(String, String)> {
    let mut w = line.split_whitespace();
    let (t, b) = (w.next()?, w.next()?);
    (!b.is_empty()).then(|| (t.to_string(), b.to_string()))
}

/// The goatnet's approvers: `goatnet_rebuild_approvers` in the site's
/// group_vars, else group_vars/all's; each `{handle, ssh_key}` (ADR 1237 D8).
pub(crate) fn approvers(repo: &Path, site_group: &str) -> Result<Vec<(String, String)>> {
    let v = crate::joinnode::group_value(repo, site_group, "goatnet_rebuild_approvers")
        .or_else(|| crate::joinnode::group_value(repo, "all", "goatnet_rebuild_approvers"));
    approvers_from(v, site_group)
}

/// The approvers in a `goatnet_rebuild_approvers` value read for `site_group`.
pub(crate) fn approvers_from(
    v: Option<serde_yaml::Value>,
    site_group: &str,
) -> Result<Vec<(String, String)>> {
    let Some(serde_yaml::Value::Sequence(list)) = v else {
        return Err(coded("GB-652", format!("no goatnet_rebuild_approvers list in group_vars/{site_group}/ or group_vars/all: an extract is signed by a person on that list (ADR 1237 D8). Add each approver as {{handle: <name>, ssh_key: \"<sk-... public key>\", email: <the address they sign in with>}}, then run again")));
    };
    let mut out = Vec::new();
    for e in &list {
        let h = e
            .get("handle")
            .and_then(|v| v.as_str())
            .map(str::trim)
            .unwrap_or("");
        let k = e
            .get("ssh_key")
            .and_then(|v| v.as_str())
            .map(str::trim)
            .unwrap_or("");
        if h.is_empty()
            || h.contains(char::is_whitespace)
            || h.contains("{{")
            || key_words(k).is_none()
        {
            return Err(coded("GB-652", format!("goatnet_rebuild_approvers holds an entry that is not {{handle: <name without spaces>, ssh_key: \"<type> <base64>\", email: <the address they sign in with>}}: {}", serde_yaml::to_string(e).unwrap_or_default().trim())));
        }
        out.push((h.to_string(), k.to_string()));
    }
    Ok(out)
}

/// The public half of --key: the file itself when it is a public key, else
/// `<key>.pub`, else what `ssh-keygen -y` derives from it.
pub(crate) fn public_key(key: &Path) -> Result<String> {
    let read = |p: &Path| {
        std::fs::read_to_string(p)
            .ok()
            .and_then(|s| s.lines().find_map(key_words))
    };
    let pubfile = PathBuf::from(format!("{}.pub", key.display()));
    if let Some((t, b)) = read(key)
        .filter(|(t, _)| !t.starts_with("-----"))
        .or_else(|| read(&pubfile))
    {
        return Ok(format!("{t} {b}"));
    }
    let out = crate::runner::Cmd::new("ssh-keygen")
        .args(["-y", "-f"])
        .arg(key)
        .output()
        .map_err(|e| coded("GB-652", format!("could not start ssh-keygen: {e}")))?;
    match String::from_utf8_lossy(&out.stdout)
        .lines()
        .find_map(key_words)
    {
        Some((t, b)) if out.status.success() => Ok(format!("{t} {b}")),
        _ => Err(coded(
            "GB-652",
            format!(
                "--key {}: not a public key, and ssh-keygen -y could not read a public key from it",
                key.display()
            ),
        )),
    }
}

pub fn plan(repo: &Path, o: &Options) -> Result<Plan> {
    let sites = declared(repo, o)?;
    let mode = mode_of(o, &site_ids(repo, &sites))?;
    let site_us = o.site.replace('-', "_");
    let site_group = format!("{site_us}_hosts");
    let vars = repo
        .join("ops/ansible/group_vars")
        .join(&site_group)
        .join("vars.yml");
    if !vars.is_file() {
        return Err(coded("GB-247", format!("site '{}' has no group_vars/{site_group}/vars.yml, so its Spock node name cannot be read", o.site)));
    }
    let node = crate::joinnode::spock_node_name(&vars, &site_us);
    let plain = |g: &str| {
        crate::joinnode::group_value(repo, g, "goatnet_hub_site")
            .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
            .filter(|v| !v.is_empty() && !v.contains("{{"))
    };
    let Some(hub) = plain(&site_group).or_else(|| plain("all")) else {
        return Err(coded("GB-646", format!("{} names no hub (goatnet_hub_site in group_vars/{site_group}/ or group_vars/all): the extract is read at the hub (ADR 1237 D2). Name the hub there, then run again", o.site)));
    };
    let Some(hub_group) = crate::joinnode::hub_group(repo, &hub) else {
        return Err(coded("GB-646", format!("{} names the hub {hub}, and no one inventory group <site_id>_hosts is that Spock node, so there is nowhere to read the extract. Correct goatnet_hub_site or the hub site's group_vars, then run again", o.site)));
    };
    let read_group = if o.at_site {
        site_group.clone()
    } else {
        hub_group
    };
    let read_at = crate::joinnode::group_value(repo, &read_group, "site_id")
        .and_then(|v| v.as_str().map(str::to_string))
        .unwrap_or_else(|| read_group.trim_end_matches("_hosts").replace('_', "-"));

    let list = approvers(repo, &site_group)?;
    let Some((_, listed)) = list.iter().find(|(h, _)| h == o.signer.trim()) else {
        return Err(coded("GB-652", format!("--signer {}: not on goatnet_rebuild_approvers ({}). Only a listed person signs an extract (ADR 1237 D8)", sh_word(o.signer), list.iter().map(|(h, _)| h.as_str()).collect::<Vec<_>>().join(", "))));
    };
    let (lt, lb) = key_words(listed).unwrap_or_default();
    if !hardware_key(listed) {
        return Err(coded("GB-652", format!("goatnet_rebuild_approvers lists {} with a {lt} key: an extract is signed with a FIDO2 key ({})", o.signer.trim(), SK_TYPES.join(" or "))));
    }
    let given = public_key(o.key)?;
    if given != format!("{lt} {lb}") {
        return Err(coded(
            "GB-652",
            format!(
                "--key {} is not the key goatnet_rebuild_approvers lists for {}",
                o.key.display(),
                o.signer.trim()
            ),
        ));
    }
    let allowed_signers = allowed_signers(&list, NAMESPACE);

    // The NetBird ACL taxonomy and matrix are keyed by the founder's site: a
    // joiner's join_founder_site, else the site itself (standup's acl_site).
    let acl_site = crate::joinnode::group_value(repo, &site_group, "join_founder_site")
        .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
        .filter(|v| !v.is_empty() && !v.contains("{{"))
        .unwrap_or_else(|| o.site.to_string());
    let r = repo.display().to_string();
    let aws = crate::settings::aws_profile(repo);
    let inv = crate::joinnode::inventories_of(o.via);
    let vars_json = json!({
        "site_extract_group": read_group,
        "site_extract_site": node,
        "site_extract_hub": hub.clone(),
        "site_extract_suffix": format!("-{}", o.site),
        "site_extract_exclude": longer_site_endings(repo, &sites, o.site),
        "site_extract_dest": "{dest}",
        "site_extract_acl_site": acl_site,
    });
    let cmd = format!(
        "cd '{r}/ops/ansible' && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws {} -- ../scripts/ansible-preflight.sh {inv} site-extract.yml --limit {} -e {}",
        sh_word(&aws),
        sh_word(&read_group),
        sh_quote(&vars_json.to_string()),
    );
    Ok(Plan {
        node,
        hub,
        read_group,
        read_at,
        signer_key: given,
        allowed_signers,
        cmd,
        mode,
        sites: site_nodes(repo, &sites),
    })
}

/// The rows site-extract.yml wrote, one value per store; null for a store the
/// host does not carry.
#[derive(Debug, Default)]
pub struct Rows {
    pub kratos: Value,
    pub console: Value,
    pub netbird: Value,
    pub portal: Value,
    pub hydra: Value,
    /// NetBird's replicated settings (`netbird-config.sql`), for the drift report.
    pub netbird_config: Value,
    /// What the configuration declares (`declared.json`), for the drift report.
    pub declared: Value,
}

impl Rows {
    pub fn read(dir: &Path) -> Result<Rows> {
        let f = |name: &str| -> Result<Value> {
            let p = dir.join(format!("{name}.json"));
            let s = std::fs::read_to_string(&p).map_err(|e| {
                coded(
                    "GB-652",
                    format!("site-extract.yml wrote no {}: {e}", p.display()),
                )
            })?;
            serde_json::from_str(s.trim())
                .map_err(|e| coded("GB-652", format!("{} is not JSON: {e}", p.display())))
        };
        Ok(Rows {
            kratos: f("kratos")?,
            console: f("console")?,
            netbird: f("netbird")?,
            portal: f("portal")?,
            hydra: f("hydra")?,
            netbird_config: f("netbird_config")?,
            declared: f("declared")?,
        })
    }
}

/// What the document says about itself.
pub struct Head<'a> {
    pub goatnet: &'a str,
    pub site: &'a str,
    pub source: &'a str,
    pub read_at: &'a str,
    pub taken_at: &'a str,
    pub signer: &'a str,
    /// The hub's Spock node name, and whether the extracted site is the hub.
    pub hub: &'a str,
    pub is_hub: bool,
    /// The extracted site's Spock node name.
    pub node: &'a str,
    /// The rebuild's mode (ADR 1319 decision 1).
    pub mode: &'a Mode,
    /// Each site's Spock node name and its site id (`Plan::sites`).
    pub sites: &'a [(&'a str, &'a str)],
}

fn unrecorded(why: &str) -> Value {
    json!({ "unrecorded": why })
}

fn arr(v: &Value) -> &[Value] {
    v.as_array().map(Vec::as_slice).unwrap_or(&[])
}

/// A person's last login date over every site, from goat_identity_seen
/// (phoenix-provenance.md §4); the read leaves the key out where the site has
/// no such table.
fn last_active(p: &Value) -> Value {
    match p.get("last_active") {
        Some(Value::String(d)) => Value::String(d.clone()),
        Some(_) => unrecorded("no site has recorded a login of this identity in goat_identity_seen"),
        None => unrecorded("this site has no goat_identity_seen: a goatnet of one site, or ory-narrow-repset has not run here since it was added"),
    }
}

fn s(v: &Value, k: &str) -> Value {
    v.get(k).cloned().unwrap_or(Value::Null)
}

fn unix_rfc3339(v: &Value) -> Value {
    match v
        .as_i64()
        .and_then(|t| chrono::DateTime::from_timestamp(t, 0))
    {
        Some(t) => Value::String(t.format("%Y-%m-%dT%H:%M:%SZ").to_string()),
        None => Value::Null,
    }
}

const NO_CLAIMED_SITE: &str = "slots.claimed_site is empty: claimed before portal registry version 30, or at a portal with no site (a goatnet of one site)";
const NO_CLAIMED_SITE_COLUMN: &str = "the portal registry is below version 30, which records the site that claimed a slot (phoenix-provenance.md §5)";

/// A site field the extract reports (`owner_site`, `created_site`) from the
/// Spock node name its store recorded: the site id whose group_vars name that
/// node, so that an owner site and a created site compare (design §5).
/// Unrecorded, saying `none`, when the store recorded no node; unrecorded,
/// with the node under `node`, when no site or more than one site is that
/// node, so the import can still tell a recorded owner from none.
fn site_field(h: &Head, node: Option<&str>, none: &str) -> Value {
    let Some(node) = node.filter(|n| !n.is_empty()) else {
        return unrecorded(none);
    };
    if node == h.node {
        return Value::String(h.site.to_string());
    }
    let ids: Vec<&str> = h
        .sites
        .iter()
        .filter(|(n, _)| *n == node)
        .map(|(_, id)| *id)
        .collect();
    let why = match ids[..] {
        [id] => return Value::String(id.to_string()),
        [] => format!("recorded as Spock node {node}, which no site's group_vars name"),
        _ => format!(
            "recorded as Spock node {node}, which the group_vars of sites {} all name",
            ids.join(", ")
        ),
    };
    json!({ "unrecorded": why, "node": node })
}
const NO_PERSON_CREATED_SITE: &str = "no metadata_admin.created_site: created before the store recorded it, or in a goatnet of one site (phoenix-provenance.md §2)";

/// The site's mesh peers from the netbird rows (docs/design/phoenix-provenance.md
/// §3). Fails closed (GB-651): any live peer with no provenance row is named
/// with the fix, never left out; in a goatnet of one site every peer is the
/// hub's and any other site is refused.
fn mesh_peers(h: &Head, nb: &Value, declared: &drift::Declared) -> Result<Vec<Value>> {
    let rows = s(nb, "peers");
    let peers = arr(&rows);
    match nb.get("mesh").and_then(Value::as_str) {
        Some("one-site") if !h.is_hub => {
            return Err(coded("GB-651", format!("the goatnet has one site (no Spock node where the extract was read), so every mesh peer is the hub {}'s and {} has none of its own. Nothing was written. Extract the hub instead (docs/design/phoenix-provenance.md §3)", h.hub, h.site)));
        }
        Some("one-site") => {}
        Some("spock") => {
            let nodes = s(nb, "nodes");
            let nodes: Vec<&str> = arr(&nodes).iter().filter_map(Value::as_str).collect();
            if !nodes.contains(&h.node) {
                return Err(coded("GB-651", format!("{} names the Spock node {}, which is not a node of the netbird database where the extract was read (nodes: {}), so none of its peers can be chosen. Nothing was written. Correct the site's group_vars so its node name is the one spock-mesh-peering created, then run again", h.site, h.node, nodes.join(", "))));
            }
            let unplaced = s(nb, "unplaced");
            let unplaced = arr(&unplaced);
            if !unplaced.is_empty() {
                let names: Vec<String> = unplaced.iter().map(|p| format!("{} ({})", p.get("id").and_then(Value::as_str).unwrap_or("?"), p.get("name").and_then(Value::as_str).unwrap_or(""))).collect();
                let install = if nb.get("provenance").and_then(Value::as_bool) == Some(true) { String::new() } else { "The netbird database where the extract was read has no goat_peer_provenance table: run spock-mesh-peering at every site first, which installs it and places the peers it can from each site's NetBird events. Then: ".to_string() };
                return Err(coded("GB-651", format!("{} live mesh peer(s) have no goat_peer_provenance row, or one naming a node no longer in spock.node, so no site holds them: {}. Nothing was written. {install}re-enrol each of these devices at its site (its new peer gets a row) or delete the peer, then run again (docs/design/phoenix-provenance.md §3)", unplaced.len(), names.join(", "))));
            }
        }
        _ => return Err(coded("GB-652", "site-extract.yml's netbird rows say neither \"spock\" nor \"one-site\" under mesh: the play and this goatbuilder differ".into())),
    }
    let seen_local = nb.get("liveness").and_then(Value::as_str) == Some("peer_connections");
    Ok(peers
        .iter()
        .map(|p| {
            let sponsor = match p.get("user_id").and_then(Value::as_str).filter(|v| !v.is_empty()) {
                Some(v) => Value::String(v.to_string()),
                None => unrecorded("peers.user_id is empty: a setup-key enrolment names no person"),
            };
            let last_seen = if seen_local { unrecorded("NetBird keeps a peer's last seen in peer_connections, local to the site it connects to (design §2.2)") } else { s(p, "last_seen") };
            json!({
                "id": s(p, "id"),
                "fields": {
                    "kind": "mesh_peer",
                    "name": s(p, "name"),
                    "groups": drift::declared_groups(declared, &s(p, "groups")),
                    "owner_site": h.site,
                    "sponsor": sponsor,
                    "created_at": s(p, "created_at"),
                    "created_site": h.site,
                    "last_seen": last_seen,
                    "last_login": s(p, "last_login"),
                    "mesh_key": s(p, "key"),
                }
            })
        })
        .collect())
}

/// The extract document from the rows. Refuses (GB-651) as `mesh_peers` says.
pub fn document(h: &Head, rows: &Rows) -> Result<Value> {
    let declared = declared_of(rows)?;
    let peers = mesh_peers(h, &rows.netbird, &declared)?;
    let roles: Map<String, Value> = arr(&s(&rows.netbird, "roles"))
        .iter()
        .filter_map(|r| Some((r.get("id")?.as_str()?.to_string(), s(r, "role"))))
        .collect();
    let mut sponsors: std::collections::BTreeMap<String, Vec<String>> = Default::default();
    for p in arr(&rows.console) {
        if let (Some(e), Some(sp)) = (
            p.get("email").and_then(Value::as_str),
            p.get("sponsor").and_then(Value::as_str),
        ) {
            sponsors
                .entry(e.to_string())
                .or_default()
                .push(sp.to_string());
        }
    }
    let mut people: Vec<Value> = arr(&rows.kratos)
        .iter()
        .map(|p| {
            let id = s(p, "id");
            let email = p.get("email").and_then(Value::as_str).map(str::to_lowercase);
            let sponsor = if rows.console.is_null() {
                unrecorded("no ID console onboard store where the extract was read")
            } else {
                match email.as_ref().and_then(|e| sponsors.get(e)) {
                    Some(v) if v.len() == 1 => Value::String(v[0].clone()),
                    Some(v) => json!(v),
                    None => unrecorded("no console proposal onboarded this identity (the bootstrap admin, or onboarded by Ansible)"),
                }
            };
            let netbird_role = id.as_str().and_then(|i| roles.get(i)).cloned().unwrap_or_else(|| unrecorded("no NetBird user with this identity's id"));
            json!({
                "id": id,
                "fields": {
                    "handle": s(p, "email"),
                    "name": s(p, "name"),
                    "roles": { "groups": s(p, "groups"), "metadata_groups": s(p, "public_groups"), "netbird_role": netbird_role },
                    "affiliation": { "aff": s(p, "aff"), "org": s(p, "org") },
                    "owner_site": site_field(h, p.get("owner_site").and_then(Value::as_str), "kratos.sql gave no owner_site"),
                    "sponsor": sponsor,
                    "created_at": s(p, "created_at"),
                    "created_site": site_field(h, p.get("created_site").and_then(Value::as_str), NO_PERSON_CREATED_SITE),
                    "last_active": last_active(p),
                    "last_credential_change": s(p, "credential_changed_at"),
                    "passkeys": s(p, "passkeys"),
                }
            })
        })
        .collect();
    let mut machines: Vec<Value> = arr(&rows.portal)
        .iter()
        .map(|m| {
            let sponsor = match m.get("enrolled_by").and_then(Value::as_str).filter(|v| !v.is_empty()) {
                Some(v) => Value::String(v.to_string()),
                None => unrecorded("enrolled_by is empty: a developer self-slot names no custodian"),
            };
            let leaf = m.get("leaf").filter(|l| !l.is_null()).map(|l| json!({ "serial": s(l, "serial"), "generation": s(l, "generation"), "not_after": unix_rfc3339(&s(l, "not_after")) })).unwrap_or_else(|| unrecorded("no current leaf in slot_leaves"));
            json!({
                "id": s(m, "slot_id"),
                "fields": {
                    "kind": "slot",
                    "class": s(m, "node_class"),
                    "owner_site": h.site,
                    "sponsor": sponsor,
                    "created_at": unix_rfc3339(&s(m, "assigned_at")),
                    "created_site": site_field(
                        h,
                        m.get("claimed_site").and_then(Value::as_str),
                        if m.get("claimed_site").is_none_or(Value::is_null) { NO_CLAIMED_SITE_COLUMN } else { NO_CLAIMED_SITE },
                    ),
                    "fabric_certificate": leaf,
                    "workloads": s(m, "workloads"),
                }
            })
        })
        .chain(peers)
        .collect();
    let mut processes: Vec<Value> = arr(&rows.hydra)
        .iter()
        .map(|c| {
            let uris = s(c, "redirect_uris");
            let uris = uris.as_str().and_then(|t| serde_json::from_str::<Value>(t).ok()).filter(Value::is_array).unwrap_or(uris);
            json!({ "kind": "oauth_client", "id": s(c, "id"), "fields": { "scope": s(c, "scope"), "redirect_uris": uris } })
        })
        .chain(arr(&s(&rows.netbird, "service_users")).iter().map(|u| json!({ "kind": "netbird_service_user", "id": s(u, "id"), "fields": { "service_user_name": s(u, "service_user_name") } })))
        .collect();
    let key = |v: &Value| {
        (
            v.get("id").map(|i| i.to_string()).unwrap_or_default(),
            v.get("kind").map(|i| i.to_string()).unwrap_or_default(),
        )
    };
    people.sort_by_key(key);
    machines.sort_by_key(key);
    processes.sort_by_key(key);
    let mut doc = json!({
        "schema": SCHEMA,
        "goatnet": h.goatnet,
        "site": h.site,
        "source": h.source,
        "read_at": h.read_at,
        "taken_at": h.taken_at,
        "signer": h.signer,
        "people": people,
        "machines": machines,
        "processes": processes,
    });
    for (k, v) in h.mode.fields() {
        doc[k] = v;
    }
    Ok(doc)
}

fn declared_of(rows: &Rows) -> Result<drift::Declared> {
    drift::Declared::from_value(&rows.declared).ok_or_else(|| coded("GB-652", "site-extract.yml's declared.json has no acl_site, in_taxonomy, groups, policies or name_server_groups: the play and this goatbuilder differ".into()))
}

/// The drift report (design §4.1) for the extract `extract` whose bytes hash
/// to `extract_sha256`. `declared_at` is the commit of the tree goatbuilder ran
/// from.
pub fn drift_document(
    h: &Head,
    rows: &Rows,
    extract: &str,
    extract_sha256: &str,
    declared_at: Value,
) -> Result<Value> {
    let declared = declared_of(rows)?;
    let unread = drift::unread_tables(&rows.netbird_config).map_err(|e| coded("GB-652", e))?;
    let lines = drift::lines(
        &declared,
        &rows.netbird_config,
        arr(&s(&rows.netbird, "peers")),
    );
    Ok(json!({
        "schema": drift::SCHEMA,
        "goatnet": h.goatnet,
        "site": h.site,
        "source": h.source,
        "read_at": h.read_at,
        "taken_at": h.taken_at,
        "signer": h.signer,
        "extract": extract,
        "extract_sha256": extract_sha256,
        "declared_at": declared_at,
        "acl_site": declared.acl_site,
        "drift_count": lines.len(),
        "unread_tables": unread,
        "policy_rules_compared": false,
        "lines": lines,
    }))
}

/// The JSON Canonicalization Scheme (RFC 8785) bytes of a document holding
/// strings, integers, booleans, nulls, arrays and objects: keys sorted by
/// UTF-16 code units, no whitespace, strings escaped as ECMAScript does (which
/// serde_json's string writer matches). A non-integer number is refused
/// (GB-652): nothing the extract reads is one.
pub fn canonical(v: &Value) -> Result<String> {
    fn go(v: &Value, out: &mut String) -> Result<()> {
        match v {
            Value::Null | Value::Bool(_) | Value::String(_) => out.push_str(&serde_json::to_string(v).map_err(|e| coded("GB-652", format!("could not write a value of the extract as JSON: {e}")))?),
            Value::Number(n) if n.is_i64() || n.is_u64() => out.push_str(&n.to_string()),
            Value::Number(n) => return Err(coded("GB-652", format!("the extract holds the number {n}, which is not an integer; its canonical form is not defined here"))),
            Value::Array(a) => {
                out.push('[');
                for (i, e) in a.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    go(e, out)?;
                }
                out.push(']');
            }
            Value::Object(m) => {
                let mut keys: Vec<&String> = m.keys().collect();
                keys.sort_by(|a, b| a.encode_utf16().cmp(b.encode_utf16()));
                out.push('{');
                for (i, k) in keys.into_iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    out.push_str(&serde_json::to_string(k).map_err(|e| coded("GB-652", format!("could not write a key of the extract as JSON: {e}")))?);
                    out.push(':');
                    go(&m[k], out)?;
                }
                out.push('}');
            }
        }
        Ok(())
    }
    let mut out = String::new();
    go(v, &mut out)?;
    Ok(out)
}

/// A private directory for the rows, removed when dropped.
pub(crate) struct RowsDir(pub(crate) PathBuf);

impl RowsDir {
    pub(crate) fn new() -> Result<RowsDir> {
        use std::os::unix::fs::DirBuilderExt;
        let n = chrono::Utc::now().timestamp_nanos_opt().unwrap_or_default();
        let p =
            std::env::temp_dir().join(format!("goatbuilder-extract-{}-{n}", std::process::id()));
        std::fs::DirBuilder::new()
            .mode(0o700)
            .create(&p)
            .map_err(|e| coded("GB-652", format!("could not make {}: {e}", p.display())))?;
        Ok(RowsDir(p))
    }
}

impl Drop for RowsDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

pub(crate) fn bash(repo: &Path, cmd: &str) -> Result<std::process::ExitStatus> {
    crate::runner::Cmd::new("bash")
        .args(["-euo", "pipefail", "-c", cmd])
        .current_dir(repo)
        .status()
        .map_err(|e| coded("GB-320", format!("could not start bash: {e}")))
}

/// An ssh-keygen allowed-signers file: one line per approver, for namespace `ns`.
pub(crate) fn allowed_signers(list: &[(String, String)], ns: &str) -> String {
    list.iter()
        .map(|(h, k)| {
            format!(
                "{h} namespaces=\"{ns}\" {}\n",
                key_words(k)
                    .map(|(t, b)| format!("{t} {b}"))
                    .unwrap_or_default()
            )
        })
        .collect()
}

/// Sign `file` with `key` and check the signature against the approvers.
fn sign(file: &Path, key: &Path, signer: &str, allowed: &str) -> Result<PathBuf> {
    sign_in(file, key, signer, allowed, NAMESPACE)
}

/// Sign `file` with `key` in namespace `ns`, then check the signature
/// against `allowed` (an allowed-signers file's text).
pub(crate) fn sign_in(
    file: &Path,
    key: &Path,
    signer: &str,
    allowed: &str,
    ns: &str,
) -> Result<PathBuf> {
    let sig = PathBuf::from(format!("{}.sig", file.display()));
    let st = crate::runner::Cmd::new("ssh-keygen")
        .args(["-Y", "sign", "-n", ns, "-f"])
        .arg(key)
        .arg(file)
        .status()
        .map_err(|e| coded("GB-652", format!("could not start ssh-keygen: {e}")))?;
    if !st.success() || !sig.is_file() {
        return Err(coded("GB-652", format!("ssh-keygen -Y sign exited {} for {}: touch the hardware key when it asks, then run again", st.code().unwrap_or(1), file.display())));
    }
    verify_in(file, &sig, signer, allowed, ns).map(|()| sig)
}

/// Check `sig` over `file` for `signer` in namespace `ns` against `allowed`.
pub(crate) fn verify_in(
    file: &Path,
    sig: &Path,
    signer: &str,
    allowed: &str,
    ns: &str,
) -> Result<()> {
    let allowed_file = PathBuf::from(format!("{}.allowed_signers", sig.display()));
    std::fs::write(&allowed_file, allowed).map_err(|e| {
        coded(
            "GB-652",
            format!("could not write {}: {e}", allowed_file.display()),
        )
    })?;
    let out = crate::runner::Cmd::new("sh")
        .arg("-c")
        .arg("ssh-keygen -Y verify -f \"$1\" -I \"$2\" -n \"$3\" -s \"$4\" < \"$5\"")
        .args([
            "sh",
            &allowed_file.display().to_string(),
            signer,
            ns,
            &sig.display().to_string(),
            &file.display().to_string(),
        ])
        .output();
    let _ = std::fs::remove_file(&allowed_file);
    match out {
        Ok(o) if o.status.success() => Ok(()),
        Ok(o) => Err(coded(
            "GB-652",
            format!(
                "the signature does not verify against goatnet_rebuild_approvers for {signer}: {}",
                String::from_utf8_lossy(&o.stderr).trim()
            ),
        )),
        Err(e) => Err(coded(
            "GB-652",
            format!("could not start ssh-keygen -Y verify: {e}"),
        )),
    }
}

pub fn run(repo: &Path, o: &Options) -> Result<Report> {
    let p = plan(repo, o)?;
    let source = if o.at_site { "site" } else { "hub" };
    let mut checks = vec![
        row(
            "extract",
            true,
            format!(
                "{} (node {}) read at {} ({}), source {source}, signed by {}",
                o.site,
                p.node,
                p.read_at,
                p.read_group,
                o.signer.trim()
            ),
        ),
        row(
            "mode",
            true,
            match &p.mode {
                Mode::Hygiene => "hygiene: people, machines and processes; keys kept where the comb passes them (ADR 1319 decision 2)".to_string(),
                Mode::Eviction { scope, compromised_since } => format!(
                    "eviction of {} (scope {}), compromise presumed since {compromised_since}: identities only, every key re-issued (ADR 1319 decision 3)",
                    o.site,
                    scope.join(",")
                ),
            },
        ),
        row("cmd", true, p.cmd.clone()),
    ];
    if o.dry_run {
        checks.push(row("note", true, "dry run: nothing was read".into()));
        return Ok(Report::new("extract", checks, EXIT_REFUSED));
    }
    let dir = RowsDir::new()?;
    let status = bash(repo, &p.cmd.replace("{dest}", &dir.0.display().to_string()))?;
    if !status.success() {
        checks.push(row("read", false, format!("site-extract.yml exited {} at {}: the play's message says why. Nothing was written", status.code().unwrap_or(1), p.read_group)));
        return Ok(Report::new("extract", checks, EXIT_REFUSED));
    }
    let rows = Rows::read(&dir.0)?;
    drift::unread_tables(&rows.netbird_config).map_err(|e| coded("GB-652", e))?;
    let now = chrono::Utc::now();
    let taken_at = now.format("%Y-%m-%dT%H:%M:%SZ").to_string();
    let sites: Vec<(&str, &str)> = p
        .sites
        .iter()
        .map(|(n, id)| (n.as_str(), id.as_str()))
        .collect();
    let head = Head {
        goatnet: o.env,
        site: o.site,
        source,
        read_at: &p.read_at,
        taken_at: &taken_at,
        signer: o.signer.trim(),
        hub: &p.hub,
        is_hub: p.node == p.hub,
        node: &p.node,
        mode: &p.mode,
        sites: &sites,
    };
    let doc = document(&head, &rows)?;
    let bytes = canonical(&doc)?;
    let out_dir = o
        .out
        .map(Path::to_path_buf)
        .unwrap_or_else(|| PathBuf::from("."));
    let stamp = now.format("%Y%m%dT%H%M%SZ").to_string();
    let file = out_dir.join(format!("{}-{stamp}.extract.json", o.site));
    let drift_file = out_dir.join(format!("{}-{stamp}.drift.json", o.site));
    let remove_all = || {
        for f in [&file, &drift_file] {
            let _ = std::fs::remove_file(f);
            let _ = std::fs::remove_file(format!("{}.sig", f.display()));
        }
    };
    std::fs::write(&file, bytes.as_bytes())
        .map_err(|e| coded("GB-652", format!("could not write {}: {e}", file.display())))?;
    let sig = match sign(&file, o.key, o.signer.trim(), &p.allowed_signers) {
        Ok(s) => s,
        Err(e) => {
            remove_all();
            return Err(e);
        }
    };
    // The drift report names the extract by file name and digest, so the two
    // signed files cannot be paired otherwise (design §4.1).
    let sha = {
        use sha2::{Digest, Sha256};
        Sha256::digest(bytes.as_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>()
    };
    let name = file
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let declared_at = crate::runs::tree_commit(repo)
        .map(Value::String)
        .unwrap_or_else(|| unrecorded("the tree goatbuilder ran from is not a git checkout"));
    let drift_doc = drift_document(&head, &rows, &name, &sha, declared_at)
        .and_then(|d| Ok((canonical(&d)?, d)))
        .and_then(|(b, d)| {
            std::fs::write(&drift_file, b.as_bytes()).map_err(|e| {
                coded(
                    "GB-652",
                    format!("could not write {}: {e}", drift_file.display()),
                )
            })?;
            Ok(d)
        })
        .and_then(|d| {
            Ok((
                sign(&drift_file, o.key, o.signer.trim(), &p.allowed_signers)?,
                d,
            ))
        });
    let (drift_sig, drift_doc) = match drift_doc {
        Ok(v) => v,
        Err(e) => {
            remove_all();
            return Err(e);
        }
    };
    let n = |k: &str| doc[k].as_array().map(Vec::len).unwrap_or(0);
    checks.push(row(
        "written",
        true,
        format!(
            "{} ({} people, {} machines, {} processes) and {}, signed by {} ({})",
            file.display(),
            n("people"),
            n("machines"),
            n("processes"),
            sig.display(),
            o.signer.trim(),
            p.signer_key.split_whitespace().next().unwrap_or("")
        ),
    ));
    checks.push(row(
        "drift",
        true,
        format!(
            "{} and {}: {} setting(s) the configuration does not declare (acl site {}). Nothing applies them; each returns only through a reviewed change to the configuration (ADR 1319 decision 5)",
            drift_file.display(),
            drift_sig.display(),
            drift_doc["drift_count"],
            drift_doc["acl_site"].as_str().unwrap_or("")
        ),
    ));
    Ok(Report::new("extract", checks, EXIT_REFUSED))
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    const SK: &str = "sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIExample0000000000000000000000000000000AAAABHNzaDo=";

    fn tree() -> tempfile::TempDir {
        let t = tempfile::tempdir().unwrap();
        let w = |p: &str, s: &str| {
            let f = t.path().join(p);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, s).unwrap();
        };
        w("ops/goatbuilder/goatbuilder.yaml", "schema: goatbuilder/v1\nrepo:\n  source: example-org/example-repo\n  image_namespace: ghcr.io/example-org\n  signing: intent-sign\ncomponents:\n  alpha:\n    image_workflow: alpha.yml\n    declared_in: ops/pins/fleet-pins.yaml\n    var: alpha_image\n    ledger: alpha-ledger\nenvironments:\n- name: zagros\n  converger: push-ansible\n  groups:\n  - zagros_hosts\npromotion:\n  path:\n  - name: prod\n    kind: rung\n    environment: zagros\nsecrets:\n  store: env-file\n");
        w(
            "ops/ansible/group_vars/zagros_hosts/vars.yml",
            "site_id: zagros\ngoatnet_hub_site: zagros\n",
        );
        w(
            "ops/ansible/group_vars/zagros_b_hosts/vars.yml",
            "site_id: zagros-b\ngoatnet_hub_site: zagros\n",
        );
        w("ops/ansible/group_vars/all/vars.yml", &format!("goatnet_rebuild_approvers:\n- handle: ana\n  ssh_key: \"{SK} ana@example.org\"\n- handle: ben\n  ssh_key: \"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample\"\n"));
        w("keys/ana.pub", &format!("{SK} ana@token\n"));
        w("keys/other.pub", "sk-ssh-ed25519@openssh.com AAAAOther\n");
        t
    }

    fn opts<'a>(site: &'a str, signer: &'a str, key: &'a Path) -> Options<'a> {
        Options {
            env: "zagros",
            site,
            signer,
            key,
            out: None,
            at_site: false,
            via: "mesh",
            dry_run: true,
            mode: "hygiene",
            scope: &[],
            compromised_since: None,
        }
    }

    static HYGIENE: Mode = Mode::Hygiene;

    fn code<T: std::fmt::Debug>(r: Result<T>) -> String {
        r.unwrap_err()
            .downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.to_string())
            .unwrap_or_default()
    }

    #[test]
    fn a_longer_site_id_that_ends_in_the_sites_is_excluded_from_its_clients() {
        let t = tree();
        let dir = t.path().join("ops/ansible/group_vars/field_zagros_b_hosts");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(
            dir.join("vars.yml"),
            "site_id: field-zagros-b\ngoatnet_hub_site: zagros\n",
        )
        .unwrap();
        let key = t.path().join("keys/ana.pub");
        let p = plan(t.path(), &opts("zagros-b", "ana", &key)).unwrap();
        assert!(
            p.cmd
                .contains(r#""site_extract_exclude":["-field-zagros-b"]"#),
            "{}",
            p.cmd
        );
        let p = plan(t.path(), &opts("zagros", "ana", &key)).unwrap();
        assert!(p.cmd.contains(r#""site_extract_exclude":[]"#), "{}", p.cmd);
        assert_eq!(
            longer_site_endings(
                t.path(),
                &["lab".into(), "field-lab".into(), "lab-2".into()],
                "lab"
            ),
            vec!["-field-lab".to_string()]
        );
    }

    #[test]
    fn the_extract_is_read_at_the_hub_and_with_at_site_at_the_site() {
        let t = tree();
        let key = t.path().join("keys/ana.pub");
        let p = plan(t.path(), &opts("zagros-b", "ana", &key)).unwrap();
        assert_eq!(
            (p.node.as_str(), p.read_group.as_str(), p.read_at.as_str()),
            ("zagros_b", "zagros_hosts", "zagros")
        );
        assert!(
            p.cmd.contains(r#""site_extract_hub":"zagros""#),
            "{}",
            p.cmd
        );
        assert!(
            p.cmd
                .contains("site-extract.yml --limit zagros_hosts -e '{"),
            "{}",
            p.cmd
        );
        assert!(
            p.cmd.contains(r#""site_extract_suffix":"-zagros-b""#)
                && p.cmd.contains(r#""site_extract_site":"zagros_b""#),
            "{}",
            p.cmd
        );
        for pair in [("zagros", "zagros"), ("zagros_b", "zagros-b")] {
            assert!(
                p.sites.contains(&(pair.0.to_string(), pair.1.to_string())),
                "each site's Spock node and site id: {:?}",
                p.sites
            );
        }
        assert!(
            p.allowed_signers
                .contains(&format!("ana namespaces=\"goat-site-extract\" {SK}\n")),
            "{}",
            p.allowed_signers
        );
        let o = Options {
            at_site: true,
            ..opts("zagros-b", "ana", &key)
        };
        let p = plan(t.path(), &o).unwrap();
        assert_eq!(
            (p.read_group.as_str(), p.read_at.as_str()),
            ("zagros_b_hosts", "zagros-b")
        );
    }

    #[test]
    fn a_signer_off_the_list_a_key_not_theirs_or_not_a_hardware_key_is_refused() {
        let t = tree();
        let ana = t.path().join("keys/ana.pub");
        let other = t.path().join("keys/other.pub");
        assert_eq!(
            code(plan(t.path(), &opts("zagros-b", "cy", &ana))),
            "GB-652"
        );
        assert_eq!(
            code(plan(t.path(), &opts("zagros-b", "ana", &other))),
            "GB-652"
        );
        assert_eq!(
            code(plan(t.path(), &opts("zagros-b", "ben", &ana))),
            "GB-652"
        );
        std::fs::write(
            t.path().join("ops/ansible/group_vars/all/vars.yml"),
            "x: 1\n",
        )
        .unwrap();
        assert_eq!(
            code(plan(t.path(), &opts("zagros-b", "ana", &ana))),
            "GB-652"
        );
    }

    #[test]
    fn an_unknown_site_or_a_site_with_no_hub_is_refused() {
        let t = tree();
        let key = t.path().join("keys/ana.pub");
        assert_eq!(
            code(plan(t.path(), &opts("zagros-c", "ana", &key))),
            "GB-247"
        );
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
            "site_id: zagros-b\ngoatnet_hub_site: elsewhere\n",
        )
        .unwrap();
        assert_eq!(
            code(plan(t.path(), &opts("zagros-b", "ana", &key))),
            "GB-646"
        );
        let o = Options {
            env: "nowhere",
            ..opts("zagros-b", "ana", &key)
        };
        assert_eq!(code(plan(t.path(), &o)), "GB-241");
    }

    pub(crate) fn head() -> Head<'static> {
        Head {
            goatnet: "zagros",
            site: "zagros-b",
            source: "hub",
            read_at: "zagros",
            taken_at: "2026-12-09T00:00:00Z",
            signer: "ana",
            hub: "zagros",
            is_hub: false,
            node: "zagros_b",
            mode: &HYGIENE,
            sites: &[
                ("zagros", "zagros"),
                ("zagros_b", "zagros-b"),
                ("zagros_c", "zagros-c"),
            ],
        }
    }

    #[test]
    fn the_mode_is_hygiene_or_an_eviction_with_its_scope_and_start() {
        let t = tree();
        let key = t.path().join("keys/ana.pub");
        let p = plan(t.path(), &opts("zagros-b", "ana", &key)).unwrap();
        assert_eq!(p.mode, Mode::Hygiene);
        let scope = vec!["zagros-b".to_string(), "zagros-b".to_string()];
        let o = Options {
            mode: "eviction",
            scope: &scope,
            compromised_since: Some("2026-12-01T10:00:00+02:00"),
            ..opts("zagros-b", "ana", &key)
        };
        assert_eq!(
            plan(t.path(), &o).unwrap().mode,
            Mode::Eviction {
                scope: vec!["zagros-b".into()],
                compromised_since: "2026-12-01T08:00:00Z".into()
            },
            "the scope is deduplicated and the time is written in UTC"
        );
    }

    #[test]
    fn a_mode_that_cannot_be_signed_is_refused_before_anything_is_read() {
        let t = tree();
        let key = t.path().join("keys/ana.pub");
        let b = vec!["zagros-b".to_string()];
        let other = vec!["zagros".to_string()];
        let unknown = vec!["zagros-b".to_string(), "nowhere".to_string()];
        let since = Some("2026-12-01T00:00:00Z");
        for (o, why) in [
            (
                Options {
                    mode: "",
                    ..opts("zagros-b", "ana", &key)
                },
                "hygiene or eviction",
            ),
            (
                Options {
                    mode: "partial",
                    ..opts("zagros-b", "ana", &key)
                },
                "hygiene or eviction",
            ),
            (
                Options {
                    scope: &b,
                    ..opts("zagros-b", "ana", &key)
                },
                "presumes no compromise",
            ),
            (
                Options {
                    compromised_since: since,
                    ..opts("zagros-b", "ana", &key)
                },
                "presumes no compromise",
            ),
            (
                Options {
                    mode: "eviction",
                    compromised_since: since,
                    ..opts("zagros-b", "ana", &key)
                },
                "needs --scope",
            ),
            (
                Options {
                    mode: "eviction",
                    scope: &b,
                    ..opts("zagros-b", "ana", &key)
                },
                "needs --compromised-since",
            ),
            (
                Options {
                    mode: "eviction",
                    scope: &other,
                    compromised_since: since,
                    ..opts("zagros-b", "ana", &key)
                },
                "leaves out zagros-b",
            ),
            (
                Options {
                    mode: "eviction",
                    scope: &unknown,
                    compromised_since: since,
                    ..opts("zagros-b", "ana", &key)
                },
                "names nowhere",
            ),
            (
                Options {
                    mode: "eviction",
                    scope: &b,
                    compromised_since: Some("yesterday"),
                    ..opts("zagros-b", "ana", &key)
                },
                "not an RFC 3339 time",
            ),
        ] {
            let e = plan(t.path(), &o).unwrap_err();
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.to_string())
                    .as_deref(),
                Some("GB-672"),
                "{e:#}"
            );
            assert!(format!("{e:#}").contains(why), "{why}: {e:#}");
        }
    }

    #[test]
    fn the_document_signs_its_mode() {
        let d = document(&head(), &rows()).unwrap();
        assert_eq!(d["mode"], "hygiene");
        assert!(d.get("scope").is_none() && d.get("compromised_since").is_none());
        let ev = Mode::Eviction {
            scope: vec!["zagros-b".into()],
            compromised_since: "2026-12-01T08:00:00Z".into(),
        };
        let d = document(
            &Head {
                mode: &ev,
                ..head()
            },
            &rows(),
        )
        .unwrap();
        assert_eq!(
            (
                d["mode"].as_str(),
                d["scope"][0].as_str(),
                d["compromised_since"].as_str()
            ),
            (
                Some("eviction"),
                Some("zagros-b"),
                Some("2026-12-01T08:00:00Z")
            )
        );
        assert!(canonical(&d).unwrap().contains(r#""mode":"eviction""#));
    }

    pub(crate) fn rows() -> Rows {
        Rows {
            kratos: json!([
                {"id": "b2", "email": "Bo@example.org", "name": {"last": "B", "first": "Bo"}, "groups": ["users"], "public_groups": null, "aff": "x", "org": "o", "owner_site": "zagros_b", "created_site": "zagros_c", "created_at": "2026-01-01T00:00:00Z", "credential_changed_at": "2026-02-01T00:00:00Z", "last_active": "2026-12-07", "passkeys": [{"id": "k1", "public_key": "pk1", "is_passwordless": true}]},
                {"id": "a1", "email": "al@example.org", "name": "Al", "groups": ["admins"], "public_groups": ["admins"], "aff": null, "org": null, "owner_site": "zagros_b", "created_at": "2026-01-02T00:00:00Z", "credential_changed_at": null, "passkeys": []}
            ]),
            console: json!([{"email": "bo@example.org", "sponsor": "ana"}]),
            netbird: json!({"mesh": "spock", "provenance": true, "nodes": ["zagros", "zagros_b"], "liveness": "peers", "unplaced": [], "peers": [{"id": "pb1", "name": "bo-laptop", "user_id": "b2", "key": "wgkey=", "created_at": "2026-03-01T00:00:00Z", "last_login": "2026-03-02T00:00:00Z", "last_seen": "2026-03-03T00:00:00Z", "groups": ["zagros-b-users"]}], "roles": [{"id": "a1", "role": "admin"}], "service_users": [{"id": "s1", "service_user_name": "deploy"}]}),
            portal: json!([{"slot_id": "f00", "node_class": "SENSOR", "enrolled_by": "", "assigned_at": 1767225600, "workloads": "", "leaf": {"serial": "0a", "generation": 2, "not_after": 1798761600}}]),
            hydra: json!([{"id": "portal-zagros-b", "scope": "openid", "redirect_uris": "[\"https://portal.example.org/cb\"]"}]),
            netbird_config: json!({"groups": [{"id": "g-all", "name": "All", "issued": "api"}, {"id": "g-b", "name": "zagros-b-users", "issued": "api"}, {"id": "g-x", "name": "by-hand", "issued": "api"}], "policies": [{"id": "pol-1", "name": "Default", "enabled": true}, {"id": "pol-2", "name": "all → infra", "enabled": true}], "routes": [{"id": "r-1", "name": "lan", "network": "\"192.0.2.0/24\"", "domains": "[]"}], "setup_keys": [{"id": "k-1", "name": "peer-bo", "revoked": false, "auto_groups": "[\"g-x\"]"}, {"id": "k-2", "name": "old", "revoked": true, "auto_groups": "[\"g-x\"]"}], "dns_settings": [{"id": "acct", "disabled_management_groups": "[]"}], "absent": ["zones", "records"]}),
            declared: json!({"acl_site": "zagros", "in_taxonomy": true, "groups": ["zagros-b-users"], "policies": ["all → infra"], "name_server_groups": ["zagros-b-mesh-dns"]}),
        }
    }

    #[test]
    fn the_document_carries_each_field_or_says_it_is_unrecorded() {
        let d = document(&head(), &rows()).unwrap();
        assert_eq!(d["schema"], SCHEMA);
        let ids: Vec<&str> = d["people"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| p["id"].as_str().unwrap())
            .collect();
        assert_eq!(ids, ["a1", "b2"], "sorted by id");
        let (al, bo) = (&d["people"][0]["fields"], &d["people"][1]["fields"]);
        assert_eq!(bo["sponsor"], "ana");
        assert_eq!(
            bo["created_site"], "zagros-c",
            "a transferred person keeps the site that created it, as its site id"
        );
        assert!(al["sponsor"]["unrecorded"].is_string());
        assert_eq!(al["roles"]["netbird_role"], "admin");
        assert!(bo["roles"]["netbird_role"]["unrecorded"].is_string());
        assert!(
            al["created_site"]["unrecorded"].is_string()
                && al["last_active"]["unrecorded"].is_string()
        );
        assert_eq!(bo["last_active"], "2026-12-07");
        assert_ne!(
            last_active(&json!({"last_active": null}))["unrecorded"],
            last_active(&json!({}))["unrecorded"],
            "no row and no table give different reasons"
        );
        assert_eq!(bo["passkeys"][0]["public_key"], "pk1");
        assert_eq!(bo["passkeys"][0]["is_passwordless"], true);
        let m = &d["machines"][0]["fields"];
        assert!(m["sponsor"]["unrecorded"].is_string());
        assert_eq!(m["created_at"], "2026-01-01T00:00:00Z");
        assert_eq!(m["fabric_certificate"]["not_after"], "2027-01-01T00:00:00Z");
        assert_eq!(
            d["processes"][0]["fields"]["redirect_uris"][0],
            "https://portal.example.org/cb"
        );
        assert_eq!(d["processes"][1]["kind"], "netbird_service_user");
    }

    #[test]
    fn no_console_store_leaves_every_sponsor_unrecorded() {
        let r = Rows {
            console: Value::Null,
            ..rows()
        };
        let d = document(&head(), &r).unwrap();
        assert!(d["people"][1]["fields"]["sponsor"]["unrecorded"]
            .as_str()
            .unwrap()
            .contains("no ID console"));
    }

    #[test]
    fn a_slot_and_a_person_report_sites_by_site_id_not_spock_node() {
        let slot_site = |claimed: Option<Value>| {
            let mut r = rows();
            match claimed {
                Some(v) => r.portal[0]["claimed_site"] = v,
                None => drop(r.portal[0].as_object_mut().unwrap().remove("claimed_site")),
            }
            document(&head(), &r).unwrap()["machines"]
                .as_array()
                .unwrap()
                .iter()
                .find(|m| m["fields"]["kind"] == "slot")
                .unwrap()["fields"]["created_site"]
                .clone()
        };
        assert_eq!(
            slot_site(Some(json!("zagros_b"))),
            "zagros-b",
            "this site's node"
        );
        assert_eq!(
            slot_site(Some(json!("zagros"))),
            "zagros",
            "another site's node"
        );
        let why = |v: Value| v["unrecorded"].as_str().unwrap_or_default().to_string();
        assert!(
            why(slot_site(Some(json!("zagros_x")))).contains("Spock node zagros_x"),
            "a node no site names"
        );
        assert!(
            why(slot_site(Some(json!("")))).contains("claimed_site is empty"),
            "claimed before version 30, or one site"
        );
        assert!(
            why(slot_site(None)).contains("below version 30"),
            "a registry with no claimed_site column"
        );
        assert!(why(slot_site(Some(Value::Null))).contains("below version 30"));
        let h = Head {
            sites: &[
                ("zagros", "zagros"),
                ("zagros_x", "zagros-x"),
                ("zagros_x", "zagros-y"),
            ],
            ..head()
        };
        let mut r = rows();
        r.portal[0]["claimed_site"] = json!("zagros_x");
        let d = document(&h, &r).unwrap();
        let f = &d["machines"]
            .as_array()
            .unwrap()
            .iter()
            .find(|m| m["fields"]["kind"] == "slot")
            .unwrap()["fields"];
        assert!(
            why(f["created_site"].clone()).contains("zagros-x, zagros-y"),
            "{f}"
        );
        assert_eq!(f["owner_site"], "zagros-b");
        let d = document(&head(), &rows()).unwrap();
        for p in d["people"].as_array().unwrap() {
            assert_eq!(
                p["fields"]["owner_site"], "zagros-b",
                "a person's owner_site, recorded as node zagros_b"
            );
        }
    }

    #[test]
    fn the_import_comb_finds_a_hyphenated_sites_people_its_own() {
        // import.rs compares a person's owner_site with the extract's site id;
        // at zagros-b (Spock node zagros_b) the node name would mark everyone.
        let approvers = vec![(
            "ana".to_string(),
            "sk-ssh-ed25519@openssh.com AAAA".to_string(),
        )];
        let c = crate::import::Comb {
            approvers: &approvers,
            now: chrono::DateTime::parse_from_rfc3339("2026-12-10T00:00:00Z")
                .unwrap()
                .into(),
            recent_change_days: 7,
            dormancy_days: 14,
            hub: None,
        };
        let owner_site_flags = |d: &Value| -> Vec<String> {
            crate::import::comb(&c, d)
                .iter()
                .filter(|e| {
                    e["indicators"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .any(|i| i["name"] == "owner_site")
                })
                .map(|e| e["id"].as_str().unwrap_or("").to_string())
                .collect()
        };
        let mut d = document(&head(), &rows()).unwrap();
        assert_eq!(d["site"], "zagros-b");
        assert!(
            owner_site_flags(&d).is_empty(),
            "{:?}",
            owner_site_flags(&d)
        );
        for p in d["people"].as_array_mut().unwrap() {
            p["fields"]["owner_site"] = json!("zagros_b");
        }
        assert_eq!(
            owner_site_flags(&d).len(),
            2,
            "the node name is not the site id"
        );
    }

    #[test]
    fn the_import_comb_flags_an_owner_site_no_single_site_is() {
        // A person's owner_site naming a node no site, or two sites, name is
        // unrecorded as a site id; the comb still flags it as not this site's.
        let approvers = vec![(
            "ana".to_string(),
            "sk-ssh-ed25519@openssh.com AAAA".to_string(),
        )];
        let c = crate::import::Comb {
            approvers: &approvers,
            now: chrono::DateTime::parse_from_rfc3339("2026-12-10T00:00:00Z")
                .unwrap()
                .into(),
            recent_change_days: 7,
            dormancy_days: 14,
            hub: None,
        };
        let h = Head {
            sites: &[
                ("zagros", "zagros"),
                ("zagros_b", "zagros-b"),
                ("zagros_y", "zagros-y"),
                ("zagros_y", "zagros-z"),
            ],
            ..head()
        };
        let mut r = rows();
        r.kratos[0]["owner_site"] = json!("zagros_x");
        r.kratos[1]["owner_site"] = json!("zagros_y");
        let d = document(&h, &r).unwrap();
        let flags: Vec<(String, String)> = crate::import::comb(&c, &d)
            .iter()
            .filter_map(|e| {
                let i = e["indicators"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .find(|i| i["name"] == "owner_site")?;
                Some((
                    e["id"].as_str().unwrap_or("").to_string(),
                    i["detail"].as_str().unwrap_or("").to_string(),
                ))
            })
            .collect();
        assert_eq!(flags.len(), 2, "{flags:?}");
        assert!(
            flags
                .iter()
                .any(|(_, w)| w.contains("Spock node zagros_x")
                    && w.contains("no site's group_vars")),
            "{flags:?}"
        );
        assert!(
            flags
                .iter()
                .any(|(_, w)| w.contains("Spock node zagros_y")
                    && w.contains("zagros-y, zagros-z")),
            "{flags:?}"
        );
    }

    #[test]
    fn a_sites_mesh_peers_are_carried_with_the_site_that_created_them() {
        let d = document(&head(), &rows()).unwrap();
        let p = d["machines"]
            .as_array()
            .unwrap()
            .iter()
            .find(|m| m["fields"]["kind"] == "mesh_peer")
            .unwrap();
        assert_eq!(p["id"], "pb1");
        let f = &p["fields"];
        assert_eq!(
            (
                f["owner_site"].as_str(),
                f["created_site"].as_str(),
                f["sponsor"].as_str()
            ),
            (Some("zagros-b"), Some("zagros-b"), Some("b2"))
        );
        assert_eq!(
            (f["last_seen"].as_str(), f["mesh_key"].as_str()),
            (Some("2026-03-03T00:00:00Z"), Some("wgkey="))
        );
        assert_eq!(f["groups"][0], "zagros-b-users");
    }

    #[test]
    fn a_live_peer_with_no_provenance_row_refuses_the_extract_and_is_named() {
        let mut r = rows();
        r.netbird["unplaced"] =
            json!([{"id": "px9", "name": "old-sensor"}, {"id": "px8", "name": "old-relay"}]);
        assert_eq!(code(document(&head(), &r)), "GB-651");
        let e = format!("{:#}", document(&head(), &r).unwrap_err());
        assert!(
            e.contains("px9 (old-sensor)")
                && e.contains("px8 (old-relay)")
                && e.contains("re-enrol")
                && e.contains("delete the peer"),
            "{e}"
        );
        assert!(!e.contains("spock-mesh-peering"), "{e}");
        r.netbird["provenance"] = json!(false);
        let e = format!("{:#}", document(&head(), &r).unwrap_err());
        assert!(
            e.contains("no goat_peer_provenance table") && e.contains("spock-mesh-peering"),
            "{e}"
        );
    }

    #[test]
    fn a_one_site_goatnet_gives_every_peer_to_the_hub_and_refuses_any_other_site() {
        let mut r = rows();
        r.netbird["mesh"] = json!("one-site");
        assert_eq!(code(document(&head(), &r)), "GB-651");
        let hub = Head {
            site: "zagros",
            is_hub: true,
            ..head()
        };
        let d = document(&hub, &r).unwrap();
        let p = d["machines"]
            .as_array()
            .unwrap()
            .iter()
            .find(|m| m["fields"]["kind"] == "mesh_peer")
            .unwrap();
        assert_eq!(
            (
                p["fields"]["owner_site"].as_str(),
                p["fields"]["created_site"].as_str()
            ),
            (Some("zagros"), Some("zagros"))
        );
    }

    #[test]
    fn a_peer_with_no_person_or_a_site_local_last_seen_is_unrecorded() {
        let mut r = rows();
        r.netbird["peers"][0]["user_id"] = json!("");
        r.netbird["liveness"] = json!("peer_connections");
        let d = document(&head(), &r).unwrap();
        let f = &d["machines"]
            .as_array()
            .unwrap()
            .iter()
            .find(|m| m["fields"]["kind"] == "mesh_peer")
            .unwrap()["fields"];
        assert!(f["sponsor"]["unrecorded"].is_string() && f["last_seen"]["unrecorded"].is_string());
    }

    #[test]
    fn a_site_whose_node_is_not_a_spock_node_is_refused_not_given_no_peers() {
        let h = Head {
            node: "zagros_c",
            ..head()
        };
        assert_eq!(code(document(&h, &rows())), "GB-651");
        let e = format!("{:#}", document(&h, &rows()).unwrap_err());
        assert!(
            e.contains("zagros_c") && e.contains("nodes: zagros, zagros_b"),
            "{e}"
        );
    }

    #[test]
    fn netbird_rows_of_another_shape_are_refused() {
        let mut r = rows();
        r.netbird.as_object_mut().unwrap().remove("mesh");
        assert_eq!(code(document(&head(), &r)), "GB-652");
    }

    #[test]
    fn the_same_rows_give_the_same_bytes_in_canonical_form() {
        let a = canonical(&document(&head(), &rows()).unwrap()).unwrap();
        let mut r = rows();
        r.kratos.as_array_mut().unwrap().reverse();
        let b = canonical(&document(&head(), &r).unwrap()).unwrap();
        assert_eq!(a, b);
        assert!(a.starts_with(r#"{"goatnet":"zagros","machines":["#), "{a}");
        assert!(a.contains(r#""name":{"first":"Bo","last":"B"}"#), "{a}");
    }

    #[test]
    fn canonical_form_sorts_by_utf16_and_escapes_as_rfc8785() {
        let v = json!({"\u{e9}": 1, "z": "a\u{1}\n\"/\u{e9}", "a": [true, null, -2]});
        assert_eq!(
            canonical(&v).unwrap(),
            "{\"a\":[true,null,-2],\"z\":\"a\\u0001\\n\\\"/\u{e9}\",\"\u{e9}\":1}"
        );
        // U+FFFD sorts after U+1F600 by code point but before it by UTF-16 code units.
        let v = json!({"\u{1F600}": 1, "\u{FFFD}": 2});
        assert_eq!(canonical(&v).unwrap(), "{\"\u{1F600}\":1,\"\u{FFFD}\":2}");
        assert_eq!(code(canonical(&json!({"x": 1.5}))), "GB-652");
    }

    /// The SQL reads named columns only (design §3): no file selects a whole
    /// row, names a column or table the extract never reads, or reads
    /// identity_credentials.config outside the webauthn rows.
    #[test]
    fn a_peers_undeclared_group_is_a_drift_line_and_not_carried() {
        let mut r = rows();
        r.netbird["peers"][0]["groups"] = json!(["zagros-b-users", "by-hand"]);
        let d = document(&head(), &r).unwrap();
        let p = d["machines"]
            .as_array()
            .unwrap()
            .iter()
            .find(|m| m["fields"]["kind"] == "mesh_peer")
            .unwrap();
        assert_eq!(p["fields"]["groups"], json!(["zagros-b-users"]));
        let dr = drift_document(&head(), &r, "x.extract.json", "00", json!("c0ffee")).unwrap();
        let ms: Vec<_> = dr["lines"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|l| l["kind"] == "group_membership")
            .collect();
        assert_eq!(ms.len(), 1);
        assert_eq!(
            (ms[0]["id"].as_str(), ms[0]["name"].as_str()),
            (Some("pb1"), Some("by-hand"))
        );
    }

    #[test]
    fn the_drift_report_lists_each_undeclared_setting_and_names_its_extract() {
        let dr = drift_document(
            &head(),
            &rows(),
            "zagros-b-1.extract.json",
            "ab12",
            json!("c0ffee"),
        )
        .unwrap();
        let got: Vec<(String, String)> = dr["lines"]
            .as_array()
            .unwrap()
            .iter()
            .map(|l| {
                (
                    l["kind"].as_str().unwrap().to_string(),
                    l["id"].as_str().unwrap().to_string(),
                )
            })
            .collect();
        // All is NetBird's own; the declared group and policy are no lines; the
        // revoked setup key is none; an empty DNS setting is none.
        assert_eq!(
            got,
            [
                ("group", "g-x"),
                ("policy", "pol-1"),
                ("route", "r-1"),
                ("setup_key", "k-1")
            ]
            .map(|(a, b)| (a.to_string(), b.to_string()))
        );
        assert_eq!(dr["drift_count"], 4);
        assert_eq!(dr["schema"], "goat-site-drift/v1");
        assert_eq!(
            (
                dr["extract"].as_str(),
                dr["extract_sha256"].as_str(),
                dr["declared_at"].as_str(),
                dr["acl_site"].as_str()
            ),
            (
                Some("zagros-b-1.extract.json"),
                Some("ab12"),
                Some("c0ffee"),
                Some("zagros")
            )
        );
        assert!(dr["lines"][3]["detail"]
            .as_str()
            .unwrap()
            .contains("by-hand"));
        canonical(&dr).unwrap();
    }

    #[test]
    fn an_absent_core_table_is_refused_and_an_absent_optional_one_is_listed_unread() {
        let dr = drift_document(&head(), &rows(), "x.extract.json", "00", json!("c0ffee")).unwrap();
        assert_eq!(dr["unread_tables"], json!(["zones", "records"]));
        assert_eq!(dr["policy_rules_compared"], false);
        for absent in [json!(["policies"]), json!(["policy_rules", "zones"])] {
            let mut r = rows();
            r.netbird_config["absent"] = absent;
            assert_eq!(
                code(drift_document(&head(), &r, "x", "00", json!("c"))),
                "GB-652"
            );
        }
        let mut r = rows();
        r.netbird_config.as_object_mut().unwrap().remove("absent");
        assert_eq!(
            code(drift_document(&head(), &r, "x", "00", json!("c"))),
            "GB-652"
        );
    }

    #[test]
    fn a_declared_json_of_another_shape_is_refused() {
        let mut r = rows();
        r.declared = json!({"groups": []});
        assert_eq!(code(document(&head(), &r)), "GB-652");
    }

    #[test]
    fn the_reads_never_name_a_secret_column() {
        let dir =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible/files/site-extract");
        let forbidden = [
            "client_secret",
            "hydra_jwk",
            "setup_keys",
            "personal_access_tokens",
            "hashed_token",
            "operator_key_secrets",
            "onboard_proposal_keys",
            "bundle_token",
            "bundle_path",
            "manifest_json",
            "sessions",
            "password",
            "totp",
            "lookup_secret",
            "oidc",
        ];
        let mut n = 0;
        for e in std::fs::read_dir(&dir).unwrap() {
            let p = e.unwrap().path();
            let sql: String = std::fs::read_to_string(&p)
                .unwrap()
                .lines()
                .filter(|l| !l.trim_start().starts_with("--"))
                .collect::<Vec<_>>()
                .join("\n")
                .to_lowercase()
                // The one field whose name holds "password" and is no secret: Kratos's
                // flag that a WebAuthn credential signs in alone (ADR 1319 decision 4).
                .replace("is_passwordless", "is_first_factor_flag");
            n += 1;
            // The drift report reads setup keys by name and groups only (ADR 1319
            // decision 5): never key or key_secret.
            let settings = p.file_name().is_some_and(|f| f == "netbird-config.sql");
            if settings {
                assert!(
                    !sql.contains("t.key") && !sql.contains("key_secret"),
                    "{} reads a setup key's key",
                    p.display()
                );
            }
            for f in forbidden {
                if settings && f == "setup_keys" {
                    continue;
                }
                assert!(!sql.contains(f), "{} names {f}", p.display());
            }
            assert_eq!(
                sql.matches('*').count(),
                sql.matches("count(*)").count(),
                "{} selects a whole row",
                p.display()
            );
            for (i, _) in sql.match_indices("config") {
                let cte = sql[i..].split("\n)").next().unwrap_or("");
                assert!(
                    cte.contains("t.name = 'webauthn'"),
                    "{} reads config outside the webauthn rows",
                    p.display()
                );
            }
            assert!(
                sql.contains("begin isolation level repeatable read read only;"),
                "{} does not read in one read-only transaction",
                p.display()
            );
        }
        assert_eq!(n, 6);
    }
}
