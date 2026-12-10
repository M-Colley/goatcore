//! What a command shows while it runs (docs/design/goatbuilder-output-levels.md):
//! the output level every verb shares, and the run's log.
//!
//! - [`Level`]: quiet (`-q`), normal (the default), verbose (`-v`) and debug
//!   (`-vv`). The runner asks [`shows`] before it prints a line on stderr.
//! - The run's log, `<state>/runs/<id>/output.log` (a `--mock` run's under the
//!   system's temporary directory): every line at debug, whatever the level on
//!   screen, each tool's output line prefixed with its step. [`start`] opens it;
//!   [`log`] appends to it.
//! - [`failure_block`]: what every level prints when a step fails.
//!
//! The level never touches stdout in `-o json|yaml`, and never an exit code.

use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

/// The four output levels, lowest first.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Level {
    /// Failures only; the verdict is on stdout.
    Quiet,
    /// One line when a step starts and one when it ends.
    Normal,
    /// Normal, plus the full output of the tools underneath.
    Verbose,
    /// Verbose, plus every command run and every setting read.
    Debug,
}

impl Level {
    /// The level the flags ask for: `-q`, else the number of `-v`.
    pub fn from_flags(quiet: bool, verbose: u8) -> Level {
        match (quiet, verbose) {
            (true, _) => Level::Quiet,
            (false, 0) => Level::Normal,
            (false, 1) => Level::Verbose,
            (false, _) => Level::Debug,
        }
    }

    /// The level for a run: the flags when they ask for one, else
    /// `GOATBUILDER_LEVEL` (quiet, normal, verbose or debug), so a harness that
    /// keeps a run's output sets it once; else normal. A value that names no
    /// level is an error, naming the four.
    pub fn resolve(quiet: bool, verbose: u8, env: Option<&str>) -> Result<Level, String> {
        if quiet || verbose > 0 {
            return Ok(Level::from_flags(quiet, verbose));
        }
        match env.map(str::trim) {
            None | Some("") => Ok(Level::Normal),
            Some("quiet") => Ok(Level::Quiet),
            Some("normal") => Ok(Level::Normal),
            Some("verbose") => Ok(Level::Verbose),
            Some("debug") => Ok(Level::Debug),
            Some(other) => Err(format!("GOATBUILDER_LEVEL={other} names no output level: set quiet, normal, verbose or debug, or unset it")),
        }
    }
}

static LEVEL: Mutex<Level> = Mutex::new(Level::Normal);

/// Set the level for this process, once, from the flags.
pub fn set_level(l: Level) {
    *LEVEL.lock().unwrap_or_else(|e| e.into_inner()) = l;
}

pub fn level() -> Level {
    #[cfg(test)]
    if let Some(l) = LEVEL_IN_TEST.with(|c| c.get()) {
        return l;
    }
    *LEVEL.lock().unwrap_or_else(|e| e.into_inner())
}

// Unit tests share one process: a test sets its level on its own thread.
#[cfg(test)]
thread_local! {
    static LEVEL_IN_TEST: std::cell::Cell<Option<Level>> = const { std::cell::Cell::new(None) };
}

/// A unit test's own level, on its thread; `None` returns to the process's.
#[cfg(test)]
pub fn set_level_in_test(l: Option<Level>) {
    LEVEL_IN_TEST.with(|c| c.set(l));
}

/// Whether a line of level `at` prints on stderr at the level in force. Under
/// `--progress json` no human line does: stderr is the events.
pub fn shows(at: Level) -> bool {
    !json() && level() >= at
}

// ------------------------------------------------------------ --progress json

/// The schema every `--progress json` event carries.
pub const PROGRESS_SCHEMA: &str = "goatbuilder.progress/v1";

static JSON: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

#[cfg(test)]
thread_local! {
    static JSON_IN_TEST: std::cell::Cell<Option<bool>> = const { std::cell::Cell::new(None) };
}

/// `--progress json`: stderr carries one event per line instead of the human
/// lines, and the tools' output goes to the logs only.
pub fn set_json(on: bool) {
    JSON.store(on, std::sync::atomic::Ordering::Relaxed);
}

pub fn json() -> bool {
    #[cfg(test)]
    if let Some(v) = JSON_IN_TEST.with(|c| c.get()) {
        return v;
    }
    JSON.load(std::sync::atomic::Ordering::Relaxed)
}

#[cfg(test)]
pub fn set_json_in_test(on: Option<bool>) {
    JSON_IN_TEST.with(|c| c.set(on));
}

