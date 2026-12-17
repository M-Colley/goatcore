//! Controlled exercises (docs/design/endpoint-detection.md, "Controlled
//! exercises"; ADR 1338 amendment 1): the run manifest, the tag each scenario
//! carries on each host, the run's window, and the checks the site's verifier
//! makes before it admits a run.
//!
//! The manifest is signed by the person who starts the run, with their own key
//! (`ssh-keygen -Y sign -n goat-edr-exercise`). The verifier admits a manifest
//! only when the signature verifies against a key on the goatnet's starters list
//! for the principal the manifest names, the window is at most
//! [`MAX_WINDOW_SECS`] long, has not ended and starts at most
//! [`MAX_START_AHEAD_SECS`] (five minutes) after the verifier's clock, and the
//! run id is new. The signed
//! bytes are the manifest exactly as sent. The verifier parses them to learn the
//! starter, checks the signature over those same bytes for that starter, and acts
//! on nothing else in the manifest until the signature verifies.

use std::collections::BTreeSet;
use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use anyhow::{bail, Context, Result};
use hmac::{Hmac, KeyInit, Mac};
use serde::{Deserialize, Serialize};
use sha2::Sha256;

/// The `ssh-keygen -Y` namespace a manifest signature is made in. A signature
/// made for any other purpose does not verify here.
pub const NAMESPACE: &str = "goat-edr-exercise";

/// The manifest's schema name.
pub const MANIFEST_SCHEMA: &str = "goat.edr.exercise.manifest/v1";

/// The longest window a run may have: two runs of the hourly `suid_bin` query
/// and five minutes for the hops after the sensor.
pub const MAX_WINDOW_SECS: i64 = 125 * 60;

/// How far ahead of the verifier's clock a window may start. The runner
/// starts the window when the starter signs, so a later start is the clock
/// difference between the starter's workstation and the monitoring host, never
/// a run planned for later: a manifest signed now for a window far ahead would
/// otherwise be admitted now and use up its run id.
pub const MAX_START_AHEAD_SECS: i64 = 5 * 60;

/// The time a scenario allows for the hops after the sensor: the goat event,
/// the finding, the series and the page.
pub const HOP_ALLOWANCE_SECS: i64 = 5 * 60;

/// Every tag starts with this, so `goat-edr` can find one in a command line,
/// a path or a user name without knowing the run.
pub const TAG_PREFIX: &str = "goatx-";

/// Hex digits after [`TAG_PREFIX`]: 16 bytes of the HMAC.
const TAG_HEX_LEN: usize = 32;

/// One scenario on one host.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Assignment {
    pub host: String,
    pub scenario: String,
}

/// A run's manifest. It exists in the starter's session and, for the window,
/// in the verifier; never in a repository or on an exercised host.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    pub schema: String,
    pub run_id: String,
    /// 32 random bytes as 64 lowercase hex digits. The key of every tag.
    pub nonce: String,
    /// The starter's principal on the starters list (`allowed_signers`).
    pub starter: String,
    /// Each host with each scenario it runs. A scenario a host cannot see is
    /// left out by the runner before signing.
    pub assignments: Vec<Assignment>,
    /// The window, Unix seconds, start inclusive and end exclusive.
    pub start: i64,
    pub end: i64,
}

fn is_lower_hex(s: &str) -> bool {
    s.bytes()
        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn unhex(s: &str) -> Result<Vec<u8>> {
    if !s.len().is_multiple_of(2) || !is_lower_hex(s) {
        bail!("not lowercase hex");
    }
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).context("not hex"))
        .collect()
}

/// A host name or scenario id as a manifest may carry it: letters, digits,
/// `.`, `_` and `-`, 1 to 253 bytes.
fn is_name(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 253
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

/// 32 bytes from `/dev/urandom` for a run's nonce. No fallback: a run without
/// a random nonce is not started.
pub fn new_nonce() -> Result<[u8; 32]> {
    let mut n = [0u8; 32];
    File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut n))
        .context("read 32 bytes from /dev/urandom for the run's nonce")?;
    Ok(n)
}

