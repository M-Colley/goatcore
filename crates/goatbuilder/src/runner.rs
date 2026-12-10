//! The one door every child process goes through (docs/design/goatbuilder-legibility.md,
//! step 2). Nothing else in goatbuilder calls `Command::new`; a test holds every other
//! file to that (tests/legibility_one_door.rs).
//!
//! [`Cmd`] builds a command the way `std::process::Command` does, and runs it three
//! ways: [`Cmd::status`] streams the child's output while it runs, [`Cmd::output`]
//! captures it, [`Cmd::spawn`] starts it in the background. Every way:
//!
//! - logs the command under `-v` (crate::trace);
//! - inside a run ([`begin`]), prints the frame on stderr BEFORE the child can
//!   print anything (the phase, what it is for, the exact command, the host, the log
//!   file), copies the child's output to a per-command log under
//!   `<state>/runs/<id>/logs/` while still streaming it, prints the outcome and the
//!   duration, and keeps a [`CommandEntry`] that the run record writes;
//! - outside a run (read-only verbs, unit tests), does exactly what `Command` does.
//!
//! What prints follows the output level (crate::progress,
//! docs/design/goatbuilder-output-levels.md). At the default, normal, a phase
//! that succeeds is two lines, its heading and its time; the command line is
//! debug's (`-vv`), and the child's output reaches the terminal only at verbose
//! (`-v`) and debug, always on stderr. Every line, the child's output included,
//! goes to the run's log, `output.log`, whatever the level. At debug a phase that
//! succeeds reads:
//!
//! ```text
//! Phase 5 · mgmt-stack: site-bootstrap up to the account seed
//!   $ cd ops/ansible && ../scripts/with-aws default -- ...   (on alpha_hosts; log ~/.goat/state/runs/…/logs/003-5.log)
//!   ok in 12s
//! ```
//!
//! A phase that fails prints the failure block at every level
//! (`progress::failure_block`).
//!
//! A command outside a phase (a probe such as the fresh-source check or a `git`
//! read) prints nothing when it succeeds: it is in the record, and logged under
//! `-v`. When it fails it prints one line, `· FAILED: <command>: exit 2 in 0.1s; log …`.
//!
//! To write the log while streaming, the child's stdout and stderr are pipes the
//! runner copies to the terminal and the log; stdin stays inherited, so a prompt still
//! works. A child therefore does not see a terminal on its output. With
//! `GOATBUILDER_CHILD_TTY=1` a streamed command inherits the terminal as before and
//! no log is written for it (the record says so).

// Step 2a builds the door; step 2b moves every call site to it and step 4 writes
// the record, which use the rest of this module. Removed with 2b.
#![allow(dead_code)]

use std::ffi::OsStr;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Output, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use serde::Serialize;

use crate::progress::Level;

/// One process the tool started, as the run record keeps it.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct CommandEntry {
    /// The phase it ran in; `None` for a probe outside any phase.
    pub phase: Option<String>,
    /// The line as a shell reads it.
    pub command: String,
    pub argv: Vec<String>,
    /// Where it acts; `None` is this machine.
    pub host: Option<String>,
    /// The log of its output; `None` when it was not captured (see `log_note`).
    pub log: Option<String>,
    /// Why there is no log, when there is none.
    pub log_note: Option<String>,
    pub started: String,
    pub ended: Option<String>,
    /// Exit code; `None` while running, killed by a signal, or failed to start.
    pub exit: Option<i32>,
    pub secs: Option<f64>,
}

/// The phase the next commands belong to.
#[derive(Debug, Clone)]
struct Phase {
    id: String,
    name: String,
    purpose: String,
    /// Whether its header is printed yet.
    shown: bool,
    /// Its usual time on this machine (progress::usual_secs), read when its
    /// header prints.
    usual: Option<u64>,
    /// The graph node it runs, for a step that runs beside others under one
    /// phase id (phase 12's waves): its events carry it as `node`.
    node: Option<String>,
    /// A result the verb gave it without a command (`skipped`, `stopped`), with
    /// why: its `step-finish` carries these in place of one read from an exit.
    ended: Option<(&'static str, String)>,
    /// When it opened, for its `step-finish` seconds.
    t0: Instant,
}

/// One phase as the run record keeps it.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct PhaseEntry {
    pub id: String,
    pub name: String,
    pub purpose: String,
    pub started: String,
    pub ended: Option<String>,
    /// The first non-zero exit of its commands, else 0; `None` when it ran no
    /// command, or one that did not start.
    pub exit: Option<i32>,
    pub commands: usize,
    /// What the verb concluded for a phase that started no command, such as a
    /// step it skipped (`not checked: the deploy failed`).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub verdict: Option<String>,
}

/// Work a step did not do and a person still owes, from a `goatbuilder-owed:`
/// line in its output (progress::owed_marker): the run record keeps it and the
/// run's end prints it.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct OwedEntry {
    pub phase: String,
    pub line: String,
}

/// A run as it ends: what the run record writes.
#[derive(Debug, Clone)]
pub struct Finished {
    pub dir: PathBuf,
    pub verb: String,
    pub args: Vec<String>,
    pub tree_commit: Option<String>,
    pub started: String,
    pub phases: Vec<PhaseEntry>,
    pub commands: Vec<CommandEntry>,
    pub inputs: serde_json::Value,
    /// Files in the checkout the run wrote, relative to it, in the order written.
    pub wrote: Vec<String>,
    /// What its steps said they left owed, each line once, in the order printed.
    pub owed: Vec<OwedEntry>,
}

struct Run {
    dir: PathBuf,
    seq: u32,
    /// Whether the run's log path has printed: with the first phase heading.
    log_shown: bool,
    /// The open phase's failure, for its `step-finish` event: why, the matched
    /// codes, the first fix, and the log of the command that failed.
    failure: Option<StepFailure>,
    /// Steps whose commands run in the background, waiting for their end.
    pending: Vec<Pending>,
    phase: Option<Phase>,
    commands: Vec<CommandEntry>,
    verb: String,
    args: Vec<String>,
    tree_commit: Option<String>,
    started: String,
    phases: Vec<PhaseEntry>,
    /// The index in `commands` where the open phase began.
    phase_from: usize,
    inputs: serde_json::Value,
    wrote: Vec<String>,
    owed: Vec<OwedEntry>,
    /// Unit tests share one process: a run belongs to the test thread that
    /// began it (`owner`), so another test's phase, command or end never joins
    /// it. A real run is the whole process, its worker threads included.
    #[cfg(test)]
    owner: u64,
}

fn now() -> String {
    chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true)
}

/// The note on a command started in the background (`Cmd::spawn`).
const IN_BACKGROUND: &str = "started in the background; its end is not recorded";

/// Close the open phase entry, if any: its end, its exit, its command count.
fn close_phase(r: &mut Run) {
    let open = r
        .phase
        .as_ref()
        .filter(|p| p.shown)
        .map(|p| (p.node.clone(), p.t0));
    let ended = r.phase.as_ref().and_then(|p| p.ended.clone());
    let failure = r.failure.take();
    let last_log = r.commands[r.phase_from..]
        .iter()
        .rev()
        .find_map(|c| c.log.clone());
    let background = r.commands.len() > r.phase_from
        && r.commands[r.phase_from..]
            .iter()
            .all(|c| c.log_note.as_deref() == Some(IN_BACKGROUND));
    let mut pending = None;
    if let Some(p) = r.phases.last_mut().filter(|p| p.ended.is_none()) {
        let cmds = &r.commands[r.phase_from..];
        p.ended = Some(now());
        p.commands = cmds.len();
        p.exit = if matches!(ended, Some(("ok", _))) {
            Some(0)
        } else if cmds.is_empty()
            || cmds
                .iter()
                .any(|c| c.exit.is_none() && c.log_note.as_deref() == Some("did not start"))
        {
            None
        } else {
            Some(
                cmds.iter()
                    .filter_map(|c| c.exit)
                    .find(|e| *e != 0)
                    .unwrap_or(0),
            )
        };
        // --progress json: a phase that started a command ends with its event.
        // One whose commands all run in the background (phase 12's waves, the
        // observability legs, the image pull) ends when the verb waits for it
        // (`background_done`), not when the next step opens.
        if let (Some((node, t0)), true) = (open, crate::progress::json()) {
            if let Some((result, why)) = ended {
                let why = (result != "ok").then(|| vec![why]);
                step_finish(Finish {
                    step: &p.id,
                    node: node.as_deref(),
                    name: &p.name,
                    t0,
                    exit: p.exit,
                    commands: 0,
                    result: Some(result),
                    log: None,
                    why,
                    codes: None,
                    fix: None,
                });
            } else if background {
                pending = Some(Pending {
                    step: p.id.clone(),
                    node,
                    name: p.name.clone(),
                    t0,
                    log: last_log,
                });
            } else {
                let (why, codes, fix, log) = match failure {
                    Some(f) => (Some(f.why), Some(f.codes), f.fix, f.log.or(last_log)),
                    None => (None, None, None, last_log),
                };
                step_finish(Finish {
                    step: &p.id,
                    node: node.as_deref(),
                    name: &p.name,
                    t0,
                    exit: p.exit,
                    commands: p.commands,
                    result: None,
                    log,
                    why,
                    codes,
                    fix,
                });
            }
        }
    }
    if let Some(w) = pending {
        r.pending.push(w);
    }
}

/// What a step's `step-finish` says it came to, from its exit and how many
/// commands it started: `ok`, `not-converged` (exit 3), `skipped` (it started
/// none) or `failed` (a non-zero exit, or a command that did not start).
pub(crate) fn step_result(exit: Option<i32>, commands: usize) -> &'static str {
    match (exit, commands) {
        (Some(0), _) => "ok",
        (Some(3), _) => "not-converged",
        (None, 0) => "skipped",
        _ => "failed",
    }
}

/// One step's end, as its `step-finish` event carries it.
struct Finish<'a> {
    step: &'a str,
    node: Option<&'a str>,
    name: &'a str,
    t0: Instant,
    exit: Option<i32>,
    commands: usize,
    /// The result the verb gave the step, when it gave one (`skipped`, `stopped`).
    result: Option<&'static str>,
    log: Option<String>,
    why: Option<Vec<String>>,
    codes: Option<Vec<String>>,
    fix: Option<String>,
}

/// The `step-finish` event of one step; a failed step is remembered as the one
/// that stopped the run.
fn step_finish(f: Finish) {
    let result = f.result.unwrap_or_else(|| step_result(f.exit, f.commands));
    if result == "failed" {
        *FAILED_STEP.lock().unwrap_or_else(|e| e.into_inner()) = Some(f.step.to_string());
    }
    let secs = (f.t0.elapsed().as_secs_f64() * 10.0).round() / 10.0;
    event(
        "step-finish",
        serde_json::json!({"step": f.step, "node": f.node, "name": f.name, "secs": secs, "result": result, "exit": f.exit, "log": f.log, "why": f.why, "codes": f.codes, "fix": f.fix}),
    );
}

/// A step whose commands run in the background, open until the verb waits for
/// it: its `step-finish` comes from `background_done`.
#[derive(Debug, Clone)]
struct Pending {
    step: String,
    node: Option<String>,
    name: String,
    t0: Instant,
    /// The log of its command: the key `background_done` finds it by.
    log: Option<String>,
}

/// The verb waited for a command it started in the background with its log at
/// `log` (`Cmd::logged_at`), and it ended with `exit`: under `--progress json`,
/// the `step-finish` event of the step that command belongs to, keyed to that
/// step and no other, with why it failed when it did.
pub fn background_done(log: &str, exit: Option<i32>) {
    background_stop(Some(log));
    let mut guard = lock_run();
    let Some(r) = guard.as_mut() else { return };
    // The step may still be the open one: no step opened after it.
    if r.phase.as_ref().is_some_and(|p| p.shown)
        && r.commands[r.phase_from..]
            .iter()
            .any(|c| c.log.as_deref() == Some(log))
    {
        close_phase(r);
        r.phase = None;
    }
    let Some(i) = r.pending.iter().position(|w| w.log.as_deref() == Some(log)) else {
        return;
    };
    let w = r.pending.remove(i);
    drop(guard);
    let (why, codes, fix) = if step_result(exit, 1) == "failed" {
        let (why, codes, fix) = crate::progress::failure_parts(Some(Path::new(log)), false);
        (Some(why), Some(codes), fix)
    } else {
        (None, None, None)
    };
    step_finish(Finish {
        step: &w.step,
        node: w.node.as_deref(),
        name: &w.name,
        t0: w.t0,
        exit,
        commands: 1,
        result: None,
        log: Some(log.to_string()),
        why,
        codes,
        fix,
    });
}

