//! One tick of the agent, in the order the stages doc gives: lock the state
//! directory, wait out a back-off, read the serial last applied, read the
//! intent, run the acceptance rule, then write a `refused` line, write nothing,
//! or run each component's deploy play and write `applied` or `failed`.

use std::collections::BTreeMap;
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;

use anyhow::Result;
use chrono::{DateTime, Duration, SecondsFormat, Utc};
use goat_pull::{accept, read_status, Refusal, StatusLine, Verdict, Verify};
use serde::{Deserialize, Serialize};

/// The intent was refused: the signature does not verify or could not be checked.
pub const REFUSED_UNVERIFIED: &str = "GB-661";
/// The intent was refused: signed, but not an IntentV1 the agent reads.
pub const REFUSED_MALFORMED: &str = "GB-662";
/// The intent was refused: it names another goatnet than the machine's own.
pub const REFUSED_OTHER_GOATNET: &str = "GB-663";
/// The intent was refused: it does not list the machine's member group.
pub const REFUSED_NOT_A_MEMBER: &str = "GB-664";
/// The intent was refused: its serial is lower than the one last applied.
pub const REFUSED_OLDER: &str = "GB-665";
/// A component's deploy play did not finish.
pub const PLAY_FAILED: &str = "GB-666";
/// The configuration or the state directory could not be read.
pub const UNREADABLE_CONFIG: &str = "GB-667";
/// The intent or its signature could not be read from the source.
pub const UNREADABLE_SOURCE: &str = "GB-668";

/// A status file larger than this is rewritten before the next line.
const STATUS_CAP_BYTES: u64 = 1 << 20;
/// The lines a rewrite keeps, besides the newest `applied` line.
const STATUS_KEEP_LINES: usize = 1000;

/// `/etc/goat/pull-agent.yaml`, one per machine.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    /// The machine's own goatnet.
    pub goatnet: String,
    /// The machine's member group.
    pub member: String,
    /// Its inventory name, the play's `--limit`.
    pub machine: String,
    /// The goatnet CA's public key (PEM).
    pub ca_key: PathBuf,
    /// The directory holding `intent.json` and `intent.json.sig`.
    pub source: PathBuf,
    /// The lock, `status.jsonl` and the failure count.
    pub state_dir: PathBuf,
    pub ansible: Ansible,
    /// Component to its deploy play, relative to `ansible.dir`.
    #[serde(default)]
    pub plays: BTreeMap<String, PathBuf>,
    /// The timer's period, seconds.
    #[serde(default = "default_interval")]
    pub interval: u64,
    /// The timer's random delay, seconds. systemd applies it
    /// (`RandomizedDelaySec`); the tick does not read it.
    #[serde(default = "default_jitter")]
    pub jitter: u64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Ansible {
    /// The `ops/ansible` tree on the machine; plays run from here.
    pub dir: PathBuf,
    /// The machine's own inventory.
    pub inventory: PathBuf,
    /// The `ansible-playbook` to run.
    #[serde(default = "default_playbook")]
    pub playbook: PathBuf,
}

fn default_interval() -> u64 {
    300
}
fn default_jitter() -> u64 {
    60
}
fn default_playbook() -> PathBuf {
    PathBuf::from("ansible-playbook")
}

impl Config {
    pub fn load(path: &Path) -> Result<Self> {
        let text = std::fs::read_to_string(path).map_err(|e| {
            goat_errors::coded(UNREADABLE_CONFIG, format!("{}: {e}", path.display()))
        })?;
        serde_yaml::from_str(&text).map_err(|e| {
            goat_errors::coded(UNREADABLE_CONFIG, format!("{}: {e}", path.display())).into()
        })
    }
}

/// What a tick takes from outside: the time and the signature check.
pub struct Deps<'a> {
    pub now: DateTime<Utc>,
    pub verify: Verify<'a>,
}

