//! `goatbuilder import <env> --site <site> --extract <file>`: the comb of a
//! rebuilt site's extract (ADR 1237 D3, D4; docs/design/phoenix-import.md).
//!
//! Built here, report-only: the extract's signature and identity (§3), every
//! element's tier (§4), the machine checks the extract alone can answer (§5),
//! the indicators of concern (§6), and the signed validation record (§8),
//! `report_only: true`. The checks that read the hub (still enrolled, not
//! revoked, a sponsor's ceiling) are `not_run` until the hub read is built, so
//! no element is released by this record; holds and releases are not written.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use anyhow::Result;
use serde_json::{json, Value};

use crate::extract::{self, coded, row};
use crate::standup::{sh_quote, sh_word};
use crate::{Report, EXIT_REFUSED};

pub const SCHEMA: &str = "goat-rebuild-validation/v1";
pub const NAMESPACE: &str = "goat-rebuild-validation";
pub const REVIEW_SCHEMA: &str = "goat-rebuild-review/v1";
pub const APPROVAL_SCHEMA: &str = "goat-rebuild-approval/v1";
/// The namespace an approver signs a review page's approval in (ADR 1319 d10).
pub const REVIEW_NAMESPACE: &str = "goat-rebuild-review";

/// Groups whose holder is privileged (phoenix-import.md §4), matched as the
/// whole name or as the `-<NAME>` ending of a site-prefixed group.
const PRIVILEGED_GROUPS: &[&str] = &["PLATFORM-ADMIN", "IAM-ADMIN"];
/// NetBird roles that are privileged.
const PRIVILEGED_ROLES: &[&str] = &["admin", "owner"];
/// Machine classes that run the goatnet's own services.
const PRIVILEGED_CLASSES: &[&str] = &["platform", "infra"];

pub struct Options<'a> {
    pub env: &'a str,
    pub site: &'a str,
    pub extract: &'a Path,
    pub signer: &'a str,
    pub key: &'a Path,
    pub out: Option<&'a Path>,
    pub recent_change_days: i64,
    pub dormancy_days: i64,
    pub dry_run: bool,
    /// Read nothing at the hub (the everything-down case, design §9): the
    /// checks that need it are recorded not run.
    pub offline: bool,
    /// How this machine reaches the hub: mesh, or door.
    pub via: &'a str,
    /// Sign the approval of this review page (ADR 1319 decision 10) instead of
    /// combing; the extract must be the one the page names.
    pub approve: Option<&'a Path>,
    /// With --approve: privileged element ids the approver strikes; they stay held.
    pub strike: &'a [String],
}

fn refuse(what: String) -> anyhow::Error {
    coded("GB-675", what)
}

fn sha256_hex(b: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    Sha256::digest(b)
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect()
}

/// The verified extract, its digest, and its drift count when the signed
/// drift report beside it names it.
pub struct Verified {
    pub doc: Value,
    pub sha256: String,
    pub drift_count: Value,
}

/// Reads and verifies the extract (phoenix-import.md §3): its signature by a
/// listed approver, its schema, and that it is this goatnet's, this site's,
/// and read at the hub.
pub fn verify_extract(o: &Options, approvers: &[(String, String)]) -> Result<Verified> {
    let bytes = std::fs::read(o.extract).map_err(|e| {
        refuse(format!(
            "cannot read the extract {}: {e}",
            o.extract.display()
        ))
    })?;
    let doc: Value = serde_json::from_slice(&bytes)
        .map_err(|e| refuse(format!("{} is not JSON: {e}", o.extract.display())))?;
    check_identity(&doc, o.env, o.site)?;
    let signer = doc["signer"].as_str().unwrap_or("");
    let sig = PathBuf::from(format!("{}.sig", o.extract.display()));
    let allowed = extract::allowed_signers(approvers, extract::NAMESPACE);
    extract::verify_in(o.extract, &sig, signer, &allowed, extract::NAMESPACE).map_err(|e| {
        refuse(format!(
            "the extract {} does not verify as signed by {signer} on goatnet_rebuild_approvers ({}): {e}",
            o.extract.display(),
            sig.display()
        ))
    })?;
    let sha256 = sha256_hex(&bytes);
    let drift_count = drift_count(o.extract, &sha256, signer, approvers);
    Ok(Verified {
        doc,
        sha256,
        drift_count,
    })
}

/// Refuses an extract that is not of this schema, goatnet and site, or that
/// was read at the site itself (ADR 1237 D2: evidence only).
pub fn check_identity(doc: &Value, env: &str, site: &str) -> Result<()> {
    let s = |k: &str| doc[k].as_str().unwrap_or("").to_string();
    if s("schema") != extract::SCHEMA {
        return Err(refuse(format!(
            "the extract's schema is {:?}, not {}",
            s("schema"),
            extract::SCHEMA
        )));
    }
    if s("goatnet") != env || s("site") != site {
        return Err(refuse(format!(
            "the extract is goatnet {:?} site {:?}, and this import is {env} site {site}",
            s("goatnet"),
            s("site")
        )));
    }
    if s("source") != "hub" {
        return Err(refuse(format!("the extract was read at {:?} (source {:?}): a site's own extract is evidence only (ADR 1237 D2); import the hub's", s("read_at"), s("source"))));
    }
    if s("signer").is_empty() {
        return Err(refuse("the extract names no signer".into()));
    }
    Ok(())
}

/// The drift count from `<site>-<stamp>.drift.json` beside the extract, when
/// it verifies and names this extract; otherwise why it is unrecorded.
fn drift_count(extract: &Path, sha: &str, signer: &str, approvers: &[(String, String)]) -> Value {
    let name = extract.display().to_string();
    let Some(stem) = name.strip_suffix(".extract.json") else {
        return json!({ "unrecorded": "the extract's file name does not end in .extract.json, so no drift report is paired with it" });
    };
    let drift = PathBuf::from(format!("{stem}.drift.json"));
    let Ok(bytes) = std::fs::read(&drift) else {
        return json!({ "unrecorded": format!("no drift report at {}", drift.display()) });
    };
    let sig = PathBuf::from(format!("{}.sig", drift.display()));
    let allowed = extract::allowed_signers(approvers, extract::NAMESPACE);
    if extract::verify_in(&drift, &sig, signer, &allowed, extract::NAMESPACE).is_err() {
        return json!({ "unrecorded": format!("{} does not verify as signed by {signer}", drift.display()) });
    }
    match serde_json::from_slice::<Value>(&bytes) {
        Ok(d) if d["extract_sha256"].as_str() == Some(sha) => d["drift_count"].clone(),
        Ok(_) => json!({ "unrecorded": format!("{} names another extract", drift.display()) }),
        Err(e) => json!({ "unrecorded": format!("{} is not JSON: {e}", drift.display()) }),
    }
}

fn is_unrecorded(v: &Value) -> bool {
    v.is_null() || v.get("unrecorded").is_some()
}

fn strs(v: &Value) -> Option<Vec<String>> {
    v.as_array().map(|a| {
        a.iter()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect()
    })
}

fn privileged_group(g: &str) -> Option<&'static str> {
    let up = g.to_uppercase();
    PRIVILEGED_GROUPS
        .iter()
        .copied()
        .find(|p| up == *p || up.ends_with(&format!("-{p}")))
}

fn check(name: &str, result: &str, detail: impl Into<String>) -> Value {
    json!({ "name": name, "result": result, "detail": detail.into() })
}

fn indicator(name: &str, detail: impl Into<String>) -> Value {
    json!({ "name": name, "detail": detail.into() })
}

fn time_of(v: &Value) -> Option<chrono::DateTime<chrono::Utc>> {
    v.as_str()
        .and_then(|t| chrono::DateTime::parse_from_rfc3339(t).ok())
        .map(|t| t.with_timezone(&chrono::Utc))
}

