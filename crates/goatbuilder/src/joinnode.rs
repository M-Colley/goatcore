//! `join-node`: one more machine of a class at a live site, declared →
//! converged → verified. This verb is the node-addition sequence (the
//! executed order, the joiner's three passes, "done means proven") as
//! numbered phases with their gates, with each step's trap in the phase text;
//! docs/tutorials/02-first-federated-node.md walks through it. `--dry-run` prints every phase and
//! command and runs nothing; `--from`/`--to` resume; every phase is idempotent.
//!
//!   0  GATE   the goatnet is ready to take this node (join-readiness.py, read-only:
//!             secrets incl. every peer's replicator password, core-pair declarations,
//!             the router leaf, room and dead replication state on every existing
//!             Spock site, free disk here; GB-501 to GB-507). `--from 1` skips it
//!   1  GATE   the node answers (over SSH at --address, or a phone over USB); stops only when it does not (GB-314)
//!   2  T      seed-ssh-key.sh — key auth + NOPASSWD sudo, password from an env var;
//!             skipped when `ssh -o BatchMode=yes <user>@<addr> sudo -n true` already
//!             passes (a box installed unattended with the key and NOPASSWD sudo)
//!   3  GATE   repo work done first: standup-config-preflight.py passes; then the
//!             node's clock, read-only (join-node-clock-check.py, GB-297)
//!   4  T      quiet apt on the node (mask the daily timers; unmasked at 14)
//!   5  A      mgmt-host-baseline.yml, narrowed to the node
//!   6  A      wireguard-kmod.yml, first pass — its wt0 check fails before
//!             enrolment (wt0 absent); expected, and the only failure let pass
//!   7  GATE   the goatnet CA this site trusts is the site's own, not the shared dev root
//!   8  GATE   the site declares mesh_enrollment_url, where its nodes enrol
//!   9  T      a joiner of a LAN founder: the founder's enrolment name, from its
//!             zone file, into the node's /etc/hosts.
//!      GATE   preflight-enrollment.sh on the node (clock, stale wt0, apex reach);
//!             no setup key is sent (--key-at-enrolment)
//!  10  A      mesh-enroll-host.yml: a single-use, one-hour key minted where the
//!             NetBird database is (a joiner: the founder's first host), with the
//!             groups that host's peer holds, handed to `netbird up` through a
//!             0600 file on the node; never on this machine. GATE: the kernel
//!             interface and `table ip netbird`, not "Connected". T: the mesh
//!             address into the checkout (standup-mesh-record.py --add-missing
//!             --no-mint: a node with no mesh inventory line gains one)
//!  11  A      wireguard-kmod.yml again — changed=0 proves the kmod took
//!  12  GATE   mesh_ip + the mesh inventory filled: preflight passes with no TBD_
//!             value (a comment naming TBD_ is not one)
//!  13  A      the class's converge: core (founder pass, or a joiner's three
//!             passes + the founder-side mirror, then signal federation: a
//!             gate on both sides' config, the relay pins and DNS, the token
//!             and proxy on each side, the routers, the relay pin, the
//!             delivery proof, then the site's data router), obs (the three obs legs; at
//!             a joiner site the utility leg is skipped — the pub/sub state of
//!             record stays with the founder), breakglass, network-jump
//!  14  T      unmask and start the apt timers, over the mesh: at the node's mesh address,
//!             the one phase 10 recorded (through an env door: at --address)
//!  15  GATE   acceptance: every applicable row PASS, from the new node's context
//!
//! A phone node (`--class phone --via usb`) differs in two phases: 1 is
//! attaching the phone by USB; 2 is T + GATE, phone-node-provision.sh preparing
//! the phone's Linux VM and then its integrity checks.
//!
//! `--via mesh` (default) reaches the goatnet's hosts over this machine's mesh
//! (`mgmt-hosts.ini` + `mgmt-hosts-mesh.ini`); `--via door` over its env door
//! (`mgmt-hosts.ini` + `doors-groupvars.ini`, docs/design/env-doors.md), for a
//! machine not on that goatnet's mesh. The two transports are never combined.
//!
//! `--class phone --via usb` (docs/design/phone-node.md; gate rows H3 to H5):
//! the node is the Linux VM on an Android phone and converges as a `core`
//! joiner. Until it has a mesh address (phases 1 to 11) it is reached over the
//! Android debug bridge on a USB cable: before the first phase the run writes
//! an SSH configuration and an Ansible inventory line for the node into the
//! state directory (phone-node-ssh.sh), so none is written by hand and
//! ~/.ssh/config is not read. From phase 12 it is reached at its mesh address,
//! as every other node, and the goatnet's other hosts over this machine's
//! mesh throughout. Phase 1 is attaching the phone; phase 2 prepares its VM
//! and refuses unless the integrity checks pass (phone-node-provision.sh);
//! the config preflight judges the site with the class's declarations
//! (`--class phone`, ops/ansible/group_vars/class_phone.yml).
//!
//! Status: built from the runbook; unmeasured on hardware (the runbook's own
//! run of is the record it transcribes).

use crate::runner::Cmd;
use std::path::Path;

use anyhow::Result;

use crate::config;
use crate::shared::{gv_first, gv_matches, ok as row};
use crate::standup::{sh_quote, sh_word};
use crate::targets::{self, TargetType, Targets, Values};
use crate::{Check, Report, EXIT_OK, EXIT_REFUSED};

mod converge;
mod declared_groups;
mod end_state;
mod execute;
mod facts;
mod hub;
mod key_service;
mod leaves;
mod mesh_dns;
mod not_run;
mod plan;
mod preflight;
mod reach;
mod signal_federation;
mod site_spire;
mod spire_agent;
mod spire_federation;

use converge::*;
use declared_groups::*;
pub(crate) use end_state::*;
use execute::*;
pub(crate) use facts::*;
pub(crate) use hub::*;
use key_service::*;
pub(crate) use leaves::*;
pub(crate) use mesh_dns::*;
use not_run::*;
pub(crate) use plan::*;
pub(crate) use preflight::*;
pub(crate) use reach::*;
pub(crate) use signal_federation::*;
use site_spire::*;
pub(crate) use spire_agent::*;
use spire_federation::*;

pub struct Options<'a> {
    pub env: &'a str,
    pub site: &'a str,
    pub node: &'a str,
    pub class: &'a str,
    pub address: Option<&'a str>,
    pub pass_var: Option<&'a str>,
    /// How this machine reaches the goatnet's hosts: `mesh` or `door`; `usb`
    /// for a phone node, over the Android debug bridge until it is enrolled.
    pub via: &'a str,
    pub from: u32,
    pub to: u32,
    pub dry_run: bool,
    /// Maximum-speed mode (`--mode max-speed`). join-node's graph
    /// (ops/goatbuilder/join-node-dag.yaml) is a chain until its edges are
    /// proved (item 10 of #1569), so both modes run today's order.
    pub parallel: bool,
    /// The view of the run's graph drawn before its first step.
    pub graph: crate::standup::GraphView,
    /// A site bundle (`goatbuilder bundle`): its images are loaded on the node
    /// before phase 13's plays, which then fetch only what the bundle lacked.
    pub bundle: Option<&'a std::path::Path>,
    /// Who accepts the risk of a listed service whose rollout is not cleanly
    /// reversible (ADR 1211): its deploy takes it, and its ledger row records it.
    pub ack: &'a str,
}

pub const VIAS: [&str; 3] = ["mesh", "door", "usb"];

#[derive(Debug)]
struct Phase {
    n: u32,
    kind: &'static str,
    label: String,
    cmd: String,
    /// Files in the checkout the phase may write, relative to it: the run
    /// names each one it changed in its summary and its run record.
    writes: Vec<String>,
}

/// Ansible's `bool` filter on a YAML value.
fn ansible_bool(v: &serde_yaml::Value) -> bool {
    match v {
        serde_yaml::Value::Bool(b) => *b,
        serde_yaml::Value::Number(n) => n.as_f64() == Some(1.0),
        serde_yaml::Value::String(s) => {
            matches!(s.to_ascii_lowercase().as_str(), "yes" | "on" | "1" | "true")
        }
        _ => false,
    }
}

