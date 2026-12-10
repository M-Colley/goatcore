//! `join-node --and <node>=<address>`: several machines of one site in one run
//! (item 10 of #1569; docs/design/goatbuilder-run-graph.md, "Machine-type
//! builds"). Sequential mode joins them one after another, each whole. Maximum
//! speed joins them side by side, each machine a leg that runs its phases in
//! order as its own `goatbuilder join-node` process with its own log, and a
//! phase that writes something the machines share runs for one machine at a
//! time:
//!
//! - phase 10 writes the site's mesh account (a setup key minted where the
//!   NetBird database is) and the checkout's mesh inventory and group_vars;
//! - phase 13 of a core machine writes the founder's replication set.
//!
//! A leg that fails stops there; the other legs go on to their end, and the run
//! names each failed machine, its phase and its log.

use std::collections::BTreeMap;
use std::sync::{Arc, Mutex};

/// The shared thing a phase of a machine of `class` writes, when it writes one
/// the machines of a run share: phases holding the same token never overlap.
pub(crate) fn shared_token(phase: u32, class: &str) -> Option<&'static str> {
    match (phase, class) {
        (10, _) => Some("mesh-account-and-inventory"),
        (13, "core") => Some("founder-replication-set"),
        _ => None,
    }
}

/// One machine's outcome: the last phase it ran, and the exit of that phase.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Leg {
    pub node: String,
    pub last: u32,
    pub exit: i32,
}

/// Run every machine's phases `from..=to`, each machine a leg on its own
/// thread, through `run(node, phase) -> exit`. A phase whose `shared_token` is
/// held by another leg waits for it. The legs are reported in the order given.
pub(crate) fn run_legs<F>(nodes: &[String], class: &str, from: u32, to: u32, run: F) -> Vec<Leg>
where
    F: Fn(&str, u32) -> i32 + Sync,
{
    let locks: BTreeMap<&'static str, Arc<Mutex<()>>> = (from..=to)
        .filter_map(|p| shared_token(p, class))
        .map(|t| (t, Arc::new(Mutex::new(()))))
        .collect();
    let run = &run;
    let locks = &locks;
    std::thread::scope(|sc| {
        let handles: Vec<_> = nodes
            .iter()
            .map(|node| {
                sc.spawn(move || {
                    let mut last = from;
                    for phase in from..=to {
                        last = phase;
                        let lock = shared_token(phase, class).and_then(|t| locks.get(t));
                        let _held = lock.map(|l| l.lock().unwrap_or_else(|e| e.into_inner()));
                        let exit = run(node, phase);
                        if exit != 0 {
                            return Leg {
                                node: node.clone(),
                                last,
                                exit,
                            };
                        }
                    }
                    Leg {
                        node: node.clone(),
                        last,
                        exit: 0,
                    }
                })
            })
            .collect();
        handles
            .into_iter()
            .map(|h| {
                h.join().unwrap_or(Leg {
                    node: String::new(),
                    last: 0,
                    exit: 1,
                })
            })
            .collect()
    })
}

/// `--and <node>=<address>` as a pair, refused when it is not one.
pub(crate) fn parse_and(v: &str) -> Result<(String, String), String> {
    match v.split_once('=') {
        Some((n, a))
            if !n.is_empty()
                && !a.is_empty()
                && !n.contains(char::is_whitespace)
                && !a.contains(char::is_whitespace) =>
        {
            Ok((n.to_string(), a.to_string()))
        }
        _ => Err(format!(
            "--and takes <node>=<address>, such as zagros-b-core-2=192.0.2.31, not {v:?}"
        )),
    }
}