/// What one tick did.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Tick {
    /// Another tick holds the lock; nothing was read.
    Busy,
    /// Waiting after failed ticks; nothing was read.
    BackingOff { until: String },
    /// The intent was refused and a `refused` line written.
    Refused(String),
    /// The intent was refused as on the tick before; nothing written.
    RefusedAgain(String),
    /// The serial last applied; nothing run or written.
    AlreadyApplied(u64),
    /// Every play finished and an `applied` line was written.
    Applied(u64),
    /// A play did not finish and a `failed` line was written.
    Failed(String),
}

impl Tick {
    pub fn exit_code(&self) -> i32 {
        match self {
            Tick::Failed(_) => 1,
            _ => 0,
        }
    }
}

impl std::fmt::Display for Tick {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Tick::Busy => write!(f, "another tick is running; nothing read"),
            Tick::BackingOff { until } => {
                write!(
                    f,
                    "backing off after failed ticks until {until}; nothing read"
                )
            }
            Tick::Refused(d) => write!(f, "refused: {d}"),
            Tick::RefusedAgain(d) => write!(f, "refused as before: {d}"),
            Tick::AlreadyApplied(s) => write!(f, "serial {s} is already applied"),
            Tick::Applied(s) => write!(f, "applied serial {s}"),
            Tick::Failed(d) => write!(f, "failed: {d}"),
        }
    }
}

/// The count of consecutive failed ticks, kept in the state directory.
#[derive(Debug, Default, Serialize, Deserialize)]
struct Failures {
    count: u32,
    last: String,
}

/// The catalog code an error carries, when it carries one.
pub fn code_of(e: &anyhow::Error) -> Option<&str> {
    e.downcast_ref::<goat_errors::Coded>()
        .map(|c| c.code.as_str())
}

/// An error as the agent prints it: `<code>: <message>`.
pub fn render(e: &anyhow::Error) -> String {
    match code_of(e) {
        Some(code) => format!("{code}: {e:#}"),
        None => format!("{e:#}"),
    }
}

fn ts(now: DateTime<Utc>) -> String {
    now.to_rfc3339_opts(SecondsFormat::Secs, true)
}

fn state_error(path: &Path, e: impl std::fmt::Display) -> anyhow::Error {
    goat_errors::coded(UNREADABLE_CONFIG, format!("{}: {e}", path.display())).into()
}

fn refusal_code(r: &Refusal) -> &'static str {
    match r {
        Refusal::Unverified(_) => REFUSED_UNVERIFIED,
        Refusal::Malformed(_) => REFUSED_MALFORMED,
        Refusal::OtherGoatnet { .. } => REFUSED_OTHER_GOATNET,
        Refusal::NotAMember { .. } => REFUSED_NOT_A_MEMBER,
        Refusal::Older { .. } => REFUSED_OLDER,
    }
}

/// One tick. `Err` when the state directory, the source or the CA key cannot
/// be read; the status file is not written then.
pub fn tick(cfg: &Config, deps: &Deps<'_>) -> Result<Tick> {
    tick_with(cfg, deps, STATUS_CAP_BYTES, STATUS_KEEP_LINES)
}

fn tick_with(cfg: &Config, deps: &Deps<'_>, cap: u64, keep: usize) -> Result<Tick> {
    let state = &cfg.state_dir;
    if !state.is_dir() {
        return Err(state_error(state, "the state directory does not exist"));
    }
    let lock_path = state.join("lock");
    let lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(&lock_path)
        .map_err(|e| state_error(&lock_path, e))?;
    match lock.try_lock() {
        Ok(()) => {}
        Err(std::fs::TryLockError::WouldBlock) => return Ok(Tick::Busy),
        Err(std::fs::TryLockError::Error(e)) => return Err(state_error(&lock_path, e)),
    }
    let out = locked_tick(cfg, deps, cap, keep);
    // Unlocked explicitly: a lock belongs to the open file, which a child the
    // tick started may still share.
    let _ = lock.unlock();
    out
}