/// The background steps the verb never waited for (the run stopped before it
/// joined them): each ends with a `step-finish` whose result is `not-waited`.
fn not_waited(r: &mut Run) {
    for w in r.pending.drain(..) {
        let secs = (w.t0.elapsed().as_secs_f64() * 10.0).round() / 10.0;
        event(
            "step-finish",
            serde_json::json!({"step": w.step, "node": w.node, "name": w.name, "secs": secs, "result": "not-waited", "log": w.log}),
        );
    }
}

/// A phase's failure, as its `step-finish` event carries it.
#[derive(Debug, Clone)]
struct StepFailure {
    why: Vec<String>,
    codes: Vec<String>,
    fix: Option<String>,
    log: Option<String>,
}

/// The id of the last phase that failed, for the `run-finish` event.
static FAILED_STEP: Mutex<Option<String>> = Mutex::new(None);

/// The step that stopped the run, when one failed.
pub fn failed_step() -> Option<String> {
    FAILED_STEP
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone()
}

/// One `--progress json` event, on stderr (or a test's sink) and in the run's log.
fn event(name: &str, fields: serde_json::Value) {
    let line = crate::progress::event_line(name, fields);
    crate::progress::log(&line);
    say(&line);
}

static RUN: Mutex<Option<Run>> = Mutex::new(None);
/// Where the frame goes: stderr, or a file a test reads.
static SINK: Mutex<Option<PathBuf>> = Mutex::new(None);
/// Test builds: the thread whose test set the sink.
#[cfg(test)]
static SINK_OWNER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

/// A process runs one verb, so one run. Tests run side by side in one process,
/// and many of them reach the runner (standup's teardown, push, federate): in
/// test builds the run and the frame sink belong to the thread that opened them,
/// and to the ticker thread the runner starts for that run. A call from any
/// other thread sees no run and writes its lines to stderr.
#[cfg(test)]
mod owner {
    use std::cell::Cell;
    use std::sync::atomic::{AtomicU64, Ordering};

    static NEXT: AtomicU64 = AtomicU64::new(1);

    thread_local! {
        static TOKEN: Cell<u64> = const { Cell::new(0) };
    }

    /// This thread's token, given on first use.
    pub(super) fn token() -> u64 {
        TOKEN.with(|t| {
            if t.get() == 0 {
                t.set(NEXT.fetch_add(1, Ordering::Relaxed));
            }
            t.get()
        })
    }

    /// A helper thread the runner starts for a run acts as that run's thread.
    pub(super) fn adopt(token: u64) {
        TOKEN.with(|t| t.set(token));
    }
}

/// Whether a command outside a run is a probe (`probe_without_a_run`): logged,
/// and printed on stderr at verbose and debug.
static PROBES_SHOWN: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
static PROBES_PRINTED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// A read-only verb (`doctor`, `status`, `preflight`, `validate`) starts no run,
/// and its child processes show as probes at verbose and debug
/// (goatbuilder-output-levels.md, "Where it applies"). Any other verb that starts
/// no run, a dry run among them, keeps them off stderr as before: the parity
/// gates read a JSON dry run's stdout and stderr as one document. With `-o json`
/// or `-o yaml` (`printed` false) a read-only verb's probes go to its log alone,
/// for the same reason: its document is the caller's, and stays one.
pub fn show_probes_outside_a_run(on: bool, printed: bool) {
    PROBES_SHOWN.store(on, std::sync::atomic::Ordering::Relaxed);
    PROBES_PRINTED.store(on && printed, std::sync::atomic::Ordering::Relaxed);
}

fn probes_printed() -> bool {
    PROBES_PRINTED.load(std::sync::atomic::Ordering::Relaxed)
}

fn lock_run() -> std::sync::MutexGuard<'static, Option<Run>> {
    let guard = RUN.lock().unwrap_or_else(|e| e.into_inner());
    #[cfg(test)]
    if guard.as_ref().is_some_and(|r| r.owner != owner::token()) {
        // Another test's run: this thread has none (`owner`).
        drop(guard);
        static NO_RUN: Mutex<Option<Run>> = Mutex::new(None);
        return NO_RUN.lock().unwrap_or_else(|e| e.into_inner());
    }
    guard
}

/// A line of the frame at level `at` (goatbuilder-output-levels.md): always in
/// the run's log, and on stderr when the level in force shows it.
fn say_at(at: Level, line: &str) {
    crate::progress::log(line);
    if crate::progress::shows(at) {
        say(line);
    }
}

fn say(line: &str) {
    let sink = SINK.lock().unwrap_or_else(|e| e.into_inner());
    // Test builds: another test's sink is not this thread's (`owner`).
    #[cfg(test)]
    let sink = if SINK_OWNER.load(std::sync::atomic::Ordering::Relaxed) == owner::token() {
        (*sink).clone()
    } else {
        None
    };
    match sink.as_ref() {
        Some(path) => {
            if let Ok(mut f) = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(path)
            {
                let _ = writeln!(f, "{line}");
            }
        }
        None => {
            let mut e = std::io::stderr();
            let _ = write!(e, "{}", around_block(line));
            let _ = e.flush();
        }
    }
}

/// Start a run: commands from now on are framed, logged and recorded under
/// `<state_dir>/runs/<id>/`. The directory is made when the first command runs, so
/// a run that starts nothing leaves nothing behind. Returns the run's directory.
pub fn begin(
    state_dir: &Path,
    verb: &str,
    args: Vec<String>,
    tree_commit: Option<String>,
) -> PathBuf {
    let id = format!(
        "{}-{verb}-{}",
        chrono::Utc::now().format("%Y%m%dT%H%M%SZ"),
        std::process::id()
    );
    // The run's log (progress.rs) opened the run's directory already when the
    // verb shows progress; the record goes beside it.
    let dir = crate::progress::run_dir().unwrap_or_else(|| state_dir.join("runs").join(id));
    *FAILED_STEP.lock().unwrap_or_else(|e| e.into_inner()) = None;
    *RUN.lock().unwrap_or_else(|e| e.into_inner()) = Some(Run {
        dir: dir.clone(),
        seq: 0,
        log_shown: false,
        failure: None,
        pending: Vec::new(),
        phase: None,
        commands: Vec::new(),
        verb: verb.to_string(),
        args,
        tree_commit,
        started: now(),
        phases: Vec::new(),
        phase_from: 0,
        inputs: serde_json::Value::Array(Vec::new()),
        wrote: Vec::new(),
        owed: Vec::new(),
        #[cfg(test)]
        owner: owner::token(),
    });
    dir
}

/// End the run; its commands, in the order they started.
/// End the run: everything the run record writes, or `None` outside a run.
pub fn end() -> Option<Finished> {
    background_stop(None);
    let mut r = lock_run().take()?;
    close_phase(&mut r);
    not_waited(&mut r);
    Some(Finished {
        dir: r.dir,
        verb: r.verb,
        args: r.args,
        tree_commit: r.tree_commit,
        started: r.started,
        phases: r.phases,
        commands: r.commands,
        inputs: r.inputs,
        wrote: r.wrote,
        owed: r.owed,
    })
}

/// A file in the checkout this run wrote (relative to the checkout), so the
/// run record names it and a person can see what to review and commit.
pub fn wrote(path: &str) {
    if let Some(r) = lock_run().as_mut() {
        if !r.wrote.iter().any(|p| p == path) {
            r.wrote.push(path.to_string());
        }
    }
}

/// The run's inputs, each with its source (docs/design/goatbuilder-legibility.md
/// §"Run record"), as the verb that knows them gives them. Never a secret value.
pub fn set_inputs(inputs: serde_json::Value) {
    if let Some(r) = lock_run().as_mut() {
        r.inputs = inputs;
    }
}

/// The commands of the run so far.
pub fn commands() -> Vec<CommandEntry> {
    lock_run()
        .as_ref()
        .map(|r| r.commands.clone())
        .unwrap_or_default()
}

/// The commands that follow belong to phase `id` (`"5"`, `"image-pull"`), named
/// `name`, for `purpose`. Its header prints with its first command.
pub fn phase(id: &str, name: &str, purpose: &str) {
    open_phase(id, name, purpose, None);
}

/// As [`phase`], for a step that runs beside others under the same phase id:
/// `node` is its node in the stand-up's graph (ops/goatbuilder/standup-dag.yaml),
/// and its `--progress json` events carry it, so a program tells the steps apart.
pub fn phase_node(id: &str, name: &str, purpose: &str, node: &str) {
    open_phase(id, name, purpose, Some(node.to_string()));
}

fn open_phase(id: &str, name: &str, purpose: &str, node: Option<String>) {
    if let Some(r) = lock_run().as_mut() {
        close_phase(r);
        r.phase_from = r.commands.len();
        r.phases.push(PhaseEntry {
            id: id.to_string(),
            name: name.to_string(),
            purpose: purpose.to_string(),
            started: now(),
            ended: None,
            exit: None,
            commands: 0,
            verdict: None,
        });
        r.phase = Some(Phase {
            id: id.to_string(),
            name: name.to_string(),
            purpose: purpose.to_string(),
            shown: false,
            usual: None,
            node,
            ended: None,
            t0: Instant::now(),
        });
    }
}

/// The verb's verdict on the phase now open, kept in its record entry: for a
/// step it skips, which starts no command and so has no exit.
pub fn verdict(text: &str) {
    if let Some(r) = lock_run().as_mut() {
        if let Some(p) = r.phases.last_mut().filter(|p| p.ended.is_none()) {
            p.verdict = Some(text.to_string());
        }
    }
}

/// The open step does not run: the plan holds it, and `why` says why. It
/// prints its heading and `skipped: <why>`; under --progress json it ends with
/// a `step-finish` whose result is `skipped`. The record keeps `why` as its
/// verdict.
pub fn skipped(why: &str) {
    end_without_command("skipped", why);
}

/// Step `id`, named `name`, ends the run on purpose (the operator step): `why`
/// says what the person does next. It prints its heading and `stopped: <why>`;
/// under --progress json it ends with a `step-finish` whose result is
/// `stopped`. It is not the run's failed step.
pub fn stopped(id: &str, name: &str, why: &str) {
    phase(id, name, "");
    end_without_command("stopped", why);
}

/// The open step did its work in this process, started no command, and it
/// holds: `what` says what it did. It prints its heading and `ok: <what>`;
/// under --progress json it ends with a `step-finish` whose result is `ok`
/// and exit 0, and the record keeps exit 0.
pub fn done(what: &str) {
    end_without_command("ok", what);
}

/// The open step ends as `result` with `why`, having started no command. An
/// `ok` step's `why` is what it did: it is printed, and kept out of the record's
/// verdict and the event's `why`, which say why a step did not run or failed.
fn end_without_command(result: &'static str, why: &str) {
    if result != "ok" {
        verdict(why);
    }
    let mut guard = lock_run();
    let Some(r) = guard.as_mut() else { return };
    if r.phase.is_none() {
        return;
    }
    show_heading(r);
    say_at(Level::Normal, &format!("  {result}: {why}"));
    if let Some(p) = r.phase.as_mut() {
        p.ended = Some((result, why.to_string()));
    }
    close_phase(r);
    r.phase = None;
}

/// The open step's heading, once: the run's log path before the first one,
/// then `Phase <id> · <name>` with its usual time, and its `step-start` event.
fn show_heading(run: &mut Run) {
    let Some(p) = run.phase.as_mut() else { return };
    if p.shown {
        return;
    }
    p.shown = true;
    let purpose = if p.purpose.is_empty() {
        String::new()
    } else {
        format!(": {}", p.purpose)
    };
    if !run.log_shown {
        run.log_shown = true;
        if let Some(l) = crate::progress::log_path() {
            say_at(Level::Normal, &format!("log {}", shown(&l)));
        }
    }
    p.usual = run
        .dir
        .parent()
        .and_then(|runs| crate::progress::usual_secs(runs, &run.verb, &p.id, &p.name));
    let usual = p
        .usual
        .map(|u| format!("   (usually {})", crate::progress::human_secs(u)))
        .unwrap_or_default();
    say_at(
        Level::Normal,
        &format!("Phase {} \u{b7} {}{purpose}{usual}", p.id, p.name),
    );
    if crate::progress::json() {
        event(
            "step-start",
            serde_json::json!({"step": p.id, "node": p.node, "name": p.name, "usual_secs": p.usual}),
        );
    }
}

/// The commands that follow belong to no phase.
pub fn no_phase() {
    if let Some(r) = lock_run().as_mut() {
        close_phase(r);
        r.phase = None;
    }
}

/// A command, built as `std::process::Command` builds one, run through this door.
#[derive(Debug)]
pub struct Cmd {
    inner: Command,
    host: Option<String>,
    stdout_set: bool,
    stderr_set: bool,
    /// The file the caller sends both streams to: then it is this command's log.
    own_log: Option<PathBuf>,
}

