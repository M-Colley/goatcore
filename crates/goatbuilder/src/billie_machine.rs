//! Whether a Billie node runs what its sensors declare, read on the machine:
//! `doctor --target billie --site <site> --live`, for a type whose file lists
//! `checks: [billie]` (docs/design/goatbuilder-build-targets.md section 3.4).
//! One shell command over Ansible reads, as root because `billie verify` needs
//! it, and changes nothing on the machine; the judging is here. A fact that
//! could not be read is unknown, which is not a pass.
//!
//! Two rows per machine:
//! - `billie kids <machine>`: every kid a declared sensor names runs
//!   (`billie-kid-<kid>.service` active), else it fails. A kid that runs and
//!   that no sensor names is a warning, not a failure: the `billie` commands
//!   stay supported on their own (decided 23 Nov), so a person may have
//!   started it, and join-node never stops it.
//! - `billie verify <machine>`: the platform's own verification passes.

use std::collections::BTreeSet;
use std::path::Path;

use crate::push;
use crate::Check;

/// The name a type file lists in `checks:`.
pub(crate) const KEY: &str = "billie";

/// Where the platform's package puts its command (billie-platform-deploy.yml).
const BILLIE: &str = "/usr/local/bin/billie";

/// What is read: one `GBBI <what> <value...>` line per fact. systemctl's own
/// exit status is read beside its list, so a failed list is never "no kid". The verification's
/// output is not printed whole: only its exit and, when it fails, its last
/// failing line, cut to 200 characters; it has 240 s (VERIFY_SECONDS). The
/// command always exits 0, so that Ansible returns what was printed.
const READ: &str = concat!(
    "u=$(systemctl list-units --all --plain --no-legend --type=service 'billie-kid-*' 2>/dev/null); echo \"GBBI unitsrc $?\"; ",
    "echo \"GBBI units $(printf '%s\\n' \"$u\" | awk 'NF {print $1\"=\"$3}' | tr '\\n' ' ')\"; ",
    "if [ -x /usr/local/bin/billie ]; then o=$(timeout 240 /usr/local/bin/billie verify 2>&1); r=$?; echo \"GBBI verify $r\"; ",
    "if [ $r -ne 0 ]; then printf '%s\\n' \"$o\" | grep -E '^(fatal|failed):|\"msg\"|billie:' | tail -1 | cut -c1-200 | sed 's/^/GBBI why /'; fi; ",
    "else echo \"GBBI verify absent\"; fi; true"
);

/// Whether `node` is one host of `group`, as the inventory lists it, by a plain
/// name: what is passed to Ansible as its host pattern, and the root read runs
/// on every host a pattern matches (`all`, `*`, `a,b`, `a:b`, `!a`, a group).
pub(crate) fn one_host(node: &str, group: &str, hosts: &[String]) -> Result<(), String> {
    let plain = !node.is_empty()
        && node
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
        && !node.starts_with(['.', '-']);
    if plain && hosts.iter().any(|h| h == node) {
        return Ok(());
    }
    Err(format!(
        "{node:?} is not one host of inventory group [{group}], so nothing is read on it"
    ))
}

/// Seconds `billie verify` may take on the machine (the `timeout 240` in READ),
/// Ansible may take to connect, and the whole read may take.
const VERIFY_SECONDS: u64 = 240;
const CONNECT_SECONDS: u64 = 20;
const READ_SECONDS: u64 = 300;

