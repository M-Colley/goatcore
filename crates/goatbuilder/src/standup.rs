//! `standup`: a site from nothing to verified — the verb that replaces
//! ops/scripts/goat-standup.sh behind the parity gate, and the one-hour
//! goatnet's measuring stick (goatbuilder.md §"Standing up a goatnet in an hour").
//!
//! The real path is the script's phases, in its order, with its words: the
//! fail-closed gates in phase 1, the host baseline, secrets and certs, the
//! mgmt stack in two passes around Ory, the internet-only relay and TLS
//! phases, the two operator-fired pauses (8, 11), the declared ACL first in
//! phase 12, the service surface, the acceptance gate, and the rescue classes
//! plus the cross-goatnet surfaces in phase 14 (ADR 1183). Phases are 1..14,
//! whole numbers, no gaps. A site that declares
//! an observability host gets it built in PARALLEL legs that join before the
//! phase that needs them (P11). `--dry-run` prints every phase and command and
//! runs nothing; `--from`/`--to` resume; every phase is idempotent.
//!
//! On a fixture (`--mock`) the scripted converger stands in for the hosts: every
//! component declared for the site is published class by class in the
//! doctrine's phase order, observed until its record names the ref, and the
//! time from declared to verified is reported — the number the one-hour target
//! is measured against once the same shape runs on hardware.

use std::collections::BTreeMap;
use std::path::Path;
use std::process::Stdio;

use crate::runner::Cmd;

use anyhow::Result;
use serde::Deserialize;

use crate::config;
use crate::converger::Converger;
use crate::shared::{gv_first, gv_matches, ok as row};
use crate::targets::{self, Play, Targets, Values};
use crate::verbs::Fixture;
use crate::{Check, Report, EXIT_NOT_CONVERGED, EXIT_OK, EXIT_REFUSED};

mod checks;
mod graph;
mod mock;
mod phases;
mod plan;
mod site;
mod teardown;
mod timing;
mod waves;

use checks::*;
pub(crate) use graph::*;
pub use mock::*;
pub use phases::*;
pub(crate) use plan::*;
pub use site::*;
pub use teardown::*;
pub(crate) use timing::*;
use waves::*;

pub struct Options<'a> {
    pub env: &'a str,
    pub site: &'a str,
    pub profile: Option<&'a str>,
    pub from: u32,
    pub to: u32,
    pub skip_obs: bool,
    pub obs_only: bool,
    pub dry_run: bool,
    /// Maximum-speed mode (`--mode max-speed`): the legs and the image pull run
    /// beside the phases and phase 12 runs in waves. Off is sequential: one step
    /// at a time, each leg and the pull joined where it starts
    /// (docs/design/goatbuilder-run-graph.md).
    pub parallel: bool,
    /// The view of the run's graph drawn before its first step.
    pub graph: GraphView,
    /// A site bundle (`goatbuilder bundle`): its images are loaded on the hosts
    /// before the pre-pull, which then fetches only what the bundle lacked.
    pub bundle: Option<&'a std::path::Path>,
    /// Run the acceptance phase (13) on a goatlite, where it is off by default.
    /// Every other goatnet runs it always.
    pub check: bool,
    /// Who accepts the risk of a listed service whose rollout is not cleanly
    /// reversible (ADR 1211): its deploy takes it, and its ledger row records it.
    pub ack: &'a str,
}

/// How a run runs its steps (docs/design/goatbuilder-run-graph.md, "The two modes").
#[derive(Copy, Clone, Debug, PartialEq, Eq, clap::ValueEnum)]
pub enum RunMode {
    /// One step at a time, the observability legs and the image pull included.
    Sequential,
    /// Everything the graph allows side by side: the legs and the image pull
    /// beside the phases, and phase 12 in waves.
    MaxSpeed,
}

/// The view of the run's graph drawn before its first step.
#[derive(Copy, Clone, Debug, Default, PartialEq, Eq, clap::ValueEnum)]
pub enum GraphView {
    /// One node per phase, with the legs and where they join.
    #[default]
    Main,
    /// Every step inside every phase, and which may run together.
    Detailed,
}

/// One phase, as the script's `step <n> <kind> <label> <command>`.
#[derive(Debug, Clone)]
struct Phase {
    n: u32,
    kind: &'static str,
    label: String,
    cmd: String,
    /// The one phase whose success ends the run so the operator can reload
    /// the environment it just wrote (the Forgejo bot token).
    stop_after: bool,
}

/// The plan in the script's order: phases, the background legs and their
/// joins, and the rescue-class skips that print outside the phase gate.
#[derive(Debug, Clone)]
enum Event {
    Phase(Phase),
    LegStart {
        leg: &'static str,
        label: String,
        cmd: String,
        log: String,
    },
    LegJoin {
        leg: &'static str,
        at: u32,
    },
    /// Every pinned image pulled on the site's hosts in the background
    /// (standup-image-pull.yml), started after phase 2 and joined before phase 5.
    /// Its banners are `phase` rows, so the table prints them as section titles.
    PullStart {
        label: String,
        cmd: String,
        log: String,
    },
    PullJoin {
        at: u32,
    },
    /// The relay's unattended-renewal proof (relay-renewal-proof.yml, a full
    /// ACME round trip) on an internet site, started right after phase 7's
    /// relay tier and joined before phase 13. `phase` rows, as the image pull.
    RenewalStart {
        label: String,
        cmd: String,
        log: String,
    },
    RenewalJoin {
        at: u32,
    },
    Skip {
        n: u32,
        kind: &'static str,
        label: String,
        lines: Vec<String>,
    },
}

/// A declared value as one POSIX shell word, always single-quoted: each `'` is
/// written as `'\''`, so the shell passes the value on exactly as written. For a
/// value with no `'` this is the plain `'value'` the plans have always carried.
pub(crate) fn sh_quote(v: &str) -> String {
    format!("'{}'", v.replace('\'', "'\\''"))
}

/// A declared value as one shell word, quoted only when it needs to be: a value of
/// letters, digits and `_ . / : = @ % + , -` stands as it is, a leading `~/` keeps
/// meaning the home directory, and anything else is `sh_quote`d. Today's values
/// (`default`, `~/.goat/state/...`) therefore read exactly as they always have.
pub(crate) fn sh_word(v: &str) -> String {
    let plain = |s: &str| {
        !s.is_empty()
            && s.chars()
                .all(|c| c.is_ascii_alphanumeric() || "_./:=@%+,-".contains(c))
    };
    match v.strip_prefix("~/") {
        Some(rest) if plain(rest) => v.to_string(),
        Some(rest) => format!("~/{}", sh_quote(rest)),
        None if plain(v) => v.to_string(),
        None => sh_quote(v),
    }
}