impl Cmd {
    pub fn new<S: AsRef<OsStr>>(program: S) -> Cmd {
        Cmd {
            inner: Command::new(program),
            host: None,
            own_log: None,
            stdout_set: false,
            stderr_set: false,
        }
    }

    pub fn arg<S: AsRef<OsStr>>(&mut self, a: S) -> &mut Cmd {
        self.inner.arg(a);
        self
    }

    pub fn args<I, S>(&mut self, a: I) -> &mut Cmd
    where
        I: IntoIterator<Item = S>,
        S: AsRef<OsStr>,
    {
        self.inner.args(a);
        self
    }

    pub fn env<K: AsRef<OsStr>, V: AsRef<OsStr>>(&mut self, k: K, v: V) -> &mut Cmd {
        self.inner.env(k, v);
        self
    }

    pub fn envs<I, K, V>(&mut self, vars: I) -> &mut Cmd
    where
        I: IntoIterator<Item = (K, V)>,
        K: AsRef<OsStr>,
        V: AsRef<OsStr>,
    {
        self.inner.envs(vars);
        self
    }

    pub fn env_remove<K: AsRef<OsStr>>(&mut self, k: K) -> &mut Cmd {
        self.inner.env_remove(k);
        self
    }

    /// Starts the child in process group `pgid` (0: a new group the child
    /// leads), so everything it starts can be signalled as one.
    #[cfg(unix)]
    pub fn process_group(&mut self, pgid: i32) -> &mut Cmd {
        use std::os::unix::process::CommandExt;
        self.inner.process_group(pgid);
        self
    }

    pub fn env_clear(&mut self) -> &mut Cmd {
        self.inner.env_clear();
        self
    }

    pub fn current_dir<P: AsRef<Path>>(&mut self, d: P) -> &mut Cmd {
        self.inner.current_dir(d);
        self
    }

    pub fn stdin<T: Into<Stdio>>(&mut self, s: T) -> &mut Cmd {
        self.inner.stdin(s);
        self
    }

    /// The caller's own stdout: it is then neither streamed nor logged by the runner.
    pub fn stdout<T: Into<Stdio>>(&mut self, s: T) -> &mut Cmd {
        self.stdout_set = true;
        self.inner.stdout(s);
        self
    }

    /// The caller's own stderr: it is then neither streamed nor logged by the runner.
    pub fn stderr<T: Into<Stdio>>(&mut self, s: T) -> &mut Cmd {
        self.stderr_set = true;
        self.inner.stderr(s);
        self
    }

    /// The caller sends stdout and stderr to the file at `path` itself (a
    /// parallel step's own log): the record and the frame name that file as the
    /// command's log, and the runner copies nothing.
    pub fn logged_at<P: AsRef<Path>>(&mut self, path: P) -> &mut Cmd {
        self.own_log = Some(path.as_ref().to_path_buf());
        self
    }

    /// Where the command acts, for the frame and the record (`alpha_hosts`, `operator@192.0.2.10`).
    pub fn host<S: Into<String>>(&mut self, h: S) -> &mut Cmd {
        self.host = Some(h.into());
        self
    }

    pub fn get_program(&self) -> &OsStr {
        self.inner.get_program()
    }

    pub fn get_args(&self) -> std::process::CommandArgs<'_> {
        self.inner.get_args()
    }

    pub fn get_envs(&self) -> std::process::CommandEnvs<'_> {
        self.inner.get_envs()
    }

    /// The argv, as strings.
    pub fn argv(&self) -> Vec<String> {
        std::iter::once(self.inner.get_program())
            .chain(self.inner.get_args())
            .map(|a| a.to_string_lossy().into_owned())
            .collect()
    }

    /// The line as a shell reads it: a `bash -c <script>` is its script; otherwise
    /// each word quoted only when it needs it.
    pub fn line(&self) -> String {
        line_of(&self.argv())
    }

    /// The line as it runs from `base`, the checkout a person pastes it in: a
    /// command with a working directory is `(cd <dir> && <line>)`, its
    /// directory relative to `base` when it is under it, and no `cd` when it is
    /// `base` itself.
    pub fn line_from(&self, base: &Path) -> String {
        match self.inner.get_current_dir() {
            Some(d) => {
                let dir = d.strip_prefix(base).unwrap_or(d).display().to_string();
                if dir.is_empty() {
                    // It runs in the checkout itself: no cd to print.
                    self.line()
                } else {
                    format!("(cd {} && {})", quote(&dir), self.line())
                }
            }
            None => self.line(),
        }
    }

    /// Run it, streaming its output, and wait.
    pub fn status(&mut self) -> std::io::Result<ExitStatus> {
        crate::trace::cmd(&self.inner);
        let Some(mut entry) = self.open(true) else {
            self.probe_without_a_run();
            return self.inner.status();
        };
        let t0 = Instant::now();
        // open() decided whether the command keeps the terminal; such an entry
        // has no log, and says why.
        let status = if keeps_terminal(&entry.command).is_some() {
            self.inner.status()
        } else {
            self.streamed(&entry)
        };
        self.close(
            &mut entry,
            t0,
            status.as_ref().ok().map(|s| s.code()),
            false,
        );
        status
    }

    /// Run it, capturing its output, and wait.
    pub fn output(&mut self) -> std::io::Result<Output> {
        crate::trace::cmd(&self.inner);
        let Some(mut entry) = self.open(false) else {
            if !self.probe_without_a_run() {
                return self.inner.output();
            }
            // The caller gets the output as it is; the log and the terminal get
            // it redacted, the terminal at verbose.
            let out = self.inner.output();
            if let Ok(o) = &out {
                let (so, se) = (
                    crate::redact::text(&String::from_utf8_lossy(&o.stdout)),
                    crate::redact::text(&String::from_utf8_lossy(&o.stderr)),
                );
                for l in so.lines().chain(se.lines()) {
                    crate::progress::log(&format!("[probe] {l}"));
                    if probes_printed() && crate::progress::shows(Level::Verbose) {
                        say(&format!("    {l}"));
                    }
                }
            }
            return out;
        };
        let t0 = Instant::now();
        // The log exists before the command starts, so a command that cannot
        // start still names a file that is there.
        let _ = entry.log.as_deref().and_then(log_file);
        let out = self.inner.output();
        // The caller gets the output as it is; the logs get it redacted.
        if let (Ok(o), Some(log)) = (&out, &entry.log) {
            if let Some(mut f) = log_file(log) {
                let _ = f
                    .write_all(crate::redact::text(&String::from_utf8_lossy(&o.stdout)).as_bytes());
                let _ = f
                    .write_all(crate::redact::text(&String::from_utf8_lossy(&o.stderr)).as_bytes());
            }
        }
        // The run's log holds a captured command's output too, under its step.
        if let Ok(o) = &out {
            let step = entry.phase.as_deref().unwrap_or("probe");
            let (so, se) = (
                crate::redact::text(&String::from_utf8_lossy(&o.stdout)),
                crate::redact::text(&String::from_utf8_lossy(&o.stderr)),
            );
            for l in so.lines().chain(se.lines()) {
                crate::progress::log(&format!("[{step}] {l}"));
            }
        }
        self.close(
            &mut entry,
            t0,
            out.as_ref().ok().map(|o| o.status.code()),
            true,
        );
        out
    }

    /// Start it in the background. Its output is streamed and logged as with
    /// [`Cmd::status`]; the record's end and exit stay empty, because the runner does
    /// not wait for it.
    pub fn spawn(&mut self) -> std::io::Result<Child> {
        crate::trace::cmd(&self.inner);
        let Some(mut entry) = self.open(false) else {
            self.probe_without_a_run();
            return self.inner.spawn();
        };
        let log = entry
            .log
            .as_deref()
            .and_then(log_file)
            .map(|f| Arc::new(Mutex::new(f)));
        if !self.stdout_set {
            self.inner.stdout(Stdio::piped());
        }
        if !self.stderr_set {
            self.inner.stderr(Stdio::piped());
        }
        let step = entry.phase.clone().unwrap_or_else(|| "probe".to_string());
        let child = self.inner.spawn();
        match child {
            Ok(mut c) => {
                // Only the streams the runner piped are its to stream; one the
                // caller set (`stdout`, `stderr`) stays on the child for the caller.
                // The run does not wait for this step, so an owed line goes into
                // the run record as it is read, while the run is open.
                let owed_to = || entry.phase.clone().map_or(OwedTo::Nowhere, OwedTo::Record);
                if !self.stdout_set {
                    if let Some(o) = c.stdout.take() {
                        copy_in_background(
                            o,
                            log.clone(),
                            step.clone(),
                            Arc::new(Mutex::new(None)),
                            owed_to(),
                        );
                    }
                }
                if !self.stderr_set {
                    if let Some(e) = c.stderr.take() {
                        copy_in_background(
                            e,
                            log,
                            step.clone(),
                            Arc::new(Mutex::new(None)),
                            owed_to(),
                        );
                    }
                }
                entry.log_note = Some(IN_BACKGROUND.into());
                // A step that writes its own log and runs beside others gets
                // its own running line, named by its node or its step id.
                if let (Some(id), Some(own)) = (entry.phase.clone(), self.own_log.as_ref()) {
                    let node = lock_run()
                        .as_ref()
                        .and_then(|r| r.phase.as_ref())
                        .and_then(|p| p.node.clone());
                    background_ticker(own.display().to_string(), id.clone(), node.unwrap_or(id));
                }
                self.record(entry);
                Ok(c)
            }
            Err(e) => {
                entry.exit = None;
                entry.log_note = Some(format!("did not start: {e}"));
                self.record(entry);
                Err(e)
            }
        }
    }

    /// A child process of a read-only verb, which starts no run
    /// (`show_probes_outside_a_run`): its command goes to the verb's log, and to
    /// stderr at debug. False for any other verb, or when no log is open.
    fn probe_without_a_run(&self) -> bool {
        if !PROBES_SHOWN.load(std::sync::atomic::Ordering::Relaxed)
            || crate::progress::run_dir().is_none()
        {
            return false;
        }
        let line = crate::redact::line(&self.line());
        crate::progress::log(&format!("[probe] $ {line}"));
        if probes_printed() && crate::progress::shows(Level::Debug) {
            say(&format!("  $ {line}"));
        }
        true
    }

    /// The entry for this command, and its frame printed; `None` outside a run.
    fn open(&self, streamed: bool) -> Option<CommandEntry> {
        let mut guard = lock_run();
        let run = guard.as_mut()?;
        run.seq += 1;
        let phase_id = run.phase.as_ref().map(|p| p.id.clone());
        let log_name = format!(
            "{:03}-{}.log",
            run.seq,
            phase_id
                .as_deref()
                .unwrap_or("probe")
                .replace(['/', ' '], "-")
        );
        let log = run.dir.join("logs").join(log_name);
        let line = self.line();
        let terminal = if streamed {
            keeps_terminal(&line)
        } else {
            None
        };
        let where_ = if terminal.is_some() {
            "no log: the command keeps the terminal".to_string()
        } else if let Some(own) = &self.own_log {
            format!("log {}", shown(own))
        } else if self.stdout_set && self.stderr_set {
            "no log: the caller's own streams".to_string()
        } else {
            format!("log {}", shown(&log))
        };
        let at = match &self.host {
            Some(h) => format!("on {h}; {where_}"),
            None => where_,
        };
        // A probe (a command outside any phase) is in the record and under -v
        // only; it prints a line of its own when it fails (`close`).
        if run.phase.is_some() {
            show_heading(run);
            say_at(Level::Debug, &format!("  $ {line}   ({at})"));
        }
        // A stream the caller set is the caller's own: the runner neither copies
        // nor logs it, and the record says so rather than naming an empty log.
        let (log, log_note) = match (self.stdout_set, self.stderr_set) {
            _ if terminal.is_some() => (None, terminal),
            _ if self.own_log.is_some() => (
                self.own_log.clone(),
                Some("the caller writes this log".to_string()),
            ),
            (true, true) => (
                None,
                Some("not captured: stdout and stderr are the caller's own".to_string()),
            ),
            (true, false) => (
                Some(log),
                Some("stdout is the caller's own; the log holds stderr".to_string()),
            ),
            (false, true) => (
                Some(log),
                Some("stderr is the caller's own; the log holds stdout".to_string()),
            ),
            (false, false) => (Some(log), None),
        };
        Some(CommandEntry {
            phase: phase_id,
            command: line,
            argv: self.argv(),
            host: self.host.clone(),
            log: log.map(|l| l.display().to_string()),
            log_note,
            started: chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true),
            ended: None,
            exit: None,
            secs: None,
        })
    }

    /// `captured`: the command's output was read by goatbuilder, not streamed.
    fn close(
        &self,
        entry: &mut CommandEntry,
        t0: Instant,
        code: Option<Option<i32>>,
        captured: bool,
    ) {
        let secs = t0.elapsed().as_secs_f64();
        entry.ended = Some(chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true));
        entry.secs = Some((secs * 10.0).round() / 10.0);
        entry.exit = code.flatten();
        let in_phase = entry.phase.is_some();
        let took = human(secs);
        let log = entry
            .log
            .as_deref()
            .map(|l| format!("; log {}", shown(Path::new(l))))
            .unwrap_or_default();
        // A probe has no frame above it, so its failure line names it.
        let what = if in_phase {
            "  FAILED".to_string()
        } else {
            format!("\u{b7} FAILED: {}", entry.command)
        };
        // A failure prints the same at every level (progress::failure_block):
        // inside a phase, the step's outcome, why, the catalog's fix and the logs.
        // At quiet the heading did not print, so the block starts with it.
        let heading = lock_run().as_ref().and_then(|r| r.phase.as_ref()).map(|p| {
            let purpose = if p.purpose.is_empty() {
                String::new()
            } else {
                format!(": {}", p.purpose)
            };
            format!("Phase {} \u{b7} {}{purpose}", p.id, p.name)
        });
        let failed = |outcome: String| {
            if in_phase {
                if let Some(h) = heading
                    .as_deref()
                    .filter(|_| !crate::progress::shows(Level::Normal))
                {
                    say_at(Level::Quiet, h);
                }
                let step_log = entry.log.as_deref().map(Path::new);
                let run_log = crate::progress::log_path();
                for l in crate::progress::failure_block(
                    &outcome,
                    step_log,
                    run_log.as_deref(),
                    captured,
                    shown,
                ) {
                    say_at(Level::Quiet, &l);
                }
                // --progress json: the same facts ride on the phase's step-finish.
                if crate::progress::json() {
                    let (why, codes, fix) = crate::progress::failure_parts(step_log, captured);
                    if let Some(r) = lock_run().as_mut() {
                        r.failure = Some(StepFailure {
                            why,
                            codes,
                            fix,
                            log: entry.log.clone(),
                        });
                    }
                }
            } else {
                say_at(Level::Quiet, &format!("{what}: {outcome}{log}"));
            }
        };
        match code {
            Some(Some(0)) if in_phase => say_at(Level::Normal, &format!("  ok in {took}")),
            Some(Some(0)) => {}
            // Exit 3 is the contract's "not converged" (C10): a phase that is
            // waiting or incomplete, not one that broke.
            Some(Some(3)) if in_phase => say_at(
                Level::Normal,
                &format!("  not converged (exit 3) in {took}{log}"),
            ),
            Some(Some(n)) => failed(format!("exit {n} in {took}")),
            Some(None) => failed(format!("killed by a signal after {took}")),
            None => {
                failed("did not start".to_string());
                entry.log_note = Some("did not start".into());
            }
        }
        self.record(entry.clone());
    }

    fn record(&self, entry: CommandEntry) {
        if let Some(r) = lock_run().as_mut() {
            r.commands.push(entry);
        }
    }

    /// `status`, with the output piped through the runner to the terminal and the log.
    fn streamed(&mut self, entry: &CommandEntry) -> std::io::Result<ExitStatus> {
        let log = entry
            .log
            .as_deref()
            .and_then(log_file)
            .map(|f| Arc::new(Mutex::new(f)));
        if !self.stdout_set {
            self.inner.stdout(Stdio::piped());
        }
        if !self.stderr_set {
            self.inner.stderr(Stdio::piped());
        }
        let step = entry.phase.clone().unwrap_or_else(|| "probe".to_string());
        let task: Task = Arc::new(Mutex::new(None));
        let owed: Owed = Arc::new(Mutex::new(Vec::new()));
        let mut child = self.inner.spawn()?;
        let mut threads = Vec::new();
        if let Some(o) = child.stdout.take() {
            threads.push(copy_in_background(
                o,
                log.clone(),
                step.clone(),
                task.clone(),
                OwedTo::Collect(owed.clone()),
            ));
        }
        if let Some(e) = child.stderr.take() {
            threads.push(copy_in_background(
                e,
                log,
                step.clone(),
                task.clone(),
                OwedTo::Collect(owed.clone()),
            ));
        }
        // A step in a phase gets a running line while it runs
        // (goatbuilder-output-levels.md); a probe does not.
        let ticker = entry
            .phase
            .as_ref()
            .map(|id| Ticker::start(id.clone(), usual_now(), TaskFrom::Stream(task), None));
        let status = child.wait();
        if let Some(t) = ticker {
            t.stop();
        }
        for t in threads {
            let _ = t.join();
        }
        // A line printed twice (a play that runs the same check twice) is kept once.
        let lines = std::mem::take(&mut *owed.lock().unwrap_or_else(|e| e.into_inner()));
        if let Some(phase) = entry.phase.as_ref() {
            for line in lines {
                record_owed(phase, line);
            }
        }
        status
    }
}