impl Manifest {
    /// A manifest for a new run. The assignments are sorted and must be
    /// distinct; [`Manifest::check`] states the rest.
    pub fn new(
        run_id: &str,
        nonce: &[u8; 32],
        starter: &str,
        mut assignments: Vec<Assignment>,
        start: i64,
        end: i64,
    ) -> Result<Self> {
        assignments.sort();
        let m = Manifest {
            schema: MANIFEST_SCHEMA.to_string(),
            run_id: run_id.to_string(),
            nonce: hex(nonce),
            starter: starter.to_string(),
            assignments,
            start,
            end,
        };
        m.check_shape()?;
        Ok(m)
    }

    /// The bytes the starter signs and the verifier receives.
    pub fn to_bytes(&self) -> Result<Vec<u8>> {
        let mut b = serde_json::to_vec(self)?;
        b.push(b'\n');
        Ok(b)
    }

    /// The manifest in `bytes`, with its shape checked. The signature is
    /// checked separately, over the same bytes: [`admit`].
    pub fn from_bytes(bytes: &[u8]) -> Result<Self> {
        let m: Manifest = serde_json::from_slice(bytes).context("manifest is not valid JSON")?;
        m.check_shape()?;
        Ok(m)
    }

    fn check_shape(&self) -> Result<()> {
        if self.schema != MANIFEST_SCHEMA {
            bail!("manifest schema {:?}, want {MANIFEST_SCHEMA}", self.schema);
        }
        if !is_name(&self.run_id) {
            bail!("run id {:?} is not a name", self.run_id);
        }
        if self.nonce.len() != 64 || !is_lower_hex(&self.nonce) {
            bail!("nonce is not 64 lowercase hex digits");
        }
        if self.starter.is_empty() || self.starter.chars().any(char::is_whitespace) {
            bail!("starter principal is empty or holds white space");
        }
        if self.assignments.is_empty() {
            bail!("manifest names no host and scenario");
        }
        let mut seen = BTreeSet::new();
        for a in &self.assignments {
            if !is_name(&a.host) || !is_name(&a.scenario) {
                bail!(
                    "assignment {}/{} is not a host and scenario name",
                    a.host,
                    a.scenario
                );
            }
            if !seen.insert(a) {
                bail!("assignment {}/{} appears twice", a.host, a.scenario);
            }
        }
        if self.end <= self.start {
            bail!("window ends before it starts");
        }
        // checked_sub: start and end come from a received manifest, so their
        // difference can exceed i64.
        match self.end.checked_sub(self.start) {
            Some(len) if len <= MAX_WINDOW_SECS => {}
            Some(len) => bail!("window of {len} s is longer than the {MAX_WINDOW_SECS} s cap"),
            None => bail!("window is longer than the {MAX_WINDOW_SECS} s cap"),
        }
        Ok(())
    }

    fn nonce_bytes(&self) -> Result<[u8; 32]> {
        let v = unhex(&self.nonce)?;
        v.try_into()
            .map_err(|_| anyhow::anyhow!("nonce is not 32 bytes"))
    }

    /// The tag for one of this run's assignments.
    pub fn tag_for(&self, a: &Assignment) -> Result<String> {
        Ok(tag(
            &self.nonce_bytes()?,
            &self.run_id,
            &a.host,
            &a.scenario,
        ))
    }

    /// The assignment on `host` whose tag is `t`, if one is.
    pub fn assignment_for_tag(&self, host: &str, t: &str) -> Result<Option<&Assignment>> {
        let nonce = self.nonce_bytes()?;
        for a in self.assignments.iter().filter(|a| a.host == host) {
            let want = tag(&nonce, &self.run_id, &a.host, &a.scenario);
            if constant_time_eq(want.as_bytes(), t.as_bytes()) {
                return Ok(Some(a));
            }
        }
        Ok(None)
    }
}

fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// The tag a scenario carries on a host in a run: `goatx-` and the first 16
/// bytes of HMAC-SHA-256, keyed with the run's nonce, over the run id, the
/// host and the scenario, each preceded by its length as four big-endian
/// bytes so no two inputs share an encoding.
pub fn tag(nonce: &[u8; 32], run_id: &str, host: &str, scenario: &str) -> String {
    let mut mac =
        <Hmac<Sha256> as KeyInit>::new_from_slice(nonce).expect("HMAC takes any key length");
    for part in [run_id, host, scenario] {
        mac.update(&(part.len() as u32).to_be_bytes());
        mac.update(part.as_bytes());
    }
    let out = mac.finalize().into_bytes();
    format!("{TAG_PREFIX}{}", hex(&out[..TAG_HEX_LEN / 2]))
}