pub fn standup(repo: &Path, o: &Options) -> Result<Report> {
    // A goatlite run (ADR 1213) declares its one environment in <repo>/goatlite.yaml,
    // not in this repository's own config; either file may declare the environment,
    // and a checkout with no config of its own (the open-source export) has only the first.
    let lite_cfg = resolve_lite(repo, o.site)?;
    let own = repo.join("ops/goatbuilder/goatbuilder.yaml");
    let cfg = if lite_cfg.is_some() && !own.is_file() {
        None
    } else {
        Some(config::load(&own)?)
    };
    let env = cfg
        .iter()
        .flat_map(|c| c.environments.iter())
        .find(|e| e.name == o.env)
        .or_else(|| {
            lite_cfg
                .as_ref()
                .and_then(|c| c.environments.iter().find(|e| e.name == o.env))
        });
    let Some(env) = env else {
        let mut declared: Vec<&str> = cfg
            .iter()
            .flat_map(|c| c.environments.iter())
            .map(|e| e.name.as_str())
            .collect();
        declared.extend(
            lite_cfg
                .iter()
                .flat_map(|c| c.environments.iter().map(|e| e.name.as_str())),
        );
        return Err(goat_errors::coded(
            "GB-241",
            format!("unknown environment \"{}\"; declared: {declared:?}", o.env),
        )
        .into());
    };
    if !env.sites.is_empty() && !env.sites.iter().any(|s| s.name == o.site) {
        return Err(goat_errors::coded(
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
        )
        .into());
    }
    refuse_a_joiner(repo, o.env, o.site)?;
    let s = read_site(repo, o)?;
    let resume = format!("goatbuilder standup {} --site {}", o.env, s.site);
    let (from, to) = if o.obs_only { (1, 14) } else { (o.from, o.to) };
    let o = &Options { from, to, ..*o };
    check_targets(repo, &s, o)?;
    check_ca_id(repo, &s)?;
    let planned = plan(repo, &s, o, &resume);
    let events = if o.parallel {
        planned
    } else {
        sequential(planned)
    };
    let bundle_line = match o.bundle {
        Some(b) => Some(crate::bundle::check_for(b, o.env, o.site)?),
        None => None,
    };
    if let Some(b) = o.bundle {
        // An offline run fetches nothing: the bundle covers it, or the run stops
        // here, before phase 1, naming each item it lacks (GB-548).
        if std::env::var("GOAT_DEPLOY_OFFLINE").is_ok_and(|v| v == "1") {
            crate::bundle_coverage::check(repo, b, o.site)?;
        }
    }
    // Every value the run uses, with its source (gate row F2): the run record
    // carries it, and a dry run prints it. A secret by its source only.
    // Listing reads the secrets posture; a dry run prints those probes too.
    let (listed, listing_probes) = crate::secrets::probes_of(|| {
        crate::inputs::standup::site_inputs(repo, &s, o, &|k: &str| std::env::var(k).ok())
    });
    crate::inputs::record(&listed);
    let mut checks = vec![row(
        "banner",
        format!(
            "standup: site={}  group={}  profile={}  obs={}  {}",
            s.site,
            s.group,
            s.profile,
            if s.obs {
                format!("{} (parallel leg)", s.obs_group)
            } else {
                format!("none — {}", s.obs_why)
            },
            if o.dry_run {
                "(DRY RUN — nothing executes)"
            } else {
                ""
            }
        ),
    )];
    // The bundle's signature, or that it has none (ADR 1279 decision 4).
    checks.extend(bundle_line.map(|l| row("note", l)));
    // A goatlite's surface is not authored: phase 1 renders it from goatlite.yaml.
    if !o.obs_only && !s.group_vars_exists && !s.lite {
        checks.push(Check { name: "banner".into(), ok: true, detail: format!("!! ops/ansible/group_vars/{} does not exist. This goatnet has no config surface yet, so nothing below can run. Author it first — it is a FILE INVENTORY (~30 files), not a single vars.yml: ops/scripts/standup-config-preflight.py {} --scaffold-plan; an inventory group [{}]; a cert manifest ops/enrollment/manifests/{}-certs.yaml (copy TEMPLATE-certs.yaml). Full pre-phase list: docs/operations/goatnet-standup.md §\"Before phase 1\".", s.group, s.group, s.group, s.site), fix: None });
    }
    // Fresh source (C3): once, before phase 1 touches a host. Every play then goes
    // through ansible-preflight.sh judged against the same trunk commit, so a merge
    // landing during a long standup does not stop it half way.
    // A dry run names its probes: the secrets posture, which on a LAN site it
    // ran itself in read_site (its answer decides the phase-11 pause), and the
    // fresh-source check, which only a real run starts.
    if o.dry_run {
        if s.profile == "lan" || s.joiner {
            checks.push(row(
                "probe-ran",
                crate::secrets::available_cmd(repo, &s.nb_token_names()).line(),
            ));
        }
        // read_site asked the posture which store is in force on a declared
        // founder (its answer decides whether phase 11 mints, ADR 1274).
        if !s.joiner
            && declares_founder(
                &repo
                    .join("ops/ansible/group_vars")
                    .join(&s.group)
                    .join("vars.yml"),
                s.lite,
            )
        {
            checks.push(row("probe-ran", crate::secrets::store_cmd(repo).line()));
        }
        checks.extend(listing_probes.iter().map(|l| row("probe-ran", l.clone())));
        checks.extend(crate::fresh::release_tag_probe(repo).map(|c| row("probe-ran", c.line())));
        checks.push(row("probe", crate::fresh::command(repo).line()));
    }
    let mut rs = RunState::from_operator();
    rs.withhold();
    if !o.dry_run {
        let f = crate::fresh::check(repo)?;
        let refused = f.refused();
        if !f.trunk.is_empty() {
            rs.trunk = Some(f.trunk.clone());
        }
        checks.push(f.check);
        if refused {
            return Ok(Report::new("standup", checks, crate::EXIT_REFUSED));
        }
    }

    let mut legs: BTreeMap<&'static str, (std::process::Child, String)> = BTreeMap::new();
    let mut pulling: Option<(std::process::Child, String)> = None;
    let mut renewing: Option<(Background, String)> = None;
    let mut timings: Vec<(u32, String, u64)> = Vec::new();
    let dag = load_dag(repo);
    let mut queue: Vec<Queued> = Vec::new();
    let run_started = std::time::Instant::now();
    let timing_file = format!("standup-{}-timings.tsv", s.site);
    // A run resumed after the operator step closes that step's open row first,
    // with the wall time the person took.
    if !o.dry_run {
        let now = chrono::Utc::now().naive_utc();
        if let Some(secs) = close_operator_stop(&s.state_dir, &timing_file, o.from, now) {
            checks.push(row(
                "time",
                format!("phase 11 (the operator step) took {secs}s"),
            ));
            timings.push((11, "the operator step".into(), secs));
        }
        checks.extend(record_controller(
            &s.state_dir,
            &timing_file,
            o.from,
            &crate::controller::read(),
        ));
    }
    let mut exit = EXIT_OK;
    // A run that starts past the mint (--from 13 or 14) runs no step that hands
    // later steps the service tokens earlier phases minted, and the acceptance
    // reads them. Load them once, before any step; a required token the store
    // does not hold stops the run here, named (GB-394).
    // A run that starts past phase 1 (--from N) skips phase 1's lock gate: the
    // lock is checked here instead, before any step (ADR 1294). A goatlite has none.
    if !o.dry_run && !s.lite && o.from > 1 && exit == EXIT_OK {
        if let Some(refusal) = lock_before_resume(repo, &s.group) {
            checks.push(Check { name: "failed".into(), ok: false, detail: refusal, fix: Some(format!("goatbuilder lock status; the lock is checked before any step of a run that starts past phase 1 ({resume} --from {})", o.from)) });
            exit = EXIT_REFUSED;
        }
    }
    if !o.dry_run && !o.obs_only && o.from > 12 && o.to >= 13 {
        match resumed_tokens(repo, &s, &rs) {
            Ok(got) => {
                rs.minted = got;
                rs.withhold();
            }
            Err(missing) => {
                checks.push(Check {
                    name: "failed".into(),
                    ok: false,
                    detail: missing,
                    fix: Some(
                        "resume from phase 12, which mints what is missing: --from 12".into(),
                    ),
                });
                exit = EXIT_REFUSED;
            }
        }
    }
    // Drawn in the order the run below executes: a phase-12 step that is not
    // queued runs where it stands, before the queued ones of its block.
    let drawn = run_order(&events, &load_dag(repo), o);
    checks.extend(
        draw(
            &drawn,
            &load_dag(repo),
            &alone_steps(repo),
            &phase_names(repo),
            o,
            &s.site,
            crate::rungraph::charset(),
        )
        .into_iter()
        .map(|l| row("graph", l)),
    );
    crate::progress::graph(graph_event(&events, &load_graph(repo), o));
    // The registry token's store probes: a real run starts them with its first
    // step's command (registry_token::apply), so a dry run prints them there.
    let mut token_probes = if o.dry_run {
        crate::registry_token::dry_run_probes(repo)
    } else {
        Vec::new()
    };
    'run: for ev in &events {
        if exit != EXIT_OK {
            break 'run;
        }
        let starts_a_step = match ev {
            Event::LegStart { .. } | Event::PullStart { .. } | Event::RenewalStart { .. } => true,
            Event::Phase(ph) => in_range(ph.n, o) && ph.kind != "MANUAL",
            _ => false,
        };
        if starts_a_step {
            checks.extend(token_probes.drain(..).map(|l| row("probe", l)));
        }
        let leaving_12 = !matches!(ev, Event::Phase(ph) if ph.n == 12);
        if leaving_12 && !queue.is_empty() {
            let failed = flush_waves(repo, &s, &mut rs, &mut queue, &mut checks, &mut timings)?;
            if !failed.is_empty() {
                let prof = if s.profile != "lan" {
                    format!(" --profile {}", s.profile)
                } else {
                    String::new()
                };
                checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Phase 12 FAILED: {} (GB-331). Steps in that wave that passed stay done; no later wave has run.", failed.join(", ")), fix: Some(format!("every phase-12 step is idempotent: fix each failure named above, then resume: {resume} --from 12 --parallel{prof}")) });
                exit = EXIT_REFUSED;
                break 'run;
            }
        }
        match ev {
            Event::Skip {
                n,
                kind,
                label,
                lines,
            } => {
                checks.push(row("phase", format!("=== Phase {n} [{kind}] {label} ===")));
                for l in lines {
                    checks.push(row("note", l.clone()));
                }
            }
            Event::LegStart {
                leg,
                label,
                cmd,
                log,
            } => {
                checks.push(row(
                    "leg",
                    format!("=== Observability leg \"{leg}\" [A ∥] {label} ==="),
                ));
                checks.push(row("cmd", cmd.clone()));
                checks.push(row("note", format!("(log: {log})")));
                if o.dry_run {
                    continue;
                }
                if let Some(d) = Path::new(log).parent() {
                    std::fs::create_dir_all(d).map_err(|e| {
                        goat_errors::coded(
                            "GB-254",
                            format!("{}: {e}", std::path::Path::new(&(d)).display()),
                        )
                    })?;
                }
                let f = std::fs::File::create(log).map_err(|e| {
                    goat_errors::coded(
                        "GB-254",
                        format!("{}: {e}", std::path::Path::new(&(log)).display()),
                    )
                })?;
                crate::runner::phase(&format!("observability-leg-{leg}"), label, "");
                let child = site_phase_command(repo, &s, cmd, &rs)
                    .current_dir(repo)
                    .stdin(Stdio::null())
                    .stdout(Stdio::from(f.try_clone().map_err(|e| {
                        goat_errors::coded("GB-254", format!("{log}: {e}"))
                    })?))
                    .stderr(Stdio::from(f))
                    .logged_at(log)
                    .spawn()
                    .map_err(|e| {
                        goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                    })?;
                legs.insert(leg, (child, log.clone()));
            }
            Event::PullStart { label, cmd, log } => {
                checks.push(row("phase", format!("=== Image pull [A ∥] {label} ===")));
                checks.push(row("cmd", cmd.clone()));
                checks.push(row("note", format!("(log: {log})")));
                if o.dry_run {
                    continue;
                }
                if let Some(d) = Path::new(log).parent() {
                    std::fs::create_dir_all(d).map_err(|e| {
                        goat_errors::coded(
                            "GB-254",
                            format!("{}: {e}", std::path::Path::new(&(d)).display()),
                        )
                    })?;
                }
                let f = std::fs::File::create(log).map_err(|e| {
                    goat_errors::coded(
                        "GB-254",
                        format!("{}: {e}", std::path::Path::new(&(log)).display()),
                    )
                })?;
                crate::runner::phase("image-pull", label, "");
                let child = site_phase_command(repo, &s, cmd, &rs)
                    .current_dir(repo)
                    .stdin(Stdio::null())
                    .stdout(Stdio::from(f.try_clone().map_err(|e| {
                        goat_errors::coded("GB-254", format!("{log}: {e}"))
                    })?))
                    .stderr(Stdio::from(f))
                    .logged_at(log)
                    .spawn()
                    .map_err(|e| {
                        goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                    })?;
                pulling = Some((child, log.clone()));
            }
            Event::PullJoin { at } => {
                if o.dry_run {
                    checks.push(row(
                        "phase",
                        format!("=== join the image pull before phase {at} ==="),
                    ));
                    continue;
                }
                let Some((mut child, log)) = pulling.take() else {
                    continue;
                };
                checks.push(row(
                    "phase",
                    format!("=== join the image pull before phase {at} (waiting) ==="),
                ));
                let status = child.wait().map_err(|e| {
                    goat_errors::coded("GB-322", format!("could not wait for bash: {e}"))
                })?;
                crate::runner::background_done(&log, status.code());
                let text = std::fs::read_to_string(&log).unwrap_or_default();
                let tail: Vec<String> = text
                    .lines()
                    .rev()
                    .take(25)
                    .map(String::from)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                    .collect();
                for l in tail {
                    checks.push(row("log", format!("| {l}")));
                }
                // With a bundle, each image the pull still fetched is one the bundle lacked.
                if o.bundle.is_some() {
                    for img in fetched_images(&text) {
                        checks.push(row(
                            "fetched",
                            format!("fetched over the network, not in the bundle: {img}"),
                        ));
                    }
                }
                if !status.success() {
                    let rc = status.code().unwrap_or(1);
                    let prof = if s.profile != "lan" {
                        format!(" --profile {}", s.profile)
                    } else {
                        String::new()
                    };
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Image pull FAILED — exit {rc} (GB-333; full log: {log}). Phase {at} and every later phase run these images, so the run stops here; the log names each image that could not be pulled."), fix: Some(format!("a private package needs the registry App configured for goatbuilder, or GHCR_READ_TOKEN, on the laptop (phase 2 gives the box its credential; goatbuilder doctor, row secret:registry-app); a pin naming an image the registry no longer has needs a new pin in ops/pins/. Then resume: {resume} --from {at}{prof}")) });
                    checks.extend(interpreted("image-pull", Some(&log)));
                    exit = EXIT_REFUSED;
                    break 'run;
                }
            }
            Event::RenewalStart { label, cmd, log } => {
                checks.push(row(
                    "phase",
                    format!("=== Relay renewal proof [A ∥] {label} ==="),
                ));
                checks.push(row("cmd", cmd.clone()));
                checks.push(row("note", format!("(log: {log})")));
                if o.dry_run {
                    continue;
                }
                if let Some(d) = Path::new(log).parent() {
                    std::fs::create_dir_all(d).map_err(|e| {
                        goat_errors::coded("GB-254", format!("{}: {e}", d.display()))
                    })?;
                }
                let f = std::fs::File::create(log)
                    .map_err(|e| goat_errors::coded("GB-254", format!("{log}: {e}")))?;
                crate::runner::phase("relay-renewal-proof", label, "");
                let mut c = site_phase_command(repo, &s, cmd, &rs);
                c.current_dir(repo)
                    .stdin(Stdio::null())
                    .stdout(Stdio::from(f.try_clone().map_err(|e| {
                        goat_errors::coded("GB-254", format!("{log}: {e}"))
                    })?))
                    .stderr(Stdio::from(f))
                    .logged_at(log);
                let bg = Background::spawn(c, std::process::id()).map_err(|e| {
                    goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                })?;
                renewing = Some((bg, log.clone()));
            }
            Event::RenewalJoin { at } => {
                if o.dry_run {
                    checks.push(row(
                        "phase",
                        format!("=== join the relay renewal proof before phase {at} ==="),
                    ));
                    continue;
                }
                let Some((mut bg, log)) = renewing.take() else {
                    continue;
                };
                let Some(mut child) = bg.take() else { continue };
                checks.push(row(
                    "phase",
                    format!("=== join the relay renewal proof before phase {at} (waiting) ==="),
                ));
                let status = child.wait().map_err(|e| {
                    goat_errors::coded("GB-322", format!("could not wait for bash: {e}"))
                })?;
                crate::runner::background_done(&log, status.code());
                let tail: Vec<String> = std::fs::read_to_string(&log)
                    .unwrap_or_default()
                    .lines()
                    .rev()
                    .take(25)
                    .map(String::from)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                    .collect();
                for l in tail {
                    checks.push(row("log", format!("| {l}")));
                }
                if !status.success() {
                    let rc = status.code().unwrap_or(1);
                    let prof = if s.profile != "lan" {
                        format!(" --profile {}", s.profile)
                    } else {
                        String::new()
                    };
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Relay renewal proof FAILED — exit {rc} (GB-500; full log: {log}). The relay's certificate cannot be renewed unattended; phases up to {at} have run, and the run stops before acceptance."), fix: Some(format!("fix the cause the log names (the DNS-01 token's scope or the challenge record are the usual ones), then: {resume} --from 7{prof}")) });
                    checks.extend(interpreted("relay-renewal-proof", Some(&log)));
                    exit = EXIT_REFUSED;
                    break 'run;
                }
            }
            Event::LegJoin { leg, at } => {
                if o.dry_run {
                    checks.push(row(
                        "leg",
                        format!("=== join observability leg \"{leg}\" before phase {at} ==="),
                    ));
                    continue;
                }
                let Some((mut child, log)) = legs.remove(leg) else {
                    continue;
                };
                checks.push(row(
                    "leg",
                    format!("=== join observability leg \"{leg}\" before phase {at} (waiting) ==="),
                ));
                let status = child.wait().map_err(|e| {
                    goat_errors::coded("GB-322", format!("could not wait for bash: {e}"))
                })?;
                crate::runner::background_done(&log, status.code());
                let tail: Vec<String> = std::fs::read_to_string(&log)
                    .unwrap_or_default()
                    .lines()
                    .rev()
                    .take(25)
                    .map(String::from)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                    .collect();
                for l in tail {
                    checks.push(row("log", format!("| {l}")));
                }
                if !status.success() {
                    let rc = status.code().unwrap_or(1);
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Observability leg \"{leg}\" FAILED — exit {rc} (GB-334; full log: {log}). The core phases up to {at} have run; phase {at} needs this leg, so the run stops here."), fix: Some(format!("fix the cause (the log names it; obs_scrape_targets unset is the usual one for the stack leg), then: {resume} --obs-only && {resume} --from {at}")) });
                    checks.extend(interpreted(&format!("observability-leg-{leg}"), Some(&log)));
                    exit = EXIT_REFUSED;
                    break 'run;
                }
            }
            Event::Phase(ph) => {
                if !in_range(ph.n, o) {
                    continue;
                }
                checks.push(row(
                    "phase",
                    format!("=== Phase {} [{}] {} ===", ph.n, ph.kind, ph.label),
                ));
                checks.push(row("cmd", ph.cmd.clone()));
                let step = if ph.n == 12 {
                    dag_lookup(&dag, &ph.label)
                } else {
                    None
                };
                if let Some(d) = step {
                    checks.push(row(
                        "note",
                        format!(
                            "needs: {}",
                            if d.needs.is_empty() {
                                "nothing".to_string()
                            } else {
                                d.needs.join(" ")
                            }
                        ),
                    ));
                }
                if o.dry_run {
                    continue;
                }
                if let (true, Some(d)) = (o.parallel, step) {
                    queue.push(Queued {
                        id: d.id.clone(),
                        needs: d.needs.clone(),
                        label: ph.label.clone(),
                        cmd: ph.cmd.clone(),
                    });
                    checks.push(row("note", "(queued for the phase-12 waves)".into()));
                    continue;
                }
                if ph.kind == "MANUAL" {
                    checks.push(row(
                        "note",
                        format!(
                            "^ OPERATOR STEP — run the above, then re-run with --from {}",
                            ph.n + 1
                        ),
                    ));
                    crate::runner::stopped(&ph.n.to_string(), &ph.label, &format!("an operator step: do it as the run's table shows, then re-run with --from {}", ph.n + 1));
                    // The person's work happens between this process and the
                    // next: an open row, closed by the run resumed after it.
                    record_stop(&s.state_dir, &timing_file, ph.n, &ph.label, "operator");
                    break 'run;
                }
                let t0 = std::time::Instant::now();
                crate::runner::phase(&ph.n.to_string(), &ph.label, "");
                let status = site_phase_command(repo, &s, &ph.cmd, &rs)
                    .current_dir(repo)
                    .status()
                    .map_err(|e| {
                        goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                    })?;
                let secs = t0.elapsed().as_secs();
                let rc_now = status.code().unwrap_or(1);
                checks.push(row(
                    "time",
                    format!("phase {} took {secs}s (exit {rc_now})", ph.n),
                ));
                timings.push((ph.n, ph.label.clone(), secs));
                // F5: the failed phase's output, matched against the error catalog
                // (explain_phase::failed_phase), as federate does; the runner kept it
                // in a log. Its code is the row's cause.
                let phase_id = ph.n.to_string();
                let log = if status.success() {
                    None
                } else {
                    crate::explain_phase::runner_log(&phase_id)
                };
                let cause = if status.success() {
                    "ok".to_string()
                } else {
                    crate::explain_phase::cause("standup", &phase_id, log.as_deref())
                };
                record_timing(
                    &s.state_dir,
                    &timing_file,
                    ph.n,
                    &ph.label,
                    secs,
                    rc_now,
                    &cause,
                );
                if !status.success() {
                    let rc = status.code().unwrap_or(1);
                    let prof = if s.profile != "lan" {
                        format!(" --profile {}", s.profile)
                    } else {
                        String::new()
                    };
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Phase {} (\"{}\") FAILED — exit {rc} (GB-331). No later phase has run; the site is left partway through phase {}. Read the error above; docs/operations/goatnet-standup.md \"The run\" table has this phase's \"Worked when\" and the Troubleshooting table lists the common failures by symptom + fix.", ph.n, ph.label, ph.n), fix: Some(format!("fix the cause, then resume — every phase is idempotent: {resume} --from {}{prof}", ph.n)) });
                    // No row when standup's phase catalog has no such phase.
                    checks.extend(interpreted(&phase_id, log.as_deref()));
                    exit = EXIT_REFUSED;
                    break 'run;
                }
                // The mint stored its tokens and wrote references; the steps after it
                // read their environment. Hand them the tokens from here on.
                if is_identity_mint(&ph.cmd) {
                    rs.minted = minted_tokens(repo, &s, &ph.cmd, &rs);
                    rs.withhold();
                }
                // The bot step loaded its token into its own shell; this process runs every
                // later phase in a fresh one, so load the same one variable here and go on.
                if ph.stop_after && rs.pubsub_token.is_none() {
                    rs.pubsub_token = envrc_export(repo, PUBSUB_TOKEN);
                    rs.withhold();
                }
                if ph.stop_after && rs.pubsub_token.is_none() {
                    checks.push(row("note", format!("stopped after this phase on purpose: reload the environment it wrote, then resume: {resume} --from {}", ph.n)));
                    record_stop(&s.state_dir, &timing_file, ph.n, &ph.label, "stopped");
                    break 'run;
                }
            }
        }
    }
    if exit == EXIT_OK && !queue.is_empty() {
        let failed = flush_waves(repo, &s, &mut rs, &mut queue, &mut checks, &mut timings)?;
        if !failed.is_empty() {
            checks.push(Check {
                name: "failed".into(),
                ok: false,
                detail: format!("!! Phase 12 FAILED: {} (GB-331).", failed.join(", ")),
                fix: Some(format!(
                    "fix each failure named above, then resume: {resume} --from 12 --parallel"
                )),
            });
            exit = EXIT_REFUSED;
        }
    }
    if o.dry_run {
        checks.extend(crate::inputs::rows(&listed));
        let manual = if s.phase11_mint {
            "Phase 11 mints the bootstrap NetBird identity itself (ADR 1274); no step pauses the run."
        } else {
            "The one manual step (phase 11 first login) pauses the run; resume with --from <next>."
        };
        checks.push(row("footer", format!("PLAN complete ({} profile). Remove --dry-run to execute. {manual} Read docs/operations/goatnet-standup.md first.", s.profile)));
    } else if o.obs_only && exit == EXIT_OK {
        checks.push(row("footer", format!("obs leg complete for {}.", s.site)));
    }
    if !o.dry_run && !timings.is_empty() {
        let mut line = timing_summary(&timings, run_started.elapsed().as_secs());
        // The founder run's numbers, across every resume, from the record.
        let record =
            std::fs::read_to_string(Path::new(&s.state_dir).join(&timing_file)).unwrap_or_default();
        if let Some(ev) = run_evidence(&record, chrono::Utc::now().naive_utc()) {
            line.push_str(&format!("; {ev}"));
        }
        checks.push(row("timings", line));
    }
    // One that has ended already gets its step's end; one still running ends as
    // not waited for (runner::end).
    if let Some((mut child, log)) = pulling {
        if let Ok(Some(st)) = child.try_wait() {
            crate::runner::background_done(&log, st.code());
        }
        checks.push(row(
            "note",
            format!("the image pull is still running in the background (log: {log})"),
        ));
    }
    // A leg still running when the run stopped early is left to finish; its log names it.
    for (leg, (mut child, log)) in legs {
        if let Ok(Some(st)) = child.try_wait() {
            crate::runner::background_done(&log, st.code());
        }
        checks.push(row(
            "note",
            format!("obs leg {leg} still running in the background (log: {log})"),
        ));
    }
    let mut r = Report::new("standup", checks, EXIT_REFUSED);
    r.exit = exit;
    r.ok = exit == EXIT_OK;
    Ok(r)
}

