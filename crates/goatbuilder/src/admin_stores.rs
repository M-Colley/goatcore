//! `migrate admin-stores <env>`: move a goatnet's admin stores into the shared
//! database `goat_admin` (ADR 1296), every site in one command.
//!
//! Sites run one at a time, in the order the environment declares them in
//! `ops/goatbuilder/goatbuilder.yaml`, and the run stops at the first site that
//! fails, printing that site's rollback. Per site, seven steps:
//!
//!   1  preflight  drive.sh preflight: the drill record (or `--drill`), Spock, slots
//!   2  backup     drive.sh backup: pgBackRest, and each old database dumped off the host
//!   3  stop       the portal and the ID console stop
//!   4  merge      drive.sh merge: each store into its schema of goat_admin
//!   5  flag       the site's group_vars declare `admin_stores_shared_database: true`
//!   6  deploy     the store roles, then the start: `deploy portal` and
//!                 `deploy id-admin-console` for the site's group
//!   7  health     the portal's and the console's health checks pass
//!
//! Before any site moves, every site that starts from step 1 runs its preflight
//! (`drive.sh preflight --offhost`: the gates, and the site host reaching its
//! second host over SSH), so a site that cannot run is found while every site
//! is still untouched. Each site runs it again as its own step 1.
//!
//! `drive.sh` (ops/postgres/admin-stores-merge) owns the backups, the gates,
//! the drill-record gate and the rollback commands; steps 1 to 4 and 7 run it,
//! or stop and check the services, through `ops/ansible/admin-stores-migrate.yml`
//! on the site's admin writer host. Nothing here writes configuration: the flag
//! is the operator's, committed for every site before the run (the store roles
//! refuse a site whose old database still holds tables while it is true, so a
//! committed flag cannot start a service on an empty schema).
//!
//! The run's journal is `<state_dir>/migrate-admin-stores-<env>.json`. A site
//! whose health step passed is finished, and a later run skips it. An
//! unfinished site starts again at preflight (each of the first four steps is
//! safe to repeat: merge.sh exits 0 on a store already merged and unchanged),
//! except once its deploy step has started: its services may already use
//! goat_admin, so it starts again at that step.
//!
//! Downtime, per site and service: from the moment the stop step began to the
//! moment that service's health check passed, in whole seconds. The run prints
//! it, the journal keeps it and, with `--drill`, the drill record drive.sh
//! reads (`ops/drills/admin-stores-merge/record.json` in the overlay) carries
//! it under `downtime`.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use anyhow::Result;
use serde::{Deserialize, Serialize};

use crate::shared::ok as row;
use crate::{Check, Report, EXIT_OK, EXIT_REFUSED};

/// The verb as it is typed.
pub const VERB: &str = "migrate admin-stores";
/// The verb as a run report names it.
pub const REPORT_VERB: &str = "migrate";
/// The play every host step runs, in ops/ansible.
pub const PLAY: &str = "admin-stores-migrate.yml";
/// The switch the store roles read (ADR 1296 D4).
pub const FLAG: &str = "admin_stores_shared_database";
/// Where drive.sh's backup copies each dump: `HOST:DIR`, per site.
pub const OFFHOST: &str = "admin_stores_merge_offhost";
/// The drill record, relative to the overlay (drive.sh reads it beside itself).
pub const DRILL_RECORD: &str = "ops/drills/admin-stores-merge/record.json";
/// drive.sh on the host, as the play installs it.
pub const HOST_DRIVE: &str =
    "/opt/goat-admin-stores-merge/ops/postgres/admin-stores-merge/drive.sh";

pub const STEPS: [(&str, &str); 7] = [
    ("preflight", "drive.sh preflight: the drill record, every Spock subscription replicating, a free slot per other site, the second host reachable over SSH"),
    ("backup", "drive.sh backup: a full pgBackRest backup, and each old database dumped, copied to the second host and checked there"),
    ("stop", "stop the portal and the ID console"),
    ("merge", "drive.sh merge: each store copied into its schema of goat_admin, compared row by row"),
    ("flag", "the site's group_vars declare admin_stores_shared_database: true"),
    ("deploy", "the store roles, then the start: deploy the portal, then the ID console"),
    ("health", "the portal's and the ID console's health checks pass"),
];

/// One service a site runs that uses the stores.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Service {
    /// The journal's and the play's name for it.
    pub key: &'static str,
    /// Its fleet-pins component, which `deploy` takes.
    pub component: &'static str,
    /// How a person names it.
    pub label: &'static str,
}

pub const PORTAL: Service = Service {
    key: "portal",
    component: "portal",
    label: "portal",
};
pub const CONSOLE: Service = Service {
    key: "console",
    component: "id-admin-console",
    label: "ID console",
};

/// One site of the run.
#[derive(Debug, Clone, PartialEq)]
pub struct Site {
    pub name: String,
    /// Its inventory group, `<site>_hosts`.
    pub group: String,
    /// The services it runs, of the portal and the console (the pins' members).
    pub services: Vec<Service>,
}

pub fn group_of(site: &str) -> String {
    format!("{}_hosts", site.replace('-', "_"))
}

/// What one host step, deploy or check returned.
#[derive(Debug, Clone, PartialEq)]
pub struct Outcome {
    pub ok: bool,
    /// What it printed, read for drive.sh's rollback lines on a failure.
    pub text: String,
}

impl Outcome {
    pub fn ok(text: impl Into<String>) -> Self {
        Outcome {
            ok: true,
            text: text.into(),
        }
    }
    pub fn failed(text: impl Into<String>) -> Self {
        Outcome {
            ok: false,
            text: text.into(),
        }
    }
}

/// How the run reaches a site. The real one runs the play and `deploy`; the
/// tests' one records the order and answers as told.
pub trait Exec {
    /// Run the play's `step` (preflight, backup, stop, merge, health-portal,
    /// health-console) on the site.
    fn play(&mut self, site: &Site, step: &str) -> Outcome;
    /// The command line `play` runs, for the plan.
    fn play_line(&self, site: &Site, step: &str) -> String;
    /// Deploy one service to the site's group: its store role, then its start.
    fn deploy(&mut self, site: &Site, svc: &Service) -> Outcome;
    /// The command `deploy` is, for the plan.
    fn deploy_line(&self, site: &Site, svc: &Service) -> String;
    /// The flag, as the site's group_vars declare it now.
    fn flag(&self, site: &Site) -> Outcome;
    /// Seconds since the epoch.
    fn now(&self) -> i64;
}

// --- the journal --------------------------------------------------------------

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct StepRecord {
    pub ok: bool,
    pub at: i64,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub detail: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct SiteRecord {
    #[serde(default)]
    pub steps: BTreeMap<String, StepRecord>,
    /// When the stop step began (the start of the services' downtime).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stopped_at: Option<i64>,
    /// When each service's health check passed.
    #[serde(default)]
    pub healthy_at: BTreeMap<String, i64>,
    /// healthy_at - stopped_at, per service.
    #[serde(default)]
    pub downtime_seconds: BTreeMap<String, i64>,
    #[serde(default)]
    pub done: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Journal {
    pub env: String,
    #[serde(default)]
    pub sites: BTreeMap<String, SiteRecord>,
}

pub fn journal_path(repo: &Path, env: &str) -> PathBuf {
    PathBuf::from(crate::settings::state_dir_abs(repo))
        .join(format!("migrate-admin-stores-{env}.json"))
}

fn journal_err(text: String) -> anyhow::Error {
    goat_errors::coded("GB-597", text).into()
}

/// The journal at `path`; none yet is an empty one. One that cannot be read is
/// refused: a run that cannot tell which sites finished must not guess.
pub fn load_journal(path: &Path, env: &str) -> Result<Journal> {
    match std::fs::read_to_string(path) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Journal { env: env.into(), ..Default::default() }),
        Err(e) => Err(journal_err(format!("cannot read the migration journal {}: {e}", path.display()))),
        Ok(t) => serde_json::from_str(&t).map_err(|e| journal_err(format!("the migration journal {} is not readable JSON ({e}); it says which sites finished, so the run stops rather than guess", path.display()))),
    }
}