/// What the comb needs besides the extract.
pub struct Comb<'a> {
    pub approvers: &'a [(String, String)],
    pub now: chrono::DateTime<chrono::Utc>,
    pub recent_change_days: i64,
    pub dormancy_days: i64,
    /// The hub's copy of the elements; None with --offline.
    pub hub: Option<&'a HubRows>,
}

const HUB_NOT_READ: &str =
    "needs a read of the hub this import does not make yet (phoenix-import.md §5)";
const OFFLINE: &str = "--offline: the hub was not read (phoenix-import.md §9)";

/// The hub's copy of the extract's elements, as import-read.yml wrote it; a
/// store the hub does not carry is null.
#[derive(Debug, Default)]
pub struct HubRows {
    pub kratos: Value,
    pub netbird: Value,
    pub portal: Value,
}

impl HubRows {
    pub fn read(dir: &Path) -> Result<HubRows> {
        let f = |name: &str| -> Result<Value> {
            let p = dir.join(format!("{name}.json"));
            let t = std::fs::read_to_string(&p)
                .map_err(|e| refuse(format!("import-read.yml wrote no {}: {e}", p.display())))?;
            serde_json::from_str(t.trim())
                .map_err(|e| refuse(format!("{} is not JSON: {e}", p.display())))
        };
        Ok(HubRows {
            kratos: f("kratos")?,
            netbird: f("netbird")?,
            portal: f("portal")?,
        })
    }
}