#[cfg(test)]
mod tests {

    use super::*;
    use std::process::Command;

    pub(super) fn repo_root() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    /// goat-standup.sh writes phase 11 as standup does: an open row at the
    /// operator step, closed by the resumed run (ops/scripts/standup-timings-close.py,
    /// tested by tests/test_standup_timings_close.py).
    #[test]
    fn the_script_records_the_operator_step_too() {
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        assert!(
            sh.contains(
                r#""$n" "$label" '-' '-' operator >> "$STATE_DIR/standup-$SITE-timings.tsv""#
            ),
            "the open row"
        );
        assert!(
            sh.contains(
                r#"standup-timings-close.py" "$STATE_DIR/standup-$SITE-timings.tsv" "$FROM""#
            ),
            "the close"
        );
    }

    /// goat-standup.sh writes the same six columns, so either driver's runs read back the same way.
    #[test]
    fn the_script_writes_the_cause_column_too() {
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        let rows: Vec<&str> = sh
            .lines()
            .filter(|l| l.contains("printf") && l.contains("standup-$SITE-timings.tsv"))
            .collect();
        assert_eq!(
            rows.len(),
            4,
            "a step, a wave step, the operator step and the controller: {rows:?}"
        );
        for l in rows {
            assert!(l.contains(r"'%s\t%s\t%s\t%s\t%s\t%s\n'"), "{l}");
        }
    }