/// Join `machines` (each a node and its address) of one site in one run, in the
/// mode `o` names; `o.node` and `o.address` are ignored. Sequential and a dry
/// run join each machine whole, one after another, in this process. Maximum
/// speed runs each machine as a leg (`run_legs`), each phase a `goatbuilder
/// join-node` child of this binary, its output in
/// `<state dir>/join-node-<site>-<node>-leg.log`.
pub(crate) fn join_many(
    repo: &std::path::Path,
    o: &crate::joinnode::Options,
    machines: &[(String, String)],
) -> anyhow::Result<crate::Report> {
    let row = |name: &str, detail: String| crate::Check {
        name: name.into(),
        ok: true,
        detail,
        fix: None,
    };
    let mut checks = vec![row(
        "banner",
        format!(
            "join-node: {} machines of {} in one run, mode {}: {}",
            machines.len(),
            o.site,
            if o.parallel {
                "max-speed"
            } else {
                "sequential"
            },
            machines
                .iter()
                .map(|m| m.0.as_str())
                .collect::<Vec<_>>()
                .join(", ")
        ),
    )];
    if !o.parallel || o.dry_run {
        let mut exit = crate::EXIT_OK;
        for (node, address) in machines {
            checks.push(row(
                "machine",
                format!("=== machine {node} ({address}) ==="),
            ));
            let r = crate::joinnode::join_node(
                repo,
                &crate::joinnode::Options {
                    node: node.as_str(),
                    address: Some(address.as_str()),
                    ..*o
                },
            )?;
            checks.extend(r.checks);
            if r.exit != crate::EXIT_OK {
                exit = r.exit;
                checks.push(crate::Check {
                    name: "failed".into(),
                    ok: false,
                    detail: format!(
                        "!! machine {node} failed; the machines after it were not joined"
                    ),
                    fix: Some(
                        "fix it, then run again: a joined machine's phases are idempotent".into(),
                    ),
                });
                break;
            }
        }
        let mut rep = crate::Report::new("join-node", checks, exit);
        rep.exit = exit;
        return Ok(rep);
    }
    let exe = std::env::current_exe()?;
    let state = crate::settings::state_dir_abs(repo);
    std::fs::create_dir_all(&state).ok();
    let log_of = |node: &str| format!("{}/join-node-{}-{node}-leg.log", state, o.site);
    let address_of: BTreeMap<&str, &str> = machines
        .iter()
        .map(|(n, a)| (n.as_str(), a.as_str()))
        .collect();
    let nodes: Vec<String> = machines.iter().map(|m| m.0.clone()).collect();
    checks.push(row(
        "graph",
        format!(
            "legs: {} side by side; phase 10 for one machine at a time{}",
            nodes.join(" | "),
            if o.class == "core" {
                ", and phase 13"
            } else {
                ""
            }
        ),
    ));
    let legs = run_legs(
        &nodes,
        o.class,
        o.from.max(1),
        o.to.min(15),
        |node, phase| {
            let log = log_of(node);
            let Ok(f) = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(&log)
            else {
                return 1;
            };
            let Ok(f2) = f.try_clone() else { return 1 };
            let mut c = crate::runner::Cmd::new(&exe);
            c.arg("-C")
                .arg(repo)
                .arg("--yes")
                .arg("join-node")
                .arg(o.env)
                .args([
                    "--site",
                    o.site,
                    "--node",
                    node,
                    "--class",
                    o.class,
                    "--address",
                    address_of[node],
                    "--via",
                    o.via,
                    "--mode",
                    "sequential",
                ])
                .args(["--from", &phase.to_string(), "--to", &phase.to_string()]);
            if !o.ack.is_empty() {
                c.args(["--ack", o.ack]);
            }
            if let Some(v) = o.pass_var {
                c.args(["--pass-var", v]);
            }
            c.stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::from(f))
                .stderr(std::process::Stdio::from(f2));
            c.status().ok().and_then(|s| s.code()).unwrap_or(1)
        },
    );
    let mut exit = crate::EXIT_OK;
    for l in &legs {
        if l.exit == 0 {
            checks.push(row(
                "machine",
                format!(
                    "{} joined, phases {} to {} (log: {})",
                    l.node,
                    o.from.max(1),
                    l.last,
                    log_of(&l.node)
                ),
            ));
        } else {
            exit = 1;
            checks.push(crate::Check { name: "failed".into(), ok: false, detail: format!("!! machine {} failed at phase {} (exit {}; full log: {})", l.node, l.last, l.exit, log_of(&l.node)), fix: Some(format!("fix the cause the log names, then: goatbuilder join-node {} --site {} --node {} --class {} --address {} --from {}", o.env, o.site, l.node, o.class, address_of[l.node.as_str()], l.last)) });
        }
    }
    let mut rep = crate::Report::new("join-node", checks, exit);
    rep.exit = exit;
    Ok(rep)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, Instant};

    /// The phases that write what the machines share are declared: the mesh
    /// account and inventory at 10, a core machine's replication set at 13.
    #[test]
    fn the_shared_writers_are_declared() {
        assert_eq!(shared_token(10, "obs"), Some("mesh-account-and-inventory"));
        assert_eq!(shared_token(13, "core"), Some("founder-replication-set"));
        assert_eq!(shared_token(13, "obs"), None);
        assert!((1..=15)
            .filter(|p| *p != 10 && *p != 13)
            .all(|p| shared_token(p, "core").is_none()));
    }

    /// Two legs run side by side, except where a phase writes what they share:
    /// there one waits for the other.
    #[test]
    fn legs_overlap_except_on_a_shared_writer() {
        let spans: Mutex<Vec<(String, u32, Instant, Instant)>> = Mutex::new(Vec::new());
        let nodes = vec!["a".to_string(), "b".to_string()];
        let legs = run_legs(&nodes, "core", 9, 11, |node, phase| {
            let t0 = Instant::now();
            std::thread::sleep(Duration::from_millis(150));
            spans
                .lock()
                .unwrap()
                .push((node.to_string(), phase, t0, Instant::now()));
            0
        });
        assert_eq!(
            legs,
            vec![
                Leg {
                    node: "a".into(),
                    last: 11,
                    exit: 0
                },
                Leg {
                    node: "b".into(),
                    last: 11,
                    exit: 0
                }
            ]
        );
        let s = spans.into_inner().unwrap();
        let span = |n: &str, p: u32| {
            s.iter()
                .find(|x| x.0 == n && x.1 == p)
                .map(|x| (x.2, x.3))
                .unwrap()
        };
        let overlap = |x: (Instant, Instant), y: (Instant, Instant)| x.0 < y.1 && y.0 < x.1;
        assert!(
            overlap(span("a", 9), span("b", 9)),
            "phase 9 runs side by side"
        );
        assert!(
            !overlap(span("a", 10), span("b", 10)),
            "phase 10 writes the mesh account: one at a time"
        );
    }

    /// A leg that fails stops at its phase; the other goes on.
    #[test]
    fn a_failed_leg_stops_and_the_other_goes_on() {
        let nodes = vec!["a".to_string(), "b".to_string()];
        let legs = run_legs(&nodes, "obs", 1, 5, |node, phase| {
            if node == "a" && phase == 3 {
                4
            } else {
                0
            }
        });
        assert_eq!(
            legs,
            vec![
                Leg {
                    node: "a".into(),
                    last: 3,
                    exit: 4
                },
                Leg {
                    node: "b".into(),
                    last: 5,
                    exit: 0
                }
            ]
        );
    }

    #[test]
    fn and_takes_a_node_and_its_address() {
        assert_eq!(
            parse_and("b-core-2=192.0.2.31").unwrap(),
            ("b-core-2".to_string(), "192.0.2.31".to_string())
        );
        for bad in ["b-core-2", "=192.0.2.31", "b-core-2=", "b core=192.0.2.1"] {
            assert!(parse_and(bad).is_err(), "{bad}");
        }
    }
}