/// still_enrolled and not_revoked from the hub's row of the element in
/// `store`; `same` names a field the hub's row must hold as the extract does.
fn hub_checks(
    c: &Comb,
    store: &str,
    id: &Value,
    same: Option<(&str, &Value)>,
    out: &mut Vec<Value>,
) {
    let Some(h) = c.hub else {
        out.push(check("still_enrolled", "not_run", OFFLINE));
        out.push(check("not_revoked", "not_run", OFFLINE));
        return;
    };
    let rows = match store {
        "kratos" => &h.kratos,
        "netbird" => &h.netbird,
        _ => &h.portal,
    };
    if rows.is_null() {
        let why = format!("the hub carries no {store} store");
        out.push(check("still_enrolled", "unrecorded", why.clone()));
        out.push(check("not_revoked", "unrecorded", why));
        return;
    }
    let Some(r) = rows
        .as_array()
        .and_then(|a| a.iter().find(|r| r["id"] == *id))
    else {
        out.push(check(
            "still_enrolled",
            "fail",
            format!("the hub's read of {store} has no row for {id}"),
        ));
        out.push(check(
            "not_revoked",
            "unrecorded",
            "no row was read".to_string(),
        ));
        return;
    };
    let present = r["present"].as_bool() == Some(true);
    match same {
        _ if !present => out.push(check(
            "still_enrolled",
            "fail",
            format!("the hub's {store} no longer holds {id}"),
        )),
        Some((k, want)) if r[k] != *want => out.push(check(
            "still_enrolled",
            "fail",
            format!(
                "the hub's {store} holds {id} with another {k} than the extract: {} there, {} here",
                r[k], want
            ),
        )),
        _ => out.push(check(
            "still_enrolled",
            "pass",
            format!(
                "the hub's {store} holds {id}{}",
                same.map(|(k, _)| format!(" with the same {k}"))
                    .unwrap_or_default()
            ),
        )),
    }
    if store == "portal" {
        match r["revoked"].as_bool() {
            Some(false) => out.push(check("not_revoked", "pass", "the slot is not revoked")),
            Some(true) => out.push(check(
                "not_revoked",
                "fail",
                "the slot is revoked at the hub",
            )),
            None => out.push(check(
                "not_revoked",
                "unrecorded",
                "the slot's revocation was not read",
            )),
        }
        return;
    }
    match r["standing"].as_array() {
        None => out.push(check(
            "not_revoked",
            "unrecorded",
            format!("the hub's {store} has no revocation ledger"),
        )),
        Some(k) if k.is_empty() => out.push(check(
            "not_revoked",
            "pass",
            "no revocation stands but the import's own hold",
        )),
        Some(k) => out.push(check(
            "not_revoked",
            "fail",
            format!(
                "standing at the hub: {}",
                k.iter()
                    .filter_map(Value::as_str)
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        )),
    }
}

fn person(c: &Comb, doc: &Value, p: &Value) -> Value {
    let f = &p["fields"];
    let site = doc["site"].as_str().unwrap_or("");
    let mut reasons = Vec::new();
    let groups = strs(&f["roles"]["groups"]);
    let meta = strs(&f["roles"]["metadata_groups"]).unwrap_or_default();
    match &groups {
        None => reasons
            .push("its group list is unrecorded, so its tier cannot be read (§4)".to_string()),
        Some(gs) => {
            for g in gs.iter().chain(meta.iter()) {
                if let Some(p) = privileged_group(g) {
                    reasons.push(format!("holds {g} ({p})"));
                }
            }
        }
    }
    match f["roles"]["netbird_role"].as_str() {
        Some(r) if PRIVILEGED_ROLES.contains(&r) => reasons.push(format!("NetBird role {r}")),
        _ => {}
    }
    let handle = f["handle"].as_str().unwrap_or("");
    if c.approvers.iter().any(|(h, _)| h == handle) {
        reasons.push("on goatnet_rebuild_approvers".into());
    }
    reasons.dedup();

    let mut checks = Vec::new();
    let mut indicators = Vec::new();
    if is_unrecorded(&f["sponsor"]) {
        checks.push(check("declared_or_sponsored", "unrecorded", "no sponsor is recorded (the bootstrap admin, or onboarded by Ansible); a declaration in the configuration is not read yet"));
        indicators.push(indicator(
            "no_sponsor",
            "no declaration or sponsor explains it",
        ));
    } else {
        checks.push(check(
            "declared_or_sponsored",
            "not_run",
            format!(
                "sponsor {}: whether the sponsor is present and not held {HUB_NOT_READ}",
                f["sponsor"]
            ),
        ));
    }
    hub_checks(c, "kratos", &p["id"], None, &mut checks);
    checks.push(check(
        "within_ceiling",
        "not_run",
        format!("the sponsor's cap (vendors.sponsor_max_tier) {HUB_NOT_READ}"),
    ));
    // ADR 1089's dormancy signal: the later of the person's latest login at any
    // site (last_active, the UTC date from goat_identity_seen,
    // phoenix-provenance.md §4) and the latest last seen of the mesh peers
    // whose peers.user_id is the person (the extract's mesh_peer machines).
    let login = f["last_active"]
        .as_str()
        .and_then(|d| chrono::NaiveDate::parse_from_str(d, "%Y-%m-%d").ok());
    let peers: Vec<&Value> = doc["machines"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|m| {
            m["fields"]["kind"] == "mesh_peer"
                && m["fields"]["sponsor"].as_str().is_some()
                && m["fields"]["sponsor"] == p["id"]
        })
        .collect();
    let mesh = peers
        .iter()
        .filter_map(|m| time_of(&m["fields"]["last_seen"]))
        .max()
        .map(|t| t.date_naive());
    // A linked peer whose last seen the extract does not hold (NetBird keeps
    // it in peer_connections, local to its site): the mesh part is unknown.
    let mesh_unrecorded = peers
        .iter()
        .find(|m| is_unrecorded(&m["fields"]["last_seen"]))
        .map(|m| {
            m["fields"]["last_seen"]["unrecorded"]
                .as_str()
                .unwrap_or("a mesh peer's last seen is unrecorded")
                .to_string()
        });
    // No login date in the extract (no goat_identity_seen at this site, or no
    // row for the person): an old mesh date cannot say the person is unused.
    let login_unrecorded = login.is_none().then(|| {
        f["last_active"]["unrecorded"]
            .as_str()
            .unwrap_or("the extract records no last activity as a date")
            .to_string()
    });
    let today = c.now.date_naive();
    let latest = match (login, mesh) {
        (Some(d), Some(m)) if m > d => Some((m, "a mesh peer last seen")),
        (Some(d), _) => Some((d, "last active")),
        (None, Some(m)) => Some((m, "a mesh peer last seen")),
        (None, None) => None,
    };
    match latest {
        _ if login.is_some_and(|d| d > today) || mesh.is_some_and(|m| m > today) => {
            let (d, what) = match login.filter(|d| *d > today) {
                Some(d) => (d, "last active"),
                None => (mesh.unwrap_or(today), "a mesh peer last seen"),
            };
            checks.push(check(
                "dormancy",
                "fail",
                format!("{what} {d}, after today"),
            ))
        }
        Some((d, what)) if (today - d).num_days() <= c.dormancy_days => {
            checks.push(check("dormancy", "pass", format!("{what} {d}")))
        }
        // Older than the threshold, but a linked peer's last seen or the
        // person's last login is not known: the evidence cannot say the
        // person is unused.
        Some((d, what)) if mesh_unrecorded.is_some() || login_unrecorded.is_some() => {
            checks.push(check(
                "dormancy",
                "unrecorded",
                format!(
                    "{what} {d}, more than {} days ago, and {}",
                    c.dormancy_days,
                    mesh_unrecorded.or(login_unrecorded).unwrap_or_default()
                ),
            ))
        }
        Some((d, what)) => {
            checks.push(check(
                "dormancy",
                "fail",
                format!("{what} {d}, more than {} days ago", c.dormancy_days),
            ));
            indicators.push(indicator(
                "dormant",
                format!("unused for more than {} days", c.dormancy_days),
            ));
        }
        None => checks.push(check(
            "dormancy",
            "unrecorded",
            mesh_unrecorded.or(login_unrecorded).unwrap_or_default(),
        )),
    }
    if let Some(o) = f["owner_site"].as_str() {
        if o != site && !o.is_empty() {
            indicators.push(indicator("owner_site", format!("owned by {o}, not {site}")));
        }
    } else if f["owner_site"]["node"].is_string() {
        // A recorded owner that maps to no single site is not this site's.
        indicators.push(indicator(
            "owner_site",
            format!(
                "owned by no single site, not {site}: {}",
                f["owner_site"]["unrecorded"].as_str().unwrap_or("")
            ),
        ));
    }
    if let (Some(t), Some(taken)) = (
        time_of(&f["last_credential_change"]),
        time_of(&doc["taken_at"]),
    ) {
        if taken - t <= chrono::Duration::days(c.recent_change_days) && t <= taken {
            indicators.push(indicator(
                "recent_change",
                format!(
                    "a credential changed at {} , within {} days before the extract",
                    t.format("%Y-%m-%dT%H:%M:%SZ"),
                    c.recent_change_days
                ),
            ));
        }
    }
    element("person", p, reasons, checks, indicators)
}

fn machine(c: &Comb, p: &Value) -> Value {
    let f = &p["fields"];
    let kind = f["kind"].as_str().unwrap_or("");
    let mut reasons = Vec::new();
    let mut checks = Vec::new();
    let mut indicators = Vec::new();
    if kind == "slot" {
        match f["class"].as_str() {
            Some(cl) if PRIVILEGED_CLASSES.contains(&cl.to_lowercase().as_str()) => {
                reasons.push(format!("class {cl}"))
            }
            Some(_) => {}
            None => reasons.push("its class is unrecorded, so its tier cannot be read (§4)".into()),
        }
        match f["fabric_certificate"]["not_after"]
            .as_str()
            .and_then(|t| time_of(&json!(t)))
        {
            Some(t) if t > c.now => checks.push(check(
                "credentials_unexpired",
                "pass",
                format!(
                    "fabric certificate valid until {}",
                    t.format("%Y-%m-%dT%H:%M:%SZ")
                ),
            )),
            Some(t) => checks.push(check(
                "credentials_unexpired",
                "fail",
                format!(
                    "fabric certificate expired at {}",
                    t.format("%Y-%m-%dT%H:%M:%SZ")
                ),
            )),
            None => checks.push(check(
                "credentials_unexpired",
                "unrecorded",
                "no current fabric certificate is recorded",
            )),
        }
    } else {
        for g in strs(&f["groups"]).unwrap_or_default() {
            let up = g.to_uppercase();
            if up.ends_with("-INFRA") || privileged_group(&g).is_some() {
                reasons.push(format!("in mesh group {g}"));
            }
        }
        match time_of(&f["last_seen"]) {
            Some(t) if c.now - t <= chrono::Duration::days(c.dormancy_days) => checks.push(check(
                "dormancy",
                "pass",
                format!("last seen {}", t.format("%Y-%m-%dT%H:%M:%SZ")),
            )),
            Some(t) => {
                checks.push(check(
                    "dormancy",
                    "fail",
                    format!(
                        "last seen {}, more than {} days ago",
                        t.format("%Y-%m-%dT%H:%M:%SZ"),
                        c.dormancy_days
                    ),
                ));
                indicators.push(indicator(
                    "dormant",
                    format!("unused for more than {} days", c.dormancy_days),
                ));
            }
            None => checks.push(check(
                "dormancy",
                "unrecorded",
                "the peer's last seen is not recorded at the hub",
            )),
        }
    }
    if is_unrecorded(&f["sponsor"]) {
        checks.push(check(
            "declared_or_sponsored",
            "unrecorded",
            "no custodian or owner is recorded",
        ));
        indicators.push(indicator(
            "no_sponsor",
            "no declaration or sponsor explains it",
        ));
    } else {
        checks.push(check(
            "declared_or_sponsored",
            "not_run",
            format!(
                "sponsor {}: whether the sponsor is present and not held {HUB_NOT_READ}",
                f["sponsor"]
            ),
        ));
    }
    if kind == "slot" {
        hub_checks(
            c,
            "portal",
            &p["id"],
            Some(("serial", &f["fabric_certificate"]["serial"])),
            &mut checks,
        );
    } else {
        hub_checks(
            c,
            "netbird",
            &p["id"],
            Some(("key", &f["mesh_key"])),
            &mut checks,
        );
    }
    checks.push(check(
        "within_ceiling",
        "unrecorded",
        "no table on main lists the groups a machine class may hold (phoenix-import.md §10)",
    ));
    element(kind, p, reasons, checks, indicators)
}

fn element(
    kind: &str,
    e: &Value,
    reasons: Vec<String>,
    checks: Vec<Value>,
    indicators: Vec<Value>,
) -> Value {
    let privileged = !reasons.is_empty();
    let passes = checks.iter().all(|c| c["result"] == "pass") && indicators.is_empty();
    // Report-only: an element is released only when every check ran and
    // passed and it is routine; a privileged one waits for its approval (§7).
    let verdict = if passes && !privileged {
        "released"
    } else {
        "held"
    };
    json!({
        "kind": kind,
        "id": e["id"],
        "tier": if privileged { "privileged" } else { "routine" },
        "tier_reason": if privileged { reasons.join("; ") } else { "no privileged role, group, class or key".to_string() },
        "checks": checks,
        "indicators": indicators,
        "verdict": verdict,
    })
}

/// Every element of the extract with its tier, checks, indicators and
/// verdict, sorted by kind then id.
pub fn comb(c: &Comb, doc: &Value) -> Vec<Value> {
    let arr = |k: &str| doc[k].as_array().cloned().unwrap_or_default();
    let mut out: Vec<Value> = arr("people").iter().map(|p| person(c, doc, p)).collect();
    out.extend(arr("machines").iter().map(|m| machine(c, m)));
    out.extend(arr("processes").iter().map(|p| {
        json!({
            "kind": p["kind"],
            "id": p["id"],
            "tier": "routine",
            "tier_reason": "a process is created again by the deploy where the configuration declares it, never carried (phoenix-import.md §2)",
            "checks": [],
            "indicators": [],
            "verdict": "not_created",
        })
    }));
    out.sort_by_key(|e| (e["kind"].to_string(), e["id"].to_string()));
    out
}

/// The validation record (phoenix-import.md §8).
/// The one-page privileged review (ADR 1319 decision 10): every privileged
/// element with its tier reason, checks and indicators, the drift count, and,
/// for an eviction, the sections later phases fill. It names the extract and the
/// validation record by SHA-256, so an approval of it cannot be moved.
pub fn review_page(
    record: &Value,
    extract: &Value,
    validation: &str,
    validation_sha256: &str,
) -> Value {
    let handle_of = |id: &Value| {
        extract["people"]
            .as_array()
            .and_then(|a| a.iter().find(|p| p["id"] == *id))
            .map(|p| p["fields"]["handle"].clone())
            .unwrap_or(Value::Null)
    };
    let privileged: Vec<Value> = record["elements"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter(|e| e["tier"] == "privileged")
                .map(|e| {
                    let mut e = e.clone();
                    if e["kind"] == "person" {
                        e["handle"] = handle_of(&e["id"]);
                    }
                    e
                })
                .collect()
        })
        .unwrap_or_default();
    let mut page = json!({
        "schema": REVIEW_SCHEMA,
        "goatnet": record["goatnet"],
        "site": record["site"],
        "extract": record["extract"],
        "extract_sha256": record["extract_sha256"],
        "extract_signer": record["extract_signer"],
        "mode": record["mode"],
        "drift_count": record["drift_count"],
        "validation": validation,
        "validation_sha256": validation_sha256,
        "taken_at": record["taken_at"],
        "privileged": privileged,
    });
    if record["mode"] == "eviction" {
        page["eviction"] = json!({"passkey_ceremonies": [], "endpoints": [], "accepted_risks": [], "root_of_trust": []});
    }
    page
}