fn locked_tick(cfg: &Config, deps: &Deps<'_>, cap: u64, keep: usize) -> Result<Tick> {
    let state = &cfg.state_dir;
    let failures_path = state.join("failures.json");
    let failures: Failures = match std::fs::read_to_string(&failures_path) {
        Ok(t) => serde_json::from_str(&t).map_err(|e| state_error(&failures_path, e))?,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Failures::default(),
        Err(e) => return Err(state_error(&failures_path, e)),
    };
    if failures.count > 0 {
        let last = DateTime::parse_from_rfc3339(&failures.last)
            .map_err(|e| state_error(&failures_path, e))?
            .with_timezone(&Utc);
        let wait = cfg
            .interval
            .saturating_mul(1u64 << failures.count.min(16))
            .min(cfg.interval.saturating_mul(8));
        let until = last + Duration::seconds(wait as i64);
        if deps.now < until {
            return Ok(Tick::BackingOff { until: ts(until) });
        }
    }

    // (1) The serial last applied, from the machine's own status file.
    let status = state.join("status.jsonl");
    let lines = if status.exists() {
        cap_status(&status, cap, keep)?;
        read_status(&status).map_err(|e| state_error(&status, e))?
    } else {
        Vec::new()
    };
    let last = lines
        .iter()
        .rev()
        .find(|l| l.action == "applied")
        .map(|l| l.serial);

    // (2) The intent and its signature.
    let read_source = |name: &str| {
        let p = cfg.source.join(name);
        std::fs::read(&p).map_err(|e| {
            anyhow::Error::from(goat_errors::coded(
                UNREADABLE_SOURCE,
                format!("{}: {e}", p.display()),
            ))
        })
    };
    let raw = read_source("intent.json")?;
    let sig = String::from_utf8_lossy(&read_source("intent.json.sig")?).into_owned();
    let pem = std::fs::read_to_string(&cfg.ca_key).map_err(|e| state_error(&cfg.ca_key, e))?;

    // (3) The acceptance rule.
    let verdict = accept(
        &raw,
        &sig,
        &pem,
        &cfg.goatnet,
        last,
        &cfg.member,
        deps.verify,
    );
    let now = ts(deps.now);
    let a = match verdict {
        // (4) A refusal: one line per serial, code and detail; nothing runs.
        Err(r) => {
            let (code, detail) = (refusal_code(&r), r.to_string());
            let serial = match r {
                Refusal::Older { serial, .. } => serial,
                _ => 0,
            };
            let again = lines.last().is_some_and(|l| {
                l.action == "refused" && l.serial == serial && l.code == code && l.detail == detail
            });
            if again {
                return Ok(Tick::RefusedAgain(detail));
            }
            let line = StatusLine::refused(&now, &cfg.goatnet, &cfg.member, serial, code, &detail);
            append(&status, &line)?;
            return Ok(Tick::Refused(detail));
        }
        // (5) The serial already applied: nothing.
        Ok(Verdict::AlreadyApplied(a)) => return Ok(Tick::AlreadyApplied(a.serial)),
        Ok(Verdict::Apply(a)) => a,
    };

    // (6) Each component's play, in name order; the first failure stops the tick.
    for (component, reference) in &a.components {
        if let Err(detail) = run_play(cfg, &a.vars, component, reference) {
            let line = StatusLine::failed(&now, &cfg.member, &a, PLAY_FAILED, &detail);
            append(&status, &line)?;
            let f = Failures {
                count: failures.count + 1,
                last: now.clone(),
            };
            std::fs::write(&failures_path, serde_json::to_string(&f)?)
                .map_err(|e| state_error(&failures_path, e))?;
            return Ok(Tick::Failed(detail));
        }
    }
    append(&status, &StatusLine::applied(&now, &cfg.member, &a))?;
    if failures.count > 0 {
        std::fs::remove_file(&failures_path).map_err(|e| state_error(&failures_path, e))?;
    }
    Ok(Tick::Applied(a.serial))
}