/// The first tag-shaped value in `s`: `goatx-` and exactly 32 lowercase hex
/// digits, not followed by another hex digit. It says nothing about whether
/// the tag verifies; only the verifier, which holds the nonce, can check that.
pub fn find_tag(s: &str) -> Option<&str> {
    let b = s.as_bytes();
    let mut from = 0;
    while let Some(i) = s[from..].find(TAG_PREFIX).map(|i| i + from) {
        let start = i + TAG_PREFIX.len();
        let end = start + TAG_HEX_LEN;
        if end <= b.len()
            && b[start..end]
                .iter()
                .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(c))
            && !b.get(end).is_some_and(|c| c.is_ascii_hexdigit())
        {
            return Some(&s[i..end]);
        }
        from = start;
    }
    None
}

/// How long a scenario keeps its act before the sensor can have seen it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Hold {
    /// Falco and auditd record the act as it happens; the act lasts this long.
    Fixed { secs: i64 },
    /// An osquery scenario keeps its change until the query's next run, then
    /// reverts it, which shows at the run after: two intervals of the query on
    /// the host's pack.
    UntilNextRun { interval_secs: i64 },
}

impl Hold {
    /// The window this scenario needs, hops after the sensor included. Refused
    /// when a hold is negative, a query interval is not above zero, or the sum
    /// does not fit in an `i64`.
    pub fn needs_secs(self) -> Result<i64> {
        let act = match self {
            Hold::Fixed { secs } if secs >= 0 => Some(secs),
            Hold::UntilNextRun { interval_secs } if interval_secs > 0 => {
                interval_secs.checked_mul(2)
            }
            _ => bail!("{self:?}: a hold is never negative and a query interval is above zero"),
        };
        act.and_then(|s| s.checked_add(HOP_ALLOWANCE_SECS))
            .with_context(|| format!("{self:?} is longer than any window"))
    }
}

/// The window a run needs: the longest of its scenarios' needs. Refused when
/// that is longer than [`MAX_WINDOW_SECS`] or no scenario is given.
pub fn window_secs(holds: &[Hold]) -> Result<i64> {
    let need = holds
        .iter()
        .map(|h| h.needs_secs())
        .collect::<Result<Vec<_>>>()?
        .into_iter()
        .max()
        .context("no scenario to size a window for")?;
    if need > MAX_WINDOW_SECS {
        bail!("the scenarios need a {need} s window; the cap is {MAX_WINDOW_SECS} s");
    }
    Ok(need)
}

/// The run ids the verifier has admitted, one per line in a file it alone
/// writes. A run id is admitted once.
pub struct RunLedger {
    path: PathBuf,
}

impl RunLedger {
    pub fn new(path: impl Into<PathBuf>) -> Self {
        RunLedger { path: path.into() }
    }

    /// Records `run_id` when the ledger does not hold it yet, and says whether
    /// it did. An exclusive lock on the ledger file spans the read and the
    /// append, so of two admissions of one run id, in this process or another,
    /// only one records it. An id is recorded with its newline in one write and
    /// counts as admitted only once that write is synced, so a last line without
    /// its newline is a write cut short, never an admission: it is cut off, not
    /// read as an id, before the new id is written. The ledger's directory is
    /// synced before anything is read or written, so a ledger this claim
    /// created is still found by its name after a crash and no id in it can be
    /// admitted again; a ledger whose directory cannot be synced admits nothing
    /// and consumes no id.
    fn claim(&self, run_id: &str) -> Result<bool> {
        let ctx = || format!("ledger {}", self.path.display());
        let mut f = OpenOptions::new()
            .read(true)
            .append(true)
            .create(true)
            .open(&self.path)
            .with_context(ctx)?;
        f.lock().with_context(ctx)?;
        File::open(ledger_dir(&self.path))
            .and_then(|d| d.sync_all())
            .with_context(ctx)?;
        let mut held = String::new();
        f.read_to_string(&mut held).with_context(ctx)?;
        let whole = held.rfind('\n').map_or(0, |i| i + 1);
        if held[..whole].lines().any(|l| l == run_id) {
            return Ok(false);
        }
        if whole < held.len() {
            f.set_len(whole as u64).with_context(ctx)?;
        }
        f.write_all(format!("{run_id}\n").as_bytes())
            .and_then(|()| f.sync_all())
            .with_context(ctx)?;
        Ok(true)
    }
}