/// Written whole to a temporary file, then renamed, so a run killed mid-write
/// leaves the previous journal.
pub fn save_journal(path: &Path, j: &Journal) -> Result<()> {
    if let Some(d) = path.parent() {
        std::fs::create_dir_all(d)
            .map_err(|e| journal_err(format!("cannot create {}: {e}", d.display())))?;
    }
    let tmp = path.with_extension("json.tmp");
    let text = serde_json::to_string_pretty(j)
        .map_err(|e| journal_err(format!("cannot render the journal: {e}")))?
        + "\n";
    std::fs::write(&tmp, text)
        .map_err(|e| journal_err(format!("cannot write {}: {e}", tmp.display())))?;
    std::fs::rename(&tmp, path)
        .map_err(|e| journal_err(format!("cannot move {} into place: {e}", tmp.display())))
}

/// Where an unfinished site starts: its deploy step once that has started, else 0.
pub fn first_step(rec: &SiteRecord) -> usize {
    if rec.steps.contains_key("deploy") {
        STEPS.iter().position(|(s, _)| *s == "deploy").unwrap_or(0)
    } else {
        0
    }
}

// --- the drill record -----------------------------------------------------------

/// Write every finished site's downtime from the journal into the drill record
/// under `downtime`, keeping every other key as it is.
pub fn write_drill_downtime(record: &Path, j: &Journal) -> Result<()> {
    let text = std::fs::read_to_string(record).map_err(|e| {
        journal_err(format!(
            "cannot read the drill record {}: {e}",
            record.display()
        ))
    })?;
    let mut doc: serde_json::Value = serde_json::from_str(&text).map_err(|e| {
        journal_err(format!(
            "the drill record {} is not readable JSON: {e}",
            record.display()
        ))
    })?;
    let Some(obj) = doc.as_object_mut() else {
        return Err(journal_err(format!(
            "the drill record {} is not a JSON object",
            record.display()
        )));
    };
    let mut down = obj
        .get("downtime")
        .and_then(|d| d.as_object())
        .cloned()
        .unwrap_or_default();
    for (site, rec) in &j.sites {
        if !rec.done {
            continue;
        }
        let mut entry = serde_json::Map::new();
        for (svc, secs) in &rec.downtime_seconds {
            entry.insert(format!("{svc}_seconds"), serde_json::json!(secs));
        }
        if let Some(at) = rec.stopped_at {
            entry.insert("stopped_at".into(), serde_json::json!(iso(at)));
        }
        entry.insert("measured".into(), serde_json::json!("from the start of the stop step to the service's passing health check (goatbuilder migrate admin-stores)"));
        down.insert(site.clone(), serde_json::Value::Object(entry));
    }
    obj.insert("downtime".into(), serde_json::Value::Object(down));
    let out = serde_json::to_string_pretty(&doc)
        .map_err(|e| journal_err(format!("cannot render the drill record: {e}")))?
        + "\n";
    std::fs::write(record, out).map_err(|e| {
        journal_err(format!(
            "cannot write the drill record {}: {e}",
            record.display()
        ))
    })
}

fn iso(epoch: i64) -> String {
    chrono::DateTime::from_timestamp(epoch, 0)
        .map(|t| t.format("%Y-%m-%dT%H:%M:%SZ").to_string())
        .unwrap_or_else(|| epoch.to_string())
}

// --- drive.sh's words -----------------------------------------------------------

/// The `drive: rollback: ...` and `drive: STOPPED at ...` lines in a step's
/// output, as printed directly or inside Ansible's quoted output.
pub fn drive_lines(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    for marker in [
        "drive: STOPPED at ",
        "drive: rollback: ",
        "drive: decision: ",
    ] {
        let mut rest = text;
        while let Some(i) = rest.find(marker) {
            let tail = &rest[i..];
            let end = tail.find(['"', '\n']).unwrap_or(tail.len());
            let line = tail[..end].trim_end_matches(['\\', ',']).trim().to_string();
            if !out.contains(&line) {
                out.push(line);
            }
            rest = &tail[end..];
        }
    }
    out
}

/// What to do when `step` fails at `site`, after drive.sh's own lines.
fn rollback_for(step: &str, site: &Site, env: &str, drive: &[String]) -> Vec<String> {
    let group = &site.group;
    let restart = site
        .services
        .iter()
        .map(|s| {
            format!(
                "goatbuilder deploy --env {env} --component {} --group {group}",
                s.component
            )
        })
        .collect::<Vec<_>>()
        .join("; ");
    let back = format!("{HOST_DRIVE} rollback-merge <store> for each store merged at this site (drive.sh status lists them)");
    let mut lines: Vec<String> = drive
        .iter()
        .filter(|l| l.contains("rollback:"))
        .cloned()
        .collect();
    match step {
        "preflight" | "backup" => {
            if lines.is_empty() {
                lines.push("nothing has changed at this site".into());
            }
        }
        "stop" | "merge" => {
            if lines.is_empty() {
                lines.push("the old databases are untouched (merge.sh never modifies them)".into());
            }
            if !restart.is_empty() {
                lines.push(format!("the services are stopped; to start them on their old databases, set {FLAG}: false for {} in group_vars/{group}/, commit it, and run their deploy at {group} ({restart}); or run again to finish the move", site.name));
            }
        }
        "flag" => lines.push(format!("set {FLAG}: true for {} in group_vars/{group}/, commit it, and run again; or roll the merge back on the host: {back}", site.name)),
        _ => {
            lines.push(format!("point the services back: set {FLAG}: false for {} in group_vars/{group}/ and run the store roles ({})", site.name, if restart.is_empty() { "the services' deploys".into() } else { restart }));
            lines.push(format!("then on the site's admin writer host, as root: {back} (refused if goat_admin holds writes since the switch; --discard-writes dumps them off-host first)"));
        }
    }
    lines
}

// --- the run --------------------------------------------------------------------

pub struct Run<'a> {
    pub env: &'a str,
    pub sites: &'a [Site],
    pub drill: bool,
    pub dry_run: bool,
    /// The drill record the downtime is written into (with `drill`).
    pub drill_record: Option<&'a Path>,
    pub journal: &'a Path,
    /// Rows the caller already decided (the lock, the declarations).
    pub head: Vec<Check>,
}

fn downtime_line(site: &Site, rec: &SiteRecord) -> String {
    let parts: Vec<String> = site
        .services
        .iter()
        .filter_map(|s| {
            rec.downtime_seconds
                .get(s.key)
                .map(|d| format!("{} down {d} s", s.label))
        })
        .collect();
    if parts.is_empty() {
        format!(
            "{}: no portal or ID console runs here, so nothing was down",
            site.name
        )
    } else {
        format!(
            "{}: {} (from the start of the stop to each one's passing health check)",
            site.name,
            parts.join(", ")
        )
    }
}