/// A group's raw value of `key`, in the order Ansible merges the group's
/// files: `group_vars/<group>.yml`, then each file in `group_vars/<group>/` by
/// name, the last one setting it winning. Templated values are returned as
/// written.
fn group_raw(repo: &Path, group: &str, key: &str) -> Option<String> {
    let gv = repo.join("ops/ansible/group_vars");
    let mut files = vec![
        gv.join(format!("{group}.yml")),
        gv.join(format!("{group}.yaml")),
    ];
    if let Ok(rd) = std::fs::read_dir(gv.join(group)) {
        let mut more: Vec<_> = rd
            .filter_map(|e| e.ok().map(|e| e.path()))
            .filter(|p| p.extension().is_some_and(|x| x == "yml" || x == "yaml"))
            .collect();
        more.sort();
        files.extend(more);
    }
    files
        .iter()
        .rev()
        .filter_map(|f| std::fs::read_to_string(f).ok())
        .filter_map(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
        .find_map(|d| d.get(key).and_then(|v| v.as_str()).map(str::to_string))
}

/// A key's value as the group's files give it (the last file that sets it,
/// as `group_raw` reads), whatever its type.
pub(crate) fn group_value(repo: &Path, group: &str, key: &str) -> Option<serde_yaml::Value> {
    let gv = repo.join("ops/ansible/group_vars");
    let mut files = vec![
        gv.join(format!("{group}.yml")),
        gv.join(format!("{group}.yaml")),
    ];
    if let Ok(rd) = std::fs::read_dir(gv.join(group)) {
        let mut more: Vec<_> = rd
            .filter_map(|e| e.ok().map(|e| e.path()))
            .filter(|p| p.extension().is_some_and(|x| x == "yml" || x == "yaml"))
            .collect();
        more.sort();
        files.extend(more);
    }
    files
        .iter()
        .rev()
        .filter_map(|f| std::fs::read_to_string(f).ok())
        .filter_map(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
        .find_map(|d| d.get(key).cloned())
}

pub fn join_node(repo: &Path, o: &Options) -> Result<Report> {
    let bundle_line = match o.bundle {
        Some(b) => Some(crate::bundle::check_for(b, o.env, o.site)?),
        None => None,
    };
    declared(repo, o)?;
    let mut r = execute(repo, o)?;
    if let Some(line) = bundle_line {
        let at = r
            .checks
            .iter()
            .position(|c| c.name == "banner")
            .map_or(0, |i| i + 1);
        r.checks.insert(at, row("note", line));
    }
    Ok(r)
}

/// `join-node ... --reseed`: the node, already joined, seeded again from its
/// founder (crate::reseed). Only a node that replicates has a slot to lose.
pub fn reseed(repo: &Path, o: &Options) -> Result<Report> {
    if targets::load(repo)?
        .get(o.class)
        .is_some_and(|t| t.converges_as() != "core")
    {
        return Err(goat_errors::coded("GB-247", format!("--reseed is for a node that replicates (class core or phone); a {} node is not a Spock member and has no slot to lose", o.class)).into());
    }
    declared(repo, o)?;
    crate::reseed::execute(repo, o)
}

#[cfg(test)]
mod tests {
    /// The plan from phase 1 on: what each of these tests reads as the
    /// first phase is the first that touches the node; phase 0, the
    /// read-only goatnet readiness check, comes before it in every plan.
    pub(super) fn plan1(repo: &Path, o: &Options) -> Result<Vec<Phase>> {
        let mut ph = plan(repo, o)?;
        ph.retain(|p| p.n != 0);
        Ok(ph)
    }

    use super::*;
    use std::process::Command;

    pub(super) fn repo() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    /// C5 drill log: phase 13 died on `bash: line 1: OWNER_EMAIL: unbound
    /// variable`, with no catalogued error. A run now refuses before any phase,
    /// with GB-369, naming the first phase in range that reads a variable that
    /// is not set, and each such variable; a phase outside the range, or a
    /// manual one, is not read.
    #[test]
    fn a_phase_that_reads_an_unset_variable_is_refused_before_any_phase_runs() {
        let ph = |n: u32, kind: &'static str, cmd: &str| Phase {
            n,
            kind,
            label: format!("phase {n}"),
            cmd: cmd.into(),
            writes: vec![],
        };
        let phases = vec![
            ph(12, "AUTO", "echo ready"),
            ph(
                13,
                "AUTO",
                r#"ansible-playbook site-bootstrap.yml -e bootstrap_owner_email="$OWNER_EMAIL" -e t=$OTHER_TOKEN"#,
            ),
            ph(14, "MANUAL", r#"echo "$NOT_RUN_HERE""#),
        ];
        let none = |_: &str| None;
        let e = unset_variable_refusal(&phases, 0, 99, &none).expect("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-369"),
            "{e}"
        );
        let text = e.to_string();
        assert!(
            text.contains("phase 13")
                && text.contains("OWNER_EMAIL")
                && text.contains("OTHER_TOKEN"),
            "{text}"
        );
        assert!(
            !text.contains("NOT_RUN_HERE"),
            "a manual phase runs nothing: {text}"
        );
        assert!(
            text.contains("export OTHER_TOKEN=<value> OWNER_EMAIL=<value>")
                && text.contains("no phase has run"),
            "{text}"
        );
        assert!(
            unset_variable_refusal(&phases, 14, 99, &none).is_none(),
            "phase 13 is outside --from 14"
        );
        let set = |n: &str| (n == "OWNER_EMAIL" || n == "OTHER_TOKEN").then(|| "v".to_string());
        assert!(unset_variable_refusal(&phases, 0, 99, &set).is_none());

        // A joiner's real plan reads no variable as $NAME: its secrets reach
        // the plays through lookup("env") and with-secrets, so the check never
        // stops a joiner that a founder's OWNER_EMAIL would not stop.
        let t = joiner_checkout();
        for class in ["core", "obs"] {
            let plan = plan(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
            let reads: Vec<String> = plan
                .iter()
                .flat_map(|p| crate::envrefs::unset(&p.cmd, &none))
                .collect();
            assert!(reads.is_empty(), "{class}: {reads:?}");
        }
    }

    /// Gate rows C1/C5: the host baseline asserts a non-empty platform-admin
    /// roster about a hundred tasks in, after its upgrades. A run whose roster
    /// is empty is refused before phase 1 with GB-477, naming the variable and
    /// where it is read; a key, a group_vars or host_vars list, or a range
    /// without the baseline lets it run.
    #[test]
    fn an_empty_admin_roster_is_refused_before_any_phase_runs() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        std::fs::write(
            gv.join("all.yml"),
            "admin_authorized_keys: >-\n  {{ lookup('env', 'PLATFORM_ADMIN_SSH_PUBKEYS') }}\n",
        )
        .unwrap();
        for class in ["core", "obs"] {
            let ph = plan(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
            let none = |_: &str| None;
            let e = admin_roster_refusal(t.path(), &ph, 0, 99, &none).expect("refused");
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-477"),
                "{e}"
            );
            let text = e.to_string();
            assert!(
                text.starts_with("phase 5 (")
                    && text.contains("PLATFORM_ADMIN_SSH_PUBKEYS")
                    && text.contains("group_vars/all.yml")
                    && text.contains("No phase has run"),
                "{text}"
            );
            let blank = |_: &str| Some(" \n\n".to_string());
            assert!(
                admin_roster_refusal(t.path(), &ph, 0, 99, &blank).is_some(),
                "{class}: blank lines are no key"
            );
            let key = |n: &str| {
                (n == "PLATFORM_ADMIN_SSH_PUBKEYS")
                    .then(|| "ssh-ed25519 AAAAC3Nza admin@example.org\n".to_string())
            };
            assert!(
                admin_roster_refusal(t.path(), &ph, 0, 99, &key).is_none(),
                "{class}"
            );
            // An obs node converges with the baseline again in phase 13 (ops/goatbuilder/targets/obs.yaml)
            // when the run starts after phase 5: its own plan, as a --from 6 run makes.
            let ph6 = plan(
                t.path(),
                &Options {
                    from: 6,
                    ..opts("zagros-b", class, "zagros")
                },
            )
            .unwrap();
            let from6 = admin_roster_refusal(t.path(), &ph6, 6, 99, &none).map(|e| e.to_string());
            match class {
                "obs" => assert!(
                    from6
                        .as_deref()
                        .is_some_and(|t| t.starts_with("phase 13 (")),
                    "{from6:?}"
                ),
                _ => assert!(
                    from6.is_none(),
                    "{class}: the baseline is outside --from 6: {from6:?}"
                ),
            }
            assert!(
                admin_roster_refusal(t.path(), &ph, 0, 4, &none).is_none(),
                "{class}: the baseline is outside --to 4"
            );
        }
        // A list set in the site's own group_vars is the play's to judge.
        std::fs::write(
            gv.join("zagros_b_hosts/keys.yml"),
            "admin_authorized_keys:\n  - \"ssh-ed25519 AAAAC3Nza admin@example.org\"\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(admin_roster_refusal(t.path(), &ph, 0, 99, &|_: &str| None).is_none());
    }

    pub(super) fn opts<'a>(site: &'a str, class: &'a str, env: &'a str) -> Options<'a> {
        Options {
            ack: "",
            env,
            site,
            node: "node-x",
            class,
            address: None,
            pass_var: None,
            via: "mesh",
            from: 0,
            to: 99,
            dry_run: true,
            parallel: false,
            graph: crate::standup::GraphView::Main,
            bundle: None,
        }
    }

    /// An obs node joins its account's INFRA group and no other (ADR 1275),
    /// where before it was refused at phase 10 (GB-430): never the founder
    /// peer's groups, never P2P. The same checks as for any declared group:
    /// the taxonomy has INFRA and a rule declares PLATFORM-ADMIN reaching it,
    /// one way, which is how join-node reaches the node in phases 11 to 14.
    #[test]
    fn an_obs_node_joins_infra_and_no_other_group() {
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", "obs", "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0]
                    .cmd
                    .contains("GB-431: --class obs declares the NetBird groups INFRA")
                && ph[0]
                    .cmd
                    .contains("the taxonomy of zagros has no INFRA group"),
            "{}",
            ph[0].cmd
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
            "nothing minted"
        );
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        let matrix = |rule: &str| {
            std::fs::write(acl.join("netbird_acl_matrix.yml"), format!("netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {rule}\n")).unwrap()
        };
        // INFRA reaching PLATFORM-ADMIN is not the admin reaching the node.
        matrix("{name: out, sources: [INFRA], destinations: [PLATFORM-ADMIN], protocol: all, action: accept, bidirectional: false}");
        let ph = plan1(t.path(), &opts("zagros-b", "obs", "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0].cmd.contains(
                    "no rule of the rule intents of zagros declares PLATFORM-ADMIN reaching INFRA"
                ),
            "{}",
            ph[0].cmd
        );
        matrix("{name: in, sources: [PLATFORM-ADMIN], destinations: [INFRA], protocol: all, action: accept, bidirectional: false}");
        let ph = plan1(t.path(), &opts("zagros-b", "obs", "zagros")).unwrap();
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-43")), "{}", ph[0].cmd);
        let p10 = ph
            .iter()
            .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
            .expect("obs enrols");
        assert!(
            p10.cmd
                .contains("-e '{\"mesh_enroll_group_names\":[\"ZG-INFRA\"]}'"),
            "{}",
            p10.cmd
        );
        assert!(!ph.iter().any(|p| p.cmd.contains("mesh_enroll_groups_from_peer") || names(&t, &p.cmd, "P2P")), "never the founder peer's groups, never P2P");
        // At the founder's own site too, the same one group (an assembled tree
        // has the utility play a founder's obs node needs).
        std::fs::write(acl.join("utility-host-bootstrap.yml"), "---\n").unwrap();
        let ph = plan1(t.path(), &opts("zagros", "obs", "zagros")).unwrap();
        let p10 = ph
            .iter()
            .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
            .expect("a founder site's obs node enrols");
        assert!(
            p10.cmd.contains("[\"ZG-INFRA\"]") && !p10.cmd.contains("mesh_enroll_groups_from_peer"),
            "{}",
            p10.cmd
        );
    }

    /// A machine of a class with its own group (break-glass, network-jump, and
    /// every type file's class but core, phone and obs) takes none of the site's
    /// facts, so a run that enrols it is refused before anything runs (GB-460)
    /// when it does not resolve the NetBird client it enrols with, or its site,
    /// by which mesh-enroll-host.yml finds the goatnet's root on a LAN site.
    /// Each missing one is named; a public management certificate needs no site.
    #[test]
    fn a_class_with_its_own_group_needs_the_site_facts_its_enrolment_reads() {
        let t = joiner_checkout();
        let targets = targets::load(t.path()).unwrap();
        let bg = targets.require("breakglass").unwrap();
        let g = t
            .path()
            .join("ops/ansible/group_vars/zagros_breakglass_hosts");
        std::fs::create_dir_all(&g).unwrap();
        std::fs::write(g.join("vars.yml"), "breakglass_oob_interface: oob0\n").unwrap();
        let o = opts("zagros", "breakglass", "zagros");
        let e = class_site_facts(t.path(), bg, &o)
            .unwrap()
            .expect("refused");
        assert!(e.starts_with("GB-460: node-x,") && e.contains("node-x, a --class breakglass machine at zagros, does not resolve netbird_version (the NetBird client the host baseline installs); site_id, or join_founder_site"), "{e}");
        assert!(
            e.contains("group_vars/zagros_breakglass_hosts/vars.yml"),
            "{e}"
        );
        std::fs::write(g.join("vars.yml"), "netbird_version: \"0.75.1\"\n").unwrap();
        let e = class_site_facts(t.path(), bg, &o)
            .unwrap()
            .expect("refused");
        assert!(
            !e.contains("netbird_version") && e.contains("site_id, or join_founder_site"),
            "only the site left: {e}"
        );
        // A public management certificate is verified against the system roots: no site needed.
        std::fs::write(
            g.join("vars.yml"),
            "netbird_version: \"0.75.1\"\nnetbird_api_ca: public\n",
        )
        .unwrap();
        assert_eq!(class_site_facts(t.path(), bg, &o).unwrap(), None);
        std::fs::write(
            g.join("vars.yml"),
            "netbird_version: \"0.75.1\"\nsite_id: zagros\n",
        )
        .unwrap();
        assert_eq!(class_site_facts(t.path(), bg, &o).unwrap(), None);
        // join_founder_site counts as the site, from the machine's own host_vars too.
        std::fs::write(g.join("vars.yml"), "netbird_version: \"0.75.1\"\n").unwrap();
        std::fs::create_dir_all(t.path().join("ops/ansible/host_vars")).unwrap();
        std::fs::write(
            t.path().join("ops/ansible/host_vars/node-x.yml"),
            "join_founder_site: zagros\n",
        )
        .unwrap();
        assert_eq!(class_site_facts(t.path(), bg, &o).unwrap(), None);
        std::fs::remove_file(t.path().join("ops/ansible/host_vars/node-x.yml")).unwrap();
        // Not judged: a run that stops before enrolment, one resumed after it,
        // and the classes that sit in the site's group or are GB-454's.
        assert_eq!(
            class_site_facts(
                t.path(),
                bg,
                &Options {
                    to: 6,
                    ..opts("zagros", "breakglass", "zagros")
                }
            )
            .unwrap(),
            None
        );
        assert_eq!(
            class_site_facts(
                t.path(),
                bg,
                &Options {
                    from: 11,
                    ..opts("zagros", "breakglass", "zagros")
                }
            )
            .unwrap(),
            None
        );
        assert!(class_site_facts(
            t.path(),
            bg,
            &Options {
                from: 9,
                to: 9,
                ..opts("zagros", "breakglass", "zagros")
            }
        )
        .unwrap()
        .is_some());
        assert_eq!(
            class_site_facts(
                t.path(),
                targets.require("obs").unwrap(),
                &opts("zagros-b", "obs", "zagros")
            )
            .unwrap(),
            None
        );
        // Through the plan: the refusal is the run's first phase, before the node changes.
        std::fs::write(g.join("vars.yml"), "breakglass_oob_interface: oob0\n").unwrap();
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZAGROS\n    groups:\n    - suffix: BREAKGLASS\n").unwrap();
        std::fs::write(acl.join("netbird_acl_matrix.yml"), "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZAGROS\n    rules:\n    - {name: in, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: all, action: accept, bidirectional: false}\n").unwrap();
        let ph = plan(t.path(), &opts("zagros", "breakglass", "zagros")).unwrap();
        assert!(
            ph.iter().any(|p| p.n == 1
                && p.kind == "GATE"
                && p.cmd
                    .contains("GB-460: node-x, a --class breakglass machine")),
            "{}",
            ph[0].cmd
        );
    }

    /// A core joiner sits in the site's group, whose netbird_version is the
    /// NetBird client the host baseline installs; a site that does not declare
    /// it is refused at the run's first phase (GB-624), not at phase 9's GB-332.
    #[test]
    fn a_core_joiner_needs_the_netbird_client_its_site_declares() {
        let t = joiner_checkout();
        let targets = targets::load(t.path()).unwrap();
        let core = targets.require("core").unwrap();
        let o = opts("zagros-b", "core", "zagros");
        assert_eq!(class_site_facts(t.path(), core, &o).unwrap(), None);
        let v = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        std::fs::write(&v, "goatnet_founder: false\njoin_founder_site: zagros\nsite_enrollment_dns: netbird.example.net\nsite_dns_zone: zagros.example.org\n").unwrap();
        let e = class_site_facts(t.path(), core, &o)
            .unwrap()
            .expect("refused");
        assert!(
            e.starts_with(
                "GB-624: the site's group, zagros_b_hosts, does not declare netbird_version"
            ),
            "{e}"
        );
        assert!(
            e.contains("Declare it in group_vars/zagros_b_hosts/vars.yml"),
            "{e}"
        );
        // Not judged for a run that stops before enrolment.
        assert_eq!(
            class_site_facts(
                t.path(),
                core,
                &Options {
                    to: 6,
                    ..opts("zagros-b", "core", "zagros")
                }
            )
            .unwrap(),
            None
        );
        let ph = plan(t.path(), &o).unwrap();
        assert!(
            ph.iter().any(|p| p.n == 1
                && p.kind == "GATE"
                && p.cmd
                    .contains("zagros_b_hosts, does not declare netbird_version")),
            "{:?}",
            ph.iter()
                .filter(|p| p.n <= 1)
                .map(|p| &p.cmd)
                .collect::<Vec<_>>()
        );
    }

    /// A goatlite named after a goatnet the checkout already lists appends its
    /// own block after the checkout's (goatlite-render's marker block), so the
    /// taxonomy and the ACL matrix repeat that goatnet's key. Ansible takes the
    /// last; join-node reads them the same way, where a strict read refused the
    /// whole file and said the taxonomy had no INFRA group (GB-431). A file that
    /// is not YAML is refused with the parser's words, never as a missing group.
    #[test]
    fn a_repeated_goatnet_key_reads_its_last_block_and_a_broken_file_says_so() {
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::write(
            acl.join("netbird_acl_taxonomy.yml"),
            "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZAGROS\n    groups:\n    - suffix: OBSERVER\n  # BEGIN goatlite zagros\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n  # END goatlite zagros\n",
        )
        .unwrap();
        std::fs::write(
            acl.join("netbird_acl_matrix.yml"),
            "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZAGROS\n    rules: []\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {name: in, sources: [PLATFORM-ADMIN], destinations: [INFRA], protocol: all, action: accept, bidirectional: false}\n",
        )
        .unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", "obs", "zagros")).unwrap();
        assert!(
            !ph.iter().any(|p| p.cmd.contains("GB-431")),
            "{}",
            ph[0].cmd
        );
        let p10 = ph
            .iter()
            .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
            .expect("obs enrols");
        assert!(
            p10.cmd.contains("[\"ZG-INFRA\"]"),
            "the last block's prefix: {}",
            p10.cmd
        );
        std::fs::write(
            acl.join("netbird_acl_taxonomy.yml"),
            "netbird_acl_taxonomy:\n  zagros: [unclosed\n",
        )
        .unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", "obs", "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0].cmd.contains("GB-431")
                && ph[0]
                    .cmd
                    .contains("ops/ansible/netbird_acl_taxonomy.yml is not readable YAML"),
            "{}",
            ph[0].cmd
        );
        assert!(
            !ph[0].cmd.contains("has no INFRA group"),
            "a broken file is not a missing group: {}",
            ph[0].cmd
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
            "nothing minted"
        );
    }

    /// A core joiner replicates with the founder over the mesh, so the
    /// founder's applied ACL must let INFRA reach INFRA (GB-442). A founder
    /// block without that rule (a goatlite's first ACL) is refused at the run's
    /// first phase and at phase 10, before the node enrols; with the rule, or
    /// with no matrix for the founder in the checkout, nothing is refused.
    #[test]
    fn a_core_joiner_needs_the_founders_acl_to_let_infra_reach_infra() {
        let t = joiner_checkout();
        let m = t.path().join("ops/ansible/netbird_acl_matrix.yml");
        let one_host = "netbird_acl_matrix:\n  zagros:\n    rules:\n      - name: infra to people\n        sources: [INFRA]\n        destinations: [PLATFORM-ADMIN]\n        protocol: all\n        action: accept\n";
        let refused = |ph: &Phase| {
            ph.kind == "GATE"
                && ph.cmd.contains(
                    "GB-442: ops/ansible/netbird_acl_matrix.yml gives the founder zagros no rule",
                )
                && ph.cmd.ends_with("exit 1")
        };
        assert!(
            !plan1(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap()
                .iter()
                .any(|p| p.cmd.contains("GB-442")),
            "no matrix in the checkout: nothing to judge"
        );
        std::fs::write(&m, one_host).unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph[0].n == 1 && refused(&ph[0]),
            "phase 1 refuses: {}",
            ph[0].cmd
        );
        assert!(
            ph.iter().any(|p| p.n == 10 && refused(p)),
            "phase 10 is the refusal, not the enrolment"
        );
        assert!(
            !ph.iter()
                .any(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml")),
            "no key is minted"
        );
        let mut early = opts("zagros-b", "core", "zagros");
        early.to = 9;
        assert!(
            !plan1(t.path(), &early)
                .unwrap()
                .iter()
                .any(|p| p.n < 10 && p.cmd.contains("GB-442")),
            "a run that stops before 10 is not refused"
        );
        let mut resume = opts("zagros-b", "core", "zagros");
        resume.from = 10;
        let ph = plan1(t.path(), &resume).unwrap();
        assert!(
            ph[0].n == 10 && refused(&ph[0]),
            "a resume from 10 is refused first"
        );
        let grown = format!("{one_host}      - name: infra to infra\n        sources: [INFRA]\n        destinations: [INFRA]\n        protocol: all\n        action: accept\n        bidirectional: true\n");
        std::fs::write(&m, grown).unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-442")));
        assert!(ph
            .iter()
            .any(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml")));
    }

    /// The mesh DNS step writes the site's nameserver group through the
    /// founder's management API, at the name the founder declares for its
    /// management (public_mgmt_fqdn): on a LAN goatlite that is netbird.<zone>,
    /// and the zone itself answers nothing. A founder that declares none is
    /// reached at its zone's apex, as before. A founder that declares neither
    /// is refused (GB-497): the joining site's zone is never taken for it.
    #[test]
    fn mesh_dns_writes_at_the_founders_declared_management_name() {
        let t = joiner_checkout();
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::remove_file(gvf.join("mgmt.yml")).unwrap();
        let api = |t: &tempfile::TempDir| {
            mesh_dns_values(
                t.path(),
                &t.path()
                    .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
                "zagros-b",
                "zagros",
            )
            .unwrap()
            .api
        };
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\nsite_dns_zone: zagros.example.org\nsite_enrollment_dns: \"netbird.zagros.example.org\"\n").unwrap();
        assert_eq!(
            api(&t),
            "https://zagros.example.org/api",
            "no management name declared: the zone's apex"
        );
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\nsite_dns_zone: zagros.lan\npublic_mgmt_fqdn: netbird.zagros.lan\n").unwrap();
        assert_eq!(
            api(&t),
            "https://netbird.zagros.lan/api",
            "a LAN goatlite's management"
        );
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\nsite_dns_zone: zagros.lan\npublic_mgmt_fqdn: \"{{ site_enrollment_dns }}\"\n").unwrap();
        assert_eq!(
            api(&t),
            "https://zagros.lan/api",
            "a templated name is not read as one"
        );
        // Read from any file of the founder's group_vars, as Ansible reads it.
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        std::fs::write(
            gvf.join("mgmt.yml"),
            "public_mgmt_fqdn: netbird.zagros.lan\n",
        )
        .unwrap();
        assert_eq!(
            api(&t),
            "https://netbird.zagros.lan/api",
            "a name in another file of the group"
        );
        // Neither declared by the founder: refused, though the joining site
        // declares a zone of its own.
        std::fs::remove_file(gvf.join("mgmt.yml")).unwrap();
        let joiner = std::fs::read_to_string(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
        )
        .unwrap();
        assert!(
            joiner.contains("site_dns_zone: zagros.example.org"),
            "{joiner}"
        );
        let e = mesh_dns_values(
            t.path(),
            &t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
            "zagros-b",
            "zagros",
        )
        .expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-497"),
            "{e}"
        );
        let m = e.to_string();
        assert!(
            m.contains("group_vars/zagros_hosts")
                && m.contains("public_mgmt_fqdn")
                && m.contains("site_dns_zone")
                && !m.contains("zagros.example.org"),
            "{m}"
        );
        let Err(e) = plan(t.path(), &opts("zagros-b", "core", "zagros")) else {
            panic!("the plan is refused")
        };
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-497"),
            "{e}"
        );
    }

    #[test]
    fn no_phase_is_manual_and_the_key_is_minted_where_it_is_used() {
        let t = joiner_checkout();
        let ph = plan1(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let manual: Vec<u32> = ph
            .iter()
            .filter(|p| p.kind == "MANUAL")
            .map(|p| p.n)
            .collect();
        assert_eq!(
            manual,
            Vec::<u32>::new(),
            "phase 1 checks the node answers; no phase stops for a person"
        );
        assert_eq!((ph[0].n, ph[0].kind), (1, "GATE"));
        assert!(ph[0].cmd.contains("/ops/scripts/join-node-reach.sh' ssh <deploy.ssh_user>@<the node's LAN address> node-x '") && ph[0].cmd.ends_with("/ops/ansible/inventory/mgmt-hosts.ini'"), "{}", ph[0].cmd);
        assert!(
            ph.iter().all(|p| !p.cmd.contains("NB_SETUP_KEY")),
            "no phase reads a setup key"
        );
        let p9 = ph.iter().find(|p| p.n == 9).unwrap();
        assert!(
            p9.cmd.ends_with("'bash -s -- --key-at-enrolment'") && !p9.cmd.contains("SETUP_KEY"),
            "{}",
            p9.cmd
        );
        let p10: Vec<&Phase> = ph.iter().filter(|p| p.n == 10).collect();
        assert_eq!(
            p10.iter().map(|p| p.kind).collect::<Vec<_>>(),
            vec!["A", "GATE", "T"]
        );
        assert!(p10[0].cmd.contains("mesh-enroll-host.yml -e target=zagros_b_hosts -l node-x -e mesh_enroll_mint_group=zagros_hosts -e mesh_enroll_groups_from_peer=true -e mesh_ips_out="), "{}", p10[0].cmd);
        assert!(
            p10[1].cmd.contains("Interface type: Kernel")
                && p10[1].cmd.contains("table ip netbird"),
            "{}",
            p10[1].cmd
        );
        assert!(
            p10[2]
                .cmd
                .contains("standup-mesh-record.py' zagros-b --ips ")
                && p10[2].cmd.ends_with(" --add-missing --no-mint")
                && !p10[2].cmd.contains("--group"),
            "{}",
            p10[2].cmd
        );
        assert_eq!(
            p10[2].writes[0],
            "ops/ansible/group_vars/zagros_b_hosts/vars.yml"
        );
        let p2 = ph.iter().find(|p| p.n == 2).unwrap();
        assert!(
            p2.cmd.contains("/ops/scripts/with-secrets' '") && p2.cmd.contains("seed-ssh-key.sh' "),
            "the password resolves through the injector: {}",
            p2.cmd
        );
        // An obs node records its mesh inventory line and the mesh_ip_a its
        // own group declares, never the core group's.
        let ph = plan1(t.path(), &opts("zagros-b", "obs", "zagros")).unwrap();
        let rec = ph.iter().find(|p| p.n == 10 && p.kind == "T").unwrap();
        assert!(
            rec.cmd
                .contains(" --group zagros_b_obs_hosts --add-missing --no-mint"),
            "{}",
            rec.cmd
        );
        assert_eq!(
            rec.writes,
            vec![
                "ops/ansible/group_vars/zagros_b_obs_hosts/vars.yml".to_string(),
                "ops/ansible/inventory/mgmt-hosts-mesh.ini".to_string()
            ]
        );
        assert!(
            rec.label
                .contains("mesh_ip_a/b where group_vars/zagros_b_obs_hosts/vars.yml declares them"),
            "{}",
            rec.label
        );
        // A founder site's node mints on its own site's first host.
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        let ph = plan1(t.path(), &opts("zagros", "core", "zagros")).unwrap();
        assert!(ph
            .iter()
            .any(|p| p.cmd.contains("-e mesh_enroll_mint_group=zagros_hosts ")));
    }

    /// Standup builds a founder site's first core, so a core joined to that
    /// site is its streaming standby. A site that does not declare the pair
    /// (a goatlite) is refused when the plan is made, naming the key: run
    /// anyway, the node came up as a second primary whose management service
    /// waited for a Hydra that runs only on the primary.
    #[test]
    fn a_core_at_the_founders_site_needs_the_standby_pair_declared() {
        let t = joiner_checkout();
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        let ph = plan1(t.path(), &opts("zagros", "core", "zagros")).unwrap();
        let refused = |ph: &Phase| {
            ph.kind == "GATE"
                && ph.cmd.contains("GB-440: zagros is the founder")
                && ph.cmd.contains("intra_site_pair: true")
                && ph.cmd.contains("(group_vars/zagros_hosts)")
                && ph.cmd.ends_with("exit 1")
        };
        assert!(
            ph[0].n == 1 && refused(&ph[0]),
            "phase 1 refuses: {} {}",
            ph[0].label,
            ph[0].cmd
        );
        assert!(
            ph.iter().any(|p| p.n == 13 && refused(p)),
            "phase 13's step is the refusal"
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("site-bootstrap.yml")),
            "site-bootstrap is never planned"
        );
        let mut resume = opts("zagros", "core", "zagros");
        resume.from = 13;
        let ph = plan1(t.path(), &resume).unwrap();
        assert!(
            ph[0].n == 13 && refused(&ph[0]),
            "a resume from 13 is refused first"
        );
        let mut early = opts("zagros", "core", "zagros");
        early.to = 12;
        assert!(
            !plan1(t.path(), &early)
                .unwrap()
                .iter()
                .any(|p| p.n < 13 && p.cmd.contains("GB-440")),
            "a run that stops before 13 is not refused"
        );
        std::fs::write(
            gvf.join("vars.yml"),
            "goatnet_founder: true\nintra_site_pair: true\n",
        )
        .unwrap();
        let ph = plan1(t.path(), &opts("zagros", "core", "zagros")).unwrap();
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-440")));
        assert!(ph.iter().any(|p| p.n == 13
            && p.label.starts_with("[core, founder site] site-bootstrap")
            && p.cmd.contains("site-bootstrap.yml")));
    }

    /// A joiner site's core node gets the three passes and the founder-side
    /// mirror, in that order, after the twelve host phases; phase 15 is last.
    #[test]
    fn a_joiner_core_node_runs_the_three_passes_and_the_mirror() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = join_node(&repo(), &opts("uk", "core", "zagros")).unwrap();
        assert_eq!(r.exit, EXIT_OK);
        let phases: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "phase")
            .map(|c| c.detail.as_str())
            .collect();
        assert!(phases[0].starts_with("=== Phase 1 [GATE] the node answers over SSH"));
        let core: Vec<&&str> = phases
            .iter()
            .filter(|p| p.contains("[core, joiner]"))
            .collect();
        assert_eq!(core.len(), 8, "{phases:?}");
        assert!(
            core[0].contains("pass 1")
                && core[2].contains("pass 2")
                && core[3].contains("the seed is still current")
                && core[4].contains("pass 3")
                && core[5].contains("founder-side mirror on zagros_hosts")
                && core[6].contains("Spock wiring again")
                && core[7].contains("the seed reached the wire")
        );
        assert!(phases
            .last()
            .unwrap()
            .starts_with("=== Phase 15 [GATE] done means proven"));
        let cmds: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "cmd")
            .map(|c| c.detail.as_str())
            .collect();
        assert!(cmds
            .iter()
            .any(|c| c.contains("-e participates_in_spock=false")));
    }

    /// A phone peer (docs/design/phone-peer-profile.md): reached over USB and
    /// its VM prepared and checked in phase 2, as a phone node is; then a node
    /// in its own group that converges no core joiner set (no Spock, no SPIRE
    /// server, no front door, no identity service, no admission audit) and
    /// runs only its own data router and node exporter in phase 13. Its
    /// NetBird group is not declared yet, so its enrolment is refused (GB-430)
    /// at its first phase. The site is judged from its core group, without the
    /// phone class's declarations, which are the full member's.
    #[test]
    fn a_phone_peer_is_prepared_over_usb_and_converges_no_replication_member() {
        let t = joiner_checkout();
        let o = Options {
            via: "usb",
            ..opts("zagros-b", "phone-peer", "zagros")
        };
        let ph = plan1(t.path(), &o).unwrap();
        let base = usb_base(t.path(), "zagros-b", "node-x");
        let group = targets::load(t.path())
            .unwrap()
            .require("phone-peer")
            .unwrap()
            .group("zagros-b");
        assert_eq!(group, "zagros_b_phone_peer_hosts");
        assert!(ph.iter().any(|p| p.n == 1
            && p.kind == "GATE"
            && p.cmd.ends_with("/ops/scripts/join-node-reach.sh' usb")));
        let p2: Vec<&Phase> = ph.iter().filter(|p| p.n == 2).collect();
        assert_eq!(
            p2.iter().map(|p| p.kind).collect::<Vec<_>>(),
            vec!["T", "GATE"]
        );
        let script = format!("/ops/scripts/phone-node-provision.sh' --node node-x --user <deploy.ssh_user> --base '{base}' ");
        assert!(
            p2[0].cmd.contains(&script) && p2[0].cmd.ends_with("--prepare"),
            "{}",
            p2[0].cmd
        );
        assert!(
            p2[1].cmd.contains(&script) && p2[1].cmd.ends_with("--check"),
            "{}",
            p2[1].cmd
        );
        assert!(
            ph.iter().any(|p| p.n == 1 && p.cmd.contains("GB-430")),
            "no NetBird group is declared for a phone peer yet"
        );
        for n in [3, 7, 12] {
            let gate = &ph
                .iter()
                .find(|p| p.n == n && p.cmd.contains("standup-config-preflight.py"))
                .unwrap()
                .cmd;
            assert!(
                gate.contains("standup-config-preflight.py' zagros_b_hosts ")
                    && !gate.contains("--class phone"),
                "phase {n}: {gate}"
            );
        }
        for not in [
            "spock",
            "seed-and-replicate",
            "site-spire",
            "front-door",
            "kratos",
            "hydra",
            "admit-audit",
            "netbird-mgmt",
            "mesh_enroll_groups_from_peer",
        ] {
            assert!(
                ph.iter().all(|p| !p.cmd.contains(not)),
                "a phone peer plans no {not}"
            );
        }
        assert!(
            ph.iter().all(|p| !p.label.contains("[core")),
            "a phone peer converges no core joiner set"
        );
        let p13: Vec<&str> = ph
            .iter()
            .filter(|p| p.n == 13 && p.cmd.contains("ansible-preflight.sh"))
            .map(|p| p.cmd.as_str())
            .collect();
        assert_eq!(p13.len(), 2, "{p13:#?}");
        assert!(
            p13[0].contains("zenoh-deploy.yml -e target=zagros_b_phone_peer_hosts"),
            "{}",
            p13[0]
        );
        assert!(p13[1].contains("node-exporter-deploy.yml -e target=zagros_b_phone_peer_hosts -e node_exporter_listen_on_mesh=true"), "{}", p13[1]);
    }

    /// The scripts and plays a planned command runs: every `*.yml`, `*.py` and
    /// `*.sh` word it names, by file name, except the group_vars files a step
    /// only reads.
    fn command_runs(cmd: &str) -> std::collections::BTreeSet<String> {
        let re = regex::Regex::new(r"[A-Za-z0-9_./-]+\.(?:yml|py|sh)\b").unwrap();
        re.find_iter(cmd)
            .map(|m| m.as_str())
            .filter(|w| !w.contains("group_vars/"))
            .map(|w| w.rsplit('/').next().unwrap_or(w).to_string())
            .collect()
    }

    /// The scripts and plays an entry's `runs` names: each comma-separated
    /// part's first word, by its file name.
    fn runs_names(runs: &str) -> Vec<String> {
        runs.split(", ")
            .filter_map(|part| part.split_whitespace().next())
            .filter(|w| {
                w.contains('/') || w.ends_with(".yml") || w.ends_with(".py") || w.ends_with(".sh")
            })
            .map(|w| w.rsplit('/').next().unwrap_or(w).to_string())
            .collect()
    }

    /// The phase catalog (ops/phases/catalog.yaml) describes join-node as its
    /// plan is, for every class and site shape: a founder's and a joiner's core
    /// node (signal federation on, and declared off), a founder's and a joiner's
    /// obs node, a breakglass and a network-jump node, a run through the env
    /// door, and a phone node over USB. Every phase the plan holds has an entry and every entry is a phase;
    /// a phase's `kind` is the kinds of its steps; and its `runs` names exactly
    /// the scripts and plays its steps run.
    #[test]
    fn the_phase_catalog_describes_join_nodes_plan() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(gv.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        std::fs::write(
            gv.join("spire.yml"),
            "spire_server_bind_address: 192.0.2.20\npublic_mgmt_fqdn: netbird.zagros.example.org\n",
        )
        .unwrap();
        std::fs::write(
            t.path().join("ops/ansible/utility-host-bootstrap.yml"),
            "---\n",
        )
        .unwrap();
        let off = joiner_checkout();
        std::fs::write(
            off.path().join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
            "goatnet_founder: false\njoin_founder_site: zagros\nsite_enrollment_dns: netbird.example.net\nsite_dns_zone: zagros.example.org\nsignal_federation_absent_reason: not yet\n",
        )
        .unwrap();
        let shapes: Vec<(&Path, Options)> = vec![
            (t.path(), opts("zagros", "core", "zagros")),
            (t.path(), opts("zagros-b", "core", "zagros")),
            (off.path(), opts("zagros-b", "core", "zagros")),
            (t.path(), opts("zagros", "obs", "zagros")),
            (t.path(), opts("zagros-b", "obs", "zagros")),
            (t.path(), opts("zagros", "breakglass", "zagros")),
            (t.path(), opts("zagros", "network-jump", "zagros")),
            (
                t.path(),
                Options {
                    via: "door",
                    ..opts("zagros", "core", "zagros")
                },
            ),
            (
                off.path(),
                Options {
                    via: "usb",
                    ..opts("zagros-b", "phone", "zagros")
                },
            ),
        ];
        let mut planned: std::collections::BTreeMap<
            u32,
            (std::collections::BTreeSet<String>, Vec<String>),
        > = Default::default();
        for (r, o) in &shapes {
            for p in plan(r, o).unwrap() {
                let slot = planned.entry(p.n).or_default();
                slot.0.insert(p.kind.to_string());
                if p.kind != "MANUAL" {
                    slot.1.push(p.cmd);
                }
            }
        }
        let entries = goat_errors::phases::phases().of("join-node");
        let keys: std::collections::BTreeSet<String> =
            entries.iter().map(|e| e.phase.to_string()).collect();
        let want: std::collections::BTreeSet<String> =
            planned.keys().map(|n| n.to_string()).collect();
        assert_eq!(
            keys, want,
            "the catalog's join-node entries are the phases the plan can hold"
        );
        // The module's source: joinnode.rs and every file under joinnode/.
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut files = vec![dir.join("joinnode.rs")];
        files.extend(
            std::fs::read_dir(dir.join("joinnode"))
                .unwrap()
                .map(|e| e.unwrap().path()),
        );
        let source: String = files
            .iter()
            .map(|f| std::fs::read_to_string(f).unwrap())
            .collect();
        let mut wrong = Vec::new();
        for e in &entries {
            let n: u32 = e.phase.to_string().parse().unwrap();
            let (kinds, cmds) = &planned[&n];
            let said: std::collections::BTreeSet<String> =
                e.kind.split(" + ").map(str::to_string).collect();
            if &said != kinds {
                wrong.push(format!(
                    "phase {n}: kind `{}`, the plan's steps are {kinds:?}",
                    e.kind
                ));
            }
            let names = runs_names(&e.runs);
            for c in cmds {
                for r in command_runs(c) {
                    if !names.contains(&r) {
                        wrong.push(format!(
                            "phase {n}: a planned step runs {r}, which its `runs` does not name"
                        ));
                    }
                }
            }
            for name in &names {
                if !cmds.iter().any(|c| c.contains(name.as_str()))
                    && !source.contains(name.as_str())
                {
                    wrong.push(format!(
                        "phase {n}: `runs` names {name}, which no planned step runs"
                    ));
                }
            }
        }
        wrong.dedup();
        assert!(
            wrong.is_empty(),
            "the catalog does not match join-node's plan:\n  {}",
            wrong.join("\n  ")
        );
        let p13 =
            goat_errors::phases::explain_phase("join-node", "converge").expect("phase 13 by id");
        assert_eq!(p13.phase.to_string(), "13");
    }

    /// A checkout with one founder and one joiner site, for the plan tests
    /// that must also run in a public clone.
    /// Whether a phase's command names `what`, read without the checkout's
    /// path: every command starts by changing into the checkout, and a check of
    /// what the command does must not depend on where the checkout lives.
    pub(super) fn names(t: &tempfile::TempDir, cmd: &str, what: &str) -> bool {
        cmd.replace(&*t.path().to_string_lossy(), "<checkout>")
            .contains(what)
    }

    pub(super) fn joiner_checkout() -> tempfile::TempDir {
        // Its path carries a group name, P2P: a check of what a phase's command
        // says reads the command, never where the checkout happens to live (a
        // random temp-dir name can hold any three letters).
        let t = tempfile::Builder::new()
            .prefix("goatbuilder-P2P-")
            .tempdir()
            .unwrap();
        let gv = t.path().join("ops/ansible/group_vars");
        std::fs::create_dir_all(gv.join("zagros_b_hosts")).unwrap();
        std::fs::write(gv.join("zagros_b_hosts/vars.yml"), "goatnet_founder: false\njoin_founder_site: zagros\nsite_enrollment_dns: netbird.example.net\nsite_dns_zone: zagros.example.org\nnetbird_version: \"0.75.1\"\n").unwrap();
        // Its key service is a standby (GB-487).
        std::fs::write(
            gv.join("zagros_b_hosts/grant_keyd.yml"),
            "grant_keyd_standby: true\n",
        )
        .unwrap();
        // The LAN address its SPIRE server publishes its attestation port on,
        // for a network-jump machine's agent (GB-490), and its one host.
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            "spire_server_bind_address: 192.0.2.20\n",
        )
        .unwrap();
        std::fs::create_dir_all(t.path().join("ops/ansible/inventory")).unwrap();
        std::fs::write(
            t.path().join("ops/ansible/inventory/mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b\n[zagros_hosts]\ncore-a\n",
        )
        .unwrap();
        // The founder names its management, whose API a network-jump
        // machine's SPIRE gate (GB-491) and the mesh DNS step (GB-497) read.
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        std::fs::write(
            gv.join("zagros_hosts/mgmt.yml"),
            "public_mgmt_fqdn: netbird.zagros.example.org\n",
        )
        .unwrap();
        // The site's leaf-cert manifest: the router and one service leaf.
        let m = t.path().join("ops/enrollment/manifests");
        std::fs::create_dir_all(&m).unwrap();
        std::fs::write(m.join("zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: portal\n    cn: portal\n").unwrap();
        // The goatnet's mesh zone, as generate-mesh-hosts.py writes it.
        std::fs::create_dir_all(t.path().join("ops/dns/zagros")).unwrap();
        std::fs::write(
            t.path().join("ops/dns/zagros/mesh-hosts"),
            "# zagros mesh DNS\n100.127.0.1 isitup.zagros.zagros.example.org\n",
        )
        .unwrap();
        t
    }

    pub(super) fn host_vars(t: &tempfile::TempDir, body: &str) {
        let hv = t.path().join("ops/ansible/host_vars");
        std::fs::create_dir_all(&hv).unwrap();
        std::fs::write(hv.join("node-x.yml"), body).unwrap();
    }

    pub(super) const LUKS_NODE: &str = "luks_installer_partitions:\n  - {name: root, device: /dev/nvme0n1p3, expected_vg: ubuntu-vg, unlock_class: tpm2, passphrase: \"{{ lookup('env', 'ZAGROS_B_CORE_A_LUKS_PASS') }}\"}\nluks_encrypted_lvs:\n  - {name: docker-data, vg: ubuntu-vg, mount_point: /opt/docker-data}\n";

    /// GB-481: a node of a family every model of which prepares an encrypted
    /// disk with LUKS, and which declares no LUKS entry and no exclusion, is
    /// refused at the run's first phase, before the node changes. A cloud machine (its root
    /// encrypted by the provider) and a node with entries are not.
    #[test]
    fn a_node_of_an_encrypting_family_with_no_luks_entry_is_refused_gb481() {
        let t = joiner_checkout();
        host_vars(&t, "platform_family: host-class\n");
        let ph = plan1(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .find(|p| p.cmd.contains("GB-481"))
            .expect("a GB-481 refusal");
        assert_eq!((gate.n, gate.kind), (1, "GATE"), "at the run's first phase");
        assert!(
            gate.cmd.contains("GB-481: node-x is host-class")
                && gate.cmd.contains("luks_installer_partitions")
                && gate.cmd.contains("exit 1"),
            "{}",
            gate.cmd
        );
        assert!(
            ph.iter().position(|p| p.cmd.contains("GB-481")).unwrap()
                < ph.iter().position(|p| p.n == 4).unwrap()
        );
        host_vars(&t, "platform_family: cloud\n");
        assert!(
            !plan1(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap()
                .iter()
                .any(|p| p.cmd.contains("GB-481")),
            "a cloud machine"
        );
        host_vars(&t, &format!("platform_family: host-class\n{LUKS_NODE}"));
        assert!(
            !plan1(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap()
                .iter()
                .any(|p| p.cmd.contains("GB-481")),
            "declares its entries"
        );
        host_vars(
            &t,
            "platform_family: host-class\nluks_volumes_mgmt_host: []\n",
        );
        assert!(
            !plan1(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap()
                .iter()
                .any(|p| p.cmd.contains("GB-481")),
            "the declared exclusion"
        );
        // A run resumed after phase 3 is refused at its first phase, before the
        // baseline puts Docker on unencrypted storage, as GB-460 and the others are.
        host_vars(&t, "platform_family: host-class\n");
        for from in [4, 5] {
            let ph = plan1(
                t.path(),
                &Options {
                    from,
                    ..opts("zagros-b", "core", "zagros")
                },
            )
            .unwrap();
            assert!(
                ph[0].cmd.contains("GB-481") && ph[0].n == from && ph[0].kind == "GATE",
                "--from {from}: {} {}",
                ph[0].n,
                ph[0].cmd
            );
        }
        // A run that ends before phase 5 never reaches the encryption, and is not refused.
        let ph = plan1(
            t.path(),
            &Options {
                from: 1,
                to: 2,
                ..opts("zagros-b", "core", "zagros")
            },
        )
        .unwrap();
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-481")), "--to 2");
        // The refusal names the keys and where they are documented.
        let ph = plan1(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph.iter().find(|p| p.cmd.contains("GB-481")).unwrap();
        assert!(
            gate.cmd.contains("roles/luks-unlock/defaults/main.yml"),
            "{}",
            gate.cmd
        );
    }

    /// Gate row I3, ADR 1164: a joining site's core node runs the site's own
    /// SPIRE server and agent (spire-deploy.yml, limited to the node, with
    /// the site's own datastore password), after its service leaves and
    /// before its data router, behind a gate that resolves the password
    /// (GB-466). The plan is refused (GB-465) unless the site's group_vars
    /// wire the server's CA into the site's own router; a checkout without
    /// the router role's defaults is not judged. Other classes run no SPIRE.
    #[test]
    fn a_joiners_core_node_runs_its_own_spire_server_before_its_router() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        std::fs::write(gv.join("zagros_b_hosts/site.yml"), "site_id: zagros-b\n").unwrap();
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros"));
        let ph = core().unwrap();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no phase runs {needle}"))
        };
        let (stage, gate, spire, router) = (
            at("stage-service-leaves.yml"),
            at("GB-466"),
            at("spire-deploy.yml"),
            at("zenoh-deploy.yml"),
        );
        assert!(
            stage < gate && gate + 1 == spire && spire < router,
            "{stage} {gate} {spire} {router}"
        );
        assert_eq!(
            (ph[gate].n, ph[gate].kind, ph[spire].n, ph[spire].kind),
            (13, "GATE", 13, "A")
        );
        assert!(
            ph[gate].cmd.contains("with-secrets")
                && ph[gate].cmd.contains("ZAGROS_B_SPIRE_DB_PASS"),
            "{}",
            ph[gate].cmd
        );
        let c = &ph[spire].cmd;
        for want in [
            " spire-deploy.yml -e target=zagros_b_hosts -l node-x ",
            "-e spire_enabled=true ",
            "lookup(\"env\", \"ZAGROS_B_PG_PASS\")",
            "'spire_db_password={{ lookup(\"env\", \"ZAGROS_B_SPIRE_DB_PASS\") }}'",
        ] {
            assert!(c.contains(want), "{want:?} in {c}");
        }
        assert!(
            ph[spire].label.contains("zagros-b.zagros.example.org"),
            "{}",
            ph[spire].label
        );
        // A site whose group names no zone takes the founder's, as GB-464's check does.
        let vars = gv.join("zagros_b_hosts/vars.yml");
        let declared = std::fs::read_to_string(&vars).unwrap();
        std::fs::write(
            &vars,
            declared.replace("site_dns_zone: zagros.example.org\n", ""),
        )
        .unwrap();
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        std::fs::write(
            gv.join("zagros_hosts/vars.yml"),
            "site_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        let label = core()
            .unwrap()
            .into_iter()
            .find(|p| p.cmd.contains("spire-deploy.yml"))
            .map(|p| p.label)
            .unwrap();
        assert!(
            label.contains("under its own trust domain zagros-b.zagros.example.org "),
            "{label}"
        );
        std::fs::write(&vars, declared).unwrap();
        std::fs::remove_file(gv.join("zagros_hosts/vars.yml")).unwrap();
        assert!(
            plan(t.path(), &opts("zagros-b", "obs", "zagros"))
                .unwrap()
                .iter()
                .all(|p| !p.cmd.contains("spire-deploy.yml")),
            "only the core node"
        );
        // With the router role's defaults the router is zagros-b-zenoh, and the
        // site must wire the SPIRE CA into it.
        let d = t.path().join("ops/ansible/roles/goat-zenoh/defaults");
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("main.yml"), "zenoh_stack: \"{{ site_id }}-zenoh\"\n").unwrap();
        let refused = |r: Result<Vec<Phase>>| {
            r.err()
                .and_then(|e| {
                    e.downcast_ref::<goat_errors::Coded>()
                        .map(|c| (c.code.clone(), c.to_string()))
                })
                .expect("refused")
        };
        let (code, m) = refused(core());
        assert_eq!(code, "GB-465", "{m}");
        for want in [
            "goat_zenoh_extra_ca_paths: [\"/opt/spire/data/server/spire-ca.pem\"]",
            "spire_trust_sync_router_trust_file: \"/etc/zagros-b-zenoh/tls/ca-root-cert.pem\"",
            "spire_trust_sync_restart_containers: [\"zagros-b-zenoh-router\"]",
        ] {
            assert!(m.contains(want), "{want:?} in {m}");
        }
        // The founder's spire.yml copied as it is: its router is not this site's.
        let founders = "goat_zenoh_extra_ca_paths:\n  - \"/opt/spire/data/server/spire-ca.pem\"\nspire_trust_sync_router_trust_file: \"/etc/zagros-zenoh/tls/ca-root-cert.pem\"\nspire_trust_sync_restart_containers:\n  - \"zagros-zenoh-router\"\n";
        std::fs::write(gv.join("zagros_b_hosts/spire.yml"), founders).unwrap();
        let (code, m) = refused(core());
        assert_eq!(code, "GB-465", "{m}");
        assert!(
            !m.contains("goat_zenoh_extra_ca_paths")
                && m.contains("/etc/zagros-b-zenoh/tls/ca-root-cert.pem")
                && m.contains("zagros-b-zenoh-router"),
            "{m}"
        );
        // Declared for the site's own router: planned.
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            founders.replace("zagros-zenoh", "zagros-b-zenoh"),
        )
        .unwrap();
        assert!(core()
            .unwrap()
            .iter()
            .any(|p| p.cmd.contains("spire-deploy.yml")));
    }

    /// A joining site's second core (router_role B beside the site's one A
    /// host) is its streaming standby (GBI-45). It runs none of the joiner
    /// steps that build the site's primary (seed, Spock, the site's SPIRE
    /// server, its router), but a gate on the A host's live Spock node name,
    /// a SPIRE agent attesting to the A host's server, the primary side of the
    /// pair on the A host, site-bootstrap on the node without Spock, and a
    /// streaming check on the A host. The site must declare the pair (GB-645)
    /// and its Spock node's name (GB-644), which no derivation renames.
    #[test]
    fn a_joining_sites_second_core_is_built_as_its_streaming_standby() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        std::fs::write(a.join("inventory/mgmt-hosts.ini"), "[zagros_b_hosts]\nnode-y router_role=A\nnode-x router_role=B\n[zagros_hosts]\ncore-a\n").unwrap();
        let vars = a.join("group_vars/zagros_b_hosts/vars.yml");
        let base = std::fs::read_to_string(&vars).unwrap();
        let o = opts("zagros-b", "core", "zagros");
        let code = |r: Result<Vec<Phase>>| {
            r.err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), c.to_string()))
            })
        };
        // No pair declared: refused at phase 13 and at the run's first phase.
        let ph = plan(t.path(), &o).unwrap();
        let refusal = |p: &Phase| {
            p.kind == "GATE"
                && p.cmd
                    .contains("GB-645: node-x is the second core of zagros-b, a joining site")
                && p.cmd.ends_with("exit 1")
        };
        assert!(ph.iter().any(|p| p.n == 13 && refusal(p)), "{ph:#?}");
        assert!(ph.iter().any(|p| p.n == 1 && refusal(p)), "{ph:#?}");
        assert!(!ph
            .iter()
            .any(|p| p.cmd.contains("site-bootstrap") || p.cmd.contains("spire-deploy.yml")));
        // The pair declared, its node's name not: refused when the plan is made.
        std::fs::write(&vars, format!("{base}intra_site_pair: true\n")).unwrap();
        let (c, m) = code(plan(t.path(), &o)).expect("no spock_node_name: refused");
        assert_eq!(c, "GB-644", "{m}");
        assert!(
            m.contains("spock_node_name") && m.contains("zagros_b_a") && m.contains("node-y"),
            "{m}"
        );
        // Both declared: the standby's steps, and none of the primary's.
        std::fs::write(
            &vars,
            format!("{base}intra_site_pair: true\nspock_node_name: zagros_b\n"),
        )
        .unwrap();
        let ph = plan(t.path(), &o).unwrap();
        let p13: Vec<&Phase> = ph.iter().filter(|p| p.n == 13).collect();
        let at = |needle: &str| {
            p13.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no step runs {needle}: {p13:#?}"))
        };
        let name =
            at("joiner-standby-pair.yml -e target=zagros_b_hosts -l node-y --tags pair-node-name");
        let agent = at("spire-agent-deploy.yml -e target=zagros_b_hosts -l node-x -e spire_agent_ca_holder=node-y");
        let primary =
            at("joiner-standby-pair.yml -e target=zagros_b_hosts -l node-y --tags pair-primary");
        let standby = at("-l node-x site-bootstrap-for.yml -e bootstrap_site=zagros-b ");
        let verify =
            at("joiner-standby-pair.yml -e target=zagros_b_hosts -l node-y --tags pair-verify");
        assert!(
            name < agent && agent < primary && primary < standby && standby < verify,
            "{p13:#?}"
        );
        assert_eq!(p13[name].kind, "GATE");
        assert!(p13[name].label.contains("zagros_b"), "{}", p13[name].label);
        assert!(
            p13[standby].cmd.contains("-e participates_in_spock=false"),
            "{}",
            p13[standby].cmd
        );
        // One replicator password on both sides, the founder's name first: the
        // A host's replicator role also serves every Spock peer.
        let both = format!(
            r#"lookup("env", "{}") or lookup("env", "{}")"#,
            "ZAGROS_REPLICATOR_PASS", "ZAGROS_B_REPLICATOR_PASS"
        );
        for i in [primary, standby] {
            assert!(p13[i].cmd.contains(&both), "{}", p13[i].cmd);
        }
        for primary_only in [
            "seed-from-peer",
            "spire-deploy.yml",
            "zenoh-deploy.yml",
            "spock-join-replication-declared.yml",
            "--skip-tags after-ory",
            "--skip-tags stack",
        ] {
            assert!(
                !ph.iter().any(|p| p.cmd.contains(primary_only)),
                "a standby runs no {primary_only}"
            );
        }
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-645")));
        // The A host itself still converges as the site's primary.
        let a_host = plan(
            t.path(),
            &Options {
                node: "node-y",
                ..opts("zagros-b", "core", "zagros")
            },
        )
        .unwrap();
        assert!(
            a_host.iter().any(|p| p.cmd.contains("spire-deploy.yml"))
                && !a_host
                    .iter()
                    .any(|p| p.cmd.contains("joiner-standby-pair.yml"))
        );
    }

    pub(super) fn fake_model(repo: &Path, services: &str) {
        let d = repo.join("ops/goatbuilder/endstate");
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(
            d.join("endstate.py"),
            format!(
                "import json\nprint(json.dumps({{\"services\": json.loads(r'''{services}''')}}))\n"
            ),
        )
        .unwrap();
    }

    /// Gate rows I3 and I4: once the goatnet opens a write class, the end-state
    /// model marks the portal, the id console and the onboard-runner present
    /// at a joining site with no gap, and its core node gets each one in
    /// phase 13, in that order, limited to the node, each credential its play
    /// reads required in phase 3 (GB-480); none is then named as a service no
    /// step builds. The run is refused before any phase (GB-479) when the
    /// goatnet opens no class, the node declares no site or the goatnet no
    /// hub, since the admin-write guard would then skip or refuse the node; a
    /// missing play is GB-463. While the model names them as gaps, no step.
    /// The id console's OAuth2 client, `id-console-<site_id>`, is written at
    /// the goatnet's hub (the founder, zagros) before its play, which runs
    /// with its client at the hub; the hub play's checks run check only in
    /// phase 3. A checkout with no hub play is refused before any phase
    /// (GB-513).
    /// A joiner whose vars.yml replicates goat_admin (spock_mesh_databases
    /// names it, ADR 1296): seed-and-replicate leaves goat_admin out of its
    /// wiring (pass 3, the founder's mirror, the joiner's wiring), because
    /// goat_admin's tables exist only once the admin surfaces are deployed.
    /// Among the admin surfaces: the console first (it makes its tables), the
    /// portal's store alone (the registry's schema), the seed of goat_admin
    /// from the founder, its wiring on the founder and then the node, and only
    /// then the portal and the runner. A checkout without the seed play is
    /// refused before any phase (GB-463).
    #[test]
    fn a_joiner_that_replicates_goat_admin_seeds_and_wires_it_after_the_console() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "onboard-runner-deploy.yml",
            ADMIN_DB_SEED_PLAY,
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("id-admin-console-deploy.yml"),
            "---\n# id_admin_console_kratos_admin_token\n",
        )
        .unwrap();
        std::fs::write(a.join("group_vars/zagros_b_hosts/island.yml"), "island_write_classes: [1, 2, 4]\ngoatnet_hub_site: zagros\nid_admin_console_kratos_admin_token: \"{{ lookup('env', 'ZAGROS_B_KRATOS_ADMIN_TOKEN') }}\"\n").unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        g3_record(t.path(), &["1", "2", "4"]);
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let vars = a.join("group_vars/zagros_b_hosts/vars.yml");
        let base = std::fs::read_to_string(&vars).unwrap();
        let mesh =
            "spock_mesh_databases:\n  - name: netbird\n    replication_sets: [netbird_mgmt]\n";
        let goat_admin = "  - name: goat_admin\n    replication_sets: \"{{ spock_mesh_goat_admin_database.replication_sets }}\"\n    repsets: \"{{ spock_mesh_goat_admin_database.repsets }}\"\n";
        // goat_admin not replicated: nothing deferred, no seed of it.
        std::fs::write(&vars, format!("{base}{mesh}")).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            !ph.iter()
                .any(|p| p.cmd.contains("spock_mesh_skip_databases")
                    || p.cmd.contains(ADMIN_DB_SEED_PLAY)
                    || p.cmd.contains("portal_store_only")),
            "{:#?}",
            ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
        );
        // Replicated.
        std::fs::write(&vars, format!("{base}{mesh}{goat_admin}")).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let cmds = || ph.iter().map(|p| &p.cmd).collect::<Vec<_>>();
        let find = |what: &str, f: &dyn Fn(&Phase) -> bool| {
            ph.iter()
                .position(f)
                .unwrap_or_else(|| panic!("no {what}: {:#?}", cmds()))
        };
        let skip = r#"-e '{"spock_mesh_skip_databases":["goat_admin"]}'"#;
        let pass3 = find("pass 3", &|p| p.label.contains("pass 3"));
        assert!(
            ph[pass3].cmd.ends_with(&format!(
                "-e ory_spock_wire_subscriptions=false {skip} --skip-tags stack"
            )),
            "{}",
            ph[pass3].cmd
        );
        let early_mirror = find("founder mirror", &|p| {
            p.label
                .starts_with("[core, joiner] the founder-side mirror")
        });
        assert!(ph[early_mirror].cmd.ends_with(r#"-e '{"inter_site_spock_peers":["zagros-b"],"ory_spock_reconcile_history":false,"spock_mesh_skip_databases":["goat_admin"]}'"#), "{}", ph[early_mirror].cmd);
        let early_wire = find("joiner wiring", &|p| {
            p.label
                .starts_with("[core, joiner] the joiner's Spock wiring again")
        });
        assert!(
            ph[early_wire]
                .cmd
                .ends_with(&format!("spock-mesh-wire.yml --limit node-x {skip}")),
            "{}",
            ph[early_wire].cmd
        );
        let at = |play: &str| {
            find(play, &|p| {
                p.n == 13
                    && p.cmd
                        .contains(&format!(" {play} -e target=zagros_b_hosts -l node-x"))
                    && !p.cmd.contains("portal_store_only")
            })
        };
        let (portal, console, runner) = (
            at("portal-deploy.yml"),
            at("id-admin-console-deploy.yml"),
            at("onboard-runner-deploy.yml"),
        );
        let store = find("portal store alone", &|p| {
            p.cmd.contains(" portal-deploy.yml -e target=zagros_b_hosts -l node-x -e portal_store_only=true -e 'postgres_superuser_password=")
        });
        let seed = find("goat_admin seed", &|p| {
            p.cmd.ends_with(&format!(
                "-l node-x {ADMIN_DB_SEED_PLAY} -e site_id=zagros-b"
            ))
        });
        let mirror = find("founder mirror with goat_admin", &|p| {
            p.label
                .starts_with("[admin surfaces] the founder-side mirror on zagros_hosts")
        });
        assert!(ph[mirror].cmd.ends_with(r#"spock-mesh-wire.yml --limit zagros_hosts -e '{"inter_site_spock_peers":["zagros-b"],"ory_spock_reconcile_history":false}'"#), "{}", ph[mirror].cmd);
        let wire = find("joiner wiring with goat_admin", &|p| {
            p.label
                .starts_with("[admin surfaces] the joiner's Spock wiring with goat_admin")
        });
        assert!(
            ph[wire].cmd.ends_with("spock-mesh-wire.yml --limit node-x"),
            "{}",
            ph[wire].cmd
        );
        assert!(
            early_wire < console
                && console < store
                && store < seed
                && seed < mirror
                && mirror < wire
                && wire < portal
                && portal < runner,
            "console, store, seed, founder mirror, joiner wiring, portal, runner: {:#?}",
            cmds()
        );
        assert_eq!(
            ph.iter()
                .filter(|p| p.cmd.contains(ADMIN_DB_SEED_PLAY))
                .count(),
            1
        );
        // No seed play in the checkout: refused before any phase.
        std::fs::remove_file(a.join(ADMIN_DB_SEED_PLAY)).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-463"),
            "{e}"
        );
        assert!(
            e.to_string().contains(&format!(
                "the seed of goat_admin from the founder (ops/ansible/{ADMIN_DB_SEED_PLAY})"
            )),
            "{e}"
        );
    }

    /// The goatnet's hub is the founder, zagros: its group declares its
    /// site_id and names itself the hub, and the checkout has the play that
    /// writes a joining site's id console client there.
    pub(super) fn console_hub_at_founder(repo: &Path) {
        let a = repo.join("ops/ansible");
        std::fs::write(
            a.join("group_vars/zagros_hosts/vars.yml"),
            "site_id: zagros\n",
        )
        .unwrap();
        std::fs::write(
            a.join("group_vars/zagros_hosts/hub.yml"),
            "goatnet_hub_site: zagros\n",
        )
        .unwrap();
        std::fs::write(a.join("site-oidc-client-at-hub.yml"), "---\n").unwrap();
    }

    /// The partition harness workflow's paths filter in the G3 fixtures: the
    /// files that decide a run.
    const G3_FILTER: [&str; 3] = [
        "ops/postgres/spock/**",
        "ops/goat-id-console/**",
        ".github/workflows/partition-harness.yml",
    ];

    /// The changes a G3 reader must refuse ([`g3_change`]), each with the file
    /// it touches, which the refusal names.
    pub(super) const G3_CHANGES: [(&str, &str); 6] = [
        ("committed", "ops/postgres/spock/a.sql"),
        ("uncommitted", "ops/postgres/spock/a.sql"),
        ("untracked", "ops/postgres/spock/new.sql"),
        ("untracked, excluded here", "ops/postgres/spock/new.sql"),
        ("behind a replace ref", "ops/postgres/spock/a.sql"),
        ("dropped from the filter", "ops/goat-id-console/main.go"),
    ];

    fn g3_workflow(paths: &[&str]) -> String {
        let items: String = paths.iter().map(|p| format!("      - '{p}'\n")).collect();
        format!("name: partition-harness\non:\n  pull_request:\n    paths:\n{items}  workflow_dispatch:\n")
    }

    /// git in `repo`, with no user or system configuration; its output.
    pub(super) fn g3_git(repo: &Path, args: &[&str]) -> String {
        let o = std::process::Command::new("git")
            .args([
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.org",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "init.defaultBranch=main",
                "-C",
            ])
            .arg(repo)
            .args(args)
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .output()
            .unwrap();
        assert!(
            o.status.success(),
            "git {args:?}: {}",
            String::from_utf8_lossy(&o.stderr)
        );
        String::from_utf8_lossy(&o.stdout).trim().to_string()
    }

    /// The gate G3 record the admin-write guard reads
    /// (`ops/ansible/files/island-write-class-g3.json`), with `passed` the
    /// classes that have passed, measured at a commit of `repo`: `repo` is
    /// made a git checkout holding a partition harness workflow and the files
    /// its filter names, all committed, and the record is committed after.
    pub(super) fn g3_record(repo: &Path, passed: &[&str]) {
        for (rel, text) in [
            (
                ".github/workflows/partition-harness.yml",
                g3_workflow(&G3_FILTER),
            ),
            ("ops/postgres/spock/a.sql", "select 1;\n".to_string()),
            ("ops/goat-id-console/main.go", "package main\n".to_string()),
        ] {
            let f = repo.join(rel);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, text).unwrap();
        }
        g3_git(repo, &["init", "-q"]);
        g3_git(repo, &["add", "-A"]);
        g3_git(repo, &["commit", "-q", "--allow-empty", "-m", "measured"]);
        let m = g3_git(repo, &["rev-parse", "HEAD"]);
        let map: serde_json::Map<String, serde_json::Value> = ["1", "2", "3", "4", "5"]
            .iter()
            .map(|c| (c.to_string(), serde_json::Value::Bool(passed.contains(c))))
            .collect();
        let f = repo.join("ops/ansible/files");
        std::fs::create_dir_all(&f).unwrap();
        std::fs::write(
            f.join("island-write-class-g3.json"),
            serde_json::json!({ "measured_at": m, "passed": map }).to_string(),
        )
        .unwrap();
        // The record and what a test lays out after it are not deciding files.
        g3_git(repo, &["add", "-A"]);
        g3_git(repo, &["commit", "-q", "--allow-empty", "-m", "the record"]);
    }

    /// One of [`G3_CHANGES`] made in a checkout [`g3_record`] laid out.
    pub(super) fn g3_change(repo: &Path, change: &str) {
        let (_, rel) = G3_CHANGES.iter().find(|(c, _)| *c == change).unwrap();
        match change {
            "committed" => {
                std::fs::write(repo.join(rel), "select 2;\n").unwrap();
                g3_git(repo, &["commit", "-q", "-am", change]);
            }
            "uncommitted" => std::fs::write(repo.join(rel), "select 2;\n").unwrap(),
            "untracked" => std::fs::write(repo.join(rel), "select 3;\n").unwrap(),
            "untracked, excluded here" => {
                std::fs::write(repo.join(rel), "select 3;\n").unwrap();
                std::fs::create_dir_all(repo.join(".git/info")).unwrap();
                std::fs::write(repo.join(".git/info/exclude"), format!("{rel}\n")).unwrap();
            }
            "behind a replace ref" => {
                std::fs::write(repo.join(rel), "select 2;\n").unwrap();
                g3_git(repo, &["commit", "-q", "-am", change]);
                let record = repo.join("ops/ansible/files/island-write-class-g3.json");
                let record: serde_json::Value =
                    serde_json::from_str(&std::fs::read_to_string(record).unwrap()).unwrap();
                let measured = record["measured_at"].as_str().unwrap();
                g3_git(repo, &["replace", measured, "HEAD"]);
            }
            _ => {
                let kept: Vec<&str> = G3_FILTER
                    .iter()
                    .copied()
                    .filter(|p| *p != "ops/goat-id-console/**")
                    .collect();
                std::fs::write(
                    repo.join(".github/workflows/partition-harness.yml"),
                    g3_workflow(&kept),
                )
                .unwrap();
                std::fs::write(repo.join(rel), "package main // changed\n").unwrap();
                g3_git(repo, &["commit", "-q", "-am", change]);
            }
        }
    }

    /// Each publisher join-node deploys is an end-state catalog service whose
    /// leaf the staging play stages, and its play is in this repository.
    #[test]
    fn each_publisher_is_a_catalog_service_with_its_play() {
        let text =
            std::fs::read_to_string(repo().join("ops/goatbuilder/endstate/catalog.yaml")).unwrap();
        let catalog: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
        for (name, play) in PUBLISHERS {
            assert!(
                catalog["services"].get(name).is_some(),
                "{name} is not an end-state catalog service"
            );
            assert!(
                STAGED_SERVICES.contains(&name),
                "{name}'s leaf is not staged"
            );
            assert!(
                repo().join("ops/ansible").join(play).is_file(),
                "no ops/ansible/{play}"
            );
        }
    }

    /// The not-run rows a joiner's plan prints for `node`, the heading left out.
    pub(super) fn not_run_rows(repo: &Path, o: &Options) -> Vec<String> {
        let ph = plan(repo, o).unwrap();
        not_run(repo, o, Some(&ph))
            .into_iter()
            .filter(|r| r.name == "not-run")
            .map(|r| r.detail)
            .collect()
    }

    /// Gate row I3, the declared set: every service the end-state model marks
    /// present on the node is either built by a step of the plan or named under
    /// the not-run heading. A catalog gap keeps its own line with its gate rows
    /// (the admin surfaces: I1, I4). A present service no step builds names gate
    /// row I3: on a single-host joiner (no `has_obs_host: true`) whose
    /// group_vars declare no `obs_colocated_site_zones`, that is also the obs
    /// stack the model places on the core node, whose step is skipped. A
    /// service the plan builds, one on another node, and one the site does not
    /// declare are not named.
    #[test]
    fn a_joiner_names_each_declared_service_its_plan_does_not_build() {
        let t = joiner_checkout();
        std::fs::write(
            t.path().join("ops/ansible/fabric-health-deploy.yml"),
            "---\n",
        )
        .unwrap();
        fake_model(
            t.path(),
            r#"{
                "zenoh-router": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "mesh-coredns": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "ory": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "netbird-mgmt": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "traefik": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "fabric-health": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "portal": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": {"row": "I1, I4", "why": "an admin surface waits"}},
                "netvis": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "prometheus": {"present": true, "class": "obs", "hosts": ["node-x"]},
                "goat-docs": {"present": true, "class": "mgmt", "hosts": ["node-y"]},
                "isitup": {"present": false, "class": "mgmt", "hosts": ["node-x"], "reason": "`isitup_enabled` is false in group_vars"},
                "spire": {"present": null, "class": "mgmt", "hosts": ["node-x"]}
            }"#,
        );
        let rows = not_run_rows(t.path(), &opts("zagros-b", "core", "zagros"));
        assert_eq!(
            rows,
            vec![
                "portal \u{2014} declared, not yet built at this site: an admin surface waits (gate row I1, I4)".to_string(),
                "isitup \u{2014} `isitup_enabled` is false in group_vars".to_string(),
                "netvis \u{2014} declared at node-x, and no join-node step builds it yet (gate row I3)".to_string(),
                "prometheus \u{2014} declared at node-x, and no join-node step builds it yet (gate row I3)".to_string(),
            ]
        );
    }

    /// A site with its own obs host (`has_obs_host: true`): a service the
    /// node's other class builds names that run (`join-node --class obs` from
    /// a core run, `--class core` from an obs run); one neither builds names
    /// gate row I3. Without `has_obs_host: true` the other class is never
    /// named, since its run would re-enrol a node already built.
    #[test]
    fn a_site_with_an_obs_host_names_the_other_class_run() {
        let t = joiner_checkout();
        let gv = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        let text = std::fs::read_to_string(&gv).unwrap();
        std::fs::write(&gv, format!("{text}has_obs_host: true\n")).unwrap();
        fake_model(
            t.path(),
            r#"{
                "zenoh-router": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "netvis": {"present": true, "class": "mgmt", "hosts": ["node-x"]},
                "prometheus": {"present": true, "class": "obs", "hosts": ["node-x"]}
            }"#,
        );
        let core = not_run_rows(t.path(), &opts("zagros-b", "core", "zagros"));
        assert_eq!(
            core,
            vec![
                "netvis \u{2014} declared at node-x, and no join-node step builds it yet (gate row I3)".to_string(),
                "prometheus \u{2014} declared at node-x, built by `join-node --class obs`, not by this run".to_string(),
            ]
        );
        let obs = not_run_rows(t.path(), &opts("zagros-b", "obs", "zagros"));
        assert!(
            !obs.iter().any(|d| d.starts_with("prometheus ")),
            "{obs:#?}"
        );
        assert!(obs.iter().any(|d| d == "zenoh-router \u{2014} declared at node-x, built by `join-node --class core`, not by this run"), "{obs:#?}");
        assert!(obs.iter().any(|d| d == "netvis \u{2014} declared at node-x, and no join-node step builds it yet (gate row I3)"), "{obs:#?}");
    }

    /// The site's bootstrap play builds admit-audit (site-bootstrap.yml,
    /// role admit-audit), so a joiner that declares it is not told it is
    /// unbuilt.
    #[test]
    fn the_bootstrap_play_builds_admit_audit() {
        let t = joiner_checkout();
        fake_model(
            t.path(),
            r#"{"admit-audit": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        assert_eq!(
            not_run_rows(t.path(), &opts("zagros-b", "core", "zagros")),
            vec![
                "nothing: the model names no gap here, and the site turns nothing off".to_string()
            ]
        );
    }

    /// A model that does not place the node on any host (an inventory that does
    /// not list it yet) is read by class: a core run is answerable for the
    /// mgmt-class services, an obs run for the obs-class ones.
    #[test]
    fn a_node_the_model_does_not_place_is_read_by_its_class() {
        let t = joiner_checkout();
        fake_model(
            t.path(),
            r#"{"zenoh-router": {"present": true, "class": "mgmt", "hosts": []}, "netvis": {"present": true, "class": "mgmt"}, "grafana": {"present": true, "class": "obs"}}"#,
        );
        let core = not_run_rows(t.path(), &opts("zagros-b", "core", "zagros"));
        assert_eq!(core, vec!["netvis \u{2014} declared at node-x, and no join-node step builds it yet (gate row I3)".to_string()]);
        let obs = not_run_rows(t.path(), &opts("zagros-b", "obs", "zagros"));
        assert!(
            !obs.iter()
                .any(|d| d.starts_with("grafana ") || d.starts_with("netvis ")),
            "{obs:#?}"
        );
    }

    /// A founder site's node is standup's to build: join-node names no
    /// declared service of its own there, only the model's gaps and what the
    /// site turns off.
    #[test]
    fn a_founder_sites_node_names_no_unbuilt_service() {
        let t = joiner_checkout();
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
            "goatnet_founder: true\nsite_enrollment_dns: netbird.example.net\n",
        )
        .unwrap();
        fake_model(
            t.path(),
            r#"{"netvis": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        assert_eq!(
            not_run_rows(t.path(), &opts("zagros-b", "core", "zagros")),
            vec![
                "nothing: the model names no gap here, and the site turns nothing off".to_string()
            ]
        );
    }

    /// The generic wrapper exists and sets site_id from bootstrap_site as a
    /// play variable on the import, which is what keeps other hosts' site_id.
    #[test]
    fn the_bootstrap_wrapper_sets_site_id_as_a_play_var() {
        let text =
            std::fs::read_to_string(repo().join("ops/ansible/site-bootstrap-for.yml")).unwrap();
        let docs: Vec<serde_yaml::Value> = serde_yaml::from_str(&text).unwrap();
        let import = docs
            .iter()
            .find(|d| d.get("ansible.builtin.import_playbook").is_some())
            .expect("an import_playbook entry");
        assert_eq!(
            import["ansible.builtin.import_playbook"].as_str(),
            Some("site-bootstrap.yml")
        );
        assert_eq!(
            import["vars"]["site_id"].as_str(),
            Some("{{ bootstrap_site }}")
        );
    }

    #[test]
    fn a_founder_breakglass_node_converges_its_class_only() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = join_node(&repo(), &opts("zagros-prod", "breakglass", "zagros_prod")).unwrap();
        let phases: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "phase")
            .map(|c| c.detail.as_str())
            .collect();
        assert_eq!(
            phases
                .iter()
                .filter(|p| p.contains("=== Phase 13 "))
                .count(),
            1
        );
        assert!(phases
            .iter()
            .any(|p| p.contains("[breakglass] break-glass node (ADR 1114")));
        let cmd = r
            .checks
            .iter()
            .filter(|c| c.name == "cmd")
            .find(|c| c.detail.contains("breakglass-nodes.yml"))
            .unwrap();
        assert!(
            cmd.detail
                .contains("-e target=zagros_prod_breakglass_hosts -l node-x"),
            "{}",
            cmd.detail
        );
    }

    /// An obs node's baseline, kmod and gates name the obs group, never the
    /// core group: `-e target=<core> -l <obs node>` matches no host and the
    /// play passes having done nothing.
    #[test]
    fn an_obs_node_runs_every_host_phase_against_the_obs_group() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = join_node(&repo(), &opts("zagros-prod", "obs", "zagros_prod")).unwrap();
        let cmds: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "cmd")
            .map(|c| c.detail.as_str())
            .collect();
        assert!(
            cmds.iter()
                .all(|c| !c.contains("target=zagros_prod_hosts ")),
            "{cmds:?}"
        );
        assert!(
            cmds.iter()
                .any(|c| c.contains("mgmt-host-baseline.yml -e target=zagros_prod_obs_hosts")),
            "{cmds:?}"
        );
        assert!(
            cmds.iter().any(|c| c.contains(
                "standup-config-preflight.py' zagros_prod_hosts --obs zagros_prod_obs_hosts"
            )),
            "{cmds:?}"
        );
    }

    /// Phase 12 refuses any TBD_ left in the node's group_vars (a TBD mesh_ip_a
    /// carries no node name), and phase 7 refuses only the unnamed default CA,
    /// not the `dev-` key-mode prefix every goatnet's CA id carries.
    #[test]
    fn the_tbd_and_ca_gates_test_what_they_name() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = join_node(&repo(), &opts("uk", "core", "zagros")).unwrap();
        let cmds: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "cmd")
            .map(|c| c.detail.as_str())
            .collect();
        let p12 = cmds.iter().find(|c| c.contains("TBD_")).unwrap();
        assert!(
            p12.contains("! grep -rnE '^[^#]*TBD_'")
                && p12.contains("_hosts/' >&2 && ! grep -n 'TBD_'"),
            "{p12}"
        );
        let p7 = cmds.iter().find(|c| c.contains("ca_id:")).unwrap();
        assert!(p7.contains("-goat-ca-") && !p7.contains("\"?dev-'"), "{p7}");
    }

    /// No secret is expanded onto a command line: phase 13 reads them inside
    /// the play (ansible's env lookup, after with-secrets has resolved them),
    /// and the phase 9 preflight gets the key over stdin with the real apex.
    #[test]
    fn secrets_stay_off_argv_and_the_preflight_checks_the_real_apex() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = join_node(&repo(), &opts("uk", "core", "zagros")).unwrap();
        let cmds: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "cmd")
            .map(|c| c.detail.as_str())
            .collect();
        assert!(
            cmds.iter().all(|c| !c.contains("_PG_PASS)")
                && !c.contains("_NB_ENCKEY)")
                && !c.contains("_BKP_KEY)")),
            "{cmds:?}"
        );
        assert!(
            cmds.iter()
                .any(|c| c.contains("lookup(\"env\", \"") && c.contains("_PG_PASS\")")),
            "{cmds:?}"
        );
        let p9 = cmds
            .iter()
            .find(|c| c.contains("preflight-enrollment.sh"))
            .unwrap();
        assert!(
            p9.contains("NETBIRD_MANAGEMENT_URL=")
                && p9.contains("| ssh ")
                && p9.ends_with("'bash -s'"),
            "{p9}"
        );
    }

    #[test]
    fn via_door_uses_the_door_inventory_and_opens_the_door_first() {
        let t = joiner_checkout();
        let o = Options {
            via: "door",
            ..opts("zagros-b", "core", "zagros")
        };
        let r = execute(t.path(), &o).unwrap();
        // After the banner, the local probes that read the run's inputs, the
        // drawing of the run's graph and the fresh-source check (it reads the
        // checkout and the trunk remote, no host), the door is the first step:
        // before any phase reaches a host.
        let first = r
            .checks
            .iter()
            .position(|c| {
                c.name != "banner"
                    && c.name != "probe-ran"
                    && c.name != "graph"
                    && c.name != "probe"
            })
            .unwrap();
        assert_eq!(
            r.checks[first].name,
            "door",
            "{:?}",
            r.checks.iter().map(|c| &c.name).collect::<Vec<_>>()
        );
        assert!(
            r.checks[first]
                .detail
                .contains("open the env door to zagros"),
            "{}",
            r.checks[first].detail
        );
        assert!(
            r.checks[first + 1]
                .detail
                .ends_with("/ops/scripts/door-open.sh' zagros"),
            "{}",
            r.checks[first + 1].detail
        );
        // (Phase 12 still reads the mesh inventory for TBD_: the node's mesh row
        // is owed whichever way this machine reaches it. No play is given it.)
        let plays: Vec<Phase> = plan(t.path(), &o)
            .unwrap()
            .into_iter()
            .filter(|p| p.cmd.contains("ansible-preflight.sh"))
            .collect();
        assert!(plays.len() >= 6);
        let rec = plan(t.path(), &o)
            .unwrap()
            .into_iter()
            .find(|p| p.n == 10 && p.kind == "T")
            .unwrap();
        assert!(
            rec.cmd.ends_with(" --add-missing --no-mint"),
            "the mesh row is owed through the door too: {}",
            rec.cmd
        );
        for ph in plays {
            assert!(
                !ph.cmd.contains("mgmt-hosts-mesh.ini"),
                "phase {}: {}",
                ph.n,
                ph.cmd
            );
            assert!(
                ph.cmd
                    .contains("-i inventory/mgmt-hosts.ini -i inventory/doors-groupvars.ini"),
                "phase {}: {}",
                ph.n,
                ph.cmd
            );
        }
        // The default stays the mesh, with no door step.
        let mesh = opts("zagros-b", "core", "zagros");
        let r = execute(t.path(), &mesh).unwrap();
        assert!(r.checks.iter().all(|c| c.name != "door"));
        for ph in plan(t.path(), &mesh).unwrap() {
            assert!(
                !ph.cmd.contains("doors-groupvars.ini"),
                "phase {}: {}",
                ph.n,
                ph.cmd
            );
        }
        let bad = Options {
            via: "tunnel",
            ..opts("zagros-b", "core", "zagros")
        };
        assert!(execute(t.path(), &bad)
            .unwrap_err()
            .to_string()
            .contains("--via 'tunnel'"));
    }

    /// Phase 2 probes key auth + NOPASSWD sudo first and seeds only when the
    /// probe fails; the dry-run prints the probe.
    #[test]
    fn the_key_seed_is_skipped_when_the_box_already_takes_the_key() {
        let t = joiner_checkout();
        let o = Options {
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "core", "zagros")
        };
        let p2 = plan(t.path(), &o)
            .unwrap()
            .into_iter()
            .find(|p| p.n == 2)
            .unwrap();
        assert!(p2.cmd.starts_with("if ssh -o BatchMode=yes -o ConnectTimeout=10 <deploy.ssh_user>@192.0.2.9 sudo -n true; then echo"), "{}", p2.cmd);
        assert!(
            p2.cmd.contains("seed skipped")
                && p2.cmd.contains("else '")
                && p2.cmd.contains(
                    "seed-ssh-key.sh' <deploy.ssh_user>@192.0.2.9 ZAGROS_B_NODE_PASS; fi"
                ),
            "{}",
            p2.cmd
        );
        let r = execute(t.path(), &o).unwrap();
        assert!(r
            .checks
            .iter()
            .any(|c| c.name == "cmd" && c.detail.contains("sudo -n true")));
    }

    #[test]
    fn an_unknown_class_and_a_run_without_an_address_are_refused() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        assert!(join_node(&repo(), &opts("zagros-prod", "router", "zagros_prod")).is_err());
        let o = Options {
            dry_run: false,
            ..opts("zagros-prod", "core", "zagros_prod")
        };
        assert!(join_node(&repo(), &o)
            .unwrap_err()
            .to_string()
            .contains("--address"));
    }

    /// `chronyc -c tracking` of a node following 192.0.2.123 (or `refid`),
    /// with the given system time offset in seconds and leap status.
    fn chrony_csv(refid: &str, offset: &str, leap: &str) -> String {
        format!("{refid},192.0.2.123,3,1700000000.0,{offset},0.0,0.0,0.0,0.0,0.0,0.010,0.002,64.0,{leap}")
    }

    /// Phase 3's clock step, run as join-node runs it, on a checkout that
    /// carries the real script and the federation preflight's clock code. ssh
    /// runs the remote line here; chronyc and timedatectl print `chrony` and
    /// `timedatectl`, or answer nothing (exit 1) when they are empty.
    fn run_clock_step(chrony: &str, timedatectl: &str, budget: Option<&str>) -> (i32, String) {
        let t = joiner_checkout();
        for f in [
            "ops/scripts/join-node-clock-check.py",
            "ops/federation/standup/preflight_live.py",
            "ops/federation/standup/ca_key_source.py",
        ] {
            std::fs::create_dir_all(t.path().join(f).parent().unwrap()).unwrap();
            std::fs::copy(repo().join(f), t.path().join(f)).unwrap();
        }
        std::fs::create_dir_all(t.path().join("ops/goatbuilder")).unwrap();
        std::fs::write(
            t.path().join("ops/goatbuilder/goatbuilder.yaml"),
            "deploy:\n  ssh_user: operator\n",
        )
        .unwrap();
        let bin = t.path().join("bin");
        crate::test_support::executable(
            &bin.join("ssh"),
            "#!/bin/sh\nfor a; do last=\"$a\"; done\nexec sh -c \"$last\"\n",
        );
        crate::test_support::executable(&bin.join("chronyc"), "#!/bin/sh\n[ -n \"$FAKE_CHRONY\" ] || { echo '506 Cannot talk to daemon' >&2; exit 1; }\nprintf '%s\\n' \"$FAKE_CHRONY\"\n");
        crate::test_support::executable(&bin.join("timedatectl"), "#!/bin/sh\n[ -n \"$FAKE_TIMEDATECTL\" ] || exit 1\nprintf '%s\\n' \"$FAKE_TIMEDATECTL\"\n");
        let o = Options {
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "core", "zagros")
        };
        let step = plan(t.path(), &o)
            .unwrap()
            .into_iter()
            .find(|p| p.cmd.contains("join-node-clock-check.py"))
            .expect("a clock step");
        assert_eq!((step.n, step.kind), (3, "GATE"));
        assert!(
            step.cmd
                .ends_with("join-node-clock-check.py' node-x operator@192.0.2.9"),
            "{}",
            step.cmd
        );
        let mut c = Command::new("bash");
        c.args(["-euo", "pipefail", "-c", &step.cmd])
            .current_dir(t.path())
            .env("PATH", format!("{}:/usr/bin:/bin", bin.display()))
            .env("FAKE_CHRONY", chrony)
            .env("FAKE_TIMEDATECTL", timedatectl)
            .env_remove("JOIN_NODE_CLOCK_BUDGET_MS");
        if let Some(b) = budget {
            c.env("JOIN_NODE_CLOCK_BUDGET_MS", b);
        }
        let out = c.output().unwrap();
        (
            out.status.code().unwrap_or(-1),
            format!(
                "{}{}",
                String::from_utf8_lossy(&out.stdout),
                String::from_utf8_lossy(&out.stderr)
            ),
        )
    }

    /// ADR 1232: before phase 4 changes anything on the node, phase 3 reads
    /// its clock. A node synchronized to an outside reference and within the
    /// budget passes, and the line prints its offset; the budget can be
    /// raised, never past the router's 500 ms limit.
    #[test]
    fn a_synchronized_clock_within_budget_passes_and_prints_its_offset() {
        let (rc, out) = run_clock_step(&chrony_csv("C0000201", "-0.012345678", "Normal"), "", None);
        assert_eq!(rc, 0, "{out}");
        assert!(out.contains(">> clock: node-x offset 12.3 ms (chrony, stratum 3, reference 192.0.2.123); budget 250 ms of the 500 ms router limit"), "{out}");
        let (rc, out) = run_clock_step(
            &chrony_csv("C0000201", "0.312300000", "Normal"),
            "",
            Some("400"),
        );
        assert_eq!(rc, 0, "{out}");
        assert!(
            out.contains("offset 312.3 ms") && out.contains("budget 400 ms"),
            "{out}"
        );
        let (rc, out) = run_clock_step(&chrony_csv("C0000201", "0.0", "Normal"), "", Some("900"));
        assert_eq!(rc, 2, "{out}");
        assert!(out.contains("JOIN_NODE_CLOCK_BUDGET_MS: 900 is not a whole number of milliseconds from 1 to 500"), "{out}");
    }

    /// Over the budget, unsynchronized, or following only its own clock: the
    /// node is refused with GB-297, which names the node as the run names it,
    /// what was measured, the budget and the router limit, and says to repair
    /// time synchronization on that node. The failed phase reads as GB-297.
    #[test]
    fn a_clock_over_budget_or_unsynchronized_is_refused_with_gb_297() {
        for (chrony, measured) in [
            (
                chrony_csv("C0000201", "0.312300000", "Normal"),
                "offset 312.3 ms from UTC, over the budget",
            ),
            (
                chrony_csv("00000000", "0.0", "Not synchronised"),
                "not synchronized (chrony leap status Not synchronised, no reference)",
            ),
            (
                chrony_csv("7F7F0101", "0.0", "Normal"),
                "not synchronized (chrony follows only this host's own local clock)",
            ),
        ] {
            let (rc, out) = run_clock_step(&chrony, "NTPSynchronized=yes", None);
            assert_eq!(rc, 1, "{out}");
            assert!(
                out.starts_with(&format!(
                    "GB-297: node-x's clock is {measured}; budget 250 ms, router limit 500 ms"
                )),
                "{out}"
            );
            assert!(
                out.contains("fix: repair time synchronization on node-x"),
                "{out}"
            );
            let f = crate::explain_phase::failed_phase("join-node", "3", &out, None)
                .expect("phase 3 is in the catalog");
            assert_eq!(f.code.as_deref(), Some("GB-297"), "{out}");
        }
    }

    /// When chronyd does not answer, systemd's flag decides; it gives no
    /// offset, and the line says so. Not synchronized there is refused too.
    #[test]
    fn timedatectl_decides_when_chrony_does_not_answer() {
        let (rc, out) = run_clock_step("", "NTPSynchronized=yes", None);
        assert_eq!(rc, 0, "{out}");
        assert!(
            out.contains(">> clock: node-x synchronized (timedatectl; it reports no offset)"),
            "{out}"
        );
        let (rc, out) = run_clock_step("", "NTPSynchronized=no", None);
        assert_eq!(rc, 1, "{out}");
        assert!(
            out.starts_with(
                "GB-297: node-x's clock is not synchronized (timedatectl NTPSynchronized=no)"
            ),
            "{out}"
        );
    }

    /// A clock no time service answers for is never a pass: the run goes on,
    /// as join-node does for any fact it could not read, and the line says
    /// NOT verified and which commands it tried.
    #[test]
    fn an_unreadable_clock_is_not_verified_never_passed() {
        let (rc, out) = run_clock_step("", "", None);
        assert_eq!(rc, 0, "{out}");
        assert!(out.contains(">> clock: node-x: NOT verified, not read: no time service answered (tried chronyc -c tracking and timedatectl show -p NTPSynchronized -p TimeUSec)"), "{out}");
        assert!(!out.contains("budget"), "{out}");
    }
}