/// Whether `approver` may sign `page` (ADR 1319 decision 10): on the
/// approvers list, not the extract's signer, and not a person listed on the
/// page (by handle, or by an email handle's part before '@').
pub fn approver_problem(
    page: &Value,
    approvers: &[(String, String)],
    approver: &str,
) -> Option<String> {
    if !approvers.iter().any(|(h, _)| h == approver) {
        return Some(format!("{approver} is not on goatnet_rebuild_approvers"));
    }
    if page["extract_signer"].as_str() == Some(approver) {
        return Some(format!(
            "{approver} signed the extract, and no one approves their own extract (ADR 1237 D4)"
        ));
    }
    let listed = page["privileged"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|e| {
            e["handle"]
                .as_str()
                .is_some_and(|h| h == approver || h.split('@').next() == Some(approver))
        });
    if listed {
        return Some(format!("{approver} is a privileged element on this page; another approver signs it (a second page for an approver on the page is designed, not built)"));
    }
    None
}

/// `goatbuilder import --approve <review page>`: check the page against the
/// verified extract and the approver, then write and sign the approval.
fn approve(
    o: &Options,
    v: &Verified,
    page_path: &Path,
    approvers: &[(String, String)],
    mut checks: Vec<crate::Check>,
) -> Result<Report> {
    let r = |what: String| coded("GB-681", what);
    let bytes = std::fs::read(page_path).map_err(|e| {
        r(format!(
            "cannot read the review page {}: {e}",
            page_path.display()
        ))
    })?;
    let page: Value = serde_json::from_slice(&bytes)
        .map_err(|e| r(format!("{} is not JSON: {e}", page_path.display())))?;
    if extract::canonical(&page)?.as_bytes() != bytes.as_slice() {
        return Err(r(format!("{} is not in canonical form (RFC 8785), so it is not the page goatbuilder import wrote", page_path.display())));
    }
    if page["schema"] != REVIEW_SCHEMA || page["goatnet"] != o.env || page["site"] != o.site {
        return Err(r(format!(
            "{} is not a {REVIEW_SCHEMA} page of goatnet {} site {}",
            page_path.display(),
            o.env,
            o.site
        )));
    }
    if page["extract_sha256"].as_str() != Some(v.sha256.as_str()) {
        return Err(r(format!(
            "the page names extract sha256 {}, and --extract is {}",
            page["extract_sha256"], v.sha256
        )));
    }
    // The page is not signed; the validation record it names is. Verify that
    // record and rebuild the page from it, so the approver signs exactly what
    // the signed comb found (ADR 1237 D4).
    let vname = page["validation"].as_str().unwrap_or("");
    if vname.is_empty() || vname.contains('/') {
        return Err(r(format!(
            "{} names no validation record beside it",
            page_path.display()
        )));
    }
    let vpath = page_path.parent().unwrap_or(Path::new(".")).join(vname);
    let vbytes = std::fs::read(&vpath).map_err(|e| {
        r(format!(
            "cannot read the validation record {} the page names: {e}",
            vpath.display()
        ))
    })?;
    let vsha = sha256_hex(&vbytes);
    if page["validation_sha256"].as_str() != Some(vsha.as_str()) {
        return Err(r(format!(
            "{} has sha256 {vsha}, and the page names {}",
            vpath.display(),
            page["validation_sha256"]
        )));
    }
    let vrec: Value = serde_json::from_slice(&vbytes)
        .map_err(|e| r(format!("{} is not JSON: {e}", vpath.display())))?;
    let vsigner = vrec["signer"].as_str().unwrap_or("");
    let vsig = PathBuf::from(format!("{}.sig", vpath.display()));
    extract::verify_in(&vpath, &vsig, vsigner, &extract::allowed_signers(approvers, NAMESPACE), NAMESPACE).map_err(|e| {
        r(format!("the validation record {} does not verify as signed by {vsigner} on goatnet_rebuild_approvers: {e:#}", vpath.display()))
    })?;
    if extract::canonical(&review_page(&vrec, &v.doc, vname, &vsha))?.as_bytes() != bytes.as_slice()
    {
        return Err(r(format!(
            "{} differs from the page its signed validation record {} gives: it was edited",
            page_path.display(),
            vpath.display()
        )));
    }
    let approver = o.signer.trim();
    if let Some(p) = approver_problem(&page, approvers, approver) {
        return Err(r(p));
    }
    let ids: BTreeSet<&str> = page["privileged"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|e| e["id"].as_str())
        .collect();
    let mut struck: Vec<String> = o
        .strike
        .iter()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect();
    struck.sort();
    struck.dedup();
    if let Some(x) = struck.iter().find(|x| !ids.contains(x.as_str())) {
        return Err(r(format!(
            "--strike {x}: not a privileged element on this page"
        )));
    }
    let name = page_path
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let approval = json!({
        "schema": APPROVAL_SCHEMA,
        "goatnet": o.env,
        "site": o.site,
        "review": name,
        "review_sha256": sha256_hex(&bytes),
        "extract_sha256": v.sha256,
        "approver": approver,
        "approved": ids.iter().filter(|i| !struck.iter().any(|s| s == *i)).collect::<Vec<_>>(),
        "struck": struck,
        "approved_at": chrono::Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string(),
    });
    let out = PathBuf::from(format!(
        "{}.approval.json",
        page_path.display().to_string().trim_end_matches(".json")
    ));
    if out.exists() {
        return Err(r(format!(
            "{} exists: this page is approved already; an approval is never overwritten",
            out.display()
        )));
    }
    std::fs::write(&out, extract::canonical(&approval)?.as_bytes())
        .map_err(|e| r(format!("could not write {}: {e}", out.display())))?;
    let allowed = extract::allowed_signers(approvers, REVIEW_NAMESPACE);
    let sig = match extract::sign_in(&out, o.key, approver, &allowed, REVIEW_NAMESPACE) {
        Ok(s) => s,
        Err(e) => {
            let _ = std::fs::remove_file(&out);
            return Err(e);
        }
    };
    checks.push(row(
        "approved",
        true,
        format!("{} and {}: {} privileged element(s) approved, {} struck (they stay held), by {approver}", out.display(), sig.display(), approval["approved"].as_array().map(Vec::len).unwrap_or(0), approval["struck"].as_array().map(Vec::len).unwrap_or(0)),
    ));
    Ok(Report::new("import", checks, EXIT_REFUSED))
}