/// The facts one machine printed, or why there are none.
fn read(repo: &Path, inv: &[String], node: &str) -> Result<String, String> {
    let mut args = inv.to_vec();
    // BatchMode: an unknown host key or a password prompt fails at once
    // (OpenSSH asks on the terminal, not on stdin); -T bounds the connection.
    args.extend([
        "-T".into(),
        CONNECT_SECONDS.to_string(),
        "--ssh-extra-args=-o BatchMode=yes".into(),
    ]);
    args.extend([
        node.to_string(),
        "-b".into(),
        "-m".into(),
        "shell".into(),
        "-a".into(),
        READ.into(),
    ]);
    let mut c = push::ansible_cmd(repo, "ansible", &args);
    c.stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::null());
    let child = c
        .spawn()
        .map_err(|e| format!("could not start ansible: {e}"))?;
    let out =
        crate::small_computer::with_deadline(child, std::time::Duration::from_secs(READ_SECONDS))
            .map_err(|e| format!("{e} (ansible did not answer within {READ_SECONDS} s)"))?;
    let text = String::from_utf8_lossy(&out).to_string();
    let first = text
        .lines()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("ansible answered nothing")
        .trim()
        .to_string();
    if !first.contains("| CHANGED") && !first.contains("| SUCCESS") {
        return Err(first.chars().take(160).collect());
    }
    Ok(text)
}

fn line(facts: &str, what: &str) -> Option<String> {
    facts.lines().map(str::trim).find_map(|l| {
        l.strip_prefix(&format!("GBBI {what}"))
            .filter(|r| r.is_empty() || r.starts_with(' '))
            .map(str::trim)
            .map(String::from)
    })
}

/// What the kids row says: Ok((passes, detail)), or Err when the units were not read.
pub(crate) fn judge_kids(
    facts: &str,
    declared: &BTreeSet<String>,
) -> Result<(bool, String), String> {
    match line(facts, "unitsrc").as_deref() {
        Some("0") => {}
        Some(rc) => return Err(format!("systemctl list-units failed on the machine (exit {rc}), so which kids run is not known")),
        None => return Err("systemctl list-units's exit status was not read".into()),
    }
    let units = line(facts, "units").ok_or("the billie-kid units were not read")?;
    // Each kid unit systemd knows, and whether it is active.
    let mut state: std::collections::BTreeMap<String, String> = Default::default();
    for u in units.split_whitespace() {
        let Some((unit, active)) = u.split_once('=') else {
            return Err(format!("the unit line {u:?} was not read"));
        };
        if let Some(kid) = unit
            .strip_prefix("billie-kid-")
            .and_then(|k| k.strip_suffix(".service"))
        {
            state.insert(kid.to_string(), active.to_string());
        }
    }
    let running: BTreeSet<String> = state
        .iter()
        .filter(|(_, a)| a.as_str() == "active")
        .map(|(k, _)| k.clone())
        .collect();
    let missing: Vec<String> = declared
        .iter()
        .filter(|k| !running.contains(*k))
        .map(|k| match state.get(k) {
            Some(a) => format!("{k} (billie-kid-{k}.service is {a})"),
            None => format!("{k} (billie-kid-{k}.service is not installed)"),
        })
        .collect();
    let extra: Vec<&String> = running.iter().filter(|k| !declared.contains(*k)).collect();
    let list = |v: &BTreeSet<String>| v.iter().cloned().collect::<Vec<_>>().join(", ");
    if !missing.is_empty() {
        return Ok((
            false,
            format!(
                "a declared sensor's kid does not run: {}",
                missing.join("; ")
            ),
        ));
    }
    let held = if declared.is_empty() {
        "no sensor is declared".to_string()
    } else {
        format!("each declared sensor's kid runs: {}", list(declared))
    };
    if extra.is_empty() {
        let none = if declared.is_empty() {
            ", and no kid runs"
        } else {
            ", and no other kid"
        };
        return Ok((true, format!("{held}{none}")));
    }
    let extra: Vec<String> = extra
        .iter()
        .map(|k| format!("{k} (billie-kid-{k}.service)"))
        .collect();
    Ok((
        true,
        format!(
            "warning: {held}; and a kid no sensor declares runs: {}. join-node neither starts nor stops it: the billie commands on the machine started it. Declare its sensor in billie_sensors, or stop it with `billie kid deactivate <kid>` on the machine",
            extra.join(", ")
        ),
    ))
}