    /// A joining site's mesh DNS values, as read_site derives them for
    /// test_site(true): the founder alpha, the goatnet's zone in ops/dns/alpha.
    pub(super) fn test_mesh_dns() -> crate::joinnode::MeshDns {
        crate::joinnode::MeshDns {
            zone: "zagros.example.org".into(),
            dir: "alpha".into(),
            first_name: "isitup.alpha.zagros.example.org".into(),
            group_name: "zagros-mesh-dns".into(),
            api: "https://zagros.example.org/api".into(),
            token: "ALPHA_NB_API_TOKEN".into(),
            peer_group: "alpha_hosts".into(),
        }
    }

    /// The types this build ships, and the obs legs of them.
    pub(super) fn no_files() -> (Targets, [Vec<Play>; 3]) {
        let t = targets::load(Path::new("/nonexistent")).unwrap();
        let legs = ["baseline", "utility", "stack"].map(|l| t.obs_leg(l).unwrap().plays.clone());
        (t, legs)
    }

    pub(super) fn test_site(joiner: bool) -> Site {
        Site {
            targets: no_files().0,
            obs_legs: no_files().1,
            repo: "/r".into(),
            site: "zagros".into(),
            group: "zagros_hosts".into(),
            upper: "ZAGROS".into(),
            obs_group: String::new(),
            state_dir: "/s".into(),
            ansible_pre: "PRE".into(),
            inv: "INV",
            profile: "lan".into(),
            joiner,
            join_founder_site: if joiner {
                "alpha".into()
            } else {
                String::new()
            },
            join_founder_group: if joiner {
                "alpha_hosts".into()
            } else {
                String::new()
            },
            acl_site: "zagros".into(),
            mgmt_fqdn: String::new(),
            intra_pair: false,
            fenced: false,
            obs: false,
            obs_why: String::new(),
            group_vars_exists: true,
            lite: false,
            lite_mesh_ip: false,
            nb_token_available: false,
            phase11_mint: false,
            mesh_dns: None,
            mesh_dns_hub: None,
            site_dns_zone: String::new(),
            spock_peers: Vec::new(),
            acme_dns_provider: String::new(),
            owner_email: "$OWNER_EMAIL".to_string(),
        }
    }

    /// A joiner's shared values come from its founder; a founder, and a joiner
    /// that names none, have no founder to read them from.
    #[test]
    fn a_joiner_names_the_founder_its_shared_values_come_from() {
        let j = test_site(true);
        assert_eq!(j.joiner_founder(), Some("alpha"));
        assert_eq!(
            j.founder_var("NB_API_TOKEN").as_deref(),
            Some("ALPHA_NB_API_TOKEN")
        );
        let f = test_site(false);
        assert_eq!(f.joiner_founder(), None);
        assert_eq!(f.founder_var("NB_API_TOKEN"), None);
        let mut unnamed = test_site(true);
        unnamed.join_founder_site.clear();
        assert_eq!(unnamed.joiner_founder(), None);
        let mut dashed = test_site(true);
        dashed.join_founder_site = "zagros-a".into();
        assert_eq!(
            dashed.founder_var("NB_ENCKEY").as_deref(),
            Some("ZAGROS_A_NB_ENCKEY")
        );
    }

    pub(super) fn phase_lines(s: &Site, o: &Options) -> Vec<(u32, String, String)> {
        plan(&repo_root(), s, o, "RESUME")
            .into_iter()
            .filter_map(|e| match e {
                Event::Phase(p) => Some((p.n, p.label, p.cmd)),
                _ => None,
            })
            .collect()
    }