/// Whether the command line asks for `--progress json`, read before clap
/// parses it, so a line clap refuses still ends as an event.
pub fn preparse_json<I: IntoIterator<Item = String>>(args: I) -> bool {
    let mut it = args.into_iter();
    while let Some(a) = it.next() {
        if a == "--" {
            return false;
        }
        if a == "--progress=json" || (a == "--progress" && it.next().as_deref() == Some("json")) {
            return true;
        }
    }
    false
}

/// A line for a person, printed outside the runner: on stderr, or under
/// `--progress json` in the run's log only, so every stderr line is an event.
pub fn human(line: &str) {
    if json() {
        log(line);
    } else {
        let _ = writeln!(std::io::stderr(), "{line}");
    }
}

/// A refusal before or outside a verb's report: under `--progress json` it ends
/// the run as a `run-finish` event with its text and code, and exits; otherwise
/// it returns, and the caller prints its human lines.
pub fn refuse_if_json(exit: i32, text: &str, code: Option<&str>) {
    if json() {
        log(&format!("goatbuilder: {text}"));
        run_finish_error(exit, text, code);
        std::process::exit(exit);
    }
}

/// An event as one line: `schema`, `event`, `at`, then the event's own fields.
pub fn event_line(event: &str, fields: serde_json::Value) -> String {
    let mut m = serde_json::Map::new();
    m.insert("schema".into(), PROGRESS_SCHEMA.into());
    m.insert("event".into(), event.into());
    m.insert(
        "at".into(),
        chrono::Utc::now()
            .to_rfc3339_opts(chrono::SecondsFormat::Secs, true)
            .into(),
    );
    if let serde_json::Value::Object(f) = fields {
        for (k, v) in f {
            if !v.is_null() {
                m.insert(k, v);
            }
        }
    }
    serde_json::Value::Object(m).to_string()
}

static STARTED: Mutex<Option<std::time::Instant>> = Mutex::new(None);

/// The run began: under `--progress json`, the `run-start` event.
pub fn run_start(verb: &str) {
    *STARTED.lock().unwrap_or_else(|e| e.into_inner()) = Some(std::time::Instant::now());
    if !json() {
        return;
    }
    let run = run_dir().and_then(|d| d.file_name().map(|n| n.to_string_lossy().into_owned()));
    let line = event_line(
        "run-start",
        serde_json::json!({"run": run, "verb": verb, "log": log_path().map(|p| p.display().to_string())}),
    );
    log(&line);
    let _ = writeln!(std::io::stderr(), "{line}");
}

/// The run's graph, before its first step: under `--progress json`, the `graph`
/// event (goatbuilder-run-graph.md, "The drawing at the start of a run"), with
/// `mode`, `nodes` and `edges` from the verb.
pub fn graph(fields: serde_json::Value) {
    if !json() {
        return;
    }
    let line = event_line("graph", fields);
    log(&line);
    let _ = writeln!(std::io::stderr(), "{line}");
}

/// The run ended with `exit`: under `--progress json`, the `run-finish` event,
/// naming the step that stopped it when one did.
pub fn run_finish(exit: i32, stopped_at: Option<&str>) {
    if !json() {
        return;
    }
    let secs = STARTED
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .map(|t| (t.elapsed().as_secs_f64() * 10.0).round() / 10.0);
    let line = event_line(
        "run-finish",
        serde_json::json!({"exit": exit, "secs": secs, "step": stopped_at}),
    );
    log(&line);
    let _ = writeln!(std::io::stderr(), "{line}");
}

/// The run ended on an error: under `--progress json`, the `run-finish` event
/// with the error's text and its catalog code.
pub fn run_finish_error(exit: i32, error: &str, code: Option<&str>) {
    if !json() {
        return;
    }
    let secs = STARTED
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .map(|t| (t.elapsed().as_secs_f64() * 10.0).round() / 10.0);
    let line = event_line(
        "run-finish",
        serde_json::json!({"exit": exit, "secs": secs, "error": error, "code": code}),
    );
    log(&line);
    let _ = writeln!(std::io::stderr(), "{line}");
}

/// How many log-only run directories (no `run.json`) each verb keeps.
pub const KEEP_LOG_ONLY: usize = 20;

struct RunLog {
    dir: PathBuf,
    file: Option<std::fs::File>,
}

static RUN_LOG: Mutex<Option<RunLog>> = Mutex::new(None);

/// The run's id: `<UTC time>-<verb>-<pid>`, as the run record's.
pub fn run_id(verb: &str) -> String {
    format!(
        "{}-{verb}-{}",
        chrono::Utc::now().format("%Y%m%dT%H%M%SZ"),
        std::process::id()
    )
}