/// The play's `-e` argument for one component: `{"<var>": "<reference>"}` as
/// JSON, so ansible-playbook reads the reference as one value whatever it
/// holds; in `<var>=<reference>` form it would split on whitespace and read
/// further variables. A `var` that is not an identifier (letters, digits and
/// `_`, not starting with a digit) is refused.
fn extra_vars(component: &str, var: &str, reference: &str) -> std::result::Result<String, String> {
    let identifier = var
        .chars()
        .next()
        .is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
        && var.chars().all(|c| c.is_ascii_alphanumeric() || c == '_');
    if !identifier {
        return Err(format!(
            "{component}: the intent's play variable {var:?} is not an identifier"
        ));
    }
    Ok(serde_json::json!({ var: reference }).to_string())
}

/// Runs one component's deploy play against this machine. `Err` carries the
/// line's detail: the component, the exit status and the play's last lines.
fn run_play(
    cfg: &Config,
    vars: &BTreeMap<String, String>,
    component: &str,
    reference: &str,
) -> std::result::Result<(), String> {
    let play = cfg
        .plays
        .get(component)
        .ok_or_else(|| format!("{component}: the configuration names no play for it"))?;
    let var = vars
        .get(component)
        .ok_or_else(|| format!("{component}: the intent names no play variable for it"))?;
    let extra = extra_vars(component, var, reference)?;
    let out = Command::new(&cfg.ansible.playbook)
        .current_dir(&cfg.ansible.dir)
        .arg("-i")
        .arg(&cfg.ansible.inventory)
        .arg("--limit")
        .arg(&cfg.machine)
        .arg("--connection")
        .arg("local")
        .arg(play)
        .arg("-e")
        .arg(extra)
        .output()
        .map_err(|e| {
            format!(
                "{component}: {} did not run: {e}",
                cfg.ansible.playbook.display()
            )
        })?;
    if out.status.success() {
        return Ok(());
    }
    let text =
        String::from_utf8_lossy(&out.stdout).into_owned() + &String::from_utf8_lossy(&out.stderr);
    let tail: Vec<&str> = text.lines().rev().take(5).collect();
    let tail: Vec<&str> = tail.into_iter().rev().collect();
    Err(format!(
        "{component}: {} exited {}: {}",
        play.display(),
        out.status
            .code()
            .map(|c| c.to_string())
            .unwrap_or_else(|| "on a signal".into()),
        tail.join(" | ")
    ))
}

fn append(status: &Path, line: &StatusLine) -> Result<()> {
    let mut f = OpenOptions::new()
        .create(true)
        .append(true)
        .open(status)
        .map_err(|e| state_error(status, e))?;
    writeln!(f, "{}", serde_json::to_string(line)?).map_err(|e| state_error(status, e))?;
    Ok(())
}