/// What the verify row says: Ok((passes, detail)), or Err when it was not read.
pub(crate) fn judge_verify(facts: &str) -> Result<(bool, String), String> {
    let v = line(facts, "verify").ok_or("billie verify's result was not read")?;
    match v.as_str() {
        "absent" => Ok((false, format!("{BILLIE} is not on the machine: the platform is not installed"))),
        "124" => Err(format!("billie verify did not finish within {VERIFY_SECONDS} s")),
        "0" => Ok((true, "billie verify passes (identity, Podman, the health timer, the local Zenoh island and the translator)".into())),
        r if r.parse::<i32>().is_ok() => {
            let why = line(facts, "why").filter(|w| !w.is_empty()).unwrap_or_else(|| "it printed no failing line".into());
            Ok((false, format!("billie verify fails (exit {r}): {why}")))
        }
        r => Err(format!("billie verify's result {r:?} was not read")),
    }
}

/// The `--live` rows of one machine. `declared` is the kids its sensors name, or
/// why its declaration was not read; `unpinned` is why the platform has no pin
/// for its group, when it has none.
pub(crate) fn rows(
    repo: &Path,
    inv: &[String],
    node: &str,
    declared: Result<BTreeSet<String>, String>,
    unpinned: Option<&str>,
) -> Vec<Check> {
    let kids = format!("billie kids {node}");
    let verify = format!("billie verify {node}");
    let facts = read(repo, inv, node);
    let unknown = |name: &str, why: &str| Check {
        name: name.into(),
        ok: false,
        detail: format!("UNKNOWN — not read: {why}"),
        fix: None,
    };
    let kids_row = match (&facts, &declared) {
        (_, Err(why)) => Check { name: kids.clone(), ok: false, detail: format!("not judged: the machine's sensors are not read: {why}"), fix: Some("correct billie_sensors in the machine's host_vars, as the sensors row says".into()) },
        (Err(why), _) => unknown(&kids, why),
        (Ok(f), Ok(d)) => match judge_kids(f, d) {
            Ok((ok, detail)) => Check { name: kids.clone(), ok, detail, fix: (!ok).then(|| "run join-node phase 13 for the machine again: billie-kid-deploy.yml runs `billie kid install`, `billie kid configure` and `billie kid activate` for each declared sensor's kid; `billie kid status <kid>` and `billie kid logs <kid>` on the machine say why a kid stopped".into()) },
            Err(why) => unknown(&kids, &why),
        },
    };
    let verify_row = match (&facts, unpinned) {
        (Ok(f), Some(why)) if line(f, "verify").as_deref() == Some("absent") => Check { name: verify, ok: true, detail: format!("not checked: the platform is not installed, as declared: {why}"), fix: None },
        (Err(why), _) => unknown(&verify, why),
        (Ok(f), _) => match judge_verify(f) {
            Ok((ok, detail)) => Check { name: verify, ok, detail, fix: (!ok).then(|| "run join-node phase 13 for the machine again: billie-platform-deploy.yml runs `billie apply`, then `billie verify`; `billie verify` on the machine names the failing step".into()) },
            Err(why) => unknown(&verify, &why),
        },
    };
    vec![kids_row, verify_row]
}

#[cfg(test)]
mod tests {
    use super::*;

    const ONE: &str = "b-1 | CHANGED | rc=0 >>\nGBBI unitsrc 0\nGBBI units billie-kid-weather-station-bite.service=active \nGBBI verify 0\n";