/// Where a `--mock` run keeps its log: under the system's temporary directory,
/// so fixture runs and tests never write to the real state directory. One
/// directory per user (`goatbuilder-runs-<uid>`), so another user's directory of
/// that name is never written to or pruned.
pub fn mock_runs_root() -> PathBuf {
    std::env::temp_dir().join(format!("goatbuilder-runs-{}", user_id()))
}

/// This process's user, as the owner of its home directory; `user` when that
/// cannot be read.
fn user_id() -> String {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if let Some(m) = std::env::var_os("HOME").and_then(|h| std::fs::metadata(h).ok()) {
            return m.uid().to_string();
        }
    }
    "user".to_string()
}

/// Whether `root` may hold this process's run logs: it does not exist yet, or it
/// is a real directory (not a link) owned by this user.
fn root_is_ours(root: &Path) -> bool {
    match std::fs::symlink_metadata(root) {
        Err(_) => true,
        Ok(m) if !m.file_type().is_dir() => false,
        Ok(_m) => {
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                if let Some(h) = std::env::var_os("HOME").and_then(|h| std::fs::metadata(h).ok()) {
                    return _m.uid() == h.uid();
                }
            }
            true
        }
    }
}

/// Open the run's log under `<root>/<id>/output.log`, after removing the oldest
/// log-only directories of this verb beyond [`KEEP_LOG_ONLY`]. Returns the run's
/// directory. The directory is made `0700` and the file `0600`.
pub fn start(root: &Path, verb: &str) -> PathBuf {
    let dir = root.join(run_id(verb));
    // A root that is a link, or another user's, holds none of this run's logs.
    let file = if root_is_ours(root) {
        prune(root, verb, KEEP_LOG_ONLY.saturating_sub(1));
        open_private(&dir)
    } else {
        None
    };
    *RUN_LOG.lock().unwrap_or_else(|e| e.into_inner()) = Some(RunLog {
        dir: dir.clone(),
        file,
    });
    dir
}

fn open_private(dir: &Path) -> Option<std::fs::File> {
    let mut b = std::fs::DirBuilder::new();
    b.recursive(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        b.mode(0o700);
    }
    b.create(dir).ok()?;
    let log = dir.join("output.log");
    // Never write through a link someone left in its place.
    if std::fs::symlink_metadata(&log).is_ok_and(|m| m.file_type().is_symlink()) {
        return None;
    }
    let mut o = std::fs::OpenOptions::new();
    o.create(true).append(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600);
    }
    o.open(log).ok()
}

/// Forget the run's log: a unit test that started one ends it.
#[cfg(test)]
pub fn reset() {
    *RUN_LOG.lock().unwrap_or_else(|e| e.into_inner()) = None;
}

/// The run's directory, once [`start`] opened it.
pub fn run_dir() -> Option<PathBuf> {
    RUN_LOG
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .as_ref()
        .map(|r| r.dir.clone())
}

/// The run's log file, once [`start`] opened it; `None` when it could not be
/// opened, so no line names a log that is not there.
pub fn log_path() -> Option<PathBuf> {
    let g = RUN_LOG.lock().unwrap_or_else(|e| e.into_inner());
    g.as_ref()
        .filter(|r| r.file.is_some())
        .map(|r| r.dir.join("output.log"))
}

/// Append one line to the run's log. A no-op before [`start`].
pub fn log(line: &str) {
    if let Some(r) = RUN_LOG.lock().unwrap_or_else(|e| e.into_inner()).as_mut() {
        if let Some(f) = r.file.as_mut() {
            // No credential value in the log (#1586): a line already redacted
            // passes unchanged.
            let _ = writeln!(f, "{}", crate::redact::line(line));
        }
    }
}

static SETTINGS_SEEN: Mutex<Vec<String>> = Mutex::new(Vec::new());

/// A setting goatbuilder read: at debug, its name and where it came from, once
/// per name, on stderr and in the run's log. Never its value.
pub fn setting(name: &str, source: &str) {
    {
        let mut seen = SETTINGS_SEEN.lock().unwrap_or_else(|e| e.into_inner());
        if seen.iter().any(|n| n == name) {
            return;
        }
        seen.push(name.to_string());
    }
    let line = format!("  setting {name} (from {source})");
    log(&line);
    if shows(Level::Debug) {
        let _ = writeln!(std::io::stderr(), "{line}");
    }
}

// ------------------------------------------------------------ the running line

/// After how many seconds a step gets a running line, and how often a new one
/// prints when stderr is not a terminal. A unit test shortens both.
static RUNNING_AFTER_SECS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(30);
static RUNNING_EVERY_SECS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(30);