/// The directory that holds `path`'s entry: its parent, or the current
/// directory for a bare file name.
fn ledger_dir(path: &Path) -> &Path {
    match path.parent() {
        Some(p) if !p.as_os_str().is_empty() => p,
        _ => Path::new("."),
    }
}

/// Verifies `signature` (an `ssh-keygen -Y sign` signature file's text) over
/// `message` for `principal` in the [`NAMESPACE`] namespace, against the
/// starters list `allowed_signers`, with the system's `ssh-keygen`.
pub fn verify_signature(
    message: &[u8],
    signature: &Path,
    allowed_signers: &Path,
    principal: &str,
) -> Result<()> {
    let mut child = Command::new("ssh-keygen")
        .args(["-Y", "verify", "-n", NAMESPACE, "-I", principal, "-f"])
        .arg(allowed_signers)
        .arg("-s")
        .arg(signature)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .context("start ssh-keygen -Y verify")?;
    // ssh-keygen reads the signature file before stdin and can exit first;
    // the child is waited for whether or not the write succeeded.
    let sent = match child.stdin.take() {
        Some(mut stdin) => stdin.write_all(message),
        None => Err(std::io::Error::other("ssh-keygen has no stdin")),
    };
    let out = child.wait_with_output().context("wait for ssh-keygen")?;
    if !out.status.success() {
        bail!(
            "manifest signature does not verify for {principal}: {}",
            String::from_utf8_lossy(&out.stderr).trim()
        );
    }
    sent.context("send the manifest to ssh-keygen")
}

/// The verifier's admission of a run (design step 2): the signature over the
/// exact bytes received verifies for the manifest's starter against the
/// starters list, the manifest's shape and window are valid, the window has
/// not ended at `now` and starts at most [`MAX_START_AHEAD_SECS`] after it,
/// and the run id is new. On success the run id is
/// recorded, so the same manifest is never admitted twice.
pub fn admit(
    bytes: &[u8],
    signature: &Path,
    allowed_signers: &Path,
    ledger: &RunLedger,
    now: i64,
) -> Result<Manifest> {
    let m = Manifest::from_bytes(bytes)?;
    verify_signature(bytes, signature, allowed_signers, &m.starter)?;
    if m.end <= now {
        bail!("run {} window has ended", m.run_id);
    }
    if m.start.saturating_sub(now) > MAX_START_AHEAD_SECS {
        bail!(
            "run {} window starts {} s from now; at most {MAX_START_AHEAD_SECS} s ahead is admitted",
            m.run_id,
            m.start.saturating_sub(now)
        );
    }
    if !ledger.claim(&m.run_id)? {
        bail!("run {} was already admitted", m.run_id);
    }
    Ok(m)
}

#[cfg(test)]
mod tests {
    use super::*;

    const NONCE: [u8; 32] = [7u8; 32];

    fn a(host: &str, scenario: &str) -> Assignment {
        Assignment {
            host: host.into(),
            scenario: scenario.into(),
        }
    }

    fn manifest() -> Manifest {
        Manifest::new(
            "01JFRUN",
            &NONCE,
            "starter@example.org",
            vec![a("h2", "falco-shell"), a("h1", "osquery-config")],
            1_000,
            1_000 + 900,
        )
        .unwrap()
    }

    #[test]
    fn tag_has_the_documented_shape_and_differs_per_input() {
        let t = tag(&NONCE, "r", "h", "s");
        assert!(t.starts_with("goatx-") && t.len() == 6 + 32, "{t}");
        assert_eq!(find_tag(&t), Some(t.as_str()));
        assert_ne!(t, tag(&NONCE, "r", "h", "s2"));
        assert_ne!(t, tag(&NONCE, "r", "h2", "s"));
        assert_ne!(t, tag(&NONCE, "r2", "h", "s"));
        assert_ne!(t, tag(&[8u8; 32], "r", "h", "s"));
        // Length prefixes: moving a byte between fields changes the tag.
        assert_ne!(tag(&NONCE, "ab", "c", "s"), tag(&NONCE, "a", "bc", "s"));
    }