pub fn record(o: &Options, v: &Verified, elements: Vec<Value>, taken_at: &str) -> Value {
    let count = |verdict: &str| elements.iter().filter(|e| e["verdict"] == verdict).count();
    json!({
        "schema": SCHEMA,
        "goatnet": o.env,
        "site": o.site,
        "extract": o.extract.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default(),
        "extract_sha256": v.sha256,
        "extract_signer": v.doc["signer"],
        "mode": v.doc["mode"],
        "drift_count": v.drift_count,
        "signer": o.signer.trim(),
        "taken_at": taken_at,
        "report_only": true,
        "counts": { "released": count("released"), "held": count("held"), "not_created": count("not_created") },
        "elements": elements,
    })
}

/// The hub's copy of the extract's elements, read by import-read.yml at the
/// hub's inventory group; returns the rows and the group read.
fn read_hub(repo: &Path, o: &Options, doc: &Value) -> Result<(HubRows, String)> {
    let site_group = format!("{}_hosts", o.site.replace('-', "_"));
    let plain = |g: &str| {
        crate::joinnode::group_value(repo, g, "goatnet_hub_site")
            .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
            .filter(|v| !v.is_empty() && !v.contains("{{"))
    };
    let Some(hub) = plain(&site_group).or_else(|| plain("all")) else {
        return Err(refuse(format!("{} names no hub (goatnet_hub_site in group_vars/{site_group}/ or group_vars/all): the import reads the hub's copy of each element. Name the hub there, or pass --offline when no hub runs (phoenix-import.md §9)", o.site)));
    };
    let Some(group) = crate::joinnode::hub_group(repo, &hub) else {
        return Err(refuse(format!("no inventory group <site_id>_hosts is the hub {hub}, so the hub cannot be read. Correct goatnet_hub_site, or pass --offline")));
    };
    let ids = |key: &str, kind: Option<&str>| -> Vec<Value> {
        doc[key]
            .as_array()
            .map(|a| {
                a.iter()
                    .filter(|e| kind.is_none_or(|k| e["fields"]["kind"] == k))
                    .map(|e| e["id"].clone())
                    .collect()
            })
            .unwrap_or_default()
    };
    let dir = extract::RowsDir::new()?;
    let vars = json!({
        "import_read_group": group,
        "import_read_people": ids("people", None),
        "import_read_peers": ids("machines", Some("mesh_peer")),
        "import_read_slots": ids("machines", Some("slot")),
        "import_read_dest": dir.0.display().to_string(),
    });
    let r = repo.display().to_string();
    let cmd = format!(
        "cd '{r}/ops/ansible' && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws {} -- ../scripts/ansible-preflight.sh {} import-read.yml --limit {} -e {}",
        sh_word(&crate::settings::aws_profile(repo)),
        crate::joinnode::inventories_of(o.via),
        sh_word(&group),
        sh_quote(&vars.to_string()),
    );
    let status = extract::bash(repo, &cmd)?;
    if !status.success() {
        return Err(refuse(format!("import-read.yml exited {} at {group}: the play's message says why. Nothing was written", status.code().unwrap_or(1))));
    }
    Ok((HubRows::read(&dir.0)?, group))
}