pub fn running_after() -> u64 {
    RUNNING_AFTER_SECS.load(std::sync::atomic::Ordering::Relaxed)
}

pub fn running_every() -> u64 {
    RUNNING_EVERY_SECS
        .load(std::sync::atomic::Ordering::Relaxed)
        .max(1)
}

#[cfg(test)]
pub fn set_running_secs(after: u64, every: u64) {
    RUNNING_AFTER_SECS.store(after, std::sync::atomic::Ordering::Relaxed);
    RUNNING_EVERY_SECS.store(every, std::sync::atomic::Ordering::Relaxed);
}

/// A duration as a person reads it: `41s`, `7m50s`, `1h05m`.
pub fn human_secs(secs: u64) -> String {
    match secs {
        0..=119 => format!("{secs}s"),
        120..=3599 => format!("{}m{:02}s", secs / 60, secs % 60),
        _ => format!("{}h{:02}m", secs / 3600, (secs % 3600) / 60),
    }
}

/// The current task a line of a step's output names, from the markers a runner
/// can trust only (goatbuilder-output-levels.md, "The current task"): ansible's
/// `PLAY [..]` and `TASK [..]` headings, and a line a goatcore script prints on
/// purpose, `goatbuilder-task: <text>`. Any other line names none, so a value
/// a tool prints never reaches the running line.
pub fn task_marker(line: &str) -> Option<String> {
    let l = line.trim_end();
    if let Some(t) = l.strip_prefix("goatbuilder-task: ") {
        let t = t.trim();
        return (!t.is_empty()).then(|| t.chars().take(120).collect());
    }
    for head in ["TASK [", "PLAY ["] {
        if let Some(rest) = l.strip_prefix(head) {
            let inner = rest.split_once(']')?.0;
            return Some(format!(
                "{head}{}]",
                inner.chars().take(110).collect::<String>()
            ));
        }
    }
    None
}

/// The text of a `goatbuilder-owed: <text>` line a step printed: work the step
/// did not do and a person still owes, such as a peer a check could not read.
/// The marker may stand anywhere in the line, so Ansible's `"msg": "..."` form
/// of a debug task is read as well; its closing quote and comma are dropped.
pub fn owed_marker(line: &str) -> Option<String> {
    marker(line, "goatbuilder-owed: ")
}

/// The text of a `goatbuilder-warning: <text>` line a step printed: something
/// a person should know now, which does not stop the step, such as a peer that
/// did not answer before the phase that reads it. Read as [`owed_marker`] reads.
pub fn warning_marker(line: &str) -> Option<String> {
    marker(line, "goatbuilder-warning: ")
}

fn marker(line: &str, tag: &str) -> Option<String> {
    let (_, rest) = line.split_once(tag)?;
    let t = rest.trim_end();
    let t = t.strip_suffix(',').unwrap_or(t);
    let t = t.strip_suffix('"').unwrap_or(t).trim();
    (!t.is_empty()).then(|| t.chars().take(400).collect())
}

/// The running line: elapsed time, the usual time when known, `longer than
/// usual` past one and a half times it, and the current task, cut to 80
/// columns from the task's end, never the time.
pub fn running_line(elapsed: u64, usual: Option<u64>, task: Option<&str>) -> String {
    let mut head = format!("  running {}", human_secs(elapsed));
    if let Some(u) = usual {
        head.push_str(&format!(" of usually {}", human_secs(u)));
        if elapsed * 2 > u * 3 {
            head.push_str(", longer than usual");
        }
    }
    match task {
        Some(t) => {
            let room = 80usize.saturating_sub(head.chars().count() + 3);
            let t: String = if t.chars().count() > room {
                t.chars()
                    .take(room.saturating_sub(1))
                    .chain(std::iter::once('\u{2026}'))
                    .collect()
            } else {
                t.to_string()
            };
            if room < 8 {
                head
            } else {
                format!("{head} \u{b7} {t}")
            }
        }
        None => head,
    }
}