/// Over `cap` bytes, rewrites the status file to the newest `applied` line and
/// the newest `keep` lines, through a new file renamed over the old one.
fn cap_status(status: &Path, cap: u64, keep: usize) -> Result<()> {
    let size = std::fs::metadata(status)
        .map_err(|e| state_error(status, e))?
        .len();
    if size <= cap {
        return Ok(());
    }
    let parsed = read_status(status).map_err(|e| state_error(status, e))?;
    let start = parsed.len().saturating_sub(keep);
    let mut kept: Vec<&StatusLine> = Vec::new();
    if let Some(applied) = parsed[..start].iter().rev().find(|l| l.action == "applied") {
        if !parsed[start..].iter().any(|l| l.action == "applied") {
            kept.push(applied);
        }
    }
    kept.extend(parsed[start..].iter());
    let tmp = status.with_extension("jsonl.new");
    {
        let mut f = File::create(&tmp).map_err(|e| state_error(&tmp, e))?;
        for l in kept {
            writeln!(f, "{}", serde_json::to_string(l)?).map_err(|e| state_error(&tmp, e))?;
        }
        f.sync_all().map_err(|e| state_error(&tmp, e))?;
    }
    std::fs::rename(&tmp, status).map_err(|e| state_error(status, e))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use goat_pull::Verification;
    use std::os::unix::fs::PermissionsExt;

    const NEW: &str = "ghcr.io/o/portal:v2@sha256:2222";
    const RELAY: &str = "ghcr.io/o/relay:v1@sha256:3333";

    fn verified(_: &[u8], _: &[u8], _: &str) -> Verification {
        Verification::Verified
    }

    /// A fixture check: only the signature "good" verifies.
    fn good_only(_: &[u8], sig: &[u8], _: &str) -> Verification {
        if sig == b"good" {
            Verification::Verified
        } else {
            Verification::Failed
        }
    }

    fn b64(s: &[u8]) -> String {
        use base64::Engine;
        base64::engine::general_purpose::STANDARD.encode(s)
    }

    fn at(secs: i64) -> DateTime<Utc> {
        DateTime::parse_from_rfc3339("2026-12-09T00:00:00Z")
            .unwrap()
            .with_timezone(&Utc)
            + Duration::seconds(secs)
    }

    /// The stand-in ansible-playbook, written once for every test (a file
    /// written while another test starts a process can fail to run with
    /// "text file busy"). Run from a world's `ansible` directory, it records
    /// its arguments in the world's `args` and exits with the status in its
    /// `exit` (0 when absent).
    fn stand_in() -> PathBuf {
        static STAND_IN: std::sync::OnceLock<PathBuf> = std::sync::OnceLock::new();
        STAND_IN
            .get_or_init(|| {
                let dir = std::env::temp_dir()
                    .join(format!("goat-pull-agent-tests-{}", std::process::id()));
                std::fs::create_dir_all(&dir).unwrap();
                let p = dir.join("ansible-playbook");
                std::fs::write(
                    &p,
                    "#!/bin/sh\necho \"$@\" >> ../args\necho play output line\nexit $(cat ../exit 2>/dev/null || echo 0)\n",
                )
                .unwrap();
                std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o755)).unwrap();
                p
            })
            .clone()
    }

    /// A machine core1 of dev_core in goatnet dev, with the stand-in
    /// ansible-playbook.
    struct World {
        t: tempfile::TempDir,
        cfg: Config,
    }

    impl World {
        fn new() -> Self {
            let t = tempfile::tempdir().unwrap();
            let p = t.path();
            for d in ["source", "state", "ansible"] {
                std::fs::create_dir(p.join(d)).unwrap();
            }
            std::fs::write(
                p.join("ca.pem"),
                "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n",
            )
            .unwrap();
            let stand_in = stand_in();
            let cfg: Config = serde_yaml::from_str(&format!(
                "goatnet: dev\nmember: dev_core\nmachine: core1\nca_key: {p}/ca.pem\nsource: {p}/source\nstate_dir: {p}/state\nansible: {{dir: {p}/ansible, inventory: {p}/ansible/inventory.yml, playbook: {s}}}\nplays: {{portal: portal-deploy.yml, relay: relay-deploy.yml}}\ninterval: 300\njitter: 60\n",
                p = p.display(),
                s = stand_in.display()
            ))
            .unwrap();
            World { t, cfg }
        }

        fn publish(&self, serial: u64, goatnet: &str, sig: &[u8]) {
            let doc = serde_json::json!({
                "format": "goat-intent-v1",
                "goatnet": goatnet,
                "members": ["dev_core", "dev_obs"],
                "serial": serial,
                "content_hash": format!("sha256:{serial:064}"),
                "components": [
                    {"name": "relay", "var": "relay_image",
                     "members": {"dev_core": {"state": "resolved", "value": RELAY}}},
                    {"name": "portal", "var": "portal_image",
                     "members": {"dev_core": {"state": "resolved", "value": NEW},
                                 "dev_obs": {"state": "absent"}}}
                ]
            });
            let src = self.t.path().join("source");
            std::fs::write(src.join("intent.json"), serde_json::to_vec(&doc).unwrap()).unwrap();
            std::fs::write(src.join("intent.json.sig"), b64(sig)).unwrap();
        }

        fn tick(&self, now: i64, verify: Verify<'_>) -> Tick {
            tick(
                &self.cfg,
                &Deps {
                    now: at(now),
                    verify,
                },
            )
            .unwrap()
        }

        fn args(&self) -> Vec<String> {
            std::fs::read_to_string(self.t.path().join("args"))
                .unwrap_or_default()
                .lines()
                .map(String::from)
                .collect()
        }

        fn lines(&self) -> Vec<StatusLine> {
            let p = self.t.path().join("state/status.jsonl");
            if p.exists() {
                read_status(&p).unwrap()
            } else {
                Vec::new()
            }
        }

        fn play_exits(&self, code: i32) {
            std::fs::write(self.t.path().join("exit"), code.to_string()).unwrap();
        }
    }

    /// A reference with whitespace, `=` or quotes reaches the play as one
    /// value; a play variable that is not an identifier is refused.
    #[test]
    fn the_play_variable_is_passed_as_one_json_value() {
        let reference = "ghcr.io/o/portal:v2 other_var=1 \"x\"";
        let extra = extra_vars("portal", "portal_image", reference).unwrap();
        let parsed: BTreeMap<String, String> = serde_json::from_str(&extra).unwrap();
        assert_eq!(
            parsed,
            BTreeMap::from([("portal_image".to_string(), reference.to_string())])
        );
        for var in ["", "1st", "portal image", "a=b", "@file", "x-y"] {
            let e = extra_vars("portal", var, NEW).unwrap_err();
            assert!(e.contains("is not an identifier"), "{var:?}: {e}");
        }
        assert!(extra_vars("portal", "_portal_image2", NEW).is_ok());
    }

    /// What the unit's journal says of a tick that read an intent it may apply.
    #[test]
    fn an_applied_a_repeated_and_a_failed_tick_each_name_what_happened() {
        assert_eq!(Tick::Applied(7).to_string(), "applied serial 7");
        assert_eq!(
            Tick::AlreadyApplied(7).to_string(),
            "serial 7 is already applied"
        );
        let failed = Tick::Failed("portal: exit 2".into());
        assert_eq!(failed.to_string(), "failed: portal: exit 2");
        assert_eq!(failed.exit_code(), 1);
    }

    #[test]
    fn a_new_serial_runs_each_component_s_play_and_writes_applied() {
        let w = World::new();
        w.publish(7, "dev", b"good");
        assert_eq!(w.tick(0, &good_only), Tick::Applied(7));
        let inv = w.t.path().join("ansible/inventory.yml");
        assert_eq!(
            w.args(),
            vec![
                format!("-i {} --limit core1 --connection local portal-deploy.yml -e {{\"portal_image\":\"{NEW}\"}}", inv.display()),
                format!("-i {} --limit core1 --connection local relay-deploy.yml -e {{\"relay_image\":\"{RELAY}\"}}", inv.display()),
            ]
        );
        let lines = w.lines();
        assert_eq!(lines.len(), 1);
        assert_eq!((lines[0].action.as_str(), lines[0].serial), ("applied", 7));
        assert_eq!(lines[0].components["portal"], NEW);
    }

    #[test]
    fn the_same_serial_again_runs_nothing_and_writes_nothing() {
        let w = World::new();
        w.publish(7, "dev", b"good");
        w.tick(0, &good_only);
        assert_eq!(w.tick(300, &good_only), Tick::AlreadyApplied(7));
        assert_eq!(w.args().len(), 2, "no play ran on the second tick");
        assert_eq!(w.lines().len(), 1);
    }

    #[test]
    fn each_refusal_writes_refused_and_runs_no_play() {
        let unavailable = |_: &[u8], _: &[u8], _: &str| Verification::Unavailable("none".into());
        let w = World::new();
        w.publish(7, "dev", b"good");
        w.tick(0, &good_only);
        // Older: serial 6 after 7 was applied.
        w.publish(6, "dev", b"good");
        assert!(matches!(w.tick(300, &good_only), Tick::Refused(_)));
        // Unverified (failed), Unverified (unavailable), OtherGoatnet.
        w.publish(8, "dev", b"bad");
        assert!(matches!(w.tick(600, &good_only), Tick::Refused(_)));
        w.publish(8, "dev", b"good");
        assert!(matches!(w.tick(900, &unavailable), Tick::Refused(_)));
        w.publish(8, "prod", b"good");
        assert!(matches!(w.tick(1200, &good_only), Tick::Refused(_)));
        // NotAMember: the machine's group is not listed.
        let mut other = World::new();
        other.cfg.member = "dev_edge".into();
        other.publish(8, "dev", b"good");
        assert!(matches!(other.tick(0, &good_only), Tick::Refused(_)));
        // Malformed: signed, not an intent.
        std::fs::write(w.t.path().join("source/intent.json"), b"{\"format\":\"x\"}").unwrap();
        std::fs::write(w.t.path().join("source/intent.json.sig"), b64(b"good")).unwrap();
        assert!(matches!(w.tick(1500, &good_only), Tick::Refused(_)));

        let codes: Vec<(String, u64)> = w.lines()[1..]
            .iter()
            .map(|l| {
                assert_eq!(l.action, "refused");
                (l.code.clone(), l.serial)
            })
            .collect();
        assert_eq!(
            codes,
            vec![
                (REFUSED_OLDER.into(), 6),
                (REFUSED_UNVERIFIED.into(), 0),
                (REFUSED_UNVERIFIED.into(), 0),
                (REFUSED_OTHER_GOATNET.into(), 0),
                (REFUSED_MALFORMED.into(), 0),
            ]
        );
        assert_eq!(other.lines()[0].code, REFUSED_NOT_A_MEMBER);
        assert_eq!(w.args().len(), 2, "only the first, applied, tick ran plays");
        assert!(other.args().is_empty());
        // The newest applied line is still serial 7.
        let applied: Vec<u64> = w
            .lines()
            .iter()
            .filter(|l| l.action == "applied")
            .map(|l| l.serial)
            .collect();
        assert_eq!(applied, vec![7]);
    }

    #[test]
    fn the_same_refusal_on_every_tick_writes_one_line() {
        let w = World::new();
        w.publish(7, "prod", b"good");
        assert!(matches!(w.tick(0, &good_only), Tick::Refused(_)));
        assert!(matches!(w.tick(300, &good_only), Tick::RefusedAgain(_)));
        assert!(matches!(w.tick(600, &good_only), Tick::RefusedAgain(_)));
        assert_eq!(w.lines().len(), 1);
        // Another code appends a line.
        w.publish(7, "dev", b"bad");
        assert!(matches!(w.tick(900, &good_only), Tick::Refused(_)));
        assert_eq!(w.lines().len(), 2);
    }

    #[test]
    fn a_failed_play_writes_failed_and_the_next_tick_runs_again() {
        let w = World::new();
        w.publish(7, "dev", b"good");
        w.play_exits(2);
        let Tick::Failed(d) = w.tick(0, &good_only) else {
            panic!("not failed")
        };
        assert!(d.starts_with("portal: portal-deploy.yml exited 2"), "{d}");
        assert!(d.contains("play output line"), "{d}");
        let l = w.lines();
        assert_eq!(
            (l[0].action.as_str(), l[0].code.as_str(), l[0].serial),
            ("failed", PLAY_FAILED, 7)
        );
        assert_eq!(w.args().len(), 1, "the first failure stops the tick");
        // After the back-off, the next tick runs the whole intent again.
        w.play_exits(0);
        assert_eq!(w.tick(600, &good_only), Tick::Applied(7));
        assert_eq!(w.args().len(), 3);
        assert_eq!(Tick::Failed(String::new()).exit_code(), 1);
    }

    #[test]
    fn failures_back_off_and_an_applied_line_resets_them() {
        let w = World::new();
        w.publish(7, "dev", b"good");
        w.play_exits(1);
        // 1 failure: wait 600 s; 2: 1200 s; 3 and on: 2400 s (8 × interval).
        assert!(matches!(w.tick(0, &good_only), Tick::Failed(_)));
        assert!(matches!(w.tick(599, &good_only), Tick::BackingOff { .. }));
        assert!(matches!(w.tick(600, &good_only), Tick::Failed(_)));
        assert!(matches!(
            w.tick(600 + 1199, &good_only),
            Tick::BackingOff { .. }
        ));
        assert!(matches!(w.tick(1800, &good_only), Tick::Failed(_)));
        assert!(matches!(
            w.tick(1800 + 2399, &good_only),
            Tick::BackingOff { .. }
        ));
        assert!(matches!(w.tick(4200, &good_only), Tick::Failed(_)));
        assert!(matches!(
            w.tick(4200 + 2399, &good_only),
            Tick::BackingOff { .. }
        ));
        w.play_exits(0);
        assert_eq!(w.tick(6600, &good_only), Tick::Applied(7));
        assert!(!w.t.path().join("state/failures.json").exists());
        // A refusal does not count as a failure.
        w.publish(8, "prod", b"good");
        assert!(matches!(w.tick(6601, &good_only), Tick::Refused(_)));
        assert!(!w.t.path().join("state/failures.json").exists());
        let _ = verified;
    }

    #[test]
    fn a_second_tick_while_one_runs_exits_without_reading() {
        let w = World::new();
        w.publish(7, "dev", b"good");
        let held = File::create(w.t.path().join("state/lock")).unwrap();
        held.lock().unwrap();
        // No source read: an unreadable source would be an error.
        std::fs::remove_file(w.t.path().join("source/intent.json")).unwrap();
        assert_eq!(w.tick(0, &good_only), Tick::Busy);
        drop(held);
        assert!(w.lines().is_empty());
    }

    #[test]
    fn an_unreadable_configuration_or_source_is_coded() {
        let w = World::new();
        let missing = w.t.path().join("no-such.yaml");
        let e = Config::load(&missing).unwrap_err();
        assert_eq!(code_of(&e), Some(UNREADABLE_CONFIG), "{e}");
        std::fs::write(&missing, "goatnet: dev\nunknown: 1\n").unwrap();
        let e = Config::load(&missing).unwrap_err();
        assert_eq!(code_of(&e), Some(UNREADABLE_CONFIG), "{e}");
        // No intent at the source: coded, and nothing written.
        let e = tick(
            &w.cfg,
            &Deps {
                now: at(0),
                verify: &good_only,
            },
        )
        .unwrap_err();
        assert_eq!(code_of(&e), Some(UNREADABLE_SOURCE), "{e}");
        assert!(w.lines().is_empty());
        // No state directory.
        let mut gone = w.cfg.clone();
        gone.state_dir = w.t.path().join("no-state");
        let e = tick(
            &gone,
            &Deps {
                now: at(0),
                verify: &good_only,
            },
        )
        .unwrap_err();
        assert_eq!(code_of(&e), Some(UNREADABLE_CONFIG), "{e}");
    }

    #[test]
    fn a_status_file_over_its_cap_keeps_the_newest_applied_line() {
        let w = World::new();
        w.publish(7, "dev", b"good");
        w.tick(0, &good_only);
        // Fill the file with distinct refusals after the applied line.
        let status = w.t.path().join("state/status.jsonl");
        for n in 0..50u64 {
            let l = StatusLine::refused(
                "2026-12-09T00:00:00Z",
                "dev",
                "dev_core",
                100 + n,
                REFUSED_OLDER,
                "x",
            );
            append(&status, &l).unwrap();
        }
        let before = std::fs::metadata(&status).unwrap().len();
        w.publish(7, "dev", b"good");
        let t = tick_with(
            &w.cfg,
            &Deps {
                now: at(300),
                verify: &good_only,
            },
            before - 1,
            10,
        )
        .unwrap();
        assert_eq!(
            t,
            Tick::AlreadyApplied(7),
            "the newest applied line is still read"
        );
        let lines = w.lines();
        assert_eq!(lines.len(), 11);
        assert_eq!((lines[0].action.as_str(), lines[0].serial), ("applied", 7));
        assert_eq!(lines[1].serial, 140);
        assert_eq!(lines[10].serial, 149);
        assert!(!w.t.path().join("state/status.jsonl.new").exists());
    }
}