pub fn run(repo: &Path, o: &Options) -> Result<Report> {
    let site_group = format!("{}_hosts", o.site.replace('-', "_"));
    let approvers = extract::approvers(repo, &site_group)?;
    let Some((_, listed)) = approvers.iter().find(|(h, _)| h == o.signer.trim()) else {
        return Err(refuse(format!("--signer {}: not on goatnet_rebuild_approvers; the person who runs the import signs its record", o.signer.trim())));
    };
    let (lt, lb) = extract::key_words(listed).unwrap_or_default();
    if !extract::SK_TYPES.contains(&lt.as_str())
        || extract::public_key(o.key)? != format!("{lt} {lb}")
    {
        return Err(refuse(format!(
            "--key {} is not the FIDO2 key goatnet_rebuild_approvers lists for {}",
            o.key.display(),
            o.signer.trim()
        )));
    }
    let v = verify_extract(o, &approvers)?;
    if let Some(page) = o.approve {
        let checks = vec![row(
            "extract",
            true,
            format!("{} verifies (sha256 {})", o.extract.display(), v.sha256),
        )];
        return approve(o, &v, page, &approvers, checks);
    }
    let mut checks = vec![row(
        "extract",
        true,
        format!(
            "{} verifies, signed by {} (sha256 {}), mode {}",
            o.extract.display(),
            v.doc["signer"].as_str().unwrap_or(""),
            v.sha256,
            v.doc["mode"].as_str().unwrap_or("?")
        ),
    )];
    if v.doc["signer"].as_str() == Some(o.signer.trim()) {
        checks.push(row("note", true, "the import's signer also signed the extract: they may run the comb, never approve its elements (ADR 1237 D4)".into()));
    }
    let hub = if o.offline {
        checks.push(row("hub", true, OFFLINE.into()));
        None
    } else {
        let (h, at) = read_hub(repo, o, &v.doc)?;
        checks.push(row("hub", true, format!("read at {at} (import-read.yml)")));
        Some(h)
    };
    let now = chrono::Utc::now();
    let elements = comb(
        &Comb {
            approvers: &approvers,
            now,
            recent_change_days: o.recent_change_days,
            dormancy_days: o.dormancy_days,
            hub: hub.as_ref(),
        },
        &v.doc,
    );
    let taken_at = now.format("%Y-%m-%dT%H:%M:%SZ").to_string();
    let doc = record(o, &v, elements, &taken_at);
    checks.push(row(
        "comb",
        true,
        format!("{} released, {} held, {} not created (report-only: nothing is held or released in the stores)", doc["counts"]["released"], doc["counts"]["held"], doc["counts"]["not_created"]),
    ));
    if o.dry_run {
        checks.push(row(
            "note",
            true,
            "dry run: no validation record was written".into(),
        ));
        return Ok(Report::new("import", checks, EXIT_REFUSED));
    }
    let bytes = extract::canonical(&doc)?;
    let dir = o
        .out
        .map(Path::to_path_buf)
        .unwrap_or_else(|| PathBuf::from("."));
    let file = dir.join(format!(
        "{}-{}.validation.json",
        o.site,
        now.format("%Y%m%dT%H%M%SZ")
    ));
    std::fs::write(&file, bytes.as_bytes())
        .map_err(|e| refuse(format!("could not write {}: {e}", file.display())))?;
    let allowed = extract::allowed_signers(&approvers, NAMESPACE);
    let sig = match extract::sign_in(&file, o.key, o.signer.trim(), &allowed, NAMESPACE) {
        Ok(s) => s,
        Err(e) => {
            let _ = std::fs::remove_file(&file);
            let _ = std::fs::remove_file(format!("{}.sig", file.display()));
            return Err(e);
        }
    };
    let vsha = sha256_hex(bytes.as_bytes());
    checks.push(row(
        "written",
        true,
        format!("{} and {} (sha256 {vsha})", file.display(), sig.display()),
    ));
    let vname = file
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    let page = review_page(&doc, &v.doc, &vname, &vsha);
    let page_file = dir.join(format!(
        "{}-{}.review.json",
        o.site,
        now.format("%Y%m%dT%H%M%SZ")
    ));
    std::fs::write(&page_file, extract::canonical(&page)?.as_bytes())
        .map_err(|e| refuse(format!("could not write {}: {e}", page_file.display())))?;
    checks.push(row(
        "review",
        true,
        format!(
            "{}: {} privileged element(s) for one approver who is not the extract's signer nor on the page: goatbuilder import ... --approve {}",
            page_file.display(),
            page["privileged"].as_array().map(Vec::len).unwrap_or(0),
            page_file.display()
        ),
    ));
    Ok(Report::new("import", checks, EXIT_REFUSED))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn code(e: anyhow::Error) -> String {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.to_string())
            .unwrap_or_default()
    }

    fn doc() -> Value {
        json!({
            "schema": "goat-site-extract/v1", "goatnet": "zagros", "site": "zagros-b", "source": "hub",
            "read_at": "zagros", "taken_at": "2026-12-09T00:00:00Z", "signer": "ana", "mode": "hygiene",
            "people": [
                {"id": "a1", "fields": {"handle": "al@example.org", "roles": {"groups": ["ZAGROS-PLATFORM-ADMIN"], "metadata_groups": [], "netbird_role": "user"},
                  "owner_site": "zagros-b", "sponsor": "ana", "last_active": "2026-11-26", "last_credential_change": "2026-12-05T00:00:00Z"}},
                {"id": "b2", "fields": {"handle": "bo@example.org", "roles": {"groups": ["users"], "metadata_groups": null, "netbird_role": "user"},
                  "owner_site": "zagros", "sponsor": {"unrecorded": "x"}, "last_active": "2026-11-25", "last_credential_change": "2026-01-01T00:00:00Z"}},
                {"id": "c3", "fields": {"handle": "cy@example.org", "roles": {"groups": {"unrecorded": "x"}, "netbird_role": "owner"}, "sponsor": "ana"}}
            ],
            "machines": [
                {"id": "f00", "fields": {"kind": "slot", "class": "SENSOR", "sponsor": "ana", "fabric_certificate": {"not_after": "2027-01-01T00:00:00Z"}}},
                {"id": "f01", "fields": {"kind": "slot", "class": "infra", "sponsor": "ana", "fabric_certificate": {"not_after": "2026-01-01T00:00:00Z"}}},
                {"id": "pb1", "fields": {"kind": "mesh_peer", "groups": ["ZAGROS-INFRA"], "sponsor": "b2", "last_seen": "2026-12-08T00:00:00Z"}},
                {"id": "pb2", "fields": {"kind": "mesh_peer", "groups": [], "sponsor": "b2", "last_seen": "2026-10-01T00:00:00Z"}}
            ],
            "processes": [{"kind": "oauth_client", "id": "portal-zagros-b", "fields": {}}]
        })
    }

    fn comb_of(d: &Value) -> Vec<Value> {
        let approvers = vec![(
            "ana".to_string(),
            "sk-ssh-ed25519@openssh.com AAAA".to_string(),
        )];
        let c = Comb {
            approvers: &approvers,
            now: chrono::DateTime::parse_from_rfc3339("2026-12-10T00:00:00Z")
                .unwrap()
                .into(),
            recent_change_days: 7,
            dormancy_days: 14,
            hub: None,
        };
        comb(&c, d)
    }

    fn comb_with(d: &Value, hub: &HubRows) -> Vec<Value> {
        let approvers = vec![(
            "ana".to_string(),
            "sk-ssh-ed25519@openssh.com AAAA".to_string(),
        )];
        let c = Comb {
            approvers: &approvers,
            now: chrono::DateTime::parse_from_rfc3339("2026-12-10T00:00:00Z")
                .unwrap()
                .into(),
            recent_change_days: 7,
            dormancy_days: 14,
            hub: Some(hub),
        };
        comb(&c, d)
    }

    #[test]
    fn the_hub_read_decides_still_enrolled_and_not_revoked() {
        let mut d = doc();
        d["machines"][0]["fields"]["fabric_certificate"]["serial"] = json!("0a");
        d["machines"][2]["fields"]["mesh_key"] = json!("wg1=");
        d["machines"][3]["fields"]["mesh_key"] = json!("wg2=");
        let hub = HubRows {
            kratos: json!([
                {"id": "a1", "present": true, "state": "active", "standing": []},
                {"id": "b2", "present": true, "state": "inactive", "standing": ["kratos.identity"]},
                {"id": "c3", "present": false, "state": null, "standing": []}
            ]),
            netbird: json!([
                {"id": "pb1", "present": true, "key": "wg1=", "standing": null},
                {"id": "pb2", "present": true, "key": "other=", "standing": ["netbird.hold"]}
            ]),
            portal: json!([
                {"id": "f00", "present": true, "revoked": false, "serial": "0a"},
                {"id": "f01", "present": true, "revoked": true, "serial": "0b"}
            ]),
        };
        let es = comb_with(&d, &hub);
        let r = |id: &str, name: &str| check_result(find(&es, id), name).to_string();
        assert_eq!(
            (r("a1", "still_enrolled"), r("a1", "not_revoked")),
            ("pass".into(), "pass".into())
        );
        assert_eq!(r("b2", "not_revoked"), "fail");
        assert_eq!(r("c3", "still_enrolled"), "fail");
        assert_eq!(
            (r("pb1", "still_enrolled"), r("pb1", "not_revoked")),
            ("pass".into(), "unrecorded".into())
        );
        assert_eq!(
            (r("pb2", "still_enrolled"), r("pb2", "not_revoked")),
            ("fail".into(), "fail".into())
        );
        assert_eq!(
            (r("f00", "still_enrolled"), r("f00", "not_revoked")),
            ("pass".into(), "pass".into())
        );
        assert_eq!(
            (r("f01", "still_enrolled"), r("f01", "not_revoked")),
            ("fail".into(), "fail".into())
        );
        let mut no_portal = HubRows {
            portal: Value::Null,
            ..hub
        };
        no_portal.kratos = json!([]);
        let es = comb_with(&d, &no_portal);
        assert_eq!(
            check_result(find(&es, "f00"), "still_enrolled"),
            "unrecorded"
        );
        assert_eq!(check_result(find(&es, "a1"), "still_enrolled"), "fail");
    }

    fn page() -> Value {
        let es = comb_of(&doc());
        let o = Options {
            env: "zagros",
            site: "zagros-b",
            extract: Path::new("/x/zagros-b-1.extract.json"),
            signer: "bo",
            key: Path::new("/k"),
            out: None,
            recent_change_days: 7,
            dormancy_days: 14,
            dry_run: true,
            offline: true,
            via: "mesh",
            approve: None,
            strike: &[],
        };
        let v = Verified {
            doc: doc(),
            sha256: "ab".into(),
            drift_count: json!(3),
        };
        let r = record(&o, &v, es, "2026-12-10T00:00:00Z");
        review_page(&r, &doc(), "zagros-b-1.validation.json", "cd")
    }

    #[test]
    fn the_review_page_lists_the_privileged_elements_with_their_handles() {
        let p = page();
        assert_eq!(p["schema"], REVIEW_SCHEMA);
        let ids: Vec<&str> = p["privileged"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["id"].as_str().unwrap())
            .collect();
        assert_eq!(ids, ["pb1", "a1", "c3", "f01"]);
        assert_eq!(p["privileged"][1]["handle"], "al@example.org");
        assert_eq!(
            (
                p["extract_sha256"].as_str(),
                p["validation_sha256"].as_str(),
                p["drift_count"].as_i64()
            ),
            (Some("ab"), Some("cd"), Some(3))
        );
        assert!(
            p.get("eviction").is_none(),
            "a hygiene page carries no eviction sections"
        );
        extract::canonical(&p).unwrap();
    }

    #[test]
    fn an_approver_off_the_list_the_extract_signer_or_on_the_page_is_refused() {
        let p = page();
        let list: Vec<(String, String)> = ["ana", "al", "dee"]
            .iter()
            .map(|h| (h.to_string(), "sk-ssh-ed25519@openssh.com AAAA".to_string()))
            .collect();
        assert!(approver_problem(&p, &list, "zed")
            .unwrap()
            .contains("not on"));
        assert!(approver_problem(&p, &list, "ana")
            .unwrap()
            .contains("signed the extract"));
        assert!(approver_problem(&p, &list, "al")
            .unwrap()
            .contains("privileged element on this page"));
        assert_eq!(approver_problem(&p, &list, "dee"), None);
    }

    #[test]
    fn an_approval_is_signed_names_the_page_and_its_strikes_and_refuses_an_edited_page() {
        let dir = tempfile::tempdir().unwrap();
        let keygen = |name: &str| -> (PathBuf, String) {
            let key = dir.path().join(name);
            assert!(std::process::Command::new("ssh-keygen")
                .args(["-q", "-t", "ed25519", "-N", "", "-C", name, "-f"])
                .arg(&key)
                .status()
                .unwrap()
                .success());
            let pubkey = std::fs::read_to_string(dir.path().join(format!("{name}.pub"))).unwrap();
            (
                key,
                pubkey
                    .split_whitespace()
                    .take(2)
                    .collect::<Vec<_>>()
                    .join(" "),
            )
        };
        let (bo_key, bo_pub) = keygen("bo");
        let (dee_key, dee_pub) = keygen("dee");
        let list = vec![("bo".to_string(), bo_pub), ("dee".to_string(), dee_pub)];
        // The import, run by bo: the signed validation record and the page beside it.
        let o = Options {
            env: "zagros",
            site: "zagros-b",
            extract: Path::new("/x/zagros-b-1.extract.json"),
            signer: "bo",
            key: &bo_key,
            out: None,
            recent_change_days: 7,
            dormancy_days: 14,
            dry_run: false,
            offline: true,
            via: "mesh",
            approve: None,
            strike: &[],
        };
        let v = Verified {
            doc: doc(),
            sha256: "ab".into(),
            drift_count: json!(3),
        };
        let rec = record(&o, &v, comb_of(&doc()), "2026-12-10T00:00:00Z");
        let vfile = dir.path().join("zagros-b-1.validation.json");
        let vbytes = extract::canonical(&rec).unwrap();
        std::fs::write(&vfile, &vbytes).unwrap();
        extract::sign_in(
            &vfile,
            &bo_key,
            "bo",
            &extract::allowed_signers(&list, NAMESPACE),
            NAMESPACE,
        )
        .unwrap();
        let page_file = dir.path().join("zagros-b-1.review.json");
        let page = review_page(
            &rec,
            &doc(),
            "zagros-b-1.validation.json",
            &sha256_hex(vbytes.as_bytes()),
        );
        let bytes = extract::canonical(&page).unwrap();
        std::fs::write(&page_file, &bytes).unwrap();
        // The approval, by dee, striking c3.
        let strike = vec!["c3".to_string()];
        let a_o = Options {
            signer: "dee",
            key: &dee_key,
            approve: Some(&page_file),
            strike: &strike,
            ..o
        };
        approve(&a_o, &v, &page_file, &list, Vec::new()).unwrap();
        let out = dir.path().join("zagros-b-1.review.approval.json");
        let a: Value = serde_json::from_str(&std::fs::read_to_string(&out).unwrap()).unwrap();
        assert_eq!(
            (a["approver"].as_str(), a["review_sha256"].as_str()),
            (Some("dee"), Some(sha256_hex(bytes.as_bytes()).as_str()))
        );
        assert_eq!(a["struck"], json!(["c3"]));
        assert_eq!(a["approved"], json!(["a1", "f01", "pb1"]));
        extract::verify_in(
            &out,
            &PathBuf::from(format!("{}.sig", out.display())),
            "dee",
            &extract::allowed_signers(&list, REVIEW_NAMESPACE),
            REVIEW_NAMESPACE,
        )
        .unwrap();
        let bad = vec!["zz".to_string()];
        let e = approve(
            &Options {
                strike: &bad,
                ..a_o
            },
            &v,
            &page_file,
            &list,
            Vec::new(),
        )
        .err()
        .unwrap();
        assert_eq!(code(e), "GB-681");
        let again = approve(&a_o, &v, &page_file, &list, Vec::new())
            .err()
            .unwrap();
        assert!(
            format!("{again:#}").contains("approved already"),
            "{again:#}"
        );
        // A page edited and saved back in canonical form is refused: it is not
        // the page the signed validation record gives.
        let mut edited = page.clone();
        edited["privileged"][0]["tier_reason"] = json!("nothing to see");
        let edited_file = dir.path().join("zagros-b-2.review.json");
        std::fs::write(&edited_file, extract::canonical(&edited).unwrap()).unwrap();
        let e = approve(
            &Options {
                approve: Some(&edited_file),
                ..a_o
            },
            &v,
            &edited_file,
            &list,
            Vec::new(),
        )
        .err()
        .unwrap();
        assert!(format!("{e:#}").contains("differs"), "{e:#}");
        // A page whose validation record was changed after it was signed is refused.
        let mut forged = rec.clone();
        forged["counts"]["held"] = json!(0);
        let fbytes = extract::canonical(&forged).unwrap();
        let ffile = dir.path().join("zagros-b-3.validation.json");
        std::fs::write(&ffile, &fbytes).unwrap();
        std::fs::copy(
            format!("{}.sig", vfile.display()),
            format!("{}.sig", ffile.display()),
        )
        .unwrap();
        let fpage_file = dir.path().join("zagros-b-3.review.json");
        std::fs::write(
            &fpage_file,
            extract::canonical(&review_page(
                &forged,
                &doc(),
                "zagros-b-3.validation.json",
                &sha256_hex(fbytes.as_bytes()),
            ))
            .unwrap(),
        )
        .unwrap();
        let e = approve(
            &Options {
                approve: Some(&fpage_file),
                ..a_o
            },
            &v,
            &fpage_file,
            &list,
            Vec::new(),
        )
        .err()
        .unwrap();
        assert!(format!("{e:#}").contains("does not verify"), "{e:#}");
    }

    #[test]
    fn offline_records_the_hub_checks_not_run() {
        let es = comb_of(&doc());
        let c = find(&es, "a1")["checks"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["name"] == "not_revoked")
            .unwrap()
            .clone();
        assert_eq!(c["result"], "not_run");
        assert!(c["detail"].as_str().unwrap().contains("--offline"));
    }

    fn find<'a>(es: &'a [Value], id: &str) -> &'a Value {
        es.iter().find(|e| e["id"] == id).unwrap()
    }

    fn check_result<'a>(e: &'a Value, name: &str) -> &'a str {
        e["checks"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["name"] == name)
            .map(|c| c["result"].as_str().unwrap())
            .unwrap_or("absent")
    }

    #[test]
    fn a_signed_extract_verifies_with_its_drift_count_and_an_edited_one_is_refused() {
        let dir = tempfile::tempdir().unwrap();
        let key = dir.path().join("ana");
        let st = std::process::Command::new("ssh-keygen")
            .args(["-q", "-t", "ed25519", "-N", "", "-C", "ana", "-f"])
            .arg(&key)
            .status()
            .unwrap();
        assert!(st.success());
        let pubkey = std::fs::read_to_string(dir.path().join("ana.pub")).unwrap();
        let approvers = vec![(
            "ana".to_string(),
            pubkey
                .split_whitespace()
                .take(2)
                .collect::<Vec<_>>()
                .join(" "),
        )];
        let allowed = extract::allowed_signers(&approvers, extract::NAMESPACE);
        let file = dir.path().join("zagros-b-20261209T000000Z.extract.json");
        let bytes = extract::canonical(&doc()).unwrap();
        std::fs::write(&file, &bytes).unwrap();
        extract::sign_in(&file, &key, "ana", &allowed, extract::NAMESPACE).unwrap();
        let drift = dir.path().join("zagros-b-20261209T000000Z.drift.json");
        let d = json!({"extract_sha256": sha256_hex(bytes.as_bytes()), "drift_count": 2});
        std::fs::write(&drift, extract::canonical(&d).unwrap()).unwrap();
        extract::sign_in(&drift, &key, "ana", &allowed, extract::NAMESPACE).unwrap();
        let o = Options {
            env: "zagros",
            site: "zagros-b",
            extract: &file,
            signer: "ana",
            key: &key,
            out: None,
            recent_change_days: 7,
            dormancy_days: 14,
            dry_run: true,
            offline: true,
            via: "mesh",
            approve: None,
            strike: &[],
        };
        let v = verify_extract(&o, &approvers).unwrap();
        assert_eq!(v.drift_count, json!(2));
        assert_eq!(v.sha256, sha256_hex(bytes.as_bytes()));
        std::fs::write(
            &file,
            bytes
                .replace("zagros-b-users", "zagros-b-admins")
                .replace("\"hygiene\"", "\"eviction\""),
        )
        .unwrap();
        assert_eq!(
            code(verify_extract(&o, &approvers).err().unwrap()),
            "GB-675"
        );
    }

    #[test]
    fn an_extract_of_another_goatnet_site_or_read_at_the_site_is_refused() {
        let d = doc();
        assert!(check_identity(&d, "zagros", "zagros-b").is_ok());
        for (env, site) in [("other", "zagros-b"), ("zagros", "zagros")] {
            assert_eq!(code(check_identity(&d, env, site).unwrap_err()), "GB-675");
        }
        let mut s = d.clone();
        s["source"] = json!("site");
        let e = check_identity(&s, "zagros", "zagros-b").unwrap_err();
        assert!(format!("{e:#}").contains("evidence only"), "{e:#}");
        let mut s = d;
        s["schema"] = json!("goat-site-extract/v0");
        assert!(check_identity(&s, "zagros", "zagros-b").is_err());
    }

    #[test]
    fn tiers_follow_groups_roles_classes_and_unreadable_is_privileged() {
        let es = comb_of(&doc());
        assert_eq!(find(&es, "a1")["tier"], "privileged");
        assert!(find(&es, "a1")["tier_reason"]
            .as_str()
            .unwrap()
            .contains("PLATFORM-ADMIN"));
        assert_eq!(find(&es, "b2")["tier"], "routine");
        let c3 = find(&es, "c3");
        assert_eq!(c3["tier"], "privileged");
        assert!(
            c3["tier_reason"].as_str().unwrap().contains("unrecorded")
                && c3["tier_reason"].as_str().unwrap().contains("owner")
        );
        assert_eq!(find(&es, "f00")["tier"], "routine");
        assert_eq!(find(&es, "f01")["tier"], "privileged");
        assert_eq!(find(&es, "pb1")["tier"], "privileged");
        assert_eq!(find(&es, "pb2")["tier"], "routine");
    }

    #[test]
    fn checks_and_indicators_from_the_extract_and_nothing_is_released_unread() {
        let es = comb_of(&doc());
        assert_eq!(
            check_result(find(&es, "f00"), "credentials_unexpired"),
            "pass"
        );
        assert_eq!(
            check_result(find(&es, "f01"), "credentials_unexpired"),
            "fail"
        );
        assert_eq!(check_result(find(&es, "pb1"), "dormancy"), "pass");
        assert_eq!(check_result(find(&es, "pb2"), "dormancy"), "fail");
        // A person's last active date, 14 days before now: within; 15: dormant.
        assert_eq!(check_result(find(&es, "a1"), "dormancy"), "pass");
        // b2's last login is 15 days before now, but b2's mesh peer pb1 was
        // seen 2026-12-08 (ADR 1089: the later of the two).
        assert_eq!(check_result(find(&es, "b2"), "dormancy"), "pass");
        assert_eq!(check_result(find(&es, "c3"), "dormancy"), "unrecorded");
        let mut ahead = doc();
        ahead["people"][2]["fields"]["last_active"] = json!("2026-12-11");
        assert_eq!(
            check_result(find(&comb_of(&ahead), "c3"), "dormancy"),
            "fail"
        );
        assert_eq!(
            check_result(find(&es, "b2"), "declared_or_sponsored"),
            "unrecorded"
        );
        assert_eq!(check_result(find(&es, "a1"), "still_enrolled"), "not_run");
        let names = |id: &str| -> Vec<String> {
            find(&es, id)["indicators"]
                .as_array()
                .unwrap()
                .iter()
                .map(|i| i["name"].as_str().unwrap().to_string())
                .collect()
        };
        assert_eq!(names("a1"), ["recent_change"]);
        assert_eq!(names("b2"), ["no_sponsor", "owner_site"]);
        // Without pb1, only pb2 (seen 2026-10-01) and the login: dormant.
        let mut gone = doc();
        gone["machines"]
            .as_array_mut()
            .unwrap()
            .retain(|m| m["id"] != "pb1");
        let g = comb_of(&gone);
        assert_eq!(check_result(find(&g, "b2"), "dormancy"), "fail");
        assert!(find(&g, "b2")["indicators"]
            .as_array()
            .unwrap()
            .iter()
            .any(|i| i["name"] == "dormant"));
        // A mesh peer alone is a last activity for a person with no recorded login.
        let mut seen = doc();
        seen["machines"].as_array_mut().unwrap().push(json!({"id": "pc3", "fields": {"kind": "mesh_peer", "groups": [], "sponsor": "c3", "last_seen": "2026-12-09T00:00:00Z"}}));
        assert_eq!(
            check_result(find(&comb_of(&seen), "c3"), "dormancy"),
            "pass"
        );
        // With no recorded login, a stale peer cannot say the person is
        // unused: unrecorded, and no indicator.
        let mut stale = doc();
        stale["machines"].as_array_mut().unwrap().push(json!({"id": "pc3", "fields": {"kind": "mesh_peer", "groups": [], "sponsor": "c3", "last_seen": "2026-10-01T00:00:00Z"}}));
        let st = comb_of(&stale);
        assert_eq!(check_result(find(&st, "c3"), "dormancy"), "unrecorded");
        assert!(!find(&st, "c3")["indicators"]
            .as_array()
            .unwrap()
            .iter()
            .any(|i| i["name"] == "dormant"));
        // A linked peer seen after today fails, as a login after today does.
        let mut ahead_peer = doc();
        ahead_peer["machines"][2]["fields"]["last_seen"] = json!("2026-12-11T00:00:00Z");
        assert_eq!(
            check_result(find(&comb_of(&ahead_peer), "b2"), "dormancy"),
            "fail"
        );
        // A linked peer whose last seen is unrecorded: an old login alone is
        // not dormant, and adds no indicator.
        let mut local = gone.clone();
        for m in local["machines"].as_array_mut().unwrap() {
            if m["fields"]["sponsor"] == "b2" {
                m["fields"]["last_seen"] = json!({"unrecorded": "peer_connections"});
            }
        }
        let l = comb_of(&local);
        assert_eq!(check_result(find(&l, "b2"), "dormancy"), "unrecorded");
        assert!(!find(&l, "b2")["indicators"]
            .as_array()
            .unwrap()
            .iter()
            .any(|i| i["name"] == "dormant"));
        assert_eq!(names("pb2"), ["dormant"]);
        // Report-only: the hub checks did not run, so no element is released.
        assert!(es.iter().all(|e| e["verdict"] != "released"));
        assert_eq!(find(&es, "portal-zagros-b")["verdict"], "not_created");
    }

    #[test]
    fn the_record_counts_verdicts_names_its_extract_and_is_canonical() {
        let es = comb_of(&doc());
        let o = Options {
            env: "zagros",
            site: "zagros-b",
            extract: Path::new("/x/zagros-b-1.extract.json"),
            signer: "bo",
            key: Path::new("/k"),
            out: None,
            recent_change_days: 7,
            dormancy_days: 14,
            dry_run: true,
            offline: true,
            via: "mesh",
            approve: None,
            strike: &[],
        };
        let v = Verified {
            doc: doc(),
            sha256: "ab".into(),
            drift_count: json!(3),
        };
        let r = record(&o, &v, es, "2026-12-10T00:00:00Z");
        assert_eq!(r["schema"], SCHEMA);
        assert_eq!(
            (
                r["extract"].as_str(),
                r["extract_sha256"].as_str(),
                r["mode"].as_str()
            ),
            (Some("zagros-b-1.extract.json"), Some("ab"), Some("hygiene"))
        );
        assert_eq!(
            r["counts"],
            json!({"released": 0, "held": 7, "not_created": 1})
        );
        assert_eq!(r["report_only"], true);
        extract::canonical(&r).unwrap();
    }
}