    fn set(k: &[&str]) -> BTreeSet<String> {
        k.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn exactly_the_declared_kid_running_passes() {
        let (ok, d) = judge_kids(ONE, &set(&["weather-station-bite"])).unwrap();
        assert!(
            ok && d.contains("each declared sensor's kid runs: weather-station-bite")
                && !d.contains("warning"),
            "{d}"
        );
    }

    #[test]
    fn no_sensor_and_no_kid_passes() {
        let facts = "b-1 | CHANGED | rc=0 >>\nGBBI unitsrc 0\nGBBI units \nGBBI verify 0\n";
        let (ok, d) = judge_kids(facts, &set(&[])).unwrap();
        assert!(ok && d == "no sensor is declared, and no kid runs", "{d}");
    }

    #[test]
    fn a_declared_kid_that_does_not_run_fails() {
        for (facts, says) in [
            (
                ONE.replace("=active", "=failed"),
                "billie-kid-weather-station-bite.service is failed",
            ),
            (ONE.replace("=active", "=inactive"), "is inactive"),
            (
                "GBBI unitsrc 0\nGBBI units \n".to_string(),
                "is not installed",
            ),
        ] {
            let (ok, d) = judge_kids(&facts, &set(&["weather-station-bite"])).unwrap();
            assert!(!ok && d.contains(says), "{facts}: {d}");
        }
    }

    #[test]
    fn a_kid_no_sensor_declares_is_a_warning() {
        let (ok, d) = judge_kids(ONE, &set(&[])).unwrap();
        assert!(
            ok && d.starts_with("warning:")
                && d.contains("weather-station-bite (billie-kid-weather-station-bite.service)"),
            "{d}"
        );
        // A stopped undeclared kid is not running, so it is nothing to warn of.
        let (ok, d) = judge_kids(&ONE.replace("=active", "=inactive"), &set(&[])).unwrap();
        assert!(ok && !d.contains("warning"), "{d}");
    }

    #[test]
    fn other_units_are_not_kids() {
        let facts = "GBBI unitsrc 0\nGBBI units billie-health.service=active billie-kid-a.service=active billie-kid-a.socket=active \n";
        let (ok, d) = judge_kids(facts, &set(&["a"])).unwrap();
        assert!(ok && !d.contains("warning"), "{d}");
    }

    #[test]
    fn only_one_plain_host_of_the_group_is_read() {
        let hosts = vec!["b-1".to_string(), "b.2".to_string()];
        assert!(one_host("b-1", "g", &hosts).is_ok() && one_host("b.2", "g", &hosts).is_ok());
        for n in [
            "", "all", "*", "b-*", "b-1,b.2", "b-1:b.2", "!b-1", "b-1&b.2", "~b", "b[0]", "../b-1",
            "-b", "b-9",
        ] {
            assert!(one_host(n, "g", &hosts).is_err(), "{n}");
        }
    }

    #[test]
    fn verify_passes_fails_or_is_absent() {
        assert!(judge_verify(ONE).unwrap().0);
        let (ok, d) = judge_verify("GBBI verify 2\nGBBI why fatal: [localhost]: FAILED! => {\"msg\": \"health timer inactive\"}\n").unwrap();
        assert!(
            !ok && d.contains("exit 2") && d.contains("health timer inactive"),
            "{d}"
        );
        let (ok, d) = judge_verify("GBBI verify 1\n").unwrap();
        assert!(!ok && d.contains("printed no failing line"), "{d}");
        // timeout(1) ended it: the verification did not finish, which is not a verdict.
        assert!(judge_verify("GBBI verify 124\n")
            .unwrap_err()
            .contains("did not finish"));
        assert!(READ.contains(&format!("timeout {VERIFY_SECONDS} {BILLIE} verify")));
        let (ok, d) = judge_verify("GBBI verify absent\n").unwrap();
        assert!(!ok && d.contains("not installed"), "{d}");
    }

    #[test]
    fn a_fact_that_was_not_read_is_unknown_and_never_a_pass() {
        assert!(judge_kids("GBBI verify 0\n", &set(&[])).is_err());
        assert!(judge_kids("GBBI unitsrc 0\nGBBI units garbled\n", &set(&[])).is_err());
        assert!(judge_verify("GBBI units \n").is_err());
        assert!(judge_verify("GBBI verify maybe\n").is_err());
        // systemctl failed, or its status was not read: its empty list is not "no kid".
        for facts in [
            "GBBI unitsrc 1\nGBBI units \n",
            "GBBI units \n",
            "GBBI unitsrc x\nGBBI units \n",
        ] {
            assert!(judge_kids(facts, &set(&[])).is_err(), "{facts}");
            assert!(judge_kids(facts, &set(&["a"])).is_err(), "{facts}");
        }
        // "GBBI verifyx" is not the verify line.
        assert!(judge_verify("GBBI verifyx 0\n").is_err());
    }
}