/// `GOATBUILDER_CHILD_TTY=1`. A unit test sets its answer on its own thread
/// (`CHILD_TTY_IN_TEST`) rather than in the process environment, which every
/// test shares.
fn child_tty() -> bool {
    #[cfg(test)]
    if let Some(v) = CHILD_TTY_IN_TEST.with(|c| c.get()) {
        return v;
    }
    std::env::var_os("GOATBUILDER_CHILD_TTY").is_some_and(|v| v == "1")
}

#[cfg(test)]
thread_local! {
    static CHILD_TTY_IN_TEST: std::cell::Cell<Option<bool>> = const { std::cell::Cell::new(None) };
}

/// Why a streamed command whose line is `line` keeps the terminal, when it does:
/// a program on the interactive list, or `GOATBUILDER_CHILD_TTY=1`.
fn keeps_terminal(line: &str) -> Option<String> {
    if let Some(why) = interactive(line) {
        return Some(format!("not captured (interactive): {why}"));
    }
    if child_tty() {
        return Some(
            "GOATBUILDER_CHILD_TTY=1: the command had the terminal; nothing was captured".into(),
        );
    }
    None
}

/// The programs that keep the terminal (tests/legibility-interactive.txt): one
/// `<program> <why>` per line.
const INTERACTIVE: &str = include_str!("../tests/legibility-interactive.txt");

/// Why the command whose line is `line` keeps the terminal, when it names a
/// program on the interactive list.
pub fn interactive(line: &str) -> Option<String> {
    interactive_in(INTERACTIVE, line)
}

fn interactive_in(list: &str, line: &str) -> Option<String> {
    let words: Vec<&str> = line
        .split(|c: char| c.is_whitespace() || ";&|()'\"`".contains(c))
        .filter(|w| !w.is_empty())
        .map(|w| w.rsplit('/').next().unwrap_or(w))
        .collect();
    list.lines()
        .map(|l| l.split('#').next().unwrap_or("").trim())
        .filter(|l| !l.is_empty())
        .find_map(|l| {
            let (name, why) = l.split_once(char::is_whitespace).unwrap_or((l, ""));
            words.contains(&name).then(|| why.trim().to_string())
        })
}

/// Copy a child's stream to the per-command log and the run's log as it
/// arrives, and to stderr at verbose and debug (goatbuilder-output-levels.md):
/// at normal and quiet the tools' output is in the logs only. In the run's log
/// each line carries its step (`[5] ...`), so concurrent steps stay readable.
fn copy_in_background<R: Read + Send + 'static>(
    mut from: R,
    log: Option<Arc<Mutex<std::fs::File>>>,
    step: String,
    task: Task,
    owed: OwedTo,
) -> std::thread::JoinHandle<()> {
    let to_terminal = crate::progress::shows(Level::Verbose);
    #[cfg(test)]
    let test_owner = owner::token();
    std::thread::spawn(move || {
        #[cfg(test)]
        owner::adopt(test_owner);
        // Whole lines, each redacted before it is shown or kept: no credential
        // value reaches the terminal or a log at any level (crate::redact).
        let mut redactor = crate::redact::Redactor::new();
        let mut emit = |raw: &[u8], newline: bool| {
            let text = redactor.line(&String::from_utf8_lossy(raw));
            // The running line's task, read from the redacted line.
            if let Some(t) = crate::progress::task_marker(&text) {
                if let Ok(mut g) = task.lock() {
                    *g = Some(t);
                }
            }
            if let Some(line) = crate::progress::owed_marker(&text) {
                match &owed {
                    OwedTo::Collect(o) => {
                        if let Ok(mut g) = o.lock() {
                            g.push(line);
                        }
                    }
                    OwedTo::Record(phase) => record_owed(phase, line),
                    OwedTo::Nowhere => {}
                }
            }
            // A warning is shown at the normal level as it is read; at verbose
            // the step's own line already shows it.
            if let Some(w) = crate::progress::warning_marker(&text) {
                if !to_terminal && crate::progress::shows(Level::Normal) {
                    say(&format!("  warning: {w}"));
                }
            }
            let nl = if newline { "\n" } else { "" };
            if to_terminal {
                let mut e = std::io::stderr();
                let _ = write!(e, "{text}{nl}");
                let _ = e.flush();
            }
            if let Some(l) = &log {
                if let Ok(mut f) = l.lock() {
                    let _ = write!(f, "{text}{nl}");
                }
            }
            crate::progress::log(&format!("[{step}] {text}"));
        };
        let mut buf = [0u8; 8192];
        let mut line: Vec<u8> = Vec::new();
        loop {
            let n = match from.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => n,
            };
            for b in &buf[..n] {
                if *b == b'\n' {
                    emit(&line, true);
                    line.clear();
                } else {
                    line.push(*b);
                }
            }
        }
        if !line.is_empty() {
            emit(&line, false);
        }
    })
}

/// The current task a step's output last named (progress::task_marker).
type Task = Arc<Mutex<Option<String>>>;

/// The `goatbuilder-owed:` lines a step's output printed (progress::owed_marker).
type Owed = Arc<Mutex<Vec<String>>>;

/// Where a streamed step's owed lines go: collected for the runner to record
/// when the step ends, or, for a step started in the background whose end the
/// run does not wait for, into the run record as each line is read.
enum OwedTo {
    Collect(Owed),
    Record(String),
    Nowhere,
}

/// An owed line into the open run's record under `phase`, once.
fn record_owed(phase: &str, line: String) {
    if let Some(r) = lock_run().as_mut() {
        let e = OwedEntry {
            phase: phase.to_string(),
            line,
        };
        if !r.owed.contains(&e) {
            r.owed.push(e);
        }
    }
}

/// The open phase's usual time, for its running line.
fn usual_now() -> Option<u64> {
    lock_run()
        .as_ref()
        .and_then(|r| r.phase.as_ref())
        .and_then(|p| p.usual)
}

/// Whether the running line is redrawn in place: at normal, on a terminal (not
/// in a test's sink). Otherwise a new line prints every `running_every` seconds.
fn redraws() -> bool {
    use std::io::IsTerminal;
    crate::progress::level() == Level::Normal
        && !crate::progress::json()
        && SINK.lock().unwrap_or_else(|e| e.into_inner()).is_none()
        && std::io::stderr().is_terminal()
}

/// Where a running line reads its step's current task: the stream the runner
/// copies (a step in the foreground), or the step's own log file (a step
/// started in the background, whose output the runner does not read).
enum TaskFrom {
    Stream(Task),
    Log(PathBuf),
}

impl TaskFrom {
    fn current(&self) -> Option<String> {
        match self {
            TaskFrom::Stream(t) => t.lock().ok().and_then(|g| g.clone()),
            TaskFrom::Log(p) => last_task(p),
        }
    }
}

/// The last task a log names with a trusted marker (progress::task_marker),
/// read from its last 64 KiB.
fn last_task(p: &Path) -> Option<String> {
    use std::io::{Read, Seek, SeekFrom};
    let mut f = std::fs::File::open(p).ok()?;
    let len = f.metadata().ok()?.len();
    f.seek(SeekFrom::Start(len.saturating_sub(64 * 1024)))
        .ok()?;
    let mut b = Vec::new();
    f.read_to_end(&mut b).ok()?;
    String::from_utf8_lossy(&b)
        .lines()
        .rev()
        .find_map(crate::progress::task_marker)
}

/// The running lines drawn on a terminal at normal: one block, one line per
/// running step in the order the steps started (goatbuilder-output-levels.md,
/// "The running line"). Each running step holds a slot; a line printed by the
/// frame erases the block, prints, and draws the block again under it.
struct Block {
    /// (slot id, its line once it has one), in the order the steps started.
    slots: Vec<(u64, Option<String>)>,
    /// How many lines the block now on the terminal holds.
    drawn: usize,
    next: u64,
}

static BLOCK: Mutex<Block> = Mutex::new(Block {
    slots: Vec::new(),
    drawn: 0,
    next: 1,
});