    #[test]
    fn tag_is_stable() {
        // A change to the encoding changes every tag; this pins it.
        let t = tag(&[0u8; 32], "run", "host", "scenario");
        let mut mac = <Hmac<Sha256> as KeyInit>::new_from_slice(&[0u8; 32]).unwrap();
        mac.update(b"\0\0\0\x03run\0\0\0\x04host\0\0\0\x08scenario");
        let want = hex(&mac.finalize().into_bytes()[..16]);
        assert_eq!(t, format!("goatx-{want}"));
    }

    #[test]
    fn finds_a_tag_in_a_command_line_path_or_user() {
        let t = tag(&NONCE, "r", "h", "s");
        assert_eq!(find_tag(&format!("sh -c true {t}")), Some(t.as_str()));
        assert_eq!(
            find_tag(&format!("/etc/goat-edr/x/{t}.conf")),
            Some(t.as_str())
        );
        assert_eq!(find_tag(&t), Some(t.as_str()));
        // A false start before the real one is skipped.
        assert_eq!(find_tag(&format!("goatx-zz {t}")), Some(t.as_str()));
    }

    #[test]
    fn rejects_values_that_are_not_tag_shaped() {
        let hex31 = "a".repeat(31);
        let hex33 = "a".repeat(33);
        let upper = "A".repeat(32);
        assert_eq!(find_tag(&format!("goatx-{hex31}")), None);
        assert_eq!(find_tag(&format!("goatx-{hex33}")), None);
        assert_eq!(find_tag(&format!("goatx-{upper}")), None);
        assert_eq!(find_tag("goatx-"), None);
        assert_eq!(find_tag("nothing here"), None);
    }

    #[test]
    fn manifest_round_trips_and_sorts_assignments() {
        let m = manifest();
        assert_eq!(m.assignments[0].host, "h1");
        let back = Manifest::from_bytes(&m.to_bytes().unwrap()).unwrap();
        assert_eq!(back, m);
    }

    #[test]
    fn manifest_maps_a_tag_back_to_its_assignment_on_its_host_only() {
        let m = manifest();
        let x = a("h1", "osquery-config");
        let t = m.tag_for(&x).unwrap();
        assert_eq!(m.assignment_for_tag("h1", &t).unwrap(), Some(&x));
        // The same tag on another host is not an exercise there.
        assert_eq!(m.assignment_for_tag("h2", &t).unwrap(), None);
        assert_eq!(m.assignment_for_tag("h1", "goatx-0000").unwrap(), None);
    }

    #[test]
    fn manifest_shape_is_checked() {
        let ok = |f: &dyn Fn(&mut Manifest)| {
            let mut m = manifest();
            f(&mut m);
            Manifest::from_bytes(&m.to_bytes().unwrap()).map(|_| ())
        };
        assert!(ok(&|_| {}).is_ok());
        assert!(ok(&|m| m.schema = "other".into()).is_err());
        assert!(ok(&|m| m.nonce = "ab".into()).is_err());
        assert!(ok(&|m| m.nonce = "G".repeat(64)).is_err());
        assert!(ok(&|m| m.run_id = "a b".into()).is_err());
        assert!(ok(&|m| m.starter = String::new()).is_err());
        assert!(ok(&|m| m.assignments.clear()).is_err());
        assert!(ok(&|m| m.assignments.push(m.assignments[0].clone())).is_err());
        assert!(ok(&|m| m.assignments[0].host = "h/1".into()).is_err());
        assert!(ok(&|m| m.end = m.start).is_err());
        assert!(ok(&|m| m.end = m.start + MAX_WINDOW_SECS).is_ok());
        assert!(ok(&|m| m.end = m.start + MAX_WINDOW_SECS + 1).is_err());
        assert!(ok(&|m| {
            m.start = i64::MIN;
            m.end = i64::MAX;
        })
        .is_err());
        let extra = br#"{"schema":"goat.edr.exercise.manifest/v1","run_id":"r","nonce":"","starter":"s","assignments":[],"start":0,"end":1,"x":1}"#;
        assert!(Manifest::from_bytes(extra).is_err());
    }