/// The run itself, against any `Exec`.
pub fn execute(run: Run, exec: &mut dyn Exec) -> Result<Report> {
    let mut checks = run.head;
    checks.push(row(
        "banner",
        format!(
            "{VERB} {}: {} site(s) in this order: {}{}{}",
            run.env,
            run.sites.len(),
            run.sites
                .iter()
                .map(|s| s.name.as_str())
                .collect::<Vec<_>>()
                .join(", "),
            if run.drill {
                "  (the drill: its downtime goes into the drill record)"
            } else {
                ""
            },
            if run.dry_run {
                "  (DRY RUN: nothing runs, nothing is written)"
            } else {
                ""
            }
        ),
    ));
    let refused = checks.iter().any(|c| !c.ok);
    // A refused run stops here; a refused plan is still printed, so the reader
    // sees what the run would do once the refusals above are fixed.
    if refused && !run.dry_run {
        let mut rep = Report::new(REPORT_VERB, checks, EXIT_REFUSED);
        rep.exit = EXIT_REFUSED;
        rep.ok = false;
        return Ok(rep);
    }
    let mut j = load_journal(run.journal, run.env)?;
    let mut exit = if refused { EXIT_REFUSED } else { EXIT_OK };
    // Every site that starts from step 1 is preflighted before any site moves.
    let first: Vec<&Site> = run
        .sites
        .iter()
        .filter(|s| match j.sites.get(&s.name) {
            None => true,
            Some(r) => !r.done && first_step(r) == 0,
        })
        .collect();
    if !first.is_empty() {
        checks.push(row(
            "step",
            format!(
                "=== every site, before any site moves: preflight ({}) ===",
                first
                    .iter()
                    .map(|s| s.name.as_str())
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        ));
    }
    for site in &first {
        if run.dry_run {
            checks.push(row("cmd", exec.play_line(site, "preflight")));
            continue;
        }
        crate::runner::phase(
            &format!("{}/0", site.name),
            &format!("{} preflight (before any site moves)", site.name),
            STEPS[0].1,
        );
        let outcome = exec.play(site, "preflight");
        let rec = j.sites.entry(site.name.clone()).or_default();
        rec.steps.insert(
            "preflight".into(),
            StepRecord {
                ok: outcome.ok,
                at: exec.now(),
                detail: if outcome.ok {
                    String::new()
                } else {
                    last_line(&outcome.text)
                },
            },
        );
        save_journal(run.journal, &j)?;
        if !outcome.ok {
            let drive = drive_lines(&outcome.text);
            for l in &drive {
                checks.push(Check {
                    name: "drive".into(),
                    ok: false,
                    detail: l.clone(),
                    fix: None,
                });
            }
            checks.push(Check {
                name: "failed".into(),
                ok: false,
                detail: format!("GB-596: {} failed its preflight before any site moved: {}. No site was touched", site.name, last_line(&outcome.text)),
                fix: Some(format!("rollback: {}. Fix the site and run the same command again", rollback_for("preflight", site, run.env, &drive).join(" | "))),
            });
            let mut rep = Report::new(REPORT_VERB, checks, EXIT_REFUSED);
            rep.exit = EXIT_REFUSED;
            rep.ok = false;
            return Ok(rep);
        }
    }
    let prechecked: Vec<&str> = first.iter().map(|s| s.name.as_str()).collect();
    // Whether any site has gone past its preflight in this run; until one has,
    // the preflight above still stands.
    let mut moved = false;
    'sites: for site in run.sites {
        let rec = j.sites.get(&site.name).cloned().unwrap_or_default();
        if rec.done {
            checks.push(row(
                "skipped",
                format!(
                    "{}: finished in an earlier run; skipped. {}",
                    site.name,
                    downtime_line(site, &rec)
                ),
            ));
            continue;
        }
        let from = first_step(&rec);
        if from > 0 {
            checks.push(row("resume", format!("{}: its deploy step started in an earlier run, so its services may already use goat_admin; starting at step {} ({})", site.name, from + 1, STEPS[from].0)));
        }
        for (i, (step, label)) in STEPS.iter().enumerate().skip(from) {
            let n = i + 1;
            checks.push(row(
                "step",
                format!("=== {} step {n} {step}: {label} ===", site.name),
            ));
            if *step == "preflight" && !moved && prechecked.contains(&site.name.as_str()) {
                let said = if run.dry_run {
                    "runs above, and no site will have moved since"
                } else {
                    "passed above, and no site has moved since"
                };
                checks.push(row("cmd", format!("{}: {said}", site.name)));
                continue;
            }
            if *step != "preflight" {
                moved = true;
            }
            if run.dry_run {
                for line in lines_of(exec, site, step) {
                    checks.push(row("cmd", line));
                }
                continue;
            }
            crate::runner::phase(
                &format!("{}/{n}", site.name),
                &format!("{} {step}", site.name),
                label,
            );
            let outcome = run_step(exec, site, step, &mut j, run.journal)?;
            let rec = j.sites.entry(site.name.clone()).or_default();
            rec.steps.insert(
                step.to_string(),
                StepRecord {
                    ok: outcome.ok,
                    at: exec.now(),
                    detail: if outcome.ok {
                        String::new()
                    } else {
                        last_line(&outcome.text)
                    },
                },
            );
            save_journal(run.journal, &j)?;
            if !outcome.ok {
                let drive = drive_lines(&outcome.text);
                for l in &drive {
                    checks.push(Check {
                        name: "drive".into(),
                        ok: false,
                        detail: l.clone(),
                        fix: None,
                    });
                }
                let rollback = rollback_for(step, site, run.env, &drive);
                checks.push(Check {
                    name: "failed".into(),
                    ok: false,
                    detail: format!("GB-596: {} stopped at step {n} ({step}): {}. The sites after it were not touched", site.name, last_line(&outcome.text)),
                    fix: Some(format!("rollback: {}. Decision: the goatnet's platform admin on duty, then the operator (ADR 1296, Recovery). Once fixed, run the same command again: finished sites are skipped", rollback.join(" | "))),
                });
                exit = EXIT_REFUSED;
                break 'sites;
            }
        }
        if run.dry_run {
            continue;
        }
        let rec = j.sites.entry(site.name.clone()).or_default();
        rec.done = true;
        let line = downtime_line(site, rec);
        save_journal(run.journal, &j)?;
        checks.push(row("downtime", line));
        if run.drill {
            if let Some(record) = run.drill_record {
                if let Err(e) = write_drill_downtime(record, &j) {
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("{e}"), fix: Some(format!("the site finished and the journal {} keeps its downtime; fix the record and run again (finished sites are skipped, and their downtime is written again)", run.journal.display())) });
                    exit = EXIT_REFUSED;
                    break 'sites;
                }
                checks.push(row(
                    "drill",
                    format!(
                        "{}: downtime written into the drill record {}; commit it in the overlay",
                        site.name,
                        record.display()
                    ),
                ));
            }
        }
    }
    // A re-run that had only finished sites still writes their downtime.
    if run.drill && !run.dry_run && exit == EXIT_OK {
        if let Some(record) = run.drill_record {
            write_drill_downtime(record, &j)?;
        }
    }
    let mut rep = Report::new(REPORT_VERB, checks, EXIT_REFUSED);
    rep.exit = exit;
    rep.ok = exit == EXIT_OK;
    Ok(rep)
}

fn last_line(text: &str) -> String {
    let drive = drive_lines(text);
    if let Some(s) = drive.iter().find(|l| l.starts_with("drive: STOPPED")) {
        return s.trim_start_matches("drive: ").to_string();
    }
    text.lines()
        .map(str::trim)
        .rfind(|l| !l.is_empty())
        .unwrap_or("it failed and printed nothing")
        .to_string()
}