/// What erases a block of `n` lines drawn with the cursor at the end of its
/// last line, leaving the cursor at the start of its first.
fn erase_block(n: usize) -> String {
    if n == 0 {
        return String::new();
    }
    let mut s = "\r\x1b[2K".to_string();
    for _ in 1..n {
        s.push_str("\x1b[1A\x1b[2K");
    }
    s
}

impl Block {
    fn lines(&self) -> Vec<&str> {
        self.slots
            .iter()
            .filter_map(|(_, l)| l.as_deref())
            .collect()
    }

    /// Erase the block on the terminal and draw it again from the slots.
    fn redraw(&mut self) -> String {
        let lines = self.lines();
        let out = format!("{}{}", erase_block(self.drawn), lines.join("\n"));
        self.drawn = lines.len();
        out
    }
}

fn block_join() -> u64 {
    let mut b = BLOCK.lock().unwrap_or_else(|e| e.into_inner());
    let id = b.next;
    b.next += 1;
    b.slots.push((id, None));
    id
}

/// Set slot `id`'s line, and redraw the block when it changed.
fn block_set(id: u64, line: String) {
    let mut b = BLOCK.lock().unwrap_or_else(|e| e.into_inner());
    let Some(slot) = b.slots.iter_mut().find(|(i, _)| *i == id) else {
        return;
    };
    if slot.1.as_deref() == Some(line.as_str()) {
        return;
    }
    slot.1 = Some(line);
    let out = b.redraw();
    let mut e = std::io::stderr();
    let _ = write!(e, "{out}");
    let _ = e.flush();
}

/// Slot `id`'s step ended: its line goes, and the rest of the block is redrawn.
fn block_leave(id: u64) {
    let mut b = BLOCK.lock().unwrap_or_else(|e| e.into_inner());
    let Some(i) = b.slots.iter().position(|(s, _)| *s == id) else {
        return;
    };
    let had = b.slots.remove(i).1.is_some();
    if had || b.drawn > 0 {
        let out = b.redraw();
        let mut e = std::io::stderr();
        let _ = write!(e, "{out}");
        let _ = e.flush();
    }
}

/// A frame line on the terminal while a block is drawn: the block is erased,
/// the line printed, and the block drawn again under it.
fn around_block(line: &str) -> String {
    let mut b = BLOCK.lock().unwrap_or_else(|e| e.into_inner());
    if b.drawn == 0 {
        return format!("{line}\n");
    }
    let erase = erase_block(b.drawn);
    b.drawn = 0;
    let again = b.redraw();
    format!("{erase}{line}\n{again}")
}

/// The running line of one step (goatbuilder-output-levels.md, "The running
/// line"): nothing for its first `running_after` seconds; then, on a terminal at
/// normal, its line in the block, redrawn each second and gone when the step
/// ends, and anywhere else a new line every `running_every` seconds. Never at
/// quiet. A step that runs beside others (`label`) names itself in its line.
struct Ticker {
    done: Arc<std::sync::atomic::AtomicBool>,
    thread: std::thread::JoinHandle<()>,
}

impl Ticker {
    fn start(step: String, usual: Option<u64>, task: TaskFrom, label: Option<String>) -> Ticker {
        let done = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let stop = done.clone();
        let level = crate::progress::level();
        let redraw = redraws();
        let json = crate::progress::json();
        #[cfg(test)]
        let (test_level, test_owner) = (level, owner::token());
        let thread = std::thread::spawn(move || {
            #[cfg(test)]
            {
                owner::adopt(test_owner);
                crate::progress::set_level_in_test(Some(test_level));
                crate::progress::set_json_in_test(Some(json));
            }
            let t0 = Instant::now();
            let (after, every) = (
                crate::progress::running_after(),
                crate::progress::running_every(),
            );
            let mut last_print: Option<u64> = None;
            let slot = redraw.then(block_join);
            while !stop.load(std::sync::atomic::Ordering::Relaxed) {
                std::thread::sleep(std::time::Duration::from_millis(100));
                let el = t0.elapsed().as_secs();
                if el < after || (level == Level::Quiet && !json) {
                    continue;
                }
                let current = task.current();
                let shown = match (&label, &current) {
                    (Some(l), Some(t)) => Some(format!("{l} \u{b7} {t}")),
                    (Some(l), None) => Some(l.clone()),
                    (None, t) => t.clone(),
                };
                let line = crate::progress::running_line(el, usual, shown.as_deref());
                if let Some(id) = slot {
                    if last_print != Some(el) {
                        block_set(id, line);
                        last_print = Some(el);
                    }
                } else if last_print.is_none_or(|p| el >= p + every) {
                    if json {
                        let mut f =
                            serde_json::json!({"step": step, "elapsed_secs": el, "task": current});
                        if let Some(l) = &label {
                            f["node"] = serde_json::json!(l);
                        }
                        event("step-running", f);
                    } else {
                        say_at(Level::Normal, &line);
                    }
                    last_print = Some(el);
                }
            }
            if let Some(id) = slot {
                block_leave(id);
            }
        });
        Ticker { done, thread }
    }

    fn stop(self) {
        self.done.store(true, std::sync::atomic::Ordering::Relaxed);
        let _ = self.thread.join();
    }
}

/// The running lines of the steps started in the background (the observability
/// legs, the image pull, phase 12's waves, the relay renewal proof), by the log
/// each step writes: each stops when the verb waits for its step
/// (`background_done`) or when the run ends.
static BACKGROUND: Mutex<Vec<(String, Ticker)>> = Mutex::new(Vec::new());

fn background_ticker(log: String, step: String, label: String) {
    let t = Ticker::start(step, None, TaskFrom::Log(PathBuf::from(&log)), Some(label));
    BACKGROUND
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .push((log, t));
}

fn background_stop(log: Option<&str>) {
    let mut stopped = Vec::new();
    {
        let mut g = BACKGROUND.lock().unwrap_or_else(|e| e.into_inner());
        let mut i = 0;
        while i < g.len() {
            if log.is_none_or(|l| g[i].0 == l) {
                stopped.push(g.remove(i).1);
            } else {
                i += 1;
            }
        }
    }
    for t in stopped {
        t.stop();
    }
}

/// The log file, made with its directory; readable by its owner only, since a
/// tool's output can carry anything.
fn log_file(path: &str) -> Option<std::fs::File> {
    let p = Path::new(path);
    std::fs::create_dir_all(p.parent()?).ok()?;
    let mut o = std::fs::OpenOptions::new();
    o.create(true).append(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600);
    }
    o.open(p).ok()
}

/// A path as a person reads it: `~` for the home directory.
fn shown(p: &Path) -> String {
    let s = p.display().to_string();
    match std::env::var("HOME") {
        Ok(h) if !h.is_empty() && s.starts_with(&h) => format!("~{}", &s[h.len()..]),
        _ => s,
    }
}

fn human(secs: f64) -> String {
    if secs < 10.0 {
        format!("{secs:.1}s")
    } else if secs < 120.0 {
        format!("{}s", secs.round() as u64)
    } else {
        let s = secs.round() as u64;
        format!("{}m{:02}s", s / 60, s % 60)
    }
}

/// The line of an argv as a shell reads it.
pub fn line_of(argv: &[String]) -> String {
    let prog = argv.first().map(|p| {
        Path::new(p)
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| p.clone())
    });
    if matches!(prog.as_deref(), Some("bash" | "sh")) {
        if let Some(i) = argv.iter().position(|a| a == "-c") {
            if let Some(script) = argv.get(i + 1) {
                return script.clone();
            }
        }
    }
    argv.iter().map(|a| quote(a)).collect::<Vec<_>>().join(" ")
}