/// The usual time of a step: the median duration, in seconds, of the same verb's
/// same step (id and name) in the newest five run records under `runs` whose step
/// passed. `None` with no such record.
pub fn usual_secs(runs: &Path, verb: &str, id: &str, name: &str) -> Option<u64> {
    let mut dirs: Vec<PathBuf> = std::fs::read_dir(runs)
        .ok()?
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.join("run.json").is_file())
        .collect();
    dirs.sort();
    let mut took: Vec<u64> = Vec::new();
    for d in dirs.iter().rev() {
        if took.len() == 5 {
            break;
        }
        let Ok(text) = std::fs::read_to_string(d.join("run.json")) else {
            continue;
        };
        let Ok(v) = serde_json::from_str::<serde_json::Value>(&text) else {
            continue;
        };
        if v["verb"].as_str() != Some(verb) {
            continue;
        }
        let phases = v["phases"].as_array().cloned().unwrap_or_default();
        let hit = phases.iter().rev().find(|p| {
            p["id"].as_str() == Some(id)
                && p["name"].as_str() == Some(name)
                && p["exit"].as_i64() == Some(0)
        });
        let secs = hit.and_then(|p| {
            let a = chrono::DateTime::parse_from_rfc3339(p["started"].as_str()?).ok()?;
            let b = chrono::DateTime::parse_from_rfc3339(p["ended"].as_str()?).ok()?;
            u64::try_from((b - a).num_seconds()).ok()
        });
        if let Some(s) = secs {
            took.push(s);
        }
    }
    if took.is_empty() {
        return None;
    }
    took.sort_unstable();
    Some(took[took.len() / 2])
}

/// How recently a log may have been written and still be pruned: a run that
/// wrote its log within the hour may still be going.
const PRUNE_QUIET_FOR: std::time::Duration = std::time::Duration::from_secs(3600);

/// Remove this verb's log-only directories beyond the newest `keep`. A
/// log-only directory holds `output.log` and nothing else: no run record
/// (`run.json`), and no per-command logs (`logs/`), which only a run that drives
/// hosts makes, and which a run still going or one that was killed has before
/// its record. A log written within the hour is kept too. Nothing of another
/// verb, nothing not named as a run, and no link is ever touched.
pub fn prune(root: &Path, verb: &str, keep: usize) {
    let Ok(rd) = std::fs::read_dir(root) else {
        return;
    };
    let tag = format!("-{verb}-");
    let mut ours: Vec<PathBuf> = rd
        .flatten()
        .filter(|e| e.file_type().is_ok_and(|t| t.is_dir()))
        .filter(|e| {
            let n = e.file_name().to_string_lossy().into_owned();
            n.contains(&tag) && n.as_bytes().first().is_some_and(u8::is_ascii_digit)
        })
        .map(|e| e.path())
        .filter(|p| log_only(p))
        .collect();
    ours.sort();
    let extra = ours.len().saturating_sub(keep);
    for d in ours.into_iter().take(extra) {
        remove_log_only(&d);
    }
}

/// A directory that holds only `output.log`, written over an hour ago.
fn log_only(d: &Path) -> bool {
    let Ok(rd) = std::fs::read_dir(d) else {
        return false;
    };
    let names: Vec<String> = rd
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    if names.iter().any(|n| n != "output.log") {
        return false;
    }
    let stale = |m: std::fs::Metadata| {
        m.modified()
            .ok()
            .and_then(|t| t.elapsed().ok())
            .is_some_and(|age| age >= PRUNE_QUIET_FOR)
    };
    match std::fs::symlink_metadata(d.join("output.log")) {
        Ok(m) => m.file_type().is_file() && stale(m),
        Err(_) => std::fs::symlink_metadata(d).is_ok_and(stale),
    }
}

/// Remove a log-only run directory: its `output.log`, then the directory, which
/// is left in place if anything else has appeared in it.
fn remove_log_only(d: &Path) {
    let _ = std::fs::remove_file(d.join("output.log"));
    let _ = std::fs::remove_dir(d);
}

/// What every level prints when a step fails: the step, why (the lines of its
/// output that matched the error catalog, at most 10, else its last 15 lines),
/// each matched catalog entry with its first fix, and the logs.
///
/// `captured` is a command whose output goatbuilder read rather than streamed:
/// it never reached the terminal, so only its catalogued lines are shown, not
/// its tail.
pub fn failure_block(
    outcome: &str,
    step_log: Option<&Path>,
    run_log: Option<&Path>,
    captured: bool,
    shown: impl Fn(&Path) -> String,
) -> Vec<String> {
    let mut out = vec![format!("  FAILED: {outcome}")];
    let text = step_log
        .and_then(|p| std::fs::read(p).ok())
        .map(|b| String::from_utf8_lossy(&b).into_owned())
        .unwrap_or_default();
    let why = if captured {
        catalogued_lines(&text)
    } else {
        why_lines(&text)
    };
    if !why.is_empty() {
        out.push("  why:".to_string());
        out.extend(why.into_iter().map(|l| format!("    {l}")));
    }
    let i = goat_errors::interpret(&text);
    if !i.unrecognised {
        for h in &i.hits {
            out.push(format!("  {}: {}", h.code, h.entry.title));
            if let Some(f) = h.entry.fixes.first() {
                out.push(format!("    fix: {f}"));
            }
        }
    }
    match (run_log, step_log) {
        (Some(r), Some(s)) => out.push(format!("  log {} (this step: {})", shown(r), shown(s))),
        (Some(r), None) => out.push(format!("  log {}", shown(r))),
        (None, Some(s)) => out.push(format!("  log {}", shown(s))),
        (None, None) => {}
    }
    out
}

