//! GB-373: a component whose state the primary carries to its streaming standby by
//! physical replication (fleet-pins `replicated_standby: true`). Its play ends on
//! the standby, so the standby has no ledger row of its own. Such a host counts as
//! converged only when, read live, its postgres-a is in recovery and streaming
//! from a host of the same group whose own ledger row names the pinned digest with
//! action=deploy. A promoted standby is not in recovery and needs a row of its own.
//!
//! deploy-component.sh judges the same way, in the same words
//! (ops/scripts/lib/standby_judge.py).

use std::collections::{HashMap, HashSet};

/// The live read, run on every host of the group (ansible -m shell, become): the
/// replication state postgres-a reports, and the host's own addresses.
pub const PROBE: &str = "echo GBSTANDBY $(docker exec postgres-a psql -U postgres -tAc \"SELECT pg_is_in_recovery()::text || ' ' || coalesce((SELECT status || ' ' || coalesce(sender_host, '-') FROM pg_stat_wal_receiver LIMIT 1), 'none -')\" 2>/dev/null || echo unread - -) ADDRS $(hostname -I 2>/dev/null)";

/// One standby host's verdict.
#[derive(Debug, PartialEq, Eq)]
pub struct Verdict {
    pub host: String,
    pub converged: bool,
    pub words: String,
}

struct Read {
    recovery: String,
    status: String,
    sender: String,
    addrs: Vec<String>,
}

fn host_of(line: &str) -> &str {
    line.split_whitespace().next().unwrap_or("")
}

/// Hosts whose newest row deployed the pin: its own `ref` names `digest` (a
/// `prior_ref` naming it is a move away from it) and action=deploy.
fn converged_hosts(rows: &str, digest: &str) -> HashSet<String> {
    rows.lines()
        .filter(|l| l.contains(digest))
        .filter_map(|l| {
            let row: serde_json::Value =
                serde_json::from_str(l.get(l.find('{')?..=l.rfind('}')?)?).ok()?;
            let deployed = row.get("action").and_then(|a| a.as_str()) == Some("deploy");
            let pinned = row
                .get("ref")
                .and_then(|r| r.as_str())
                .is_some_and(|r| r.ends_with(&format!("@{digest}")));
            (deployed && pinned).then(|| host_of(l).to_string())
        })
        .collect()
}

/// host -> its read, or None where the read failed.
fn probes(text: &str) -> HashMap<String, Option<Read>> {
    let mut out = HashMap::new();
    for line in text.lines() {
        let host = host_of(line);
        if host.is_empty() {
            continue;
        }
        let read = (!line.contains("| FAILED") && !line.contains("| UNREACHABLE"))
            .then(|| line.split_once("GBSTANDBY "))
            .flatten()
            .and_then(|(_, rest)| {
                let (state, addrs) = rest.split_once(" ADDRS").unwrap_or((rest, ""));
                let w: Vec<&str> = state.split_whitespace().collect();
                (w.len() == 3 && w[0] != "unread").then(|| Read {
                    recovery: w[0].into(),
                    status: w[1].into(),
                    sender: w[2].into(),
                    addrs: addrs.split_whitespace().map(String::from).collect(),
                })
            });
        out.insert(host.to_string(), read);
    }
    out
}