fn lines_of(exec: &dyn Exec, site: &Site, step: &str) -> Vec<String> {
    match step {
        "flag" => vec![format!(
            "read {FLAG} in group_vars/{}/ (then group_vars/all); it must be true",
            site.group
        )],
        "stop" if site.services.is_empty() => {
            vec!["no portal or ID console runs here: nothing to stop".into()]
        }
        "deploy" if site.services.is_empty() => {
            vec!["no portal or ID console runs here: nothing to deploy".into()]
        }
        "health" if site.services.is_empty() => {
            vec!["no portal or ID console runs here: nothing to check".into()]
        }
        "deploy" => site
            .services
            .iter()
            .map(|s| exec.deploy_line(site, s))
            .collect(),
        "health" => site
            .services
            .iter()
            .map(|s| exec.play_line(site, &format!("health-{}", s.key)))
            .collect(),
        _ => vec![exec.play_line(site, step)],
    }
}

/// One step at one site. The stop's start and each health pass are kept in
/// the journal as they happen, so a run killed in between still measures the
/// downtime from the real stop.
fn run_step(
    exec: &mut dyn Exec,
    site: &Site,
    step: &str,
    j: &mut Journal,
    path: &Path,
) -> Result<Outcome> {
    let name = site.name.clone();
    Ok(match step {
        "flag" => exec.flag(site),
        "stop" => {
            let rec = j.sites.entry(name).or_default();
            // A site run again from preflight (after a failed merge or flag check)
            // keeps the first stop's time: its services have been down since then.
            if rec.stopped_at.is_none() {
                rec.stopped_at = Some(exec.now());
            }
            rec.healthy_at.clear();
            rec.downtime_seconds.clear();
            save_journal(path, j)?;
            if site.services.is_empty() {
                Outcome::ok("no portal or ID console runs here")
            } else {
                exec.play(site, "stop")
            }
        }
        "deploy" => {
            // Recorded before it runs: from here the services may use goat_admin.
            j.sites.entry(name).or_default().steps.insert(
                "deploy".into(),
                StepRecord {
                    ok: false,
                    at: exec.now(),
                    detail: "started".into(),
                },
            );
            save_journal(path, j)?;
            let mut said = Vec::new();
            for s in &site.services {
                let o = exec.deploy(site, s);
                said.push(o.text.clone());
                if !o.ok {
                    return Ok(Outcome::failed(format!(
                        "deploy of the {} failed: {}",
                        s.label, o.text
                    )));
                }
            }
            Outcome::ok(said.join("\n"))
        }
        "health" => {
            for s in &site.services {
                let o = exec.play(site, &format!("health-{}", s.key));
                if !o.ok {
                    return Ok(Outcome::failed(format!(
                        "the {} did not answer healthy: {}",
                        s.label,
                        last_line(&o.text)
                    )));
                }
                let now = exec.now();
                let rec = j.sites.entry(name.clone()).or_default();
                rec.healthy_at.insert(s.key.into(), now);
                if let Some(t0) = rec.stopped_at {
                    rec.downtime_seconds.insert(s.key.into(), (now - t0).max(0));
                }
                save_journal(path, j)?;
            }
            Outcome::ok("healthy")
        }
        _ => exec.play(site, step),
    })
}

// --- the real run -----------------------------------------------------------------

pub struct Options<'a> {
    pub env: &'a str,
    pub drill: bool,
    pub dry_run: bool,
    pub ack: &'a str,
}

/// Why a site cannot run, read from its group_vars before any site is touched.
pub fn site_not_ready(repo: &Path, site: &str) -> Vec<String> {
    let group = group_of(site);
    let read = |g: &str| crate::ansible_yaml::group_vars(repo, g);
    let mut why = Vec::new();
    let value = |key: &str| -> Result<Option<serde_yaml::Value>, String> {
        let key = serde_yaml::Value::String(key.into());
        if let Some(v) = read(&group)?.get(&key) {
            return Ok(Some(v.clone()));
        }
        Ok(read("all")?.get(&key).cloned())
    };
    match value(FLAG) {
        Err(e) => why.push(e),
        Ok(Some(serde_yaml::Value::Bool(true))) => {}
        Ok(v) => why.push(format!(
            "group_vars/{group}/ does not set {FLAG}: true ({}); the store roles read it after the merge, and a later deploy reads it too, so it is committed for the site before the run",
            match v {
                None => "it is not set".to_string(),
                Some(v) => format!("it reads {}", serde_yaml::to_string(&v).unwrap_or_default().trim()),
            }
        )),
    }
    match value(OFFHOST) {
        Err(e) => why.push(e),
        Ok(Some(serde_yaml::Value::String(s))) if offhost_ok(&s) => {}
        Ok(v) => why.push(format!(
            "group_vars/{group}/ sets no plain {OFFHOST}: HOST:DIR ({}): drive.sh backup copies each old database's dump to that second host and checks it there before any merge",
            match v {
                None => "it is not set".to_string(),
                Some(v) => format!("it reads {}", serde_yaml::to_string(&v).unwrap_or_default().trim()),
            }
        )),
    }
    why
}

fn offhost_ok(s: &str) -> bool {
    !s.contains("{{")
        && s.split_once(':')
            .is_some_and(|(h, d)| !h.trim().is_empty() && !d.trim().is_empty())
}

/// The drill record as this tree has it, and where the run writes the
/// downtime: the overlay checkout an assembled tree names, else this tree.
pub fn drill_paths(repo: &Path) -> Result<(PathBuf, PathBuf)> {
    let here = repo.join(DRILL_RECORD);
    let out = match crate::fresh::marker(repo)? {
        Some(m) => match m.overlay_path.filter(|p| !p.is_empty()) {
            Some(p) => Path::new(&p).join(DRILL_RECORD),
            None => here.clone(),
        },
        None => here.clone(),
    };
    Ok((here, out))
}

/// The drill record's `drill_goatnet`, or "".
fn drill_goatnet(record: &Path) -> String {
    std::fs::read_to_string(record)
        .ok()
        .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
        .and_then(|v| {
            v.get("drill_goatnet")
                .and_then(|g| g.as_str())
                .map(String::from)
        })
        .unwrap_or_default()
}

/// The sites in declared order, each with the services the pins give its group.
pub fn sites(repo: &Path, env: &str) -> Result<Vec<Site>> {
    let cfg = crate::config::load(&repo.join("ops/goatbuilder/goatbuilder.yaml"))?;
    let Some(e) = cfg.environments.iter().find(|e| e.name == env) else {
        return Err(goat_errors::coded(
            "GB-241",
            format!(
                "unknown environment \"{env}\"; declared: {:?}",
                cfg.environments
                    .iter()
                    .map(|e| e.name.as_str())
                    .collect::<Vec<_>>()
            ),
        )
        .into());
    };
    if e.sites.is_empty() {
        return Err(goat_errors::coded("GB-592", format!("environment {env} declares no sites (environments[].sites in ops/goatbuilder/goatbuilder.yaml), so there is no site to migrate")).into());
    }
    let members = |component: &str| -> Result<Vec<String>> {
        match crate::push::declared(repo, component, env, None) {
            Ok(d) => Ok(d.members),
            // A goatnet that does not run the component (opt-in, not opted in).
            Err(err)
                if err
                    .downcast_ref::<goat_errors::Coded>()
                    .is_some_and(|c| c.code == "GB-003") =>
            {
                Ok(vec![])
            }
            Err(err) => Err(err),
        }
    };
    let portal = members(PORTAL.component)?;
    let console = members(CONSOLE.component)?;
    Ok(e.sites
        .iter()
        .map(|s| {
            let group = group_of(&s.name);
            let mut services = Vec::new();
            if portal.contains(&group) {
                services.push(PORTAL);
            }
            if console.contains(&group) {
                services.push(CONSOLE);
            }
            Site {
                name: s.name.clone(),
                group,
                services,
            }
        })
        .collect())
}