/// A failed step's facts for its `step-finish` event: why (as the failure block
/// shows it), the matched catalog codes, and the first entry's first fix.
pub fn failure_parts(
    step_log: Option<&Path>,
    captured: bool,
) -> (Vec<String>, Vec<String>, Option<String>) {
    let text = step_log
        .and_then(|p| std::fs::read(p).ok())
        .map(|b| String::from_utf8_lossy(&b).into_owned())
        .unwrap_or_default();
    let why = if captured {
        catalogued_lines(&text)
    } else {
        why_lines(&text)
    };
    let i = goat_errors::interpret(&text);
    let (codes, fix) = if i.unrecognised {
        (Vec::new(), None)
    } else {
        (
            i.hits.iter().map(|h| h.code.clone()).collect(),
            i.hits.first().and_then(|h| h.entry.fixes.first().cloned()),
        )
    };
    (why, codes, fix)
}

/// The lines that say why a step failed: each line a catalog pattern matched,
/// in the order they appear, at most 10; with no match, the last 15 lines.
pub fn why_lines(text: &str) -> Vec<String> {
    let mut lines = catalogued_lines(text);
    if lines.is_empty() {
        let all: Vec<&str> = text
            .lines()
            .map(str::trim_end)
            .filter(|l| !l.trim().is_empty())
            .collect();
        let from = all.len().saturating_sub(15);
        lines = all[from..]
            .iter()
            .map(|l| l.chars().take(200).collect())
            .collect();
    }
    lines
}

/// Each line of `text` a catalog pattern matched, in order, at most 10, each
/// cut at 200 characters.
pub fn catalogued_lines(text: &str) -> Vec<String> {
    let i = goat_errors::interpret(text);
    let mut lines: Vec<String> = Vec::new();
    if !i.unrecognised {
        let mut hits: Vec<&goat_errors::Hit> = i
            .hits
            .iter()
            .filter(|h| h.layer == goat_errors::Layer::Pattern)
            .collect();
        hits.sort_by_key(|h| h.at);
        for h in hits {
            if !h.evidence.is_empty() && !lines.contains(&h.evidence) {
                lines.push(h.evidence.clone());
            }
        }
        lines.truncate(10);
    }
    lines
        .into_iter()
        .map(|l| l.chars().take(200).collect())
        .collect()
}

#[cfg(test)]
mod tests {