/// Judge each of `standbys` (hosts of `group` with no `ledger` row) from the
/// group's ledger tails and the group's [`PROBE`] output.
pub fn judge(
    ledger: &str,
    group: &str,
    digest: &str,
    standbys: &[String],
    rows: &str,
    probe: &str,
) -> Vec<Verdict> {
    let conv = converged_hosts(rows, digest);
    let read = probes(probe);
    standbys
        .iter()
        .map(|h| {
            let (converged, words) = match read.get(h).and_then(|r| r.as_ref()) {
                None => (false, format!("NOT converged — no {ledger} ledger row here, and whether postgres-a is a streaming standby could not be read")),
                Some(r) if r.recovery != "true" || r.status != "streaming" => (false, format!(
                    "NOT converged — no {ledger} ledger row here, and postgres-a is not a streaming standby (read live: {} {} {})",
                    r.recovery, r.status, r.sender
                )),
                Some(r) => {
                    let mut primaries: Vec<&String> = read
                        .iter()
                        .filter(|(o, q)| *o != h && q.as_ref().is_some_and(|q| q.addrs.contains(&r.sender)))
                        .map(|(o, _)| o)
                        .collect();
                    primaries.sort();
                    match primaries.first() {
                        None => (false, format!("NOT converged — no {ledger} ledger row here; postgres-a streams from {}, which is no host of {group}", r.sender)),
                        Some(p) if !conv.contains(*p) => (false, format!("NOT converged — no {ledger} ledger row here; postgres-a streams from {p} ({}), which is not converged on {digest}", r.sender)),
                        Some(p) => (true, format!("converged through its primary {p} — no {ledger} ledger row here; postgres-a is a streaming standby of {} (read live)", r.sender)),
                    }
                }
            };
            Verdict { host: h.clone(), converged, words }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const D: &str = "sha256:7e577e577e577e577e577e577e577e577e577e577e577e577e577e577e577e57";
    const A: &str = "zagros-core-a";
    const B: &str = "zagros-core-b";

    fn rows(a_digest: &str) -> String {
        format!("{A} | CHANGED | rc=0 | (stdout) {{\"ref\": \"hub-authority@{a_digest}\", \"action\": \"deploy\"}}\n{B} | CHANGED | rc=0 | (stdout) NO_LEDGER\n")
    }
    fn probe(b_state: &str) -> String {
        format!("{A} | CHANGED | rc=0 | (stdout) GBSTANDBY false none - ADDRS 10.20.0.11 100.64.1.11\n{B} | CHANGED | rc=0 | (stdout) GBSTANDBY {b_state} ADDRS 10.20.0.12\n")
    }
    fn one(rows: &str, probe: &str) -> Verdict {
        judge(
            "hub-authority",
            "zagros_dev_hosts",
            D,
            &[B.to_string()],
            rows,
            probe,
        )
        .pop()
        .unwrap()
    }

    /// A two-core site: B streams from a converged A, so B is converged through it.
    #[test]
    fn a_b_core_streaming_from_a_converged_core_a_is_converged() {
        let v = one(&rows(D), &probe("true streaming 10.20.0.11"));
        assert!(v.converged, "{}", v.words);
        assert_eq!(v.words, format!("converged through its primary {A} — no hub-authority ledger row here; postgres-a is a streaming standby of 10.20.0.11 (read live)"));
    }

    #[test]
    fn a_promoted_standby_with_no_row_is_not_converged() {
        let v = one(&rows(D), &probe("false none -"));
        assert!(!v.converged);
        assert_eq!(v.words, "NOT converged — no hub-authority ledger row here, and postgres-a is not a streaming standby (read live: false none -)");
    }

    #[test]
    fn a_standby_streaming_from_a_host_that_is_not_converged_is_not_converged() {
        let other = "sha256:0000000000000000000000000000000000000000000000000000000000000000";
        let v = one(&rows(other), &probe("true streaming 10.20.0.11"));
        assert!(!v.converged);
        assert_eq!(v.words, format!("NOT converged — no hub-authority ledger row here; postgres-a streams from {A} (10.20.0.11), which is not converged on {D}"));
    }

    /// A primary whose row names the pin only as its prior_ref moved away from it.
    #[test]
    fn a_primary_that_names_the_pin_only_as_its_prior_ref_is_not_converged() {
        let other = "sha256:0000000000000000000000000000000000000000000000000000000000000000";
        let rows = format!("{A} | CHANGED | rc=0 | (stdout) {{\"ref\": \"hub-authority@{other}\", \"prior_ref\": \"hub-authority@{D}\", \"action\": \"deploy\"}}\n{B} | CHANGED | rc=0 | (stdout) NO_LEDGER\n");
        let v = one(&rows, &probe("true streaming 10.20.0.11"));
        assert!(!v.converged, "{}", v.words);
    }

    #[test]
    fn a_standby_streaming_from_no_host_of_the_group_is_not_converged() {
        let v = one(&rows(D), &probe("true streaming 10.20.0.99"));
        assert!(!v.converged);
        assert_eq!(v.words, "NOT converged — no hub-authority ledger row here; postgres-a streams from 10.20.0.99, which is no host of zagros_dev_hosts");
    }

    #[test]
    fn a_standby_whose_read_failed_or_is_missing_is_not_converged() {
        for p in [
            format!("{A} | CHANGED | rc=0 | (stdout) GBSTANDBY false none - ADDRS 10.20.0.11\n{B} | FAILED | rc=1 | (stdout) \n"),
            format!("{A} | CHANGED | rc=0 | (stdout) GBSTANDBY false none - ADDRS 10.20.0.11\n{B} | CHANGED | rc=0 | (stdout) GBSTANDBY unread - - ADDRS 10.20.0.12\n"),
            String::new(),
        ] {
            let v = one(&rows(D), &p);
            assert!(!v.converged);
            assert_eq!(v.words, "NOT converged — no hub-authority ledger row here, and whether postgres-a is a streaming standby could not be read");
        }
    }

    /// The script reads the same thing (ops/scripts/lib/standby_judge.py).
    #[test]
    fn the_probe_is_the_scripts() {
        let script = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../ops/scripts/lib/standby_judge.py");
        let out = std::process::Command::new(crate::endstate::python())
            .arg(&script)
            .arg("--print-probe")
            .output()
            .expect("python3 runs ops/scripts/lib/standby_judge.py");
        assert_eq!(String::from_utf8_lossy(&out.stdout).trim_end(), PROBE);
    }
}