    #[test]
    fn window_matches_the_design_table() {
        let w = |i| window_secs(&[Hold::UntilNextRun { interval_secs: i }]).unwrap();
        assert_eq!(w(300), 15 * 60);
        assert_eq!(w(900), 35 * 60);
        assert_eq!(w(3600), 125 * 60);
        assert_eq!(
            window_secs(&[
                Hold::Fixed { secs: 60 },
                Hold::UntilNextRun { interval_secs: 300 }
            ])
            .unwrap(),
            15 * 60
        );
        assert!(window_secs(&[Hold::UntilNextRun {
            interval_secs: 3601
        }])
        .is_err());
        assert!(window_secs(&[]).is_err());
        // A hold that overflows or is negative is refused, never wrapped.
        for h in [
            Hold::UntilNextRun {
                interval_secs: i64::MAX,
            },
            Hold::UntilNextRun { interval_secs: 0 },
            Hold::UntilNextRun { interval_secs: -1 },
            Hold::Fixed { secs: i64::MAX },
            Hold::Fixed { secs: -301 },
        ] {
            assert!(window_secs(&[h]).is_err(), "{h:?}");
        }
    }

    #[test]
    fn a_run_id_is_claimed_once_across_ledgers_on_one_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("runs");
        let n = 16;
        let gate = std::sync::Arc::new(std::sync::Barrier::new(n));
        let claimed: usize = (0..n)
            .map(|_| {
                let (path, gate) = (path.clone(), gate.clone());
                std::thread::spawn(move || {
                    let ledger = RunLedger::new(path);
                    gate.wait();
                    ledger.claim("run-x").unwrap()
                })
            })
            .collect::<Vec<_>>()
            .into_iter()
            .map(|t| usize::from(t.join().unwrap()))
            .sum();
        assert_eq!(claimed, 1);
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "run-x\n");
        assert!(RunLedger::new(&path).claim("run-y").unwrap());
    }

    #[test]
    fn the_ledger_directory_is_its_parent_or_the_current_directory() {
        assert_eq!(
            ledger_dir(Path::new("/var/lib/x/runs")),
            Path::new("/var/lib/x")
        );
        assert_eq!(ledger_dir(Path::new("runs")), Path::new("."));
    }

    #[test]
    fn a_ledger_whose_directory_cannot_be_synced_admits_nothing_and_consumes_no_id() {
        use std::os::unix::fs::PermissionsExt;
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("runs");
        std::fs::write(&path, "").unwrap();
        // Search and write, but no read: the directory cannot be opened.
        std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o300)).unwrap();
        let openable = File::open(dir.path()).is_ok(); // true only for a privileged user
        let claimed = RunLedger::new(&path).claim("run-a");
        std::fs::set_permissions(dir.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        let held = std::fs::read_to_string(&path).unwrap();
        if openable {
            assert!(claimed.unwrap());
            assert_eq!(held, "run-a\n");
        } else {
            assert!(claimed.is_err());
            assert_eq!(held, "");
        }
    }

    #[test]
    fn a_last_line_without_its_newline_is_cut_off_and_never_a_claim() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("runs");
        // run-a was admitted; a write of run-b was cut short after "run-".
        std::fs::write(&path, "run-a\nrun-").unwrap();
        let ledger = RunLedger::new(&path);
        assert!(!ledger.claim("run-a").unwrap());
        // "run-" was never admitted, so a run with that id is.
        assert!(ledger.claim("run-").unwrap());
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "run-a\nrun-\n");
        std::fs::write(&path, "run-a\nrun-b").unwrap();
        assert!(ledger.claim("run-c").unwrap());
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "run-a\nrun-c\n");
        assert!(ledger.claim("run-b").unwrap());
        assert!(!ledger.claim("run-c").unwrap());
    }

    #[test]
    fn nonce_is_random() {
        assert_ne!(new_nonce().unwrap(), new_nonce().unwrap());
    }
}