    pub(super) fn dry_run_options(from: u32, to: u32) -> Options<'static> {
        Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from,
            to,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        }
    }

    /// traefik_acme_dns_provider: azure: phase 7 passes no credential on the
    /// command line and first tests the client secret is set, so the runner
    /// names it; a joiner's group_vars name its own, so it gets no test. The
    /// default stays the Cloudflare row.
    #[test]
    fn an_azure_dns_site_asks_for_the_client_secret_not_a_cloudflare_token() {
        let o = dry_run_options(1, 14);
        for joiner in [false, true] {
            let mut s = test_site(joiner);
            s.profile = "internet".into();
            if joiner {
                s.mesh_dns = Some(test_mesh_dns());
            }
            s.acme_dns_provider = "azure".into();
            let lines = phase_lines(&s, &o);
            let tls = lines
                .iter()
                .find(|l| l.0 == 7 && l.1.contains("public TLS certificate"))
                .expect("phase 7 TLS row");
            assert!(
                !tls.2.contains("cf_api_token") && !tls.2.contains("CLOUDFLARE"),
                "{}",
                tls.2
            );
            assert!(
                tls.2.ends_with("traefik-acme.yml -e target=zagros_hosts"),
                "{}",
                tls.2
            );
            assert_eq!(
                tls.2
                    .contains("test -n \"$(printenv AZURE_DNS_CLIENT_SECRET_ZAGROS)\" && "),
                !joiner,
                "{}",
                tls.2
            );
        }
        let mut f = test_site(false);
        f.profile = "internet".into();
        let lines = phase_lines(&f, &o);
        let tls = lines
            .iter()
            .find(|l| l.0 == 7 && l.1.contains("public TLS certificate"))
            .expect("phase 7 TLS row");
        assert!(
            tls.2.contains("CLOUDFLARE_API_TOKEN_ZAGROS") && !tls.2.contains("AZURE"),
            "{}",
            tls.2
        );
    }

    /// Phase 9's SPIRE row names the site it changes: this site's own server,
    /// called the founder's only on the founder. Both labels keep their graph
    /// node and their teardown declaration.
    #[test]
    fn the_spire_row_names_the_site_it_changes() {
        let o = dry_run_options(1, 14);
        let spire = |s: &Site| {
            phase_lines(s, &o)
                .into_iter()
                .find(|l| l.0 == 9 && l.2.contains("spire-deploy.yml"))
                .expect("the SPIRE row")
                .1
        };
        let (j, f) = (spire(&test_site(true)), spire(&test_site(false)));
        assert_eq!(j, "SPIRE server on this site (workload identity)");
        assert_eq!(
            f,
            "SPIRE server on this site, the founder (workload identity)"
        );
        let (dag, decls) = (
            load_graph(&repo_root()),
            load_teardown(&repo_root()).unwrap(),
        );
        for l in [&j, &f] {
            assert_eq!(
                graph_node(&dag, 9, l).map(|d| d.id.as_str()),
                Some("spire"),
                "{l}"
            );
            assert_eq!(
                serde_json::to_string(&teardown_decl(&decls, l).expect(l).services).unwrap(),
                r#"["spire-server","spire-agent"]"#
            );
        }
    }

    /// The founder's phase 11 step names the four names a sign-in resolves,
    /// under the site's zone, on one /etc/hosts line at the first host's mesh
    /// address: the dashboard, the management API, Hydra (the dashboard's
    /// AUTH_AUTHORITY) and Kratos.
    #[test]
    fn the_founders_phase_11_step_names_the_four_dashboard_hosts() {
        let o = dry_run_options(1, 14);
        let mut f = test_site(false);
        f.profile = "internet".into();
        f.site_dns_zone = "zagros.example.org".into();
        let step = phase_lines(&f, &o)
            .into_iter()
            .find(|l| l.0 == 11 && l.1.contains("first login"))
            .expect("the phase 11 step")
            .2;
        assert!(step.contains("'<mesh_ip_a> dashboard.zagros.zagros.example.org mgmt.zagros.zagros.example.org oauth2.zagros.zagros.example.org auth.zagros.zagros.example.org'"), "{step}");
        assert!(
            step.contains("mesh_ip_a in group_vars/zagros_hosts/vars.yml"),
            "{step}"
        );
        assert!(!step.contains("three dashboard hosts"), "{step}");
        // A site that declares no zone is told where it goes.
        f.site_dns_zone.clear();
        let step = phase_lines(&f, &o)
            .into_iter()
            .find(|l| l.0 == 11 && l.1.contains("first login"))
            .unwrap()
            .2;
        assert!(step.contains("dashboard.zagros.<site_dns_zone>"), "{step}");
    }

    /// The cross-goatnet row deploys the goatnet's own relay-health box, which
    /// is the founder's: a joining site skips it and says whose it is.
    #[test]
    fn a_joining_site_skips_the_goatnets_relay_health_box() {
        let o = dry_run_options(1, 14);
        let rows = |s: &Site| {
            plan(&repo_root(), s, &o, "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) if p.label.starts_with("join the cross-goatnet surfaces") => {
                        Some(format!("RUN {}", p.cmd))
                    }
                    Event::Skip { label, lines, .. }
                        if label.starts_with("join the cross-goatnet surfaces") =>
                    {
                        Some(lines.join(" | "))
                    }
                    _ => None,
                })
                .collect::<Vec<_>>()
        };
        let j = rows(&test_site(true));
        assert_eq!(j.len(), 1, "{j:?}");
        assert!(
            j[0].starts_with("SKIPPED — a joining site") && j[0].contains("founder alpha"),
            "{}",
            j[0]
        );
        let f = rows(&test_site(false));
        assert!(
            f.len() == 1
                && f[0].starts_with("RUN ")
                && f[0].ends_with("cross-env-apply.sh' --require zagros --only zagros"),
            "{f:?}"
        );
    }

    /// A joining internet site runs its own mesh DNS replica at phase 12, as
    /// its own nameserver group (ADR 1235): a gate on the founder's API token,
    /// then goat-coredns.yml on the site's group with the goatnet's zone, the
    /// founder's management and the founder's core group as the second
    /// replica. A founder site keeps its zone-only step. read_site derives
    /// the joiner's values from the checkout, and refuses a site with no zone
    /// to serve (GB-280).
    #[test]
    fn a_joining_internet_site_runs_its_mesh_dns_replica_at_phase_12() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(true);
        s.profile = "internet".into();
        s.mesh_dns = Some(test_mesh_dns());
        let lines = phase_lines(&s, &o);
        let gate = lines
            .iter()
            .position(|l| l.2.contains("require-secret.sh' GB-281 ALPHA_NB_API_TOKEN"))
            .expect("the token gate");
        assert_eq!(lines[gate].0, 12);
        let dns = &lines[gate + 1];
        assert_eq!(dns.0, 12);
        assert!(dns.2.ends_with("goat-coredns.yml --limit zagros_hosts -e mesh_dns_zone_dir_name=alpha -e mesh_coredns_smoke_test_name=isitup.alpha.zagros.example.org -e netbird_nameserver_group_name=zagros-mesh-dns -e netbird_api=https://zagros.example.org/api -e netbird_api_token_envvar=ALPHA_NB_API_TOKEN -e mesh_dns_peer_replica_group=alpha_hosts"), "{}", dns.2);
        assert!(!lines
            .iter()
            .any(|l| l.1.contains("joiners use the founder's DNS")));
        // A founder site keeps its zone-only step.
        let mut f = test_site(false);
        f.profile = "internet".into();
        let fl = phase_lines(&f, &o);
        assert!(fl.iter().any(|l| l.1
            == "[internet] mesh CoreDNS (only if this site has a mesh zone)"
            && l.2.contains("goat-coredns.yml --limit zagros_hosts;")));
        assert!(!fl.iter().any(|l| l.2.contains("require-secret.sh")));
    }

    /// Class 5 (GB-560): on a goatnet that names a hub, a joining internet
    /// site's run deploys its replica and writes no NetBird object; the site's
    /// nameserver group is written by goat-coredns.yml's NetBird part on the
    /// hub's group, through the hub's management, the site's first host's
    /// replica first and the founder's second, as join-node writes it.
    #[test]
    fn a_joining_internet_sites_mesh_dns_group_is_written_at_the_hub() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(true);
        s.profile = "internet".into();
        s.mesh_dns = Some(test_mesh_dns());
        s.mesh_dns_hub = Some((
            "alpha".into(),
            crate::joinnode::MeshDnsHub {
                site: "zagros".into(),
                group: "alpha_hosts".into(),
                api: "https://zagros.example.org/api".into(),
                token: "ALPHA_NB_API_TOKEN".into(),
                handset: "-e handset_dns_enabled=false".into(),
            },
        ));
        let lines = phase_lines(&s, &o);
        let dns: Vec<&(u32, String, String)> = lines
            .iter()
            .filter(|l| l.2.contains("goat-coredns.yml"))
            .collect();
        assert_eq!(dns.len(), 2, "{dns:#?}");
        assert!(dns.iter().all(|l| l.0 == 12));
        // No step runs the play on the site's own group with the group write on.
        // The play asserts its API token before any task, so the site's run
        // names the hub's token too, after the gate that resolves it.
        assert!(dns[0].2.ends_with("goat-coredns.yml --limit zagros_hosts -e mesh_dns_zone_dir_name=alpha -e mesh_coredns_smoke_test_name=isitup.alpha.zagros.example.org -e netbird_api_token_envvar=ALPHA_NB_API_TOKEN -e mesh_dns_register_group=false"), "{}", dns[0].2);
        let gate = lines
            .iter()
            .position(|l| l.2.contains("require-secret.sh' GB-281 ALPHA_NB_API_TOKEN"))
            .expect("the token gate");
        assert!(
            lines[gate + 1].2 == dns[0].2 && lines[gate + 2].2 == dns[1].2,
            "the gate, then the site's run, then the hub's"
        );
        for want in [
            " goat-coredns.yml -l alpha_hosts --tags netbird-nameserver ",
            "-e netbird_nameserver_group_name=zagros-mesh-dns ",
            "-e mesh_dns_group_site=zagros ",
            "-e netbird_nameserver_domain=zagros.example.org ",
            "-e netbird_api=https://zagros.example.org/api ",
            "-e netbird_api_token_envvar=ALPHA_NB_API_TOKEN ",
            "-e handset_dns_enabled=false ",
            r#"'{"mesh_dns_servers": [{"host": "{{ groups[\"zagros_hosts\"][0] }}", "mesh_ip": "{{ hostvars[groups[\"zagros_hosts\"][0]].mesh_ip_a }}"}, {"host": "{{ groups[\"alpha_hosts\"][0] }}", "mesh_ip": "{{ hostvars[groups[\"alpha_hosts\"][0]].mesh_ip_a }}"}]}'"#,
        ] {
            assert!(dns[1].2.contains(want), "{want:?} in {}", dns[1].2);
        }
        assert!(dns[1].1.contains("hub (alpha, alpha_hosts"), "{}", dns[1].1);
    }

    /// Six plays reach the founder alone through `-l "$FOUNDER_HOST"`, the
    /// declared naming rule (SPIRE, the LAN service surface, the LAN TLS
    /// routes, the dashboard, the portal, grant-keyd). An inventory whose
    /// founder is named otherwise, beside another host the pattern does match,
    /// let ansible print "skipping: no hosts matched" and exit 0 having done
    /// nothing. Each of those commands now runs its check first, in the same
    /// command: no host of the site's group in the two management inventories
    /// matches the limit, and the play is refused with GB-355, naming the
    /// pattern, the group and the inventories.
    #[test]
    fn a_founder_limit_that_selects_no_host_of_the_group_is_refused() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let t = crate::testdir::path("goatbuilder-founder-limit-");
        let root: &Path = t.as_ref();
        std::fs::create_dir_all(root.join("ops/scripts")).unwrap();
        std::fs::create_dir_all(root.join("ops/ansible/inventory")).unwrap();
        std::fs::copy(
            repo_root().join("ops/scripts/inventory-hosts.py"),
            root.join("ops/scripts/inventory-hosts.py"),
        )
        .unwrap();
        let limit = "-l \"$FOUNDER_HOST\"";
        let mut checks = Vec::new();
        for (profile, plays) in [("lan", 8), ("internet", 6)] {
            let mut s = test_site(false);
            s.profile = profile.into();
            s.repo = root.display().to_string();
            let lines = phase_lines(&s, &o);
            let limited: Vec<&(u32, String, String)> =
                lines.iter().filter(|l| l.2.contains(limit)).collect();
            assert_eq!(limited.len(), plays, "{profile}: {limited:#?}");
            for l in limited {
                let (check, play) = l.2.split_once(" && PRE ").unwrap_or_else(|| {
                    panic!("{profile} phase {}: no play after a check: {}", l.0, l.2)
                });
                assert!(
                    check.ends_with("--first-host zagros --require GB-355)\""),
                    "{profile} phase {} {}: the check must come first: {}",
                    l.0,
                    l.1,
                    l.2
                );
                assert!(play.contains(limit));
                // A row guarded on a site flag runs its check inside the guard
                // (`if grep ...; then <check> && PRE ...`): run the check alone.
                let (cd, rest) = check.split_once(" && ").unwrap();
                let fc = &rest[rest
                    .find("FOUNDER_HOST=")
                    .unwrap_or_else(|| panic!("no founder check in {check}"))..];
                checks.push(format!("{cd} && {fc}"));
            }
        }
        let run = |c: &str| Command::new("sh").arg("-c").arg(c).output().unwrap();
        // The founder named off the rule, and another host the pattern matches:
        // the case ansible passes having done nothing.
        std::fs::write(root.join("ops/ansible/inventory/mgmt-hosts.ini"), "[zagros_hosts]\ncore-1 ansible_host=192.0.2.10\n\n[zagros_obs_hosts]\nmgmt-zagros-01-obs ansible_host=192.0.2.11\n").unwrap();
        for c in &checks {
            let out = run(c);
            let err = String::from_utf8_lossy(&out.stderr);
            assert_eq!(out.status.code(), Some(1), "{c}\n{err}");
            assert!(err.starts_with("GB-355: "), "{err}");
            for word in [
                "'mgmt-zagros-01*'",
                "[zagros_hosts]",
                "inventory/mgmt-hosts.ini",
                "inventory/mgmt-hosts-mesh.ini",
            ] {
                assert!(err.contains(word), "{word} not in: {err}");
            }
        }
        // The founder named by the rule, in the mesh inventory a later file
        // adds: every check passes, prints nothing, and limits to that host.
        std::fs::write(
            root.join("ops/ansible/inventory/mgmt-hosts-mesh.ini"),
            "[zagros_hosts]\nmgmt-zagros-01 ansible_host=100.127.0.10\n",
        )
        .unwrap();
        for c in &checks {
            let out = run(c);
            assert_eq!(
                out.status.code(),
                Some(0),
                "{c}\n{}",
                String::from_utf8_lossy(&out.stderr)
            );
            assert!(out.stdout.is_empty() && out.stderr.is_empty());
            assert_eq!(
                String::from_utf8_lossy(
                    &run(&format!("{c} && printf %s \"$FOUNDER_HOST\"")).stdout
                ),
                "mgmt-zagros-01"
            );
        }
        // GBI-44: a founder whose core pair is named by ADR 1282 and declares
        // its router_role. The A side is the first host; the name rule above
        // would select none of them, and the play would be refused.
        std::fs::remove_file(root.join("ops/ansible/inventory/mgmt-hosts-mesh.ini")).unwrap();
        std::fs::write(root.join("ops/ansible/inventory/mgmt-hosts.ini"), "[zagros_hosts]\ncore-b-lab-zagros-pi ansible_host=192.0.2.11 router_role=B\ncore-a-lab-zagros-karbon ansible_host=192.0.2.10 router_role=A\n").unwrap();
        for c in &checks {
            let out = run(&format!("{c} && printf %s \"$FOUNDER_HOST\""));
            assert_eq!(
                out.status.code(),
                Some(0),
                "{c}\n{}",
                String::from_utf8_lossy(&out.stderr)
            );
            assert_eq!(
                String::from_utf8_lossy(&out.stdout),
                "core-a-lab-zagros-karbon",
                "{c}"
            );
        }
    }

    /// A rerun of phase 12 on a founder after join-node added a node to the
    /// site's own group failed in the account baseline: the play is `hosts:
    /// all`, it ran with `--limit <site>_hosts`, and the new node has no
    /// postgres-a. It reaches the founder alone (`--limit`, which
    /// ops/ci/check-standup-golden-path.py requires of a `hosts: all` play),
    /// its GB-355 check first, in both profiles; a joining site runs it nowhere.
    #[test]
    fn the_account_baseline_reaches_the_founder_alone() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for profile in ["lan", "internet"] {
            let mut s = test_site(false);
            s.profile = profile.into();
            let lines = phase_lines(&s, &o);
            let base: Vec<&(u32, String, String)> = lines
                .iter()
                .filter(|l| l.2.contains("goat-netbird-account-init.yml"))
                .collect();
            assert_eq!(base.len(), 1, "{profile}: {base:#?}");
            let (check, play) = base[0]
                .2
                .split_once(" && PRE ")
                .unwrap_or_else(|| panic!("{profile}: no check before the play: {}", base[0].2));
            assert!(
                check.ends_with("--first-host zagros --require GB-355)\""),
                "{profile}: {}",
                base[0].2
            );
            assert!(
                play.ends_with("goat-netbird-account-init.yml --limit \"$FOUNDER_HOST\""),
                "{profile}: {}",
                base[0].2
            );
        }
        let mut j = test_site(true);
        j.profile = "lan".into();
        assert!(!phase_lines(&j, &o)
            .iter()
            .any(|l| l.2.contains("goat-netbird-account-init.yml")));
    }

    /// Phase 5 no longer stops on purpose and phase 6 no longer re-runs the whole
    /// mgmt stack: 5 runs site-bootstrap's `stack` plays, 6 deploys Ory and then
    /// the `after-ory` plays, whose seed waits for the schema with Ory up.
    #[test]
    fn phase_5_runs_the_stack_and_phase_6_the_rest_after_ory() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        let sb: Vec<&(u32, String, String)> = lines
            .iter()
            .filter(|l| l.2.contains("site-bootstrap.yml"))
            .collect();
        assert_eq!(sb.len(), 2, "{sb:?}");
        assert_eq!(sb[0].0, 5);
        assert!(sb[0].2.ends_with("--skip-tags after-ory"), "{}", sb[0].2);
        assert!(
            !sb[0].2.contains("never had Ory") && !sb[0].2.contains("grep"),
            "no expected-stop wrapper: {}",
            sb[0].2
        );
        assert_eq!(sb[1].0, 6);
        assert!(sb[1].2.ends_with("--skip-tags stack"), "{}", sb[1].2);
        let ory = lines
            .iter()
            .position(|l| l.2.contains("ory-deploy.yml"))
            .unwrap();
        let rest = lines
            .iter()
            .position(|l| l.2.ends_with("--skip-tags stack"))
            .unwrap();
        assert!(ory < rest, "Ory deploys before the account seed");
        // A joiner's pass 3 runs the after-ory plays only: the stack plays read
        // nothing pass 3 changes, so they would repeat pass 1 to no effect.
        let j = phase_lines(&test_site(true), &o);
        let jsb: Vec<&(u32, String, String)> = j
            .iter()
            .filter(|l| l.2.contains(" site-bootstrap"))
            .collect();
        assert!(jsb[0].2.ends_with("--skip-tags after-ory"));
        assert!(
            jsb[1]
                .2
                .ends_with("-e ory_spock_wire_subscriptions=false --skip-tags stack"),
            "{}",
            jsb[1].2
        );
        // A joiner's site_id is a play variable: an extra one reaches every host.
        for l in &jsb {
            assert!(
                l.2.contains(" site-bootstrap-for.yml -e bootstrap_site=zagros "),
                "{}",
                l.2
            );
            assert!(!l.2.contains("-e site_id="), "{}", l.2);
        }
        // Ory is staged: joiner node + repset, founder subscription, joiner subscription + reconcile.
        let pass3 = j
            .iter()
            .position(|l| l.2.contains("-e ory_spock_wire_subscriptions=false"))
            .unwrap();
        let mirror = j
            .iter()
            .position(|l| l.1.contains("founder-side mirror"))
            .unwrap();
        let again = j
            .iter()
            .position(|l| l.2.ends_with("spock-mesh-wire.yml --limit zagros_hosts"))
            .unwrap();
        assert!(pass3 < mirror && mirror < again, "{pass3} {mirror} {again}");
        assert!(
            j[mirror]
                .2
                .contains("\"ory_spock_reconcile_history\":false"),
            "{}",
            j[mirror].2
        );
        // A founder keeps the plain form.
        assert!(
            sb.iter()
                .all(|l| l.2.contains(" site-bootstrap.yml -e site_id=zagros ")),
            "{sb:?}"
        );
    }

    /// A fresh site reaches phase 9 with no slot fragment: the portal that
    /// writes it comes in phase 12. Phase 9 asks the router's play for its
    /// first-render check, founder and joiner alike, and asks nothing else of
    /// the role (no unconditional bootstrap).
    #[test]
    fn phase_9_asks_for_the_first_render_check_on_a_fresh_site() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for joiner in [false, true] {
            let lines = phase_lines(&test_site(joiner), &o);
            let router: Vec<_> = lines
                .iter()
                .filter(|l| l.2.contains("zenoh-deploy.yml"))
                .collect();
            assert_eq!(router.len(), 1, "{router:?}");
            assert_eq!(router[0].0, 9);
            assert!(router[0].2.ends_with("zenoh-deploy.yml -e target=zagros_hosts -e zenoh_slot_fragment_bootstrap_if_unassigned=true"), "{}", router[0].2);
            assert!(
                !lines
                    .iter()
                    .any(|l| l.2.contains("zenoh_slot_fragment_bootstrap=")),
                "never the role's switch itself"
            );
        }
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        assert!(sh.contains("zenoh-deploy.yml -e target=$GROUP -e zenoh_slot_fragment_bootstrap_if_unassigned=true\""), "the script runs the same row");
    }

    pub(super) fn alive(pid: &str) -> bool {
        crate::runner::Cmd::new("kill")
            .args(["-0", pid])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|st| st.success())
            .unwrap_or(false)
    }

    /// Waits up to `secs` for `pid` to be gone.
    pub(super) fn gone_within(pid: &str, secs: u64) -> bool {
        let until = std::time::Instant::now() + std::time::Duration::from_secs(secs);
        while std::time::Instant::now() < until {
            if !alive(pid) {
                return true;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        !alive(pid)
    }

    pub(super) fn pid_in(f: &Path) -> String {
        let until = std::time::Instant::now() + std::time::Duration::from_secs(10);
        loop {
            let v = std::fs::read_to_string(f)
                .unwrap_or_default()
                .trim()
                .to_string();
            if !v.is_empty() || std::time::Instant::now() > until {
                return v;
            }
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
    }

    /// A run that stops before the renewal proof's join (a failed phase in 8
    /// to 12, the person's step) takes the whole proof with it: everything the
    /// proof started is in its own process group, and leaving the run kills
    /// that group. The script, by its own functions.
    #[test]
    fn the_script_kills_the_renewal_proof_when_it_exits_before_the_join() {
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        let start = sh.find("RENEWAL_LOG=").expect("the script's renewal block");
        let end = start + sh[start..].find("run_obs_leg_fg() {").unwrap();
        let t = tempfile::tempdir().unwrap();
        let d = t.path();
        std::fs::create_dir_all(d.join("ops/scripts")).unwrap();
        let runner = d.join("ops/scripts/standup-phase-run");
        std::fs::write(&runner, "#!/usr/bin/env bash\nexec bash -c \"$1\"\n").unwrap();
        crate::runner::Cmd::new("chmod")
            .args(["755", &runner.display().to_string()])
            .status()
            .unwrap();
        let pidf = d.join("grandchild.pid");
        let harness = format!("set -euo pipefail\nREPO='{r}'; STATE_DIR='{r}'; SITE=zagros; FROM=8; TO=14; PLAN=0; PARALLEL=1; PROFILE=internet\n{fns}\nrenewal_start proof \"sleep 300 & echo \\$! > '{p}'; wait\"\nwhile [ ! -s '{p}' ]; do sleep 0.1; done\nexit 4\n",
            r = d.display(), fns = &sh[start..end], p = pidf.display());
        let st = crate::runner::Cmd::new("bash")
            .args(["-c", &harness])
            .stdin(Stdio::null())
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(4), "the run's own exit code is kept");
        let pid = pid_in(&pidf);
        assert!(!pid.is_empty());
        assert!(
            gone_within(&pid, 5),
            "the proof's sleep {pid} outlived the script"
        );
    }

    /// Phase 12's ACL is one ansible-playbook run: the groups play, then the
    /// cutover in enforce mode (which creates the declared policies before it
    /// applies the Default-policy action). A joiner applies none.
    #[test]
    fn the_declared_acl_is_one_play_run_groups_then_enforce() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        let acl: Vec<&(u32, String, String)> = lines
            .iter()
            .filter(|l| l.2.contains("netbird-acl-"))
            .collect();
        assert_eq!(acl.len(), 1, "{acl:?}");
        let cmd = &acl[0].2;
        assert_eq!(acl[0].0, 12);
        assert_eq!(cmd.matches("ansible-playbook").count(), 1, "{cmd}");
        let (b, c) = (
            cmd.find("netbird-acl-bootstrap.yml").unwrap(),
            cmd.find("netbird-acl-cutover.yml").unwrap(),
        );
        assert!(b < c, "groups before the cutover: {cmd}");
        assert!(
            cmd.contains("-e mode=enforce -e confirm_cutover=YES"),
            "{cmd}"
        );
        let gate = lines
            .iter()
            .position(|l| {
                l.1.starts_with("the live NetBird account holds only the declared ACL")
            })
            .unwrap();
        assert!(
            lines.iter().position(|l| l.2 == *cmd).unwrap() < gate,
            "the posture gate still follows"
        );
        assert!(
            !phase_lines(&test_site(true), &o)
                .iter()
                .any(|l| l.2.contains("netbird-acl-")),
            "a joiner applies no ACL"
        );
    }

    /// The two parts phases 5 and 6 select: every play but the untagged pre-flight
    /// gate is `stack` or `after-ory`, the stack plays come first, and the account
    /// seed (the one play that needs Ory) opens the after-ory part.
    #[test]
    fn site_bootstrap_plays_are_tagged_stack_then_after_ory() {
        let text =
            std::fs::read_to_string(repo_root().join("ops/ansible/site-bootstrap.yml")).unwrap();
        let plays: Vec<serde_yaml::Value> = serde_yaml::from_str(&text).unwrap();
        let tags: Vec<(String, Vec<String>)> = plays
            .iter()
            .map(|p| {
                (
                    p.get("name")
                        .and_then(|n| n.as_str())
                        .unwrap_or_default()
                        .to_string(),
                    p.get("tags")
                        .and_then(|t| t.as_sequence())
                        .map(|s| {
                            s.iter()
                                .filter_map(|x| x.as_str().map(String::from))
                                .collect()
                        })
                        .unwrap_or_default(),
                )
            })
            .collect();
        assert!(
            tags[0].1.is_empty(),
            "the pre-flight gate runs in both phases"
        );
        // The first tag is the phase (stack or after-ory); a play may carry
        // more tags after it, so it can be run alone (hub-directives).
        let part: Vec<&str> = tags[1..]
            .iter()
            .map(|(n, t)| {
                assert!(!t.is_empty(), "{n}: no phase tag");
                t[0].as_str()
            })
            .collect();
        let first_after = part.iter().position(|t| *t == "after-ory").unwrap();
        assert!(
            part[..first_after].iter().all(|t| *t == "stack")
                && part[first_after..].iter().all(|t| *t == "after-ory"),
            "{part:?}"
        );
        assert!(
            tags[1 + first_after].0.contains("seed account"),
            "{}",
            tags[1 + first_after].0
        );
        assert!(
            text.contains("netbird_schema_wait_seconds"),
            "the schema wait is bounded by a named variable"
        );
    }

    /// A joiner's pass 3 skips the `stack` plays on the strength of this: no
    /// `stack` play reads a variable that differs between pass 1 and pass 3, so
    /// running them again in pass 3 would only repeat pass 1. A `stack` play that
    /// starts reading one must make pass 3 run it again.
    #[test]
    fn no_stack_play_reads_what_a_joiners_pass_3_changes() {
        let text =
            std::fs::read_to_string(repo_root().join("ops/ansible/site-bootstrap.yml")).unwrap();
        let plays: Vec<serde_yaml::Value> = serde_yaml::from_str(&text).unwrap();
        let stack: Vec<&serde_yaml::Value> = plays
            .iter()
            .filter(|p| {
                p.get("tags")
                    .and_then(|t| t.as_sequence())
                    .is_some_and(|t| t.iter().any(|x| x.as_str() == Some("stack")))
            })
            .collect();
        assert!(stack.len() > 5, "{}", stack.len());
        // What the stack plays bring in: their imported play, the task files
        // and the roles they or it import, read as text.
        let mut bodies: Vec<(String, String)> = stack
            .iter()
            .map(|p| {
                (
                    p.get("name")
                        .and_then(|n| n.as_str())
                        .unwrap_or_default()
                        .to_string(),
                    serde_yaml::to_string(p).unwrap(),
                )
            })
            .collect();
        bodies.push((
            "mgmt-host.yml".into(),
            std::fs::read_to_string(repo_root().join("ops/ansible/mgmt-host.yml")).unwrap(),
        ));
        let (mut files, mut roles) = (Vec::new(), Vec::new());
        for (_, b) in &bodies {
            let lines: Vec<&str> = b.lines().map(str::trim).collect();
            for (i, l) in lines.iter().enumerate() {
                if let Some(f) = l
                    .split_whitespace()
                    .find(|w| w.starts_with("tasks/") && w.ends_with(".yml"))
                {
                    files.push(f.to_string());
                }
                let role = l
                    .strip_prefix("- role: ")
                    .or_else(|| l.strip_prefix("role: "))
                    .or_else(|| {
                        l.strip_prefix("name: ")
                            .filter(|_| i > 0 && lines[i - 1].ends_with("_role:"))
                    });
                if let Some(r) = role {
                    roles.push(r.trim_matches('"').to_string());
                }
            }
        }
        assert!(
            roles.iter().any(|r| r == "traefik")
                && files
                    .iter()
                    .any(|f| f == "tasks/pgbackrest-config-preflight.yml"),
            "{roles:?} {files:?}"
        );
        for f in &files {
            bodies.push((
                f.clone(),
                std::fs::read_to_string(repo_root().join("ops/ansible").join(f)).unwrap(),
            ));
        }
        let mut dirs: Vec<std::path::PathBuf> = roles
            .iter()
            .map(|r| repo_root().join("ops/ansible/roles").join(r))
            .collect();
        while let Some(d) = dirs.pop() {
            for e in std::fs::read_dir(&d).unwrap().flatten() {
                let path = e.path();
                if path.is_dir() {
                    dirs.push(path);
                } else if path.extension().is_some_and(|x| x == "yml" || x == "j2") {
                    bodies.push((
                        path.display().to_string(),
                        std::fs::read_to_string(&path).unwrap(),
                    ));
                }
            }
        }
        for var in [
            "participates_in_spock",
            "has_durable_independent_state",
            "ory_spock_wire_subscriptions",
        ] {
            for (n, b) in &bodies {
                assert!(
                    !b.contains(var),
                    "{n} reads {var}: a joiner's pass 3 must run the stack plays again"
                );
            }
        }
    }

    pub(super) fn repo() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    /// The synth guard reads YAML, so it has to agree with what YAML means:
    /// every truthy spelling enables the step, and a comment does not.
    #[test]
    fn the_synth_guard_agrees_with_yaml() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        let line = lines
            .iter()
            .find(|l| l.2.contains("synth-vendors-slot-pool-deploy.yml"))
            .expect("the synth step is planned");
        assert!(
            line.2.contains("'^[[:space:]]*synth_vendors_enabled:"),
            "anchored past comments: {}",
            line.2
        );
        assert!(
            line.2.contains("(true|True|TRUE|yes|Yes|YES|on|On|ON|1)"),
            "{}",
            line.2
        );
        assert!(
            line.2.contains("cannot read group_vars/"),
            "an unreadable file fails: {}",
            line.2
        );
    }

    /// A play that fails must fail its step, so these two steps may not end in
    /// the `|| echo` that used to report a failed play as "not configured".
    #[test]
    fn optional_plays_do_not_mask_their_own_failure() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        for play in [
            "pubsub-state-mirror-deploy.yml",
            "zenoh-synth-vendors-slot-pool-deploy.yml",
        ] {
            let line = lines
                .iter()
                .find(|l| l.2.contains(play))
                .unwrap_or_else(|| panic!("{play} is in the plan"));
            assert!(
                line.2.contains("; then ") && line.2.ends_with("; fi"),
                "{}",
                line.2
            );
            assert!(!line.2.contains("|| echo"), "{}", line.2);
        }
    }

    /// The slot-pool synth play onboards each peer into a portal's slot pool and
    /// refuses any other portal model, so the step runs it only where the site's
    /// group_vars set `portal_identity_model: per-uuid-slot-pool`; on a
    /// per-vendor goatnet with synth on it says so in one line and skips, and the
    /// step succeeds. The planned command runs for real here, the play replaced
    /// by a stand-in that records its run.
    #[test]
    fn the_synth_step_runs_the_slot_pool_play_only_on_a_slot_pool_portal() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        let cmd = lines
            .iter()
            .find(|l| l.2.contains("synth-vendors-slot-pool-deploy.yml"))
            .expect("the synth step is planned")
            .2
            .clone();
        let body = cmd
            .split_once(" && ")
            .expect("the step starts with its cd")
            .1
            .to_string();
        for (model, runs) in [
            ("per-uuid-slot-pool", true),
            ("per-vendor", false),
            ("", false),
        ] {
            let dir = tempfile::tempdir().unwrap();
            let gv = dir.path().join("group_vars/zagros_hosts");
            std::fs::create_dir_all(&gv).unwrap();
            std::fs::write(
                gv.join("synth-vendors.yml"),
                "synth_vendors_enabled: true\n",
            )
            .unwrap();
            let vars = if model.is_empty() {
                "site_id: zagros\n".to_string()
            } else {
                format!("site_id: zagros\nportal_identity_model: {model}\n")
            };
            std::fs::write(gv.join("vars.yml"), vars).unwrap();
            let ran = dir.path().join("ran");
            let script = body.replacen(
                "PRE INV",
                &format!("echo played >> '{}'; true", ran.display()),
                1,
            );
            let out = std::process::Command::new("bash")
                .args(["-euo", "pipefail", "-c", &script])
                .current_dir(dir.path())
                .output()
                .unwrap();
            let stdout = String::from_utf8_lossy(&out.stdout).to_string();
            assert!(
                out.status.success(),
                "{model:?}: the step succeeds: {stdout}{}",
                String::from_utf8_lossy(&out.stderr)
            );
            assert_eq!(
                ran.exists(),
                runs,
                "{model:?}: the slot-pool play runs only on a slot-pool portal: {stdout}"
            );
            assert_eq!(
                stdout.contains("or its portal_identity_model is not per-uuid-slot-pool"),
                !runs,
                "{model:?}: {stdout}"
            );
        }
    }

    #[test]
    fn undeclared_environment_is_refused() {
        let o = Options {
            ack: "",
            env: "nowhere",
            site: "zagros-prod",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        assert!(standup(&repo(), &o).is_err());
    }

    /// A goatlite that names lite.mesh_ip plans mesh CoreDNS in phase 12; one that does
    /// not plans none, whatever zone files the checkout holds (lan-front-door.md).
    #[test]
    fn a_goatlite_with_lite_mesh_ip_plans_mesh_coredns() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let step = "[lan] mesh CoreDNS from ops/dns/pasture/mesh-hosts (a goatlite that names lite.mesh_ip), and the site's nameserver group pointed at it";
        let with = Site {
            lite_mesh_ip: true,
            ..lan_site(true, false)
        };
        let ev = plan(
            Path::new("/nonexistent"),
            &with,
            &o,
            "goatbuilder standup pasture --site pasture",
        );
        let ph = phases_of(&ev);
        let got: Vec<_> = ph.iter().filter(|p| p.label == step).collect();
        assert_eq!(got.len(), 1, "one mesh CoreDNS step");
        assert_eq!((got[0].n, got[0].kind), (12, "A"));
        assert_eq!(
            got[0].cmd,
            format!("cd '/r/ops/ansible' && PRE {INV} goat-coredns.yml --limit pasture_hosts -e skip_zone_registry_check=true -e mesh_coredns_host_zone_route_enabled=false")
        );
        let without = plan(
            Path::new("/nonexistent"),
            &lan_site(true, false),
            &o,
            "goatbuilder standup pasture --site pasture",
        );
        assert!(!phases_of(&without).iter().any(|p| p.label == step));
    }

    /// A site as read_site would build it for a LAN run, lite or not, with no
    /// group_vars on disk — the plan is pure in the Site.
    pub(super) fn lan_site(lite: bool, nb_token_available: bool) -> Site {
        Site {
            targets: no_files().0,
            obs_legs: no_files().1,
            repo: "/r".into(),
            site: "pasture".into(),
            group: "pasture_hosts".into(),
            upper: "PASTURE".into(),
            obs_group: "pasture_obs_hosts".into(),
            state_dir: "/h/.goat/state".into(),
            ansible_pre: "PRE".into(),
            inv: INV,
            profile: "lan".into(),
            joiner: false,
            join_founder_site: String::new(),
            join_founder_group: String::new(),
            acl_site: "pasture".into(),
            mgmt_fqdn: "mgmt.pasture.lan".into(),
            intra_pair: false,
            fenced: false,
            obs: false,
            obs_why: String::new(),
            group_vars_exists: false,
            lite,
            lite_mesh_ip: false,
            nb_token_available,
            phase11_mint: false,
            mesh_dns: None,
            mesh_dns_hub: None,
            site_dns_zone: String::new(),
            spock_peers: Vec::new(),
            acme_dns_provider: String::new(),
            owner_email: if lite {
                "a.learner@example.org".to_string()
            } else {
                "$OWNER_EMAIL".to_string()
            },
        }
    }

    /// `explain standup <phase>` answers from the catalog, by number or id.
    #[test]
    fn explain_answers_for_a_standup_phase() {
        let by_number =
            goat_errors::phases::explain_phase("standup", "12").expect("standup phase 12");
        let by_id = goat_errors::phases::explain_phase("standup", &by_number.id).unwrap();
        assert_eq!(by_number, by_id);
        assert!(goat_errors::phases::render_text(by_number)
            .contains("goatbuilder standup <env> --site <site> --from 12 --to 12 --dry-run"));
        assert!(goat_errors::phases::explain_phase("standup", "image-pull").is_some());
        assert!(goat_errors::phases::explain_phase("standup", "15").is_none());
    }

    pub(super) fn phases_of(ev: &[Event]) -> Vec<&Phase> {
        ev.iter()
            .filter_map(|e| {
                if let Event::Phase(p) = e {
                    Some(p)
                } else {
                    None
                }
            })
            .collect()
    }

    /// A goatlite joiner's phase 4 mints its leaves with its founder's CA and
    /// never asks for a CA of its own (GB-588): the flag that mints one when the
    /// root is missing is a founder's only.
    #[test]
    fn a_goatlite_joiners_phase_4_never_mints_a_ca() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let s = Site {
            joiner: true,
            join_founder_site: "meadow".into(),
            join_founder_group: "meadow_hosts".into(),
            acl_site: "meadow".into(),
            ..lan_site(true, false)
        };
        let ev = plan(
            Path::new("/r"),
            &s,
            &o,
            "goatbuilder standup pasture --site pasture",
        );
        let mint = phases_of(&ev)
            .into_iter()
            .find(|p| p.label == "mint leaf certs")
            .unwrap();
        assert_eq!(
            (mint.n, mint.cmd.as_str()),
            (4, "'/r/ops/scripts/mint-site-certs.sh' pasture")
        );
    }

    /// What the probe saw against what it should have seen, as a message that
    /// carries no value: the probe reads environment variables, so a failure must
    /// say how they differ without printing what was there.
    pub(super) fn probe_mismatch(got: &str, want: &str, what: &str) -> Option<String> {
        (got != want).then(|| {
            format!(
                "{what}: the probe saw {} byte(s) where {} were expected (values not shown)",
                got.len(),
                want.len()
            )
        })
    }

    #[test]
    fn a_probe_mismatch_never_prints_what_the_probe_saw() {
        assert_eq!(probe_mismatch("|x", "|x", "same"), None);
        let seen = "a-value-from-the-environment|0123abcd";
        let m = probe_mismatch(seen, "|0123abcd", "reader").unwrap();
        assert!(!m.contains("a-value-from-the-environment"), "{}", m.len());
        assert!(!m.contains("0123abcd"), "{}", m.len());
        let head = format!(
            "reader: the probe saw {} byte(s) where {} were expected",
            seen.len(),
            "|0123abcd".len()
        );
        assert!(m.starts_with(&head), "{}", m.len());
    }

    /// Phase 3 on a joiner takes the values every site shares from its founder,
    /// with join-node's step (join-site-secrets.py), and mints none of them; a
    /// founder's phase 3 is newsite-secrets.sh, as before.
    #[test]
    fn a_joiners_phase_3_takes_the_shared_secrets_from_its_founder() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let tree = tempfile::tempdir().unwrap();
        let three = |s: &Site| -> Vec<(String, String)> {
            phases_of(&plan(tree.path(), s, &o, "R"))
                .into_iter()
                .filter(|p| p.n == 3)
                .map(|p| (p.label.clone(), p.cmd.clone()))
                .collect()
        };
        let j = three(&test_site(true));
        assert_eq!(j.len(), 1, "{j:?}");
        assert_eq!(
            j[0],
            crate::joinnode::joiner_site_secrets_step("/r", "zagros", "alpha"),
            "join-node's step, unchanged"
        );
        assert!(
            j[0].1
                .contains("ops/scripts/join-site-secrets.py' zagros --founder alpha"),
            "{}",
            j[0].1
        );
        assert!(
            !j[0].1.contains("newsite-secrets.sh'"),
            "a joiner mints no shared value: {}",
            j[0].1
        );
        let f = three(&test_site(false));
        assert_eq!(
            f,
            vec![(
                "generate per-instance secrets".to_string(),
                "'/r/ops/scripts/newsite-secrets.sh' zagros".to_string()
            )]
        );
    }

    /// A stand-in for ops/scripts/standup-phase-run: it runs the planned line in
    /// bash as the real runner does, with no secrets posture to load.
    pub(super) const STAND_IN_RUNNER: &str = "#!/bin/sh\nexec bash -c \"$1\"\n";

    /// A joiner's NetBird token answers to its own name and to its founder's;
    /// a founder's to its own alone.
    #[test]
    fn the_netbird_token_names_are_the_sites_own_and_a_joiners_founders() {
        assert_eq!(
            test_site(true).nb_token_names(),
            ["ZAGROS_NB_API_TOKEN", "ALPHA_NB_API_TOKEN"]
        );
        assert_eq!(test_site(false).nb_token_names(), ["ZAGROS_NB_API_TOKEN"]);
    }

    /// A `~/` value of plain characters stands as it is, so the shell still
    /// expands the home directory; only a part that needs quoting is quoted.
    #[test]
    fn a_home_relative_word_is_quoted_only_after_the_tilde_and_only_when_it_must_be() {
        assert_eq!(sh_word("~/.goat/state"), "~/.goat/state");
        assert_eq!(sh_word("~/a b"), "~/'a b'");
        assert_eq!(sh_word("default"), "default");
        assert_eq!(sh_word("a b"), "'a b'");
        assert_eq!(sh_word(""), "''");
    }

    pub(super) fn code_of<T>(r: Result<T>) -> Option<String> {
        r.err().and_then(|e| {
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.clone())
        })
    }

    /// A founder's CA id is one value: a group_vars goat_ca_id that differs from
    /// the manifest's ca.ca_id is refused naming both (GB-617); an agreeing,
    /// templated or absent one, a file that is not YAML, a joiner, a goatlite and
    /// a manifest with no CA id are not judged.
    #[test]
    fn a_founders_goat_ca_id_must_be_the_ca_its_manifest_names() {
        let repo = crate::testdir::path("gb-ca-id-");
        let manifests = repo.join("ops/enrollment/manifests");
        let gv = repo.join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&manifests).unwrap();
        std::fs::write(
            manifests.join("zagros-certs.yaml"),
            "ca:\n  ca_id: zagros-ca-2\n",
        )
        .unwrap();
        let with = |files: &[(&str, &str)]| {
            let _ = std::fs::remove_dir_all(&gv);
            std::fs::create_dir_all(&gv).unwrap();
            for (name, text) in files {
                std::fs::write(gv.join(name), text).unwrap();
            }
        };
        let founder = test_site(false);
        with(&[("vars.yml", "goat_ca_id: zagros-ca-2\n")]);
        assert!(check_ca_id(&repo, &founder).is_ok(), "agreeing");
        with(&[("vars.yml", "goat_ca_id: zagros-ca-1\n")]);
        let e = check_ca_id(&repo, &founder).unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-617"),
            "{e}"
        );
        let text = e.to_string();
        assert!(
            text.contains(
                "ops/ansible/group_vars/zagros_hosts/vars.yml sets goat_ca_id: zagros-ca-1"
            ) && text.contains("ca.ca_id: zagros-ca-2"),
            "{text}"
        );
        with(&[("main.yaml", "goat_ca_id: zagros-ca-1\n")]);
        assert_eq!(
            code_of(check_ca_id(&repo, &founder)).as_deref(),
            Some("GB-617"),
            "a .yaml file is group_vars too"
        );
        with(&[("notes.txt", "goat_ca_id: zagros-ca-1\n")]);
        assert!(
            check_ca_id(&repo, &founder).is_ok(),
            "a file that is not YAML is not read"
        );
        with(&[("vars.yml", "goat_ca_id: \"{{ site_ca_id }}\"\n")]);
        assert!(
            check_ca_id(&repo, &founder).is_ok(),
            "a templated value is Ansible's to resolve"
        );
        with(&[("vars.yml", "goat_ca_id: zagros-ca-1\n")]);
        assert!(
            check_ca_id(&repo, &test_site(true)).is_ok(),
            "a joiner trusts its founder's CA"
        );
        assert!(
            check_ca_id(
                &repo,
                &Site {
                    lite: true,
                    ..test_site(false)
                }
            )
            .is_ok(),
            "a goatlite renders its own group_vars"
        );
        std::fs::write(manifests.join("zagros-certs.yaml"), "ca:\n  ca_id: \"\"\n").unwrap();
        assert!(
            check_ca_id(&repo, &founder).is_ok(),
            "a manifest that names no CA id has nothing to compare"
        );
    }

    /// Run only by the test above, in its own process.
    #[test]
    #[ignore = "reads the process environment the test above sets; run in its own process by the_operator_environment_is_read_at_the_start_and_an_empty_value_is_none"]
    fn operator_environment_in_its_own_process() {
        if !std::env::args().any(|a| a == "standup::tests::operator_environment_in_its_own_process")
        {
            return;
        }
        let env = SiteEnv::process();
        let rs = RunState::from_operator();
        assert_eq!(env.home, "/home/a-test-user");
        match std::env::var("GB_TEST_OPERATOR_ENV").as_deref() {
            Ok("set") => {
                assert_eq!(env.aws_profile.as_deref(), Some("acme-prof"));
                assert_eq!(
                    rs,
                    RunState {
                        trunk: None,
                        pubsub_token: Some("pubsub-token-value".into()),
                        minted: Vec::new()
                    }
                );
            }
            Ok("empty") => {
                assert_eq!(env.aws_profile, None);
                assert_eq!(rs, RunState::default());
            }
            other => panic!("GB_TEST_OPERATOR_ENV is {other:?}"),
        }
    }
}