pub fn run(repo: &Path, o: &Options) -> Result<Report> {
    let sites = sites(repo, o.env)?;
    let mut head = Vec::new();
    // Every site's declarations, before any site is touched.
    for s in &sites {
        for why in site_not_ready(repo, &s.name) {
            head.push(Check { name: "declared".into(), ok: false, detail: format!("GB-592: {}: {why}", s.name), fix: Some(format!("commit the value in the overlay's ops/ansible/group_vars/{}/, re-assemble, and run again; no site has been touched", s.group)) });
        }
    }
    let (record, record_out) = drill_paths(repo)?;
    if o.drill {
        let dg = drill_goatnet(&record);
        if dg != o.env {
            head.push(Check { name: "declared".into(), ok: false, detail: format!("GB-592: --drill runs only on the goatnet the drill record names as drill_goatnet ({}), and this run names {}", if dg.is_empty() { format!("none in {}", record.display()) } else { dg }, o.env), fix: Some(format!("name the drill goatnet in {DRILL_RECORD} in the overlay, or run without --drill on a goatnet that has a drill record")) });
        }
    } else if !record.is_file() {
        head.push(Check { name: "declared".into(), ok: false, detail: format!("GB-592: no drill record at {}: drive.sh refuses every run but the drill until the drill on a development goatnet has written one (ADR 1296, Recovery)", record.display()), fix: Some(format!("run the drill first: goatbuilder {VERB} <drill goatnet> --drill")) });
    }
    // Each service's deploy, decided now and touching no host (secrets, the
    // ladder, the rollout preflight): a deploy refused after the stop would
    // leave the services down.
    for s in &sites {
        for svc in &s.services {
            let d = crate::push::Options {
                component: svc.component,
                goatnet: o.env,
                only_group: Some(&s.group),
                node: None,
                dry_run: true,
                verify_only: false,
                ack: o.ack,
                ladder: Default::default(),
            };
            let refusal = match crate::push::deploy(repo, &d) {
                Ok(r) if r.ok => None,
                Ok(r) => Some(
                    r.checks
                        .iter()
                        .filter(|c| !c.ok)
                        .map(|c| c.detail.clone())
                        .collect::<Vec<_>>()
                        .join("; "),
                ),
                Err(e) => Some(format!("{e}")),
            };
            if let Some(why) = refusal {
                head.push(Check { name: "declared".into(), ok: false, detail: format!("GB-592: {}: the {} deploy (step 6) would be refused: {why}", s.name, svc.label), fix: Some(format!("goatbuilder deploy --env {} --component {} --group {} --dry-run shows why; fix it before the run, since step 6 runs after the services stop", o.env, svc.component, s.group)) });
            }
        }
    }
    // The goatnet's lock (ADR 1294): free or this holder's.
    if !repo.join(crate::lock::SCRIPT).is_file() {
        head.push(Check {
            name: "lock".into(),
            ok: false,
            detail: format!(
                "GB-517: this tree has no {}, so the goatnet lock cannot be read",
                crate::lock::SCRIPT
            ),
            fix: None,
        });
    } else {
        let out = crate::lock::command(repo, &["check".into(), o.env.into()]).output();
        match out {
            Ok(out) => {
                let text = format!(
                    "{}{}",
                    String::from_utf8_lossy(&out.stdout),
                    String::from_utf8_lossy(&out.stderr)
                )
                .trim()
                .to_string();
                if out.status.success() {
                    head.push(row(
                        "lock",
                        if text.is_empty() {
                            format!("the lock of {} is free or yours", o.env)
                        } else {
                            text
                        },
                    ));
                } else {
                    head.push(Check { name: "lock".into(), ok: false, detail: text, fix: Some(format!("goatbuilder lock status {}; take it before the run: goatbuilder lock take {} --purpose 'admin stores migration' --for 8h", o.env, o.env)) });
                }
            }
            Err(e) => head.push(Check {
                name: "lock".into(),
                ok: false,
                detail: format!("GB-517: could not run {}: {e}", crate::lock::SCRIPT),
                fix: None,
            }),
        }
    }
    let journal = journal_path(repo, o.env);
    let mut exec = Real {
        repo,
        env: o.env,
        drill: o.drill,
        dry_run: o.dry_run,
        ack: o.ack,
        transports: BTreeMap::new(),
    };
    execute(
        Run {
            env: o.env,
            sites: &sites,
            drill: o.drill,
            dry_run: o.dry_run,
            drill_record: Some(&record_out),
            journal: &journal,
            head,
        },
        &mut exec,
    )
}

struct Real<'a> {
    repo: &'a Path,
    env: &'a str,
    drill: bool,
    dry_run: bool,
    ack: &'a str,
    transports: BTreeMap<String, Result<crate::push::Transport, String>>,
}

impl Real<'_> {
    fn transport(&mut self, site: &Site) -> Result<crate::push::Transport, String> {
        let (repo, env, dry) = (self.repo, self.env, self.dry_run);
        self.transports
            .entry(site.group.clone())
            .or_insert_with(|| {
                crate::push::transport(repo, env, std::slice::from_ref(&site.group), dry)
                    .map_err(|e| e.to_string())
            })
            .clone()
    }

    fn args(&self, t: &crate::push::Transport, site: &Site, step: &str) -> Vec<String> {
        let mut extra = vec![
            format!("admin_stores_migrate_step={step}"),
            format!(
                "admin_stores_migrate_services={}",
                site.services
                    .iter()
                    .map(|s| s.key)
                    .collect::<Vec<_>>()
                    .join(",")
            ),
        ];
        if self.drill {
            extra.push(format!("admin_stores_migrate_drill_goatnet={}", self.env));
        }
        let play = self.repo.join("ops/ansible").join(PLAY);
        crate::push::deploy_args(
            self.repo,
            &crate::push::inventory_args(t),
            &play,
            "-e target=",
            &site.group,
            None,
            &extra,
        )
    }
}