    #[test]
    fn an_owed_marker_is_read_bare_or_inside_an_ansible_msg() {
        assert_eq!(
            owed_marker("goatbuilder-owed: peer b not read").as_deref(),
            Some("peer b not read")
        );
        assert_eq!(
            owed_marker(r#"    "msg": "goatbuilder-owed: peer b not read","#).as_deref(),
            Some("peer b not read")
        );
        assert_eq!(
            owed_marker(r#"    "msg": "goatbuilder-owed: peer b not read""#).as_deref(),
            Some("peer b not read")
        );
        assert_eq!(owed_marker("TASK [goatbuilder-owed]"), None);
        assert_eq!(owed_marker("goatbuilder-owed: "), None);
        assert_eq!(warning_marker(r#"    "msg": "goatbuilder-warning: spock peer site-c did not answer over SSH (timed out).","#).as_deref(), Some("spock peer site-c did not answer over SSH (timed out)."));
        assert_eq!(warning_marker("goatbuilder-owed: peer b not read"), None);
    }
    use super::*;

    /// `--progress json` is read before clap parses the line, in both spellings,
    /// and not from a value after `--`.
    #[test]
    fn preparse_json_reads_both_spellings() {
        let v = |a: &[&str]| preparse_json(a.iter().map(|s| s.to_string()));
        assert!(v(&["goatbuilder", "--progress", "json", "standup"]));
        assert!(v(&["goatbuilder", "standup", "--progress=json"]));
        assert!(!v(&["goatbuilder", "--progress", "text", "standup"]));
        assert!(!v(&[
            "goatbuilder",
            "secrets",
            "exec",
            "--",
            "x",
            "--progress",
            "json"
        ]));
        assert!(!v(&["goatbuilder", "--progress"]));
    }

    #[test]
    fn the_flags_choose_the_level() {
        assert_eq!(Level::from_flags(false, 0), Level::Normal);
        assert_eq!(Level::from_flags(true, 0), Level::Quiet);
        assert_eq!(Level::from_flags(false, 1), Level::Verbose);
        assert_eq!(Level::from_flags(false, 2), Level::Debug);
        assert_eq!(Level::from_flags(false, 5), Level::Debug);
        assert!(Level::Quiet < Level::Normal && Level::Verbose < Level::Debug);
    }

    #[test]
    fn a_flag_wins_over_the_environment_and_a_wrong_value_is_refused() {
        assert_eq!(Level::resolve(false, 0, None), Ok(Level::Normal));
        assert_eq!(
            Level::resolve(false, 0, Some("verbose")),
            Ok(Level::Verbose)
        );
        assert_eq!(Level::resolve(false, 0, Some("quiet")), Ok(Level::Quiet));
        assert_eq!(Level::resolve(true, 0, Some("debug")), Ok(Level::Quiet));
        assert_eq!(Level::resolve(false, 2, Some("quiet")), Ok(Level::Debug));
        assert!(Level::resolve(false, 0, Some("loud"))
            .unwrap_err()
            .contains("quiet, normal, verbose or debug"));
    }

    #[test]
    fn only_trusted_markers_name_the_current_task() {
        assert_eq!(
            task_marker("TASK [goat-baseline : install base packages] ****"),
            Some("TASK [goat-baseline : install base packages]".into())
        );
        assert_eq!(
            task_marker("PLAY [site-bootstrap] ***"),
            Some("PLAY [site-bootstrap]".into())
        );
        assert_eq!(
            task_marker("goatbuilder-task: waiting for the schema"),
            Some("waiting for the schema".into())
        );
        assert_eq!(task_marker("setup key: ABCD-1234"), None);
        assert_eq!(task_marker("ok: [alpha-core-a]"), None);
    }

    #[test]
    fn the_running_line_names_the_time_the_usual_time_and_the_task() {
        assert_eq!(
            running_line(270, Some(470), Some("TASK [x]")),
            "  running 4m30s of usually 7m50s \u{b7} TASK [x]"
        );
        assert_eq!(running_line(45, None, None), "  running 45s");
        assert_eq!(
            running_line(800, Some(470), None),
            "  running 13m20s of usually 7m50s, longer than usual"
        );
        let long = "TASK [".to_string() + &"y".repeat(200) + "]";
        let l = running_line(270, Some(470), Some(&long));
        assert!(
            l.chars().count() <= 80
                && l.starts_with("  running 4m30s of usually 7m50s \u{b7} TASK [y"),
            "{l}"
        );
    }

    #[test]
    fn the_usual_time_is_the_median_of_the_newest_five_passes() {
        let d = tempfile::tempdir().unwrap();
        let rec = |n: u32, verb: &str, secs: i64, exit: i64| {
            let dir = d.path().join(format!("202611{n:02}T000000Z-{verb}-1"));
            std::fs::create_dir_all(&dir).unwrap();
            let start = chrono::DateTime::parse_from_rfc3339("2026-11-01T00:00:00Z").unwrap();
            let end = start + chrono::Duration::seconds(secs);
            let v = serde_json::json!({"verb": verb, "phases": [{"id": "2", "name": "baseline", "started": start.to_rfc3339(), "ended": end.to_rfc3339(), "exit": exit}]});
            std::fs::write(dir.join("run.json"), v.to_string()).unwrap();
        };
        assert_eq!(usual_secs(d.path(), "standup", "2", "baseline"), None);
        rec(1, "standup", 1000, 0); // the sixth newest: left out
        rec(2, "standup", 400, 0);
        rec(3, "standup", 470, 0);
        rec(4, "standup", 9999, 2); // failed: left out
        rec(5, "standup", 500, 0);
        rec(6, "join-node", 5, 0); // another verb: left out
        rec(7, "standup", 450, 0);
        rec(8, "standup", 480, 0);
        rec(9, "standup", 460, 0);
        assert_eq!(usual_secs(d.path(), "standup", "2", "baseline"), Some(470));
        assert_eq!(usual_secs(d.path(), "standup", "2", "other"), None);
    }

    #[test]
    fn why_is_the_catalogued_lines_else_the_last_fifteen() {
        let text = "PLAY [x]\nTASK [y]\nfatal: [h]: FAILED! => {\"msg\": \"Missing sudo password\"}\nPLAY RECAP\n";
        let w = why_lines(text);
        assert_eq!(w.len(), 1, "{w:?}");
        assert!(w[0].contains("Missing sudo password"), "{w:?}");
        let plain: String = (1..=30).map(|n| format!("line {n}\n")).collect();
        let w = why_lines(&plain);
        assert_eq!(w.len(), 15);
        assert_eq!(w[0], "line 16");
        assert_eq!(w[14], "line 30");
    }

    #[test]
    fn a_failure_block_names_the_step_why_the_fix_and_the_logs() {
        let d = tempfile::tempdir().unwrap();
        let step = d.path().join("005-5.log");
        std::fs::write(
            &step,
            "fatal: [h]: FAILED! => {\"msg\": \"Missing sudo password\"}\n",
        )
        .unwrap();
        let run = d.path().join("output.log");
        let b = failure_block("exit 2 in 3m12s", Some(&step), Some(&run), false, |p| {
            p.display().to_string()
        });
        let text = b.join("\n");
        assert_eq!(b[0], "  FAILED: exit 2 in 3m12s");
        assert!(text.contains("  why:\n    fatal: [h]"), "{text}");
        assert!(
            text.contains("X-ANSIBLE-002: sudo on the host wants a password"),
            "{text}"
        );
        assert!(text.contains("    fix: "), "{text}");
        assert!(
            text.ends_with(&format!(
                "  log {} (this step: {})",
                run.display(),
                step.display()
            )),
            "{text}"
        );
    }

    #[test]
    fn prune_keeps_the_newest_log_only_runs_and_never_a_record() {
        let d = tempfile::tempdir().unwrap();
        let old = std::time::SystemTime::now() - std::time::Duration::from_secs(7200);
        let log_at = |dir: &Path, when: std::time::SystemTime| {
            std::fs::create_dir_all(dir).unwrap();
            let f = std::fs::File::create(dir.join("output.log")).unwrap();
            f.set_modified(when).unwrap();
        };
        for n in 0..5 {
            log_at(&d.path().join(format!("2026112{n}T000000Z-status-1")), old);
        }
        // A run that drives hosts (its per-command logs), still going or killed
        // before its record: never pruned.
        let running = d.path().join("20261119T000000Z-status-4");
        log_at(&running, old);
        std::fs::create_dir_all(running.join("logs")).unwrap();
        // A log written within the hour: its run may still be going.
        log_at(
            &d.path().join("20261118T000000Z-status-5"),
            std::time::SystemTime::now(),
        );
        let rec = d.path().join("20261119T000000Z-status-2");
        std::fs::create_dir_all(&rec).unwrap();
        std::fs::write(rec.join("run.json"), "{}").unwrap();
        let other = d.path().join("20261119T000000Z-doctor-3");
        log_at(&other, old);
        prune(d.path(), "status", 2);
        let mut left: Vec<String> = std::fs::read_dir(d.path())
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .collect();
        left.sort();
        assert_eq!(
            left,
            vec![
                "20261118T000000Z-status-5",
                "20261119T000000Z-doctor-3",
                "20261119T000000Z-status-2",
                "20261119T000000Z-status-4",
                "20261123T000000Z-status-1",
                "20261124T000000Z-status-1"
            ]
        );
    }

    /// A captured command's output never reached the terminal: its failure
    /// shows only the lines the catalog matched, never its tail.
    #[test]
    fn a_captured_failure_shows_only_its_catalogued_lines() {
        let d = tempfile::tempdir().unwrap();
        let step = d.path().join("002-3.log");
        std::fs::write(&step, "token=not-for-the-screen\nsomething else\n").unwrap();
        let b = failure_block("exit 1 in 0.1s", Some(&step), None, true, |p| {
            p.display().to_string()
        })
        .join("\n");
        assert!(
            !b.contains("not-for-the-screen") && !b.contains("why:"),
            "{b}"
        );
        let streamed = failure_block("exit 1 in 0.1s", Some(&step), None, false, |p| {
            p.display().to_string()
        })
        .join("\n");
        assert!(
            streamed.contains("why:"),
            "a streamed step's tail was on screen already: {streamed}"
        );
    }

    #[test]
    fn the_log_is_private() {
        let d = tempfile::tempdir().unwrap();
        let dir = d.path().join("r");
        let f = open_private(&dir);
        assert!(f.is_some());
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(
                std::fs::metadata(&dir).unwrap().permissions().mode() & 0o777,
                0o700
            );
            assert_eq!(
                std::fs::metadata(dir.join("output.log"))
                    .unwrap()
                    .permissions()
                    .mode()
                    & 0o777,
                0o600
            );
        }
    }
}