fn quote(s: &str) -> String {
    let plain = !s.is_empty()
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || "-_./=:,@%+^".contains(c));
    if plain {
        s.to_string()
    } else {
        format!("'{}'", s.replace('\'', "'\\''"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The run state and the frame sink are process-wide; these tests take turns.
    static SERIAL: Mutex<()> = Mutex::new(());

    fn capture() -> (std::sync::MutexGuard<'static, ()>, tempfile::NamedTempFile) {
        let g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let f = tempfile::NamedTempFile::new().unwrap();
        *SINK.lock().unwrap() = Some(f.path().to_path_buf());
        SINK_OWNER.store(owner::token(), std::sync::atomic::Ordering::Relaxed);
        // The frame tests read every line the runner can print: debug.
        crate::progress::set_level_in_test(Some(Level::Debug));
        // A test that panicked mid-run leaves its run open; it is not this one's.
        let _ = end();
        (g, f)
    }

    fn frame() -> String {
        let p = SINK.lock().unwrap().take();
        p.map(|p| std::fs::read_to_string(p).unwrap_or_default())
            .unwrap_or_default()
    }

    #[test]
    fn outside_a_run_it_is_a_plain_command() {
        let (_g, _sink) = capture();
        let o = Cmd::new("sh").args(["-c", "echo hi"]).output().unwrap();
        assert_eq!(String::from_utf8_lossy(&o.stdout), "hi\n");
        assert_eq!(frame(), "", "no run: no frame");
        assert!(commands().is_empty());
    }

    #[test]
    fn a_phase_prints_its_frame_logs_its_output_and_records_it() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        let dir = begin(t.path(), "standup", vec![], None);
        phase("5", "mgmt-stack", "site-bootstrap up to the account seed");
        let st = Cmd::new("sh")
            .args(["-c", "echo from-the-child; echo to-stderr >&2"])
            .host("alpha_hosts")
            .status()
            .unwrap();
        assert!(st.success());
        let f = frame();
        let lines: Vec<&str> = f.lines().collect();
        assert_eq!(
            lines[0],
            "Phase 5 \u{b7} mgmt-stack: site-bootstrap up to the account seed"
        );
        assert!(
            lines[1]
                .starts_with("  $ echo from-the-child; echo to-stderr >&2   (on alpha_hosts; log "),
            "{f}"
        );
        assert!(lines[2].starts_with("  ok in "), "{f}");
        assert_eq!(lines.len(), 3, "three lines for a phase that succeeds: {f}");
        let cmds = end().unwrap().commands;
        assert_eq!(cmds.len(), 1);
        let c = &cmds[0];
        assert_eq!(c.phase.as_deref(), Some("5"));
        assert_eq!(c.command, "echo from-the-child; echo to-stderr >&2");
        assert_eq!(c.argv[0], "sh");
        assert_eq!(c.exit, Some(0));
        let log = std::fs::read_to_string(c.log.as_ref().unwrap()).unwrap();
        assert!(
            log.contains("from-the-child") && log.contains("to-stderr"),
            "{log}"
        );
        assert!(Path::new(c.log.as_ref().unwrap()).starts_with(dir.join("logs")));
    }

    /// A step that prints a goatbuilder-owed line (the forward-origins check
    /// naming a peer it could not read, through an Ansible debug task) leaves
    /// it in the run record under its phase, once however often it printed.
    #[test]
    fn a_steps_owed_line_is_kept_in_the_run_record_once() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("6", "spock", "pass 3");
        let line = r#"    "msg": "goatbuilder-owed: spock-forward-origins site-c not read, it did not answer over SSH.""#;
        let script = format!("echo 'ok: [site-a] => (item=site-c) => {{'; printf '%s\\n' '{line}' '{line}'; echo '}}'");
        assert!(Cmd::new("sh")
            .args(["-c", &script])
            .status()
            .unwrap()
            .success());
        let run = end().unwrap();
        assert_eq!(
            run.owed,
            vec![OwedEntry {
                phase: "6".into(),
                line: "spock-forward-origins site-c not read, it did not answer over SSH.".into()
            }]
        );
    }

    /// A step started in the background (`spawn`) prints a goatbuilder-owed
    /// line: the run record keeps it under the step's phase, as it does for a
    /// step the run waits for.
    #[test]
    fn a_background_steps_owed_line_is_kept_in_the_run_record() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("6", "spock", "pass 3");
        let mut child = Cmd::new("sh")
            .args([
                "-c",
                "echo 'goatbuilder-owed: spock-forward-origins site-c not read'",
            ])
            .spawn()
            .unwrap();
        child.wait().unwrap();
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
        while lock_run().as_ref().is_some_and(|r| r.owed.is_empty())
            && std::time::Instant::now() < deadline
        {
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        let run = end().unwrap();
        assert_eq!(
            run.owed,
            vec![OwedEntry {
                phase: "6".into(),
                line: "spock-forward-origins site-c not read".into()
            }]
        );
    }

    /// A step's goatbuilder-warning line is shown at the normal level, where a
    /// step's own output is not, and the step goes on.
    #[test]
    fn a_steps_warning_line_is_shown_at_the_normal_level() {
        let (_g, sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("1", "gate", "");
        let line = r#"    "msg": "goatbuilder-warning: spock peer site-c did not answer over SSH (timed out).""#;
        assert!(Cmd::new("sh")
            .args(["-c", &format!("printf '%s\\n' '{line}'; echo other-output")])
            .status()
            .unwrap()
            .success());
        end();
        crate::progress::set_level_in_test(None);
        let shown = std::fs::read_to_string(sink.path()).unwrap_or_default();
        assert!(
            shown.contains("warning: spock peer site-c did not answer over SSH (timed out)."),
            "{shown}"
        );
        assert!(!shown.contains("other-output"), "{shown}");
    }

    #[test]
    fn the_frame_is_printed_before_the_child_starts() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "deploy", vec![], None);
        phase("1", "gate", "");
        // The child reads the frame the runner has written so far: it must already be there.
        let marker = t.path().join("seen");
        let st = Cmd::new("sh")
            .arg("-c")
            .arg(format!("touch '{}'", marker.display()))
            .status()
            .unwrap();
        assert!(st.success());
        let f = frame();
        assert!(f.starts_with("Phase 1 \u{b7} gate\n  $ touch "), "{f}");
        end();
    }

    #[test]
    fn a_failure_names_its_exit_and_log_and_a_probe_prints_only_when_it_fails() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "deploy", vec![], None);
        Cmd::new("sh").args(["-c", "true"]).output().unwrap();
        phase("3", "playbook", "the play");
        let st = Cmd::new("sh").args(["-c", "exit 4"]).status().unwrap();
        assert_eq!(st.code(), Some(4));
        no_phase();
        Cmd::new("sh").args(["-c", "exit 2"]).output().unwrap();
        let f = frame();
        let lines: Vec<&str> = f.lines().collect();
        // The probe that passed prints nothing; the phase prints its frame and
        // its failure; the probe that failed prints one line naming itself.
        assert_eq!(lines[0], "Phase 3 \u{b7} playbook: the play", "{f}");
        assert!(lines[1].starts_with("  $ exit 4   (log "), "{f}");
        // A phase's failure is the failure block (progress::failure_block): its
        // outcome, then its log; the output said nothing, so there is no why.
        assert!(lines[2].starts_with("  FAILED: exit 4 in "), "{f}");
        assert!(
            lines[3].starts_with("  log ") && lines[3].contains("-3.log"),
            "{f}"
        );
        assert!(
            lines[4].starts_with("\u{b7} FAILED: exit 2: exit 2 in ")
                && lines[4].contains("; log "),
            "{f}"
        );
        assert_eq!(lines.len(), 5, "{f}");
        let fin = end().unwrap();
        let cmds = fin.commands;
        assert_eq!(cmds[0].phase, None);
        assert_eq!(fin.phases.len(), 1);
        assert_eq!(fin.phases[0].id, "3");
        assert_eq!(
            fin.phases[0].exit,
            Some(4),
            "a phase carries its failing command's exit"
        );
        assert_eq!(fin.phases[0].commands, 1);
        assert_eq!(cmds[1].exit, Some(4));
        assert_eq!(
            cmds.len(),
            3,
            "a probe is in the record whether it printed or not"
        );
    }

    #[test]
    fn a_stream_the_caller_owns_is_not_named_as_a_log() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "release", vec![], None);
        phase("1", "tag", "");
        Cmd::new("sh")
            .args(["-c", "true"])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .unwrap();
        Cmd::new("sh")
            .args(["-c", "echo e >&2"])
            .stdout(Stdio::null())
            .status()
            .unwrap();
        let f = frame();
        assert!(f.contains("(no log: the caller's own streams)"), "{f}");
        let cmds = end().unwrap().commands;
        assert_eq!(
            cmds[0].log, None,
            "both streams the caller's own: no log is named"
        );
        assert_eq!(
            cmds[0].log_note.as_deref(),
            Some("not captured: stdout and stderr are the caller's own")
        );
        let log = cmds[1].log.as_deref().expect("stderr is still logged");
        assert_eq!(std::fs::read_to_string(log).unwrap(), "e\n");
        assert_eq!(
            cmds[1].log_note.as_deref(),
            Some("stdout is the caller's own; the log holds stderr")
        );
    }

    #[test]
    fn a_command_that_keeps_the_terminal_names_no_log_in_its_frame() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("2", "baseline", "");
        // GOATBUILDER_CHILD_TTY=1, on this test's thread only.
        CHILD_TTY_IN_TEST.with(|c| c.set(Some(true)));
        let st = Cmd::new("sh").args(["-c", "true"]).status();
        CHILD_TTY_IN_TEST.with(|c| c.set(None));
        assert!(st.unwrap().success());
        let f = frame();
        assert!(
            !f.contains("log /"),
            "a log is named that is never written: {f}"
        );
        assert!(
            f.contains("(no log: the command keeps the terminal)"),
            "{f}"
        );
        let cmds = end().unwrap().commands;
        assert_eq!(cmds[0].log, None);
    }

    #[test]
    fn a_captured_command_that_cannot_start_names_a_log_that_exists() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "deploy", vec![], None);
        assert!(Cmd::new("/nonexistent/program").output().is_err());
        let cmds = end().unwrap().commands;
        let log = cmds[0].log.as_deref().expect("a log is named");
        assert!(
            Path::new(log).is_file(),
            "the named log {log} does not exist"
        );
    }

    #[test]
    fn a_phase_that_exits_3_reads_not_converged() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "federate", vec![], None);
        phase("14", "acceptance", "");
        Cmd::new("sh").args(["-c", "exit 3"]).status().unwrap();
        let f = frame();
        assert!(
            f.lines()
                .nth(2)
                .is_some_and(|l| l.starts_with("  not converged (exit 3) in ")),
            "{f}"
        );
        assert_eq!(end().unwrap().phases[0].exit, Some(3));
    }

    /// The default level (goatbuilder-output-levels.md): a step that passes is
    /// two lines, its heading and its time; the command is debug's.
    #[test]
    fn at_normal_a_step_is_its_heading_and_its_time() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("5", "mgmt-stack", "site-bootstrap up to the account seed");
        Cmd::new("sh")
            .args(["-c", "echo from-the-child"])
            .status()
            .unwrap();
        let f = frame();
        let lines: Vec<&str> = f.lines().collect();
        assert_eq!(
            lines[0], "Phase 5 \u{b7} mgmt-stack: site-bootstrap up to the account seed",
            "{f}"
        );
        assert!(lines[1].starts_with("  ok in "), "{f}");
        assert_eq!(lines.len(), 2, "{f}");
        let c = &end().unwrap().commands[0];
        let log = std::fs::read_to_string(c.log.as_ref().unwrap()).unwrap();
        assert!(
            log.contains("from-the-child"),
            "the step's log keeps what the screen does not: {log}"
        );
    }

    /// A run whose verb shows progress keeps its record beside its log: one
    /// directory, whose output.log holds the frame and the child's output under
    /// its step, at every level.
    #[test]
    fn the_record_goes_beside_the_runs_log_and_the_log_holds_everything() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Quiet));
        let t = tempfile::tempdir().unwrap();
        let logdir = crate::progress::start(&t.path().join("runs"), "standup");
        let dir = begin(t.path(), "standup", vec![], None);
        phase("5", "mgmt-stack", "");
        Cmd::new("sh")
            .args(["-c", "echo from-the-child"])
            .status()
            .unwrap();
        end();
        crate::progress::reset();
        assert_eq!(dir, logdir);
        let log = std::fs::read_to_string(dir.join("output.log")).unwrap();
        assert!(log.contains("Phase 5 \u{b7} mgmt-stack"), "{log}");
        assert!(log.contains("[5] from-the-child"), "{log}");
        assert!(log.contains("  ok in "), "{log}");
        assert_eq!(frame(), "", "quiet shows nothing of a step that passed");
    }

    /// A long step prints a running line (here after 1 s, every 1 s, since the
    /// sink is not a terminal): its elapsed time and the task its output last
    /// named with a trusted marker, never another line. Its usual time comes
    /// from the run records beside this run.
    #[test]
    fn a_long_step_prints_a_running_line_with_its_usual_time_and_task() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        crate::progress::set_running_secs(1, 1);
        let t = tempfile::tempdir().unwrap();
        let past = t.path().join("runs/20261101T000000Z-standup-1");
        std::fs::create_dir_all(&past).unwrap();
        std::fs::write(
            past.join("run.json"),
            r#"{"verb":"standup","phases":[{"id":"2","name":"baseline","started":"2026-11-01T00:00:00Z","ended":"2026-11-01T00:07:50Z","exit":0}]}"#,
        )
        .unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("2", "baseline", "");
        Cmd::new("sh")
            .args([
                "-c",
                "echo 'TASK [goat-baseline : install]'; echo 'secret-value-1234'; sleep 2.6",
            ])
            .status()
            .unwrap();
        end();
        crate::progress::set_running_secs(30, 30);
        let f = frame();
        let lines: Vec<&str> = f.lines().collect();
        assert_eq!(lines[0], "Phase 2 \u{b7} baseline   (usually 7m50s)", "{f}");
        let running: Vec<&&str> = lines
            .iter()
            .filter(|l| l.starts_with("  running "))
            .collect();
        assert!(!running.is_empty(), "{f}");
        assert!(
            running[0].ends_with("of usually 7m50s \u{b7} TASK [goat-baseline : install]"),
            "{f}"
        );
        assert!(!f.contains("secret-value-1234"), "{f}");
        assert!(lines.last().unwrap().starts_with("  ok in "), "{f}");
    }

    /// Steps that run at the same time each print their own running line (here
    /// after 1 s, every 1 s, since the sink is not a terminal), named by their
    /// node or step id, with the task each one's own log last named; a step's
    /// lines stop when the verb waits for it.
    #[test]
    fn steps_that_run_at_the_same_time_each_print_their_own_running_line() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        crate::progress::set_running_secs(1, 1);
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        let spawn = |log: &Path, script: &str| {
            let f = std::fs::File::create(log).unwrap();
            Cmd::new("sh")
                .args(["-c", script])
                .stdout(Stdio::from(f.try_clone().unwrap()))
                .stderr(Stdio::from(f))
                .logged_at(log)
                .spawn()
                .unwrap()
        };
        let (leg, wave) = (
            t.path().join("obs-host.log"),
            t.path().join("12-netbird.log"),
        );
        phase("observability-leg-host", "observability host", "");
        let mut a = spawn(
            &leg,
            "echo 'TASK [goat-baseline : luks]'; echo 'secret-value-1234'; sleep 2.6",
        );
        phase_node("12", "netbird", "", "netbird-accounts");
        let mut b = spawn(&wave, "echo 'PLAY [netbird accounts]'; sleep 2.6");
        let sa = a.wait().unwrap();
        background_done(&leg.display().to_string(), sa.code());
        let sb = b.wait().unwrap();
        background_done(&wave.display().to_string(), sb.code());
        end();
        crate::progress::set_running_secs(30, 30);
        let f = frame();
        let running: Vec<&str> = f.lines().filter(|l| l.starts_with("  running ")).collect();
        assert!(
            running
                .iter()
                .any(|l| l
                    .ends_with("\u{b7} observability-leg-host \u{b7} TASK [goat-baseline : luks]")),
            "{f}"
        );
        assert!(
            running
                .iter()
                .any(|l| l.ends_with("\u{b7} netbird-accounts \u{b7} PLAY [netbird accounts]")),
            "{f}"
        );
        assert!(!f.contains("secret-value-1234"), "{f}");
        assert!(
            BACKGROUND.lock().unwrap().is_empty(),
            "every step's running line stopped when the verb waited for it"
        );
    }

    /// On a terminal the running lines are one block in the order the steps
    /// started; a frame line erases the block, prints, and draws it again
    /// under itself; a step that ends leaves the block.
    #[test]
    fn the_running_lines_on_a_terminal_are_one_block_that_frame_lines_print_above() {
        let _g = SERIAL.lock().unwrap_or_else(|e| e.into_inner());
        let mut b = Block {
            slots: vec![
                (1, Some("  running 31s \u{b7} a".into())),
                (2, None),
                (3, Some("  running 40s \u{b7} c".into())),
            ],
            drawn: 0,
            next: 4,
        };
        assert_eq!(b.redraw(), "  running 31s \u{b7} a\n  running 40s \u{b7} c");
        assert_eq!(b.drawn, 2);
        b.slots.remove(0);
        assert_eq!(b.redraw(), "\r\x1b[2K\x1b[1A\x1b[2K  running 40s \u{b7} c");
        assert_eq!(erase_block(0), "");
        assert_eq!(erase_block(1), "\r\x1b[2K");
        let mut g = BLOCK.lock().unwrap();
        let saved = std::mem::replace(
            &mut *g,
            Block {
                slots: vec![(9, Some("  running 31s \u{b7} a".into()))],
                drawn: 1,
                next: 10,
            },
        );
        drop(g);
        assert_eq!(
            around_block("Phase 3 \u{b7} mesh"),
            "\r\x1b[2KPhase 3 \u{b7} mesh\n  running 31s \u{b7} a"
        );
        *BLOCK.lock().unwrap() = saved;
    }

    /// --progress json: stderr is one event per line, each carrying the schema;
    /// a phase starts and finishes, a long one reports while it runs, a failed
    /// one carries why, its codes and the fix, and no tool output is on stderr.
    #[test]
    fn progress_json_is_one_event_per_line_and_no_tool_output() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        crate::progress::set_json_in_test(Some(true));
        crate::progress::set_running_secs(1, 1);
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("4", "certs", "");
        Cmd::new("sh")
            .args([
                "-c",
                "echo 'TASK [ca : mint]'; echo tool-output-here; sleep 1.6",
            ])
            .status()
            .unwrap();
        phase("5", "mgmt-stack", "");
        Cmd::new("sh")
            .args([
                "-c",
                "echo 'fatal: [h]: FAILED! => {\"msg\": \"Missing sudo password\"}'; exit 2",
            ])
            .status()
            .unwrap();
        end();
        crate::progress::set_running_secs(30, 30);
        crate::progress::set_json_in_test(None);
        let f = frame();
        assert!(!f.contains("tool-output-here"), "{f}");
        let events: Vec<serde_json::Value> = f
            .lines()
            .map(|l| serde_json::from_str(l).unwrap_or_else(|e| panic!("{e}: {l}")))
            .collect();
        assert!(
            events
                .iter()
                .all(|e| e["schema"] == "goatbuilder.progress/v1" && e["at"].is_string()),
            "{f}"
        );
        let names: Vec<&str> = events
            .iter()
            .map(|e| e["event"].as_str().unwrap())
            .collect();
        assert_eq!(names.first(), Some(&"step-start"), "{f}");
        assert!(names.contains(&"step-running"), "{f}");
        let running = events
            .iter()
            .find(|e| e["event"] == "step-running")
            .unwrap();
        assert_eq!(running["task"], "TASK [ca : mint]", "{f}");
        let finishes: Vec<&serde_json::Value> = events
            .iter()
            .filter(|e| e["event"] == "step-finish")
            .collect();
        assert_eq!(finishes.len(), 2, "{f}");
        assert_eq!(finishes[0]["step"], "4");
        assert_eq!(finishes[0]["result"], "ok");
        assert_eq!(finishes[1]["result"], "failed");
        assert_eq!(finishes[1]["exit"], 2);
        assert!(
            finishes[1]["codes"]
                .as_array()
                .unwrap()
                .iter()
                .any(|c| c == "X-ANSIBLE-002"),
            "{f}"
        );
        assert!(
            finishes[1]["why"][0]
                .as_str()
                .unwrap()
                .contains("Missing sudo password"),
            "{f}"
        );
        assert!(finishes[1]["fix"].is_string(), "{f}");
        assert_eq!(failed_step().as_deref(), Some("5"));
    }

    /// A run belongs to the thread that began it. Another test's thread that
    /// opens a phase, runs a command or ends a run (standup's teardown tests do,
    /// #2074) leaves this run, its record and its frame alone: before, it closed
    /// this run's open step on a thread without --progress json, so that step's
    /// step-finish was never written, and its own step took that step's place.
    #[test]
    fn another_threads_runner_calls_leave_this_run_alone() {
        let (_g, _sink) = capture();
        crate::progress::set_json_in_test(Some(true));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("4", "certs", "");
        Cmd::new("sh").args(["-c", "true"]).status().unwrap();
        let other = std::thread::spawn(|| {
            phase("teardown-14", "teardown of cross-env", "");
            Cmd::new("sh").args(["-c", "true"]).status().unwrap();
            end().is_none()
        })
        .join()
        .unwrap();
        phase("5", "mgmt-stack", "");
        Cmd::new("sh").args(["-c", "true"]).status().unwrap();
        let done = end().expect("this thread's run");
        crate::progress::set_json_in_test(None);
        let f = frame();
        assert!(other, "another thread ended this thread's run: {f}");
        let ids: Vec<&str> = done.phases.iter().map(|p| p.id.as_str()).collect();
        assert_eq!(ids, ["4", "5"], "{f}");
        assert!(!f.contains("teardown"), "{f}");
        let finishes: Vec<serde_json::Value> = f
            .lines()
            .map(|l| {
                serde_json::from_str::<serde_json::Value>(l).unwrap_or_else(|e| panic!("{e}: {l}"))
            })
            .filter(|e| e["event"] == "step-finish")
            .collect();
        assert_eq!(
            finishes
                .iter()
                .map(|e| e["step"].as_str().unwrap())
                .collect::<Vec<_>>(),
            ["4", "5"],
            "{f}"
        );
    }

    /// The result a step-finish carries, from the step's exit and its commands.
    #[test]
    fn step_result_maps_exit_and_commands() {
        assert_eq!(step_result(Some(0), 1), "ok");
        assert_eq!(step_result(Some(0), 0), "ok");
        assert_eq!(step_result(Some(3), 2), "not-converged");
        assert_eq!(step_result(Some(2), 1), "failed");
        assert_eq!(step_result(Some(1), 3), "failed");
        assert_eq!(step_result(None, 0), "skipped");
        // A command that did not start, or was killed by a signal.
        assert_eq!(step_result(None, 1), "failed");
    }

    /// --progress json, steps side by side (phase 12's waves): each step started
    /// in the background ends with its own step-finish when the verb waits for
    /// it, keyed by its graph node, with its own time and result; opening the
    /// next step does not end the one before. One never waited for ends as
    /// not-waited when the run ends.
    #[test]
    fn progress_json_background_steps_finish_when_waited_for() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        crate::progress::set_json_in_test(Some(true));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        let log_a = t.path().join("12-a.log");
        let log_b = t.path().join("12-b.log");
        let log_c = t.path().join("leg.log");
        let spawn = |log: &Path, script: &str| {
            let f = std::fs::File::create(log).unwrap();
            Cmd::new("sh")
                .args(["-c", script])
                .stdout(Stdio::from(f.try_clone().unwrap()))
                .stderr(Stdio::from(f))
                .logged_at(log)
                .spawn()
                .unwrap()
        };
        phase_node("12", "first wave step", "", "step-a");
        let mut a = spawn(&log_a, "sleep 0.6");
        phase_node("12", "second wave step", "", "step-b");
        let mut b = spawn(
            &log_b,
            "echo 'fatal: [h]: FAILED! => {\"msg\": \"Missing sudo password\"}'; exit 2",
        );
        phase("observability-leg-stack", "the stack leg", "");
        let mut c = spawn(&log_c, "sleep 0.3");
        // Opening the leg closed neither wave step.
        let before = frame_peek();
        assert!(!before.contains("step-finish"), "{before}");
        let sb = b.wait().unwrap();
        background_done(&log_b.display().to_string(), sb.code());
        let sa = a.wait().unwrap();
        background_done(&log_a.display().to_string(), sa.code());
        end();
        let _ = c.wait();
        crate::progress::set_json_in_test(None);
        let f = frame();
        let events: Vec<serde_json::Value> = f
            .lines()
            .map(|l| serde_json::from_str(l).unwrap_or_else(|e| panic!("{e}: {l}")))
            .collect();
        let starts: Vec<&serde_json::Value> = events
            .iter()
            .filter(|e| e["event"] == "step-start")
            .collect();
        assert_eq!(starts.len(), 3, "{f}");
        assert_eq!(starts[0]["node"], "step-a", "{f}");
        assert_eq!(starts[1]["node"], "step-b", "{f}");
        assert!(starts[2].get("node").is_none(), "{f}");
        let finishes: Vec<&serde_json::Value> = events
            .iter()
            .filter(|e| e["event"] == "step-finish")
            .collect();
        assert_eq!(finishes.len(), 3, "{f}");
        // In the order the verb waited: b, then a, then the leg it never joined.
        assert_eq!(
            (finishes[0]["step"].as_str(), finishes[0]["node"].as_str()),
            (Some("12"), Some("step-b")),
            "{f}"
        );
        assert_eq!(finishes[0]["result"], "failed", "{f}");
        assert_eq!(finishes[0]["exit"], 2, "{f}");
        assert_eq!(finishes[0]["log"], log_b.display().to_string(), "{f}");
        assert!(
            finishes[0]["codes"]
                .as_array()
                .unwrap()
                .iter()
                .any(|c| c == "X-ANSIBLE-002"),
            "{f}"
        );
        assert_eq!(finishes[1]["node"], "step-a", "{f}");
        assert_eq!(finishes[1]["result"], "ok", "{f}");
        assert!(
            finishes[1]["secs"].as_f64().unwrap() >= 0.5,
            "the step's own time, not the time to the next step: {f}"
        );
        assert_eq!(finishes[2]["step"], "observability-leg-stack", "{f}");
        assert_eq!(finishes[2]["result"], "not-waited", "{f}");
        assert_eq!(failed_step().as_deref(), Some("12"));
    }

    /// A step the plan holds that does not run prints its heading and
    /// `skipped: <why>`, and the run's record keeps the reason as its verdict.
    #[test]
    fn a_skipped_step_says_so_and_why() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "deploy", vec![], None);
        phase(
            "verify:core",
            "every host of core names the declared ref",
            "",
        );
        skipped("--skip-verify was given");
        let done = end().expect("the run");
        let f = frame();
        assert!(
            f.contains("Phase verify:core \u{b7} every host of core names the declared ref"),
            "{f}"
        );
        assert!(f.contains("  skipped: --skip-verify was given"), "{f}");
        assert_eq!(
            done.phases[0].verdict.as_deref(),
            Some("--skip-verify was given"),
            "{:?}",
            done.phases
        );
    }

    /// Under --progress json a skipped step ends with a step-finish whose result
    /// is `skipped`, with its reason in `why` and no exit.
    #[test]
    fn progress_json_a_skipped_step_finishes_skipped_with_why() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        crate::progress::set_json_in_test(Some(true));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "deploy", vec![], None);
        phase(
            "verify:core",
            "every host of core names the declared ref",
            "",
        );
        skipped("--skip-verify was given");
        end();
        crate::progress::set_json_in_test(None);
        let f = frame();
        let events: Vec<serde_json::Value> = f
            .lines()
            .map(|l| serde_json::from_str(l).unwrap_or_else(|e| panic!("{e}: {l}")))
            .collect();
        let start = events
            .iter()
            .find(|e| e["event"] == "step-start")
            .unwrap_or_else(|| panic!("{f}"));
        assert_eq!(start["step"], "verify:core", "{f}");
        let finishes: Vec<&serde_json::Value> = events
            .iter()
            .filter(|e| e["event"] == "step-finish")
            .collect();
        assert_eq!(finishes.len(), 1, "{f}");
        assert_eq!(finishes[0]["result"], "skipped", "{f}");
        assert_eq!(
            finishes[0]["why"],
            serde_json::json!(["--skip-verify was given"]),
            "{f}"
        );
        assert!(finishes[0].get("exit").is_none_or(|e| e.is_null()), "{f}");
    }

    /// A step that ends the run on purpose (the operator step) prints its heading
    /// and `stopped: <why>`.
    #[test]
    fn a_stopped_step_says_so_and_why() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        stopped(
            "11",
            "the operator step",
            "run the step above, then resume with --from 12",
        );
        end();
        let f = frame();
        assert!(f.contains("Phase 11 \u{b7} the operator step"), "{f}");
        assert!(
            f.contains("  stopped: run the step above, then resume with --from 12"),
            "{f}"
        );
    }

    /// Under --progress json a stopped step ends with a step-finish whose result
    /// is `stopped`, with its reason in `why`; a stop on purpose is not a failure.
    #[test]
    fn progress_json_a_stopped_step_finishes_stopped_and_is_not_a_failure() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        crate::progress::set_json_in_test(Some(true));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        stopped(
            "11",
            "the operator step",
            "run the step above, then resume with --from 12",
        );
        end();
        crate::progress::set_json_in_test(None);
        let f = frame();
        let events: Vec<serde_json::Value> = f
            .lines()
            .map(|l| serde_json::from_str(l).unwrap_or_else(|e| panic!("{e}: {l}")))
            .collect();
        let start = events
            .iter()
            .find(|e| e["event"] == "step-start")
            .unwrap_or_else(|| panic!("{f}"));
        assert_eq!(
            (start["step"].as_str(), start["name"].as_str()),
            (Some("11"), Some("the operator step")),
            "{f}"
        );
        let finishes: Vec<&serde_json::Value> = events
            .iter()
            .filter(|e| e["event"] == "step-finish")
            .collect();
        assert_eq!(finishes.len(), 1, "{f}");
        assert_eq!(finishes[0]["result"], "stopped", "{f}");
        assert_eq!(
            finishes[0]["why"],
            serde_json::json!(["run the step above, then resume with --from 12"]),
            "{f}"
        );
        assert_eq!(failed_step(), None, "a stop on purpose is not a failure");
    }

    #[test]
    fn a_step_done_in_process_says_so() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "grow", vec![], None);
        phase("1", "write the grown configuration", "");
        done("wrote ops/goatbuilder/goatbuilder.yaml");
        end();
        let f = frame();
        assert!(
            f.contains("Phase 1 \u{b7} write the grown configuration"),
            "{f}"
        );
        assert!(
            f.contains("  ok: wrote ops/goatbuilder/goatbuilder.yaml"),
            "{f}"
        );
    }

    #[test]
    fn progress_json_a_step_done_in_process_finishes_ok_with_exit_0() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Normal));
        crate::progress::set_json_in_test(Some(true));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "grow", vec![], None);
        phase("1", "write the grown configuration", "");
        done("wrote ops/goatbuilder/goatbuilder.yaml");
        let run = end().expect("the run");
        crate::progress::set_json_in_test(None);
        let f = frame();
        let events: Vec<serde_json::Value> = f
            .lines()
            .map(|l| serde_json::from_str(l).unwrap_or_else(|e| panic!("{e}: {l}")))
            .collect();
        let finishes: Vec<&serde_json::Value> = events
            .iter()
            .filter(|e| e["event"] == "step-finish")
            .collect();
        assert_eq!(finishes.len(), 1, "{f}");
        assert_eq!(finishes[0]["step"], "1", "{f}");
        assert_eq!(finishes[0]["result"], "ok", "{f}");
        assert_eq!(finishes[0]["exit"], 0, "{f}");
        assert_eq!(run.phases[0].exit, Some(0), "{:?}", run.phases);
    }

    /// A read-only verb starts no run: its child processes are probes outside a
    /// run (goatbuilder-output-levels.md, "Where it applies"). Its run log keeps
    /// each one's command and output; verbose shows the output, debug the
    /// command too, normal neither. The caller gets the output as before.
    #[test]
    fn a_probe_without_a_run_shows_its_output_at_verbose_and_its_command_at_debug() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        let dir = crate::progress::start(&t.path().join("runs"), "doctor");
        show_probes_outside_a_run(true, true);
        for (level, output, command) in [
            (Level::Normal, false, false),
            (Level::Verbose, true, false),
            (Level::Debug, true, true),
        ] {
            crate::progress::set_level_in_test(Some(level));
            let f = tempfile::NamedTempFile::new().unwrap();
            *SINK.lock().unwrap() = Some(f.path().to_path_buf());
            SINK_OWNER.store(owner::token(), std::sync::atomic::Ordering::Relaxed);
            let o = Cmd::new("printf")
                .arg("probe-%s\n")
                .arg("said")
                .output()
                .unwrap();
            assert_eq!(String::from_utf8_lossy(&o.stdout), "probe-said\n");
            let shown = frame();
            assert_eq!(shown.contains("probe-said"), output, "{level:?}: {shown}");
            assert_eq!(shown.contains("$ printf"), command, "{level:?}: {shown}");
        }
        show_probes_outside_a_run(false, false);
        crate::progress::reset();
        let log = std::fs::read_to_string(dir.join("output.log")).unwrap();
        assert!(log.contains("[probe] $ printf"), "{log}");
        assert!(log.contains("[probe] probe-said"), "{log}");
    }

    /// A probe that streams (`status`) keeps its output on the terminal as
    /// before; debug shows its command first.
    #[test]
    fn a_streamed_probe_without_a_run_shows_its_command_at_debug() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        let dir = crate::progress::start(&t.path().join("runs"), "doctor");
        crate::progress::set_level_in_test(Some(Level::Debug));
        show_probes_outside_a_run(true, true);
        let st = Cmd::new("true").status().unwrap();
        show_probes_outside_a_run(false, false);
        crate::progress::reset();
        assert!(st.success());
        let shown = frame();
        assert!(shown.contains("$ true"), "{shown}");
        let log = std::fs::read_to_string(dir.join("output.log")).unwrap();
        assert!(log.contains("[probe] $ true"), "{log}");
    }

    /// With `-o json` or `-o yaml` a read-only verb's document on stdout is
    /// the caller's, and callers read stdout and stderr together as one
    /// document: its probes go to its log alone, at every level.
    #[test]
    fn a_probe_of_a_json_verb_goes_to_its_log_alone_at_every_level() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        let dir = crate::progress::start(&t.path().join("runs"), "doctor");
        show_probes_outside_a_run(true, false);
        for level in [Level::Normal, Level::Verbose, Level::Debug] {
            crate::progress::set_level_in_test(Some(level));
            let f = tempfile::NamedTempFile::new().unwrap();
            *SINK.lock().unwrap() = Some(f.path().to_path_buf());
            SINK_OWNER.store(owner::token(), std::sync::atomic::Ordering::Relaxed);
            let o = Cmd::new("printf")
                .arg("probe-%s\n")
                .arg("said")
                .output()
                .unwrap();
            assert_eq!(String::from_utf8_lossy(&o.stdout), "probe-said\n");
            Cmd::new("true").status().unwrap();
            let shown = frame();
            assert!(
                !shown.contains("probe-said") && !shown.contains("$ "),
                "{level:?}: {shown}"
            );
        }
        show_probes_outside_a_run(false, false);
        crate::progress::reset();
        let log = std::fs::read_to_string(dir.join("output.log")).unwrap();
        assert!(
            log.contains("[probe] $ printf")
                && log.contains("[probe] probe-said")
                && log.contains("[probe] $ true"),
            "{log}"
        );
    }

    #[test]
    fn the_image_builders_scripts_that_prompt_keep_the_terminal() {
        // Over ssh -t the Pi's prompts (sudo's password, cryptsetup's passphrase,
        // read -p) come back on ssh's own output; 00 asks with read -p on stderr.
        for line in [
            "bash ops/rpi-base-image/00-prerequisites.sh",
            "ssh -t pi@zagros-bg-1 sudo bash /boot/firmware/02-clone-to-nvme.sh",
            "ssh -t pi@zagros-bg-1 sudo bash /boot/firmware/03-prepare-encryption.sh",
            "ssh -t pi@zagros-bg-1 sudo bash /boot/firmware/03b-headless-dropbear-unlock.sh",
            "ssh -t pi@zagros-bg-1 sudo bash /boot/firmware/04-enroll-yubikey.sh",
            "ssh -t pi@zagros-bg-1 sudo bash /boot/firmware/05-enable-fips.sh",
        ] {
            assert!(interactive(line).is_some(), "{line}");
        }
        // 01-flash.sh asks for root through sudo, which reads /dev/tty: it streams.
        assert_eq!(
            interactive("bash ops/rpi-base-image/01-flash.sh /dev/sdb golden.img.xz"),
            None
        );
    }

    fn frame_peek() -> String {
        SINK.lock()
            .unwrap()
            .as_ref()
            .map(|p| std::fs::read_to_string(p).unwrap_or_default())
            .unwrap_or_default()
    }

    /// Quiet prints nothing for a step that passes, and the whole failure block
    /// for one that fails, as every level does.
    #[test]
    fn at_quiet_only_a_failure_prints_and_it_prints_in_full() {
        let (_g, _sink) = capture();
        crate::progress::set_level_in_test(Some(Level::Quiet));
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("4", "certs", "");
        Cmd::new("sh").args(["-c", "true"]).status().unwrap();
        phase("5", "mgmt-stack", "");
        Cmd::new("sh")
            .args([
                "-c",
                "echo 'fatal: [h]: FAILED! => {\"msg\": \"Missing sudo password\"}'; exit 2",
            ])
            .status()
            .unwrap();
        let f = frame();
        let lines: Vec<&str> = f.lines().collect();
        assert_eq!(lines[0], "Phase 5 \u{b7} mgmt-stack", "{f}");
        assert!(lines[1].starts_with("  FAILED: exit 2 in "), "{f}");
        assert_eq!(lines[2], "  why:", "{f}");
        assert!(lines[3].contains("Missing sudo password"), "{f}");
        assert!(f.contains("X-ANSIBLE-002"), "{f}");
        assert!(!f.contains("Phase 4") && !f.contains("ok in"), "{f}");
        end();
    }

    #[test]
    fn a_command_the_caller_logs_names_the_callers_file() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "standup", vec![], None);
        phase("image-pull", "pull the images", "");
        let own = t.path().join("pull.log");
        let f = std::fs::File::create(&own).unwrap();
        let mut child = Cmd::new("sh")
            .args(["-c", "echo pulled"])
            .stdout(Stdio::from(f.try_clone().unwrap()))
            .stderr(Stdio::from(f))
            .logged_at(&own)
            .spawn()
            .unwrap();
        child.wait().unwrap();
        assert!(
            frame().contains(&format!("(log {})", shown(&own))),
            "{}",
            frame()
        );
        let cmds = end().unwrap().commands;
        assert_eq!(
            cmds[0].log.as_deref(),
            Some(own.display().to_string().as_str())
        );
        assert_eq!(std::fs::read_to_string(&own).unwrap(), "pulled\n");
    }

    /// Inside a run, a spawned child whose stdout and stderr the caller pipes
    /// keeps them for the caller: the runner does not take them to stream, so
    /// `wait_with_output` reads what the child printed (the host firewall
    /// renderer's JSON at deploy, federate/hostfw.rs).
    #[test]
    fn a_spawned_child_keeps_the_streams_its_caller_piped() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "deploy", vec![], None);
        phase("10", "deploy", "");
        let mut child = Cmd::new("sh")
            .args(["-c", "cat; echo to-stderr >&2"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        {
            let mut stdin = child.stdin.take().unwrap();
            stdin.write_all(b"{\"sha256\": \"x\"}").unwrap();
        }
        let out = child.wait_with_output().unwrap();
        end();
        assert_eq!(String::from_utf8_lossy(&out.stdout), "{\"sha256\": \"x\"}");
        assert_eq!(String::from_utf8_lossy(&out.stderr), "to-stderr\n");
    }

    #[test]
    fn a_line_from_the_checkout_carries_its_working_directory() {
        let base = Path::new("/srv/checkout");
        let mut c = Cmd::new("../scripts/with-aws");
        c.args(["dev", "--", "ansible", "all"]);
        assert_eq!(c.line_from(base), "../scripts/with-aws dev -- ansible all");
        c.current_dir(base.join("ops/ansible"));
        assert_eq!(
            c.line_from(base),
            "(cd ops/ansible && ../scripts/with-aws dev -- ansible all)"
        );
        c.current_dir(base);
        assert_eq!(
            c.line_from(base),
            "../scripts/with-aws dev -- ansible all",
            "the checkout itself needs no cd"
        );
        c.current_dir("/other place");
        assert_eq!(
            c.line_from(base),
            "(cd '/other place' && ../scripts/with-aws dev -- ansible all)"
        );
    }

    #[test]
    fn a_command_that_does_not_start_is_recorded_as_such() {
        let (_g, _sink) = capture();
        let t = tempfile::tempdir().unwrap();
        begin(t.path(), "deploy", vec![], None);
        assert!(Cmd::new("/nonexistent/program").status().is_err());
        let cmds = end().unwrap().commands;
        assert_eq!(cmds.len(), 1);
        assert_eq!(cmds[0].exit, None);
        assert_eq!(cmds[0].log_note.as_deref(), Some("did not start"));
        assert!(frame().contains("\u{b7} FAILED: /nonexistent/program: did not start"));
    }

    #[test]
    fn a_listed_program_keeps_the_terminal_wherever_its_line_names_it() {
        let list = "# comment\naws-vault prompts for a token by isatty(stderr)\n";
        assert_eq!(
            interactive_in(list, "cd x && ../scripts/aws-vault exec p -- y").as_deref(),
            Some("prompts for a token by isatty(stderr)")
        );
        assert_eq!(
            interactive_in(list, "aws-vault-helper exec"),
            None,
            "a whole program name, not a prefix"
        );
        assert_eq!(interactive_in(list, "echo 'no vault here'"), None);
        assert_eq!(interactive(""), None, "the shipped list is empty");
    }

    #[test]
    fn a_line_reads_as_a_shell_reads_it() {
        let v = |a: &[&str]| a.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert_eq!(
            line_of(&v(&["bash", "-euo", "pipefail", "-c", "a && b"])),
            "a && b"
        );
        assert_eq!(
            line_of(&v(&["ssh", "operator@192.0.2.10", "sudo -n true"])),
            "ssh operator@192.0.2.10 'sudo -n true'"
        );
        assert_eq!(line_of(&v(&["x", "it's"])), "x 'it'\\''s'");
    }
}