impl Exec for Real<'_> {
    fn play(&mut self, site: &Site, step: &str) -> Outcome {
        let t = match self.transport(site) {
            Ok(t) => t,
            Err(e) => return Outcome::failed(format!("no way to reach {}: {e}", site.name)),
        };
        let args = self.args(&t, site, step);
        let mut cmd = crate::push::ansible_cmd(self.repo, "preflight", &args);
        crate::registry_token::apply(self.repo, &mut cmd);
        cmd.stdout(std::process::Stdio::piped());
        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                return Outcome::failed(format!(
                    "GB-320: could not start ansible-preflight.sh: {e}"
                ))
            }
        };
        // Shown as it runs, and kept for drive.sh's lines.
        let mut text = String::new();
        if let Some(out) = child.stdout.take() {
            use std::io::BufRead;
            for line in std::io::BufReader::new(out).lines().map_while(Result::ok) {
                crate::progress::human(&line);
                text.push_str(&line);
                text.push('\n');
            }
        }
        match child.wait() {
            Ok(s) if s.success() => Outcome::ok(text),
            Ok(s) => Outcome::failed(format!("{text}the play exited {}", s.code().unwrap_or(1))),
            Err(e) => Outcome::failed(format!("{text}the play did not finish: {e}")),
        }
    }

    fn play_line(&self, site: &Site, step: &str) -> String {
        let t = self
            .transports
            .get(&site.group)
            .and_then(|t| t.as_ref().ok())
            .cloned()
            .unwrap_or_else(|| {
                crate::push::transport(self.repo, self.env, std::slice::from_ref(&site.group), true)
                    .unwrap_or(crate::push::Transport {
                        kind: "direct".into(),
                        detail: String::new(),
                        inventories: vec!["inventory/mgmt-hosts.ini".into()],
                    })
            });
        format!(
            "(cd ops/ansible) {}",
            crate::push::ansible_cmd(self.repo, "preflight", &self.args(&t, site, step))
                .line_from(&self.repo.join("ops/ansible"))
        )
    }

    fn deploy(&mut self, site: &Site, svc: &Service) -> Outcome {
        let o = crate::push::Options {
            component: svc.component,
            goatnet: self.env,
            only_group: Some(&site.group),
            node: None,
            dry_run: false,
            verify_only: false,
            ack: self.ack,
            ladder: Default::default(),
        };
        match crate::push::deploy(self.repo, &o) {
            Ok(r) if r.ok => Outcome::ok(format!("deployed {} to {}", svc.component, site.group)),
            Ok(r) => Outcome::failed(
                r.checks
                    .iter()
                    .filter(|c| !c.ok)
                    .map(|c| c.detail.clone())
                    .collect::<Vec<_>>()
                    .join("; "),
            ),
            Err(e) => Outcome::failed(e.to_string()),
        }
    }

    fn deploy_line(&self, site: &Site, svc: &Service) -> String {
        format!(
            "goatbuilder deploy --env {} --component {} --group {}{}",
            self.env,
            svc.component,
            site.group,
            if self.ack.is_empty() {
                String::new()
            } else {
                format!(" --ack {}", self.ack)
            }
        )
    }

    fn flag(&self, site: &Site) -> Outcome {
        let why = site_not_ready(self.repo, &site.name);
        match why.iter().find(|w| w.contains(FLAG)) {
            None => Outcome::ok(format!("{FLAG}: true for {}", site.name)),
            Some(w) => Outcome::failed(w.clone()),
        }
    }

    fn now(&self) -> i64 {
        chrono::Utc::now().timestamp()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;

    /// Records what ran, in order; fails the steps it is told to; a clock that
    /// moves ten seconds per call.
    #[derive(Default)]
    struct Fake {
        ran: Vec<String>,
        fail: Vec<String>,
        flag_off: Vec<String>,
        clock: Cell<i64>,
        say: BTreeMap<String, String>,
    }

    impl Exec for Fake {
        fn play(&mut self, site: &Site, step: &str) -> Outcome {
            let k = format!("{}:{step}", site.name);
            self.ran.push(k.clone());
            let text = self.say.get(&k).cloned().unwrap_or_default();
            if self.fail.contains(&k) {
                Outcome::failed(text)
            } else {
                Outcome::ok(text)
            }
        }
        fn play_line(&self, site: &Site, step: &str) -> String {
            format!("play {} {step}", site.group)
        }
        fn deploy(&mut self, site: &Site, svc: &Service) -> Outcome {
            let k = format!("{}:deploy-{}", site.name, svc.key);
            self.ran.push(k.clone());
            if self.fail.contains(&k) {
                Outcome::failed("refused")
            } else {
                Outcome::ok("")
            }
        }
        fn deploy_line(&self, site: &Site, svc: &Service) -> String {
            format!("deploy {} {}", svc.component, site.group)
        }
        fn flag(&self, site: &Site) -> Outcome {
            if self.flag_off.contains(&site.name) {
                Outcome::failed("not set")
            } else {
                Outcome::ok("")
            }
        }
        fn now(&self) -> i64 {
            let t = self.clock.get() + 10;
            self.clock.set(t);
            t
        }
    }

    fn site(name: &str, services: Vec<Service>) -> Site {
        Site {
            name: name.into(),
            group: group_of(name),
            services,
        }
    }

    fn three() -> Vec<Site> {
        vec![
            site("hub", vec![PORTAL, CONSOLE]),
            site("west", vec![]),
            site("east", vec![PORTAL, CONSOLE]),
        ]
    }

    fn tmp(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!(
            "admin-stores-{tag}-{}-{}",
            std::process::id(),
            chrono::Utc::now().timestamp_nanos_opt().unwrap_or(0)
        ));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn go(
        sites: &[Site],
        fake: &mut Fake,
        journal: &Path,
        dry_run: bool,
        drill: Option<&Path>,
    ) -> Report {
        execute(
            Run {
                env: "dev",
                sites,
                drill: drill.is_some(),
                dry_run,
                drill_record: drill,
                journal,
                head: vec![],
            },
            fake,
        )
        .unwrap()
    }

    #[test]
    fn sites_run_in_declared_order_each_step_in_order() {
        let d = tmp("order");
        let mut f = Fake::default();
        let r = go(&three(), &mut f, &d.join("j.json"), false, None);
        assert!(r.ok, "{:?}", r.checks);
        assert_eq!(
            f.ran,
            vec![
                // Every site's preflight before any site moves; hub's stands for its step 1.
                "hub:preflight",
                "west:preflight",
                "east:preflight",
                "hub:backup",
                "hub:stop",
                "hub:merge",
                "hub:deploy-portal",
                "hub:deploy-console",
                "hub:health-portal",
                "hub:health-console",
                // hub has moved since, so west and east run theirs again.
                "west:preflight",
                "west:backup",
                "west:merge",
                "east:preflight",
                "east:backup",
                "east:stop",
                "east:merge",
                "east:deploy-portal",
                "east:deploy-console",
                "east:health-portal",
                "east:health-console",
            ]
        );
        let j = load_journal(&d.join("j.json"), "dev").unwrap();
        assert!(j.sites.values().all(|s| s.done));
    }

    #[test]
    fn the_run_stops_at_the_first_site_that_fails_and_prints_drives_rollback() {
        let d = tmp("stop");
        let mut f = Fake {
            fail: vec!["west:merge".into()],
            ..Default::default()
        };
        f.say.insert("west:merge".into(), "ok: [h] => {\n    \"msg\": [\n        \"drive: STOPPED at merge: merge.sh store_b exited 4\",\n        \"drive: rollback: /x/drive.sh rollback-merge store_b (drops goat_admin.store_b; the source database was not modified)\"\n    ]\n}".into());
        let r = go(&three(), &mut f, &d.join("j.json"), false, None);
        assert!(!r.ok);
        assert_eq!(r.exit, EXIT_REFUSED);
        assert_eq!(
            f.ran
                .iter()
                .filter(|s| s.starts_with("east:"))
                .collect::<Vec<_>>(),
            ["east:preflight"],
            "east ran only its read-only preflight: {:?}",
            f.ran
        );
        let failed = r.checks.iter().find(|c| c.name == "failed").unwrap();
        assert!(failed.detail.starts_with("GB-596: west stopped at step 4 (merge): STOPPED at merge: merge.sh store_b exited 4"), "{}", failed.detail);
        assert!(failed.fix.as_deref().unwrap().contains("drive: rollback: /x/drive.sh rollback-merge store_b (drops goat_admin.store_b; the source database was not modified)"), "{:?}", failed.fix);
        let j = load_journal(&d.join("j.json"), "dev").unwrap();
        assert!(j.sites["hub"].done && !j.sites["west"].done && !j.sites["east"].done);
        assert_eq!(
            j.sites["east"].steps.keys().collect::<Vec<_>>(),
            ["preflight"]
        );
        assert!(!j.sites["west"].steps["merge"].ok);
    }

    #[test]
    fn a_rerun_skips_finished_sites_and_restarts_an_unfinished_one_at_preflight() {
        let d = tmp("resume");
        let j = d.join("j.json");
        let mut f = Fake {
            fail: vec!["west:backup".into()],
            ..Default::default()
        };
        assert!(!go(&three(), &mut f, &j, false, None).ok);
        let mut f = Fake::default();
        let r = go(&three(), &mut f, &j, false, None);
        assert!(r.ok, "{:?}", r.checks);
        assert!(
            !f.ran.iter().any(|s| s.starts_with("hub:")),
            "hub finished and is skipped: {:?}",
            f.ran
        );
        assert_eq!(f.ran[0], "west:preflight");
        assert!(r
            .checks
            .iter()
            .any(|c| c.name == "skipped" && c.detail.starts_with("hub: finished")));
    }

    #[test]
    fn a_site_whose_deploy_started_resumes_at_deploy_not_merge() {
        let d = tmp("resume-deploy");
        let j = d.join("j.json");
        let mut f = Fake {
            fail: vec!["hub:deploy-console".into()],
            ..Default::default()
        };
        let r = go(&three(), &mut f, &j, false, None);
        let failed = r.checks.iter().find(|c| c.name == "failed").unwrap();
        assert!(
            failed
                .fix
                .as_deref()
                .unwrap()
                .contains("admin_stores_shared_database: false"),
            "after the switch the rollback points the services back: {:?}",
            failed.fix
        );
        let mut f = Fake::default();
        assert!(go(&three(), &mut f, &j, false, None).ok);
        let hub: Vec<&String> = f.ran.iter().filter(|s| s.starts_with("hub:")).collect();
        assert_eq!(
            hub,
            [
                "hub:deploy-portal",
                "hub:deploy-console",
                "hub:health-portal",
                "hub:health-console"
            ],
            "hub resumes at deploy, with no preflight or merge: {:?}",
            f.ran
        );
    }

    #[test]
    fn a_dry_run_runs_nothing_and_writes_nothing() {
        let d = tmp("dry");
        let j = d.join("j.json");
        let mut f = Fake::default();
        let r = go(&three(), &mut f, &j, true, None);
        assert!(r.ok);
        assert!(f.ran.is_empty(), "{:?}", f.ran);
        assert!(!j.exists(), "no journal written");
        let cmds: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "cmd")
            .map(|c| c.detail.as_str())
            .collect();
        assert_eq!(cmds[0], "play hub_hosts preflight");
        assert!(cmds.contains(&"deploy id-admin-console east_hosts"));
        assert!(cmds.contains(&"play east_hosts health-console"));
        assert!(cmds.contains(&"no portal or ID console runs here: nothing to stop"));
        assert!(r.checks[0].detail.contains("DRY RUN"));
    }

    #[test]
    fn downtime_is_from_the_stop_to_each_health_pass() {
        let d = tmp("down");
        let j = d.join("j.json");
        let sites = vec![site("hub", vec![PORTAL, CONSOLE])];
        let mut f = Fake::default();
        let r = go(&sites, &mut f, &j, false, None);
        // A clock that moves ten seconds per call: the console passes after the portal.
        let rec = &load_journal(&j, "dev").unwrap().sites["hub"];
        let t0 = rec.stopped_at.unwrap();
        assert_eq!(
            rec.downtime_seconds["portal"],
            rec.healthy_at["portal"] - t0
        );
        assert_eq!(
            rec.downtime_seconds["console"],
            rec.healthy_at["console"] - t0
        );
        assert!(rec.downtime_seconds["console"] > rec.downtime_seconds["portal"]);
        let line = r.checks.iter().find(|c| c.name == "downtime").unwrap();
        assert_eq!(line.detail, format!("hub: portal down {} s, ID console down {} s (from the start of the stop to each one's passing health check)", rec.downtime_seconds["portal"], rec.downtime_seconds["console"]));
    }

    #[test]
    fn a_resumed_site_measures_downtime_from_the_first_stop() {
        let d = tmp("down-resume");
        let j = d.join("j.json");
        let sites = vec![site("hub", vec![PORTAL, CONSOLE])];
        let mut f = Fake {
            fail: vec!["hub:health-console".into()],
            ..Default::default()
        };
        assert!(!go(&sites, &mut f, &j, false, None).ok);
        let t0 = load_journal(&j, "dev").unwrap().sites["hub"]
            .stopped_at
            .unwrap();
        let mut f = Fake {
            clock: Cell::new(1000),
            ..Default::default()
        };
        assert!(go(&sites, &mut f, &j, false, None).ok);
        let rec = &load_journal(&j, "dev").unwrap().sites["hub"];
        assert_eq!(
            rec.stopped_at,
            Some(t0),
            "the services were down since the first run's stop"
        );
        assert!(rec.downtime_seconds["console"] > 1000 - t0);
    }

    #[test]
    fn a_site_run_again_from_preflight_measures_downtime_from_the_first_stop() {
        let d = tmp("down-rerun");
        let j = d.join("j.json");
        let sites = vec![site("hub", vec![PORTAL, CONSOLE])];
        let mut f = Fake {
            fail: vec!["hub:merge".into()],
            ..Default::default()
        };
        assert!(!go(&sites, &mut f, &j, false, None).ok);
        let t0 = load_journal(&j, "dev").unwrap().sites["hub"]
            .stopped_at
            .unwrap();
        let mut f = Fake {
            clock: Cell::new(1000),
            ..Default::default()
        };
        assert!(go(&sites, &mut f, &j, false, None).ok);
        assert!(
            f.ran.contains(&"hub:stop".to_string()),
            "the site ran again from preflight: {:?}",
            f.ran
        );
        let rec = &load_journal(&j, "dev").unwrap().sites["hub"];
        assert_eq!(
            rec.stopped_at,
            Some(t0),
            "the services were down since the first run's stop"
        );
        assert!(rec.downtime_seconds["portal"] > 1000 - t0);
    }

    #[test]
    fn a_failed_stop_or_merge_says_to_set_the_flag_false_before_the_services_start() {
        for step in ["stop", "merge"] {
            let d = tmp(&format!("rb-{step}"));
            let mut f = Fake {
                fail: vec![format!("hub:{step}")],
                ..Default::default()
            };
            let r = go(&three(), &mut f, &d.join("j.json"), false, None);
            let fix = r
                .checks
                .iter()
                .find(|c| c.name == "failed")
                .unwrap()
                .fix
                .clone()
                .unwrap();
            let flag = fix
                .find("admin_stores_shared_database: false")
                .unwrap_or_else(|| panic!("{step}: {fix}"));
            let deploy = fix
                .find("goatbuilder deploy")
                .unwrap_or_else(|| panic!("{step}: {fix}"));
            assert!(
                flag < deploy,
                "{step}: the flag goes false before the deploy: {fix}"
            );
        }
    }

    #[test]
    fn with_drill_the_downtime_goes_into_the_drill_record_and_other_keys_stay() {
        let d = tmp("drill");
        let record = d.join("record.json");
        std::fs::write(
            &record,
            "{\"drill_goatnet\": \"dev\", \"verdict\": \"not-run\"}\n",
        )
        .unwrap();
        let mut f = Fake::default();
        let r = go(&three(), &mut f, &d.join("j.json"), false, Some(&record));
        assert!(r.ok, "{:?}", r.checks);
        let v: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(&record).unwrap()).unwrap();
        assert_eq!(v["drill_goatnet"], "dev");
        assert_eq!(v["verdict"], "not-run");
        assert!(v["downtime"]["hub"]["portal_seconds"].as_i64().unwrap() > 0);
        assert!(v["downtime"]["hub"]["console_seconds"].as_i64().unwrap() > 0);
        assert!(v["downtime"]["west"].get("portal_seconds").is_none());
        assert!(v["downtime"]["east"]["stopped_at"]
            .as_str()
            .unwrap()
            .ends_with('Z'));
    }

    #[test]
    fn a_drill_record_that_cannot_take_the_downtime_is_refused_and_left_as_it_is() {
        let d = tmp("drill-unreadable");
        let record = d.join("record.json");
        let refused = |why: &str| {
            let e = write_drill_downtime(&record, &Journal::default()).unwrap_err();
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-597"),
                "{e}"
            );
            assert!(format!("{e:#}").contains(why), "no \"{why}\" in: {e:#}");
        };
        refused("cannot read the drill record");
        assert!(!record.exists());
        for (text, why) in [
            ("{not json", "is not readable JSON"),
            ("[]", "is not a JSON object"),
        ] {
            std::fs::write(&record, text).unwrap();
            refused(why);
            assert_eq!(std::fs::read_to_string(&record).unwrap(), text);
        }
    }

    #[test]
    fn a_failed_flag_stops_the_site_before_any_deploy() {
        let d = tmp("flag");
        let mut f = Fake {
            flag_off: vec!["hub".into()],
            ..Default::default()
        };
        let r = go(&three(), &mut f, &d.join("j.json"), false, None);
        assert!(!r.ok);
        assert!(!f.ran.iter().any(|s| s.contains("deploy")), "{:?}", f.ran);
        assert!(r
            .checks
            .iter()
            .any(|c| c.name == "failed" && c.detail.contains("step 5 (flag)")));
    }

    #[test]
    fn a_later_site_that_fails_its_preflight_stops_the_run_before_any_site_moves() {
        let d = tmp("prepass");
        let j = d.join("j.json");
        let mut f = Fake {
            fail: vec!["east:preflight".into()],
            ..Default::default()
        };
        f.say.insert("east:preflight".into(), "\"drive: STOPPED at preflight: this host cannot reach its second host obs-b over SSH\",\n\"drive: rollback: none needed: nothing has changed\"".into());
        let r = go(&three(), &mut f, &j, false, None);
        assert!(!r.ok);
        assert_eq!(
            f.ran,
            ["hub:preflight", "west:preflight", "east:preflight"],
            "nothing past a preflight ran anywhere"
        );
        let failed = r.checks.iter().find(|c| c.name == "failed").unwrap();
        assert!(failed.detail.starts_with("GB-596: east failed its preflight before any site moved: STOPPED at preflight: this host cannot reach its second host obs-b over SSH"), "{}", failed.detail);
        assert!(
            failed
                .fix
                .as_deref()
                .unwrap()
                .contains("drive: rollback: none needed: nothing has changed"),
            "{:?}",
            failed.fix
        );
        let jr = load_journal(&j, "dev").unwrap();
        assert!(jr.sites.values().all(|s| !s.done && s.stopped_at.is_none()));
        // Fixed, the next run starts again with every site's preflight.
        let mut f = Fake::default();
        assert!(go(&three(), &mut f, &j, false, None).ok);
        assert_eq!(
            &f.ran[..4],
            [
                "hub:preflight",
                "west:preflight",
                "east:preflight",
                "hub:backup"
            ]
        );
    }

    #[test]
    fn a_refused_dry_run_still_prints_the_plan_and_runs_nothing() {
        let d = tmp("dry-refused");
        let j = d.join("j.json");
        let mut f = Fake::default();
        let head = vec![Check {
            name: "declared".into(),
            ok: false,
            detail: "GB-592: west: no".into(),
            fix: None,
        }];
        let r = execute(
            Run {
                env: "dev",
                sites: &three(),
                drill: false,
                dry_run: true,
                drill_record: None,
                journal: &j,
                head,
            },
            &mut f,
        )
        .unwrap();
        assert!(!r.ok);
        assert_eq!(r.exit, EXIT_REFUSED);
        assert!(f.ran.is_empty());
        assert!(!j.exists());
        assert!(
            r.checks
                .iter()
                .any(|c| c.name == "cmd" && c.detail == "deploy portal east_hosts"),
            "{:?}",
            r.checks
        );
    }

    #[test]
    fn a_refusal_in_the_head_runs_no_site() {
        let d = tmp("head");
        let mut f = Fake::default();
        let head = vec![Check {
            name: "declared".into(),
            ok: false,
            detail: "GB-592: west: no".into(),
            fix: None,
        }];
        let r = execute(
            Run {
                env: "dev",
                sites: &three(),
                drill: false,
                dry_run: false,
                drill_record: None,
                journal: &d.join("j.json"),
                head,
            },
            &mut f,
        )
        .unwrap();
        assert!(!r.ok);
        assert!(f.ran.is_empty());
    }

    #[test]
    fn an_unreadable_journal_is_refused() {
        let d = tmp("bad-journal");
        let j = d.join("j.json");
        std::fs::write(&j, "{not json").unwrap();
        let e = execute(
            Run {
                env: "dev",
                sites: &three(),
                drill: false,
                dry_run: false,
                drill_record: None,
                journal: &j,
                head: vec![],
            },
            &mut Fake::default(),
        )
        .unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-597"),
            "{e}"
        );
    }

    #[test]
    fn drive_lines_are_read_from_plain_and_ansible_output() {
        let plain = "drive: STOPPED at backup: pgBackRest full backup failed\ndrive: rollback: none needed: nothing has changed\n";
        assert_eq!(
            drive_lines(plain),
            vec![
                "drive: STOPPED at backup: pgBackRest full backup failed",
                "drive: rollback: none needed: nothing has changed"
            ]
        );
        let quoted = "        \"drive: rollback: /opt/x/drive.sh rollback-merge store_a (drops goat_admin.store_a; the source database was not modified)\",\n";
        assert_eq!(drive_lines(quoted), vec!["drive: rollback: /opt/x/drive.sh rollback-merge store_a (drops goat_admin.store_a; the source database was not modified)"]);
    }

    #[test]
    fn a_site_is_ready_only_with_the_flag_true_and_a_plain_offhost() {
        let d = tmp("ready");
        let gv = d.join("ops/ansible/group_vars");
        std::fs::create_dir_all(gv.join("hub_hosts")).unwrap();
        std::fs::write(
            gv.join("hub_hosts/vars.yml"),
            "admin_stores_shared_database: true\nadmin_stores_merge_offhost: obs-a:/srv/dumps\n",
        )
        .unwrap();
        assert!(site_not_ready(&d, "hub").is_empty());
        std::fs::write(
            gv.join("hub_hosts/vars.yml"),
            "admin_stores_shared_database: \"true\"\n",
        )
        .unwrap();
        let why = site_not_ready(&d, "hub");
        assert_eq!(why.len(), 2, "{why:?}");
        assert!(why[0].contains("it reads 'true'"), "{why:?}");
        assert!(why[1].contains("it is not set"), "{why:?}");
        // group_vars/all is read when the site's group does not set it.
        std::fs::write(
            gv.join("all.yml"),
            "admin_stores_shared_database: true\nadmin_stores_merge_offhost: \"{{ x }}:/d\"\n",
        )
        .unwrap();
        std::fs::write(gv.join("hub_hosts/vars.yml"), "site_id: hub\n").unwrap();
        let why = site_not_ready(&d, "hub");
        assert_eq!(why.len(), 1, "{why:?}");
        assert!(why[0].contains(OFFHOST));
        // The site's own false wins over all's true.
        std::fs::write(
            gv.join("hub_hosts/vars.yml"),
            "admin_stores_shared_database: false\nadmin_stores_merge_offhost: b:/d\n",
        )
        .unwrap();
        assert!(site_not_ready(&d, "hub")[0].contains("it reads false"));
    }

    #[test]
    fn the_drill_record_is_written_in_the_overlay_an_assembled_tree_names() {
        let d = tmp("paths");
        let (here, out) = drill_paths(&d).unwrap();
        assert_eq!(here, out);
        std::fs::write(
            d.join(".goat-assembled"),
            "goatcore_ref=abc\noverlay_commit=def\noverlay_path=/srv/overlay\n",
        )
        .unwrap();
        let (here, out) = drill_paths(&d).unwrap();
        assert_eq!(here, d.join(DRILL_RECORD));
        assert_eq!(out, Path::new("/srv/overlay").join(DRILL_RECORD));
    }
}
