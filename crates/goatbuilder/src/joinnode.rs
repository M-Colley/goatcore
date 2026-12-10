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
use crate::standup::{sh_quote, sh_word};
use crate::targets::{self, TargetType, Targets, Values};
use crate::{Check, Report, EXIT_OK, EXIT_REFUSED};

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

/// The inventories a play is given for each transport. Base inventory first
/// (group membership, site facts, router_role): the goatnet's, then the one
/// the node's type declares (`typed`, ` -i <file>` or empty), which names the
/// type's group and its machines; then exactly one transport override, last,
/// so the node is reached by it. Passing both overrides lets whichever loads
/// last win silently. `usb` reaches the goatnet's hosts over the mesh; the
/// node's own line, over the Android debug bridge, is added for the phases
/// before it has a mesh address (`usb_base`).
fn inventories(via: &str, typed: &str) -> String {
    let over = match via {
        "door" => "inventory/doors-groupvars.ini",
        _ => "inventory/mgmt-hosts-mesh.ini",
    };
    format!("-i inventory/mgmt-hosts.ini{typed} -i {over}")
}

/// The inventories of phases 11 to 14 for a type reached at its declared
/// address (`reach: declared`): the type's own inventory last, after the
/// transport's override, so the node's own line there (its LAN or
/// out-of-band address) wins, and the goatnet's other hosts are still reached
/// by the transport.
fn declared_inventories(via: &str, typed: &str) -> String {
    let over = match via {
        "door" => "inventory/doors-groupvars.ini",
        _ => "inventory/mgmt-hosts-mesh.ini",
    };
    format!("-i inventory/mgmt-hosts.ini -i {over}{typed}")
}

/// The node's line in the mesh inventory when its address is a placeholder
/// (`TBD_<SITE>_MESH_IP_A`) or anything else that is not an address, and why
/// a `--via mesh` run before enrolment is refused with it (GB-606): every phase
/// before enrolment loads the mesh inventory after the goatnet's, so the line
/// would win over the node's LAN address and the first play would fail on a
/// host name nothing resolves. Phase 10 writes the line with the enrolled
/// address (`standup-mesh-record.py --add-missing`).
fn mesh_placeholder(repo: &Path, node: &str) -> Option<String> {
    let rel = "inventory/mgmt-hosts-mesh.ini";
    let (group, t, a) = mesh_line(repo, node)?;
    if usable_address(&a) {
        return None;
    }
    Some(format!("GB-606: ops/ansible/{rel} declares the node before it is enrolled, `{t}` under [{group}], and {a:?} is not an address. Every phase before enrolment (5 to 10) loads that inventory after the goatnet's, so the line wins over the node's LAN address and the first play fails on a host name nothing resolves. Remove the line: phase 10 writes it with the address the node enrols at. Nothing was changed."))
}

/// The node's first line in the mesh inventory that gives it an
/// `ansible_host`, as (its group, the line, the value). None when the file or
/// such a line is not there.
fn mesh_line(repo: &Path, node: &str) -> Option<(String, String, String)> {
    let text =
        std::fs::read_to_string(repo.join("ops/ansible/inventory/mgmt-hosts-mesh.ini")).ok()?;
    let mut group = String::new();
    for line in text.lines() {
        let t = line.trim();
        if let Some(name) = t.strip_prefix('[').and_then(|r| r.strip_suffix(']')) {
            group = name.to_string();
            continue;
        }
        let mut words = t.split_whitespace();
        if words.next() != Some(node) {
            continue;
        }
        if let Some(a) = words
            .find_map(|w| w.strip_prefix("ansible_host="))
            .map(|v| v.trim_matches(|c| c == '"' || c == '\''))
        {
            return Some((group, t.to_string(), a.to_string()));
        }
    }
    None
}

/// The sign-in step a joining site's run ends with once it has deployed the
/// site's read-only NetBird dashboard (phase 13's `dashboard-deploy.yml`
/// step): the dashboard's address, the founder's login (accounts replicate
/// from the founder; no bootstrap password is made at a joiner), and the
/// one /etc/hosts line with the four names a sign-in resolves
/// (standup::dashboard_host_names) at the node's mesh address, the one phase
/// 10 records in the mesh inventory. Before that address is recorded (a dry
/// run, or a node not yet enrolled), the line names where it comes from.
/// None when the plan deploys no dashboard.
fn dashboard_sign_in(repo: &Path, o: &Options, phases: &[Phase]) -> Option<String> {
    if !phases
        .iter()
        .any(|p| p.n == 13 && p.cmd.contains("dashboard-deploy.yml"))
    {
        return None;
    }
    let site_group = format!("{}_hosts", o.site.replace('-', "_"));
    let var = |k: &str| {
        crate::federate::preflight::group_var(repo, &site_group, k)
            .or_else(|| crate::federate::preflight::group_var(repo, "all", k))
    };
    let id = var("site_id").unwrap_or_else(|| o.site.to_string());
    let zone = var("site_dns_zone").unwrap_or_default();
    let founder = var("join_founder_site").unwrap_or_else(|| "the founder".to_string());
    let names = crate::standup::dashboard_host_names(&id, &zone);
    let dashboard = names.split(' ').next().unwrap_or_default();
    let node = o.node;
    let addr = mesh_line(repo, node).map(|(_, _, a)| a).filter(|a| usable_address(a) && a.parse::<std::net::IpAddr>().is_ok()).unwrap_or_else(|| format!("<{node}'s mesh address, which phase 10 records in ops/ansible/inventory/mgmt-hosts-mesh.ini>"));
    Some(format!("sign in to {}'s NetBird dashboard at https://{dashboard}/ with the login you use at {founder}: accounts replicate from the founder, so this site has no bootstrap password and no first login. Where this machine does not resolve the four names a sign-in uses, pin them in /etc/hosts as one line: '{addr} {names}'", o.site))
}

/// An address join-node may put in a command as it is: an IP address or a
/// host name, no shell or ssh option in it.
fn usable_address(a: &str) -> bool {
    !a.is_empty()
        && !a.starts_with('-')
        && a.len() <= 253
        && a.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | ':' | '-'))
}

/// The address a machine nothing may reach over the mesh is reached at once
/// it is enrolled, and why a run is refused without one (GB-432): the type's
/// inventory gives the node none, gives it one that is not an address, gives
/// it one --address contradicts, or gives it the node's own mesh address.
fn declared_reach(
    repo: &Path,
    target: &TargetType,
    o: &Options,
) -> std::result::Result<String, String> {
    let group = target.group(o.site);
    let Some(rel) = target.inventory(o.site) else {
        return Err(format!("GB-432: --class {} is reached after enrolment at the address its site declares for it, and its type declares no inventory to declare it in. Nothing was changed.", o.class));
    };
    let Some(a) = target.declared_address(repo, o.site, o.node) else {
        return Err(format!("GB-432: --class {} is reached after enrolment (phases 11 to 14) at its LAN or out-of-band address, never over the mesh, and ops/ansible/{rel} declares none for {} under [{group}]: add the line `{} ansible_host=<its LAN or out-of-band address>` there. Nothing was changed.", o.class, o.node, o.node));
    };
    if !usable_address(&a) {
        return Err(format!("GB-432: ops/ansible/{rel} declares {} at {a:?} under [{group}], which is not an IP address or a host name. Nothing was changed.", o.node));
    }
    if let Some(given) = o.address.filter(|g| *g != a) {
        return Err(format!("GB-432: --address {given} is not the address ops/ansible/{rel} declares for {} under [{group}] ({a}): a --class {} node is reached at one address before and after enrolment; correct one of them. Nothing was changed.", o.node, o.class));
    }
    let mesh = targets::ini_address(
        &repo.join("ops/ansible/inventory/mgmt-hosts-mesh.ini"),
        &group,
        o.node,
    );
    if mesh.as_deref() == Some(a.as_str()) {
        return Err(format!("GB-432: ops/ansible/{rel} declares {} at {a}, the address the mesh inventory records for it: a --class {} node is reached at its LAN or out-of-band address, never over the mesh. Nothing was changed.", o.node, o.class));
    }
    Ok(a)
}

/// The step that opens the env door, printed first in a `--via door` plan and
/// run before the first phase (door-open.sh reuses a door already open).
fn door_open_cmd(repo: &Path, env: &str) -> String {
    format!("'{}/ops/scripts/door-open.sh' {env}", repo.display())
}

/// A machine class whose node is the Linux VM on an Android phone: `phone`,
/// the full core joiner, and `phone-peer`, a mesh peer of a site that is not a
/// replication member (docs/design/phone-peer-profile.md). Both are reached
/// over USB until enrolled, and phase 2 prepares the VM for both.
pub(crate) fn on_phone(class: &str) -> bool {
    matches!(class, "phone" | "phone-peer")
}

/// Where a `--via usb` run keeps what it writes for the node, in the state
/// directory: `<base>.ssh` (the SSH configuration), `<base>.ini` (the Ansible
/// inventory line) and `<base>.known_hosts`.
pub(crate) fn usb_base(repo: &Path, site: &str, node: &str) -> String {
    format!(
        "{}/join-node-{site}-{node}-usb",
        crate::settings::state_dir_abs(repo)
    )
}

/// The step that writes the node's SSH configuration and inventory line,
/// printed first in a `--via usb` plan and run before the first phase (it
/// writes the same two files every time).
fn usb_setup_cmd(repo: &Path, o: &Options) -> String {
    format!(
        "'{}/ops/scripts/phone-node-ssh.sh' --write {} --node {}",
        repo.display(),
        sh_quote(&usb_base(repo, o.site, o.node)),
        o.node
    )
}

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

/// The names `cmd` passes to a play through Ansible's `lookup("env", "NAME")`,
/// in either quote style.
fn env_lookups(cmd: &str) -> std::collections::BTreeSet<String> {
    let re =
        regex::Regex::new(r#"lookup\(\s*["']env["']\s*,\s*["']([A-Za-z_][A-Za-z0-9_]*)["']\s*\)"#)
            .expect("a valid pattern");
    re.captures_iter(cmd).map(|c| c[1].to_string()).collect()
}

/// What the secrets posture answers for [`secret_lookup_refusal`]; each is
/// asked only when a phase reads a name this environment does not hold.
struct PostureProbe<'a> {
    /// The declared store, or `None` when the posture could not answer.
    store: &'a dyn Fn() -> Option<String>,
    /// goatbuilder already runs under ops/scripts/with-secrets.
    resolved: bool,
    /// Which of the names have a value or a reference under the posture.
    available: &'a dyn Fn(&[String]) -> std::collections::HashSet<String>,
    /// How to supply the names under the posture, in its own words.
    hint: &'a dyn Fn(&[String]) -> String,
}

/// GB-478 for the first phase in `from..=to` that passes a name to its play
/// through `lookup("env")` when the play would get no value for it. A value
/// store (env-file, git-crypt, sops) is loaded by ansible-preflight.sh itself,
/// so only a name that store lacks is refused. A reference store is resolved
/// by ansible-preflight.sh only when a reference is already in the
/// environment, so a name this environment does not hold is refused, naming
/// the fix: run goatbuilder under ops/scripts/with-secrets (`rerun`, prefixed).
/// Under with-secrets already, or the `env` store, a missing name is one the
/// posture lacks.
fn secret_lookup_refusal(
    phases: &[Phase],
    from: u32,
    to: u32,
    get: &dyn Fn(&str) -> Option<String>,
    posture: &PostureProbe,
    rerun: &str,
) -> Option<anyhow::Error> {
    let mut first: Option<&Phase> = None;
    let mut names = std::collections::BTreeSet::new();
    for p in phases
        .iter()
        .filter(|p| p.n >= from && p.n <= to && p.kind != "MANUAL")
    {
        let missing: Vec<String> = env_lookups(&p.cmd)
            .into_iter()
            .filter(|n| get(n).is_none_or(|v| v.is_empty()))
            .collect();
        if !missing.is_empty() {
            first.get_or_insert(p);
            names.extend(missing);
        }
    }
    let ph = first?;
    let names: Vec<String> = names.into_iter().collect();
    let store = (posture.store)();
    let them = |n: usize| if n == 1 { "it" } else { "them" };
    let text = if posture.resolved
        || matches!(
            store.as_deref(),
            Some("env-file" | "git-crypt" | "sops" | "env")
        ) {
        let held = (posture.available)(&names);
        let lacking: Vec<String> = names
            .iter()
            .filter(|n| !held.contains(*n))
            .cloned()
            .collect();
        if lacking.is_empty() {
            return None;
        }
        format!(
            "phase {} (\"{}\") passes {} to its play through lookup(\"env\"), and the secrets posture holds no value for {}: the play would stop on the empty value partway through the node. No phase has run. {}, then re-run",
            ph.n,
            ph.label,
            lacking.join(", "),
            them(lacking.len()),
            (posture.hint)(&lacking)
        )
    } else {
        format!(
            "phase {} (\"{}\") passes {} to its play through lookup(\"env\"), and this environment holds neither a value nor a reference for {}. Under the {} secrets posture, ansible-preflight.sh resolves only references already in the environment, so the play would get an empty value and stop partway through the node. No phase has run. Run goatbuilder under the injector, which reads the checkout's .envrc.local.d/*.refs and resolves each reference: ops/scripts/with-secrets {rerun}",
            ph.n,
            ph.label,
            names.join(", "),
            them(names.len()),
            store.as_deref().unwrap_or("declared"),
        )
    };
    Some(goat_errors::coded("GB-478", text).into())
}

/// GB-369 for the first phase in `from..=to` whose command reads, as `$NAME`
/// or `${NAME}`, a variable `get` does not hold: bash runs each phase with
/// `-u`, so that phase would stop on `NAME: unbound variable` before its
/// program starts, partway through the node. A manual phase runs nothing.
fn unset_variable_refusal(
    phases: &[Phase],
    from: u32,
    to: u32,
    get: &dyn Fn(&str) -> Option<String>,
) -> Option<anyhow::Error> {
    let (ph, names) = phases
        .iter()
        .filter(|p| p.n >= from && p.n <= to && p.kind != "MANUAL")
        .find_map(|p| {
            let names = crate::envrefs::unset(&p.cmd, get);
            (!names.is_empty()).then_some((p, names))
        })?;
    let (verb, them) = if names.len() == 1 {
        ("is", "it")
    } else {
        ("are", "each")
    };
    Some(
        goat_errors::coded(
            "GB-369",
            format!(
                "phase {} (\"{}\") reads {}, which {verb} not set in this environment: bash would stop on {them} before the phase's command starts, so no phase has run. export {} (or keep {them} under your secrets posture and run goatbuilder through ops/scripts/with-secrets), then re-run",
                ph.n,
                ph.label,
                names.join(", "),
                names.iter().map(|n| format!("{n}=<value>")).collect::<Vec<_>>().join(" "),
            ),
        )
        .into(),
    )
}

/// The probe a real run starts before any phase: can the python3 on PATH import yaml (GB-610).
fn yaml_probe() -> Cmd {
    let mut c = Cmd::new("python3");
    // The caller's directory leaves sys.path first (`-c` puts it there), so a
    // stray yaml.py there neither passes the probe nor runs. PYTHONPATH and user
    // site-packages stay, as the phases' python3 has them.
    c.args(["-c", "import sys; sys.path.pop(0); import yaml"]);
    c
}

/// GB-610: the first phase in range (not a manual one) that runs a script
/// with the `python3` on PATH, when that `python3` cannot import yaml. The
/// scripts need PyYAML; a run would otherwise stop at that phase partway
/// through the node. `other` is an interpreter that can, when one was found.
fn python_refusal(
    phases: &[Phase],
    from: u32,
    to: u32,
    python3_has_yaml: bool,
    other: Option<&str>,
) -> Option<anyhow::Error> {
    if python3_has_yaml {
        return None;
    }
    let runs_python3 = |cmd: &str| {
        cmd.split_whitespace()
            .any(|w| w.rsplit(['$', '(', '{', '=']).next() == Some("python3"))
    };
    let ph = phases
        .iter()
        .find(|p| p.n >= from && p.n <= to && p.kind != "MANUAL" && runs_python3(&p.cmd))?;
    let found = other
        .map(|o| format!(" {o} can, but the phases run python3 from PATH."))
        .unwrap_or_default();
    let fix = match other.and_then(activation_line) {
        Some(line) => format!("Activate its environment in this terminal with `{line}`, or install PyYAML for this python3 (pip install pyyaml), then re-run"),
        None => "Activate the Python environment that carries PyYAML in this terminal, or install it for this python3 (pip install pyyaml), then re-run".to_string(),
    };
    Some(
        goat_errors::coded(
            "GB-610",
            format!(
                "phase {} (\"{}\") runs a script with python3, and the python3 on this PATH cannot import yaml (PyYAML), so the run would stop there partway through the node; no phase has run.{found} {fix}",
                ph.n, ph.label,
            ),
        )
        .into(),
    )
}

/// The line that activates the virtual environment `python` belongs to: the
/// `activate` script beside it, when there is one.
fn activation_line(python: &str) -> Option<String> {
    let activate = Path::new(python).parent()?.join("activate");
    activate
        .is_file()
        .then(|| format!(". {}", sh_word(&activate.display().to_string())))
}

/// What a plan prints where `--address` is left out and nothing declares the node's address.
const NO_ADDRESS: &str = "<the node's LAN address>";

/// GB-242 for a run without `--address`: only when a phase in range reaches
/// the node at its LAN address (phases before 12, and phase 14 through the
/// env door). A resume from phase 12 on reaches it at its mesh address.
fn address_refusal(phases: &[Phase], from: u32, to: u32) -> Option<anyhow::Error> {
    let ph = phases
        .iter()
        .find(|p| p.n >= from && p.n <= to && p.cmd.contains(NO_ADDRESS))?;
    Some(goat_errors::coded("GB-242", format!("--address <the node's LAN address> is required to run phase {} (\"{}\"), which reaches the node there (phase 1 says how to find it); --dry-run plans without it", ph.n, ph.label)).into())
}

/// The roster the host baseline seeds and asserts non-empty
/// (ops/ansible/group_vars/all.yml reads it into admin_authorized_keys).
const ADMIN_ROSTER: &str = "PLATFORM_ADMIN_SSH_PUBKEYS";

/// Whether a group_vars or host_vars file other than group_vars/all.yml (which
/// reads ADMIN_ROSTER) sets admin_authorized_keys itself: the play then takes
/// that list, and this check leaves the judgement to it.
fn admin_roster_declared(repo: &Path) -> bool {
    fn walk(dir: &Path, skip: &Path) -> bool {
        let Ok(rd) = std::fs::read_dir(dir) else {
            return false;
        };
        rd.flatten().any(|e| {
            let p = e.path();
            if p.is_dir() {
                return walk(&p, skip);
            }
            p != skip
                && std::fs::read_to_string(&p)
                    .is_ok_and(|t| t.lines().any(|l| l.starts_with("admin_authorized_keys:")))
        })
    }
    let a = repo.join("ops/ansible");
    walk(&a.join("group_vars"), &a.join("group_vars/all.yml"))
        || walk(&a.join("host_vars"), Path::new(""))
}

/// GB-477 when a phase in `from..=to` runs the host baseline and the
/// platform-admin roster has no key: ADMIN_ROSTER has no value or reference
/// (`have`) and no group_vars or host_vars file sets admin_authorized_keys.
/// The baseline asserts the roster only after its upgrades, about a hundred
/// tasks into the node; this refuses before phase 1 changes anything.
fn admin_roster_refusal(
    repo: &Path,
    phases: &[Phase],
    from: u32,
    to: u32,
    have: &dyn Fn(&str) -> Option<String>,
) -> Option<anyhow::Error> {
    let ph = phases.iter().find(|p| {
        p.n >= from && p.n <= to && p.kind != "MANUAL" && p.cmd.contains("mgmt-host-baseline.yml")
    })?;
    if have(ADMIN_ROSTER).is_some_and(|v| v.lines().any(|l| !l.trim().is_empty()))
        || admin_roster_declared(repo)
    {
        return None;
    }
    Some(
        goat_errors::coded(
            "GB-477",
            format!(
                "phase {} (\"{}\") seeds the platform-admin roster into the node's authorized_keys and refuses an empty one, and the roster is empty: {ADMIN_ROSTER} has no value under this secrets posture, and no group_vars or host_vars file sets admin_authorized_keys. No phase has run. Set {ADMIN_ROSTER} to the platform admins' SSH public keys, one per line (ops/ansible/group_vars/all.yml reads it), then re-run",
                ph.n, ph.label
            ),
        )
        .into(),
    )
}

/// Where NetBird's client writes the SSH client configuration of the machine it
/// runs on (NetBird's own fixed path, the same on every machine).
pub(crate) const NETBIRD_SSH_CONFIG: &str = "/etc/ssh/ssh_config.d/99-netbird.conf";

/// The command that turns that configuration off, NetBird's own switch.
pub(crate) const NETBIRD_SSH_CONFIG_OFF: &str =
    "sudo netbird service reconfigure --service-env NB_DISABLE_SSH_CONFIG=true";

/// Whether NetBird's SSH client configuration (`config`, the text of
/// NETBIRD_SSH_CONFIG) makes this machine's ssh run `netbird ssh detect` before
/// connecting to `node` (by its name, a name under it, or one of `addrs`). That
/// detection opens a bare connection to the node's port 22 and closes it before
/// logging in, on every ssh invocation; an OpenSSH 10 server (Debian 13, which a
/// phone node's VM runs) penalises an address that makes enough of them, and
/// the run's next login is dropped. False when it does not.
pub(crate) fn netbird_ssh_detect_covers(config: &str, node: &str, addrs: &[&str]) -> bool {
    config
        .lines()
        .map(str::trim)
        .filter(|l| l.starts_with("Match ") && l.contains("netbird ssh detect"))
        .any(|l| {
            let Some(rest) = l
                .strip_prefix("Match ")
                .and_then(|r| r.trim_start().strip_prefix("host"))
            else {
                return false;
            };
            let rest = rest.trim_start();
            let hosts = rest
                .strip_prefix('"')
                .and_then(|r| r.split('"').next())
                .unwrap_or_else(|| rest.split_whitespace().next().unwrap_or(""));
            hosts.split(',').map(str::trim).any(|h| {
                h == node
                    || h.strip_prefix(node).is_some_and(|r| r.starts_with('.'))
                    || addrs.contains(&h)
            })
        })
}

/// The warning row for `node`, where this machine's NetBird client would make
/// every ssh to it open a bare connection first (the file read as it is now).
pub(crate) fn operator_ssh_warning(node: &str, addrs: &[&str]) -> Option<Check> {
    let config = std::fs::read_to_string(NETBIRD_SSH_CONFIG).ok()?;
    operator_ssh_warning_from(&config, node, addrs)
}

pub(crate) fn operator_ssh_warning_from(config: &str, node: &str, addrs: &[&str]) -> Option<Check> {
    netbird_ssh_detect_covers(config, node, addrs).then(|| Check {
        name: "operator-ssh".into(),
        ok: true,
        detail: format!(
            "warning: {NETBIRD_SSH_CONFIG} makes every ssh from this machine to {node} first run `netbird ssh detect`, which opens a bare connection to its port 22 and closes it before logging in; an OpenSSH 10 server (Debian 13, a phone node's VM) blocks this machine's address after enough of them, and the run's next login is dropped. Turn NetBird's SSH client configuration off on this machine (the mesh is unchanged)"
        ),
        fix: Some(NETBIRD_SSH_CONFIG_OFF.into()),
    })
}

fn row(name: &str, detail: String) -> Check {
    Check {
        name: name.into(),
        ok: true,
        detail,
        fix: None,
    }
}

/// Exits 0 only when every `fatal:` in an ansible log falls under the
/// wireguard-kmod task that verifies wt0 (the check that cannot pass before the
/// node is enrolled, roles/wireguard-kmod/tasks/main.yml), and there is one.
const WT0_ABSENT_ONLY: &str = "awk '/^TASK \\[/{t=$0} /^fatal:/{n++; if (t !~ /verify wt0 is kernelspace wireguard/) bad=1} END{exit !(n>0 && !bad)}'";

/// The admin stores' database (`admin_stores_database`, goat_admin unless the
/// site's vars.yml names another) when the site's vars.yml replicates it: an
/// entry of `spock_mesh_databases` names it (ADR 1296; a goatnet born on
/// goat_admin). Its tables exist only once the id console and the portal's
/// store are deployed, so join-node leaves it out of seed-and-replicate's
/// wiring (`spock_mesh_skip_databases`) and seeds and wires it among the admin
/// surfaces. A name that is not a plain database name is not read.
fn admin_database_replicated(gv: &Path) -> Option<String> {
    let doc: serde_yaml::Value = serde_yaml::from_str(&std::fs::read_to_string(gv).ok()?).ok()?;
    let db = doc
        .get("admin_stores_database")
        .and_then(|v| v.as_str())
        .unwrap_or("goat_admin")
        .to_string();
    let plain = regex::Regex::new(r"^[a-z_][a-z0-9_]*$").expect("a valid pattern");
    if !plain.is_match(&db) {
        return None;
    }
    let named = doc
        .get("spock_mesh_databases")?
        .as_sequence()?
        .iter()
        .any(|e| e.get("name").and_then(|n| n.as_str()) == Some(db.as_str()));
    named.then_some(db)
}

fn gv_matches(file: &Path, key: &str, value: &str) -> bool {
    std::fs::read_to_string(file)
        .map(|t| {
            t.lines().any(|l| {
                l.trim_start()
                    .strip_prefix(key)
                    .and_then(|r| r.strip_prefix(':'))
                    .map(|v| v.trim_start().starts_with(value))
                    .unwrap_or(false)
            })
        })
        .unwrap_or(false)
}

/// Whether the group's vars.yml declares a joiner, as site-bootstrap reads it:
/// `goatnet_founder | default(true) | bool`, from the top-level key only.
/// Ansible's `bool` (ansible-core 2.20) is true only for its true words (yes,
/// on, 1, true, in any case, with no space around them) and the numbers 1 and
/// 1.0; anything else set, `y` and `t` among it, is false. A file that does
/// not parse, or no top-level key, is a founder, as the default is.
/// GB-442: the refusal when ops/ansible/netbird_acl_matrix.yml declares the
/// founder's block and no accepted rule in it has INFRA among both its sources
/// and its destinations. `None` when the rule is there, or when the checkout
/// declares no matrix for the founder (nothing to judge).
fn founder_infra_reach_missing(repo: &Path, founder: &str) -> Option<String> {
    let rel = "ops/ansible/netbird_acl_matrix.yml";
    // Read as Ansible reads it (a repeated key keeps its last value); a file that
    // is not YAML is said so, never taken as "nothing to judge".
    let doc = match crate::ansible_yaml::read(repo, rel) {
        Ok(Some(d)) => d,
        Ok(None) => return None,
        Err(e) => return Some(format!("GB-442: {e}, so whether the founder {founder}'s rules let INFRA reach INFRA cannot be read. Nothing was changed.")),
    };
    let rules = doc
        .get("netbird_acl_matrix")?
        .get(founder)?
        .get("rules")?
        .as_sequence()?;
    let has = |r: &serde_yaml::Value, k: &str| {
        r.get(k)
            .and_then(|v| v.as_sequence())
            .is_some_and(|v| v.iter().any(|g| g.as_str() == Some("INFRA")))
    };
    let accepts = |r: &serde_yaml::Value| {
        r.get("action")
            .and_then(|a| a.as_str())
            .is_none_or(|a| a == "accept")
    };
    if rules
        .iter()
        .any(|r| has(r, "sources") && has(r, "destinations") && accepts(r))
    {
        return None;
    }
    Some(format!("GB-442: {rel} gives the founder {founder} no rule that lets INFRA reach INFRA, and this node replicates with the founder's management host over the mesh (Spock, ADR 1084), so the founder could not reach it. A goatlite's first ACL has none: it has one management host. Add to the founder's rule intents (ops/warrant/rule-intents/netbird-acl.yaml) a rule from INFRA to INFRA, any protocol (ADRs 1131, 1114; docs/design/goatlite-growth.md section 5), regenerate the matrix (python3 ops/warrant/generate.py), apply it with standup phase 12 (goatbuilder standup <env> --from 12 --to 12), then run this again. Nothing was changed."))
}

/// Phase 9's preflight checks the management URL from the node. A site whose
/// management serves file certificates from the goatnet's own CA (a LAN site:
/// `dashboard_cert_delivery_mode` file, the default) is verified against that
/// root, which a fresh node does not trust: the root goes to the preflight
/// alone (NETBIRD_MANAGEMENT_CA_PEM), as mesh-enroll-host.yml gives it to the
/// NetBird client alone. Empty where the site is ACME, `netbird_api_ca` is
/// public, or the checkout holds no root.
fn preflight_ca(repo: &Path, gv: &Path, ca_site: &str) -> String {
    let root = format!("ops/enrollment/ca/{ca_site}/root-cert.pem");
    if gv_matches(gv, "dashboard_cert_delivery_mode", "acme")
        || gv_matches(gv, "netbird_api_ca", "public")
        || !repo.join(&root).is_file()
    {
        return String::new();
    }
    format!(
        "printf 'export NETBIRD_MANAGEMENT_CA_PEM=%q\\n' \"$(cat '{}/{root}')\"; ",
        repo.display()
    )
}

/// A joining site's secrets step, the same in join-node and in standup: the
/// values every site shares are taken from the founder's and compared with
/// them by digest, the site's own are minted, and nothing is overwritten
/// (docs/design/join-node-site-secrets.md). Returns the step's label and command.
pub(crate) fn joiner_site_secrets_step(
    r: &str,
    site: &str,
    founder_site: &str,
) -> (String, String) {
    (format!("the site's secrets: the values every site shares (newsite-secrets.sh --cluster-json: NetBird's datastore key, the replicator, the relay secret, the relays' metrics bearer, Ory's network id, the Kratos cipher, the Hydra system secret) are taken from {founder_site}'s, as references or under a value store; newsite-secrets.sh mints the site's own; each shared value is compared with the founder's, by digest. Nothing is overwritten: a joiner value that differs is refused (GB-353)"),
     format!("python3 '{r}/ops/scripts/join-site-secrets.py' {} --founder {}", sh_word(site), sh_word(founder_site)))
}

/// Whether `site` declares itself a joining site (`goatnet_founder: false` in its
/// core group's vars), as join-node reads it to pick a type's steps.
pub(crate) fn site_is_joiner(repo: &Path, site: &str) -> bool {
    declares_joiner(
        &repo
            .join("ops/ansible/group_vars")
            .join(format!("{}_hosts", site.replace('-', "_")))
            .join("vars.yml"),
    )
}

fn declares_joiner(file: &Path) -> bool {
    let Some(doc) = std::fs::read_to_string(file)
        .ok()
        .and_then(|t| crate::ansible_yaml::parse(&t).ok())
    else {
        return false;
    };
    let Some(v) = doc.get("goatnet_founder") else {
        return false;
    };
    !ansible_bool(v)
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

fn gv_first(file: &Path, key: &str) -> String {
    std::fs::read_to_string(file)
        .ok()
        .and_then(|t| {
            t.lines().find_map(|l| {
                l.trim_start()
                    .strip_prefix(key)
                    .and_then(|r| r.strip_prefix(':'))
                    .map(|v| {
                        v.split_whitespace()
                            .next()
                            .unwrap_or("")
                            .replace(['"', '\''], "")
                    })
            })
        })
        .unwrap_or_default()
}

/// Phase 12's pattern for a value left undecided in the node's group_vars: a
/// `TBD_` before any `#` on its line. A comment that names TBD_ (the scaffold's
/// header, standup-config-preflight.py) is prose, not a value, and every
/// tutorial joiner copies it from the founder's files.
const TBD_VALUE: &str = "'^[^#]*TBD_'";

/// The address a LAN founder's zone gives its enrolment name: the founder's
/// `lan_dns_zone` and the line for `enrol_dns` in ops/dns/<founder>/<zone>.hosts,
/// the file its render wrote and its LAN name server serves. A joiner's machine
/// is not yet a client of that name server, so phase 9 writes the name into the
/// machine's hosts file before the preflight reaches it. None for a founder
/// with no LAN zone (an internet founder's name is in public DNS).
fn founder_enrol_address(
    repo: &Path,
    founder_site: &str,
    founder_group: &str,
    enrol_dns: &str,
) -> Option<String> {
    let zone = crate::federate::preflight::group_var(repo, founder_group, "lan_dns_zone")?;
    let text = std::fs::read_to_string(
        repo.join("ops/dns")
            .join(founder_site)
            .join(format!("{zone}.hosts")),
    )
    .ok()?;
    text.lines().find_map(|l| {
        let mut words = l.split('#').next().unwrap_or("").split_whitespace();
        let addr = words.next()?;
        words.any(|w| w == enrol_dns).then(|| addr.to_string())
    })
}

/// The services stage-service-leaves.yml stages a leaf for (its
/// `service_leaf_map`). A test holds this list in step with the play.
const STAGED_SERVICES: [&str; 11] = [
    "fabric-health",
    "mesh-health",
    "presence-health",
    "time-health",
    "peer-health",
    "consistency-health",
    "fabric-crawler",
    "goat-topology",
    "audit-subscriber",
    "node-net-health",
    "ntp-health-pub",
];

/// A joining site's leaves, from its manifest
/// (`ops/enrollment/manifests/<site>-certs.yaml`): where mint-site-certs.sh
/// writes them (the manifest's `out_dir`, else `<state dir>/<site>-leaves`),
/// and the service leaves it carries that the staging play knows, in the
/// manifest's order.
pub(crate) struct Leaves {
    pub(crate) out_dir: String,
    pub(crate) staged: Vec<String>,
}

pub(crate) fn leaves(repo: &Path, site: &str) -> Result<Leaves> {
    let rel = format!("ops/enrollment/manifests/{site}-certs.yaml");
    let Ok(text) = std::fs::read_to_string(repo.join(&rel)) else {
        return Err(goat_errors::coded("GB-286", format!("{site} has no leaf-cert manifest at {rel}: join-node mints the site's router and service leaves from it before the data router. Copy ops/enrollment/manifests/TEMPLATE-certs.yaml to {rel} and re-thread every value for {site} (its URI SANs name this goatnet)")).into());
    };
    let doc: serde_yaml::Value = serde_yaml::from_str(&text)
        .map_err(|e| goat_errors::coded("GB-286", format!("{rel} is not readable YAML: {e}")))?;
    let names: Vec<String> = doc
        .get("leaves")
        .and_then(|l| l.as_sequence())
        .map(|l| {
            l.iter()
                .filter_map(|x| x.get("name")?.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default();
    if !names.iter().any(|n| n == "router") {
        return Err(goat_errors::coded("GB-287", format!("{rel} has no router leaf: the data router's play (zenoh-deploy.yml) reads it. Add a leaf named router, as ops/enrollment/manifests/TEMPLATE-certs.yaml shows")).into());
    }
    let out_dir = doc
        .get("out_dir")
        .and_then(|v| v.as_str())
        .map(String::from)
        .unwrap_or_else(|| format!("{}/{site}-leaves", crate::settings::state_dir_abs(repo)));
    let staged = names
        .into_iter()
        .filter(|n| STAGED_SERVICES.contains(&n.as_str()))
        .collect();
    Ok(Leaves { out_dir, staged })
}

/// Phase 13's signal-federation steps for a joiner's core node, after the Spock
/// wiring (ADR 1085 Amendment 1). A peer is present on exactly one signal
/// server, so a second management node that can take signal load needs its
/// signal and the founder's to forward offers to each other, over the mesh
/// with a relay-tunneled backup.
///
/// The gate comes first and checks what the operator's repository must hold
/// before anything changes: both sites' federation group_vars, complete and
/// crossed (each side's peer address and name are the other's), the founder's
/// relay inventory pinning each federation hostname to its own node's tunnel,
/// the hostnames resolving to the relays, and the shared token in the
/// environment. Then, in the order that never exposes an unauthenticated
/// surface: the token and proxy on the joiner and on the founder, the
/// federation routers and certificates, the joiner's relay tunnel, the relay
/// pins, and the delivery proof. A joiner that declares
/// `signal_federation_absent_reason` gets the gate and a SKIP line instead:
/// the gate passes when the founder is off too, or when the founder federates
/// with another joiner and does not name this one (a third site).
///
/// Returns whether the federation steps run, and with them the joiner's
/// front door (traefik-acme.yml); false when the site declares it off.
fn signal_federation(
    ev: &mut Vec<Phase>,
    repo: &Path,
    gv: &Path,
    site: &str,
    founder: &str,
    pre: &str,
    inv: &str,
) -> bool {
    let (rows, on) = signal_federation_rows(
        repo,
        &repo.display().to_string(),
        gv,
        site,
        founder,
        pre,
        inv,
    );
    ev.extend(rows.into_iter().map(|(kind, label, cmd)| Phase {
        n: 13,
        kind,
        label,
        cmd,
        writes: Vec::new(),
    }));
    on
}

/// The signal-federation rows themselves, as (kind, label, command), for
/// whichever verb runs them: join-node's phase 13 and a joiner's standup
/// (phase 9). `repo` is where plays and group_vars are read; `r` is the
/// checkout path the commands carry. Returns whether the federation steps run.
pub(crate) fn signal_federation_rows(
    repo: &Path,
    r: &str,
    gv: &Path,
    site: &str,
    founder: &str,
    pre: &str,
    inv: &str,
) -> (Vec<(&'static str, String, String)>, bool) {
    let mut ev: Vec<(&'static str, String, String)> = Vec::new();
    let site_group = format!("{}_hosts", site.replace('-', "_"));
    let founder_group = format!("{}_hosts", founder.replace('-', "_"));
    let p = |kind: &'static str, label: String, cmd: String| (kind, label, cmd);
    // The founder site is read from vars.yml: one shell word wherever it is used.
    let w = |v: String| sh_word(&v);
    ev.push(p("GATE", format!("[signal federation] the repo declares it on both sides: {site_group} and {founder_group} crossed and complete, {founder}'s relay inventory pins each federation hostname to its own node, the names resolve to the relays, the shared token is in the environment"), format!("python3 '{r}/ops/scripts/signal-federation-check.py' {site} --peer {} --resolve --require-env", w(founder.to_string()))));
    if !gv_first(gv, "signal_federation_absent_reason").is_empty() {
        ev.push(p("SKIP", format!("[signal federation] declared off at {site} (signal_federation_absent_reason in group_vars/{site_group}); the gate above proved no side expects it: {founder} is off too, or federates with another site"), format!("echo '>> signal federation: declared off for {site} (signal_federation_absent_reason); nothing to converge'")));
        return (ev, false);
    }
    let rathole = crate::standup::site_play(repo, founder, "rathole-client.yml");
    let relay_inv = w(format!("inventory/hosts-{founder}.ini"));
    let rathole = w(rathole);
    let missing = sh_quote(&format!("{founder} relay inventory inventory/hosts-{founder}.ini missing — generate it: inventory/generate-relays.sh {founder} terraform-{founder}"));
    let need_relay_inv = format!("{{ [ -f {relay_inv} ] || {{ echo {missing}; exit 1; }}; }}");
    ev.push(p("A", format!("[signal federation] token + dual-path proxy on the joiner {site} first (the token is enforced before any public path reaches it)"), format!("cd '{r}/ops/ansible' && {pre} {inv} signal-federation-transport.yml -e federation_site={site}")));
    ev.push(p("A", format!("[signal federation] token + dual-path proxy on the founder {founder} (the same change, not a follow-up: one direction alone leaves offers undeliverable)"), format!("cd '{r}/ops/ansible' && {pre} {inv} signal-federation-transport.yml -e {}", w(format!("federation_site={founder}")))));
    ev.push(p("A", "[signal federation] each node's federation router and its certificate (Traefik, DNS-01)".to_string(), format!("cd '{r}/ops/ansible' && {pre} {inv} traefik-acme.yml -e target={site_group} && {pre} {inv} traefik-acme.yml -e {}", w(format!("target={founder_group}")))));
    ev.push(p("A", format!("[signal federation] the joiner's tunnel to every {founder} relay ({rathole}, service rathole_client_service_name)"), format!("cd '{r}/ops/ansible' && {need_relay_inv} && {pre} -i {relay_inv} {inv} {rathole} -e rathole_client_target={site_group}")));
    ev.push(p("A", format!("[signal federation] {founder}'s relays: the {site} backend and its federation-hostname pin, re-rendered and post-checked (relay-ingress-add-site.yml)"), format!("cd '{r}/ops/ansible' && {need_relay_inv} && {pre} -i {relay_inv} -i {} {inv} relay-ingress-add-site.yml -e target=goat_relay_hosts -e {} -e join_site={site}", w(format!("inventory/{founder}-goat-relay-alias.ini")), w(format!("founder_site={founder}")))));
    ev.push(p("GATE", "[signal federation] proven from both nodes: transport up both ways, an offer forwarded and delivered".to_string(), format!("cd '{r}/ops/ansible' && {pre} {inv} signal-federation-verify.yml -e federation_site={site} -e {}", w(format!("federation_peer_site={founder}")))));
    (ev, true)
}

/// The mesh DNS zone file a site serves: the `ops/dns/<dir>/mesh-hosts` whose
/// records carry `zone`, as ops/dns/generate-mesh-hosts.py finds it. Returns
/// the directory name and the first name the file answers.
fn zone_file(repo: &Path, zone: &str) -> Option<(String, String)> {
    let mut dirs: Vec<_> = std::fs::read_dir(repo.join("ops/dns"))
        .ok()?
        .flatten()
        .map(|e| e.path())
        .collect();
    dirs.sort();
    dirs.into_iter().find_map(|d| {
        let text = std::fs::read_to_string(d.join("mesh-hosts")).ok()?;
        let name = text
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .filter_map(|l| l.split_whitespace().last())
            .find(|n| n.ends_with(zone))?
            .to_string();
        Some((d.file_name()?.to_string_lossy().into_owned(), name))
    })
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

/// A site's SPIRE trust domain as the spire role resolves it, with the group
/// it is set in: `spire_trust_domain` from the site's group, else from
/// `group_vars/all`, else the role default `<site_id>.<site_dns_zone>`, the
/// zone falling back to the founder's group as join-node's does. `None` when
/// it is templated or cannot be derived: nothing is refused on a guess.
fn spire_trust_domain_of(
    repo: &Path,
    group: &str,
    founder_group: &str,
) -> Option<(String, String)> {
    let lit =
        |v: String| Some(v).filter(|v| !v.is_empty() && !v.contains("{{") && !v.contains("{%"));
    if let Some(v) = group_raw(repo, group, "spire_trust_domain") {
        return lit(v).map(|v| (v, format!("group_vars/{group}")));
    }
    if let Some(v) = group_raw(repo, "all", "spire_trust_domain") {
        return lit(v).map(|v| (v, "group_vars/all".to_string()));
    }
    let site_id = lit(group_raw(repo, group, "site_id")?)?;
    let zone = lit(group_raw(repo, group, "site_dns_zone")
        .or_else(|| group_raw(repo, founder_group, "site_dns_zone"))?)?;
    Some((
        format!("{site_id}.{zone}"),
        "the spire role's default, <site_id>.<site_dns_zone>".to_string(),
    ))
}

/// The pin tables in the order the end-state model reads them: the lite
/// sidecar's goatnets first (ADR 1213), then the fleet table's.
const PIN_TABLES: [&str; 2] = ["ops/pins/lite-pins.yaml", "ops/pins/fleet-pins.yaml"];

/// Every goatnet the pin tables list, as (goatnet, members, table), in the
/// order the end-state model reads them. A table that is not in the checkout
/// lists none; one that is there and cannot be read, or does not parse, is
/// refused (GB-582): read as listing no one, it would let the membership check
/// pass unread.
fn goatnet_rows(repo: &Path, site: &str) -> Result<Vec<(String, Vec<String>, &'static str)>> {
    let mut rows = Vec::new();
    for rel in PIN_TABLES {
        let text = match std::fs::read_to_string(repo.join(rel)) {
            Ok(text) => text,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(goat_errors::coded("GB-582", format!("{rel} cannot be read ({e}), and join-node reads the goatnet {site} joins, and its members, there. Make {rel} readable YAML, then run join-node again. Nothing was changed")).into()),
        };
        let doc: serde_yaml::Value = serde_yaml::from_str(&text).map_err(|e| goat_errors::coded("GB-582", format!("{rel} does not parse ({e}), and join-node reads the goatnet {site} joins, and its members, there. Correct {rel}, then run join-node again. Nothing was changed")))?;
        for (k, v) in doc
            .get("goatnets")
            .and_then(|g| g.as_mapping())
            .into_iter()
            .flatten()
        {
            let members = v
                .get("members")
                .and_then(|m| m.as_sequence())
                .into_iter()
                .flatten()
                .filter_map(|m| m.as_str().map(str::to_string))
                .collect();
            rows.push((k.as_str().unwrap_or_default().to_string(), members, rel));
        }
    }
    Ok(rows)
}

/// A joining site's group is a member of the goatnet it joins (tutorial 2,
/// "The pins"). The end-state model decides each pin-governed service from
/// that membership, the site's health publishers among them; a site off the
/// goatnet would be joined with none of them. So where the founder's group is
/// a member of a goatnet and the site's is not a member of that same goatnet,
/// the join is refused before any phase (GB-582), naming the row to add.
fn refuse_off_the_goatnet(
    repo: &Path,
    site: &str,
    site_group: &str,
    founder_group: &str,
) -> Result<()> {
    let rows = goatnet_rows(repo, site)?;
    let listing = |group: &str| {
        rows.iter()
            .find(|(_, members, _)| members.iter().any(|m| m == group))
    };
    let Some((goatnet, _, table)) = listing(founder_group) else {
        return Ok(());
    };
    let fix = format!("Add {site_group} to goatnets.{goatnet}.members in {table}, then run join-node again. Nothing was changed");
    match listing(site_group) {
        Some((theirs, _, _)) if theirs == goatnet => Ok(()),
        Some((theirs, _, in_table)) => Err(goat_errors::coded("GB-582", format!("{site}'s group {site_group} is a member of goatnet {theirs} ({in_table}), and the goatnet it joins is {goatnet} ({founder_group} is listed in {table}): the end-state model would decide each service the site runs from the wrong goatnet. Move {site_group} out of goatnets.{theirs}.members. {fix}")).into()),
        None => Err(goat_errors::coded("GB-582", format!("{site}'s group {site_group} is in no goatnet's members, and the goatnet it joins is {goatnet} ({founder_group} is listed in {table}): the end-state model decides each service the site runs, its health publishers among them, from that membership, so {site} would be joined with none of them. {fix}")).into()),
    }
}

/// ADR 1164 D1: every site runs its own SPIRE trust domain. A joining site
/// whose name resolves to the founder's would mint a second CA inside the
/// founder's trust domain, and the two sites could not federate. That is a
/// name set for the whole goatnet (in `group_vars/all`, or the same name in
/// both sites' groups), and the join is refused before any phase (GB-464).
fn refuse_shared_spire_trust_domain(
    repo: &Path,
    site: &str,
    site_group: &str,
    founder: &str,
    founder_group: &str,
) -> Result<()> {
    let (Some((ours, from)), Some((theirs, _))) = (
        spire_trust_domain_of(repo, site_group, founder_group),
        spire_trust_domain_of(repo, founder_group, founder_group),
    ) else {
        return Ok(());
    };
    if ours != theirs {
        return Ok(());
    }
    Err(goat_errors::coded("GB-464", format!("{site} would run SPIRE under {founder}'s trust domain {ours} (set in {from}): every site runs its own (ADR 1164). Set spire_trust_domain in each site's own group_vars, or leave it unset so each derives <site_id>.<site_dns_zone>, and remove it from group_vars/all")).into())
}

/// A group's raw list value of `key`, merged as [`group_raw`] merges.
fn group_list(repo: &Path, group: &str, key: &str) -> Option<Vec<String>> {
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
        .find_map(|d| {
            d.get(key).and_then(|v| v.as_sequence()).map(|s| {
                s.iter()
                    .filter_map(|x| x.as_str().map(str::to_string))
                    .collect()
            })
        })
}

/// What the joining site's group_vars must declare so its data router admits
/// the SVIDs its own SPIRE server issues, and keeps admitting them as that
/// server's CA rotates: the server's CA among the router's extra trust roots,
/// and the router's trust file and container as the ones spire-trust-sync
/// writes and restarts. Each is what goatlite declares for a founder. Each
/// line it lacks, as the line to add; empty when all are declared.
fn site_spire_undeclared(repo: &Path, site_group: &str, stack: &str) -> Vec<String> {
    let data = group_raw(repo, site_group, "spire_data_dir")
        .unwrap_or_else(|| "/opt/spire/data".to_string());
    let ca = format!("{data}/server/spire-ca.pem");
    let trust = format!("/etc/{stack}/tls/ca-root-cert.pem");
    let router = format!("{stack}-router");
    let mut missing = Vec::new();
    if !group_list(repo, site_group, "goat_zenoh_extra_ca_paths").is_some_and(|l| l.contains(&ca)) {
        missing.push(format!("goat_zenoh_extra_ca_paths: [\"{ca}\"]"));
    }
    if group_raw(repo, site_group, "spire_trust_sync_router_trust_file").as_deref()
        != Some(trust.as_str())
    {
        missing.push(format!("spire_trust_sync_router_trust_file: \"{trust}\""));
    }
    if !group_list(repo, site_group, "spire_trust_sync_restart_containers")
        .is_some_and(|l| l.contains(&router))
    {
        missing.push(format!(
            "spire_trust_sync_restart_containers: [\"{router}\"]"
        ));
    }
    missing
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

/// The SPIRE federation settings a joining site carries beyond its federation
/// with its founder (ADR 1164 D2), each with the group that sets it (the
/// site's own, else `all`): a spire_federates_with entry for any trust domain
/// but the founder's (`founder_td`; when it cannot be read, every entry, since
/// none can be shown to be the founder's), and a list of federated edges, live or
/// retired, that is not empty. A templated value is counted: it cannot be shown
/// to be empty.
fn site_spire_federation_carried(
    repo: &Path,
    site_group: &str,
    founder_td: Option<&str>,
) -> Vec<String> {
    use serde_yaml::Value;
    let set = |k: &str| {
        group_value(repo, site_group, k)
            .map(|v| (v, site_group))
            .or_else(|| group_value(repo, "all", k).map(|v| (v, "all")))
    };
    let on = |v: &Value| match v {
        Value::Null | Value::Bool(false) => false,
        Value::String(t) => !t.trim().is_empty() && !t.trim().eq_ignore_ascii_case("false"),
        Value::Sequence(l) => !l.is_empty(),
        Value::Mapping(m) => !m.is_empty(),
        _ => true,
    };
    let mut carried = Vec::new();
    if let Some((v, g)) = set("spire_federates_with") {
        match &v {
            Value::Sequence(entries) => {
                for e in entries {
                    let td = e
                        .get("trust_domain")
                        .and_then(|t| t.as_str())
                        .map(|t| t.trim().trim_start_matches("spiffe://").to_string());
                    match (td, founder_td) {
                        (Some(td), Some(f)) if td == f => {}
                        (td, None) => carried.push(format!("a spire_federates_with entry for {} (group_vars/{g}), which cannot be shown to be the founder's: the founder's SPIRE trust domain cannot be read from its group_vars", td.unwrap_or_else(|| "no trust_domain".to_string()))),
                        (td, Some(_)) => carried.push(format!("a spire_federates_with entry for {} (group_vars/{g})", td.unwrap_or_else(|| "no trust_domain".to_string()))),
                    }
                }
            }
            other if on(other) => carried.push(format!("spire_federates_with (group_vars/{g})")),
            _ => {}
        }
    }
    for k in [
        "spire_trust_sync_federated_edges",
        "spire_trust_sync_federated_edges_retired",
    ] {
        if let Some((v, g)) = set(k) {
            if on(&v) {
                carried.push(format!("{k} (group_vars/{g})"));
            }
        }
    }
    carried
}

/// The hosts of `group` in the base inventory (`inventory/mgmt-hosts.ini`),
/// in its order, each with its router_role as Ansible takes it:
/// `host_vars/<host>.yml` over its inventory line, over the group's
/// group_vars, over `group_vars/all`.
fn site_group_hosts(repo: &Path, group: &str) -> Vec<(String, Option<String>)> {
    let a = repo.join("ops/ansible");
    let Ok(text) = std::fs::read_to_string(a.join("inventory/mgmt-hosts.ini")) else {
        return Vec::new();
    };
    let grouped = [group, "all"]
        .iter()
        .find_map(|g| group_value(repo, g, "router_role"))
        .and_then(|v| v.as_str().map(str::to_string));
    let mut section = String::new();
    let mut hosts = Vec::new();
    for line in text.lines().map(str::trim) {
        if line.is_empty() || line.starts_with('#') || line.starts_with(';') {
            continue;
        }
        if let Some(h) = line.strip_prefix('[').and_then(|l| l.strip_suffix(']')) {
            section = h.trim().to_string();
            continue;
        }
        if section != group {
            continue;
        }
        let mut words = line.split_whitespace();
        let Some(host) = words.next() else { continue };
        let inline = words
            .find_map(|w| w.strip_prefix("router_role="))
            .map(|r| r.trim_matches(['"', '\'']).to_string());
        let pinned = ["yml", "yaml"]
            .iter()
            .filter_map(|x| std::fs::read_to_string(a.join(format!("host_vars/{host}.{x}"))).ok())
            .filter_map(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
            .find_map(|d| {
                d.get("router_role")
                    .and_then(|v| v.as_str())
                    .map(str::to_string)
            });
        hosts.push((
            host.to_string(),
            pinned.or(inline).or_else(|| grouped.clone()),
        ));
    }
    hosts
}

/// The router_role A host beside `node` when `node` is the second core of its
/// site, its streaming standby: `node`'s own router_role is B and exactly one
/// other host of `site_group` is A ([`site_group_hosts`]). None otherwise.
fn standby_primary(repo: &Path, site_group: &str, node: &str) -> Option<String> {
    let hosts = site_group_hosts(repo, site_group);
    let role =
        |r: &Option<String>, want: &str| r.as_deref().is_some_and(|r| r.eq_ignore_ascii_case(want));
    if !hosts.iter().any(|(h, r)| h == node && role(r, "B")) {
        return None;
    }
    let a: Vec<&String> = hosts
        .iter()
        .filter(|(h, r)| h != node && role(r, "A"))
        .map(|(h, _)| h)
        .collect();
    (a.len() == 1).then(|| a[0].clone())
}

/// A port a site's host publishes: the site's group's value, else `all`'s,
/// else `default`. None when it is templated or not a port number.
fn site_port(repo: &Path, site_group: &str, key: &str, default: Option<String>) -> Option<u16> {
    let v = group_value(repo, site_group, key).or_else(|| group_value(repo, "all", key));
    let text = match v {
        Some(serde_yaml::Value::Number(n)) => n.to_string(),
        Some(serde_yaml::Value::String(t)) => t,
        Some(_) => return None,
        None => default?,
    };
    text.trim().parse().ok()
}

/// What the gate before a joining site's SPIRE step says its datastore
/// password is for.
const SITE_SPIRE_DB_FOR: &str = "the site's own SPIRE server keeps its registration entries and CA journal in a spire database on the site's Postgres, under this role password";

/// Phase 13's SPIRE step for a joining site's core node (gate row I3, ADR
/// 1164). The site runs its own SPIRE server and agent under its own trust
/// domain, so a site cut off from the others still issues its workloads'
/// SVIDs. It runs before the data router, so the router starts with the
/// server's CA among its trust roots. Refused when the plan is made unless
/// the site's group_vars wire that CA into the site's own router (GB-465;
/// not judged when the router's stack name cannot be read); a gate before it
/// refuses an unset or unresolved datastore password (GB-466).
#[allow(clippy::too_many_arguments)]
fn site_spire(
    ev: &mut Vec<Phase>,
    repo: &Path,
    site: &str,
    site_group: &str,
    founder: &str,
    founder_group: &str,
    node: &str,
    upper: &str,
    pre: &str,
    inv: &str,
) -> Result<()> {
    // One SPIRE server per site, on its router_role A host (a second server at
    // a site is ADR 1236's): refused when another host of the site's group is
    // A, or when this node's own role is set and is not A.
    let hosts = site_group_hosts(repo, site_group);
    let is_a = |r: &Option<String>| r.as_deref().is_some_and(|r| r.eq_ignore_ascii_case("A"));
    let other_a: Vec<&str> = hosts
        .iter()
        .filter(|(h, r)| h != node && is_a(r))
        .map(|(h, _)| h.as_str())
        .collect();
    let mine = hosts
        .iter()
        .find(|(h, _)| h == node)
        .and_then(|(_, r)| r.clone());
    if !other_a.is_empty() || mine.as_ref().is_some_and(|r| !r.eq_ignore_ascii_case("A")) {
        let listed = hosts
            .iter()
            .map(|(h, r)| format!("{h} (router_role {})", r.as_deref().unwrap_or("unset")))
            .collect::<Vec<_>>()
            .join(", ");
        let mine = mine.unwrap_or_else(|| "unset".to_string());
        return Err(goat_errors::coded("GB-483", format!("{site}'s group {site_group} holds {listed} in inventory/mgmt-hosts.ini, and {node} (router_role {mine}) is not the site's one router_role A host. A site runs one SPIRE server, one CA in its trust domain (ADR 1164; a second server at a site is ADR 1236's, proposed and not built), on the host whose router_role is A: a second core node would start a second CA. Run join-node for the site's A host; set router_role on each host's line or in host_vars so exactly one host of {site_group} is A. A second core of the site is its streaming standby: give it router_role B, and join-node builds it as one (GB-645, GB-644)")).into());
    }
    // The server's host port and the NetBird management container's are both
    // published on the core node: the same port fails phase 13 at docker's bind.
    let spire_default =
        std::fs::read_to_string(repo.join("ops/ansible/roles/spire/defaults/main.yml"))
            .ok()
            .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
            .and_then(|d| match d.get("spire_server_host_port") {
                Some(serde_yaml::Value::Number(n)) => Some(n.to_string()),
                Some(serde_yaml::Value::String(t)) => Some(t.clone()),
                _ => None,
            });
    // mgmt-host.yml's own default for the management container's port.
    let (spire_port, mgmt_port) = (
        site_port(repo, site_group, "spire_server_host_port", spire_default),
        site_port(
            repo,
            site_group,
            "mgmt_container_host_port",
            Some("8080".to_string()),
        ),
    );
    if let (Some(sp), Some(mp)) = (spire_port, mgmt_port) {
        if sp == mp {
            return Err(goat_errors::coded("GB-484", format!("{site}'s SPIRE server would publish host port {sp} (spire_server_host_port), which the NetBird management container on the same node already publishes (mgmt_container_host_port): phase 13 would stop at docker's bind. Set spire_server_host_port in group_vars/{site_group} to a free port, as goatlite does (8083)")).into());
        }
    }
    let founder_td = spire_trust_domain_of(repo, founder_group, founder_group).map(|(t, _)| t);
    let carried = site_spire_federation_carried(repo, site_group, founder_td.as_deref());
    if !carried.is_empty() {
        return Err(goat_errors::coded("GB-482", format!("{site} carries SPIRE federation settings beyond its federation with its founder: {}. A joining site's own SPIRE server federates with its founder's (ADR 1164 D2) and with nothing else in this step: with these, it would take other goatnets' bundles under a trust domain they do not federate with, and its trust sync would write trust files for edge routers only the founder runs. Remove them from the site's group_vars (a spire.yml copied from the founder carries them), keeping only the entry for the founder's trust domain{}", carried.join(", "), if founder_td.is_none() { ". The founder's SPIRE trust domain cannot be read, so no entry can be shown to be its: set spire_trust_domain plainly in the founder's group_vars, or its site_id and site_dns_zone, then run join-node again" } else { "" })).into());
    }
    let r = repo.display().to_string();
    let site_id = crate::federate::preflight::group_var(repo, site_group, "site_id")
        .unwrap_or_else(|| site.to_string());
    // A templated stack name, or a checkout without the router role's
    // defaults, gives no verdict here, as for GB-361: the plays decide.
    if let Some(stack) = crate::zenoh_stack::router_stack(repo, site_group, &site_id) {
        let missing = site_spire_undeclared(repo, site_group, &stack);
        if !missing.is_empty() {
            return Err(goat_errors::coded("GB-465", format!("{site} runs its own SPIRE server (ADR 1164), and its data router {stack}-router must trust that server's CA and be kept trusting it as the CA rotates; group_vars/{site_group}/ does not declare it. Add to group_vars/{site_group}/spire.yml: {}", missing.join("; "))).into());
        }
    }
    let td = spire_trust_domain_of(repo, site_group, founder_group)
        .map(|(t, _)| t)
        .unwrap_or_else(|| "<site_id>.<site_dns_zone>".to_string());
    // The same rules on the values Ansible resolves for the node: host_vars,
    // its inventory line and parent groups as well as the files read above.
    let founder_name = if founder.is_empty() {
        "the founder"
    } else {
        founder
    };
    let unread: Vec<&str> = [
        (
            site,
            spire_trust_domain_of(repo, site_group, founder_group).is_none(),
        ),
        (founder_name, founder_td.is_none()),
    ]
    .iter()
    .filter(|(_, u)| *u)
    .map(|(n, _)| *n)
    .collect();
    let mut how = founder_td
        .as_deref()
        .map(|t| format!(" --founder-td {}", sh_word(t)))
        .unwrap_or_default();
    if !unread.is_empty() {
        how.push_str(&format!(" --unread {}", sh_word(&unread.join(","))));
    }
    ev.push(p13("GATE", &format!("[spire] {node} carries no SPIRE federation beyond its founder's, on the values Ansible resolves for it (ansible-inventory --host: host_vars, its inventory line, its groups and all; GB-482, GB-468), before the site's SPIRE server is deployed"), format!("cd '{r}/ops/ansible' && python3 ../scripts/spire-federation-effective-check.py {} {}{how} {inv}", sh_word(site), sh_word(node))));
    let db = format!("{upper}_SPIRE_DB_PASS");
    ev.push(p13("GATE", &format!("[spire] the site's SPIRE datastore password ({db}) resolves, before its SPIRE server is deployed"), format!("'{r}/ops/scripts/with-secrets' '{r}/ops/scripts/require-secret.sh' GB-466 {} {}", sh_word(&db), sh_quote(SITE_SPIRE_DB_FOR))));
    ev.push(p13("A", &format!("[spire] the site's own SPIRE server and agent (spire-deploy.yml), limited to the node, under its own trust domain {td} (ADR 1164): a site cut off from the others still issues its workloads' identities. Before the data router, which trusts the server's CA"), format!("cd '{r}/ops/ansible' && {pre} {inv} spire-deploy.yml -e target={site_group} -l {node} -e spire_enabled=true -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{upper}_PG_PASS\") }}}}' -e 'spire_db_password={{{{ lookup(\"env\", \"{db}\") }}}}'")));
    Ok(())
}

/// What a network-jump machine's agent-only SPIRE step works with (see
/// [`site_spire_agent`]); `goatbuilder inputs join-node` lists the same.
#[derive(Debug, Clone)]
pub(crate) struct SpireAgent {
    /// The site's SPIRE server: its one router_role A host.
    pub server: String,
    /// The host port it publishes its attestation port on.
    pub port: u16,
    /// The founder's management, whose API the gate reads.
    pub api: String,
    /// The variable holding the founder's management API token.
    pub token: String,
    pub on_mesh: bool,
    /// The server's spire_server_bind_address, as Ansible reads it for it.
    pub addr: String,
    /// The site whose management the gate reads, and whose root verifies it.
    pub founder: String,
    /// The site the machine joins, which the CA holder's own site_id must be.
    pub site_id: String,
    /// The server's mesh_ip_a, where Ansible reads it as an IPv4 address.
    pub mesh_ip: Option<String>,
}

/// The agent play's inventories, `-i <file> -i <file> ...`, as the gate's
/// `--inventory <file>` words: the group's hosts are judged as that play reads
/// them. Anything but strict `-i <file>` pairs, or none, is refused, so no
/// inventory the play is given is left out of the gate (GB-491).
fn gate_inventories(inv: &str, node: &str) -> Result<String> {
    let words: Vec<&str> = inv.split_whitespace().collect();
    let pairs: Option<Vec<&str>> = words
        .chunks(2)
        .map(|c| match c {
            ["-i", f] if !f.starts_with('-') => Some(*f),
            _ => None,
        })
        .collect();
    match pairs {
        Some(files) if !files.is_empty() => Ok(files.iter().map(|f| format!(" --inventory {f}")).collect()),
        _ => Err(goat_errors::coded("GB-491", format!("the SPIRE gate before {node}'s agent judges the site's network-jump group in the inventories the agent's play is given, and join-node cannot read them as '-i <file>' pairs from \"{inv}\": undecided, so the plan stops")).into()),
    }
}

/// An IPv4 address in NetBird's 100.64.0.0/10, where mesh peers' addresses lie.
fn netbird_addr(v: &str) -> bool {
    v.parse::<std::net::Ipv4Addr>()
        .is_ok_and(|ip| ip.octets()[0] == 100 && (64..=127).contains(&ip.octets()[1]))
}

/// Whether an inventory names `host` on any line of any group, with or
/// without an address. An unreadable file names nothing; the run-time check
/// that follows refuses one.
fn ini_names_host(path: &Path, host: &str) -> bool {
    std::fs::read_to_string(path).is_ok_and(|text| {
        text.lines()
            .map(str::trim)
            .filter(|l| !l.is_empty() && !l.starts_with(['#', ';', '[']))
            .any(|l| l.split_whitespace().next() == Some(host))
    })
}

pub(crate) fn spire_agent_values(
    repo: &Path,
    site: &str,
    site_group: &str,
    founder_site: &str,
    node: &str,
    machine: &str,
) -> Result<SpireAgent> {
    let hosts = site_group_hosts(repo, site_group);
    let a: Vec<&str> = hosts
        .iter()
        .filter(|(_, r)| r.as_deref().is_some_and(|r| r.eq_ignore_ascii_case("A")))
        .map(|(h, _)| h.as_str())
        .collect();
    let server = match (a.as_slice(), hosts.as_slice()) {
        ([one], _) => one.to_string(),
        ([], [(only, None)]) => only.clone(),
        _ => {
            let listed = hosts
                .iter()
                .map(|(h, r)| format!("{h} (router_role {})", r.as_deref().unwrap_or("unset")))
                .collect::<Vec<_>>()
                .join(", ");
            return Err(goat_errors::coded("GB-483", format!("{node}'s SPIRE agent attests to {site}'s one SPIRE server, on the host of {site_group} whose router_role is A, and inventory/mgmt-hosts.ini holds {}: set router_role on each host's line or in host_vars so exactly one host of {site_group} is A", if listed.is_empty() { "no host of it".to_string() } else { listed })).into());
        }
    };
    // The server's own values, as Ansible reads them for it in the plays:
    // its host_vars, its inventory lines, its group's group_vars, then all.
    let types = targets::load(repo)?;
    let core = types.require("core")?;
    let read = |k: &str| targets::scalar_of(repo, core, site, &server, k);
    let addr = read("spire_server_bind_address")?.unwrap_or_default();
    let on_mesh = read("spire_server_bind_on_mesh")?.is_some_and(|v| {
        ["true", "yes", "on", "1"].contains(&v.trim().to_ascii_lowercase().as_str())
    });
    let ipv4 = |v: &str| v.parse::<std::net::Ipv4Addr>().is_ok();
    let mesh_ip = read("mesh_ip_a")?.filter(|v| ipv4(v));
    // What tasks/server-bind.yml accepts, and what reaches past the host: an
    // IPv4 address, not every interface, not loopback, and the switch set
    // exactly when the address is the server's own mesh address. A mesh_ip_a
    // outside NetBird's 100.64.0.0/10 (a goatlite's is its LAN address) is no
    // mesh address apart from the LAN one: a bind there without the switch is
    // the LAN path.
    let mesh_ref = addr.replace(' ', "") == "{{mesh_ip_a}}";
    let declared = if on_mesh {
        mesh_ref || (ipv4(&addr) && mesh_ip.as_deref() == Some(addr.as_str()))
    } else {
        ipv4(&addr)
            && addr != "0.0.0.0"
            && !addr.starts_with("127.")
            && (mesh_ip.as_deref() != Some(addr.as_str()) || !netbird_addr(&addr))
    };
    if !declared {
        let now = format!(
            "spire_server_bind_address is {} and spire_server_bind_on_mesh is {on_mesh}",
            if addr.is_empty() {
                "unset".to_string()
            } else {
                format!("\"{addr}\"")
            }
        );
        return Err(goat_errors::coded("GB-490", format!("{node}, {machine} of {site}, runs a SPIRE agent that attests to its site's own SPIRE server on {server} (ADR 1164), and for {server} {now}, as Ansible reads them (its host_vars, its inventory line, group_vars/{site_group}, group_vars/all): no path to its attestation port that tasks/server-bind.yml accepts and another machine reaches. Declare one: by default a LAN IPv4 address the machine shares with the server, in spire_server_bind_address, neither loopback nor 0.0.0.0; or the server's own mesh address, with spire_server_bind_address: \"{{{{ mesh_ip_a }}}}\" and spire_server_bind_on_mesh: true, behind the one-way NetBird rule from this site's network-jump peers to the server, tcp on that port alone")).into());
    }
    let port = match read("spire_server_host_port")? {
        Some(v) => v.trim().parse::<u16>().map_err(|_| goat_errors::coded("GB-490", format!("{server}'s spire_server_host_port is \"{v}\", which join-node cannot read as a port: the gate before {node}'s SPIRE agent judges the live NetBird rule on that port, and the agent dials it. Set it to a number where Ansible reads it for {server}")))?,
        None => std::fs::read_to_string(repo.join("ops/ansible/roles/spire/defaults/main.yml")).ok().and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok()).and_then(|d| match d.get("spire_server_host_port") {
            Some(serde_yaml::Value::Number(n)) => n.as_u64().and_then(|n| u16::try_from(n).ok()),
            Some(serde_yaml::Value::String(t)) => t.trim().parse().ok(),
            _ => None,
        }).unwrap_or(8081),
    };
    // The founder's management API, as the founder's own configuration names
    // it: never a name the joining site's configuration gives.
    let founder = if founder_site.is_empty() {
        site
    } else {
        founder_site
    };
    let founder_us = founder.replace('-', "_");
    let founder_group = format!("{founder_us}_hosts");
    let plain = |g: &str, k: &str| {
        group_value(repo, g, k)
            .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
            .filter(|v| !v.is_empty() && !v.contains("{{"))
    };
    let Some(api) = plain(&founder_group, "public_mgmt_fqdn")
        .or_else(|| plain(&founder_group, "site_dns_zone"))
    else {
        return Err(goat_errors::coded("GB-491", format!("{node}'s SPIRE attestation path is checked against the live NetBird policy before its agent attests, through {founder}'s management API, and group_vars/{founder_group} names it neither by public_mgmt_fqdn nor by site_dns_zone. Declare one there, then run join-node again")).into());
    };
    let token = format!("{}_NB_API_TOKEN", founder_us.to_uppercase());
    let site_id = crate::federate::preflight::group_var(repo, site_group, "site_id")
        .unwrap_or_else(|| site.to_string());
    Ok(SpireAgent {
        server,
        port,
        api,
        token,
        on_mesh,
        addr,
        founder: founder.to_string(),
        site_id,
        mesh_ip,
    })
}

/// A machine's agent-only SPIRE node, attesting to its own site's server
/// (ADR 1164, and the decision on the attestation port). The site declares
/// in its group_vars the path the port is reached on: a LAN address
/// (`spire_server_bind_address`, neither loopback nor every interface) by
/// default, or the server's own mesh address with `spire_server_bind_on_mesh`.
/// With neither, the plan is refused (GB-490). join-node reads group_vars
/// only, as for the key service. The server is the site's one router_role A
/// host, or its one host when none sets router_role (GB-483 otherwise).
///
/// Before the agent attests, a gate reads the live NetBird policy through the
/// founder's management API (GB-491): on the mesh path, the one rule from
/// this site's network-jump peers to the server peer, tcp on the port alone,
/// one-way; on the LAN path (`--absent`), no rule left that lets them reach
/// it. Both mesh addresses are read at run time from the mesh inventory phase
/// 12 filled. A server that is no mesh peer by its configuration (mesh_ip_a
/// outside 100.64.0.0/10 and no line for it in the mesh inventory, as on a
/// goatlite) cannot be reached by a mesh rule: on the LAN path the policy is
/// not read, and the run checks again that the mesh inventory names it nowhere.
fn site_spire_agent(cx: &Converge, ev: &mut Vec<Phase>) -> Result<()> {
    let Converge {
        r,
        site_group,
        group,
        pre,
        inv,
        ..
    } = *cx;
    let (site, node) = (cx.o.site, cx.o.node);
    let SpireAgent {
        server,
        port,
        api,
        token,
        on_mesh,
        addr,
        founder,
        site_id,
        mesh_ip,
    } = spire_agent_values(
        cx.repo,
        site,
        site_group,
        cx.founder_site,
        node,
        "a network-jump machine",
    )?;
    // On the mesh path the server binds its mesh_ip_a: the gate judges rules
    // toward that address, and refuses when phase 12 recorded another.
    let bind = match (&mesh_ip, on_mesh) {
        (Some(ip), true) => format!(" --server-bind-ip {ip}"),
        _ => String::new(),
    };
    let named = gate_inventories(inv, node)?;
    // A server that is no mesh peer by its declared configuration (mesh_ip_a
    // outside NetBird's range, no mesh address recorded for it) cannot be
    // reached by a mesh rule, so the LAN path's live-policy check is not run.
    // The run checks again that no address is recorded, and stops if one is.
    let mesh_ini = cx.repo.join("ops/ansible/inventory/mgmt-hosts-mesh.ini");
    if let Some(ip) = mesh_ip
        .as_deref()
        .filter(|ip| !on_mesh && !netbird_addr(ip) && !ini_names_host(&mesh_ini, &server))
    {
        let stop = sh_quote(&format!("GB-491: inventory/mgmt-hosts-mesh.ini names {server}, or cannot be read: {server} may be a mesh peer, so plan again and the live-policy check of the LAN path runs"));
        ev.push(p13("GATE", &format!("[spire, agent-only] {server} is no mesh peer, no mesh rule can reach it: its mesh_ip_a {ip} lies outside NetBird's 100.64.0.0/10 and inventory/mgmt-hosts-mesh.ini records no mesh address for it, so the live NetBird policy is not read; the run checks again that none is recorded (GB-491)"), format!("cd '{r}/ops/ansible' && test -r inventory/mgmt-hosts-mesh.ini && awk -v h={} '$1 ~ /^[;#[]/ || NF == 0 {{ next }} $1 == h {{ f = 1 }} END {{ exit f }}' inventory/mgmt-hosts-mesh.ini || {{ echo {stop} >&2; exit 2; }}", sh_word(&server))));
        let path = format!("the LAN address {addr}");
        ev.push(spire_agent_step(
            r, pre, inv, group, node, site, &server, &path, port, &site_id,
        ));
        return Ok(());
    }
    let (absent, what) = if on_mesh {
        ("", format!("the one rule of the mesh path is in the live NetBird policy: from {site}'s network-jump peers alone to {server}'s mesh address alone, tcp {port} alone, one-way, and nothing broader reaches that port or a network-jump peer"))
    } else {
        (" --absent", format!("no rule of the live NetBird policy lets {site}'s network-jump peers reach {server}'s mesh address on tcp {port}: the site attests over its declared LAN address, so the mesh path's rule is gone"))
    };
    ev.push(p13("GATE", &format!("[spire, agent-only] {what} (read-only, through {founder}'s management API with {token}; GB-491 names each rule at fault)"), format!("cd '{r}/ops/ansible' && '{r}/ops/scripts/with-secrets' python3 ../scripts/spire-mesh-rule-check.py {} --url https://{api} --token-env {token} --ca-site {} --jump-group {} --server-host {} --inventory-dir inventory{named} --port {port}{bind}{absent}", sh_word(site), sh_word(&founder), sh_word(group), sh_word(&server))));
    let path = if on_mesh {
        format!("{server}'s mesh address")
    } else {
        format!("the LAN address {addr}")
    };
    ev.push(spire_agent_step(
        r, pre, inv, group, node, site, &server, &path, port, &site_id,
    ));
    Ok(())
}

/// The A step that installs the agent-only SPIRE node on `node`.
#[allow(clippy::too_many_arguments)]
fn spire_agent_step(
    r: &str,
    pre: &str,
    inv: &str,
    group: &str,
    node: &str,
    site: &str,
    server: &str,
    path: &str,
    port: u16,
    site_id: &str,
) -> Phase {
    p13("A", &format!("[spire, agent-only] a SPIRE agent on {node} (spire-agent-deploy.yml), attesting to {site}'s own SPIRE server on {server} at {path}, the bundle pinned and the join token minted on {server} over Ansible's connection (ADR 1164); it holds no CA"), format!("cd '{r}/ops/ansible' && {pre} {inv} spire-agent-deploy.yml -e target={group} -l {node} -e spire_agent_ca_holder={server} -e {} -e 'spire_agent_server_address={{{{ hostvars[\"{server}\"].spire_server_bind_address }}}}' -e spire_agent_server_port={port}", sh_quote(&serde_json::json!({ "spire_agent_site_id": site_id }).to_string())))
}

/// A group's raw list of mappings under `key`, merged as [`group_raw`] merges.
fn group_maps(repo: &Path, group: &str, key: &str) -> Vec<serde_yaml::Mapping> {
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
        .find_map(|d| {
            d.get(key)
                .and_then(|v| v.as_sequence())
                .map(|s| s.iter().filter_map(|x| x.as_mapping().cloned()).collect())
        })
        .unwrap_or_default()
}

/// The port of an `https://<host>:<port>` URL with nothing after the port but
/// an optional `/`: no path, query or fragment. None for anything else.
fn url_port(u: &str) -> Option<String> {
    let rest = u.strip_prefix("https://")?;
    let authority = rest.strip_suffix('/').unwrap_or(rest);
    if authority.contains(['/', '?', '#']) {
        return None;
    }
    let (_, port) = authority.rsplit_once(':')?;
    (!port.is_empty() && port.chars().all(|c| c.is_ascii_digit())).then(|| port.to_string())
}

/// The host port a site publishes its bundle endpoint on: its server host's
/// `spire_federation_bundle_host_port` in host_vars when that host is known,
/// else its group's, else the spire role's default.
fn bundle_host_port(repo: &Path, group: &str, host: Option<&str>) -> Option<String> {
    let host_var = host.and_then(|h| {
        let t =
            std::fs::read_to_string(repo.join("ops/ansible/host_vars").join(format!("{h}.yml")))
                .ok()?;
        let d: serde_yaml::Value = serde_yaml::from_str(&t).ok()?;
        d.get("spire_federation_bundle_host_port").and_then(|v| {
            v.as_str()
                .map(str::to_string)
                .or_else(|| v.as_u64().map(|n| n.to_string()))
        })
    });
    if host_var.is_some() {
        return host_var;
    }
    let role_default = || {
        let t =
            std::fs::read_to_string(repo.join("ops/ansible/roles/spire/defaults/main.yml")).ok()?;
        let d: serde_yaml::Value = serde_yaml::from_str(&t).ok()?;
        d.get("spire_federation_bundle_host_port").and_then(|v| {
            v.as_str()
                .map(str::to_string)
                .or_else(|| v.as_u64().map(|n| n.to_string()))
        })
    };
    group_raw(repo, group, "spire_federation_bundle_host_port").or_else(role_default)
}

/// The lines one site's group_vars lack to federate its SPIRE server with a
/// sibling site's (ADR 1164 D2): federation on, the bundle endpoint published
/// on an address of the mesh, and ONE entry for the sibling's trust domain
/// that names its server's SPIFFE id, its bundle endpoint on the port the
/// sibling publishes it on (`sibling_port`, when known), and the inventory host
/// its bundle is bootstrapped from (a plain host name; one of `hosts` when
/// given). With the lines, the validated entry's host.
fn federation_undeclared(
    repo: &Path,
    group: &str,
    sibling_td: &str,
    sibling_port: Option<&str>,
    hosts: &[String],
    example_host: &str,
) -> (Vec<String>, Option<String>) {
    let mut missing = Vec::new();
    if group_raw_bool(repo, group, "spire_federation_enabled") != Some(true) {
        missing.push("spire_federation_enabled: true".to_string());
    }
    if group_raw_bool(repo, group, "spire_federation_publish_bundle_endpoint") != Some(true) {
        missing.push("spire_federation_publish_bundle_endpoint: true".to_string());
    }
    match group_raw(repo, group, "spire_federation_bundle_host_bind") {
        Some(b) if !["", "127.0.0.1", "localhost", "0.0.0.0", "::", "[::]"].contains(&b.trim()) => {
        }
        _ => missing.push("spire_federation_bundle_host_bind: \"{{ mesh_ip_a }}\"".to_string()),
    }
    let s =
        |m: &serde_yaml::Mapping, k: &str| m.get(k).and_then(|v| v.as_str()).map(str::to_string);
    let id = format!("spiffe://{sibling_td}/spire/server");
    let port = sibling_port.unwrap_or("<its spire_federation_bundle_host_port>");
    let entries: Vec<serde_yaml::Mapping> = group_maps(repo, group, "spire_federates_with")
        .into_iter()
        .filter(|m| {
            s(m, "trust_domain")
                .map(|t| t.trim_start_matches("spiffe://").to_string())
                .as_deref()
                == Some(sibling_td)
        })
        .collect();
    let line = format!("spire_federates_with: [{{trust_domain: {sibling_td}, endpoint_spiffe_id: \"{id}\", bundle_endpoint_url: \"https://<{example_host}'s mesh address>:{port}\", bootstrap_from: {example_host}}}]");
    if entries.len() > 1 {
        missing.push(format!(
            "one spire_federates_with entry for {sibling_td}, not {}",
            entries.len()
        ));
        return (missing, None);
    }
    // A sibling's bundle comes from its own server (bootstrap_from), never from a
    // bundle written in group_vars.
    if entries.iter().any(|m| m.get("bundle_b64").is_some()) {
        missing.push(format!("no bundle_b64 in the spire_federates_with entry for {sibling_td} (its bundle is read from bootstrap_from)"));
        return (missing, None);
    }
    let host = entries.first().and_then(|m| {
        let url_ok = s(m, "bundle_endpoint_url")
            .and_then(|u| url_port(&u))
            .is_some_and(|port| sibling_port.is_none_or(|p| port == p));
        let host = s(m, "bootstrap_from")
            .filter(|h| plain_host(h) && (hosts.is_empty() || hosts.contains(h)));
        (s(m, "endpoint_spiffe_id").as_deref() == Some(id.as_str()) && url_ok)
            .then_some(host)
            .flatten()
    });
    if host.is_none() {
        missing.push(line);
    }
    (missing, host)
}

/// The bundle endpoint URL a site's entry declares for a sibling's trust domain.
fn entry_url(repo: &Path, group: &str, td: &str) -> Option<String> {
    group_maps(repo, group, "spire_federates_with")
        .into_iter()
        .find_map(|m| {
            let t = m
                .get("trust_domain")
                .and_then(|v| v.as_str())?
                .trim_start_matches("spiffe://")
                .to_string();
            (t == td)
                .then(|| {
                    m.get("bundle_endpoint_url")
                        .and_then(|v| v.as_str())
                        .map(str::to_string)
                })
                .flatten()
        })
}

/// An inventory host name and nothing an Ansible host pattern reads as more:
/// no glob, range, group operator, `@` file or colon.
fn plain_host(h: &str) -> bool {
    !h.is_empty()
        && h.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_'))
        && !h.starts_with(['-', '.'])
}

/// A group's raw boolean value of `key`.
fn group_raw_bool(repo: &Path, group: &str, key: &str) -> Option<bool> {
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
        .find_map(|d| d.get(key).and_then(|v| v.as_bool()))
}

/// Phase 13's SPIRE federation between a joining site and its founder (ADR
/// 1164 D2), after the site's own SPIRE server: the founder's server is
/// deployed again so it federates with the joining site's, and takes that
/// server's bundle from it over the control path. The joining site's own run
/// has already taken the founder's. Recognition only: what a sibling's SVIDs
/// may do is a separate grant. Refused when the plan is made (GB-467) unless
/// both sites' group_vars declare the federation with each other; not judged
/// when either trust domain cannot be read.
#[allow(clippy::too_many_arguments)]
fn site_spire_federation(
    ev: &mut Vec<Phase>,
    repo: &Path,
    site: &str,
    site_group: &str,
    founder: &str,
    founder_group: &str,
    node: &str,
    pre: &str,
    inv: &str,
) -> Result<()> {
    if founder.is_empty() || founder_group.is_empty() {
        return Ok(());
    }
    let (Some((ours, _)), Some((theirs, _))) = (
        spire_trust_domain_of(repo, site_group, founder_group),
        spire_trust_domain_of(repo, founder_group, founder_group),
    ) else {
        // A site that declares federation must have it wired: refused. Neither
        // declaring it: not judged, and said so.
        // Declared between these two sites: by the joining site at all, or by
        // the founder in an entry whose bootstrap host is this node or one of
        // the joining site's hosts (the founder's entries for other sites do
        // not count).
        let site_hosts = crate::standup::inventory_hosts(repo, &[site_group], false);
        let toward_site = group_maps(repo, founder_group, "spire_federates_with")
            .iter()
            .any(|m| {
                m.get("bootstrap_from")
                    .and_then(|v| v.as_str())
                    .is_some_and(|h| h == node || site_hosts.iter().any(|x| x == h))
            });
        // The site's own group, else `all`, as GB-482 reads them.
        let from = |k: &str| {
            if group_value(repo, site_group, k).is_some() {
                site_group
            } else {
                "all"
            }
        };
        let declared = group_raw_bool(
            repo,
            from("spire_federation_enabled"),
            "spire_federation_enabled",
        ) == Some(true)
            || !group_maps(repo, from("spire_federates_with"), "spire_federates_with").is_empty()
            || toward_site;
        let unread: Vec<&str> = [(site, site_group), (founder, founder_group)]
            .iter()
            .filter(|(_, g)| spire_trust_domain_of(repo, g, founder_group).is_none())
            .map(|(n, _)| *n)
            .collect();
        if declared {
            return Err(goat_errors::coded("GB-468", format!("{site} and {founder} declare SPIRE federation (ADR 1164 D2), and the trust domain of {} cannot be read from group_vars: spire_trust_domain is templated, or there is no site_id and site_dns_zone to derive it from, so join-node cannot check or wire the federation. Set spire_trust_domain plainly in that site's group_vars, or its site_id and site_dns_zone", unread.join(" and "))).into());
        }
        let why = format!("[spire] {site}'s and {founder}'s SPIRE servers are not federated by this run: neither site's group_vars declares SPIRE federation with the other, and the trust domain of {} cannot be read from group_vars (ADR 1164 D2)", unread.join(" and "));
        ev.push(p13(
            "SKIP",
            &why,
            format!("echo {}", sh_quote(&format!(">> {why}"))),
        ));
        return Ok(());
    };
    let founder_hosts = crate::standup::inventory_hosts(repo, &[founder_group], false);
    let founder_host = format!("<the inventory host of {founder}'s SPIRE server>");
    // The founder's server host as this site's entry names it, for its host_vars.
    let named = group_maps(repo, site_group, "spire_federates_with")
        .into_iter()
        .find_map(|m| {
            let t = m
                .get("trust_domain")
                .and_then(|v| v.as_str())?
                .trim_start_matches("spiffe://")
                .to_string();
            (t == theirs)
                .then(|| {
                    m.get("bootstrap_from")
                        .and_then(|v| v.as_str())
                        .map(str::to_string)
                })
                .flatten()
        });
    let (founder_port, site_port) = (
        bundle_host_port(
            repo,
            founder_group,
            named.as_deref().filter(|h| plain_host(h)),
        ),
        bundle_host_port(repo, site_group, Some(node)),
    );
    let (ours_missing, declared_server) = federation_undeclared(
        repo,
        site_group,
        &theirs,
        founder_port.as_deref(),
        &founder_hosts,
        &founder_host,
    );
    // Each entry's host is held to the other site's inventory when it can be
    // read; at run time the bootstrap refuses a bundle whose certificates do
    // not name that site's trust domain, whichever host it came from.
    let site_hosts = crate::standup::inventory_hosts(repo, &[site_group], false);
    let (theirs_missing, _) = federation_undeclared(
        repo,
        founder_group,
        &ours,
        site_port.as_deref(),
        &site_hosts,
        node,
    );
    if !ours_missing.is_empty() || !theirs_missing.is_empty() {
        let mut parts = Vec::new();
        if !ours_missing.is_empty() {
            parts.push(format!(
                "to group_vars/{site_group}/spire.yml: {}",
                ours_missing.join("; ")
            ));
        }
        if !theirs_missing.is_empty() {
            parts.push(format!(
                "to group_vars/{founder_group}/spire.yml: {}",
                theirs_missing.join("; ")
            ));
        }
        return Err(goat_errors::coded("GB-467", format!("{site}'s SPIRE server ({ours}) and {founder}'s ({theirs}) must recognise each other by SPIRE federation (ADR 1164 D2), and their group_vars do not declare it. Add {}", parts.join(", and "))).into());
    }
    // The founder's SPIRE server host, the one this site's validated entry
    // names for the bootstrap: the play runs there alone, never on the
    // founder's whole group, where a second host would mint a second CA.
    let server = declared_server.unwrap_or(founder_host);
    let ctx = format!("{} {inv}", pre);
    let r = repo.display().to_string();
    let fu = founder.replace('-', "_").to_uppercase();
    let check = format!("python3 ../scripts/inventory-hosts.py {founder_group} --inventory inventory/mgmt-hosts.ini --inventory inventory/mgmt-hosts-mesh.ini --match {} --require GB-355 >/dev/null", sh_word(&server));
    // The deploy below passes spire_enabled=true, as standup's does: it runs
    // only after this gate proves the host already runs the founder's server.
    ev.push(p13("GATE", &format!("[spire] {server} runs {founder}'s SPIRE server ({theirs}), before that server is deployed again"), format!("cd '{r}/ops/ansible' && {check} && {ctx} spire-server-check.yml -e target={founder_group} -l {} -e spire_expected_trust_domain={} -e spire_ca_as_held_by={}", sh_word(&server), sh_word(&theirs), sh_word(node))));
    let fdb = format!("{fu}_SPIRE_DB_PASS");
    ev.push(p13("GATE", &format!("[spire] {founder}'s SPIRE datastore password ({fdb}) resolves, before its SPIRE server is deployed again"), format!("'{r}/ops/scripts/with-secrets' '{r}/ops/scripts/require-secret.sh' GB-466 {} {}", sh_word(&fdb), sh_quote(SITE_SPIRE_DB_FOR))));
    ev.push(p13("A", &format!("[spire] {founder}'s SPIRE server ({server}) federates with {site}'s ({ours}) and takes its bundle from {node} over the control path (ADR 1164 D2): recognition only. Deploys {founder}'s server again: it restarts to load the new federation, and is recreated when its bundle endpoint is newly published"), format!("cd '{r}/ops/ansible' && {check} && {ctx} spire-deploy.yml -e target={founder_group} -l {} -e spire_enabled=true -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{fu}_PG_PASS\") }}}}' -e 'spire_db_password={{{{ lookup(\"env\", \"{fdb}\") }}}}'", sh_word(&server))));
    // Each server now holds the other's bundle, and reaches the other's bundle
    // endpoint, which its refresh needs, or the federation did not take.
    let reach = |url: Option<String>| {
        url.map(|u| format!(" -e spire_check_bundle_endpoint_url={}", sh_word(&u)))
            .unwrap_or_default()
    };
    let (to_founder, to_site) = (
        reach(entry_url(repo, site_group, &theirs)),
        reach(entry_url(repo, founder_group, &ours)),
    );
    ev.push(p13("GATE", &format!("[spire] {site}'s and {founder}'s SPIRE servers each hold the other's bundle and reach the other's bundle endpoint"), format!("cd '{r}/ops/ansible' && {ctx} spire-server-check.yml -e target={site_group} -l {} -e spire_expected_trust_domain={} -e spire_expected_federated_bundle={}{to_founder} && {check} && {ctx} spire-server-check.yml -e target={founder_group} -l {} -e spire_expected_trust_domain={} -e spire_expected_federated_bundle={}{to_site}", sh_word(node), sh_word(&ours), sh_word(&theirs), sh_word(&server), sh_word(&theirs), sh_word(&ours))));
    Ok(())
}

/// The sha256 digests of the grant-keyd images that know `standby`, oldest
/// first (`ops/goatbuilder/image-features.yaml`); empty when the file is
/// missing. A file that is not that shape is refused (GB-486), never read as
/// an empty list.
fn keyd_standby_images(repo: &Path) -> Result<Vec<String>> {
    const FILE: &str = "ops/goatbuilder/image-features.yaml";
    let Ok(t) = std::fs::read_to_string(repo.join(FILE)) else {
        return Ok(Vec::new());
    };
    let bad = |why: String| -> anyhow::Error {
        goat_errors::coded("GB-486", format!("{FILE} cannot be read: {why}. It lists, under grant-keyd: standby: images:, the sha256 digests of the grant-keyd images that know standby, as a list of strings such as \"sha256:<64 hex>\" (an empty list when none does)")).into()
    };
    let d = serde_yaml::from_str::<serde_yaml::Value>(&t)
        .map_err(|e| bad(format!("it is not YAML ({e})")))?;
    let Some(images) = d
        .get("grant-keyd")
        .and_then(|v| v.get("standby"))
        .and_then(|v| v.get("images"))
    else {
        return Err(bad(
            "it has no grant-keyd: standby: images: list".to_string()
        ));
    };
    let Some(list) = images.as_sequence() else {
        return Err(bad("grant-keyd: standby: images: is not a list".to_string()));
    };
    list.iter()
        .map(|x| {
            let d = x
                .as_str()
                .map(|x| x.trim().trim_start_matches("sha256:").to_ascii_lowercase())
                .filter(|d| d.len() == 64 && d.chars().all(|c| c.is_ascii_hexdigit()));
            d.ok_or_else(|| {
                bad(format!(
                    "{x:?} in grant-keyd: standby: images: is not a sha256 digest"
                ))
            })
        })
        .collect()
}

/// The sha256 digest of the grant-keyd image the site's group pins: its
/// `grant_keyd_image` (the group's files, else `group_vars/all`), as
/// `...@sha256:<digest>`. None when unset or pinned without a digest.
fn keyd_pinned_digest(repo: &Path, site_group: &str) -> Option<String> {
    let image = group_raw(repo, site_group, "grant_keyd_image")
        .or_else(|| group_raw(repo, "all", "grant_keyd_image"))?;
    let (_, d) = image.rsplit_once("@sha256:")?;
    let d = d.trim().trim_end_matches(['"', '\'']).to_ascii_lowercase();
    (d.len() == 64 && d.chars().all(|c| c.is_ascii_hexdigit())).then_some(d)
}

/// Phase 13's key service at a joining site's core node (gate row I3, ADR
/// 1164): grant-keyd in standby, admitted by the site's router and publishing
/// nothing while the founder's key service answers. grant-keyd is
/// single-homed, one writer of `keys/**` per goatnet (ADR 1287;
/// `single_homed_role` in `ops/pins/fleet-pins.yaml`), so the standby is the site's declared state:
/// `grant_keyd_standby: true` in its own group_vars, which every run of the
/// play reads, never an extra-var of this step's. Refused (GB-487) when
/// absent, false (taking over is designed, not built), or set in
/// `group_vars/all`, which would make the founder's a standby too. An image
/// that does not know `standby` refuses the config, so the step runs only
/// when the group pins one that does (`ops/goatbuilder/image-features.yaml`);
/// otherwise a SKIP line names the image to pin, and the join continues.
fn key_service(
    ev: &mut Vec<Phase>,
    repo: &Path,
    site: &str,
    site_group: &str,
    node: &str,
    pre: &str,
    inv: &str,
) -> Result<()> {
    let declared = group_value(repo, site_group, "grant_keyd_standby");
    // As Ansible's bool reads it: true, yes, on or 1, in any case.
    let truthy = |v: &serde_yaml::Value| {
        v.as_bool() == Some(true)
            || v.as_i64() == Some(1)
            || v.as_str().is_some_and(|t| {
                ["true", "yes", "on", "1"].contains(&t.trim().to_ascii_lowercase().as_str())
            })
    };
    if group_value(repo, "all", "grant_keyd_standby")
        .as_ref()
        .is_some_and(truthy)
    {
        return Err(goat_errors::coded("GB-487", format!("group_vars/all sets grant_keyd_standby: true, which puts every site's key service in standby, the founder's too, and leaves the goatnet's release-sets with no writer of keys/**. Remove it from group_vars/all and set grant_keyd_standby: true in group_vars/{site_group} alone")).into());
    }
    match &declared {
        Some(v) if truthy(v) => {}
        Some(v) => {
            return Err(goat_errors::coded("GB-487", format!("group_vars/{site_group} sets grant_keyd_standby to {}: {site}'s key service would publish keys/** beside the founder's. grant-keyd has one writer per goatnet (ADR 1287; single_homed_role in ops/pins/fleet-pins.yaml), and a joining site taking over as the writer is designed, not built. Set grant_keyd_standby: true in group_vars/{site_group} (true, yes, on or 1, as Ansible reads it)", serde_yaml::to_string(v).unwrap_or_default().trim())).into());
        }
        None => {
            return Err(goat_errors::coded("GB-487", format!("group_vars/{site_group} does not declare {site}'s key service a standby. grant-keyd has one writer of keys/** per goatnet, the founder's (ADR 1287; single_homed_role in ops/pins/fleet-pins.yaml), and every later run of grant-keyd-deploy.yml for the site reads its group_vars, so the standby is declared there, not passed by join-node. Add grant_keyd_standby: true to group_vars/{site_group}")).into());
        }
    }
    let r = repo.display().to_string();
    let known = keyd_standby_images(repo)?;
    let pinned = keyd_pinned_digest(repo, site_group);
    if pinned.as_ref().is_some_and(|d| known.contains(d)) {
        ev.push(p13("A", &format!("[key service] {site}'s key service in standby (grant-keyd-deploy.yml, grant_keyd_standby: true in group_vars/{site_group}), limited to the node: running and admitted by the site's router, publishing nothing while the founder's answers; taking over is designed, not built"), format!("cd '{r}/ops/ansible' && {pre} {inv} grant-keyd-deploy.yml -e target={site_group} -l {node}")));
        return Ok(());
    }
    let listed = if repo.join("ops/goatbuilder/image-features.yaml").is_file() {
        "lists none yet"
    } else {
        "is not in this checkout"
    };
    let min = known.first().map(|d| format!("grant-keyd@sha256:{d}")).unwrap_or_else(|| format!("a grant-keyd image built with standby (ops/goatbuilder/image-features.yaml {listed})"));
    let pinned_text = pinned
        .map(|d| format!("sha256:{d}"))
        .unwrap_or_else(|| "no digest".to_string());
    let why = format!("[key service] grant-keyd standby: skipped, needs grant_keyd_image >= {min} (group_vars/{site_group} pins {pinned_text}); pin it to add the standby");
    ev.push(p13(
        "SKIP",
        &why,
        format!("echo {}", sh_quote(&format!(">> {why}"))),
    ));
    Ok(())
}

/// What a joining site's mesh DNS step runs with, derived from the
/// checkout: the zone, its file's directory and a name it answers (the play's
/// smoke test), the site's nameserver group, the founder's management API and
/// the variable holding its token, and the founder's core group, whose first
/// host is the second replica. `goatbuilder inputs join-node` lists the same.
#[derive(Debug, Clone)]
pub(crate) struct MeshDns {
    pub zone: String,
    pub dir: String,
    pub first_name: String,
    pub group_name: String,
    pub api: String,
    pub token: String,
    pub peer_group: String,
}

pub(crate) fn mesh_dns_values(
    repo: &Path,
    gv: &Path,
    site: &str,
    founder: &str,
) -> Result<MeshDns> {
    let founder_us = founder.replace('-', "_");
    let founder_gv = repo
        .join("ops/ansible/group_vars")
        .join(format!("{founder_us}_hosts"))
        .join("vars.yml");
    let founder_zone = gv_first(&founder_gv, "site_dns_zone");
    let zone = Some(gv_first(gv, "site_dns_zone"))
        .filter(|z| !z.is_empty())
        .unwrap_or_else(|| founder_zone.clone());
    if zone.is_empty() {
        return Err(goat_errors::coded("GB-280", format!("{site} has no mesh DNS zone to serve: neither group_vars/{}_hosts nor group_vars/{founder_us}_hosts declares site_dns_zone. Declare it, then generate the zone: python3 ops/dns/generate-mesh-hosts.py", site.replace('-', "_"))).into());
    }
    let Some((dir, first_name)) = zone_file(repo, &zone) else {
        return Err(goat_errors::coded("GB-280", format!("{site} has no mesh DNS zone to serve: no ops/dns/*/mesh-hosts carries {zone}. Generate it from the goatnet's registry (python3 ops/dns/generate-mesh-hosts.py, or --init <site_id> for a zone that has none yet) and commit it; without it the site, cut off from {founder}, resolves none of the goatnet's names")).into());
    };
    // The founder's management, as the founder's own group_vars name it: the
    // name it declares for it (public_mgmt_fqdn), which on a LAN goatlite is
    // netbird.<zone>, not the zone; else its zone (a site whose management is
    // fronted at the zone's apex). The joining site's zone is never taken.
    let founder_group = format!("{founder_us}_hosts");
    let plain = |k: &str| {
        group_value(repo, &founder_group, k)
            .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
            .filter(|v| !v.is_empty() && !v.contains("{{"))
    };
    let Some(api_zone) = plain("public_mgmt_fqdn").or_else(|| plain("site_dns_zone")) else {
        return Err(goat_errors::coded("GB-497", format!("{site}'s mesh DNS step registers its nameserver group through {founder}'s management API, and group_vars/{founder_group} names that management neither by public_mgmt_fqdn nor by site_dns_zone. Declare one there (public_mgmt_fqdn: the name {founder}'s management answers at), then run again")).into());
    };
    Ok(MeshDns {
        zone,
        dir,
        first_name,
        group_name: format!("{site}-mesh-dns"),
        api: format!("https://{api_zone}/api"),
        token: format!("{}_NB_API_TOKEN", founder_us.to_uppercase()),
        peer_group: format!("{founder_us}_hosts"),
    })
}

/// What the founder's management API token is for, as the gate before the
/// mesh DNS step says it (join-node and standup alike).
pub(crate) const MESH_DNS_TOKEN_FOR: &str = "the mesh DNS step registers this site's nameserver group through the founder's management API with it";

/// The gate before the mesh DNS step: the founder's API token resolves
/// through the injector, else GB-281 names the variable (never its value).
pub(crate) fn mesh_dns_token_gate(r: &str, token: &str) -> String {
    format!(
        "'{r}/ops/scripts/with-secrets' '{r}/ops/scripts/require-secret.sh' GB-281 {} {}",
        sh_word(token),
        sh_quote(MESH_DNS_TOKEN_FOR)
    )
}

/// The zone a founder serves with its LAN DNS (lan-coredns), as
/// lan-coredns-deploy.yml reads it: the founder's group declares
/// `lan_coredns_enabled: true`, and `ops/dns/<site_id>/<lan_dns_zone>.hosts` is
/// in the checkout. Its zone and that file's path, relative to the checkout.
struct LanZone {
    zone: String,
    rel: String,
}

fn founder_lan_zone(repo: &Path, founder: &str, founder_group: &str) -> Option<LanZone> {
    let says = |k: &str| {
        crate::federate::preflight::group_var(repo, founder_group, k)
            .or_else(|| crate::federate::preflight::group_var(repo, "all", k))
    };
    if says("lan_coredns_enabled").as_deref() != Some("true") {
        return None;
    }
    let id = says("site_id").unwrap_or_else(|| founder.to_string());
    let zone = says("lan_dns_zone").unwrap_or_else(|| format!("{id}.lan"));
    let rel = format!("ops/dns/{id}/{zone}.hosts");
    repo.join(&rel).is_file().then_some(LanZone { zone, rel })
}

/// A hosts file's lines as (address, name) pairs, comments dropped.
fn hosts_pairs(text: &str) -> Vec<(String, String)> {
    text.lines()
        .map(|l| {
            l.split('#')
                .next()
                .unwrap_or("")
                .split_whitespace()
                .collect::<Vec<_>>()
        })
        .filter(|f| f.len() > 1)
        .flat_map(|f| {
            f[1..]
                .iter()
                .map(|n| (f[0].to_string(), n.to_string()))
                .collect::<Vec<_>>()
        })
        .collect()
}

/// Phase 13's DNS step for a joiner of a goatnet whose founder serves its zone
/// with LAN DNS (a goatlite on one LAN): there is no mesh zone to replicate,
/// and every peer resolves the zone through the founder's LAN DNS (its
/// account-init nameserver group). The joiner's names resolve there only if
/// the founder's zone file carries them, so a joiner whose own LAN zone has a
/// name of the zone that the founder's file lacks, or has at another address,
/// is refused when the plan is made (GB-615), naming each line; otherwise the
/// founder's LAN DNS is run again, so it serves the file as committed. A
/// joiner with no LAN zone of its own gets a SKIP line.
fn lan_dns_at_founder(cx: &Converge, ev: &mut Vec<Phase>, lan: &LanZone) -> Result<()> {
    let Converge {
        repo,
        r,
        site_group,
        founder_site: founder,
        founder_group,
        pre,
        inv,
        ..
    } = *cx;
    let site = cx.o.site;
    let says = |k: &str| {
        crate::federate::preflight::group_var(repo, site_group, k)
            .or_else(|| crate::federate::preflight::group_var(repo, "all", k))
    };
    let id = says("site_id").unwrap_or_else(|| site.to_string());
    let own_rel = format!(
        "ops/dns/{id}/{}.hosts",
        says("lan_dns_zone").unwrap_or_else(|| format!("{id}.lan"))
    );
    let own = (says("lan_coredns_enabled").as_deref() == Some("true"))
        .then(|| std::fs::read_to_string(repo.join(&own_rel)).ok())
        .flatten();
    let Some(own) = own else {
        let why = format!("[mesh DNS] {founder} serves the goatnet's zone {} with its LAN DNS ({}), not a mesh zone, so there is no replica to run; {site} serves no LAN zone of its own, so its names, oauth2.{id}.{} among them, resolve only once they are added to that file by hand", lan.zone, lan.rel, lan.zone);
        ev.push(p13(
            "SKIP",
            &why,
            format!("echo {}", sh_quote(&format!(">> {why}"))),
        ));
        return Ok(());
    };
    let founders = hosts_pairs(&std::fs::read_to_string(repo.join(&lan.rel)).unwrap_or_default());
    let suffix = format!(".{}", lan.zone);
    let missing: Vec<String> = hosts_pairs(&own)
        .into_iter()
        .filter(|(_, n)| n.ends_with(&suffix))
        .filter(|(a, n)| !founders.iter().any(|(fa, fname)| fname == n && fa == a))
        .map(|(a, n)| {
            let now = founders
                .iter()
                .find(|(_, fname)| *fname == n)
                .map(|(fa, _)| format!(" (it has {n} at {fa})"))
                .unwrap_or_default();
            format!("{a}    {n}{now}")
        })
        .collect();
    if !missing.is_empty() {
        return Err(goat_errors::coded("GB-615", format!("{founder} serves the goatnet's zone {} with its LAN DNS, and every peer resolves the zone there; {} lacks names {site} serves in {own_rel}, so no peer would resolve them. Add these lines to {}, then run join-node again. Nothing was changed:\n  {}", lan.zone, lan.rel, lan.rel, missing.join("\n  "))).into());
    }
    let label = format!("[mesh DNS] {founder}'s LAN DNS serves {site}'s names: {founder} serves the goatnet's zone {} with its LAN DNS ({}), which carries every name of {own_rel}; run again at {founder}, so every peer that resolves the zone finds {site}'s names. There is no mesh zone to replicate at {site}", lan.zone, lan.rel);
    ev.push(p13(
        "A",
        &label,
        format!(
            "cd '{r}/ops/ansible' && {pre} {inv} lan-coredns-deploy.yml -e target={founder_group}"
        ),
    ));
    Ok(())
}

/// Phase 13's mesh DNS step for a joiner's core node (gate row I3, ADR 1235).
/// A site cut off from its founder still resolves the goatnet's names only if
/// it runs a resolver of its own. goat-coredns.yml puts a CoreDNS replica of
/// the goatnet's zone on the node, and registers the site's own nameserver
/// group, `<site>-mesh-dns`, which lists this replica first and the founder's
/// second. A gate before it refuses an unset or unresolved API token
/// (GB-281); a site with no zone file to serve is refused when the plan is
/// made (GB-280).
///
/// NetBird assigns a created nameserver group's id, so on a goatnet with a hub
/// (`goatnet_hub_site`) only the hub creates one (class 5, GB-560). There the
/// node's run writes no NetBird object (`mesh_dns_register_group=false`), and
/// the group is written by the play's NetBird part (`--tags
/// netbird-nameserver`) run on the hub's group, through the hub's management,
/// with the joiner's servers and names given to it: the play's class-5 check
/// then judges the hub, as the `*-at-hub` steps are judged. With no hub named,
/// or one that no `<site_id>_hosts` group is, the node's run writes the group
/// through the founder's management.
fn mesh_dns(cx: &Converge, ev: &mut Vec<Phase>) -> Result<()> {
    let Converge {
        repo,
        gv,
        site_group,
        founder_site: founder,
        founder_group,
        pre,
        inv,
        ..
    } = *cx;
    let (site, node) = (cx.o.site, cx.o.node);
    let r = repo.display().to_string();
    let m = match mesh_dns_values(repo, gv, site, founder) {
        Ok(m) => m,
        Err(e)
            if e.downcast_ref::<goat_errors::Coded>()
                .is_some_and(|c| c.code == "GB-280") =>
        {
            // The zone mesh DNS looked for: the site's site_dns_zone, else the founder's.
            let wanted = [
                gv_first(gv, "site_dns_zone"),
                group_value(repo, founder_group, "site_dns_zone")
                    .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
                    .unwrap_or_default(),
            ]
            .into_iter()
            .find(|z| !z.is_empty());
            let Some(lan) = founder_lan_zone(repo, founder, founder_group)
                .filter(|l| wanted.as_deref() == Some(l.zone.as_str()))
            else {
                return Err(e);
            };
            return lan_dns_at_founder(cx, ev, &lan);
        }
        Err(e) => return Err(e),
    };
    let MeshDns {
        zone,
        dir,
        first_name,
        group_name,
        api,
        token,
        peer_group,
    } = &m;
    let p = |kind: &'static str, label: String, cmd: String| Phase {
        n: 13,
        kind,
        label,
        cmd,
        writes: Vec::new(),
    };
    let replica = format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml -l {node} -e mesh_dns_zone_dir_name={} -e mesh_coredns_smoke_test_name={}", sh_word(dir), sh_word(first_name));
    // The hub as the play's class-5 check reads it: the site's own
    // goatnet_hub_site, else group_vars/all's.
    let Some((hub, hub_group)) = declared_hub(repo, site_group) else {
        // The token is resolved through the injector, as the play reads it; its
        // value is never printed or put on a command line.
        ev.push(p("GATE", format!("[mesh DNS] the founder's management API token ({token}) resolves, before anything registers the site's nameserver group"), mesh_dns_token_gate(&r, token)));
        ev.push(p("A", format!("[mesh DNS] a replica of the goatnet's zone ({zone}, ops/dns/{dir}/mesh-hosts) on the node, and the site's own nameserver group {group_name}, this replica first and {founder}'s second, written through {founder}'s management: a site cut off from {founder} still resolves the goatnet's names"), format!("{replica} -e netbird_nameserver_group_name={} -e netbird_api={} -e netbird_api_token_envvar={} -e mesh_dns_peer_replica_group={}", sh_word(group_name), sh_word(api), sh_word(token), sh_word(peer_group))));
        return Ok(());
    };
    let h = mesh_dns_at_hub(repo, site, site_group, founder_group, &m, &hub, &hub_group)?;
    ev.push(p("GATE", format!("[mesh DNS] the hub's management API token ({}) resolves, before the node changes; the play asserts it on every run", h.token), mesh_dns_token_gate(&r, &h.token)));
    ev.push(p("A", format!("[mesh DNS] a replica of the goatnet's zone ({zone}, ops/dns/{dir}/mesh-hosts) on the node; it writes no NetBird object: the site's nameserver group is written at the goatnet's hub, next"), format!("{replica} -e netbird_api_token_envvar={} -e mesh_dns_register_group=false", sh_word(&h.token))));
    ev.push(p("A", format!("[mesh DNS] the site's own nameserver group {group_name}, {node}'s replica first and {founder}'s second, written at the goatnet's hub ({hub}, {hub_group}; goat-coredns.yml's NetBird part, whose class-5 check judges the hub): a site cut off from {founder} still resolves the goatnet's names"), mesh_dns_hub_cmd(&r, pre, inv, &m, &h, node, &format!("\\\"{node}\\\""))));
    Ok(())
}

/// Where a joining site's nameserver group is written when the goatnet names
/// a hub (class 5, GB-560): the hub's group, its management and that
/// management's token variable, and the site's handset switch.
#[derive(Debug, Clone)]
pub(crate) struct MeshDnsHub {
    /// The joining site the group serves: its description names it, not the hub.
    pub site: String,
    pub group: String,
    pub api: String,
    pub token: String,
    pub handset: String,
}

/// The hub's management, named as the founder's is (mesh_dns_values): the
/// founder's own when the hub is the founder's group. The site's handset
/// group (ADR 1175), under the site's own names, when the site turns it on;
/// never the hub's.
pub(crate) fn mesh_dns_at_hub(
    repo: &Path,
    site: &str,
    site_group: &str,
    founder_group: &str,
    m: &MeshDns,
    hub: &str,
    hub_group: &str,
) -> Result<MeshDnsHub> {
    let (api, token) = if hub_group == founder_group {
        (m.api.clone(), m.token.clone())
    } else {
        let plain = |k: &str| {
            group_value(repo, hub_group, k)
                .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
                .filter(|v| !v.is_empty() && !v.contains("{{"))
        };
        let Some(api_zone) = plain("public_mgmt_fqdn").or_else(|| plain("site_dns_zone")) else {
            return Err(goat_errors::coded("GB-497", format!("{site}'s nameserver group is written through the goatnet's hub's management ({hub}), and group_vars/{hub_group} names that management neither by public_mgmt_fqdn nor by site_dns_zone. Declare one there, then run again")).into());
        };
        (
            format!("https://{api_zone}/api"),
            format!(
                "{}_NB_API_TOKEN",
                hub_group.trim_end_matches("_hosts").to_uppercase()
            ),
        )
    };
    let own = crate::ansible_yaml::group_vars(repo, site_group)
        .ok()
        .unwrap_or_default();
    let all = crate::ansible_yaml::group_vars(repo, "all")
        .ok()
        .unwrap_or_default();
    let handset = if own
        .get("handset_dns_enabled")
        .or_else(|| all.get("handset_dns_enabled"))
        .is_some_and(ansible_bool)
    {
        let prefix = own
            .get("netbird_site_prefix")
            .and_then(|v| v.as_str())
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty() && !v.contains("{{"))
            .unwrap_or_else(|| site.to_uppercase());
        format!("-e handset_dns_enabled=true -e handset_dns_group_name={} -e handset_dns_group_member={}", sh_word(&format!("{site}-handset-dns")), sh_word(&format!("{prefix}-HANDSET")))
    } else {
        "-e handset_dns_enabled=false".to_string()
    };
    Ok(MeshDnsHub {
        site: site.to_string(),
        group: hub_group.to_string(),
        api,
        token,
        handset,
    })
}

/// The hub's run of goat-coredns.yml's NetBird part for a joining site's
/// nameserver group: limited to the hub's group, so the play's class-5 check
/// judges the hub, with the site's servers (`host`, and `index`, the Jinja
/// key of its first replica in hostvars) first and the founder's second.
pub(crate) fn mesh_dns_hub_cmd(
    r: &str,
    pre: &str,
    inv: &str,
    m: &MeshDns,
    h: &MeshDnsHub,
    host: &str,
    index: &str,
) -> String {
    let peer = &m.peer_group;
    // JSON, so Ansible takes it as the list the play's own default builds;
    // its templates are resolved against the run's inventory.
    let servers = format!(
        r#"{{"mesh_dns_servers": [{{"host": "{host}", "mesh_ip": "{{{{ hostvars[{index}].mesh_ip_a }}}}"}}, {{"host": "{{{{ groups[\"{peer}\"][0] }}}}", "mesh_ip": "{{{{ hostvars[groups[\"{peer}\"][0]].mesh_ip_a }}}}"}}]}}"#
    );
    format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml -l {} --tags netbird-nameserver -e netbird_nameserver_group_name={} -e mesh_dns_group_site={} -e netbird_nameserver_domain={} -e netbird_api={} -e netbird_api_token_envvar={} {} -e {}", h.group, sh_word(&m.group_name), sh_word(&h.site), sh_word(&m.zone), sh_word(&h.api), sh_word(&h.token), h.handset, sh_quote(&servers))
}

/// The goatnet's hub as a joining site's group_vars (or group_vars/all)
/// name it, a plain value, and the inventory group that is that Spock node.
pub(crate) fn declared_hub(repo: &Path, site_group: &str) -> Option<(String, String)> {
    let plain = |g: &str| {
        group_value(repo, g, "goatnet_hub_site")
            .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
            .filter(|v| !v.is_empty() && !v.contains("{{"))
    };
    let hub = plain(site_group).or_else(|| plain("all"))?;
    let group = hub_group(repo, &hub)?;
    (group != site_group).then_some((hub, group))
}

/// A single-host joining site's observability stack (gate row I3). A site
/// with no obs host of its own (no `has_obs_host: true`) runs Prometheus,
/// Alertmanager, the obs exporters and Grafana on its core node, from
/// `obs.yml`, the play for such a site. The play takes the site as one of its
/// own only when `obs_colocated_site_zones` in the site's group_vars maps it to
/// its zone; without that, the step is skipped and says what to declare.
///
/// Grafana's OAuth2 client is a Hydra client, a write only the goatnet's hub
/// makes (write inventory K15). So the client,
/// under the site's own id `grafana-<site_id>`, is written first at the hub's
/// Hydra (`grafana-oidc-client-at-hub.yml`, on the group whose Spock node name
/// is `goatnet_hub_site`), and `obs.yml` then runs with Grafana on and writes
/// no client of its own. Grafana's two credentials are required in phase 3
/// (GB-472). When the site turns Grafana off (`grafana_enabled: false`) it is
/// not built; when no group names a hub, Grafana is left off and the run
/// names it as not built. The hub is [`goatnet_hub`]'s: every site group
/// names the same hub, and join-node refuses an inventory that disagrees
/// (GB-513).
fn single_host_obs(cx: &Converge, ev: &mut Vec<Phase>) -> Result<()> {
    let Converge {
        r,
        gv,
        site_group,
        upper,
        pre,
        inv,
        ..
    } = *cx;
    let (site, node) = (cx.o.site, cx.o.node);
    if gv_matches(gv, "has_obs_host", "true") {
        return Ok(());
    }
    let p = |kind: &'static str, label: String, cmd: String| Phase {
        n: 13,
        kind,
        label,
        cmd,
        writes: Vec::new(),
    };
    if !gv_matches(gv, "obs_colocated_site_zones", "") {
        let why = format!("[obs, single-host] not deployed: {site} has no obs host of its own, and group_vars/{site_group}/vars.yml declares no obs_colocated_site_zones (its site_id mapped to its DNS zone), which obs.yml needs; declare it and resume with --from 13");
        ev.push(p(
            "SKIP",
            why.clone(),
            format!("echo {}", sh_quote(&format!(">> {why}"))),
        ));
        return Ok(());
    }
    let obs =
        format!("cd '{r}/ops/ansible' && {pre} {inv} obs.yml -e target={site_group} -l {node}");
    let pg =
        format!("-e 'postgres_superuser_password={{{{ lookup(\"env\", \"{upper}_PG_PASS\") }}}}'");
    if gv_matches(gv, "grafana_enabled", "false") {
        ev.push(p("A", format!("[obs, single-host] Prometheus, Alertmanager and the obs exporters on the core node (obs.yml), limited to the node: {site} has no obs host of its own, and turns Grafana off (grafana_enabled: false). Needs {upper}_POSTGRES_EXPORTER_PASS"), format!("{obs} -e grafana_enabled=false {pg}")));
        return Ok(());
    }
    let Some((hub, hub_group)) = goatnet_hub(cx, "Grafana's OAuth2 client")? else {
        ev.push(p("A", format!("[obs, single-host] Prometheus, Alertmanager and the obs exporters on the core node (obs.yml), limited to the node: {site} has no obs host of its own. Grafana is left off: its OAuth2 client is written at the goatnet's hub, and the goatnet names no hub (goatnet_hub_site) that a group of the inventory is. Needs {upper}_POSTGRES_EXPORTER_PASS"), format!("{obs} -e grafana_enabled=false {pg}")));
        return Ok(());
    };
    let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
    let what = format!("read by grafana at {site} (gate row I3)");
    // The lengths obs.yml and grafana-oidc-client-at-hub.yml require, checked
    // here so a short one stops the run before phase 4 changes the node.
    for (i, (env, min)) in [
        (format!("{upper}_GRAFANA_ADMIN_PASS"), 16),
        (format!("{upper}_GRAFANA_OIDC_CLIENT_SECRET"), 32),
    ]
    .iter()
    .enumerate()
    {
        let cmd = format!(
            "'{r}/ops/scripts/with-secrets' '{r}/ops/scripts/require-secret.sh' GB-472 {} {} {min}",
            sh_word(env),
            sh_quote(&what)
        );
        ev.insert(at + i, Phase { n: 3, kind: "GATE", label: format!("[obs, single-host] {env} resolves under the secrets posture, at least {min} characters, before the node changes: {what}"), cmd, writes: Vec::new() });
    }
    let id = "-e 'obs_grafana_oidc_client_id=grafana-{{ site_id }}'";
    // The site_id the joining group's own group_vars declare: the hub play
    // refuses a host of the group that resolves another.
    let joining_id = crate::federate::preflight::group_var(cx.repo, site_group, "site_id")
        .unwrap_or_else(|| site.to_string());
    ev.push(p("A", format!("[obs, single-host] {site}'s Grafana OAuth2 client, grafana-<site_id>, written at the goatnet's hub ({hub}, {hub_group}'s Hydra; grafana-oidc-client-at-hub.yml)"), format!("cd '{r}/ops/ansible' && {pre} {inv} grafana-oidc-client-at-hub.yml -e target={hub_group} -e joining_site_group={site_group} -e joining_site_id={} -e expected_goatnet_hub={}", sh_word(&joining_id), sh_word(&hub))));
    ev.push(p("A", format!("[obs, single-host] Prometheus, Alertmanager, the obs exporters and Grafana on the core node (obs.yml), limited to the node: {site} has no obs host of its own. Grafana logs in with the client the hub holds; the play writes none. Needs {upper}_POSTGRES_EXPORTER_PASS"), format!("{obs} -e obs_grafana_oidc_client_at_hub=true {id} {pg}")));
    Ok(())
}

/// A joining site's read-only NetBird dashboard (gate rows I3, I1;
/// docs/design/mesh-change-control.md §2). A site whose group_vars set
/// `netbird_dashboard_read_only: true` runs the dashboard alone, reading
/// management through its read-only route, and the end-state model then marks
/// the dashboard present at the site with no gap. Its OAuth2 client is a
/// public Hydra client, a write only the goatnet's hub makes (write inventory
/// K15): written first at the hub's Hydra under the site's own id,
/// `netbird-dashboard-<site_id>`, with the site's management audience
/// (`dashboard-oidc-client-at-hub.yml`), then `dashboard-deploy.yml` runs on
/// the node, read-only, with the client at the hub. No secret is read: the
/// client is public. The run is refused before any phase (GB-476) when the
/// goatnet names no hub that a group of the inventory is, the site's own
/// group vars declare no `auth_audience`, its `auth_audience` is built from
/// `netbird_dashboard_oidc_client_id` and it declares no client id of its own
/// (`netbird-dashboard-<site_id>`), or the site is the hub: there the
/// hub play would refuse, or the dashboard would not be read-only. The switch
/// and the audience are read as Ansible reads the group vars. Phase 3 runs the
/// hub play's own checks, check only, so an audience or site_id another site's
/// host holds, a hub with no single admin writer, or a hub that does not
/// answer stops the run (GB-476) before the node changes.
fn read_only_dashboard(cx: &Converge, ev: &mut Vec<Phase>) -> Result<()> {
    let Converge {
        repo,
        r,
        site_group,
        pre,
        inv,
        ..
    } = *cx;
    let (site, node) = (cx.o.site, cx.o.node);
    // The switch and the audience, read as Ansible reads the site's group vars:
    // group_vars/all, then the site's group (its file and every file under its
    // directory), a repeated key keeping its last value.
    let unreadable = |e: String| {
        goat_errors::coded("GB-476", format!("{e}, so whether {site} runs the read-only NetBird dashboard cannot be read. Nothing on the node was changed"))
    };
    let own = crate::ansible_yaml::group_vars(repo, site_group).map_err(unreadable)?;
    let all = crate::ansible_yaml::group_vars(repo, "all").map_err(unreadable)?;
    if !own
        .get("netbird_dashboard_read_only")
        .or_else(|| all.get("netbird_dashboard_read_only"))
        .is_some_and(ansible_bool)
    {
        return Ok(());
    }
    let Ok(services) = model_services(repo, site) else {
        return Ok(());
    };
    let on_node = |s: &serde_json::Value| {
        s.get("hosts")
            .and_then(|h| h.as_array())
            .is_none_or(|h| h.is_empty() || h.iter().any(|n| n.as_str() == Some(node)))
    };
    let declared = services.get("netbird-dashboard").is_some_and(|s| {
        s.get("present") == Some(&serde_json::Value::Bool(true))
            && s.get("gap").is_none_or(serde_json::Value::is_null)
            && on_node(s)
    });
    if !declared {
        return Ok(());
    }
    // The hub as the surfaces and Grafana take it: every site group names
    // the same one, and the joining site is not it (GB-513).
    let at_hub = goatnet_hub(cx, "the read-only NetBird dashboard's client")?;
    let mut missing = Vec::new();
    if at_hub.is_none() {
        missing
            .push("the goatnet's hub (goatnet_hub_site, in the goatnet's group_vars)".to_string());
    }
    // The audience is the site's own group's; one from group_vars/all is not.
    // Whether another site's host holds the same one is the hub play's to judge,
    // with every source of a variable resolved: phase 3 runs its checks below.
    let audience = own.get("auth_audience").is_some_and(|v| match v {
        serde_yaml::Value::String(a) => !a.trim().is_empty(),
        serde_yaml::Value::Null => false,
        _ => true,
    });
    if !audience {
        missing.push(format!("the site's management audience (auth_audience, in group_vars/{site_group}/; a value from group_vars/all is not the site's own), which the dashboard's client is written with"));
    }
    // A vars.yml copied from the founder (tutorial 2) carries its audience as
    // a template of the dashboard's client id; with no client id of the site's
    // own, it resolves to the founder's audience, which the hub play refuses.
    let own_str = |k: &str| own.get(k).and_then(|v| v.as_str()).map(str::trim);
    let own_client = [
        format!("netbird-dashboard-{site}"),
        "netbird-dashboard-{{ site_id }}".to_string(),
    ];
    if own_str("auth_audience").is_some_and(|a| a.contains("netbird_dashboard_oidc_client_id"))
        && !own_str("netbird_dashboard_oidc_client_id")
            .is_some_and(|c| own_client.iter().any(|w| w == c))
    {
        missing.push(format!("a dashboard client id of its own: its auth_audience is built from netbird_dashboard_oidc_client_id, and without the site's own it is the founder's audience, which the hub refuses. Add netbird_dashboard_oidc_client_id: \"netbird-dashboard-{site}\" to group_vars/{site_group}/vars.yml before the site's first run"));
    }
    if !missing.is_empty() {
        return Err(goat_errors::coded("GB-476", format!("group_vars/{site_group}/ sets netbird_dashboard_read_only, and the read-only dashboard's client is written at the goatnet's hub: {node} lacks {}. Declare {}, or turn netbird_dashboard_read_only off at {site}. Nothing on the node was changed", missing.join("; "), if missing.len() == 1 { "it" } else { "them" })).into());
    }
    let Some((hub, hub_group)) = at_hub else {
        return Ok(());
    };
    let hub_word = sh_word(&hub);
    // The hub play's own checks, read-only, before the node changes: the hub
    // answers, has one admin writer, and holds no other site's audience or
    // site_id. The play ends after them, before any Hydra call; only this
    // invocation sets the switch, and phase 13 passes it false.
    let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
    ev.insert(at, Phase {
        n: 3,
        kind: "GATE",
        label: format!("[read-only dashboard] the hub's checks for {site}'s dashboard client, read-only, before the node changes (dashboard-oidc-client-at-hub.yml, check only): the hub ({hub}, {hub_group}) answers and has one admin writer, and no other site's host declares {site}'s site_id or management audience. Nothing is written"),
        cmd: format!("cd '{r}/ops/ansible' && {{ {pre} {inv} dashboard-oidc-client-at-hub.yml -e target={hub_group} -e joining_site_group={site_group} -e expected_goatnet_hub={hub_word} -e dashboard_oidc_client_check_only=true || {{ echo 'GB-476: the hub refused the checks for the read-only dashboard client of {site} (above), or did not answer. Nothing on the node was changed'; exit 1; }}; }}"),
        writes: Vec::new(),
    });
    let p = |label: String, cmd: String| Phase {
        n: 13,
        kind: "A",
        label,
        cmd,
        writes: Vec::new(),
    };
    ev.push(p(
        format!("[read-only dashboard] {site}'s NetBird dashboard client, netbird-dashboard-<site_id>, a public client with {site}'s management audience, written at the goatnet's hub ({hub}, {hub_group}'s Hydra; dashboard-oidc-client-at-hub.yml)"),
        format!("cd '{r}/ops/ansible' && {pre} {inv} dashboard-oidc-client-at-hub.yml -e target={hub_group} -e joining_site_group={site_group} -e expected_goatnet_hub={hub_word} -e dashboard_oidc_client_check_only=false"),
    ));
    ev.push(p(
        "[read-only dashboard] the NetBird dashboard on the core node (dashboard-deploy.yml), limited to the node, read-only: it reaches management only through the read-only route, and signs in with the client the hub holds; the play writes none and reads no secret".to_string(),
        format!("cd '{r}/ops/ansible' && {pre} {inv} dashboard-deploy.yml -e target={site_group} -l {node} -e netbird_dashboard_read_only=true -e netbird_dashboard_oidc_client_at_hub=true -e 'netbird_dashboard_oidc_client_id=netbird-dashboard-{{{{ site_id }}}}' -e 'netbird_dashboard_oidc_audience={{{{ auth_audience }}}}'"),
    ));
    Ok(())
}

/// A site's Spock node name as spock-mesh-peering derives it from the site's
/// vars.yml: its `spock_node_name` when set, else `id` (its `site_id` with `-`
/// as `_`) plus `_a` when it declares `intra_site_pair: true`.
pub(crate) fn spock_node_name(vars: &Path, id: &str) -> String {
    let declared = gv_first(vars, "spock_node_name");
    if !declared.is_empty() && !declared.contains("{{") {
        return declared;
    }
    format!(
        "{id}{}",
        if gv_matches(vars, "intra_site_pair", "true") {
            "_a"
        } else {
            ""
        }
    )
}

/// The inventory group of the goatnet's hub: the site group
/// (`<site_id>_hosts`) whose site's Spock node name, derived as
/// spock-mesh-peering derives it ([`spock_node_name`]), is `hub`. None when
/// no group is.
pub(crate) fn hub_group(repo: &Path, hub: &str) -> Option<String> {
    let mut found: Vec<String> = std::fs::read_dir(repo.join("ops/ansible/group_vars"))
        .ok()?
        .flatten()
        .filter_map(|e| {
            let group = e.file_name().to_string_lossy().into_owned();
            let vars = e.path().join("vars.yml");
            let id = gv_first(&vars, "site_id").replace('-', "_");
            let name = spock_node_name(&vars, &id);
            (!id.is_empty() && group == format!("{id}_hosts") && name == hub).then_some(group)
        })
        .collect();
    found.sort();
    (found.len() == 1).then(|| found.remove(0))
}

/// The goatnet's hub, for a joining site's clients written at the hub (its
/// OIDC-gated surfaces and Grafana): every site group names the same hub;
/// join-node refuses an inventory that disagrees (GB-513, naming each file
/// and its value). `Ok(None)` when nothing names a hub; the caller says what
/// that leaves undone. `Some((hub, hub's group))` otherwise.
fn goatnet_hub(cx: &Converge, what: &str) -> Result<Option<(String, String)>> {
    let Converge {
        repo,
        site_group,
        founder_group,
        ..
    } = *cx;
    let (site, node) = (cx.o.site, cx.o.node);
    let key = "goatnet_hub_site";
    let refuse = |why: String| -> anyhow::Error {
        goat_errors::coded("GB-513", format!("join-node writes {what} for {site} at the goatnet's hub, and every site group names the same hub; join-node refuses an inventory that disagrees: {why}. Correct {key} in the files named here. Nothing on the node was changed")).into()
    };
    let at = |g: &str| {
        if g == "all" {
            "group_vars/all".to_string()
        } else {
            format!("group_vars/{g}/")
        }
    };
    // A value as written: (its text, whether it is a plain literal). A tagged
    // value (`!vault`) or a list or mapping is not a literal.
    let shown = |v: &serde_yaml::Value| -> Option<(String, bool)> {
        match v {
            serde_yaml::Value::String(v) => Some((v.trim().to_string(), true)),
            serde_yaml::Value::Bool(b) => Some((b.to_string(), true)),
            serde_yaml::Value::Number(n) => Some((n.to_string(), true)),
            serde_yaml::Value::Null => None,
            serde_yaml::Value::Tagged(t) => Some((
                format!("a !{} value", t.tag.to_string().trim_start_matches('!')),
                false,
            )),
            _ => Some(("a list or mapping".to_string(), false)),
        }
        .filter(|(v, _)| !v.is_empty())
    };
    // A group's value; a file of its group_vars join-node cannot read refuses.
    let unread = |e: String| {
        if e.ends_with(crate::ansible_yaml::VAULT_ENCRYPTED) {
            refuse(format!(
                "{e}; join-node reads {key} only as a literal in an unencrypted file"
            ))
        } else {
            refuse(format!("{e}, so whether it names a hub cannot be read"))
        }
    };
    let raw = |g: &str| -> Result<Option<(String, bool)>> {
        let m = crate::ansible_yaml::group_vars(repo, g).map_err(unread)?;
        Ok(m.get(key).and_then(shown))
    };
    let exists = |g: &str| {
        let base = repo.join("ops/ansible/group_vars");
        ["", ".yml", ".yaml", ".json"]
            .iter()
            .any(|ext| base.join(format!("{g}{ext}")).exists())
    };
    let founder_says_joiner = || {
        crate::ansible_yaml::group_vars(repo, founder_group)
            .ok()
            .and_then(|m| m.get("goatnet_founder").cloned())
            .is_some_and(|v| !ansible_bool(&v))
    };
    let founder_fault = if founder_group.is_empty() {
        Some(format!("group_vars/{site_group}/ names no join_founder_site, so the founder's group is not known"))
    } else if founder_group == site_group {
        Some(format!(
            "the founder's group (join_founder_site) is {site}'s own group, {site_group}"
        ))
    } else if !exists(founder_group) {
        Some(format!(
            "the founder's group {founder_group} (join_founder_site) has no group_vars"
        ))
    } else if founder_says_joiner() {
        Some(format!("the founder's group {founder_group} (join_founder_site) declares goatnet_founder: false"))
    } else {
        None
    };
    // Who names a hub: group_vars/all and the founder's group (the hub's
    // source), the joining site, and every other site group.
    #[derive(PartialEq, Clone, Copy)]
    enum Who {
        Source,
        Joiner,
        Other,
    }
    let founder_ok = founder_fault.is_none();
    let who = |g: &str| {
        if g == "all" || (founder_ok && g == founder_group) {
            Some(Who::Source)
        } else if g == site_group {
            Some(Who::Joiner)
        } else if g != founder_group {
            Some(Who::Other)
        } else {
            None
        }
    };
    // The inventory files the run passes (`-i`), in its order.
    let files: Vec<String> = {
        let words: Vec<&str> = cx.inv.split_whitespace().collect();
        words
            .windows(2)
            .filter(|w| w[0] == "-i")
            .map(|w| w[1].trim_matches(['\'', '"']).to_string())
            .collect()
    };
    // Every group the run's inventory defines, with group_vars counted for
    // those only (a group_vars entry no inventory group has, such as
    // `_examples`, is not read by Ansible).
    let texts = targets::ini_texts(repo, &files)
        .map_err(|e| refuse(format!("{e}, so whether it names a hub cannot be read")))?;
    let mut groups = targets::ini_groups(&texts);
    groups.insert("all".to_string());
    groups.insert("ungrouped".to_string());
    let mut order: Vec<String> = vec![
        "all".to_string(),
        founder_group.to_string(),
        site_group.to_string(),
    ];
    order.extend(
        groups
            .iter()
            .filter(|g| *g != "all" && *g != founder_group && *g != site_group)
            .cloned(),
    );
    let mut said: Vec<(Who, String, String, bool)> = Vec::new();
    for g in order
        .iter()
        .filter(|g| !g.is_empty() && groups.contains(*g))
    {
        if let (Some(w), Some((v, lit))) = (who(g), raw(g)?) {
            said.push((w, at(g), v, lit));
        }
    }
    // Only group_vars/all and the founder's group_vars beside the playbook
    // are the hub's source; an inventory's own variables, and the group_vars
    // beside an inventory, must agree with it.
    let not_source = |w: Who| if w == Who::Source { Who::Other } else { w };
    for (g, v, file) in targets::ini_group_values(&texts, key) {
        if let Some(w) = who(&g).filter(|_| !v.is_empty()) {
            said.push((not_source(w), format!("{file} [{g}:vars]"), v, true));
        }
    }
    let shown_rel = |rel: &str| rel.strip_prefix("ops/ansible/").unwrap_or(rel).to_string();
    let last_set = |files: Vec<(String, serde_yaml::Mapping)>| {
        files.into_iter().rev().find_map(|(rel, m)| {
            m.get(key)
                .and_then(shown)
                .map(|(v, lit)| (shown_rel(&rel), v, lit))
        })
    };
    let mut beside: Vec<String> = Vec::new();
    for f in &files {
        let d = std::path::Path::new(f)
            .parent()
            .map(|p| p.display().to_string())
            .unwrap_or_default();
        if !d.is_empty() && !beside.contains(&d) {
            beside.push(d);
        }
    }
    for d in &beside {
        for g in order
            .iter()
            .filter(|g| !g.is_empty() && groups.contains(*g))
        {
            let Some(w) = who(g) else { continue };
            if let Some((file, v, lit)) = last_set(
                crate::ansible_yaml::vars_by_file(repo, &format!("{d}/group_vars"), g)
                    .map_err(unread)?,
            ) {
                said.push((not_source(w), file, v, lit));
            }
        }
        if let Some((file, v, lit)) = last_set(
            crate::ansible_yaml::vars_by_file(repo, &format!("{d}/host_vars"), node)
                .map_err(unread)?,
        ) {
            said.push((Who::Joiner, file, v, lit));
        }
    }
    // The node's own values: its host_vars, and its line in each inventory.
    for (rel, m) in crate::ansible_yaml::vars_by_file(repo, "host_vars", node).map_err(unread)? {
        if let Some((v, lit)) = m.get(key).and_then(shown) {
            said.push((
                Who::Joiner,
                rel.strip_prefix("ops/ansible/").unwrap_or(&rel).to_string(),
                v,
                lit,
            ));
        }
    }
    for (v, file) in targets::ini_host_values(&texts, node, key) {
        if !v.is_empty() {
            said.push((Who::Joiner, file, v, true));
        }
    }
    if let Some((_, file, v, _)) = said
        .iter()
        .find(|(_, _, v, lit)| !lit || v.contains("{{") || v.contains("{%"))
    {
        return Err(refuse(format!(
            "{file} sets {key} to {v}, which is not a plain value; it must be a literal site name"
        )));
    }
    let says = |v: &[&(Who, String, String, bool)]| {
        v.iter()
            .map(|(_, w, h, _)| format!("{w} says {h}"))
            .collect::<Vec<_>>()
            .join(", ")
    };
    let source: Vec<&(Who, String, String, bool)> =
        said.iter().filter(|(w, ..)| *w == Who::Source).collect();
    let rest: Vec<&(Who, String, String, bool)> =
        said.iter().filter(|(w, ..)| *w != Who::Source).collect();
    let Some(hub) = source.first().map(|(_, _, h, _)| h.clone()) else {
        if said.is_empty() {
            return Ok(None);
        }
        let fault = founder_fault.map(|f| format!(" ({f})")).unwrap_or_default();
        let at_founder = if founder_group.is_empty() {
            "the founder's group".to_string()
        } else {
            at(founder_group)
        };
        return Err(refuse(format!(
            "the hub is named by {} or {at_founder}{fault}, and neither names one; {}",
            at("all"),
            says(&rest)
        )));
    };
    if source.iter().any(|(_, _, h, _)| *h != hub) {
        return Err(refuse(says(&source)));
    }
    if let Some(f) = founder_fault {
        return Err(refuse(format!("{}, and {f}", says(&source))));
    }
    let wrong: Vec<&(Who, String, String, bool)> =
        rest.into_iter().filter(|(_, _, h, _)| *h != hub).collect();
    if !wrong.is_empty() {
        return Err(refuse(format!("{}, and {}", says(&source), says(&wrong))));
    }
    let Some(hub_at) = hub_group(repo, &hub) else {
        return Err(refuse(format!(
            "{} names {hub}, and no <site_id>_hosts group of the inventory is that Spock node",
            says(&source)
        )));
    };
    if hub_at == site_group {
        return Err(refuse(format!(
            "{key} names {hub}, which is {site}'s own group ({site_group})"
        )));
    }
    Ok(Some((hub, hub_at)))
}

/// What phase 13's built-in steps work with: the steps of a type file whose
/// logic is goatbuilder's own (targets::BUILTINS).
struct Converge<'a> {
    repo: &'a Path,
    r: &'a str,
    o: &'a Options<'a>,
    gv: &'a Path,
    site_group: &'a str,
    group: &'a str,
    upper: &'a str,
    founder_site: &'a str,
    founder_group: &'a str,
    pre: &'a str,
    inv: &'a str,
}

/// The label of a LAN site's front door step.
const FRONT_DOOR_LAN: &str = "[front door] the site's LAN TLS routes (lan-traefik-routes.yml, the internal-CA mgmt-identity leaf), limited to the node: a LAN site (no dashboard_cert_delivery_mode: acme) whose signal federation is declared off";

/// The label of the strict DNS step a deferred front door adds after lan-coredns.
const CONSOLE_DNS_AFTER_LAN_DNS: &str = "[site services] the identity console's name in the site's LAN DNS (lan-traefik-routes.yml --tags console-dns), limited to the node, now that lan-coredns is deployed: the front door left the question to this step";

/// GB-641 at a LAN joiner: the front door runs lan-traefik-routes.yml before
/// the site services deploy lan-coredns, so the play's question to the site's
/// LAN DNS for the identity console's name would meet nothing listening. No
/// run ends without the question asked strictly once:
///
/// - this run deploys lan-coredns after the front door: the front door leaves
///   the question (`-e lan_routes_check_console_dns=false`), and a strict run
///   asks it after lan-coredns. That is the console's own Traefik run where
///   this run plans one later; otherwise a step right after lan-coredns runs
///   the play's DNS tasks alone (`--tags console-dns`, with `true`). A core
///   node whose site places the console on another node gets that step.
/// - this run plans the console's own Traefik run after the front door and no
///   lan-coredns: the front door leaves the question to that run.
/// - otherwise the front door is the only run of the play, and it asks.
fn defer_front_door_console_dns(ev: &mut Vec<Phase>, node: &str) {
    let Some(door) = ev
        .iter()
        .position(|p| p.n == 13 && p.label == FRONT_DOOR_LAN)
    else {
        return;
    };
    let tail = format!(" -l {node}");
    let Some(head) = ev[door].cmd.strip_suffix(&tail).map(str::to_string) else {
        return;
    };
    let strict = |p: &Phase| {
        p.n == 13
            && p.cmd.contains(" lan-traefik-routes.yml ")
            && p.cmd.contains(" -e lan_routes_check_console_dns=true ")
    };
    let lan_dns = ev[door..]
        .iter()
        .position(|p| {
            p.n == 13 && p.cmd.contains(" lan-coredns-deploy.yml ") && p.cmd.ends_with(&tail)
        })
        .map(|i| door + i);
    let by = match lan_dns {
        Some(at) => {
            if !ev[at..].iter().any(strict) {
                ev.insert(
                    at + 1,
                    p13(
                        "A",
                        CONSOLE_DNS_AFTER_LAN_DNS,
                        format!(
                            "{head} -e lan_routes_check_console_dns=true --tags console-dns{tail}"
                        ),
                    ),
                );
            }
            "a strict run of the play's DNS tasks after lan-coredns is deployed, later in this run"
        }
        None if ev[door..].iter().any(strict) => "the console's own Traefik run, later in this run",
        None => return,
    };
    let d = &mut ev[door];
    d.cmd = format!("{head} -e lan_routes_check_console_dns=false{tail}");
    d.label = format!(
        "{FRONT_DOOR_LAN}; the identity console's name is asked of the site's LAN DNS by {by}"
    );
}

/// One of phase 13's steps.
fn p13(kind: &'static str, label: &str, cmd: String) -> Phase {
    Phase {
        n: 13,
        kind,
        label: label.to_string(),
        cmd,
        writes: Vec::new(),
    }
}

impl Converge<'_> {
    /// The steps a type file names `name`, in their order.
    fn builtin(&self, name: &str, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            gv,
            site_group,
            founder_site,
            founder_group,
            upper,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        match name {
            "seed-and-replicate" => self.seed_and_replicate(ev)?,
            "signal-federation" => {
                signal_federation(ev, repo, gv, site, founder_site, pre, inv);
            }
            "site-leaves" => self.site_leaves(ev)?,
            // The site's key service in standby, when its pinned image knows it.
            "key-service" => key_service(ev, repo, site, site_group, node, pre, inv)?,
            // The site's own SPIRE server and agent (ADR 1164).
            "site-spire" => {
                site_spire(
                    ev,
                    repo,
                    site,
                    site_group,
                    founder_site,
                    founder_group,
                    node,
                    upper,
                    pre,
                    inv,
                )?;
                site_spire_federation(
                    ev,
                    repo,
                    site,
                    site_group,
                    founder_site,
                    founder_group,
                    node,
                    pre,
                    inv,
                )?;
            }
            // A network-jump machine's agent-only SPIRE node (ADR 1164).
            "site-spire-agent" => site_spire_agent(self, ev)?,
            "front-door" => self.front_door(ev),
            "health-publishers" => self.health_publishers(ev)?,
            // The site's own mesh DNS replica (ADR 1235).
            "mesh-dns" => mesh_dns(self, ev)?,
            // A single-host site's observability stack (gate row I3).
            "single-host-obs" => single_host_obs(self, ev)?,
            // A joining site's read-only NetBird dashboard (gate rows I3, I1).
            "read-only-dashboard" => read_only_dashboard(self, ev)?,
            "founder-bootstrap" => self.founder_bootstrap(ev),
            // A joining site's second core, its streaming standby (GBI-45).
            "joiner-standby" => self.joiner_standby(ev)?,
            // An obs node of a founder site runs the utility play, which is
            // not in a public clone: refused when the plan is made.
            "utility-play-present" => {
                if let Some(missing) = crate::standup::obs_play_missing(repo) {
                    return Err(goat_errors::coded("GB-248", missing).into());
                }
            }
            // The loader refuses a name that is not in targets::BUILTINS.
            other => {
                return Err(goat_errors::coded(
                    "GB-374",
                    format!("the built-in step '{other}' is not one join-node runs"),
                )
                .into())
            }
        }
        Ok(())
    }

    fn ev_secrets(&self) -> String {
        let upper = self.upper;
        format!("-e 'postgres_superuser_password={{{{ lookup(\"env\", \"{upper}_PG_PASS\") }}}}' -e 'netbird_encryption_key={{{{ lookup(\"env\", \"{upper}_NB_ENCKEY\") }}}}' -e 'pgbackrest_cipher_pass={{{{ lookup(\"env\", \"{upper}_BKP_KEY\") }}}}'")
    }

    /// A joiner's core node seeded from its founder and replicating both ways.
    fn seed_and_replicate(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            gv,
            group,
            upper,
            founder_site,
            founder_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let ev_secrets = self.ev_secrets();
        let intra_pair = gv_matches(gv, "intra_site_pair", "true");
        if founder_site.is_empty() {
            return Err(goat_errors::coded("GB-250", format!("group_vars/{group}/vars.yml declares goatnet_founder: false and no join_founder_site — a joiner must name the founder it seeds from")).into());
        }
        // site-seed-from-peer.yml is the generic play; a site that keeps its
        // own <site>-seed-from-peer.yml gets that one instead.
        let seed_play = crate::standup::site_play(repo, site, "seed-from-peer.yml");
        // A site's own copy of the seed play is checked against the generic
        // play it was derived from before phase 13 changes anything (GB-362).
        if let Some((label, cmd)) =
            crate::standup::site_play_gate(repo, r, site, "seed-from-peer.yml")
        {
            ev.push(p13("GATE", &label, cmd));
        }
        // The wiring below runs its Spock roles only where the host's own
        // variables declare replication (spock-mesh-wire.yml's `when:`), on the
        // node and on the founder alike; elsewhere it is a no-op that reports
        // done. A goatlite founder declares none (goatlite-growth.md section 5).
        // The management tables replicate only where spock_mesh_databases pulls
        // netbird_mgmt (ADR 1084 D1), and the seed and its checks compare exactly
        // those, so without it the sites drift. Both sides are asked before
        // anything changes (GB-417).
        ev.push(p13("GATE", &format!("[core, joiner] replication is declared on both sides: the node and {founder_group}'s A host each declare participates_in_spock, a topology, ory_spock_enabled and the netbird_mgmt replication set the seed compares (read-only; GB-417 names each missing value)"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-join-replication-declared.yml -e join_check_node={} -e join_check_site={site} -e join_check_founder_group={}", sh_word(node), sh_word(founder_group))));
        // site_id reaches the joiner's passes as a PLAY variable, never as
        // `-e site_id`: an extra var sets every host's site_id to this site,
        // and the Spock roles' inventory walk then finds no peer.
        self.require_bootstrap_env(ev);
        let bs = crate::standup::bootstrap_play(repo, site);
        let p1 = if intra_pair {
            format!("{ev_secrets} -e participates_in_spock=false")
        } else {
            format!(
                "{ev_secrets} -e participates_in_spock=false -e has_durable_independent_state=true"
            )
        };
        // Pass 1 runs site-bootstrap's `stack` plays only, as standup's
        // phase 5 does: the `after-ory` plays wait for the management
        // service, which waits for Hydra, which the next step deploys.
        // Pass 3 runs the after-ory plays once Ory is up: the stack plays
        // read nothing pass 3 changes, so running them again repeats pass 1.
        ev.push(p13("A", "[core, joiner] pass 1 — bootstrap without Spock, the stack plays only (AutoMigrate creates the schema once, on the empty DB; Postgres initialises with the founder's encoding; the after-ory plays wait for Ory, deployed next)", format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {bs} {p1} --skip-tags after-ory")));
        ev.push(p13("A", "[core, joiner] the service deploys the seed needs (kratos/hydra schemas): ory", format!("cd '{r}/ops/ansible' && {pre} {inv} ory-deploy.yml --limit {node} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{upper}_PG_PASS\") }}}}'")));
        ev.push(p13("A", &format!("[core, joiner] pass 2 — seed-from-peer: data-only copy from founder {founder_site} (fails loud if the account is populated)"), format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {seed_play} -e site_id={site}")));
        // Row 9: the seed carries the founder's data and the subscriptions
        // only later writes (synchronize_data false), so a founder write
        // between the two is never sent. Before Spock is wired, every seed
        // table must still equal the founder's (GB-367).
        ev.push(p13("GATE", "[core, joiner] the seed is still current: every seed table equals the founder's, before Spock is wired (row counts and checksums, read-only; GB-367 names each table that differs: re-seed)", format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} spock-seed-current-check.yml -e site_id={site} -e seed_check_phase=before")));
        // Ory (Phase 7D) subscribes each side only to a peer that already has
        // its ory_narrow node, and its history reconcile checks the reverse
        // subscription on the peer, so the three steps below are staged:
        // joiner node+repset, founder node+repset+subscription, joiner
        // subscription+reconcile (which copies history both ways).
        // A replicated admin stores' database is left out of this wiring: its
        // tables exist only once the admin surfaces are deployed, and the
        // schema floors refuse it before then. admin_surfaces seeds and wires it.
        let deferred = admin_database_replicated(gv);
        let (skip, skip_key, skip_note) = match &deferred {
            Some(db) => (
                format!(" -e '{{\"spock_mesh_skip_databases\":[\"{db}\"]}}'"),
                format!(",\"spock_mesh_skip_databases\":[\"{db}\"]"),
                format!(" ({db} left out: wired with the admin surfaces)"),
            ),
            None => (String::new(), String::new(), String::new()),
        };
        ev.push(p13("A", &format!("[core, joiner] pass 3 — bootstrap with Spock: netbird subscriptions on both sides, polled to replicating; Ory node + repset only{skip_note}"), format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {bs} {ev_secrets} -e ory_spock_wire_subscriptions=false{skip} --skip-tags stack")));
        ev.push(p13("A", &format!("[core, joiner] the founder-side mirror on {founder_group}, peer={site} only (the same change, not a follow-up): netbird + Ory node, repset, subscription{skip_note}"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false{skip_key}}}'", sh_word(founder_group))));
        // In island mode the joiner's wiring next checks the reverse
        // subscription on every peer its inter_site_spock_peers names, so each
        // peer besides the founder gets the same mirror first.
        for peer in crate::standup::spock_mirror_peers(gv, site, founder_site) {
            let pg = format!("{}_hosts", peer.replace('-', "_"));
            ev.push(p13("A", &format!("[core, joiner] the peer-side mirror on {pg}, peer={site} only (inter_site_spock_peers in group_vars/{group}/vars.yml names it): netbird + Ory node, repset, subscription{skip_note}"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false,\"spock_peer_owed_if_down\":true{skip_key}}}'", sh_word(&pg))));
        }
        // The founder carries out the hub's directives from here on: the hub
        // admits the next site (admit_site) and severs one (sever_site) through
        // the ledger the mirror just installed, and a site with no applier
        // never records either (ADR 1205, ADR 1311). Standup bootstraps the
        // founder before it declares replication, so its applier is installed
        // here; idempotent, and skipped where the founder declares no Spock or no hub.
        // The founder's name is a declared value: quoted, unlike the joiner's own.
        let fbs = {
            let own = format!("{founder_site}-bootstrap.yml");
            if repo.join("ops/ansible").join(&own).is_file() {
                sh_word(&own)
            } else {
                format!(
                    "site-bootstrap-for.yml -e {}",
                    sh_word(&format!("bootstrap_site={founder_site}"))
                )
            }
        };
        ev.push(p13("A", &format!("[core, joiner] the hub-directive applier on {founder_group} (site-bootstrap, tag hub-directives): the founder applies the hub's admit_site and sever_site from now on"), format!("cd '{r}/ops/ansible' && {pre} {inv} {fbs} --tags hub-directives")));
        ev.push(p13("A", &format!("[core, joiner] the joiner's Spock wiring again, now that the founder's half exists: Ory subscription + history reconcile{skip_note}"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {node}{skip}")));
        // And once the joiner's subscriptions from the founder have caught
        // up: a write made before they existed never arrives (GB-367).
        ev.push(p13("GATE", "[core, joiner] the seed reached the wire: once the subscriptions from the founder have caught up, every seed table equals the founder's (GB-367 names each table that differs)", format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} spock-seed-current-check.yml -e site_id={site} -e seed_check_phase=after")));
        // Drift-watch at every site this join wired, each reading itself and
        // every peer site its own group_vars wire (no peer override, unlike
        // the mirrors): the count of each site's goat_ceiling_refused that
        // SpockCeilingRefused alerts on (ADR 1205 D10).
        // A peer besides the founder that does not answer ends as owed, as its
        // mirror does (spock_peer_owed_if_down).
        let mut watched = vec![(founder_group.to_string(), "")];
        watched.extend(
            crate::standup::spock_mirror_peers(gv, site, founder_site)
                .iter()
                .map(|p| {
                    (
                        format!("{}_hosts", p.replace('-', "_")),
                        " -e spock_peer_owed_if_down=true",
                    )
                }),
        );
        watched.push((node.to_string(), ""));
        for (w, owed) in &watched {
            ev.push(p13("A", &format!("[core, joiner] drift-watch on {w}, reading its own site and every peer site it wires (spock-drift-watch.yml)"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-drift-watch.yml --limit {}{owed}", sh_word(w))));
        }
        Ok(())
    }

    /// The site's router and service leaves, minted and staged.
    fn site_leaves(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        // The site's router and service leaves (gate row I3), before the
        // router, whose play reads the router leaf.
        let l = leaves(repo, site)?;
        ev.push(p13("T", &format!("[certificates] mint the site's leaves from ops/enrollment/manifests/{site}-certs.yaml (idempotent: a leaf already minted is kept)"), format!("'{r}/ops/scripts/mint-site-certs.sh' {}", sh_word(site))));
        if !l.staged.is_empty() {
            let only = format!(
                "{{\"leaf_only\": [{}]}}",
                l.staged
                    .iter()
                    .map(|n| format!("\"{n}\""))
                    .collect::<Vec<_>>()
                    .join(", ")
            );
            ev.push(p13("A", &format!("[certificates] stage the service leaves the manifest carries onto the node ({})", l.staged.join(", ")), format!("cd '{r}/ops/ansible' && {pre} {inv} stage-service-leaves.yml -e target={site_group} -l {node} -e leaf_src_dir={} -e {}", sh_word(&l.out_dir), sh_quote(&only))));
        }
        Ok(())
    }

    /// The site's front door, when signal federation did not set it up.
    fn front_door(&self, ev: &mut Vec<Phase>) {
        let Converge {
            r,
            gv,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        // The site's front door (gate row I3). Signal federation sets it up
        // with the federation routers; a site that declares federation off
        // gets it here, for its profile: an internet site (ACME delivery,
        // as standup reads it) its public certificate and routes, a LAN
        // site its internal-CA routes, whose leaf is minted above.
        if !gv_first(gv, "signal_federation_absent_reason").is_empty() {
            if gv_matches(gv, "dashboard_cert_delivery_mode", "acme") {
                ev.push(p13("A", "[front door] the site's public certificate and routes (traefik-acme.yml, ACME DNS-01), limited to the node: an internet site (dashboard_cert_delivery_mode: acme) whose signal federation, which sets the door up otherwise, is declared off", format!("cd '{r}/ops/ansible' && {pre} {inv} traefik-acme.yml -e target={site_group} -l {node}")));
            } else {
                // Strict here; defer_front_door_console_dns hands the check to
                // the console's own Traefik run when this run plans one.
                ev.push(p13("A", FRONT_DOOR_LAN, format!("cd '{r}/ops/ansible' && {pre} {inv} lan-traefik-routes.yml -e target={site_group} -e site_id={site} -l {node}")));
            }
        }
    }

    /// The health publishers the site declares.
    fn health_publishers(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let l = leaves(repo, site)?;
        // The health publishers the site declares (gate row I3), on the
        // router, with the service leaves staged above.
        match declared_publishers(repo, site)? {
            Ok(pubs) if pubs.is_empty() => {
                let why = format!("[health publishers] none deployed: the end-state model marks no health publisher present at {site}");
                ev.push(p13(
                    "SKIP",
                    &why,
                    format!("echo {}", sh_quote(&format!(">> {why}"))),
                ));
            }
            Ok(pubs) => {
                // Every publisher reads the router's stack name (GB-361).
                let site_id = crate::federate::preflight::group_var(repo, site_group, "site_id")
                    .unwrap_or_else(|| site.to_string());
                let roles: Vec<&str> = pubs.iter().map(|(name, _)| *name).collect();
                crate::zenoh_stack::check(repo, site_group, &site_id, &roles)?;
                // Each publisher runs with its own leaf, minted from the
                // manifest and staged above: one the manifest does not
                // carry is refused now, not at staging or at deploy.
                let no_leaf: Vec<&str> = pubs
                    .iter()
                    .map(|(name, _)| *name)
                    .filter(|name| !l.staged.iter().any(|s| s == name))
                    .collect();
                if !no_leaf.is_empty() {
                    let (them, add) = if no_leaf.len() == 1 {
                        ("it", format!("a leaf named {}", no_leaf[0]))
                    } else {
                        ("them", "a leaf named for each of them".to_string())
                    };
                    return Err(goat_errors::coded("GB-364", format!("the end-state model marks {} present at {site}, and ops/enrollment/manifests/{site}-certs.yaml carries no leaf for {them}: join-node deploys each health publisher the site declares with the leaf it mints from that manifest. Add {add} to the manifest, as ops/enrollment/manifests/TEMPLATE-certs.yaml shows, or declare the publisher absent at {site} in ops/pins/fleet-pins.yaml with its reason", no_leaf.join(", "))).into());
                }
                for (name, play) in pubs {
                    ev.push(p13("A", &format!("[health publishers] {name} ({play}), limited to the node: the end-state model marks it present at {site}"), format!("cd '{r}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}")));
                }
            }
            Err(why) => {
                let label = format!("[health publishers] not deployed: the end-state model was not read ({why}), so which publishers {site} declares is not known; fix that and resume with --from 13");
                ev.push(p13(
                    "SKIP",
                    &label,
                    format!("echo {}", sh_quote(&format!(">> {label}"))),
                ));
            }
        }
        self.site_storage(ev, &l)?;
        self.site_services(ev)?;
        self.oidc_surfaces(ev)?;
        self.admin_surfaces(ev)
    }

    /// The site services a joining site declares that write no identity
    /// client (gate row I3): its LAN DNS, the docs surface and the log
    /// shipper (`SITE_SERVICES`), each
    /// only when the end-state model marks it present on this node, after the
    /// site's storage. Each credential their plays read is required in phase 3,
    /// before the node changes (GB-512). A model that was not read deploys
    /// none; the publishers' SKIP line already says why.
    fn site_services(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Ok(services) = model_services(repo, site) else {
            return Ok(());
        };
        let on = |s: &serde_json::Value| {
            s.get("hosts")
                .and_then(|h| h.as_array())
                .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(node)))
        };
        let placed = services.values().any(on);
        let here = |s: &serde_json::Value| {
            if placed {
                on(s)
            } else {
                s.get("class").and_then(|c| c.as_str()) == Some("mgmt")
            }
        };
        let present: Vec<(&str, &str)> = SITE_SERVICES
            .iter()
            .copied()
            .filter(|(name, _)| {
                services.get(*name).is_some_and(|s| {
                    s.get("present") == Some(&serde_json::Value::Bool(true))
                        && s.get("gap").is_none_or(serde_json::Value::is_null)
                        && here(s)
                })
            })
            .collect();
        if present.is_empty() {
            return Ok(());
        }
        let missing: Vec<String> = present
            .iter()
            .filter(|(_, play)| !repo.join("ops/ansible").join(play).is_file())
            .map(|(name, play)| format!("{name} (ops/ansible/{play})"))
            .collect();
        if !missing.is_empty() {
            return Err(goat_errors::coded("GB-463", format!("the end-state model marks {} present at {site}, and this checkout has no play for {}: join-node deploys each site service the site declares. Bring the play into the checkout, or declare the service absent at {site} in ops/pins/fleet-pins.yaml (or turn its switch off in group_vars/{site_group}/) with its reason", missing.join(", "), if missing.len() == 1 { "it" } else { "them" })).into());
        }
        // What the roles read only in one mode, by the site's declaration:
        // the release token only for a private release (goat-docs reads it
        // for nothing else), the log shipper's S3 ingest pair only when its
        // durable sink is s3 (the role reads them with a default, so the
        // scan of its words does not find them).
        let says = |key: &str| {
            crate::federate::preflight::group_var(repo, site_group, key)
                .or_else(|| crate::federate::preflight::group_var(repo, "all", key))
        };
        if present.iter().any(|(name, _)| *name == "lan-coredns") {
            lan_zone_file(repo, site, site_group, &says)?;
        }
        let private = says("goat_docs_release_private").is_some_and(|v| v == "true");
        let s3 = present.iter().any(|(name, _)| *name == "goat-logship")
            && says("logship_durable_sink_mode").is_some_and(|v| v == "s3");
        let adjust = |needed: &mut std::collections::BTreeSet<String>| {
            if !private {
                needed.retain(|env| !env.split('|').any(|a| a == "GOAT_CLI_RELEASE_TOKEN"));
            }
            if s3 {
                needed.extend([
                    "LOGSHIP_S3_ACCESS_KEY_ID".to_string(),
                    "LOGSHIP_S3_SECRET_ACCESS_KEY".to_string(),
                ]);
            }
        };
        self.require_credentials(
            ev,
            &present,
            &site_service_ledger,
            &adjust,
            ("GB-512", "the site's services", "[site services]"),
        )?;
        for (name, play) in present {
            ev.push(p13("A", &format!("[site services] {name} ({play}), limited to the node: the end-state model marks it present at {site}"), format!("cd '{r}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}")));
        }
        Ok(())
    }

    /// The site's OIDC-gated surfaces (gate row I3): isitup, the consistency
    /// console, relay-health and the compliance proxy (`OIDC_SURFACES`), each
    /// only when the end-state model marks it present on this node with no
    /// gap, after the site's services and before its admin surfaces. Each
    /// surface's OAuth2 client is a Hydra client, a write only the goatnet's
    /// hub makes (write inventory K15): it is
    /// written first at the hub's Hydra under `<surface>-<site_id>`
    /// (`site-oidc-client-at-hub.yml`, on the group whose Spock node name is
    /// `goatnet_hub_site`), then the surface's play runs on the node with its
    /// client at the hub and that id. The hub is [`goatnet_hub`]'s: every site
    /// group names the same hub, and join-node refuses an inventory that
    /// disagrees. The run is refused before any phase (GB-513) when no group
    /// names a hub, the inventory disagrees on it, or the checkout has no play
    /// for a surface.
    /// In phase 3, before the node changes, each credential the plays read is
    /// required by name (the compliance proxy's fixed names always), and the
    /// hub play's own checks run check only (GB-513). A model that was not
    /// read deploys none; the publishers' SKIP line already says why.
    fn oidc_surfaces(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Ok(services) = model_services(repo, site) else {
            return Ok(());
        };
        let on = |s: &serde_json::Value| {
            s.get("hosts")
                .and_then(|h| h.as_array())
                .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(node)))
        };
        let placed = services.values().any(on);
        let here = |s: &serde_json::Value| {
            if placed {
                on(s)
            } else {
                s.get("class").and_then(|c| c.as_str()) == Some("mgmt")
            }
        };
        let built = |s: &serde_json::Value| {
            s.get("present") == Some(&serde_json::Value::Bool(true))
                && s.get("gap").is_none_or(serde_json::Value::is_null)
                && here(s)
        };
        let surfaces: Vec<(&str, &str, &str, &str)> = OIDC_SURFACES
            .iter()
            .copied()
            .filter(|(name, ..)| services.get(*name).is_some_and(built))
            .collect();
        if surfaces.is_empty() {
            return Ok(());
        }
        let names = surfaces
            .iter()
            .map(|(name, ..)| *name)
            .collect::<Vec<_>>()
            .join(", ");
        let mut absent: Vec<String> = surfaces
            .iter()
            .filter(|(_, play, ..)| !repo.join("ops/ansible").join(play).is_file())
            .map(|(name, play, ..)| format!("{name} (ops/ansible/{play})"))
            .collect();
        if !repo.join("ops/ansible").join(OIDC_HUB_PLAY).is_file() {
            absent.push(format!(
                "the hub's client step (ops/ansible/{OIDC_HUB_PLAY})"
            ));
        }
        if !absent.is_empty() {
            return Err(goat_errors::coded("GB-513", format!("the end-state model marks {names} present at {site}, and this checkout has no play for {}: join-node deploys each OIDC-gated surface the site declares, its client written at the goatnet's hub. Bring the play into the checkout, or turn the surface's switch off in group_vars/{site_group}/ with its reason. Nothing on the node was changed", absent.join(", "))).into());
        }
        if targets::load(repo)?.get(self.o.class).is_none() {
            return Ok(());
        }
        let Some((hub, hub_at)) = goatnet_hub(self, &format!("the OAuth2 clients of {names}"))?
        else {
            return Err(goat_errors::coded("GB-513", format!("the end-state model marks {names} present at {site}, and each one's OAuth2 client is written at the goatnet's hub: {node} lacks the goatnet's hub (goatnet_hub_site, in group_vars/all or the founder's group). Declare it, or turn the surface's switch off in group_vars/{site_group}/ with its reason. Nothing on the node was changed")).into());
        };
        let present: Vec<(&str, &str)> = surfaces
            .iter()
            .map(|(name, play, ..)| (*name, *play))
            .collect();
        let compliance = present.iter().any(|(name, _)| *name == "compliance-proxy");
        let adjust = |needed: &mut std::collections::BTreeSet<String>| {
            // ansible-preflight.sh sets the deploy's source tree on every
            // play (the rollback ledger and isitup record it): not a credential.
            needed.retain(|env| env != "GOAT_DEPLOY_SOURCE_TREE");
            // compliance-proxy-deploy.yml reads these by fixed name in its
            // own vars, which the scan of the group_vars does not see.
            if compliance {
                needed.extend(COMPLIANCE_PROXY_ENV.iter().map(|e| e.to_string()));
            }
        };
        self.require_credentials(
            ev,
            &present,
            &oidc_ledger,
            &adjust,
            (
                "GB-513",
                "the site's OIDC-gated surfaces",
                "[OIDC surfaces]",
            ),
        )?;
        // The hub play's own checks, read-only, after the credential gates
        // and before the node changes: the surface, the redirect URI, the
        // secret, the hub and its one admin writer. The play ends before any
        // call to Hydra; only this invocation sets the switch true.
        let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
        for (i, (name, ..)) in surfaces.iter().enumerate() {
            ev.insert(
                at + i,
                self.oidc_hub_check(&hub, &hub_at, name, "[OIDC surfaces, hub checks]"),
            );
        }
        for (name, play, switch, id) in surfaces {
            ev.push(self.oidc_hub_write(&hub, &hub_at, name, "[OIDC surfaces]"));
            let switch = if switch.is_empty() {
                String::new()
            } else {
                format!(" -e {switch}=true")
            };
            ev.push(p13("A", &format!("[OIDC surfaces] {name} ({play}), limited to the node: the end-state model marks it present at {site}; it signs in with the client the hub holds, and the play writes none"), format!("cd '{r}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}{switch} -e '{id}={name}-{{{{ site_id }}}}'")));
        }
        Ok(())
    }

    /// The hub play's arguments for `surface`'s client of this site at the
    /// goatnet's hub (`hub`, the group `hub_at`), check only or the write.
    /// join-node passes the joining group's own `site_id` (the hub play
    /// refuses a host of the group that resolves another) and the hub it read.
    fn oidc_hub_args(&self, hub: &str, hub_at: &str, surface: &str, check_only: bool) -> String {
        let Converge {
            repo,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let site_id = crate::federate::preflight::group_var(repo, site_group, "site_id")
            .unwrap_or_else(|| self.o.site.to_string());
        format!(
            "{pre} {inv} {OIDC_HUB_PLAY} -e target={hub_at} -e joining_site_group={site_group} -e site_oidc_surface={surface} -e site_oidc_client_check_only={check_only} -e joining_site_id={} -e expected_goatnet_hub={}",
            sh_word(&site_id),
            sh_word(hub)
        )
    }

    /// Phase 3: the hub play's own checks for `surface`'s client, check only,
    /// before the node changes. A refusal stops the run (GB-513).
    fn oidc_hub_check(&self, hub: &str, hub_at: &str, surface: &str, tag: &str) -> Phase {
        let site = self.o.site;
        let refused = sh_quote(&format!("GB-513: the hub refused the checks for the {surface} client of {site} (above), or did not answer. Nothing on the node was changed"));
        Phase {
            n: 3,
            kind: "GATE",
            label: format!("{tag} {site}'s {surface} client, read-only, before the node changes ({OIDC_HUB_PLAY}, check only): the hub ({hub}, {hub_at}) answers and has one admin writer, the redirect URI is https on {site}'s own names, and the client secret is resolved. Nothing is written"),
            cmd: format!("cd '{}/ops/ansible' && {{ {} || {{ echo {refused}; exit 1; }}; }}", self.r, self.oidc_hub_args(hub, hub_at, surface, true)),
            writes: Vec::new(),
        }
    }

    /// Phase 13: `surface`'s client of this site, `<surface>-<site_id>`,
    /// written at the goatnet's hub.
    fn oidc_hub_write(&self, hub: &str, hub_at: &str, surface: &str, tag: &str) -> Phase {
        let site = self.o.site;
        p13("A", &format!("{tag} {site}'s {surface} OAuth2 client, {surface}-<site_id>, written at the goatnet's hub ({hub}, {hub_at}'s Hydra; {OIDC_HUB_PLAY})"), format!("cd '{}/ops/ansible' && {}", self.r, self.oidc_hub_args(hub, hub_at, surface, false)))
    }

    /// The site's own object store and audit writer (gate row I3, #725), after
    /// the health publishers: MinIO, then the audit subscriber, each only when
    /// the end-state model marks it present at the site. Each credential the
    /// two plays read is required in phase 3, before the node changes
    /// (GB-462). A model that was not read deploys neither; the publishers'
    /// SKIP line already says why.
    fn site_storage(&self, ev: &mut Vec<Phase>, l: &Leaves) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Ok(services) = model_services(repo, site) else {
            return Ok(());
        };
        // Present at the site, and placed on this node: the model's hosts name
        // it, or, when they name no node of this run, its class is the core
        // run's (as `unbuilt` reads a node the model does not place).
        let on = |s: &serde_json::Value| {
            s.get("hosts")
                .and_then(|h| h.as_array())
                .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(node)))
        };
        let placed = services.values().any(on);
        let here = |s: &serde_json::Value| {
            if placed {
                on(s)
            } else {
                s.get("class").and_then(|c| c.as_str()) == Some("mgmt")
            }
        };
        let present: Vec<(&str, &str)> = SITE_STORAGE
            .iter()
            .copied()
            .filter(|(name, _)| {
                services.get(*name).is_some_and(|s| {
                    s.get("present") == Some(&serde_json::Value::Bool(true)) && here(s)
                })
            })
            .collect();
        if present.is_empty() {
            return Ok(());
        }
        let missing: Vec<String> = present
            .iter()
            .filter(|(_, play)| !repo.join("ops/ansible").join(play).is_file())
            .map(|(name, play)| format!("{name} (ops/ansible/{play})"))
            .collect();
        if !missing.is_empty() {
            return Err(goat_errors::coded("GB-463", format!("the end-state model marks {} present at {site}, and this checkout has no play for {}: join-node deploys each site service the site declares. Bring the play into the checkout, or declare the service absent at {site} in ops/pins/fleet-pins.yaml (or turn its switch off in group_vars/{site_group}/) with its reason", missing.join(", "), if missing.len() == 1 { "it" } else { "them" })).into());
        }
        if present.iter().any(|(name, _)| *name == "audit-subscriber") {
            // The audit subscriber is a fabric client: it reads the router's
            // stack name (GB-361) and runs with its own leaf (GB-463 without one).
            let site_id = crate::federate::preflight::group_var(repo, site_group, "site_id")
                .unwrap_or_else(|| site.to_string());
            crate::zenoh_stack::check(repo, site_group, &site_id, &["audit-subscriber"])?;
            if !l.staged.iter().any(|s| s == "audit-subscriber") {
                return Err(goat_errors::coded("GB-463", format!("the end-state model marks audit-subscriber present at {site}, and ops/enrollment/manifests/{site}-certs.yaml carries no leaf for it: join-node deploys it with the leaf it mints from that manifest. Add a leaf named audit-subscriber to the manifest, as ops/enrollment/manifests/TEMPLATE-certs.yaml shows, or declare audit-subscriber absent at {site} in ops/pins/fleet-pins.yaml with its reason")).into());
            }
        }
        self.require_credentials(
            ev,
            &present,
            &|name| {
                if name == "minio" {
                    "minio"
                } else {
                    "audit-subscriber"
                }
            },
            &|_| {},
            ("GB-462", "the site's storage", "[site storage]"),
        )?;
        for (name, play) in present {
            ev.push(p13("A", &format!("[site storage] {name} ({play}), limited to the node: the end-state model marks it present at {site}"), format!("cd '{r}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}")));
        }
        Ok(())
    }

    /// The admin surfaces of a joining site (gate rows I3 and I4): the portal,
    /// the id console and the onboard-runner, each one
    /// the end-state model marks present at the site with no gap, which it
    /// does once the goatnet opens a write class (`island_write_classes`;
    /// design island-mode-multi-writer.md §9.2). Their plays' admin-write
    /// guard then installs them on a node that declares its site, and each
    /// surface away from the hub refuses every write whose class is not open.
    /// So the run refuses (GB-479) before any phase when the goatnet opens no
    /// class, the node declares no `goatnet_site` or the goatnet no
    /// `goatnet_hub_site`: the guard would skip or refuse the node, and the
    /// surface would not be built. Each credential their plays read is
    /// required in phase 3 (GB-480).
    ///
    /// The id console's OAuth2 client is a Hydra client, a write only the
    /// goatnet's hub makes (write inventory K15). As for the OIDC-gated
    /// surfaces, it is written first at the hub's Hydra under
    /// `id-console-<site_id>` (`site-oidc-client-at-hub.yml`), its checks run
    /// check only in phase 3, and the console's play then runs on the node
    /// with its client at the hub and that id (`ID_CONSOLE_AT_HUB`). The run
    /// is refused before any phase (GB-513) when the checkout has no hub play
    /// or the inventory disagrees on the hub.
    fn admin_surfaces(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            gv,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Ok(services) = model_services(repo, site) else {
            return Ok(());
        };
        let on = |s: &serde_json::Value| {
            s.get("hosts")
                .and_then(|h| h.as_array())
                .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(node)))
        };
        let placed = services.values().any(on);
        let here = |s: &serde_json::Value| {
            if placed {
                on(s)
            } else {
                s.get("class").and_then(|c| c.as_str()) == Some("mgmt")
            }
        };
        let built = |s: &serde_json::Value| {
            s.get("present") == Some(&serde_json::Value::Bool(true))
                && s.get("gap").is_none_or(serde_json::Value::is_null)
                && here(s)
        };
        let present: Vec<(&str, &str)> = ADMIN_SURFACES
            .iter()
            .copied()
            .filter(|(name, _)| services.get(*name).is_some_and(built))
            .collect();
        if present.is_empty() {
            return Ok(());
        }
        let names = present
            .iter()
            .map(|(name, _)| *name)
            .collect::<Vec<_>>()
            .join(", ");
        let targets = targets::load(repo)?;
        let Some(t) = targets.get(self.o.class) else {
            return Ok(());
        };
        let listed = targets::list_entries(repo, t, site, node, "island_write_classes")?
            .filter(|(n, _)| *n > 0);
        let open = listed.is_some();
        let mut missing = Vec::new();
        if !open {
            missing.push("a write class open at every site (island_write_classes, in the goatnet's group_vars)".to_string());
        }
        if !targets::resolves(repo, t, site, node, "goatnet_site")? {
            missing.push(format!("the node's site name (goatnet_site, in host_vars/{node}: the Spock node name of {site})"));
        }
        if !targets::resolves(repo, t, site, node, "goatnet_hub_site")? {
            missing.push(
                "the goatnet's hub (goatnet_hub_site, in the goatnet's group_vars)".to_string(),
            );
        }
        if !missing.is_empty() {
            return Err(goat_errors::coded("GB-479", format!("the end-state model marks {names} present at {site}, and an admin surface is built at a joining site only where the admin-write guard installs it: {node} lacks {}. Declare {}, or declare the surface absent at {site} (its switch false in group_vars/{site_group}/, or a deviation in ops/pins/fleet-pins.yaml) with its reason. Nothing on the node was changed", missing.join("; "), if missing.len() == 1 { "it" } else { "them" })).into());
        }
        if let Some((_, at)) = &listed {
            g3_passed(repo, at)?;
        }
        // A replicated admin stores' database (seed-and-replicate left it out)
        // is seeded from the founder by its own play before it is wired.
        let deferred = admin_database_replicated(gv);
        let mut absent: Vec<String> = present
            .iter()
            .filter(|(_, play)| !repo.join("ops/ansible").join(play).is_file())
            .map(|(name, play)| format!("{name} (ops/ansible/{play})"))
            .collect();
        if let Some(db) = &deferred {
            if !repo.join("ops/ansible").join(ADMIN_DB_SEED_PLAY).is_file() {
                absent.push(format!(
                    "the seed of {db} from the founder (ops/ansible/{ADMIN_DB_SEED_PLAY})"
                ));
            }
        }
        if !absent.is_empty() {
            return Err(goat_errors::coded("GB-463", format!("the end-state model marks {} present at {site}, and this checkout has no play for {}: join-node deploys each site service the site declares. Bring the play into the checkout, or declare the service absent at {site} in ops/pins/fleet-pins.yaml (or turn its switch off in group_vars/{site_group}/) with its reason", absent.join(", "), if absent.len() == 1 { "it" } else { "them" })).into());
        }
        let (console_surface, console_switch, console_id) = ID_CONSOLE_AT_HUB;
        let console_hub = if present.iter().any(|(name, _)| *name == "id-admin-console") {
            if !repo.join("ops/ansible").join(OIDC_HUB_PLAY).is_file() {
                return Err(goat_errors::coded("GB-513", format!("the end-state model marks id-admin-console present at {site}, and its OAuth2 client is written at the goatnet's hub: this checkout has no hub client step (ops/ansible/{OIDC_HUB_PLAY}). Bring the play into the checkout, or turn the console's switch off in group_vars/{site_group}/ with its reason. Nothing on the node was changed")).into());
            }
            let Some(h) = goatnet_hub(self, "the id console's OAuth2 client")? else {
                return Err(goat_errors::coded("GB-513", format!("the end-state model marks id-admin-console present at {site}, and its OAuth2 client is written at the goatnet's hub: {node} lacks the goatnet's hub (goatnet_hub_site, in group_vars/all or the founder's group). Declare it, or turn the console's switch off in group_vars/{site_group}/ with its reason. Nothing on the node was changed")).into());
            };
            Some(h)
        } else {
            None
        };
        // The portal's and the console's stores provision their databases as
        // the Postgres superuser (goat-zenoh-portal-store, id-admin-console-store):
        // their plays take the site's password as the spire, ory and obs steps
        // do, and phase 3 requires it by name.
        let pg_env = format!("{}_PG_PASS", self.upper);
        let reads_pg = |name: &str| ADMIN_SURFACES_READING_PG.contains(&name);
        let any_pg = present.iter().any(|(name, _)| reads_pg(name));
        let adjust = |needed: &mut std::collections::BTreeSet<String>| {
            if any_pg {
                needed.insert(pg_env.clone());
            }
        };
        self.require_credentials(
            ev,
            &present,
            &admin_ledger,
            &adjust,
            ("GB-480", "the site's admin surfaces", "[admin surfaces]"),
        )?;
        if let Some((hub, hub_at)) = &console_hub {
            let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
            ev.insert(
                at,
                self.oidc_hub_check(hub, hub_at, console_surface, "[admin surfaces, hub checks]"),
            );
        }
        // With the admin stores' database replicated, the console comes first
        // (it makes its tables when it starts), then the portal's store alone
        // (the registry's schema), the seed of that database from the founder,
        // its Spock wiring on both sides, and then the portal and the runner.
        let mut ordered = present.clone();
        if deferred.is_some() {
            ordered.sort_by_key(|(name, _)| *name != "id-admin-console");
        }
        let mut seeded = deferred.is_none();
        for (name, play) in ordered {
            if !seeded && name != "id-admin-console" {
                self.seed_and_wire_admin_database(
                    ev,
                    deferred.as_deref().unwrap_or_default(),
                    present.iter().any(|(n, _)| *n == "portal"),
                    &pg_env,
                );
                seeded = true;
            }
            let pg = if reads_pg(name) {
                format!(" -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{pg_env}\") }}}}'")
            } else {
                String::new()
            };
            let mut client = String::new();
            if let (Some((hub, hub_at)), "id-admin-console") = (&console_hub, name) {
                ev.push(self.oidc_hub_write(hub, hub_at, console_surface, "[admin surfaces]"));
                client = format!(" -e {console_switch}=true -e '{console_id}={console_surface}-{{{{ site_id }}}}'");
            }
            let signs_in = if client.is_empty() {
                ""
            } else {
                "; it signs in with the client the hub holds, and the play writes none"
            };
            ev.push(p13("A", &format!("[admin surfaces] {name} ({play}), limited to the node: the goatnet opens a write class, and {node} declares its site; away from the hub it refuses every write whose class is not open{signs_in}"), format!("cd '{}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}{client}{pg}", self.r)));
            // The console's Traefik router is rendered only by the site's
            // Traefik play (push::then_play): traefik-acme.yml at an internet
            // site, lan-traefik-routes.yml at a LAN site. It is re-applied after
            // the console's play, as `goatbuilder deploy` does, or the console's
            // name is served Traefik's default certificate.
            if name == crate::push::THEN_COMPONENT {
                let acme = gv_matches(gv, "dashboard_cert_delivery_mode", "acme");
                let then_play = crate::push::then_play(acme);
                // At a LAN site this run is the strict one: -e outranks every
                // inventory value, and the play refuses the key from a site file.
                let site_arg = if acme {
                    String::new()
                } else {
                    format!(" -e site_id={site} -e lan_routes_check_console_dns=true")
                };
                ev.push(p13("A", &format!("[admin surfaces] {name}'s Traefik router ({then_play}), limited to the node, after the console's play as id-admin-console-deploy.yml requires: the Traefik play renders the console's router (id_admin_console_enabled)"), format!("cd '{}/ops/ansible' && {pre} {inv} {then_play} -e target={site_group}{site_arg} -l {node}", self.r)));
            }
        }
        if !seeded {
            self.seed_and_wire_admin_database(
                ev,
                deferred.as_deref().unwrap_or_default(),
                false,
                &pg_env,
            );
        }
        Ok(())
    }

    /// A joiner's replicated admin stores' database `db`, once the id console
    /// has made its tables: the portal's store alone installs the registry's
    /// schema (`portal_store_only`, when the portal is built here), the seed
    /// play copies the founder's rows into the empty tables, and Spock wires
    /// `db` on the founder, on every other peer the site names, then on the
    /// node, as seed-and-replicate wires netbird (it left `db` out).
    fn seed_and_wire_admin_database(
        &self,
        ev: &mut Vec<Phase>,
        db: &str,
        portal: bool,
        pg_env: &str,
    ) {
        let Converge {
            r,
            gv,
            site_group,
            group,
            founder_site,
            founder_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        if portal {
            ev.push(p13("A", &format!("[admin surfaces] the portal's store alone (portal-deploy.yml, portal_store_only), limited to the node: the registry's schema in {db}, before {db} is seeded; the portal starts after the seed"), format!("cd '{r}/ops/ansible' && {pre} {inv} portal-deploy.yml -e target={site_group} -l {node} -e portal_store_only=true -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{pg_env}\") }}}}'")));
        }
        ev.push(p13("A", &format!("[admin surfaces] seed {db} from founder {founder_site}: data-only, the tables {db} replicates, into the node's empty tables (refuses a table that holds rows or a node already wired)"), format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {ADMIN_DB_SEED_PLAY} -e site_id={site}")));
        // A peer besides the founder that does not answer ends its mirror as
        // owed (spock_peer_owed_if_down); the founder's must run.
        let mirror = |g: &str, owed: &str| {
            format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false{owed}}}'", sh_word(g))
        };
        ev.push(p13("A", &format!("[admin surfaces] the founder-side mirror on {founder_group}, peer={site} only: {db} node, repsets, subscription, now that {site}'s {db} holds the founder's rows"), mirror(founder_group, "")));
        for peer in crate::standup::spock_mirror_peers(gv, site, founder_site) {
            let pg = format!("{}_hosts", peer.replace('-', "_"));
            ev.push(p13("A", &format!("[admin surfaces] the peer-side mirror on {pg}, peer={site} only (inter_site_spock_peers in group_vars/{group}/vars.yml names it): {db} node, repsets, subscription"), mirror(&pg, ",\"spock_peer_owed_if_down\":true")));
        }
        ev.push(p13("A", &format!("[admin surfaces] the joiner's Spock wiring with {db}: node, repsets and subscriptions, polled to replicating"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {node}")));
    }

    /// Each credential the plays of `present` read, required by name (never by
    /// value) through the declared secrets posture in phase 3, before phase 4
    /// changes the node: one gate per variable, refusing with `code`, the
    /// label tagged `tag` and the message naming `reader`; `adjust` edits the
    /// set first. A name that is not a variable name is refused before any
    /// command is built.
    fn require_credentials(
        &self,
        ev: &mut Vec<Phase>,
        present: &[(&str, &str)],
        ledger_of: &dyn Fn(&str) -> &'static str,
        adjust: &dyn Fn(&mut std::collections::BTreeSet<String>),
        (code, reader, tag): (&str, &str, &str),
    ) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            ..
        } = *self;
        let site = self.o.site;
        // Each credential the plays read, by name, never by value: required
        // through the declared secrets posture before phase 4 changes the node.
        let groups = vec!["all".to_string(), site_group.to_string()];
        let mut needed: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
        for (name, play) in present {
            let ledger = ledger_of(name);
            needed.extend(
                crate::doctor::secrets_needed(
                    repo,
                    &groups,
                    name,
                    ledger,
                    &repo.join("ops/ansible").join(play),
                )
                .into_values(),
            );
        }
        adjust(&mut needed);
        // Every name, each alternative too, is a plain environment variable
        // name before any command is built: the names come from parsing the
        // site's group_vars and the roles, and one with a quote, a space or a
        // `$(...)` would otherwise become shell.
        let plain = regex::Regex::new(r"^[A-Za-z_][A-Za-z0-9_]*$").expect("a valid pattern");
        for env in &needed {
            if let Some(bad) = env.split('|').find(|a| !plain.is_match(a)) {
                // The file that names it: one whose text holds it, else the
                // one that sets site_id, which roles compute names from.
                let in_group = |pred: &dyn Fn(&str) -> bool| {
                    groups.iter().find_map(|g| {
                        let dir = repo.join("ops/ansible/group_vars").join(g);
                        let mut files: Vec<std::path::PathBuf> = std::fs::read_dir(&dir)
                            .ok()?
                            .flatten()
                            .map(|e| e.path())
                            .collect();
                        files.sort();
                        files
                            .into_iter()
                            .find(|f| std::fs::read_to_string(f).is_ok_and(|t| pred(&t)))
                    })
                };
                let shown = |f: std::path::PathBuf| {
                    f.strip_prefix(repo).unwrap_or(&f).display().to_string()
                };
                let at = match in_group(&|t| t.contains(bad)) {
                    Some(f) => shown(f),
                    None => match in_group(&|t| t.lines().any(|l| l.starts_with("site_id:"))) {
                        Some(f) => format!(
                            "{} (its site_id, which the roles build the name from)",
                            shown(f)
                        ),
                        None => {
                            format!("the roles' defaults, or ops/ansible/group_vars/{site_group}/")
                        }
                    },
                };
                return Err(goat_errors::coded(code, format!("{at} names {bad:?} as the environment variable holding a credential {reader} reads, and that is not a variable name (letters, digits and underscores, not starting with a digit): join-node requires each such credential by name before the node changes, and builds no command from a name that is not one. Correct the name in {at}")).into());
            }
        }
        let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
        let names: Vec<&str> = present.iter().map(|(name, _)| *name).collect();
        let what = format!("read by {} at {site} (gate row I3)", names.join(" and "));
        for (i, env) in needed.iter().enumerate() {
            // `A|B`: either name serves; the first that holds a value is used.
            let alts: Vec<&str> = env.split('|').collect();
            let cmd = if alts.len() == 1 {
                format!("'{r}/ops/scripts/with-secrets' '{r}/ops/scripts/require-secret.sh' {code} {} {}", sh_word(env), sh_quote(&what))
            } else {
                let any = alts
                    .iter()
                    .map(|a| format!("[ -n \"${{{a}:-}}\" ]"))
                    .collect::<Vec<_>>()
                    .join(" || ");
                format!(
                    "'{r}/ops/scripts/with-secrets' bash -c {}",
                    sh_quote(&format!(
                        "{any} || '{r}/ops/scripts/require-secret.sh' {code} {} {}",
                        sh_word(alts[0]),
                        sh_quote(&what)
                    ))
                )
            };
            ev.insert(at + i, Phase { n: 3, kind: "GATE", label: format!("{tag} {env} resolves under the secrets posture, before the node changes: {what}"), cmd, writes: Vec::new() });
        }
        Ok(())
    }

    /// site-bootstrap.yml asserts every name in the site's `required_env_vars`,
    /// else its `mgmt_stack_profile`'s list, before any task; no task looks those
    /// names up, so no credential gate above finds them. Checked in phase 3,
    /// after the joiner's secrets step and before phase 4 changes the node, by
    /// the code standup's phase 1 reads the same list with
    /// (standup-required-inputs.py --env-gate). A site that declares neither
    /// key has no list to check.
    fn require_bootstrap_env(&self, ev: &mut Vec<Phase>) {
        let Converge {
            r, gv, site_group, ..
        } = *self;
        if !gv_matches(gv, "required_env_vars", "") && !gv_matches(gv, "mgmt_stack_profile", "") {
            return;
        }
        let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
        ev.insert(at, Phase { n: 3, kind: "GATE", label: format!("[site-bootstrap] every name its required env vars gate asserts (group_vars/{site_group} required_env_vars, else the profile's list) resolves under the secrets posture, before the node changes; phase 13 runs the play"), cmd: format!("'{r}/ops/scripts/with-secrets' python3 '{r}/ops/scripts/standup-required-inputs.py' {} --env-gate", sh_word(self.o.site)), writes: Vec::new() });
    }

    /// The founder site's core node. Standup builds the founder's first core,
    /// so a core joined here is a second one at the same site, and the only
    /// second core a site runs is its streaming standby (`intra_site_pair`).
    /// Without that declaration site-bootstrap skips the standby and the node
    /// comes up as a second primary: its own empty NetBird database, and a
    /// management service whose OIDC endpoint is a Hydra that runs only on the
    /// primary (`ory-deploy.yml`), so it restarts until the run gives up. The
    /// step is then a refusal (GB-440), and `plan` refuses the run at its
    /// first phase too, before the node changes.
    fn founder_bootstrap(&self, ev: &mut Vec<Phase>) {
        let Converge {
            r,
            gv,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        if !gv_matches(gv, "intra_site_pair", "true") {
            ev.push(p13("GATE", &format!("[core, founder site] refused: a core joined to {site} is its streaming standby, which the site does not declare (GB-440)"), format!("echo {} >&2; exit 1", sh_quote(&standby_refusal(site, site_group, node, false)))));
            return;
        }
        // A joiner's account arrives from the founder (seed-from-peer, then
        // Spock), and site-bootstrap mints an account, so needs an owner, only on
        // a founder (goatnet_founder): the owner is a founder's word alone, and an
        // unattended joiner run has no OWNER_EMAIL to set.
        let ev_secrets = self.ev_secrets();
        let ev_bootstrap =
            format!("-e site_id={site} -e bootstrap_owner_email=\"$OWNER_EMAIL\" {ev_secrets}");
        self.require_bootstrap_env(ev);
        ev.push(p13("A", "[core, founder site] site-bootstrap on the node (intra_site_pair: the A→B streaming standby is phase 6A of the play)", format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} site-bootstrap.yml {ev_bootstrap}")));
    }

    /// A joining site's second core, its streaming standby: router_role B
    /// beside the site's one A host, which join-node built first. The joiner
    /// steps build a site's primary (its seed, its Spock node, its own SPIRE
    /// server), so none runs here. The node takes a SPIRE agent attesting to
    /// the A host's server (one server per site, ADR 1164), the A host takes
    /// the primary side of the pair, and site-bootstrap on the node makes it a
    /// streaming copy of the A host (phase 6A), as at a founder's pair.
    ///
    /// The site must declare the pair (GB-645) and its Spock node's name
    /// (`spock_node_name`, GB-644): the roles name a pair's node `<site>_a`,
    /// so a site built with one core would see its live node renamed. A gate
    /// reads the A host's live node before anything changes.
    fn joiner_standby(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            gv,
            site_group,
            upper,
            founder_site,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Some(primary) = standby_primary(repo, site_group, node) else {
            return Err(goat_errors::coded("GB-483", format!("{node} is not the second core of {site}: its router_role is not B, or {site_group} has no single router_role A host beside it in inventory/mgmt-hosts.ini")).into());
        };
        if !gv_matches(gv, "intra_site_pair", "true") {
            ev.push(p13("GATE", &format!("[core, joiner standby] refused: {node} is {site}'s streaming standby, which the site does not declare (GB-645)"), format!("echo {} >&2; exit 1", sh_quote(&standby_refusal(site, site_group, node, true)))));
            return Ok(());
        }
        let declared = gv_first(gv, "spock_node_name");
        if declared.is_empty() || declared.contains("{{") {
            let id = crate::federate::preflight::group_var(repo, site_group, "site_id")
                .unwrap_or_else(|| site.to_string())
                .replace('-', "_");
            return Err(goat_errors::coded("GB-644", format!("{site} declares intra_site_pair: true for its standby core {node}, and group_vars/{site_group}/vars.yml declares no spock_node_name. The roles name a pair's Spock node {id}_a and a single core's {id}, so a site whose A host {primary} was built with one core would see its live node renamed, orphaning every subscription to it. Declare spock_node_name: the name of the node {primary} runs ({id} when it was built as the site's only core, {id}_a when built as a pair), then run join-node again; a gate reads the live name on {primary} before anything changes")).into());
        }
        let founder_up = if founder_site.is_empty() {
            upper.to_string()
        } else {
            founder_site.replace('-', "_").to_uppercase()
        };
        let repl = format!("-e 'postgres_replicator_password={{{{ lookup(\"env\", \"{founder_up}_REPLICATOR_PASS\") or lookup(\"env\", \"{upper}_REPLICATOR_PASS\") }}}}'");
        let pair = |tag: &str| {
            format!("cd '{r}/ops/ansible' && {pre} {inv} joiner-standby-pair.yml -e target={site_group} -l {primary} --tags {tag}")
        };
        ev.push(p13("GATE", &format!("[core, joiner standby] {site}'s Spock node on {primary} is {declared}, the spock_node_name the site declares: the pair renames no live node (read-only; GB-644)"), pair("pair-node-name")));
        let a = spire_agent_values(
            repo,
            site,
            site_group,
            founder_site,
            node,
            "the standby core",
        )?;
        let path = if a.on_mesh {
            format!("{}'s mesh address", a.server)
        } else {
            format!("the LAN address {}", a.addr)
        };
        ev.push(spire_agent_step(
            r, pre, inv, site_group, node, site, &a.server, &path, a.port, &a.site_id,
        ));
        ev.push(p13("A", &format!("[core, joiner standby] the primary side of the pair on {primary} (joiner-standby-pair.yml, postgres-streaming-replication): the replicator role under the goatnet's one password, pg_hba admitting the standby's mesh_ip_b, the WAL retention caps"), format!("{} {repl}", pair("pair-primary"))));
        let bs = crate::standup::bootstrap_play(repo, site);
        ev.push(p13("A", &format!("[core, joiner standby] site-bootstrap on the node, without Spock: phase 6A makes it a streaming copy of {primary} (a base backup, then streaming); the joiner's account and Spock node stay {primary}'s"), format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {bs} {} -e participates_in_spock=false {repl}", self.ev_secrets())));
        ev.push(p13("GATE", &format!("[core, joiner standby] {primary} sees a streaming standby in pg_stat_replication (read-only)"), pair("pair-verify")));
        Ok(())
    }
}

/// The groups a type of goatcore's may declare in `mesh_groups:`, each with
/// the one type it is for (a private overlay's type: see [`RESERVED_GROUPS`]):
/// - BREAKGLASS, a node-class tier whose reach its own ADR bounds, for the
///   breakglass type only (ADR 1114);
/// - INFRA, the substrate tier, for the obs type only (ADR 1275: standup's
///   phase 12 already puts a founder site's obs hosts in it);
/// - NETWORK-JUMP, the network-gear jump box's tier, for the network-jump type
///   only (ADR 1280; ADR 1131 lets nothing reach it);
/// - FUSION, the gear class of a box that publishes derived data, for the
///   goat-processors type only (ADR 1275 2d: the `goat` CLI's node classes
///   name it for that function);
/// - SIMPLE-BOUNDARY, for the simple-boundary type only, and TAP, for the
///   network-tap and goatrope types only: node classes that are never
///   delegable (ADR 1275 2a and 2b; goatrope declares TAP while it declares
///   no relay, which GB-605 refuses);
/// - FIRST-BITE, for the first-bite type only: a node class that is never
///   delegable, with KID's reach (ADR 1284);
/// - VENDOR-GATEWAY, for the vendor-gateway type only: a node class that is
///   never delegable, for a machine that sends fabric data to vendors' systems
///   (ADR 1275 2f);
/// - SCAPEGOAT, for the scapegoat type only: a node class that is never
///   delegable, with VENDOR-GATEWAY's shape, for a machine that speaks to a
///   sensor outside the mesh (ADR 1300);
/// - PEERING-EDGE, for the federation-boundary type only (ADR 1219; ADR 1275
///   Decision 4), and placed, never minted: see `PLACED_GROUPS`.
///
/// No other type may declare any of them, an overlay's included. Each is held
/// to the checks of `declared_group_problem`: the site's taxonomy has the
/// group, and a one-way rule of its rule intents declares PLATFORM-ADMIN
/// reaching it, or, for a group in UNREACHED_GROUPS, no rule reaches it at
/// all. Never PLATFORM-ADMIN or another person tier.
const DECLARABLE_GROUPS: &[(&str, &str)] = &[
    ("BREAKGLASS", "breakglass"),
    ("INFRA", "obs"),
    ("NETWORK-JUMP", "network-jump"),
    ("FUSION", "goat-processors"),
    ("SIMPLE-BOUNDARY", "simple-boundary"),
    ("TAP", "network-tap"),
    ("TAP", "goatrope"),
    ("FIRST-BITE", "first-bite"),
    ("VENDOR-GATEWAY", "vendor-gateway"),
    ("SCAPEGOAT", "scapegoat"),
    ("PEERING-EDGE", "federation-boundary"),
];

/// Each declarable group with the types that may declare it, in the order of
/// [`DECLARABLE_GROUPS`].
fn declarable_by() -> Vec<(&'static str, Vec<&'static str>)> {
    let mut out: Vec<(&str, Vec<&str>)> = Vec::new();
    for (g, t) in DECLARABLE_GROUPS {
        match out.iter_mut().find(|(o, _)| o == g) {
            Some((_, ts)) => ts.push(t),
            None => out.push((g, vec![t])),
        }
    }
    out
}

/// The declarable groups nothing on the mesh may reach (ADR 1131 §2:
/// "Reachable by Nothing"). Their machines are finished at a declared address
/// (`reach: declared`, GB-432), so no admin rule is needed, and any rule that
/// reaches the group is the fault (ADR 1280).
const UNREACHED_GROUPS: &[&str] = &["NETWORK-JUMP"];

/// Declarable groups that a setup key never carries: the membership
/// declaration places a peer in them (ADR 1219: `exact: [<P>-PEERING-EDGE]`,
/// never minted from an enrolment class). Phase 10 mints such a node's key with
/// no group, so it reaches nothing until it is placed, then waits until the
/// declaration has put it in exactly these groups, and refuses if it has not
/// (GB-456; ADR 1275 Decision 4).
const PLACED_GROUPS: &[&str] = &["PEERING-EDGE"];

/// Why a type's declared group cannot be minted at `site`: not a node-class
/// tier a type may declare, not in the site's taxonomy (so the ACL step never
/// made it), or declared reachable from PLATFORM-ADMIN (any port, or SSH) by no rule
/// of the site's rule intents (ADR 1114 §2: no platform admin could reach a
/// node in it). It reads the declaration, not the ACL the management API
/// holds now. None when it can.
fn declared_group_problem(
    repo: &Path,
    site: &str,
    class: &str,
    overlay: bool,
    suffix: &str,
) -> Option<String> {
    if !DECLARABLE_GROUPS
        .iter()
        .any(|(g, t)| *g == suffix && *t == class)
    {
        if !overlay {
            let may = declarable_by()
                .iter()
                .map(|(g, ts)| format!("{g} for {} only", ts.join(" and ")))
                .collect::<Vec<_>>()
                .join(", ");
            return Some(format!(
                "{suffix} is not a group a {class} type may declare (only {may})"
            ));
        }
        // A private overlay's type declares a group of its site's own taxonomy
        // (ADR 1275 2e), never one of goatcore's reserved tiers; the taxonomy
        // and PLATFORM-ADMIN checks below hold it as they hold goatcore's.
        if RESERVED_GROUPS.contains(&suffix) {
            return Some(format!("{suffix} is one of goatcore's reserved tiers ({}), which an overlay's type never declares (ADR 1275 2e)", RESERVED_GROUPS.join(", ")));
        }
        if PERSON_TIERS.contains(&suffix) {
            return Some(format!("{suffix} is a tier of people or a person's capability ({}), which a machine's type never declares (ADR 1275 2e)", PERSON_TIERS.join(", ")));
        }
        if suffix.starts_with("PROBATION-") || suffix == "QUARANTINED" {
            return Some(format!("{suffix} is a holding lane the lifecycle places a peer in (ADR 1089, ADR 1091), which no type declares (ADR 1275 2e)"));
        }
    }
    // Read as Ansible reads them (a repeated key keeps its last value, as a
    // goatlite's appended block does); a file that is not YAML is the problem.
    let read = |f: &str, key: &str| -> Result<Option<serde_yaml::Value>, String> {
        Ok(
            crate::ansible_yaml::read(repo, &format!("ops/ansible/{f}"))?
                .and_then(|d| d.get(key)?.get(site).cloned()),
        )
    };
    let taxonomy = match read("netbird_acl_taxonomy.yml", "netbird_acl_taxonomy") {
        Ok(t) => t,
        Err(e) => return Some(e),
    };
    let matrix = match read("netbird_acl_matrix.yml", "netbird_acl_matrix") {
        Ok(m) => m,
        Err(e) => return Some(e),
    };
    let in_taxonomy = taxonomy
        .and_then(|e| {
            e.get("groups").and_then(|g| g.as_sequence()).map(|g| {
                g.iter()
                    .any(|x| x.get("suffix").and_then(|v| v.as_str()) == Some(suffix))
            })
        })
        .unwrap_or(false);
    if !in_taxonomy {
        return Some(format!(
            "the taxonomy of {site} has no {suffix} group, so the declared ACL never made it"
        ));
    }
    let rules: Vec<serde_yaml::Value> = matrix
        .and_then(|e| e.get("rules").and_then(|r| r.as_sequence()).cloned())
        .unwrap_or_default();
    if UNREACHED_GROUPS.contains(&suffix) {
        let into: Vec<String> = rules
            .iter()
            .filter(|x| names_as_reachable(x, suffix))
            .map(|x| {
                x.get("name")
                    .and_then(|v| v.as_str())
                    .unwrap_or("(unnamed)")
                    .to_string()
            })
            .collect();
        if !into.is_empty() {
            return Some(format!("the rule intents of {site} let a peer reach {suffix} ({}), and nothing may reach it (ADR 1131 §2; a rule naming it as a destination, whatever its action, protocol or ports, or as a source of a rule that is bidirectional or leaves bidirectional out, counts)", into.join(", ")));
        }
        return None;
    }
    let reached = rules.iter().any(|x| reaches(x, REACHED_BY, suffix));
    if !reached {
        return Some(format!("no rule of the rule intents of {site} declares {REACHED_BY} reaching {suffix} (action: accept, protocol: all with no port list or tcp with port 22, bidirectional: false, {REACHED_BY} a source and {suffix} a destination; a drop rule, a rule whose ports leave out 22, a bidirectional one and a qualified name such as HOST:{suffix}, another scope's group, are not counted), so no platform admin could reach a node in it"));
    }
    if INFRA_REACHED_GROUPS.contains(&suffix)
        && !rules.iter().any(|x| infra_reaches_on_ssh(x, suffix))
    {
        return Some(format!("no rule of the rule intents of {site} lets INFRA reach {suffix} on tcp 22 (action: accept, protocol: all with no port list or tcp with port 22, INFRA a source and {suffix} a destination; a drop rule, a rule whose ports leave out 22 and a qualified name such as HOST:{suffix} are not counted), and the site's management hosts finish and tend a node in it over the mesh (ADR 1275 2d: the substrate rule infra → all gives that reach, and a site whose {suffix} rules narrow it is refused before a join is attempted)"));
    }
    None
}

/// The declarable groups the site's INFRA tier must reach on tcp 22 (ADR 1275
/// 2d): a goat-processors node (FUSION) keeps `reach: mesh`, finished and
/// tended over the mesh by the substrate rule `infra → all`, so a site whose
/// rule intents narrow that reach is refused at the run's first phase, before
/// a join is attempted, rather than found out in phases 11 to 14.
const INFRA_REACHED_GROUPS: &[&str] = &["FUSION"];

/// Whether one rule of a site's rule intents lets the site's own INFRA group
/// reach its own `to` group on tcp 22: `action: accept`, `protocol: all` with
/// no port list or `protocol: tcp` with "22" listed, INFRA a source and `to` a
/// destination. Either direction flag counts: a bidirectional rule gives INFRA
/// the reach as well. A drop rule, a rule whose ports leave out SSH and a
/// scope-qualified name do not count.
fn infra_reaches_on_ssh(rule: &serde_yaml::Value, to: &str) -> bool {
    let is = |k: &str, want: &str| rule.get(k).and_then(|v| v.as_str()) == Some(want);
    let ssh = rule
        .get("ports")
        .and_then(|v| v.as_sequence())
        .is_some_and(|v| v.iter().any(|x| x.as_str() == Some("22")));
    let any_port = is("protocol", "all") && rule.get("ports").is_none();
    let has = |k: &str, name: &str| {
        rule.get(k)
            .and_then(|v| v.as_sequence())
            .is_some_and(|v| v.iter().any(|x| x.as_str() == Some(name)))
    };
    is("action", "accept")
        && (any_port || (is("protocol", "tcp") && ssh))
        && has("sources", "INFRA")
        && has("destinations", to)
}

/// Why the groups a type declares cannot be minted for a `class` node at
/// `site`; empty when they can (or when it declares none). A class that takes
/// the founder peer's groups (core, phone) declares none: a declaration there
/// is refused rather than left unread.
fn declared_groups_problems(
    repo: &Path,
    site: &str,
    class: &str,
    overlay: bool,
    groups_from_founder: bool,
    declared: &[String],
) -> Vec<String> {
    if groups_from_founder && !declared.is_empty() {
        return vec![format!("a --class {class} node takes the groups of the founder's own peer, so its type declares none")];
    }
    declared
        .iter()
        .filter_map(|g| declared_group_problem(repo, site, class, overlay, g))
        .collect()
}

/// goatcore's reserved tiers (ADR 1275 2e): the groups only goatcore's own
/// types declare, each for one type ([`DECLARABLE_GROUPS`]). A private
/// overlay's type may declare any other group of its site's own taxonomy, only
/// where the site's rule intents let PLATFORM-ADMIN reach it on SSH one way.
const RESERVED_GROUPS: &[&str] = &[
    "INFRA",
    "BREAKGLASS",
    "NETWORK-JUMP",
    "FUSION",
    "SIMPLE-BOUNDARY",
    "TAP",
    "FIRST-BITE",
    "VENDOR-GATEWAY",
    "SCAPEGOAT",
    "PEERING-EDGE",
];

/// The taxonomy's tiers of people, and the capabilities and device attributes
/// that belong to a person (ADR 1275 2e): a machine's type never joins one. The
/// taxonomy carries no classification that marks them (its `family:` marks
/// gear classes only), so they are listed by name: PLATFORM-ADMIN (human
/// admins), MONITOR, DEVELOPER and OBSERVER (participant roles), CREW (people
/// with accounts), P2P (a person's graduated lateral reach) and HANDSET (a
/// person's phone). The holding lanes (PROBATION-*, QUARANTINED) are refused
/// beside them.
const PERSON_TIERS: &[&str] = &[
    "PLATFORM-ADMIN",
    "MONITOR",
    "DEVELOPER",
    "OBSERVER",
    "CREW",
    "P2P",
    "HANDSET",
];

/// The tier every declarable group must be reachable from: platform admins
/// reach a break-glass node on any port (ADR 1114 §2).
const REACHED_BY: &str = "PLATFORM-ADMIN";

/// Whether one rule of a site's rule intents declares the site's own `from`
/// group reaching its own `to` group as ADR 1114 §2 puts it for
/// PLATFORM-ADMIN and BREAKGLASS: on any port (`protocol: all`, no port
/// list) or, join-node's own minimum, at least on SSH (`protocol: tcp` with
/// the port string "22" listed, as the ACL play sends it to the API),
/// `action: accept`, one way only (`bidirectional: false`, stated:
/// the ACL play applies a rule that leaves it out as bidirectional, and a
/// bidirectional rule would let the break-glass node open connections to
/// admins' devices, which §2 does not grant), `from` a source and `to` a
/// destination. A drop rule, a mention as a source only, a rule whose ports
/// leave out SSH and a scope-qualified name (`HOST:<suffix>`, another scope's group) do not
/// count.
fn reaches(rule: &serde_yaml::Value, from: &str, to: &str) -> bool {
    let is = |k: &str, want: &str| rule.get(k).and_then(|v| v.as_str()) == Some(want);
    let ssh = || {
        rule.get("ports")
            .and_then(|v| v.as_sequence())
            .is_some_and(|v| v.iter().any(|x| x.as_str() == Some("22")))
    };
    let any_port = is("protocol", "all") && rule.get("ports").is_none();
    if !is("action", "accept") || !(any_port || (is("protocol", "tcp") && ssh())) {
        return false;
    }
    if rule.get("bidirectional").and_then(|v| v.as_bool()) != Some(false) {
        return false;
    }
    let has = |k: &str, name: &str| {
        rule.get(k)
            .and_then(|v| v.as_sequence())
            .is_some_and(|v| v.iter().any(|x| x.as_str() == Some(name)))
    };
    has("sources", from) && has("destinations", to)
}

/// Whether one rule of a site's rule intents names the site's own `group` as
/// something a peer may open a connection to: as a destination, whatever the
/// rule's action, protocol or ports (a declaration that names the group there
/// is not the one ADR 1131 describes), or as a source of a rule that is
/// bidirectional or leaves `bidirectional` out (the ACL play applies such a
/// rule both ways). A scope-qualified name (`HOST:<suffix>`) is another
/// scope's group and does not count.
fn names_as_reachable(rule: &serde_yaml::Value, group: &str) -> bool {
    let has = |k: &str| {
        rule.get(k)
            .and_then(|v| v.as_sequence())
            .is_some_and(|v| v.iter().any(|x| x.as_str() == Some(group)))
    };
    has("destinations")
        || (has("sources") && rule.get("bidirectional").and_then(|v| v.as_bool()) != Some(false))
}

/// The taxonomy prefix of a site's NetBird groups (`site_prefix` in
/// ops/ansible/netbird_acl_taxonomy.yml, read as Ansible reads it), as the ACL
/// plays name them; the site's name upper-cased when the taxonomy has no entry
/// for it. A taxonomy that is not YAML is an error, never the fallback.
fn taxonomy_prefix(repo: &Path, site: &str) -> Result<String, String> {
    let doc = crate::ansible_yaml::read(repo, "ops/ansible/netbird_acl_taxonomy.yml")?;
    Ok(doc
        .and_then(|d| {
            d.get("netbird_acl_taxonomy")?
                .get(site)?
                .get("site_prefix")?
                .as_str()
                .map(String::from)
        })
        .unwrap_or_else(|| site.to_uppercase()))
}

/// GB-440: a core joined to the founder's own site, which declares no standby;
/// GB-645 (`joiner`): a joining site's B core beside its A host, likewise.
fn standby_refusal(site: &str, site_group: &str, node: &str, joiner: bool) -> String {
    if joiner {
        return format!("GB-645: {node} is the second core of {site}, a joining site, beside its router_role A host: the site's streaming standby, which its group_vars (group_vars/{site_group}) do not declare: intra_site_pair: true, with the values the postgres-streaming-replication role's README lists, and spock_node_name, the name of the Spock node the A host runs. Without it {node} would come up as a second primary with its own NetBird database. Declare the pair, or give {node} router_role A at a site of its own. Nothing was changed.");
    }
    format!("GB-440: {site} is the founder's site, and its first core is standup's: a core joined to it is the site's streaming standby, which its group_vars (group_vars/{site_group}) do not declare: intra_site_pair: true, with the values the postgres-streaming-replication role's README lists. Without it {node} would come up as a second primary with its own NetBird database. Declare the pair, or join {node} as the first core of a new site, one that declares goatnet_founder: false. Nothing was changed.")
}

/// The account a node is reached as by the steps that reach it over SSH
/// directly (phases 1, 2, 3 and 14), as Ansible reaches it in the plays: its
/// `ansible_user` in host_vars, else on its line in the inventories the run
/// reads it from (a later file wins), else in its group's group_vars, else
/// under `[<group>:vars]`. None when none of them declares one.
pub(crate) fn node_declared_login(
    repo: &Path,
    target: &targets::TargetType,
    site: &str,
    node: &str,
) -> Option<String> {
    let var = |m: std::result::Result<serde_yaml::Mapping, String>| {
        m.ok().and_then(|m| {
            m.get("ansible_user")
                .and_then(|v| v.as_str())
                .map(str::trim)
                .filter(|v| !v.is_empty())
                .map(String::from)
        })
    };
    let group = target.group(site);
    let ansible = repo.join("ops/ansible");
    let inventories: Vec<std::path::PathBuf> =
        std::iter::once("inventory/mgmt-hosts.ini".to_string())
            .chain(target.inventory(site))
            .map(|i| ansible.join(i))
            .collect();
    var(crate::ansible_yaml::vars_by_file(repo, "host_vars", node)
        .map(|f| f.into_iter().flat_map(|(_, m)| m).collect()))
    .or_else(|| {
        inventories
            .iter()
            .rev()
            .find_map(|f| targets::ini_host_var(f, &group, node, "ansible_user"))
    })
    .or_else(|| var(crate::ansible_yaml::group_vars(repo, &group)))
    .or_else(|| {
        inventories
            .iter()
            .rev()
            .find_map(|f| targets::ini_group_var(f, &group, "ansible_user"))
    })
}

/// [`node_declared_login`], else the checkout's `deploy.ssh_user`.
pub(crate) fn node_login(
    repo: &Path,
    target: &targets::TargetType,
    site: &str,
    node: &str,
) -> Option<String> {
    node_declared_login(repo, target, site, node).or_else(|| crate::settings::ssh_user(repo))
}

fn plan(repo: &Path, o: &Options) -> Result<Vec<Phase>> {
    let targets = targets::load(repo)?;
    let target = targets.require(o.class)?;
    let converged = targets.converged(target)?;
    let r = repo.display().to_string();
    let site = o.site;
    let site_us = site.replace('-', "_");
    let upper = site_us.to_uppercase();
    // The site's core group carries the site-level facts (founder or joiner,
    // the founder it joins); the node's own group is its class's group, and the
    // gates and plays of phases 3-12 run against that one. A class whose node
    // sits in another group would otherwise match no host (`-e target=` ∩ `-l`
    // is empty) and the play would pass having done nothing.
    let site_group = format!("{site_us}_hosts");
    let group = target.group(site);
    // The config preflight judges a site from its core group; an obs node's
    // facts are checked through `--obs <group>` (the mgmt-stack rows do not
    // apply to an obs host), and a rescue node's site is its core group's.
    // A phone node's site is judged with its class's declarations under its
    // own (`--class phone`, gate row H5). The type's file says which.
    let phone = on_phone(o.class);
    let usb = o.via == "usb";
    let node = o.node;
    let aws = crate::settings::aws_profile(repo);
    let declared_user = node_login(repo, target, site, o.node);
    let user = declared_user
        .clone()
        .unwrap_or_else(|| "<deploy.ssh_user>".to_string());
    // The declared SSH user as one shell word; the placeholder a plan prints
    // when none is declared stays as it reads.
    let user_w = declared_user
        .as_deref()
        .map(sh_word)
        .unwrap_or_else(|| user.clone());
    let pre = format!("OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws {} -- ../scripts/ansible-preflight.sh", sh_word(&aws));
    // Every play from phase 5 on names the node by the type's group, which
    // the type's own inventory may be the one to declare.
    let typed = converged.inventory_arg(repo, site);
    let inv = inventories(o.via, &typed);
    // A machine nothing may reach over the mesh (ADR 1131) is reached after
    // enrolment at the address its site declares in the type's inventory.
    let reach_declared = target.reach == targets::Reach::Declared;
    let declared_at = if reach_declared {
        Some(declared_reach(repo, target, o))
    } else {
        None
    };
    let inv_after = if reach_declared {
        declared_inventories(o.via, &typed)
    } else {
        inv.clone()
    };
    // A type reached at its declared address is reached there from phase 1 too
    // when --address is left out.
    let declared_ok = match &declared_at {
        Some(Ok(a)) => Some(a.as_str()),
        _ => None,
    };
    let addr = o.address.or(declared_ok).unwrap_or(NO_ADDRESS);
    // `--via usb`: until the node has a mesh address (phases 1 to 11) ssh uses
    // the configuration the run wrote, and the plays the inventory line that
    // names it, loaded after the goatnet's inventories. From phase 12 the
    // node is reached at its mesh address, as every other node.
    let base = usb_base(repo, site, node);
    let node_ssh = if usb {
        format!(
            "ssh -F {} {user_w}@{node}",
            sh_quote(&format!("{base}.ssh"))
        )
    } else {
        format!("ssh {user_w}@{addr}")
    };
    // The clock check (phase 3) connects as the other steps before phase 12 do.
    let clock_to = if usb {
        format!(
            "-F {} {} {user_w}@{node}",
            sh_quote(&format!("{base}.ssh")),
            sh_word(node)
        )
    } else {
        format!("{} {user_w}@{addr}", sh_word(node))
    };
    let inv_before = if usb {
        format!("{inv} -i {}", sh_quote(&format!("{base}.ini")))
    } else {
        inv.to_string()
    };
    let pass_var = o
        .pass_var
        .map(String::from)
        .unwrap_or_else(|| format!("{upper}_NODE_PASS"));
    let gv = repo
        .join("ops/ansible/group_vars")
        .join(&site_group)
        .join("vars.yml");
    let joiner = declares_joiner(&gv);
    let founder_site = gv_first(&gv, "join_founder_site");
    let founder_group = if founder_site.is_empty() {
        String::new()
    } else {
        format!("{}_hosts", founder_site.replace('-', "_"))
    };
    // A joining site's SPIRE trust domain is its own (ADR 1164 D1), refused
    // before any phase when it would equal the founder's (GB-464).
    if joiner && !founder_group.is_empty() && target.converges_as() == "core" {
        refuse_shared_spire_trust_domain(repo, site, &site_group, &founder_site, &founder_group)?;
    }
    if joiner && !founder_group.is_empty() {
        refuse_off_the_goatnet(repo, site, &site_group, &founder_group)?;
    }
    let values = Values::new(target, site, &founder_site);
    let preflight_target = target.preflight(&values);
    let converge = target.converges_as();
    let p = |n: u32, kind: &'static str, label: &str, cmd: String| Phase {
        n,
        kind,
        label: label.to_string(),
        cmd,
        writes: Vec::new(),
    };

    // A joiner enrols into the goatnet it joins: the founder's control plane.
    let enrol_at = if joiner && !founder_site.is_empty() {
        founder_site.as_str()
    } else {
        site
    };
    // The enrolment apex the preflight checks: the goatnet's, declared in the
    // site's core group (a joiner's names the goatnet it joins).
    let enrol_dns = {
        let d = gv_first(&gv, "site_enrollment_dns");
        if d.is_empty() {
            format!("<site_enrollment_dns of {site_group}>")
        } else {
            d
        }
    };
    // Phase 10 mints the setup key where the NetBird database is: a joiner
    // site has none yet, so the key is minted on the founder's first host.
    let mint_group = if joiner && !founder_group.is_empty() {
        founder_group.clone()
    } else {
        site_group.clone()
    };
    let mesh_ips = format!(
        "{}/join-node-{site}-{node}-mesh-ips.json",
        crate::settings::state_dir_abs(repo)
    );
    // The node's mesh address, into the checkout: the one edit a person made
    // between phases 10 and 12. A node of another class sets its mesh
    // inventory line and the mesh_ip_a/b its own group's vars.yml declares
    // (phase 12 refuses a TBD_ left there); the core pair's addresses are the
    // core node's.
    let record = {
        let group_arg = if converge == "core" {
            String::new()
        } else {
            format!(" --group {group}")
        };
        let mut writes = vec![
            format!("ops/ansible/group_vars/{group}/vars.yml"),
            "ops/ansible/inventory/mgmt-hosts-mesh.ini".to_string(),
        ];
        if converge == "core" {
            writes.push(format!("ops/enrollment/manifests/{site}-certs.yaml"));
        }
        let what = if converge == "core" {
            "group_vars, mesh inventory".to_string()
        } else {
            format!(
                "mesh inventory, and mesh_ip_a/b where group_vars/{group}/vars.yml declares them"
            )
        };
        // From phase 12 the node is reached at its mesh address (phase 14 reads
        // it from the mesh inventory), and phase 12 holds its mesh row owed
        // whichever way this machine reaches it: a node with no line there
        // gains one.
        Phase { n: 10, kind: "T", label: format!("record the node's mesh address in the checkout ({what}) for phase 12; the router certificate is left as it is"), cmd: format!("python3 '{r}/ops/scripts/standup-mesh-record.py' {site} --ips {}{group_arg} --add-missing --no-mint", sh_quote(&mesh_ips)), writes }
    };
    // Phase 1 checks the node answers before anything is done on it, and goes
    // on (gate row H1: one run from phase 1 to 15). It stops only when the node
    // does not answer, with the step for a person (GB-314). It cannot prove a
    // login: before phase 2 seeds this machine's key, a password-only node
    // refuses every batch login (ops/scripts/join-node-reach.sh).
    let reach = if usb {
        p(1, "GATE", "the phone answers over USB (`adb get-state`: device) — attached, USB debugging allowed from this machine, unlocked; ANDROID_SERIAL picks one of several", format!("'{r}/ops/scripts/join-node-reach.sh' usb"))
    } else {
        p(1, "GATE", "the node answers over SSH at --address (its SSH server is reached; the login is proven by phase 2, which seeds the key) — on the site LAN, not a USB bridge address", format!("'{r}/ops/scripts/join-node-reach.sh' ssh {user_w}@{addr} {node} '{r}/ops/ansible/inventory/mgmt-hosts.ini'", node = o.node))
    };
    // Phase 2 gives the plays key auth and NOPASSWD sudo. For a phone it
    // prepares the VM, which creates the deploy user with both, and refuses
    // unless the integrity checks pass (gate row H4).
    let prepare = format!(
        "'{r}/ops/scripts/phone-node-provision.sh' --node {node} --user {user_w} --base {}",
        sh_quote(&base)
    );
    let key = if phone {
        vec![
            p(2, "T", "prepare the phone's Linux VM: Debian's kernel with the boot settings, Docker Engine, the deploy user with key auth and NOPASSWD sudo — a VM already prepared goes straight to the checks", format!("{prepare} --prepare")),
            p(2, "GATE", "the VM's integrity checks: Debian's kernel booted, namespaces, the same bytes on every read, a write read back, installed packages verified, no I/O error in the kernel log, WireGuard, a container run — nothing is built on a VM that fails one (GB-300)", format!("{prepare} --check")),
        ]
    } else {
        vec![p(2, "T", "seed the SSH key (key auth + NOPASSWD sudo; password from the env var, never the command line) — skipped when key auth and NOPASSWD sudo already work", format!("if ssh -o BatchMode=yes -o ConnectTimeout=10 {user_w}@{addr} sudo -n true; then echo {}; else '{r}/ops/scripts/with-secrets' '{r}/ops/scripts/seed-ssh-key.sh' {user_w}@{addr} {pass_var}; fi", sh_quote(&format!(">> {user}@{addr}: key auth and NOPASSWD sudo already work — seed skipped"))))]
    };
    // Phase 0 reads, before anything changes, what a run would otherwise
    // stop on partway: the secrets its Spock and front-door plays look up
    // (every peer's replicator password too), the core pair's declarations,
    // the router leaf's mesh addresses, room and dead replication state on
    // every existing Spock site, and this machine's free disk. Read-only
    // (SELECTs over the run's own transport); GB-501 to GB-507.
    // A node of any class joining a joiner site has its setup key minted on
    // the founder's first host in phase 10, so a run that reaches phase 10
    // pings that host here, over the same transport, and stops before phase 1
    // when it does not answer (GB-518).
    let founder_mints = joiner && !founder_group.is_empty() && o.to >= 10;
    let (ready_label, mint_arg) = if founder_mints {
        (format!(", and the first host of {mint_group}, where phase 10 mints the node's setup key, answers (GB-518)"), format!(" --mint-group {}", sh_word(&mint_group)))
    } else {
        (String::new(), String::new())
    };
    let ready = p(0, "GATE", &format!("the goatnet is ready to take this node: the secrets the run looks up (every peer's replicator password too), the core pair's declarations, the router leaf, room and no dead replication state on every existing Spock site, free disk here{ready_label} — read-only, nothing changes (GB-501 to GB-507)"), format!(
        "cd '{r}/ops/ansible' && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES python3 '{r}/ops/scripts/join-readiness.py' {} --node {} --converge {} --state-dir {}{mint_arg} --play {}",
        sh_word(site),
        sh_word(node),
        sh_word(converge),
        sh_quote(&crate::settings::state_dir_abs(repo)),
        sh_quote(&format!("../scripts/with-aws {} -- ../scripts/ansible-preflight.sh {inv} ", sh_word(&aws))),
    ));
    let mut ev = vec![ready];
    // A joining core reads every Spock peer its site replicates with in
    // phase 13 (the forward-origins check); a peer that does not answer is
    // left unread there and named as owed. Said here first, before anything
    // changes: a warning only (spock-peers-answer.yml never fails).
    if joiner && converge == "core" {
        ev.push(p(0, "GATE", "[joiner] the Spock peers this site replicates with answer over SSH (a warning only: each that does not is named; phase 13 goes on without reading it)", format!("cd '{r}/ops/ansible' && {pre} {inv} spock-peers-answer.yml -e target={site_group}")));
    }
    ev.push(reach);
    ev.extend(key);
    ev.extend([
        // Phases 3 and 7 run before enrolment: the mesh-address placeholder
        // phase 12 fills is a warning there (--before-enrolment), not a failure.
        p(3, "GATE", "repo work first: group, inventory, pins, exclusions — the config preflight passes (the mesh-address placeholder is allowed until phase 12)", format!("python3 '{r}/ops/scripts/standup-config-preflight.py' {preflight_target} --before-enrolment")),
        // Before phase 4 changes anything on the node: its clock, read-only
        // (ADR 1232). GB-297 refuses an unsynchronized node or one over budget.
        p(3, "GATE", "the node's clock, read-only, before anything on it changes: synchronized to an outside reference and within the offset budget (JOIN_NODE_CLOCK_BUDGET_MS, default 250 ms of the router's 500 ms limit)", format!("python3 '{r}/ops/scripts/join-node-clock-check.py' {clock_to}")),
    ]);
    // Gate rows I3 and C1: the node's disk encryption (#1823). A node that
    // declares LUKS entries is encrypted in phase 5, before the baseline
    // installs Docker, so Docker's data-root lands on the mounted encrypted LV.
    // A node of a family every model of which encrypts with LUKS, declaring no
    // entry and no exclusion, is refused at the run's first phase, before the
    // node changes (GB-481, below).
    let luks = node_luks(repo, &targets, target, site, node)?;
    // A joining site's core node (and a phone, which converges as one): its
    // secrets, before phase 4 changes the node. The values every site shares
    // are taken from the founder, the site's own are minted, and each shared
    // value is compared with the founder's; nothing is overwritten
    // (docs/design/join-node-site-secrets.md).
    if converge == "core" && joiner && !founder_site.is_empty() {
        let (label, cmd) = joiner_site_secrets_step(&r, site, &founder_site);
        ev.push(p(3, "T", &label, cmd));
    }
    // The node's key carries the groups the founder's own peer holds: the
    // site's INFRA group, the management hosts' tier. A core node takes them,
    // and so does a phone node, which runs the full core joiner set and
    // converges as core (docs/design/phone-node.md, "Its NetBird groups").
    // No other class may: a break-glass node reaches only INFRA and NETWORK on
    // 22, and INFRA on udp 5353 (ADR 1114), and a network-jump host is kept out of INFRA (ADR 1131).
    // An obs node joins INFRA only through its own type file's declaration
    // (ADR 1275), never with the founder peer's other groups. Until a class
    // declares its own groups, its enrolment is refused (GB-430), and so is
    // its run, at its first phase, before the node changes. A phone peer runs
    // no management service, so it is not given the founder peer's groups
    // either (docs/design/phone-peer-profile.md, "Its NetBird group").
    let groups_from_founder = matches!(o.class, "core" | "phone");
    // A type that declares its own groups (`mesh_groups:`) is enrolled with
    // exactly those, named under the taxonomy prefix of the account it enrols
    // into: break-glass's BREAKGLASS tier (ADR 1114), and obs's INFRA, which
    // only the obs type may declare (ADR 1275). A core or phone
    // type takes the founder peer's groups, so a declaration there is refused
    // rather than left unread.
    let (prefix, prefix_problem) = match taxonomy_prefix(repo, enrol_at) {
        Ok(p) => (p, None),
        Err(e) => (enrol_at.to_uppercase(), Some(e)),
    };
    let declared_groups: Vec<String> = target
        .mesh_groups
        .iter()
        .map(|g| format!("{prefix}-{g}"))
        .collect();
    let mut problems = declared_groups_problems(
        repo,
        enrol_at,
        o.class,
        target.overlay,
        groups_from_founder,
        &target.mesh_groups,
    );
    if let Some(e) =
        prefix_problem.filter(|e| !target.mesh_groups.is_empty() && !problems.contains(e))
    {
        problems.push(e);
    }
    let refused = !problems.is_empty() || (!groups_from_founder && declared_groups.is_empty());
    let refusal = if !problems.is_empty() {
        format!(
            "GB-431: --class {} declares the NetBird groups {}, and {}. Nothing was changed.",
            o.class,
            target.mesh_groups.join(", "),
            problems.join("; ")
        )
    } else {
        format!("GB-430: join-node enrols a --class {} node only once its class declares the NetBird groups its node joins (mesh_groups: in its type file); today only a core node and a phone node take the groups of the founder's own peer (the site's INFRA group), and that is not this class's to take. Nothing was changed.", o.class)
    };
    // A core or phone joiner replicates with the founder's management host over
    // the mesh, so the founder's applied ACL must let INFRA reach INFRA (ADR 1131:
    // a management host is INFRA; ADR 1114). A goatlite's first ACL has no such
    // rule, because it has one management host. Refused before the node enrols
    // (GB-442); a checkout that declares no matrix for the founder has nothing to judge.
    // A type whose declared groups are refused (GB-431) is refused for that
    // first: its reach is judged once its groups are usable.
    let reach = if joiner && groups_from_founder && problems.is_empty() {
        founder_infra_reach_missing(repo, &founder_site)
    } else {
        None
    };
    let enrol = if let Some(why) = &reach {
        p(
            10,
            "GATE",
            "enrol the node: refused, the founder's ACL does not let INFRA reach INFRA (GB-442)",
            format!("echo {} >&2; exit 1", sh_quote(why)),
        )
    } else if groups_from_founder && problems.is_empty() {
        p(10, "A", &format!("enrol the node: a single-use, one-hour setup key minted on the first host of {mint_group} (where the NetBird database is), with the groups that host's peer holds, handed to netbird up through a 0600 file on the node and removed; the key never reaches this machine"), format!("cd '{r}/ops/ansible' && {pre} {inv_before} mesh-enroll-host.yml -e target={group} -l {node} -e mesh_enroll_mint_group={} -e mesh_enroll_groups_from_peer=true -e mesh_ips_out={}", sh_word(&mint_group), sh_quote(&mesh_ips)))
    } else if !declared_groups.is_empty()
        && problems.is_empty()
        && target
            .mesh_groups
            .iter()
            .all(|g| PLACED_GROUPS.contains(&g.as_str()))
    {
        let names = serde_json::to_string(
            &serde_json::json!({ "mesh_enroll_placed_group_names": declared_groups }),
        )
        .unwrap_or_default();
        p(10, "A", &format!("enrol the node: a single-use, one-hour setup key minted on the first host of {mint_group} (where the NetBird database is), with no group, handed to netbird up through a 0600 file on the node and removed; the key never reaches this machine. Then wait until the membership declaration places it in {} and no other group (ADR 1219), or refuse (GB-456)", declared_groups.join(", ")), format!("cd '{r}/ops/ansible' && {pre} {inv_before} mesh-enroll-host.yml -e target={group} -l {node} -e mesh_enroll_mint_group={} -e {} -e mesh_ips_out={}", sh_word(&mint_group), sh_quote(&names), sh_quote(&mesh_ips)))
    } else if !declared_groups.is_empty() && problems.is_empty() {
        let names = serde_json::to_string(
            &serde_json::json!({ "mesh_enroll_group_names": declared_groups }),
        )
        .unwrap_or_default();
        p(10, "A", &format!("enrol the node: a single-use, one-hour setup key minted on the first host of {mint_group} (where the NetBird database is), with the groups its type declares ({}), handed to netbird up through a 0600 file on the node and removed; the key never reaches this machine", declared_groups.join(", ")), format!("cd '{r}/ops/ansible' && {pre} {inv_before} mesh-enroll-host.yml -e target={group} -l {node} -e mesh_enroll_mint_group={} -e {} -e mesh_ips_out={}", sh_word(&mint_group), sh_quote(&names), sh_quote(&mesh_ips)))
    } else {
        p(
            10,
            "GATE",
            &format!(
                "enrol the node: refused for --class {} ({})",
                o.class,
                &refusal[..6]
            ),
            format!("echo {} >&2; exit 1", sh_quote(&refusal)),
        )
    };
    // GB-481: at the run's first phase, so a run resumed after phase 3 is refused
    // too, before phase 5's baseline puts Docker on unencrypted storage. A run
    // that ends before phase 5 never reaches the encryption, and is not refused.
    let refused_luks = match &luks {
        NodeLuks::Missing(family) => Some(format!(
            "GB-481: {node} is {family}, every model of which encrypts its disk with LUKS, and {node} declares no LUKS entry: none of luks_installer_partitions, luks_encrypted_lvs or luks_volumes_mgmt_host resolves for it, and its site declares no exclusion (luks_volumes_mgmt_host: []). Declare its entries in host_vars/{node}.yml: the installer's partition under luks_installer_partitions and the docker-data LV under luks_encrypted_lvs, each entry's fields as ops/ansible/roles/luks-unlock/defaults/main.yml documents them; or declare the exclusion. Nothing on the node was changed"
        )),
        NodeLuks::NotAList { key, at, value } => Some(format!(
            "GB-481: {at} sets {key} to '{value}' for {node}, which is not a list and not a template, so the plan cannot tell whether {node} declares a LUKS entry. Declare {key} as a YAML list in host_vars/{node}.yml (each entry's fields as ops/ansible/roles/luks-unlock/defaults/main.yml documents them), or as a template the play resolves. Nothing on the node was changed"
        )),
        _ => None,
    };
    if let Some(why) = refused_luks {
        if o.from <= 5 && o.to >= 5 {
            let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
            ev.insert(at, p(o.from.max(1), "GATE", "the node's disk encryption is declared: a node of a family that encrypts with LUKS declares its entries, or its site the exclusion — refused before the node changes (GB-481)", format!("echo {} >&2; exit 1", sh_quote(&why))));
        }
    }
    // GB-460: a class with its own group resolves the site facts its enrolment
    // reads; GB-624: a core machine's site declares its NetBird client.
    if !refused {
        if let Some(why) = class_site_facts(repo, target, o)? {
            let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
            let label = if o.class == "core" {
                "--class core: the site declares the NetBird client its machines install (netbird_version): refused before the node changes (GB-624)".to_string()
            } else {
                format!("--class {} resolves the site facts its enrolment reads (netbird_version; its site, for the goatnet's root): refused before the node changes (GB-460)", o.class)
            };
            ev.insert(
                at,
                p(
                    o.from.max(1),
                    "GATE",
                    &label,
                    format!("echo {} >&2; exit 1", sh_quote(&why)),
                ),
            );
        }
    }
    // GB-589: a machine whose phase 13 runs the agent-only SPIRE node resolves its trust domain.
    if let Some(why) = spire_trust_domain_facts(repo, target, o)? {
        let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
        ev.insert(at, p(o.from.max(1), "GATE", &format!("--class {} resolves the SPIRE trust domain its phase 13 mints the join token for (spire_trust_domain, or site_id and site_dns_zone): refused before the node changes (GB-589)", o.class), format!("echo {} >&2; exit 1", sh_quote(&why))));
    }
    if let Some(Err(why)) = &declared_at {
        // At the run's first phase (after GB-430's, which is put before it), so a resume (--from 11) is refused before the node changes too.
        if o.from <= 14 && o.to >= 11 {
            let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
            ev.insert(at, p(o.from.max(1), "GATE", &format!("--class {} is reached after enrolment at the address its site declares, and that address is not usable: refused before the node changes (GB-432)", o.class), format!("echo {} >&2; exit 1", sh_quote(why))));
        }
    }
    // GB-606: before enrolment a `--via mesh` run reaches the node at its LAN
    // address only while the mesh inventory gives it no placeholder line.
    if o.via == "mesh" && o.from <= 10 && o.to >= 5 {
        if let Some(why) = mesh_placeholder(repo, node) {
            let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
            ev.insert(at, p(o.from.max(1), "GATE", "the mesh inventory gives the node no placeholder line that would shadow its LAN address before enrolment: refused before the node changes (GB-606)", format!("echo {} >&2; exit 1", sh_quote(&why))));
        }
    }
    if let Some(why) = &reach {
        if o.from <= 10 && o.to >= 10 {
            let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
            ev.insert(at, p(o.from.max(1), "GATE", "the founder's ACL lets INFRA reach INFRA, which this joiner's replication needs: refused before the node changes (GB-442)", format!("echo {} >&2; exit 1", sh_quote(why))));
        }
    }
    // A joiner of a LAN founder resolves the founder's enrolment name from the
    // founder's zone: phase 9's preflight and phase 10's enrolment reach it
    // before the machine uses that zone's name server.
    let names_founder = (joiner && !founder_group.is_empty()).then(|| founder_enrol_address(repo, &founder_site, &founder_group, &enrol_dns)).flatten().map(|addr| {
        let marker = format!("# join-node: the enrolment name of {founder_site}");
        let line = format!("{addr} {enrol_dns}  {marker}");
        p(9, "T", &format!("the node resolves {enrol_dns}, {founder_site}'s enrolment name, at {addr} (its zone, ops/dns/{founder_site}/): written into the node's /etc/hosts, replacing an earlier line of join-node's"), format!(
            "{node_ssh} {}",
            sh_quote(&format!(
                "set -e; t=$(mktemp); grep -vF {m} /etc/hosts > \"$t\" || true; printf '%s\\n' {l} >> \"$t\"; sudo cp \"$t\" /etc/hosts; rm -f \"$t\"; getent hosts {d} | grep -qw {a}",
                m = sh_quote(&marker), l = sh_quote(&line), d = sh_quote(&enrol_dns), a = sh_quote(&addr)
            ))
        ))
    });
    if refused && o.from <= 10 && o.to >= 10 {
        // At the run's first phase, so a resume (--from 4) is refused before the node changes too.
        let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
        ev.insert(at, p(o.from.max(1), "GATE", &format!("--class {}: its enrolment's NetBird groups are not declared, or not usable at this site: refused before the node changes ({})", o.class, &refusal[..6]), format!("echo {} >&2; exit 1", sh_quote(&refusal))));
    }
    ev.extend([
        p(4, "T", "quiet apt on the node (the baseline stalls on the dpkg lock otherwise; unmasked in phase 14)", format!("{node_ssh} 'sudo systemctl mask --now apt-daily.timer apt-daily-upgrade.timer'")),
        p(5, "A", "host baseline, narrowed to the node — run detached if the session may drop: it apt-upgrades and reboot-waves", format!("cd '{r}/ops/ansible' && {pre} {inv_before} mgmt-host-baseline.yml -e target={group} -e site_id={site} -l {node}")),
        p(6, "A", "WireGuard kernel modules, first pass — its wt0 check fails before enrolment (wt0 absent); expected, phase 11 re-runs it. Any other failure stops the run", format!("cd '{r}/ops/ansible' && log=$(mktemp) && if {pre} {inv_before} wireguard-kmod.yml -e target={group} -l {node} 2>&1 | tee \"$log\"; then rm -f \"$log\"; elif {WT0_ABSENT_ONLY} \"$log\" && grep -q 'wt0.*does not exist' \"$log\"; then rm -f \"$log\"; echo '>> wireguard-kmod: the wt0 check failed before enrolment (wt0 absent) — expected; phase 11 re-runs it for changed=0'; else echo \"!! wireguard-kmod failed on something other than the pre-enrolment wt0 check — output kept in $log\"; exit 1; fi")),
        p(7, "GATE", "the CA this site trusts is its own, not the shared dev root (silence puts a production node on the dev CA)", format!("python3 '{r}/ops/scripts/standup-config-preflight.py' {preflight_target} --before-enrolment && ! grep -rqE 'ca_id:[[:space:]]*\"?[a-z]+-goat-ca-' '{r}/ops/ansible/group_vars/{group}/' || {{ echo 'group_vars/{group} names the unnamed default CA (<mode>-goat-ca-<date>); a site node trusts its goatnet CA'; exit 1; }}")),
        p(8, "GATE", "the site declares where its nodes enrol (mesh_enrollment_url): phase 10 mints the setup key and enrols the node, and refuses before any key exists without it", format!("grep -rqsE '^mesh_enrollment_url:[[:space:]]*\\\"?https://' '{r}/ops/ansible/group_vars/{group}/' '{r}/ops/ansible/group_vars/{site_group}/' || {{ echo {}; exit 1; }}", sh_quote(&format!("set mesh_enrollment_url in group_vars/{site_group}/vars.yml: https://<the enrolment name of {enrol_at}>:443 (it resolves to the relays) or :8443 (it resolves to the host itself)")))),
        p(9, "GATE", "enrollment preflight on the node (clock skew, a stale wt0, an unreachable apex — each turns enrolment into a hang); no setup key is sent: phase 10 mints it where it is used", format!("{{ printf 'export NETBIRD_MANAGEMENT_URL=%q\\n' {}; {ca}cat '{r}/ops/preflight-enrollment.sh'; }} | {node_ssh} 'bash -s -- --key-at-enrolment'", sh_quote(&format!("https://{enrol_dns}")), ca = preflight_ca(repo, &gv, if founder_site.is_empty() { site } else { &founder_site }))),
        enrol,
        p(10, "GATE", "the node is on the kernel ACL plane, not only \"Connected\": netbird's interface is the kernel's, and `table ip netbird` is loaded", format!("{node_ssh} 'sudo netbird status | grep -q \"Interface type: Kernel\" && sudo nft list tables | grep -qx \"table ip netbird\"'")),
        record,
        p(11, "A", "WireGuard kernel modules again — changed=0 proves the kmod took, now that wt0 exists", format!("cd '{r}/ops/ansible' && {pre} {inv_before} wireguard-kmod.yml -e target={group} -l {node}")),
    ]);
    if let Some(ph) = names_founder {
        let at = ev
            .iter()
            .position(|e| e.cmd.contains("preflight-enrollment.sh"))
            .expect("phase 9 runs the preflight");
        ev.insert(at, ph);
    }
    let luks_row = match &luks {
        NodeLuks::Entries => p(5, "A", "the node's disk encryption, narrowed to the node, before the baseline installs Docker: the installer partition's unlock bound, the docker-data LV carved and mounted (mgmt-host-luks.yml)", format!("cd '{r}/ops/ansible' && {pre} {inv_before} mgmt-host-luks.yml -e target={group} -e site_id={site} -l {node}")),
        NodeLuks::Excluded(at) => p(5, "SKIP", "the node's disk encryption", format!("echo {}", sh_quote(&format!(">> {node} declares no LUKS entry: luks_volumes_mgmt_host: [] in {at} is the declared exclusion")))),
        NodeLuks::None | NodeLuks::Missing(_) | NodeLuks::NotAList { .. } => p(5, "SKIP", "the node's disk encryption", format!("echo {}", sh_quote(&format!(">> {node} declares no LUKS entry (luks_installer_partitions, luks_encrypted_lvs, luks_volumes_mgmt_host)")))),
    };
    let at = ev
        .iter()
        .position(|e| e.cmd.contains(" mgmt-host-baseline.yml "))
        .expect("phase 5 runs the baseline");
    // Before the LUKS role installs its packages, apt reaches the site cache:
    // the baseline's own site-cache-client role, as a play of its own, so a
    // site that reaches apt only through its cache does not fail there. A node
    // with no LUKS step leaves this to the baseline, as before.
    if matches!(luks, NodeLuks::Entries) {
        // LUKS runs again right after the baseline: the baseline reboots a node
        // whose upgrade asks for it, which locks a volume that does not unlock
        // at boot (passphrase or FIDO2, `noauto` in crypttab), and only the LUKS
        // play reopens and mounts it. On a volume still open it changes nothing.
        let again = p(5, "A", "the node's disk encryption again, after the baseline: reopens and mounts what the baseline's reboot locked (mgmt-host-luks.yml)", luks_row.cmd.clone());
        ev.insert(at + 1, again);
        ev.insert(at, p(5, "A", "apt points at the site cache before any package is installed (site-cache-client.yml: the baseline's own role; nothing changes where the site declares no cache)", format!("cd '{r}/ops/ansible' && {pre} {inv_before} site-cache-client.yml -e target={group} -l {node}")));
        ev.insert(at + 1, luks_row);
    } else {
        ev.insert(at, luks_row);
    }
    // --bundle: the bundle's package mirror is the node's first apt source from
    // before phase 5's first package (the site cache, LUKS, the baseline) until
    // the plan's last step removes it (docs/design/site-bundle.md section 5).
    if let Some(b) = o.bundle {
        let first = ev.iter().position(|e| e.n == 5).expect("phase 5");
        ev.insert(first, p(5, "A", "the site bundle's package mirror, the node's first apt source for the run (standup-bundle-sources.yml; an offline run reads only it)", format!("cd '{r}/ops/ansible' && {pre} {inv_before} standup-bundle-sources.yml -e target={group} -e standup_bundle={} -l {node}", sh_word(&b.display().to_string()))));
    }
    if reach_declared {
        ev.last_mut().expect("phase 11").cmd = format!("cd '{r}/ops/ansible' && {pre} {inv_after} wireguard-kmod.yml -e target={group} -l {node}");
        let typed_file = target.inventory(site).unwrap_or_default();
        let missing = sh_quote(&format!("GB-432: {typed_file} declares no address for {node} under [{group}], or declares the one the mesh inventory records for it"));
        // Over the mesh, the declared address is held apart from the one phase 10
        // recorded; through an env door, the mesh inventory is not this run's.
        let mesh_cmp = if o.via == "door" {
            " && [ -n \"$d\" ]".to_string()
        } else {
            format!(" && m=$(python3 ../scripts/inventory-hosts.py {group} --inventory inventory/mgmt-hosts-mesh.ini --ssh-target --user {user_w} --host {node}) && [ -n \"$d\" ] && [ \"$d\" != \"$m\" ]")
        };
        ev.push(p(12, "GATE", "preflight passes with no TBD_, and the node is still declared at its LAN or out-of-band address in the type's inventory, not at the mesh address phase 10 recorded (nothing may reach it over the mesh, ADR 1131)", format!("python3 '{r}/ops/scripts/standup-config-preflight.py' {preflight_target} && ! grep -rnE {TBD_VALUE} '{r}/ops/ansible/group_vars/{group}/' >&2 && cd '{r}/ops/ansible' && {{ d=$(python3 ../scripts/inventory-hosts.py {group} --inventory {typed_file} --ssh-target --user {user_w} --host {node}){mesh_cmp} || {{ echo {missing} >&2; exit 1; }}; }}")));
    } else {
        ev.push(p(12, "GATE", "mesh_ip + the mesh inventory filled in one change (mesh IPs are not stable across re-enrolment) — preflight passes with no TBD_", format!("python3 '{r}/ops/scripts/standup-config-preflight.py' {preflight_target} && ! grep -rnE {TBD_VALUE} '{r}/ops/ansible/group_vars/{group}/' >&2 && ! grep -n 'TBD_' '{r}/ops/ansible/inventory/mgmt-hosts-mesh.ini' | grep -qw {node}")));
    }
    // What the type converges as: its file's phases, in order.
    let cx = Converge {
        repo,
        r: &r,
        o,
        gv: &gv,
        site_group: &site_group,
        group: &group,
        upper: &upper,
        founder_site: &founder_site,
        founder_group: &founder_group,
        pre: &pre,
        inv: &inv_after,
    };
    let v13 = Values::new(converged, site, &founder_site).sourced(repo, converged);
    // The kids a Billie node's sensors name (a type that declares sensors): a
    // kid's entry runs only where one names it.
    let sensors = if converged
        .declares
        .iter()
        .any(|d| d == crate::sensors::DECLARES)
    {
        crate::sensors::declared(repo, node)?.0
    } else {
        Vec::new()
    };
    let mut unpinned_kids: Vec<String> = Vec::new();
    // A joining site's second core, its streaming standby, runs the type's
    // standby entries alone: the joiner entries build the site's primary.
    let standby =
        joiner && converge == "core" && standby_primary(repo, &site_group, node).is_some();
    for e in converged.phases.iter().filter(|e| {
        if standby {
            e.applies_to_standby()
        } else {
            e.applies(joiner)
        }
    }) {
        if let Some(k) = &e.sensor_kid {
            if !sensors.iter().any(|s| &s.kid == k) {
                let why = format!("no sensor of {node} names the kid {k} (billie_sensors in its host_vars): it is not installed, and no relay of it runs");
                ev.push(p(
                    13,
                    "SKIP",
                    &e.tagged(&converged.name, &v13),
                    format!("echo {}", sh_quote(&format!(">> {why}"))),
                ));
                continue;
            }
            if let (Some(c), crate::release_deploy::Pinned::No(why)) = (
                &e.component,
                crate::release_deploy::pinned(
                    repo,
                    e.component.as_deref().unwrap_or_default(),
                    o.env,
                    &group,
                )?,
            ) {
                unpinned_kids.push(format!("{k} (the release component {c}: {why})"));
                continue;
            }
        }
        if let Some(name) = &e.builtin {
            cx.builtin(name, &mut ev)?;
        } else if let Some(reason) = &e.skip {
            let label = e.tagged(&converged.name, &v13);
            let skip = |why: String| {
                p(
                    13,
                    "SKIP",
                    &label,
                    format!("echo {}", sh_quote(&format!(">> {why}"))),
                )
            };
            let Some(c) = &e.component else {
                ev.push(skip(v13.render(reason)));
                continue;
            };
            match crate::release_deploy::pinned(repo, c, o.env, &group)? {
                crate::release_deploy::Pinned::No(why) => {
                    ev.push(skip(format!("{}: {why}", v13.render(reason))))
                }
                crate::release_deploy::Pinned::Yes {
                    pin,
                    play,
                    target_flag,
                } => {
                    let gb = format!("\"${{GOATBUILDER_BIN:-goatbuilder}}\" -C {}", sh_quote(&r));
                    let fetch = format!("{gb} release-file vars {c} --pin {}", sh_quote(&pin));
                    // Before phase 4 changes the node, every check deploy makes
                    // before a host, by deploy itself: a dry run runs the fresh
                    // source, ladder, digest (GB-382), signed intent (GB-383),
                    // release (GB-381) and secrets checks, opens no door, and
                    // exits 1 on any refusal. What deploy would refuse leaves the
                    // node as it was; there is no install path with fewer checks.
                    let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
                    ev.insert(at, p(3, "GATE", &format!("{c}'s release {pin} passes every check deploy makes before a host (fresh source, ladder, digest, signed intent, release, secrets), before anything on the node changes"), format!("{gb} deploy --env {} --component {c} --group {group} --dry-run", o.env)));
                    let play = play
                        .file_name()
                        .unwrap_or_default()
                        .to_string_lossy()
                        .to_string();
                    ev.push(p(13, "A", &format!("{label}: {c} {pin}, the verified file of the node's architecture"), format!("vars=$({fetch}) && cd '{r}/ops/ansible' && {pre} {inv_after} {play} {target_flag}{group} -e @\"$vars\" -l {node}")));
                }
            }
        } else {
            // A play phase 5 of this run already ran on this node, with the
            // same values (the obs baseline leg repeats the site cache client,
            // the disk encryption and the baseline), is not run again: nothing
            // between phase 5 and here reboots the node or changes its values.
            // A run that starts after phase 5 runs every play, as before.
            let label = e.tagged(&converged.name, &v13);
            let in_phase5 = |pl: &targets::Play| {
                o.from <= 5 && !pl.is_from_source() && {
                    let tail = format!(" {} {} -l {node}", pl.play, v13.render(&pl.args));
                    ev.iter()
                        .any(|x| x.n == 5 && x.kind == "A" && x.cmd.ends_with(&tail))
                }
            };
            let (done, rest): (Vec<&targets::Play>, Vec<&targets::Play>) =
                e.plays.iter().partition(|pl| in_phase5(pl));
            let mut seen: Vec<&str> = Vec::new();
            for pl in &done {
                if !seen.contains(&pl.play.as_str()) {
                    seen.push(&pl.play);
                }
            }
            if done.is_empty() {
                ev.push(p(
                    13,
                    "A",
                    &label,
                    v13.command(&e.plays, &r, &pre, &inv_after, &format!(" -l {node}")),
                ));
            } else if rest.is_empty() {
                ev.push(p(
                    13,
                    "SKIP",
                    &label,
                    format!(
                        "echo {}",
                        sh_quote(&format!(
                            ">> phase 5 of this run already ran {} on {node}",
                            seen.join(", ")
                        ))
                    ),
                ));
            } else {
                let rest: Vec<targets::Play> = rest.into_iter().cloned().collect();
                ev.push(p(
                    13,
                    "A",
                    &format!(
                        "{label} — without {}, which phase 5 of this run already ran on the node",
                        seen.join(", ")
                    ),
                    v13.command(&rest, &r, &pre, &inv_after, &format!(" -l {node}")),
                ));
            }
        }
    }
    defer_front_door_console_dns(&mut ev, node);
    // A declared sensor whose kid has no pin is refused, never skipped: the node
    // would run none of the relays its declaration asks for.
    if !unpinned_kids.is_empty() && o.from <= 13 && o.to >= 13 {
        let why = format!("GB-471: {node} declares sensors whose kid has no release pin for {group}: {}. A declared sensor's kid is installed from a pinned, signed release, and none is here. Nothing was changed.", unpinned_kids.join("; "));
        let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
        ev.insert(at, p(o.from.max(1), "GATE", "a declared sensor's kid has no release pin: refused before the node changes (GB-471)", format!("echo {} >&2; exit 1", sh_quote(&why))));
        ev.push(p(
            13,
            "GATE",
            "a declared sensor's kid has no release pin (GB-471)",
            format!("echo {} >&2; exit 1", sh_quote(&why)),
        ));
    }
    // A core at the founder's site with no standby declared is refused at the
    // run's first phase too, so a run (or a resume) stops before the node changes.
    if o.from <= 13
        && o.to >= 13
        && ev
            .iter()
            .any(|ph| ph.n == 13 && (ph.cmd.contains("GB-440: ") || ph.cmd.contains("GB-645: ")))
    {
        let at = ev.iter().position(|ph| ph.n >= 1).unwrap_or(ev.len());
        ev.insert(at, p(o.from.max(1), "GATE", &format!("a core joined to {site} is its streaming standby, which the site does not declare: refused before the node changes ({})", if joiner { "GB-645" } else { "GB-440" }), format!("echo {} >&2; exit 1", sh_quote(&standby_refusal(site, &site_group, node, joiner)))));
    }
    // The services its type lists, through deploy itself, on this machine alone.
    for c in &target.services {
        let label = format!("[{}] service {c}", target.name);
        match crate::services::on(repo, &target.name, c, o.env, &group)? {
            crate::services::Service::Absent => ev.push(p(
                13,
                "SKIP",
                &label,
                format!(
                    "echo {}",
                    sh_quote(&format!(
                        ">> ops/pins/fleet-pins.yaml declares {c} absent on {group}"
                    ))
                ),
            )),
            crate::services::Service::Pinned(pin) => {
                let (cmd, unacked) = crate::services::deploy_command(
                    repo,
                    &r,
                    "join-node",
                    c,
                    &crate::services::Onto {
                        goatnet: o.env,
                        group: &group,
                        node: Some(node),
                    },
                    o.ack,
                );
                let note = if unacked.is_some() {
                    " (its rollout needs --ack: a run refuses before phase 1 without it)"
                } else {
                    ""
                };
                ev.push(p(
                    13,
                    "A",
                    &format!(
                        "{label}: {pin}, deployed to the node and read back from its ledger{note}"
                    ),
                    cmd,
                ));
            }
        }
    }
    // Unmasking alone leaves the timers stopped until the next boot, so the node
    // took no automatic updates until then: they are enabled and started too.
    let unmask = "'sudo systemctl unmask apt-daily.timer apt-daily-upgrade.timer && sudo systemctl enable --now apt-daily.timer apt-daily-upgrade.timer'";
    if let Some(Ok(at)) = &declared_at {
        // Nothing may reach the node over the mesh (ADR 1131): it is finished
        // at the address its site declares, the one --address names too.
        ev.push(p(14, "T", "unmask and start the apt timers now that the node is finished (at its declared LAN or out-of-band address, never over the mesh)", format!("ssh {user_w}@{} {unmask}", sh_word(at))));
    } else if o.via == "door" {
        // Through the env door, this machine is not on the goatnet's mesh, so
        // the node's mesh address is not one it can reach directly.
        ev.push(p(
            14,
            "T",
            "unmask and start the apt timers now that the node is finished",
            format!("ssh {user_w}@{addr} {unmask}"),
        ));
    } else {
        // From phase 12 the node is reached at its mesh address, as the plays
        // of phase 13 reach it: the one phase 10 recorded in the mesh
        // inventory. The LAN address (--address) is for phases 1 to 11.
        let missing = sh_quote(&format!("inventory/mgmt-hosts-mesh.ini gives {node} no mesh address under [{group}]; phase 10 records it"));
        ev.push(p(14, "T", "unmask and start the apt timers now that the node is finished (over the mesh: the node's address is the one phase 10 recorded)", format!("cd '{r}/ops/ansible' && t=$(python3 ../scripts/inventory-hosts.py {group} --inventory inventory/mgmt-hosts-mesh.ini --ssh-target --user {user_w} --host {node}) && [ -n \"$t\" ] || {{ echo {missing}; exit 1; }}; ssh \"$t\" {unmask}")));
    }
    // Phase 15's goat rows run on the site's first management machine when the
    // site declares assay_probe_enabled: the probe identity and the goat CLI go
    // there first, as standup's phase 12 installs them for a site it stands up.
    ev.push(p(14, "T", "the acceptance probe identity on the site's first management machine, where phase 15's goat rows run (only where the site declares assay_probe_enabled)", crate::standup::assay_probe_identity_cmd(&r, site, &site_group)));
    // Standup's acceptance line: the site's end-state model first, so a row
    // whose services the site declares absent reads N/A, not FAIL (ADR 1206).
    ev.push(p(15, "GATE", "done means proven: every applicable acceptance row PASS, never UNKNOWN (a joiner adds the replicating-both-ways evidence)", crate::assay::phase13(repo, site, &crate::settings::state_dir_abs(repo)).phase_line()));
    // --bundle: the site bundle's images loaded on the node first in phase 13,
    // through the stand-up's pre-pull play, so its plays pull only what the
    // bundle lacked (docs/design/site-bundle.md, build order step 5).
    if let Some(b) = o.bundle {
        let at = ev.iter().position(|x| x.n == 13).unwrap_or(ev.len());
        ev.insert(at, p(13, "A", "the site bundle's images loaded on the node, then every pinned image it lacks pulled", format!("cd '{r}/ops/ansible' && {pre} {inv_after} standup-image-pull.yml -e target={group} -e standup_bundle={} -l {node}", sh_word(&b.display().to_string()))));
    }
    if o.bundle.is_some() {
        let gate = ev.iter().rposition(|e| e.n == 15).unwrap_or(ev.len());
        ev.insert(gate, p(14, "A", "the site bundle's package source removed from the node (its own apt sources, as before the run)", format!("cd '{r}/ops/ansible' && {pre} {inv_after} standup-bundle-sources.yml -e target={group} -e standup_bundle_state=absent -l {node}")));
    }
    Ok(ev)
}

/// The plan of a joining site's first core machine, printed as `join-node
/// --dry-run` prints its phases (`=== Phase <n> [<kind>] <label> ===`, then the
/// command): what the input scan behind `doctor --site` reads at a joining
/// site, whose machines are join-node's (standup refuses it, GB-611). `node` is
/// the first host of the site's core group in the inventory, and the
/// environment the one goatbuilder.yaml declares the site in. A refusal
/// join-node would make for that machine is returned as the error.
pub(crate) fn first_core_plan_text(repo: &Path, site: &str, node: &str) -> Result<String> {
    let cfg = config::load(&repo.join("ops/goatbuilder/goatbuilder.yaml"))?;
    let Some(env) = cfg
        .environments
        .iter()
        .find(|e| e.sites.iter().any(|s| s.name == site))
    else {
        return Err(goat_errors::coded("GB-247", format!("site '{site}' is not declared for any environment in ops/goatbuilder/goatbuilder.yaml, so join-node has no plan for it")).into());
    };
    let o = Options {
        ack: "",
        env: &env.name,
        site,
        node,
        class: "core",
        address: None,
        pass_var: None,
        via: "mesh",
        from: 0,
        to: 99,
        dry_run: true,
        parallel: false,
        graph: crate::standup::GraphView::Main,
        bundle: None,
    };
    Ok(plan(repo, &o)?
        .into_iter()
        .map(|p| {
            format!(
                "=== Phase {} [{}] {} ===\n    {}\n",
                p.n, p.kind, p.label, p.cmd
            )
        })
        .collect())
}

/// Every command the plan runs, in order: the door when `--via door`, then
/// each phase that is not a manual step (whose text is for a person). What
/// `goatbuilder inputs join-node` must give a source for.
#[cfg(test)]
pub(crate) fn plan_commands(repo: &Path, o: &Options) -> Result<Vec<String>> {
    let mut v: Vec<String> = Vec::new();
    if o.via == "door" {
        v.push(door_open_cmd(repo, o.env));
    }
    if o.via == "usb" {
        v.push(usb_setup_cmd(repo, o));
    }
    v.extend(
        plan(repo, o)?
            .into_iter()
            .filter(|p| p.kind != "MANUAL")
            .map(|p| p.cmd),
    );
    Ok(v)
}

/// The transport's inventories (`inventories`), for `goatbuilder inputs`: the
/// goatnet's base and the override; a type's own is its declaration's.
pub(crate) fn inventories_of(via: &str) -> String {
    inventories(via, "")
}

/// The environment, site and class are declared, the class is a type this
/// checkout has, it accepts the machine's family, where that is declared, and
/// the machine declares what its type requires (a tap's mode).
fn declared(repo: &Path, o: &Options) -> Result<()> {
    let cfg = config::load(&repo.join("ops/goatbuilder/goatbuilder.yaml"))?;
    let Some(env) = cfg.environments.iter().find(|e| e.name == o.env) else {
        return Err(goat_errors::coded(
            "GB-241",
            format!(
                "unknown environment \"{}\"; declared: {:?}",
                o.env,
                cfg.environments
                    .iter()
                    .map(|e| e.name.as_str())
                    .collect::<Vec<_>>()
            ),
        )
        .into());
    };
    if !env.sites.is_empty() {
        let Some(site) = env.sites.iter().find(|s| s.name == o.site) else {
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
        };
        if !site.classes.is_empty() && !site.classes.contains_key(o.class) {
            return Err(goat_errors::coded(
                "GB-247",
                format!(
                    "class '{}' is not declared at site '{}' (declared: {})",
                    o.class,
                    o.site,
                    site.classes.keys().cloned().collect::<Vec<_>>().join(", ")
                ),
            )
            .into());
        }
    }
    let targets = targets::load(repo)?;
    let t = targets.require(o.class)?;
    targets.check_family(repo, t, o.site, o.node)?;
    // A network tap states its mode (listen or inline); there is no default.
    // A type's inputs are set, and not the role's placeholder (GB-414).
    targets.declarations(repo, t, o.site, o.node)?;
    obs_site_facts(repo, t, o)
}

/// GB-624: a core machine sits in the site's group and is judged on one fact,
/// the NetBird client (`netbird_version`) the site's group declares.
/// GB-460: a machine whose class has its own inventory group (every class but
/// core and phone, whose machines sit in the site's group) takes none of the
/// facts the site's group carries, and its enrolment reads two of them for the
/// machine itself: the NetBird client it enrols with (the host baseline's
/// netbird-client-pin installs nothing without `netbird_version`, so phase 9
/// found no client), and its site (`site_id`, or `join_founder_site` at a
/// joining site), by which mesh-enroll-host.yml finds the goatnet's root that a
/// LAN site's management is verified against (without it the client was given
/// no root and `netbird up` timed out at phase 10). The site is not needed
/// where the management carries a public certificate (`netbird_api_ca:
/// public`, or certificates not delivered as files). Every missing one is
/// named at once, at the run's first phase, before the node changes, for a run
/// that reaches enrolment. An obs machine is GB-454's.
fn class_site_facts(repo: &Path, t: &targets::TargetType, o: &Options) -> Result<Option<String>> {
    // Judged only for a run that enrols the machine (phases 9 and 10): one that
    // stops before them reads neither fact, and one resumed after them has enrolled.
    if matches!(o.class, "phone" | "obs") || o.to < 9 || o.from > 10 {
        return Ok(None);
    }
    if o.class == "core" {
        // A core machine sits in the site's group, which carries its site; the
        // NetBird client is the one fact a site can leave undeclared. Read as
        // Ansible reads it: the site's group, all, the machine's host_vars. A
        // file that cannot be read (a vault, broken YAML) leaves it unjudged:
        // the checks that read those files name it.
        let group = t.group(o.site);
        let declares = |m: &serde_yaml::Mapping| {
            m.get("netbird_version").is_some_and(|v| match v {
                serde_yaml::Value::Null => false,
                serde_yaml::Value::String(s) => !s.trim().is_empty(),
                _ => true,
            })
        };
        let (Ok(own), Ok(all), Ok(host)) = (
            crate::ansible_yaml::group_vars(repo, &group),
            crate::ansible_yaml::group_vars(repo, "all"),
            crate::ansible_yaml::vars_by_file(repo, "host_vars", o.node),
        ) else {
            return Ok(None);
        };
        if declares(&own) || declares(&all) || host.iter().any(|(_, m)| declares(m)) {
            return Ok(None);
        }
        return Ok(Some(format!(
            "GB-624: the site's group, {}, does not declare netbird_version: the host baseline (phase 5) installs no NetBird client without it, and phase 9 finds none. Declare it in group_vars/{}/vars.yml. Nothing on the machine was changed",
            group, group
        )));
    }
    let resolves = |k: &str| targets::resolves(repo, t, o.site, o.node, k);
    let value = |k: &str| targets::value_of(repo, t, o.site, o.node, k);
    let mut missing = Vec::new();
    if !resolves("netbird_version")? {
        missing.push("netbird_version (the NetBird client the host baseline installs)".to_string());
    }
    let public = value("netbird_api_ca")?.as_deref() == Some("public")
        || value("dashboard_cert_delivery_mode")?.is_some_and(|m| m != "file");
    if !public && !resolves("site_id")? && !resolves("join_founder_site")? {
        missing.push("site_id, or join_founder_site at a joining site (whose CA root the NetBird client is given)".to_string());
    }
    if missing.is_empty() {
        return Ok(None);
    }
    Ok(Some(format!(
            "GB-460: {}, a --class {} machine at {}, does not resolve {}: its group, {}, is not the site's group, so it takes none of the site's facts, and its enrolment reads these for the machine itself. Declare them in group_vars/{}/vars.yml. Nothing on the machine was changed",
            o.node,
            o.class,
            o.site,
            missing.join("; "),
            t.group(o.site),
            t.group(o.site)
        )))
}

/// GB-589: a type whose phase 13 runs the agent-only SPIRE node (the
/// network-jump type's site-spire-agent) mints the machine's join token for
/// spire_trust_domain, which the spire role derives as
/// `<site_id>.<site_dns_zone>` (roles/spire/defaults/main.yml), read for the
/// machine itself. Its group is not the site's, so it takes neither from there,
/// and the task that would fail hides its output (no_log). Judged for a run
/// that reaches phase 13; every missing one is named at once, before the node
/// changes. A machine that resolves spire_trust_domain itself needs neither.
fn spire_trust_domain_facts(
    repo: &Path,
    t: &targets::TargetType,
    o: &Options,
) -> Result<Option<String>> {
    if !t
        .phases
        .iter()
        .any(|e| e.builtin.as_deref() == Some("site-spire-agent"))
        || o.from > 13
        || o.to < 13
    {
        return Ok(None);
    }
    if targets::resolves(repo, t, o.site, o.node, "spire_trust_domain")? {
        return Ok(None);
    }
    let mut missing = Vec::new();
    for key in ["site_id", "site_dns_zone"] {
        if !targets::resolves(repo, t, o.site, o.node, key)? {
            missing.push(key);
        }
    }
    if missing.is_empty() {
        return Ok(None);
    }
    let group = t.group(o.site);
    Ok(Some(format!(
        "GB-589: {}, a {} machine at {}, does not resolve {}: phase 13 mints its SPIRE join token for spire_trust_domain, which the spire role derives as <site_id>.<site_dns_zone> for the machine itself, and its group, {group}, is not the site's group, so it takes neither from there. Declare them in group_vars/{group}/vars.yml with the site's own values (the zone the site's SPIRE server's trust domain uses), or set spire_trust_domain there to that server's trust domain. Nothing on the machine was changed",
        o.node,
        t.name,
        o.site,
        missing.join(", ")
    )))
}

/// The site facts an obs machine's own plays read: the client it enrols with
/// (netbird-client-pin does nothing without it), where it enrols and against
/// whose CA (mesh-enroll-host.yml), and the site's name and zone (the obs-host
/// role's registry row and secret names). Its LUKS entries carry their own
/// passphrases, which mgmt-host-luks.yml checks, so no LUKS name is a site fact.
const OBS_SITE_FACTS: &[&str] = &[
    "netbird_version",
    "mesh_enrollment_url",
    "site_id",
    "site_dns_zone",
    "site_enrollment_dns",
    "join_founder_site",
];

/// GB-454: an obs machine at a joining site sits in its own group, not under
/// the site's (obs-host-bootstrap.yml keeps it out of [mgmt_hosts]), so it
/// takes none of the facts the site's core group carries. Each one its plays
/// read must resolve for the machine itself; every missing one is named at
/// once, before anything runs. A founder site's obs host is built by standup's
/// obs leg, which enrols it through the site, and is not judged here.
fn obs_site_facts(repo: &Path, t: &targets::TargetType, o: &Options) -> Result<()> {
    let site_vars = repo
        .join("ops/ansible/group_vars")
        .join(format!("{}_hosts", o.site.replace('-', "_")))
        .join("vars.yml");
    if o.class != "obs" || !declares_joiner(&site_vars) {
        return Ok(());
    }
    let mut missing = Vec::new();
    for key in OBS_SITE_FACTS {
        if !targets::resolves(repo, t, o.site, o.node, key)? {
            missing.push(*key);
        }
    }
    if missing.is_empty() {
        return Ok(());
    }
    Err(goat_errors::coded(
        "GB-454",
        format!(
            "{}, an obs machine at the joining site {}, does not resolve {}: its group is not under the site's group, so it takes none of the site's facts; declare them in group_vars/{} (the client it enrols with, where it enrols, the founder whose CA it enrols against, the site's name and zone). Nothing on the machine was changed",
            o.node,
            o.site,
            missing.join(", "),
            t.group(o.site)
        ),
    )
    .into())
}

/// What the node declares about its disk encryption, for phase 5 and GB-481.
#[derive(Debug, PartialEq)]
enum NodeLuks {
    /// It declares at least one LUKS entry: phase 5 runs mgmt-host-luks.yml.
    Entries,
    /// It declares none, and `luks_volumes_mgmt_host: []` (where) excludes it.
    Excluded(String),
    /// It declares none, and its family does not require any.
    None,
    /// It declares none, and every model of its family (named) encrypts with LUKS.
    Missing(String),
    /// A LUKS list is set to text that is neither a list nor a template (an
    /// inventory line `luks_encrypted_lvs=[]`): refused, GB-481.
    NotAList {
        key: &'static str,
        at: String,
        value: String,
    },
}

const LUKS_LISTS: [&str; 3] = [
    "luks_installer_partitions",
    "luks_encrypted_lvs",
    "luks_volumes_mgmt_host",
];

fn node_luks(
    repo: &Path,
    targets: &Targets,
    t: &TargetType,
    site: &str,
    node: &str,
) -> Result<NodeLuks> {
    let mut entries = 0;
    for key in LUKS_LISTS {
        match targets::list_entries(repo, t, site, node, key)? {
            Some((n, _)) => entries += n,
            // Not a list as written. A template (`"{{ site_lvs }}"`) is
            // declared: Ansible resolves it and the LUKS play reads it. Any
            // other text cannot be read as entries, and is refused.
            None => match targets::text_of(repo, t, site, node, key)? {
                Some((v, _)) if v.contains("{{") => return Ok(NodeLuks::Entries),
                Some((value, at)) => return Ok(NodeLuks::NotAList { key, at, value }),
                None => {}
            },
        }
    }
    if entries > 0 {
        return Ok(NodeLuks::Entries);
    }
    if let Some((0, at)) = targets::list_entries(repo, t, site, node, "luks_volumes_mgmt_host")? {
        return Ok(NodeLuks::Excluded(at));
    }
    // A node that names no family is not judged, as `doctor --target` does not.
    let Some((family, _)) = targets.declared_family(repo, t, site, node)? else {
        return Ok(NodeLuks::None);
    };
    Ok(match targets.models(&family) {
        Some(m) if m.every_model_uses_luks() => NodeLuks::Missing(family),
        _ => NodeLuks::None,
    })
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

/// The run's graph, drawn before its first step
/// (docs/design/goatbuilder-run-graph.md): join-node's graph
/// (ops/goatbuilder/join-node-dag.yaml) is a chain of its phases until its
/// edges are proved, so both modes draw the same spine. The main stages are
/// one node per phase, named by its first step; the detailed view is every
/// step under its phase.
fn draw(phases: &[Phase], o: &Options, cs: crate::rungraph::Charset) -> Vec<String> {
    use crate::rungraph::{count, render, short_name, Row};
    use crate::standup::GraphView;
    let mode = if o.parallel {
        "max-speed"
    } else {
        "sequential"
    };
    let view = match o.graph {
        GraphView::Main => "main stages",
        GraphView::Detailed => "detailed",
    };
    let mut by: Vec<(u32, Vec<&Phase>)> = Vec::new();
    for p in phases.iter().filter(|p| p.n >= o.from && p.n <= o.to) {
        match by.last_mut() {
            Some((n, v)) if *n == p.n => v.push(p),
            _ => by.push((p.n, vec![p])),
        }
    }
    let mut rows: Vec<Row> = Vec::new();
    if o.parallel {
        rows.push(Row::Note(
            "    (a chain: max-speed runs the order sequential does)".to_string(),
        ));
    }
    for (n, v) in &by {
        let head = format!("{n:>2}  {}{}", short_name(&v[0].label), count(v.len(), 0));
        match o.graph {
            GraphView::Main => rows.push(Row::Node(head)),
            GraphView::Detailed => {
                rows.push(Row::Head(head));
                rows.extend(v.iter().map(|p| Row::Node(format!("    {}", p.label))));
            }
        }
    }
    render(
        &format!("graph: join-node {}, mode {mode}, {view}", o.node),
        &rows,
        cs,
    )
}

/// The `--progress json` `graph` event's fields: one node per phase in range,
/// with the id `ops/goatbuilder/join-node-dag.yaml` gives it (`phase-<n>`) and its
/// first step's label, and the chain of phases as edges, in both modes.
fn graph_event(phases: &[Phase], o: &Options) -> serde_json::Value {
    let mut nodes: Vec<serde_json::Value> = Vec::new();
    let mut ids: Vec<String> = Vec::new();
    for p in phases.iter().filter(|p| p.n >= o.from && p.n <= o.to) {
        let id = format!("phase-{}", p.n);
        if ids.last() != Some(&id) {
            nodes.push(serde_json::json!({"id": id, "phase": p.n, "label": p.label, "leg": null, "serial": null}));
            ids.push(id);
        }
    }
    let edges: Vec<[String; 2]> = ids
        .windows(2)
        .map(|w| [w[0].clone(), w[1].clone()])
        .collect();
    serde_json::json!({"mode": if o.parallel { "max-speed" } else { "sequential" }, "nodes": nodes, "edges": edges})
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

/// The end-state model's script, relative to the checkout.
const MODEL: &str = "ops/goatbuilder/endstate/endstate.py";

/// The end-state model's services at `site` (`endstate.py model <site>`),
/// or why the model could not be read: the script is not in the checkout,
/// would not start, failed, or printed no services.
pub(crate) fn model_services(
    repo: &Path,
    site: &str,
) -> std::result::Result<serde_json::Map<String, serde_json::Value>, String> {
    let shown = format!("{MODEL} model {site}");
    let script = repo.join(MODEL);
    if !script.is_file() {
        return Err(format!("{MODEL} is not in this checkout"));
    }
    let python = crate::endstate::python();
    let out = Cmd::new(&python)
        .arg(&script)
        .args(["model", site, "--root"])
        .arg(repo)
        .current_dir(repo)
        .output()
        .map_err(|e| format!("cannot run {python} for {shown}: {e}"))?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr);
        let last = err
            .lines()
            .rev()
            .find(|l| !l.trim().is_empty())
            .unwrap_or("")
            .trim();
        let how = out
            .status
            .code()
            .map_or("it was killed".to_string(), |c| format!("exit {c}"));
        return Err(format!(
            "{shown} failed ({how}){}",
            if last.is_empty() {
                String::new()
            } else {
                format!(": {last}")
            }
        ));
    }
    let model = serde_json::from_slice::<serde_json::Value>(&out.stdout)
        .map_err(|_| format!("{shown} printed no model"))?;
    match model.get("services").and_then(|s| s.as_object()) {
        Some(services) => Ok(services.clone()),
        None => Err(format!("{shown} printed no services")),
    }
}

/// The health publishers join-node deploys at a joining site's core node, in
/// the order it runs them, each with its play. The service names are the
/// end-state catalog's (ops/goatbuilder/endstate/catalog.yaml).
const PUBLISHERS: [(&str, &str); 9] = [
    ("fabric-health", "fabric-health-deploy.yml"),
    ("mesh-health", "mesh-health-deploy.yml"),
    ("peer-health", "peer-health-deploy.yml"),
    ("node-net-health", "node-net-health-deploy.yml"),
    ("ntp-health-pub", "ntp-health-pub-deploy.yml"),
    ("presence-health", "presence-health-deploy.yml"),
    ("time-health", "time-health-deploy.yml"),
    ("consistency-health", "consistency-health-deploy.yml"),
    ("fabric-crawler", "fabric-crawler-deploy.yml"),
];

/// The site's own object store and audit writer join-node deploys at a
/// joining site's core node (gate row I3, #725), in the order it runs them:
/// the audit subscriber writes into MinIO. End-state catalog names.
const SITE_STORAGE: [(&str, &str); 2] = [
    ("minio", "minio-bootstrap.yml"),
    ("audit-subscriber", "audit-subscriber-deploy.yml"),
];

/// The LAN zone a joining site's lan-coredns serves, as lan-coredns-deploy.yml
/// reads it: `ops/dns/<site_id>/<lan_dns_zone, else <site_id>.lan>.hosts`,
/// carrying the name its smoke test asks, `mgmt-<site_id>-01.<zone>`. Absent,
/// or without that name, the play stops partway through phase 13, so the run
/// is refused before any phase (GB-520). The file must also resolve the site's
/// own sign-in name, `oauth2.<site_id>.<zone>`, to the node's address there
/// (GB-584). A site_id or zone given as a template is not resolved here; the
/// play stays the judge of those.
fn lan_zone_file(
    repo: &Path,
    site: &str,
    site_group: &str,
    says: &dyn Fn(&str) -> Option<String>,
) -> Result<()> {
    let id = match says("site_id") {
        Some(id) => id,
        None if has_var(repo, site_group, "site_id") => return Ok(()),
        None => site.to_string(),
    };
    let zone = match crate::federate::preflight::group_var(repo, site_group, "lan_dns_zone")
        .or_else(|| crate::federate::preflight::group_var(repo, "all", "lan_dns_zone"))
    {
        Some(z) => z,
        None if has_var(repo, site_group, "lan_dns_zone") => return Ok(()),
        None => format!("{id}.lan"),
    };
    let rel = format!("ops/dns/{id}/{zone}.hosts");
    let name = format!("mgmt-{id}-01.{zone}");
    let fix = format!("Write it in hosts-file form (address, then names), with {name} at the node's LAN address (lan_bind_ip), or turn lan_coredns_enabled off in group_vars/{site_group}/ (or declare lan-coredns absent at {site} in ops/pins/fleet-pins.yaml) with its reason");
    let Ok(text) = std::fs::read_to_string(repo.join(&rel)) else {
        return Err(goat_errors::coded("GB-520", format!("{site} declares its LAN DNS (lan-coredns), and {rel}, the zone lan-coredns-deploy.yml serves, is not in this checkout. {fix}")).into());
    };
    let lines: Vec<Vec<&str>> = text
        .lines()
        .map(|l| {
            l.split('#')
                .next()
                .unwrap_or("")
                .split_whitespace()
                .collect()
        })
        .filter(|f: &Vec<&str>| f.len() > 1)
        .collect();
    let at = |n: &str| lines.iter().find(|f| f[1..].contains(&n)).map(|f| f[0]);
    let Some(addr) = at(&name) else {
        return Err(goat_errors::coded("GB-520", format!("{site} declares its LAN DNS (lan-coredns), and {rel} carries no {name}, the name the play's smoke test asks. {fix}")).into());
    };
    // The site serves its identity pages under its own name, where its dashboard
    // and every fence sign in (AUTH_AUTHORITY https://oauth2.<site_id>.<zone>/).
    let issuer = format!("oauth2.{id}.{zone}");
    if at(&issuer) != Some(addr) {
        let now = at(&issuer)
            .map(|a| format!(" (it has it at {a})"))
            .unwrap_or_default();
        return Err(goat_errors::coded("GB-584", format!("{site} declares its LAN DNS (lan-coredns), and {rel} does not resolve {issuer}, the site's own sign-in name, to the node's address {addr}{now}: its dashboard and fences would send every sign-in to a name nothing answers. Add the line `{addr}    {issuer}` to {rel}, then run join-node again. Nothing was changed")).into());
    }
    Ok(())
}

/// Whether a group's vars, or all's, set `key` at all, resolved or not (a template).
fn has_var(repo: &Path, group: &str, key: &str) -> bool {
    [group, "all"]
        .iter()
        .flat_map(|g| crate::federate::preflight::group_files(repo, g))
        .any(|f| {
            std::fs::read_to_string(f)
                .ok()
                .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
                .is_some_and(|d| d.get(key).is_some())
        })
}

/// The site services join-node deploys at a joining site's core node that
/// write no identity client and need nothing only the founder or the hub
/// has (gate row I3), in the order it runs them: the LAN DNS first of the
/// three. End-state catalog names.
const SITE_SERVICES: [(&str, &str); 3] = [
    ("lan-coredns", "lan-coredns-deploy.yml"),
    ("goat-docs", "goat-docs-deploy.yml"),
    ("goat-logship", "goat-logship-deploy.yml"),
];

/// The secrets ledger entry of a `SITE_SERVICES` service: its name.
fn site_service_ledger(name: &str) -> &'static str {
    match name {
        "lan-coredns" => "lan-coredns",
        "goat-docs" => "goat-docs",
        _ => "goat-logship",
    }
}

/// The OIDC-gated surfaces join-node deploys at a joining site's core node
/// (gate row I3), in the order it runs them: the end-state name, the play,
/// the switch that leaves the play's client step to the hub (none for the
/// compliance proxy, whose play writes no client), and the variable the play
/// takes the client id from. Each one's client is written at the hub first
/// (`OIDC_HUB_PLAY`).
const OIDC_SURFACES: [(&str, &str, &str, &str); 4] = [
    (
        "isitup",
        "isitup-deploy.yml",
        "isitup_oidc_client_at_hub",
        "isitup_oidc_client_id",
    ),
    (
        "consistency-console",
        "consistency-console-deploy.yml",
        "consistency_console_oidc_client_at_hub",
        "consistency_console_oauth2_proxy_client_id",
    ),
    (
        "relay-health",
        "relay-health-deploy.yml",
        "relay_health_oidc_client_at_hub",
        "relay_health_oauth2_proxy_oidc_client_id",
    ),
    (
        "compliance-proxy",
        "compliance-proxy-deploy.yml",
        "",
        "compliance_proxy_oidc_client_id",
    ),
];

/// The play that writes an OIDC-gated surface's client at the goatnet's hub.
const OIDC_HUB_PLAY: &str = "site-oidc-client-at-hub.yml";

/// The id console's client at the hub (an admin surface, `ADMIN_SURFACES`):
/// its surface name in the hub play's table, the switch that leaves
/// id-admin-console-deploy.yml's client step to the hub, and the variable the
/// console's sign-in proxy takes the client id from.
const ID_CONSOLE_AT_HUB: (&str, &str, &str) = (
    "id-console",
    "id_admin_console_oidc_client_at_hub",
    "id_admin_console_oauth2_proxy_oidc_client_id",
);

/// What compliance-proxy-deploy.yml reads from the environment by fixed name.
const COMPLIANCE_PROXY_ENV: [&str; 6] = [
    "COMPLIANCE_PROXY_OIDC_CLIENT_SECRET",
    "COMPLIANCE_PROXY_COOKIE_SECRET",
    "COMPLIANCE_FUNCTION_URL_HOST",
    "COMPLIANCE_FUNCTION_URL_REGION",
    "COMPLIANCE_INVOKE_AWS_ACCESS_KEY_ID",
    "COMPLIANCE_INVOKE_AWS_SECRET_ACCESS_KEY",
];

/// An OIDC-gated surface's ledger name, as the end-state catalog gives it.
fn oidc_ledger(name: &str) -> &'static str {
    match name {
        "isitup" => "isitup",
        "consistency-console" => "consistency-console",
        "relay-health" => "relay-health",
        _ => "compliance-proxy",
    }
}

/// The admin surfaces join-node deploys at a joining site's core node once the
/// goatnet opens a write class (gate rows I3, I4), in the order it runs them:
/// the portal and the id console before the onboard-runner, which works for
/// both. These three refuse a write whose class is not open, and their plays
/// are the ones the admin-write guard installs away from the admin writer.
/// End-state catalog names.
/// The play that seeds a joiner's replicated admin stores' database from the
/// founder (`admin_surfaces`).
const ADMIN_DB_SEED_PLAY: &str = "site-seed-admin-stores-from-peer.yml";

const ADMIN_SURFACES: [(&str, &str); 3] = [
    ("portal", "portal-deploy.yml"),
    ("id-admin-console", "id-admin-console-deploy.yml"),
    ("onboard-runner", "onboard-runner-deploy.yml"),
];

/// The admin surfaces whose plays provision a Postgres database as the
/// superuser, and so take `postgres_superuser_password`.
const ADMIN_SURFACES_READING_PG: [&str; 2] = ["portal", "id-admin-console"];

/// An admin surface's ledger name, as the end-state catalog gives it.
fn admin_ledger(name: &str) -> &'static str {
    match name {
        "portal" => "goat-zenoh-portal",
        "id-admin-console" => "id-admin-console",
        _ => "onboard-runner",
    }
}

/// The gate G3 record the admin-write guard reads (gate row I4), written by
/// `ops/ci/island-g3-record.py` and held current by CI.
const G3_RECORD: &str = "ops/ansible/files/island-write-class-g3.json";

/// GB-475 unless every class in `island_write_classes`, as declared in `at`
/// (a vars file, repo-relative), is recorded as passed in [`G3_RECORD`]: the
/// admin-write guard refuses the admin surfaces otherwise. Only a value of
/// exactly `true` passes a class; no record passes none.
fn g3_passed(repo: &Path, at: &str) -> Result<()> {
    let listed: Vec<String> = crate::ansible_yaml::read(repo, at)
        .map_err(|e| {
            goat_errors::coded(
                "GB-475",
                format!("{e}: island_write_classes cannot be read there"),
            )
        })?
        .and_then(|v| {
            v.get("island_write_classes")
                .and_then(|l| l.as_sequence())
                .cloned()
        })
        .unwrap_or_default()
        .iter()
        .map(|c| match c {
            serde_yaml::Value::Number(n) => n.to_string(),
            serde_yaml::Value::String(s) => s.trim().to_string(),
            other => format!("{other:?}"),
        })
        .collect();
    let record = crate::ansible_yaml::read(repo, G3_RECORD).ok().flatten();
    let passed = |c: &str| {
        record
            .as_ref()
            .and_then(|r| r.get("passed"))
            .and_then(|p| p.get(c))
            == Some(&serde_yaml::Value::Bool(true))
    };
    let mut held: Vec<&str> = listed
        .iter()
        .map(String::as_str)
        .filter(|c| !passed(c))
        .collect();
    held.sort_unstable();
    held.dedup();
    if held.is_empty() {
        return Ok(());
    }
    let why = if record.is_none() {
        format!(
            "there is no gate G3 record at {G3_RECORD}, so no class can be shown to have passed"
        )
    } else {
        format!(
            "gate G3 has not passed for class {} ({G3_RECORD})",
            held.join(", class ")
        )
    };
    Err(goat_errors::coded("GB-475", format!("island_write_classes ({at}) lists {}, and {why}: the admin-write guard refuses every admin surface while it does. A class opens only when every write path in it has a measured verdict and none of its partition-harness scenarios is pending or failing; `python3 ops/ci/island-g3-record.py --explain` lists what holds each class back. Remove the class from island_write_classes. Nothing on the node was changed", listed.join(", "))).into())
}

/// The health publishers a joining site declares (gate row I3): each one the
/// end-state model marks present at the site, never one marked absent or left
/// undecided. A present one whose play is not in the checkout is refused here
/// (GB-288). `Ok(Err(why))` is a model that could not be read.
fn declared_publishers(
    repo: &Path,
    site: &str,
) -> Result<std::result::Result<Vec<(&'static str, &'static str)>, String>> {
    let services = match model_services(repo, site) {
        Ok(s) => s,
        Err(why) => return Ok(Err(why)),
    };
    let present: Vec<(&str, &str)> = PUBLISHERS
        .iter()
        .copied()
        .filter(|(name, _)| {
            services.get(*name).and_then(|s| s.get("present"))
                == Some(&serde_json::Value::Bool(true))
        })
        .collect();
    let missing: Vec<String> = present
        .iter()
        .filter(|(_, play)| !repo.join("ops/ansible").join(play).is_file())
        .map(|(name, play)| format!("{name} (ops/ansible/{play})"))
        .collect();
    if !missing.is_empty() {
        return Err(goat_errors::coded("GB-288", format!("the end-state model marks {} present at {site}, and this checkout has no play for {}: join-node deploys each health publisher the site declares. Bring the play into the checkout, or declare the publisher absent at {site} in ops/pins/fleet-pins.yaml with its reason", missing.join(", "), if missing.len() == 1 { "it" } else { "them" })).into());
    }
    Ok(Ok(present))
}

/// One service the site does not run yet, as the plan prints it.
fn not_run_line(service: &str, reason: &str) -> String {
    format!("{service} \u{2014} {reason}")
}

/// What the plan's steps build, by the play each one runs, in the end-state
/// catalog's service names (gate row I3): the plan and the model are compared
/// name for name. The health publishers are `PUBLISHERS`; the site's
/// bootstrap play builds `BOOTSTRAP_BUILDS`. A test holds every name here to
/// the catalog and every play to the repository.
const BUILDERS: [(&str, &[&str]); 25] = [
    ("minio-bootstrap.yml", &["minio"]),
    ("portal-deploy.yml", &["portal"]),
    ("id-admin-console-deploy.yml", &["id-admin-console"]),
    ("onboard-runner-deploy.yml", &["onboard-runner"]),
    ("audit-subscriber-deploy.yml", &["audit-subscriber"]),
    ("ory-deploy.yml", &["ory", "kratos-selfservice-ui"]),
    ("signal-federation-transport.yml", &["federation-proxy"]),
    ("traefik-acme.yml", &["traefik"]),
    ("lan-traefik-routes.yml", &["traefik"]),
    ("zenoh-deploy.yml", &["zenoh-router"]),
    ("spire-deploy.yml", &["spire", "spire-agent"]),
    ("grant-keyd-deploy.yml", &["grant-keyd"]),
    ("goat-coredns.yml", &["mesh-coredns"]),
    ("dashboard-deploy.yml", &["netbird-dashboard"]),
    ("lan-coredns-deploy.yml", &["lan-coredns"]),
    ("goat-docs-deploy.yml", &["goat-docs"]),
    ("goat-logship-deploy.yml", &["goat-logship"]),
    ("isitup-deploy.yml", &["isitup"]),
    ("consistency-console-deploy.yml", &["consistency-console"]),
    ("relay-health-deploy.yml", &["relay-health"]),
    ("compliance-proxy-deploy.yml", &["compliance-proxy"]),
    // A publisher's play also runs its rollup where the site turns it on
    // (`node_net_health_rollup_enabled`, `consistency_health_rollup_enabled`);
    // the model marks the rollup present only then.
    ("node-net-health-deploy.yml", &["node-net-health-rollup"]),
    (
        "consistency-health-deploy.yml",
        &["consistency-health-rollup"],
    ),
    (
        "obs-host-bootstrap.yml",
        &["prometheus", "alertmanager", "grafana", "obs-exporters"],
    ),
    // A single-host joiner's core node; Grafana too, unless the step turns it
    // off (built_by).
    ("obs.yml", &["prometheus", "alertmanager", "obs-exporters"]),
];

/// What a site's bootstrap play (site-bootstrap.yml, through mgmt-host.yml)
/// builds: the replication core of passes 1 and 3, admit-audit (its role,
/// on unless the site sets `admit_audit_enabled: false`), and the WAL
/// retention governor, which the pgbackrest role installs.
const BOOTSTRAP_BUILDS: [&str; 7] = [
    "postgres-spock",
    "netbird-mgmt",
    "signal-server",
    "pgbackrest",
    "wal-retention-governor",
    "traefik",
    "admit-audit",
];

/// The catalog services the plan's steps build. A gate, a SKIP line and a
/// person's step build nothing, so a step the site declares off (signal
/// federation, a publisher marked absent) is not counted.
fn built_by(repo: &Path, site: &str, phases: &[Phase]) -> std::collections::BTreeSet<&'static str> {
    let own = crate::standup::bootstrap_play(repo, site);
    let own = own.split_whitespace().next().unwrap_or("").to_string();
    let re = regex::Regex::new(r"[A-Za-z0-9_.-]+\.yml\b").expect("a valid pattern");
    let mut built = std::collections::BTreeSet::new();
    for ph in phases.iter().filter(|p| p.kind == "A" || p.kind == "T") {
        for m in re.find_iter(&ph.cmd) {
            let play = m.as_str();
            if play == own || play == "site-bootstrap.yml" {
                built.extend(BOOTSTRAP_BUILDS);
            }
            built.extend(
                BUILDERS
                    .iter()
                    .filter(|(p, _)| *p == play)
                    .flat_map(|(_, s)| s.iter().copied()),
            );
            built.extend(
                PUBLISHERS
                    .iter()
                    .filter(|(_, p)| *p == play)
                    .map(|(s, _)| *s),
            );
            if play == "obs.yml" && !ph.cmd.contains("grafana_enabled=false") {
                built.insert("grafana");
            }
        }
    }
    built
}

/// Each service the model marks present on this node that no step of the
/// run's plan builds and the catalog does not already name as a gap (gate row
/// I3): at a site with its own obs host (`has_obs_host: true`), one the same
/// verb builds for the node's other class (core, obs) names that run; one no
/// step builds names gate row I3. A single-host site's obs stack, which the
/// model places on its core node, is never sent to an obs run: that run would
/// re-enrol a node already built; the core run's own `obs.yml` step builds it
/// (`single_host_obs`), Grafana aside. A node the model's hosts do not
/// list is read by class: a core run answers for the mgmt-class services, an
/// obs run for the obs-class ones. Only a joining site's core and obs nodes;
/// a founder's is standup's to build.
fn unbuilt(
    repo: &Path,
    o: &Options,
    phases: &[Phase],
    services: &serde_json::Map<String, serde_json::Value>,
) -> Vec<Check> {
    let gv = repo
        .join("ops/ansible/group_vars")
        .join(format!("{}_hosts", o.site.replace('-', "_")))
        .join("vars.yml");
    let targets = targets::load(repo).ok();
    let (here, other) = match targets
        .as_ref()
        .and_then(|t| t.get(o.class))
        .map(TargetType::converges_as)
    {
        Some("core") => ("mgmt", "obs"),
        Some("obs") => ("obs", "core"),
        _ => return Vec::new(),
    };
    if !gv_matches(&gv, "goatnet_founder", "false") {
        return Vec::new();
    }
    let built = built_by(repo, o.site, phases);
    let by_other = if gv_matches(&gv, "has_obs_host", "true") {
        plan(repo, &Options { class: other, ..*o })
            .map(|p| built_by(repo, o.site, &p))
            .unwrap_or_default()
    } else {
        Default::default()
    };
    let on = |s: &serde_json::Value| {
        s.get("hosts")
            .and_then(|h| h.as_array())
            .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(o.node)))
    };
    let placed = services.values().any(on);
    let mut rows = Vec::new();
    for (name, s) in services {
        if s.get("present") != Some(&serde_json::Value::Bool(true))
            || s.get("gap").is_some_and(|g| g.is_object())
            || built.contains(name.as_str())
        {
            continue;
        }
        let here_too = if placed {
            on(s)
        } else {
            s.get("class").and_then(|c| c.as_str()) == Some(here)
        };
        if !here_too {
            continue;
        }
        let why = if by_other.contains(name.as_str()) {
            format!(
                "declared at {}, built by `join-node --class {other}`, not by this run",
                o.node
            )
        } else {
            format!(
                "declared at {}, and no join-node step builds it yet (gate row I3)",
                o.node
            )
        };
        rows.push(row("not-run", not_run_line(name, &why)));
    }
    rows
}

/// What the site does not run yet (docs/design/goatbuilder.md, `join-node`
/// (d)), under one heading: each gap the end-state model names here ("declared,
/// not yet built at this site", with the gate row that closes it), then each
/// service the site turns off, with the model's reason. Every site is declared
/// to run every service (ADR 1165, gate group I), so a service a joining site
/// does not run yet is a gap, never a design. The model is read, never
/// re-derived, so this list and `goatbuilder endstate`'s GAP and N/A rows
/// cannot disagree. A model that cannot be read is one `not read` line naming
/// what is missing; the run does not stop for it, and no list is guessed.
/// With the run's plan, each declared service it does not build follows
/// (`unbuilt`).
fn not_run(repo: &Path, o: &Options, phases: Option<&[Phase]>) -> Vec<Check> {
    let site = o.site;
    let shown = format!("{MODEL} model {site}");
    let mut rows = vec![row("not-run-heading", format!("What {site} does not run yet: each gap the end-state model names, with the gate row that closes it, each service the site turns off, and each declared service this run does not build ({shown})"))];
    let services = match model_services(repo, site) {
        Ok(s) => s,
        Err(why) => {
            rows.push(row(
                "not-run",
                format!("not read: {why}; this list of what the site does not run yet is left out"),
            ));
            return rows;
        }
    };
    let before = rows.len();
    // The gaps first: declared here, not yet built at this site.
    for (name, s) in &services {
        let Some(g) = s.get("gap").filter(|g| g.is_object()) else {
            continue;
        };
        let field = |k: &str| g.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string();
        // What closes it: its gate rows, or the decision it waits on
        // (endstate.py, `gap_closes`).
        let closes = if field("row").is_empty() {
            field("decision")
        } else {
            format!("gate row {}", field("row"))
        };
        rows.push(row(
            "not-run",
            not_run_line(
                name,
                &format!(
                    "declared, not yet built at this site: {} ({closes})",
                    field("why"),
                ),
            ),
        ));
    }
    // Then what the site turns off itself.
    for (name, s) in &services {
        if s.get("present") != Some(&serde_json::Value::Bool(false)) {
            continue;
        }
        let reason = s
            .get("reason")
            .and_then(|r| r.as_str())
            .map(str::to_string)
            .unwrap_or_else(|| {
                // A model from before the reason field: its declarations, verbatim.
                let decls = s
                    .get("declarations")
                    .and_then(|d| d.as_array())
                    .cloned()
                    .unwrap_or_default();
                decls
                    .iter()
                    .filter_map(|d| d.get("why").and_then(|w| w.as_str()))
                    .collect::<Vec<_>>()
                    .join("; ")
            });
        rows.push(row("not-run", not_run_line(name, &reason)));
    }
    // Last, what the site declares on this node that this run does not build.
    if let Some(phases) = phases {
        rows.extend(unbuilt(repo, o, phases, &services));
    }
    if rows.len() == before {
        rows.push(row(
            "not-run",
            "nothing: the model names no gap here, and the site turns nothing off".into(),
        ));
    }
    rows
}

/// The refusal for a play phase 13 runs that this tree does not have (GB-377).
fn missing_play(repo: &Path, o: &Options) -> Result<Option<anyhow::Error>> {
    let targets: Targets = targets::load(repo)?;
    let t = targets.converged(targets.require(o.class)?)?;
    let joiner = declares_joiner(
        &repo
            .join("ops/ansible/group_vars")
            .join(format!("{}_hosts", o.site.replace('-', "_")))
            .join("vars.yml"),
    );
    let plays = || {
        t.phases
            .iter()
            .filter(|e| e.applies(joiner))
            .flat_map(|e| &e.plays)
    };
    if let Some(e) = targets::missing_play_refusal(
        repo,
        &t.name,
        plays(),
        ". Phases 1 to 12 run without it: --to 12",
    ) {
        return Ok(Some(e));
    }
    Ok(targets::source_refusal(repo, t, plays()))
}

/// GB-421 for a service the type lists whose rollout needs an acknowledgement
/// that this run was not given: before phase 1, not at phase 13 once the node
/// has changed.
fn unacked_service(repo: &Path, o: &Options) -> Result<Option<anyhow::Error>> {
    let targets: Targets = targets::load(repo)?;
    let t = targets.require(o.class)?;
    let group = t.group(o.site);
    for c in &t.services {
        if let crate::services::Service::Pinned(_) =
            crate::services::on(repo, &t.name, c, o.env, &group)?
        {
            if let (_, Some(why)) = crate::services::deploy_command(
                repo,
                &repo.display().to_string(),
                "join-node",
                c,
                &crate::services::Onto {
                    goatnet: o.env,
                    group: &group,
                    node: Some(o.node),
                },
                o.ack,
            ) {
                return Ok(Some(crate::services::ack_refusal(why)));
            }
        }
    }
    Ok(None)
}

/// The plan and the run, once the environment, site and class are known.
/// A phase's command line, as join-node starts it: with the trunk the run's
/// fresh-source check pinned, so every play's preflight is judged against that
/// one commit (a merge landing mid-run cannot stop it half way, and a checkout
/// at this build's release tag is judged against the tag at every play).
fn phase_bash(repo: &Path, cmd: &str, trunk: Option<&str>) -> Cmd {
    let mut bash = Cmd::new("bash");
    bash.args(["-euo", "pipefail", "-c", cmd]).current_dir(repo);
    if let Some(t) = trunk {
        bash.env(crate::fresh::TRUNK_ENV, t);
    }
    bash
}

fn execute(repo: &Path, o: &Options) -> Result<Report> {
    if !VIAS.contains(&o.via) {
        return Err(goat_errors::coded("GB-242", format!("--via '{}' is not a transport; known: {} (mesh = this machine is on the goatnet's mesh; door = through its env door, docs/design/env-doors.md)", o.via, VIAS.join(", "))).into());
    }
    // A phone node and the USB transport go together: the VM has no address
    // another machine can reach until it is enrolled, and only a phone's VM
    // answers over the Android debug bridge.
    if on_phone(o.class) != (o.via == "usb") {
        return Err(goat_errors::coded("GB-242", format!("--class {} with --via {}: a phone node is reached over USB until it is enrolled, and --via usb reaches nothing else. Pass --class phone (or phone-peer) and --via usb together (docs/design/phone-node.md)", o.class, o.via)).into());
    }
    if o.via == "usb" && o.address.is_some() {
        return Err(goat_errors::coded("GB-242", "--address with --via usb: a phone node has no LAN address; the run finds its VM over the Android debug bridge. Leave --address out").into());
    }
    if o.class == "phone" {
        let gv = repo
            .join("ops/ansible/group_vars")
            .join(format!("{}_hosts", o.site.replace('-', "_")))
            .join("vars.yml");
        if !declares_joiner(&gv) {
            return Err(goat_errors::coded("GB-301", format!("--class phone at {}, which does not declare goatnet_founder: false: a phone node joins a goatnet. It takes no public ingress, so it is not the site other nodes enrol at (docs/design/phone-node.md)", o.site)).into());
        }
    }
    // A type reached at its declared address is reached there from phase 1 when --address is left out.
    let declared_at = || {
        targets::load(repo).ok().and_then(|t| {
            t.require(o.class)
                .ok()
                .filter(|t| t.reach == targets::Reach::Declared)
                .and_then(|t| t.declared_address(repo, o.site, o.node))
        })
    };
    // A target table that does not load, or an unknown --class, is plan()'s
    // error to report, not this one.
    let login_known = match targets::load(repo).ok().and_then(|t| {
        t.require(o.class)
            .ok()
            .map(|t| node_login(repo, t, o.site, o.node))
    }) {
        Some(login) => login.is_some(),
        None => true,
    };
    if !o.dry_run && !login_known {
        return Err(goat_errors::coded("GB-251", format!("this checkout declares no SSH user for a new machine ({}): set its ansible_user in the inventory, or deploy.ssh_user in ops/goatbuilder/goatbuilder.yaml; --dry-run plans without it", o.node)).into());
    }
    let phases = plan(repo, o)?;
    if !o.dry_run && o.address.is_none() && o.via != "usb" && declared_at().is_none() {
        if let Some(e) = address_refusal(&phases, o.from, o.to) {
            return Err(e);
        }
    }
    // Before any host: a play the type converges with, from another repository
    // or an overlay, that this tree was assembled without.
    if !o.dry_run {
        targets::unverified_refusal(repo)?;
    }
    if !o.dry_run && (o.from..=o.to).contains(&13) {
        if let Some(e) = missing_play(repo, o)? {
            return Err(e);
        }
        if let Some(e) = unacked_service(repo, o)? {
            return Err(e);
        }
    }
    // Before any host: a phase whose command reads a variable that is not set
    // would stop on bash's own `unbound variable`, partway through the node.
    if !o.dry_run {
        if let Some(e) =
            unset_variable_refusal(&phases, o.from, o.to, &|k: &str| std::env::var(k).ok())
        {
            return Err(e);
        }
        // Before any host: the phases' scripts run with the python3 on PATH
        // and need PyYAML (GB-610).
        let has_yaml = yaml_probe().output().is_ok_and(|o| o.status.success());
        if !has_yaml {
            let other = crate::endstate::python();
            if let Some(e) = python_refusal(
                &phases,
                o.from,
                o.to,
                false,
                (other != "python3").then_some(other.as_str()),
            ) {
                return Err(e);
            }
        }
    }
    // Before any host: the host baseline refuses an empty platform-admin
    // roster only after its upgrades (gate rows C1/C5).
    if !o.dry_run {
        let have = |k: &str| {
            std::env::var(k)
                .ok()
                .filter(|v| !v.trim().is_empty())
                .or_else(|| {
                    crate::secrets::available(repo, &[k.to_string()])
                        .contains(k)
                        .then(|| "held by the secrets posture".to_string())
                })
        };
        if let Some(e) = admin_roster_refusal(repo, &phases, o.from, o.to, &have) {
            return Err(e);
        }
    }
    // Every value the run uses, with its source (gate row F2): the run record
    // carries it, and a dry run prints it. A secret by its source only.
    // Listing reads the secrets posture; a dry run prints those probes too.
    let (listed, listing_probes) = crate::secrets::probes_of(|| {
        crate::inputs::joinnode::inputs(repo, o, &|k: &str| std::env::var(k).ok())
    });
    crate::inputs::record(&listed);
    let resume = format!(
        "goatbuilder join-node {} --site {} --node {} --class {}{}{}",
        o.env,
        o.site,
        o.node,
        o.class,
        o.address
            .map(|a| format!(" --address {a}"))
            .unwrap_or_default(),
        match o.via {
            "door" => " --via door",
            "usb" => " --via usb",
            _ => "",
        }
    );
    // Before any host: a secret a play reads through lookup("env") that would
    // reach it empty (gate rows I3/C5).
    if !o.dry_run {
        let get = |k: &str| std::env::var(k).ok();
        let posture = PostureProbe {
            store: &|| crate::secrets::store_declared(repo),
            resolved: std::env::var("GOAT_SECRETS_RESOLVED").is_ok_and(|v| !v.is_empty()),
            available: &|n: &[String]| crate::secrets::available(repo, n),
            hint: &|n: &[String]| crate::secrets::hint(repo, n),
        };
        if let Some(e) = secret_lookup_refusal(&phases, o.from, o.to, &get, &posture, &resume) {
            return Err(e);
        }
    }
    let mut checks = vec![row(
        "banner",
        format!(
            "join-node: site={}  node={}  class={}  via={}  {}",
            o.site,
            o.node,
            o.class,
            o.via,
            if o.dry_run {
                "(DRY RUN — nothing executes)"
            } else {
                ""
            }
        ),
    )];
    // What the machine declares for its type, as the run record keeps it: a
    // tap's mode, and "inline, fail-closed" when the link depends on it.
    if let Ok(t) = targets::load(repo) {
        if let Ok(ty) = t.require(o.class) {
            for (line, at) in t.declarations(repo, ty, o.site, o.node)? {
                checks.push(row("declared", format!("{}: {line} ({at})", o.node)));
            }
        }
    }
    if o.dry_run {
        // A real run starts the PyYAML probe (GB-610) before the listing's.
        checks.push(row("probe-ran", yaml_probe().line()));
        checks.extend(listing_probes.iter().map(|l| row("probe-ran", l.clone())));
    }
    checks.extend(
        draw(&phases, o, crate::rungraph::charset())
            .into_iter()
            .map(|l| row("graph", l)),
    );
    crate::progress::graph(graph_event(&phases, o));
    // This machine's NetBird client, where it would make every ssh to the node
    // open a bare connection first: a warning, the run goes on.
    checks.extend(operator_ssh_warning(
        o.node,
        &o.address.into_iter().collect::<Vec<_>>(),
    ));
    // Before any host, once: the fresh-source check (contract C3), when a phase
    // in range plays. Its trunk is pinned on every phase, as standup pins it.
    let mut trunk: Option<String> = None;
    if phases.iter().any(|ph| {
        ph.n >= o.from
            && ph.n <= o.to
            && ph.kind != "MANUAL"
            && ph.cmd.contains("ansible-preflight.sh")
    }) {
        if o.dry_run {
            checks
                .extend(crate::fresh::release_tag_probe(repo).map(|c| row("probe-ran", c.line())));
            checks.push(row("probe", crate::fresh::command(repo).line()));
        } else {
            let f = crate::fresh::check(repo)?;
            let refused = f.refused();
            if !f.trunk.is_empty() {
                trunk = Some(f.trunk.clone());
            }
            checks.push(f.check);
            if refused {
                return Ok(Report::new("join-node", checks, EXIT_REFUSED));
            }
        }
    }
    let mut exit = EXIT_OK;
    // Each executed step is a row in <state_dir>/join-node-<site>-<node>-timings.tsv,
    // with standup's columns, and the summary gets standup's timing line.
    let (state_dir, timing_file) = (
        crate::settings::state_dir_abs(repo),
        format!("join-node-{}-{}-timings.tsv", o.site, o.node),
    );
    let mut timings: Vec<(u32, String, u64)> = Vec::new();
    let run_started = std::time::Instant::now();
    if o.via == "door" {
        let open = door_open_cmd(repo, o.env);
        checks.push(row("door", format!("=== Before phase 1: open the env door to {} — every play below goes through it (mgmt-hosts.ini + doors-groupvars.ini, never the mesh inventory too) ===", o.env)));
        checks.push(row("cmd", open.clone()));
        if !o.dry_run {
            crate::runner::phase("door", &format!("open the env door to {}", o.env), "");
            let status = Cmd::new("bash")
                .args(["-euo", "pipefail", "-c", &open])
                .current_dir(repo)
                .status()
                .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
            if !status.success() {
                checks.push(Check {
                    name: "failed".into(),
                    ok: false,
                    detail: format!(
                        "!! the env door to {} did not open — no phase has run",
                        o.env
                    ),
                    fix: Some(format!(
                        "{open} --status says why; then re-run: {resume} --from {}",
                        o.from.max(1)
                    )),
                });
                let mut r = Report::new("join-node", checks, EXIT_REFUSED);
                r.exit = EXIT_REFUSED;
                r.ok = false;
                return Ok(r);
            }
        }
    }
    // The node's SSH configuration and inventory line, for the phases before
    // it has a mesh address. Nothing is written when none of them runs.
    if o.via == "usb" && o.from <= 11 {
        let setup = usb_setup_cmd(repo, o);
        checks.push(row("usb", format!("=== Before phase 1: write the SSH configuration and the inventory line that reach {} over the Android debug bridge (phases 1 to 11; from phase 12 it is reached at its mesh address) ===", o.node)));
        checks.push(row("cmd", setup.clone()));
        if !o.dry_run {
            crate::runner::phase(
                "usb",
                &format!("write the SSH configuration for {} over USB", o.node),
                "",
            );
            let status = Cmd::new("bash")
                .args(["-euo", "pipefail", "-c", &setup])
                .current_dir(repo)
                .status()
                .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
            if !status.success() {
                checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! the SSH configuration for {} could not be written — no phase has run", o.node), fix: Some(format!("check the state directory ({}) is writable; then re-run: {resume} --from {}", crate::settings::state_dir_abs(repo), o.from.max(1))) });
                let mut r = Report::new("join-node", checks, EXIT_REFUSED);
                r.exit = EXIT_REFUSED;
                r.ok = false;
                return Ok(r);
            }
        }
    }
    for ph in &phases {
        if ph.n < o.from || ph.n > o.to {
            continue;
        }
        checks.push(row(
            "phase",
            format!("=== Phase {} [{}] {} ===", ph.n, ph.kind, ph.label),
        ));
        checks.push(row("cmd", ph.cmd.clone()));
        if o.dry_run {
            continue;
        }
        if ph.kind == "MANUAL" {
            checks.push(row(
                "note",
                format!(
                    "^ OPERATOR STEP — do the above, then re-run with --from {}",
                    ph.n + 1
                ),
            ));
            break;
        }
        crate::runner::phase(&ph.n.to_string(), &ph.label, "");
        let before: Vec<Option<Vec<u8>>> = ph
            .writes
            .iter()
            .map(|f| std::fs::read(repo.join(f)).ok())
            .collect();
        let t0 = std::time::Instant::now();
        let mut bash = phase_bash(repo, &ph.cmd, trunk.as_deref());
        // A phase that calls goatbuilder calls this one, on PATH or not.
        if let (None, Ok(exe)) = (std::env::var_os("GOATBUILDER_BIN"), std::env::current_exe()) {
            bash.env("GOATBUILDER_BIN", exe);
        }
        let status = bash
            .status()
            .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
        // Timed as standup times its phases (standup::record_timing).
        let (secs, rc_now) = (t0.elapsed().as_secs(), status.code().unwrap_or(1));
        checks.push(row(
            "time",
            format!("phase {} took {secs}s (exit {rc_now})", ph.n),
        ));
        timings.push((ph.n, ph.label.clone(), secs));
        let cause = if status.success() {
            "ok".to_string()
        } else {
            crate::explain_phase::cause(
                "join-node",
                &ph.n.to_string(),
                crate::explain_phase::runner_log(&ph.n.to_string()).as_deref(),
            )
        };
        crate::standup::record_timing(
            &state_dir,
            &timing_file,
            ph.n,
            &ph.label,
            secs,
            rc_now,
            &cause,
        );
        // Each checkout file the phase changed, in the summary and the run
        // record, so a person sees the checkout changed and commits it.
        for (f, was) in ph.writes.iter().zip(before) {
            if std::fs::read(repo.join(f)).ok() != was {
                checks.push(row("wrote", format!("wrote {f} — review it and commit it")));
                crate::runner::wrote(f);
            }
        }
        if !status.success() {
            let rc = status.code().unwrap_or(1);
            checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Phase {} (\"{}\") FAILED — exit {rc} (GB-332). No later phase has run; the node is left partway through phase {}. `--dry-run` prints this phase's command and the gate that proves it.", ph.n, ph.label, ph.n), fix: Some(format!("fix the cause, then resume — every phase is idempotent: {resume} --from {}", ph.n)) });
            // F5: the phase's output, as the runner kept it, matched against
            // the error catalog (explain_phase::interpreted), as standup does.
            let id = ph.n.to_string();
            checks.extend(crate::explain_phase::interpreted(
                "join-node",
                &id,
                crate::explain_phase::runner_log(&id).as_deref(),
            ));
            exit = EXIT_REFUSED;
            break;
        }
    }
    if !o.dry_run && !timings.is_empty() {
        checks.push(row(
            "timings",
            crate::standup::timing_summary(&timings, run_started.elapsed().as_secs()),
        ));
    }
    // The read-only dashboard's sign-in, once the run has deployed it (a
    // real run that got through phase 13) or would (a dry run through 13).
    if o.to >= 13 && (o.dry_run || (exit == EXIT_OK && timings.iter().any(|t| t.0 >= 13))) {
        checks.extend(dashboard_sign_in(repo, o, &phases).map(|s| row("sign-in", s)));
    }
    // What the site does not run yet, in the plan and in a real run's summary alike.
    checks.extend(not_run(repo, o, Some(&phases)));
    if o.dry_run {
        checks.extend(crate::inputs::rows(&listed));
        let (needs, answers) = if o.via == "usb" {
            (
                "takes no --address: the phone is found over USB",
                "the phone answers over USB",
            )
        } else {
            ("needs --address", "the node answers over SSH at --address")
        };
        checks.push(row("footer", format!("PLAN complete. Remove --dry-run to execute ({needs}). Phase 1 checks that {answers}, and the run goes on to phase 15 with no operator step; a node that does not answer stops the run at phase 1 with GB-314: resume with --from 1. docs/tutorials/02-first-federated-node.md walks through it.")));
    }
    let mut r = Report::new("join-node", checks, EXIT_REFUSED);
    r.exit = exit;
    r.ok = exit == EXIT_OK;
    Ok(r)
}

#[cfg(test)]
mod tests {
    /// The plan from phase 1 on: what each of these tests reads as the
    /// first phase is the first that touches the node; phase 0, the
    /// read-only goatnet readiness check, comes before it in every plan.
    fn plan1(repo: &Path, o: &Options) -> Result<Vec<Phase>> {
        let mut ph = plan(repo, o)?;
        ph.retain(|p| p.n != 0);
        Ok(ph)
    }

    use super::*;
    use std::process::Command;

    fn repo() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    /// A project that declares no SSH user plans with a placeholder and cannot run.
    #[test]
    fn the_ssh_user_comes_from_the_checkout() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let plan_text = |o: &Options, r: &Path| {
            plan(r, o)
                .unwrap()
                .iter()
                .map(|p| p.cmd.clone())
                .collect::<Vec<_>>()
                .join("\n")
        };
        let o = Options {
            address: Some("192.0.2.9"),
            ..opts("alpha", "core", "alpha")
        };
        assert!(plan_text(&o, &repo()).contains(&format!(
            "{}@192.0.2.9",
            crate::settings::ssh_user(&repo()).unwrap()
        )));
        let t = tempfile::tempdir().unwrap();
        let text = plan_text(&o, t.path());
        assert!(text.contains("<deploy.ssh_user>@192.0.2.9"), "{text}");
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

    fn opts<'a>(site: &'a str, class: &'a str, env: &'a str) -> Options<'a> {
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

    /// Gate rows I3/C5: phase 13 passes the site's Postgres password to its
    /// plays through lookup("env"), and ansible-preflight.sh resolves a
    /// reference store only when a reference is already in the environment.
    /// Run outside ops/scripts/with-secrets, phases 1 to 12 passed and phase 13
    /// stopped at "Require POSTGRES_SUPERUSER_PASSWORD". A run is now refused
    /// before phase 1 with GB-478, naming each name and the fix.
    #[test]
    fn a_secret_a_play_reads_through_lookup_env_is_refused_before_any_phase_when_it_would_be_empty()
    {
        use std::collections::HashSet;
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let reads: std::collections::BTreeSet<String> =
            ph.iter().flat_map(|p| env_lookups(&p.cmd)).collect();
        assert!(
            reads.contains("ZAGROS_B_PG_PASS") && reads.contains("ZAGROS_B_NB_ENCKEY"),
            "{reads:?}"
        );
        let rerun = "goatbuilder join-node zagros --site zagros-b --node node-x --class core --address 192.0.2.9";
        let none = |_: &str| None;
        let nothing = |_: &[String]| HashSet::new();
        let hint = |n: &[String]| format!("put a reference line for {}", n.join(", "));
        let op = || Some("1password".to_string());

        // A reference store, outside the injector: refused, naming the fix.
        let p = PostureProbe {
            store: &op,
            resolved: false,
            available: &nothing,
            hint: &hint,
        };
        let e = secret_lookup_refusal(&ph, 0, 99, &none, &p, rerun).expect("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-478"),
            "{e}"
        );
        let text = e.to_string();
        assert!(
            text.starts_with("phase 13 (")
                && text.contains("ZAGROS_B_PG_PASS")
                && text.contains("No phase has run"),
            "{text}"
        );
        assert!(
            text.ends_with(&format!("ops/scripts/with-secrets {rerun}")),
            "{text}"
        );
        // A reference or a value in the environment passes; so does a range
        // without the plays that read them.
        let held = |n: &str| {
            reads
                .contains(n)
                .then(|| "op://vault/item/field".to_string())
        };
        assert!(secret_lookup_refusal(&ph, 0, 99, &held, &p, rerun).is_none());
        let empty = |_: &str| Some(String::new());
        assert!(
            secret_lookup_refusal(&ph, 0, 99, &empty, &p, rerun).is_some(),
            "an empty value is no value"
        );
        assert!(
            secret_lookup_refusal(&ph, 0, 12, &none, &p, rerun).is_none(),
            "phase 13 is outside --to 12"
        );

        // Under the injector already, a name the posture lacks is refused with its hint.
        let under = PostureProbe {
            store: &op,
            resolved: true,
            available: &nothing,
            hint: &hint,
        };
        let text = secret_lookup_refusal(&ph, 0, 99, &none, &under, rerun)
            .expect("refused")
            .to_string();
        assert!(
            text.contains("holds no value")
                && text.contains("put a reference line for ZAGROS_B_")
                && !text.contains("with-secrets"),
            "{text}"
        );

        // A value store is loaded by ansible-preflight.sh: refused only for a name it lacks.
        let file = || Some("env-file".to_string());
        let all = |n: &[String]| n.iter().cloned().collect::<HashSet<_>>();
        assert!(secret_lookup_refusal(
            &ph,
            0,
            99,
            &none,
            &PostureProbe {
                store: &file,
                resolved: false,
                available: &all,
                hint: &hint
            },
            rerun
        )
        .is_none());
        let but_pg = |n: &[String]| {
            n.iter()
                .filter(|n| !n.ends_with("_PG_PASS"))
                .cloned()
                .collect::<HashSet<_>>()
        };
        let text = secret_lookup_refusal(
            &ph,
            0,
            99,
            &none,
            &PostureProbe {
                store: &file,
                resolved: false,
                available: &but_pg,
                hint: &hint,
            },
            rerun,
        )
        .expect("refused")
        .to_string();
        assert!(
            text.contains("passes ZAGROS_B_PG_PASS to its play") && !text.contains("NB_ENCKEY"),
            "{text}"
        );
    }

    /// Phases 3 and 7 run before the node enrols, so they pass the config
    /// preflight `--before-enrolment` (the mesh-address placeholder is a
    /// warning); phase 12, after enrolment, runs it without, so the
    /// placeholder fails there.
    #[test]
    fn only_the_gates_before_enrolment_allow_the_mesh_placeholder() {
        let t = joiner_checkout();
        for class in ["core", "obs"] {
            let ph = plan(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
            let gate = |n: u32| ph.iter().find(|p| p.n == n).unwrap().cmd.clone();
            for n in [3, 7] {
                assert!(
                    gate(n).contains("standup-config-preflight.py' ")
                        && gate(n).contains(" --before-enrolment"),
                    "{class} phase {n}: {}",
                    gate(n)
                );
            }
            assert!(
                gate(12).contains("standup-config-preflight.py' ")
                    && !gate(12).contains("--before-enrolment"),
                "{class} phase 12: {}",
                gate(12)
            );
        }
    }

    /// Only a core node, and a phone node (which converges as core), takes the
    /// groups of the founder's own peer (the site's INFRA group); a type that
    /// declares `mesh_groups:` takes those. Every other class is refused (GB-430): at phase 1, before
    /// the node changes, when the run reaches phase 10, and at phase 10 itself.
    /// No class gains a group it could not get before.
    #[test]
    fn only_a_core_node_enrols_with_the_founder_peers_groups() {
        let t = joiner_checkout();
        let ph = plan1(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(ph
            .iter()
            .any(|p| p.n == 10 && p.cmd.contains("-e mesh_enroll_groups_from_peer=true")));
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-430")));
        let phone = plan1(
            t.path(),
            &Options {
                via: "usb",
                ..opts("zagros-b", "phone", "zagros")
            },
        )
        .unwrap();
        assert!(
            phone
                .iter()
                .any(|p| p.n == 10 && p.cmd.contains("-e mesh_enroll_groups_from_peer=true")),
            "a phone node takes core's groups"
        );
        assert!(!phone.iter().any(|p| p.cmd.contains("GB-430")));
        // breakglass declares BREAKGLASS (ADR 1114). Where the site's taxonomy or
        // ACL lacks it, the run is refused at its first phase (GB-431).
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZAGROS\n    groups:\n    - suffix: INFRA\n").unwrap();
        let gb431 = plan1(t.path(), &opts("zagros-b", "breakglass", "zagros")).unwrap();
        assert!(
            gb431[0].n == 1
                && gb431[0]
                    .cmd
                    .contains("GB-431: --class breakglass declares the NetBird groups BREAKGLASS")
                && gb431[0]
                    .cmd
                    .contains("the taxonomy of zagros has no BREAKGLASS group"),
            "{}",
            gb431[0].cmd
        );
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: BREAKGLASS\n").unwrap();
        let no_rule = plan1(t.path(), &opts("zagros-b", "breakglass", "zagros")).unwrap();
        assert!(no_rule[0].cmd.contains("no rule of the rule intents of zagros declares PLATFORM-ADMIN reaching BREAKGLASS (action: accept"), "{}", no_rule[0].cmd);
        // Only a one-way accept rule from PLATFORM-ADMIN to the group counts:
        // on any port (ADR 1114 §2), or at least on SSH as a port string, the
        // form the ACL play sends the management API (join-node's minimum).
        // Each of these rules is refused.
        let matrix = |rule: &str| {
            std::fs::write(acl.join("netbird_acl_matrix.yml"), format!("netbird_acl_matrix:\n  zagros:\n    site_prefix: ZAGROS\n    rules:\n    - {rule}\n")).unwrap()
        };
        for (why, rule) in [
            ("a mention as source only", "{name: out, sources: [BREAKGLASS], destinations: [INFRA], protocol: all, action: accept, bidirectional: false}"),
            ("a drop rule from PLATFORM-ADMIN", "{name: drop, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: all, action: drop, bidirectional: false}"),
            ("a rule with no action", "{name: bare, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: all, bidirectional: false}"),
            ("an accept from another tier", "{name: infra, sources: [INFRA], destinations: [BREAKGLASS], protocol: all, action: accept, bidirectional: false}"),
            ("a reversed one-way rule", "{name: back, sources: [BREAKGLASS], destinations: [PLATFORM-ADMIN], protocol: all, action: accept, bidirectional: false}"),
            ("a bidirectional rule", "{name: both, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: all, action: accept, bidirectional: true}"),
            ("a reversed bidirectional rule", "{name: both, sources: [BREAKGLASS], destinations: [PLATFORM-ADMIN], protocol: all, action: accept, bidirectional: true}"),
            ("a rule that leaves bidirectional out (applied as bidirectional)", "{name: both, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: all, action: accept}"),
            ("a tcp rule that leaves out 22", "{name: web, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: tcp, ports: ['443'], action: accept, bidirectional: false}"),
            ("port 22 written as a number, which the management API does not take", "{name: n, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: tcp, ports: [22], action: accept, bidirectional: false}"),
            ("a udp rule on 22", "{name: u, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: udp, ports: ['22'], action: accept, bidirectional: false}"),
            ("a rule with a port list under all", "{name: web, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: all, ports: ['443'], action: accept, bidirectional: false}"),
            ("another scope's group (HOST:BREAKGLASS)", "{name: host, sources: [PLATFORM-ADMIN], destinations: ['HOST:BREAKGLASS'], protocol: all, action: accept, bidirectional: false}"),
        ] {
            matrix(rule);
            let ph = plan1(t.path(), &opts("zagros-b", "breakglass", "zagros")).unwrap();
            assert!(ph[0].n == 1 && ph[0].cmd.contains("GB-431") && ph[0].cmd.contains("no rule of the rule intents of zagros declares PLATFORM-ADMIN reaching BREAKGLASS (action: accept"), "{why}: {}", ph[0].cmd);
        }
        // SSH alone is enough: a tcp rule that lists port 22.
        matrix("{name: ssh, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: tcp, ports: ['22'], action: accept, bidirectional: false}");
        let ph = plan1(t.path(), &opts("zagros-b", "breakglass", "zagros")).unwrap();
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-43")), "{}", ph[0].cmd);
        matrix("{name: in, sources: [PLATFORM-ADMIN], destinations: [BREAKGLASS], protocol: all, action: accept, bidirectional: false}");
        let ph = plan1(t.path(), &opts("zagros-b", "breakglass", "zagros")).unwrap();
        let p10 = ph
            .iter()
            .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
            .expect("breakglass enrols");
        // Named under the taxonomy's prefix, not the site's name upper-cased.
        assert!(
            p10.cmd
                .contains("-e '{\"mesh_enroll_group_names\":[\"ZG-BREAKGLASS\"]}'"),
            "{}",
            p10.cmd
        );
        assert!(!ph
            .iter()
            .any(|p| p.cmd.contains("mesh_enroll_groups_from_peer") || p.cmd.contains("GB-43")));
        // A core type takes the founder peer's groups: a declaration of its own
        // is refused, not left unread.
        let declared = vec!["BREAKGLASS".to_string()];
        let core = declared_groups_problems(t.path(), "zagros", "core", false, true, &declared);
        assert!(
            core.len() == 1
                && core[0]
                    .contains("a --class core node takes the groups of the founder's own peer"),
            "{core:?}"
        );
        assert!(declared_groups_problems(t.path(), "zagros", "core", false, true, &[]).is_empty());
        assert!(declared_groups_problems(
            t.path(),
            "zagros",
            "breakglass",
            false,
            false,
            &declared
        )
        .is_empty());
        // Through the whole plan: a checkout whose core type file declares
        // groups is refused at phase 1 and at phase 10, and mints nothing.
        let types = t.path().join("ops/goatbuilder/targets");
        std::fs::create_dir_all(&types).unwrap();
        let shipped = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/goatbuilder/targets");
        for e in std::fs::read_dir(&shipped).unwrap() {
            let e = e.unwrap();
            if e.path().extension().is_some_and(|x| x == "yaml") {
                std::fs::copy(e.path(), types.join(e.file_name())).unwrap();
            }
        }
        // A core or phone joiner replicates with the founder: its ACL lets
        // INFRA reach INFRA (GB-442), so the groups are what is judged here.
        let m = acl.join("netbird_acl_matrix.yml");
        let held = std::fs::read_to_string(&m).unwrap();
        std::fs::write(&m, format!("{held}    - {{name: infra, sources: [INFRA], destinations: [INFRA], protocol: all, action: accept, bidirectional: true}}\n")).unwrap();
        let core_file = types.join("core.yaml");
        let core_text = std::fs::read_to_string(&core_file).unwrap();
        std::fs::write(
            &core_file,
            format!("{core_text}\nmesh_groups: [BREAKGLASS]\n"),
        )
        .unwrap();
        for class in ["core", "phone"] {
            let o = if class == "phone" {
                Options {
                    via: "usb",
                    ..opts("zagros-b", class, "zagros")
                }
            } else {
                opts("zagros-b", class, "zagros")
            };
            let ph = match plan1(t.path(), &o) {
                Ok(ph) => ph,
                Err(e) => panic!("{class}: {e:#}"),
            };
            if class == "core" {
                assert!(ph[0].n == 1 && ph[0].kind == "GATE" && ph[0].cmd.contains("GB-431: --class core declares the NetBird groups BREAKGLASS, and a --class core node takes the groups of the founder"), "{}", ph[0].cmd);
                assert!(ph
                    .iter()
                    .any(|p| p.n == 10 && p.kind == "GATE" && p.cmd.contains("GB-431")));
                assert!(
                    !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
                    "a core type with declared groups mints nothing"
                );
            } else {
                // phone's own type file declares none: still the founder peer's groups.
                assert!(
                    ph.iter().any(
                        |p| p.n == 10 && p.cmd.contains("-e mesh_enroll_groups_from_peer=true")
                    ),
                    "phone"
                );
            }
        }
        std::fs::remove_dir_all(&types).unwrap();
        // Never a person tier, whatever a type file says; BREAKGLASS for the
        // breakglass type alone, and the substrate tier only for the type a
        // decision puts there (INFRA, obs: ADR 1275). An overlay's type takes
        // neither.
        let not = declared_group_problem(t.path(), "zagros", "breakglass", false, "INFRA").unwrap();
        assert!(not.contains("INFRA is not a group a breakglass type may declare (only BREAKGLASS for breakglass only, INFRA for obs only, NETWORK-JUMP for network-jump only, FUSION for goat-processors only, SIMPLE-BOUNDARY for simple-boundary only, TAP for network-tap and goatrope only, FIRST-BITE for first-bite only, VENDOR-GATEWAY for vendor-gateway only, SCAPEGOAT for scapegoat only, PEERING-EDGE for federation-boundary only)"), "{not}");
        assert!(
            declared_group_problem(t.path(), "zagros", "acme", false, "INFRA").is_some(),
            "an overlay's type"
        );
        assert!(
            declared_group_problem(t.path(), "zagros", "breakglass", false, "PLATFORM-ADMIN")
                .is_some()
        );
        assert!(
            declared_group_problem(t.path(), "zagros", "obs", false, "PLATFORM-ADMIN").is_some()
        );
        assert!(declared_group_problem(t.path(), "zagros", "obs", false, "P2P").is_some());
        for other in ["obs", "network-jump", "acme"] {
            let not =
                declared_group_problem(t.path(), "zagros", other, false, "BREAKGLASS").unwrap();
            assert!(
                not.contains(&format!(
                    "BREAKGLASS is not a group a {other} type may declare"
                )),
                "{not}"
            );
        }
        assert!(
            declared_group_problem(t.path(), "zagros", "breakglass", false, "BREAKGLASS").is_none()
        );
        let mut judged = 0;
        for class in ["octo-pod"] {
            let ph = match plan1(t.path(), &opts("zagros-b", class, "zagros")) {
                Ok(ph) => ph,
                Err(_) => continue,
            };
            judged += 1;
            assert!(
                !ph.iter()
                    .any(|p| p.cmd.contains("mesh_enroll_groups_from_peer")),
                "{class}"
            );
            assert!(
                ph[0].n == 1
                    && ph[0].kind == "GATE"
                    && ph[0].cmd.contains("GB-430: join-node enrols a --class")
                    && ph[0].cmd.ends_with("exit 1"),
                "{class}: {} {}",
                ph[0].label,
                ph[0].cmd
            );
            assert!(
                ph.iter()
                    .any(|p| p.n == 10 && p.kind == "GATE" && p.cmd.contains("GB-430")),
                "{class}"
            );
            let mut early = opts("zagros-b", class, "zagros");
            early.to = 9;
            let ph = plan1(t.path(), &early).unwrap();
            assert!(
                !ph.iter().any(|p| p.n == 1 && p.cmd.contains("GB-430")),
                "{class}: a run that stops before enrolment is not refused at phase 1"
            );
            let mut resume = opts("zagros-b", class, "zagros");
            resume.from = 5;
            let ph = plan1(t.path(), &resume).unwrap();
            assert!(
                ph[0].n == 5 && ph[0].cmd.contains("GB-430"),
                "{class}: a resume from 5 is refused at 5, before the baseline"
            );
        }
        assert!(judged > 0, "no class that declares no groups was planned");
    }

    /// A network-jump machine joins its account's NETWORK-JUMP group alone
    /// (ADR 1280), and only where the site's taxonomy has the group and no rule
    /// of its rule intents lets a peer reach it (ADR 1131 §2: reachable by
    /// nothing). No admin rule is asked for: it is finished at its declared
    /// address (GB-432). Any rule naming the group as a destination, and a
    /// rule that runs both ways from it, is refused (GB-431).
    #[test]
    fn a_network_jump_node_joins_network_jump_alone_where_nothing_reaches_it() {
        let shipped = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../ops/goatbuilder/targets/network-jump.yaml");
        let text = std::fs::read_to_string(shipped).unwrap();
        assert!(
            text.contains("\nmesh_groups: [NETWORK-JUMP]\n")
                && text.contains("\nreach: declared\n"),
            "{text}"
        );
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::create_dir_all(&acl).unwrap();
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n").unwrap();
        let matrix = |rule: &str| {
            std::fs::write(acl.join("netbird_acl_matrix.yml"), format!("netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {rule}\n")).unwrap()
        };
        let out = "{name: gear, sources: [NETWORK-JUMP], destinations: [NETWORK], protocol: tcp, ports: ['22'], action: accept, bidirectional: false}";
        matrix(out);
        let no = declared_group_problem(t.path(), "zagros", "network-jump", false, "NETWORK-JUMP")
            .unwrap();
        assert!(
            no.contains("the taxonomy of zagros has no NETWORK-JUMP group"),
            "{no}"
        );
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: NETWORK-JUMP\n").unwrap();
        // Its own outbound rule reaches nothing into it; no admin rule is needed.
        assert_eq!(
            declared_group_problem(t.path(), "zagros", "network-jump", false, "NETWORK-JUMP"),
            None
        );
        std::fs::write(
            acl.join("netbird_acl_matrix.yml"),
            "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules: []\n",
        )
        .unwrap();
        assert_eq!(
            declared_group_problem(t.path(), "zagros", "network-jump", false, "NETWORK-JUMP"),
            None,
            "a group with no rules"
        );
        for (why, rule) in [
            ("an admin accept on any port", "{name: adm, sources: [PLATFORM-ADMIN], destinations: [NETWORK-JUMP], protocol: all, action: accept, bidirectional: false}"),
            ("an INFRA accept on one port", "{name: ctl, sources: [INFRA], destinations: [NETWORK-JUMP], protocol: tcp, ports: ['8443'], action: accept, bidirectional: false}"),
            ("a drop rule naming it as a destination", "{name: drop, sources: [P2P], destinations: [NETWORK-JUMP], protocol: all, action: drop, bidirectional: false}"),
            ("a bidirectional rule from it", "{name: both, sources: [NETWORK-JUMP], destinations: [NETWORK], protocol: tcp, ports: ['22'], action: accept, bidirectional: true}"),
            ("a rule from it that leaves bidirectional out (applied as bidirectional)", "{name: bare, sources: [NETWORK-JUMP], destinations: [INFRA], protocol: udp, ports: ['5353'], action: accept}"),
        ] {
            matrix(rule);
            let p = declared_group_problem(t.path(), "zagros", "network-jump", false, "NETWORK-JUMP").unwrap_or_default();
            assert!(p.contains("the rule intents of zagros let a peer reach NETWORK-JUMP (") && p.contains("nothing may reach it (ADR 1131"), "{why}: {p}");
        }
        // Another scope's group of that name is not this site's.
        matrix("{name: host, sources: [PLATFORM-ADMIN], destinations: ['HOST:NETWORK-JUMP'], protocol: all, action: accept, bidirectional: false}");
        assert_eq!(
            declared_group_problem(t.path(), "zagros", "network-jump", false, "NETWORK-JUMP"),
            None
        );
        // Only the network-jump type may declare it; it may declare nothing else.
        for other in ["breakglass", "obs", "core", "acme"] {
            let not =
                declared_group_problem(t.path(), "zagros", other, false, "NETWORK-JUMP").unwrap();
            assert!(
                not.contains(&format!(
                    "NETWORK-JUMP is not a group a {other} type may declare"
                )),
                "{not}"
            );
        }
        for g in ["INFRA", "BREAKGLASS", "NETWORK", "PLATFORM-ADMIN", "P2P"] {
            assert!(
                declared_group_problem(t.path(), "zagros", "network-jump", false, g).is_some(),
                "{g}"
            );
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

    /// An obs node's phase 13 baseline leg runs only what phase 5 of the same
    /// run did not: phase 5 has already run the site cache client, the disk
    /// encryption, the baseline and the encryption again on this node, with
    /// the same values, and nothing between them reboots it. The rest (the
    /// tang server) still runs; a run that starts after phase 5 runs the whole
    /// leg, as before.
    #[test]
    fn an_obs_nodes_baseline_leg_runs_only_what_phase_5_did_not() {
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        std::fs::write(acl.join("netbird_acl_matrix.yml"), "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {name: in, sources: [PLATFORM-ADMIN], destinations: [INFRA], protocol: all, action: accept, bidirectional: false}\n").unwrap();
        std::fs::write(acl.join("utility-host-bootstrap.yml"), "---\n").unwrap();
        fn leg(ph: &[Phase]) -> &Phase {
            ph.iter()
                .find(|p| p.n == 13 && p.label.contains("baseline + LUKS"))
                .expect("the obs baseline leg")
        }
        let plays = |cmd: &str| -> Vec<String> {
            cmd.split_whitespace()
                .filter(|w| w.ends_with(".yml"))
                .map(String::from)
                .collect()
        };
        let o = opts("zagros", "obs", "zagros");
        let ph = plan(t.path(), &o).unwrap();
        let ran5: Vec<String> = ph
            .iter()
            .filter(|p| p.n == 5 && p.kind == "A")
            .flat_map(|p| plays(&p.cmd))
            .collect();
        assert!(
            ran5.iter().any(|p| p == "mgmt-host-baseline.yml"),
            "{ran5:?}"
        );
        let from6 = plan(t.path(), &Options { from: 6, ..o }).unwrap();
        let full = leg(&from6);
        let whole = plays(&full.cmd);
        assert!(
            whole.iter().any(|p| p == "mgmt-host-baseline.yml")
                && whole.iter().any(|p| p == "tang-server.yml"),
            "from 6, the whole leg: {}",
            full.cmd
        );
        let once = leg(&ph);
        let left = plays(&once.cmd);
        assert!(
            left.iter().any(|p| p == "tang-server.yml"),
            "what phase 5 did not run still runs: {}",
            once.cmd
        );
        for p in &ran5 {
            assert!(
                !left.contains(p),
                "{p} ran in phase 5 of this run and runs again: {}",
                once.cmd
            );
        }
        assert_eq!(
            left.len() + whole.iter().filter(|p| ran5.contains(p)).count(),
            whole.len(),
            "only phase 5's plays are dropped: {} / {}",
            once.cmd,
            full.cmd
        );
        assert!(
            once.label.contains("phase 5"),
            "the row says why: {}",
            once.label
        );
    }

    /// A federation-boundary node is placed in PEERING-EDGE by the membership
    /// declaration, never minted (ADR 1219; ADR 1275 Decision 4), where before
    /// it was refused at phases 1 and 10 (GB-430), at a joining site and at the
    /// founder's own site. Phase 10 mints a key with no group and waits for the
    /// placement (GB-456 otherwise). The same checks as for any declared group:
    /// the taxonomy has PEERING-EDGE, and a one-way rule lets PLATFORM-ADMIN
    /// reach it on SSH (ADR 1219's only reach in). PEERING-EDGE is the
    /// federation-boundary type's alone.
    #[test]
    fn a_federation_boundary_node_is_placed_in_peering_edge_not_minted() {
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", "federation-boundary", "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0].cmd.contains(
                    "GB-431: --class federation-boundary declares the NetBird groups PEERING-EDGE"
                )
                && ph[0]
                    .cmd
                    .contains("the taxonomy of zagros has no PEERING-EDGE group"),
            "{}",
            ph[0].cmd
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
            "nothing minted"
        );
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PEERING-EDGE\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        std::fs::write(acl.join("netbird_acl_matrix.yml"), "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {name: shell, sources: [PLATFORM-ADMIN], destinations: [PEERING-EDGE], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}\n").unwrap();
        // Its group is its own, so it declares the site facts its enrolment reads (GB-460).
        let ph = plan1(t.path(), &opts("zagros-b", "federation-boundary", "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0]
                    .cmd
                    .contains("GB-460: node-x, a --class federation-boundary machine at zagros-b"),
            "{}",
            ph[0].cmd
        );
        for (site, g) in [
            ("zagros-b", "zagros_b_federation_boundary_hosts"),
            ("zagros", "zagros_federation_boundary_hosts"),
        ] {
            let d = acl.join("group_vars").join(g);
            std::fs::create_dir_all(&d).unwrap();
            std::fs::write(
                d.join("vars.yml"),
                format!("netbird_version: \"0.75.1\"\nsite_id: {site}\n"),
            )
            .unwrap();
        }
        for site in ["zagros-b", "zagros"] {
            let ph = plan1(t.path(), &opts(site, "federation-boundary", "zagros")).unwrap();
            assert!(
                !ph.iter()
                    .any(|p| p.cmd.contains("GB-430") || p.cmd.contains("GB-431")),
                "{site}: phases 1 and 10 pass: {:#?}",
                ph.iter()
                    .filter(|p| p.n <= 10)
                    .map(|p| (&p.n, &p.cmd))
                    .collect::<Vec<_>>()
            );
            assert!(
                !ph.iter()
                    .any(|p| p.n == 1 && p.kind == "GATE" && p.cmd.ends_with("exit 1")),
                "{site}: no refusal at phase 1"
            );
            let p10 = ph
                .iter()
                .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
                .unwrap_or_else(|| panic!("{site}: a federation-boundary node enrols"));
            assert_eq!(p10.kind, "A", "{site}");
            assert!(
                p10.cmd
                    .contains("-e '{\"mesh_enroll_placed_group_names\":[\"ZG-PEERING-EDGE\"]}'"),
                "{site}: {}",
                p10.cmd
            );
            assert!(
                !p10.cmd.contains("mesh_enroll_group_names")
                    && !p10.cmd.contains("mesh_enroll_groups_from_peer")
                    && !names(&t, &p10.cmd, "P2P"),
                "{site}: the key carries no group: {}",
                p10.cmd
            );
            assert!(
                p10.label.contains("with no group") && p10.label.contains("GB-456"),
                "{site}: {}",
                p10.label
            );
        }
        for other in ["obs", "breakglass", "core", "acme", "simple-boundary"] {
            let not =
                declared_group_problem(t.path(), "zagros", other, false, "PEERING-EDGE").unwrap();
            assert!(
                not.contains(&format!(
                    "PEERING-EDGE is not a group a {other} type may declare"
                )),
                "{not}"
            );
        }
        assert!(
            declared_group_problem(t.path(), "zagros", "federation-boundary", false, "INFRA")
                .is_some(),
            "never the substrate tier"
        );
        assert!(
            PLACED_GROUPS
                .iter()
                .all(|g| DECLARABLE_GROUPS.iter().any(|(d, _)| d == g)),
            "a placed group is a declarable one"
        );
    }

    /// A simple-boundary node joins its account's SIMPLE-BOUNDARY group and a
    /// network-tap node its TAP group, each alone (ADR 1275 2a and 2b), where
    /// before both were refused at phase 10 (GB-430). Each class is its own
    /// type's: no other type, an overlay's included, may declare it. The same
    /// checks as for any declared group: the taxonomy has the class, and a
    /// one-way rule lets PLATFORM-ADMIN reach it at least on SSH.
    #[test]
    fn a_simple_boundary_and_a_network_tap_node_join_their_own_class() {
        for (class, suffix) in [
            ("simple-boundary", "SIMPLE-BOUNDARY"),
            ("network-tap", "TAP"),
        ] {
            let t = joiner_checkout();
            let acl = t.path().join("ops/ansible");
            std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n").unwrap();
            let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
            assert!(
                ph[0].n == 1
                    && ph[0].cmd.contains(&format!(
                        "GB-431: --class {class} declares the NetBird groups {suffix}"
                    ))
                    && ph[0]
                        .cmd
                        .contains(&format!("the taxonomy of zagros has no {suffix} group")),
                "{class}: {}",
                ph[0].cmd
            );
            assert!(
                !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
                "{class}: nothing minted"
            );
            std::fs::write(acl.join("netbird_acl_taxonomy.yml"), format!("netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: {suffix}\n    - suffix: PLATFORM-ADMIN\n")).unwrap();
            let matrix = |rule: String| {
                std::fs::write(acl.join("netbird_acl_matrix.yml"), format!("netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {rule}\n")).unwrap()
            };
            // A rule from the class to PLATFORM-ADMIN is not the admin reaching the node.
            matrix(format!("{{name: out, sources: [{suffix}], destinations: [PLATFORM-ADMIN], protocol: all, action: accept, bidirectional: false}}"));
            let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
            assert!(ph[0].n == 1 && ph[0].cmd.contains(&format!("no rule of the rule intents of zagros declares PLATFORM-ADMIN reaching {suffix}")), "{class}: {}", ph[0].cmd);
            matrix(format!("{{name: ssh, sources: [PLATFORM-ADMIN], destinations: [{suffix}], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}}"));
            let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
            assert!(
                !ph.iter().any(|p| p.cmd.contains("GB-43")),
                "{class}: {}",
                ph[0].cmd
            );
            let p10 = ph
                .iter()
                .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
                .unwrap_or_else(|| panic!("{class} enrols"));
            assert!(
                p10.cmd.contains(&format!(
                    "-e '{{\"mesh_enroll_group_names\":[\"ZG-{suffix}\"]}}'"
                )),
                "{class}: {}",
                p10.cmd
            );
            assert!(
                !ph.iter()
                    .any(|p| p.cmd.contains("mesh_enroll_groups_from_peer")
                        || names(&t, &p.cmd, "P2P")),
                "{class}: never the founder peer's groups, never P2P"
            );
            for other in [
                "obs",
                "breakglass",
                "core",
                "acme",
                "simple-boundary",
                "network-tap",
                "vendor-gateway",
            ]
            .into_iter()
            .filter(|o| *o != class)
            {
                let not = declared_group_problem(t.path(), "zagros", other, false, suffix).unwrap();
                assert!(
                    not.contains(&format!(
                        "{suffix} is not a group a {other} type may declare"
                    )),
                    "{not}"
                );
            }
            assert!(
                declared_group_problem(t.path(), "zagros", class, false, "INFRA").is_some(),
                "{class}: never the substrate tier"
            );
        }
    }

    /// A vendor-gateway node joins its account's VENDOR-GATEWAY group alone
    /// (ADR 1275 2f), where before it was refused at phase 10 (GB-430). The
    /// class is never delegable and is its own type's: no other type may
    /// declare it, and an overlay's type never does (a reserved tier, 2e). The
    /// same checks as for any declared group: the taxonomy has the class, and a
    /// one-way rule lets PLATFORM-ADMIN reach it at least on SSH.
    #[test]
    fn a_vendor_gateway_node_joins_vendor_gateway_alone() {
        let (class, suffix) = ("vendor-gateway", "VENDOR-GATEWAY");
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0].cmd.contains(&format!(
                    "GB-431: --class {class} declares the NetBird groups {suffix}"
                ))
                && ph[0]
                    .cmd
                    .contains(&format!("the taxonomy of zagros has no {suffix} group")),
            "{}",
            ph[0].cmd
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
            "nothing minted"
        );
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), format!("netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: {suffix}\n    - suffix: PLATFORM-ADMIN\n")).unwrap();
        let matrix = |rule: String| {
            std::fs::write(acl.join("netbird_acl_matrix.yml"), format!("netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {rule}\n")).unwrap()
        };
        // A rule from the class to PLATFORM-ADMIN is not the admin reaching the node.
        matrix(format!("{{name: out, sources: [{suffix}], destinations: [PLATFORM-ADMIN], protocol: all, action: accept, bidirectional: false}}"));
        let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
        assert!(ph[0].n == 1 && ph[0].cmd.contains(&format!("no rule of the rule intents of zagros declares PLATFORM-ADMIN reaching {suffix}")), "{}", ph[0].cmd);
        // A bidirectional SSH rule would let the node open connections to admins' devices.
        matrix(format!("{{name: ssh, sources: [PLATFORM-ADMIN], destinations: [{suffix}], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: true}}"));
        let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
        assert!(
            ph[0].n == 1 && ph[0].cmd.contains("GB-431"),
            "{}",
            ph[0].cmd
        );
        matrix(format!("{{name: ssh, sources: [PLATFORM-ADMIN], destinations: [{suffix}], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}}"));
        let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-43")), "{}", ph[0].cmd);
        let p10 = ph
            .iter()
            .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
            .expect("vendor-gateway enrols");
        assert!(
            p10.cmd.contains(&format!(
                "-e '{{\"mesh_enroll_group_names\":[\"ZG-{suffix}\"]}}'"
            )),
            "{}",
            p10.cmd
        );
        assert!(!ph.iter().any(|p| p.cmd.contains("mesh_enroll_groups_from_peer") || names(&t, &p.cmd, "P2P")), "never the founder peer's groups, never P2P");
        for other in [
            "obs",
            "breakglass",
            "core",
            "simple-boundary",
            "network-tap",
            "first-bite",
            "goat-processors",
        ] {
            let not = declared_group_problem(t.path(), "zagros", other, false, suffix).unwrap();
            assert!(
                not.contains(&format!(
                    "{suffix} is not a group a {other} type may declare"
                )),
                "{not}"
            );
        }
        let not = declared_group_problem(t.path(), "zagros", "acme", true, suffix).unwrap();
        assert!(
            not.contains(&format!("{suffix} is one of goatcore's reserved tiers")),
            "an overlay's type: {not}"
        );
        for other in ["INFRA", "TAP", "SIMPLE-BOUNDARY", "PLATFORM-ADMIN"] {
            assert!(
                declared_group_problem(t.path(), "zagros", class, false, other).is_some(),
                "{other}: not vendor-gateway's"
            );
        }
    }

    /// A goatrope node declares TAP, network-tap's class (ADR 1275 2b as its
    /// amendment reads: goatrope declares TAP while it declares no relay, and
    /// GB-605 refuses one that does), held to the same checks: the taxonomy
    /// has TAP, and a one-way rule lets PLATFORM-ADMIN reach it at least on
    /// SSH. No other type may declare TAP, an overlay's included, and goatrope
    /// declares no other class.
    #[test]
    fn a_goatrope_node_may_declare_tap_and_no_other_class() {
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        assert!(
            declared_group_problem(t.path(), "zagros", "goatrope", false, "TAP")
                .unwrap()
                .contains("the taxonomy of zagros has no TAP group")
        );
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: TAP\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        std::fs::write(acl.join("netbird_acl_matrix.yml"), "netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {name: ssh, sources: [PLATFORM-ADMIN], destinations: [TAP], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}\n").unwrap();
        assert_eq!(
            declared_group_problem(t.path(), "zagros", "goatrope", false, "TAP"),
            None
        );
        assert_eq!(
            declared_group_problem(t.path(), "zagros", "network-tap", false, "TAP"),
            None
        );
        for other in ["first-bite", "obs", "vendor-gateway", "acme"] {
            let not = declared_group_problem(t.path(), "zagros", other, false, "TAP").unwrap();
            assert!(
                not.contains(&format!("TAP is not a group a {other} type may declare"))
                    && not.contains("TAP for network-tap and goatrope only"),
                "{not}"
            );
        }
        assert!(
            declared_group_problem(t.path(), "zagros", "acme", true, "TAP")
                .unwrap()
                .contains("TAP is one of goatcore's reserved tiers")
        );
        for g in ["INFRA", "FIRST-BITE", "SIMPLE-BOUNDARY", "VENDOR-GATEWAY"] {
            assert!(
                declared_group_problem(t.path(), "zagros", "goatrope", false, g)
                    .unwrap()
                    .contains(&format!("{g} is not a group a goatrope type may declare")),
                "{g}"
            );
        }
    }

    /// A scapegoat node joins its account's SCAPEGOAT group alone (ADR 1300),
    /// where before it was refused at phase 1 (GB-430). The class has
    /// VENDOR-GATEWAY's shape: never delegable, its own type's alone, and a
    /// reserved tier no overlay's type declares. The same checks as for any
    /// declared group: the taxonomy has the class, and a one-way rule lets
    /// PLATFORM-ADMIN reach it at least on SSH.
    #[test]
    fn a_scapegoat_node_joins_scapegoat_alone() {
        let (class, suffix) = ("scapegoat", "SCAPEGOAT");
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0].cmd.contains(&format!(
                    "GB-431: --class {class} declares the NetBird groups {suffix}"
                ))
                && ph[0]
                    .cmd
                    .contains(&format!("the taxonomy of zagros has no {suffix} group")),
            "{}",
            ph[0].cmd
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
            "nothing minted"
        );
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), format!("netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: {suffix}\n    - suffix: PLATFORM-ADMIN\n")).unwrap();
        let matrix = |rule: String| {
            std::fs::write(acl.join("netbird_acl_matrix.yml"), format!("netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {rule}\n")).unwrap()
        };
        matrix(format!("{{name: ssh, sources: [PLATFORM-ADMIN], destinations: [{suffix}], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: true}}"));
        let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
        assert!(
            ph[0].n == 1 && ph[0].cmd.contains("GB-431"),
            "a bidirectional rule: {}",
            ph[0].cmd
        );
        matrix(format!("{{name: ssh, sources: [PLATFORM-ADMIN], destinations: [{suffix}], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}}"));
        let ph = plan1(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-43")), "{}", ph[0].cmd);
        let p10 = ph
            .iter()
            .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
            .expect("scapegoat enrols");
        assert!(
            p10.cmd.contains(&format!(
                "-e '{{\"mesh_enroll_group_names\":[\"ZG-{suffix}\"]}}'"
            )),
            "{}",
            p10.cmd
        );
        assert!(!ph.iter().any(|p| p.cmd.contains("mesh_enroll_groups_from_peer") || names(&t, &p.cmd, "P2P")), "never the founder peer's groups, never P2P");
        for other in [
            "obs",
            "breakglass",
            "core",
            "simple-boundary",
            "network-tap",
            "first-bite",
            "goat-processors",
            "vendor-gateway",
            "goatrope",
        ] {
            let not = declared_group_problem(t.path(), "zagros", other, false, suffix).unwrap();
            assert!(
                not.contains(&format!(
                    "{suffix} is not a group a {other} type may declare"
                )),
                "{not}"
            );
        }
        let not = declared_group_problem(t.path(), "zagros", "acme", true, suffix).unwrap();
        assert!(
            not.contains(&format!("{suffix} is one of goatcore's reserved tiers")),
            "an overlay's type: {not}"
        );
        for other in ["INFRA", "VENDOR-GATEWAY", "TAP", "PLATFORM-ADMIN"] {
            assert!(
                declared_group_problem(t.path(), "zagros", class, false, other).is_some(),
                "{other}: not scapegoat's"
            );
        }
    }

    /// A private overlay's type declares a group of its site's own taxonomy
    /// (ADR 1275 2e): only one the site's taxonomy has, never one of
    /// goatcore's reserved tiers, and only where a one-way rule lets
    /// PLATFORM-ADMIN reach it at least on SSH, the checks GB-431 makes of
    /// goatcore's own classes. The same group from a type of goatcore's is
    /// refused, as before.
    #[test]
    fn a_private_overlays_type_declares_a_group_of_its_sites_own_taxonomy() {
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        let overlay = t.path().join("ops/goatbuilder/overlay/targets");
        std::fs::create_dir_all(&overlay).unwrap();
        let declare = |group: &str| {
            std::fs::write(overlay.join("acme-gauge.yaml"), format!("schema: goatbuilder-target/v1\ntype: acme-gauge\nfamilies: [host-class]\nmesh_groups: [{group}]\nphases:\n  - label: the gauge\n    skip: \"nothing to install here\"\n")).unwrap();
        };
        let gate = || plan1(t.path(), &opts("zagros-b", "acme-gauge", "zagros")).unwrap();
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n    - suffix: SENSOR-FEED\n    - suffix: FUSION\n").unwrap();
        let matrix = |rule: &str| {
            std::fs::write(acl.join("netbird_acl_matrix.yml"), format!("netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {rule}\n")).unwrap()
        };
        // A group of the site's own taxonomy, with no rule letting PLATFORM-ADMIN in: refused.
        declare("SENSOR-FEED");
        matrix("{name: out, sources: [SENSOR-FEED], destinations: [INFRA], protocol: all, action: accept, bidirectional: false}");
        let ph = gate();
        assert!(ph[0].n == 1 && ph[0].cmd.contains("GB-431: --class acme-gauge declares the NetBird groups SENSOR-FEED") && ph[0].cmd.contains("no rule of the rule intents of zagros declares PLATFORM-ADMIN reaching SENSOR-FEED"), "{}", ph[0].cmd);
        // With the one-way SSH rule: minted with that group alone.
        matrix("{name: ssh, sources: [PLATFORM-ADMIN], destinations: [SENSOR-FEED, FUSION], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}");
        let ph = gate();
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-43")), "{}", ph[0].cmd);
        let p10 = ph
            .iter()
            .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
            .expect("it enrols");
        assert!(
            p10.cmd
                .contains("-e '{\"mesh_enroll_group_names\":[\"ZG-SENSOR-FEED\"]}'"),
            "{}",
            p10.cmd
        );
        // A group the site's taxonomy lacks: refused.
        declare("SENSOR-TASKING");
        assert!(gate()[0]
            .cmd
            .contains("the taxonomy of zagros has no SENSOR-TASKING group"));
        // A reserved tier, even one the taxonomy has and the rules reach: refused.
        for reserved in RESERVED_GROUPS {
            declare(reserved);
            let ph = gate();
            assert!(
                ph[0].n == 1
                    && ph[0]
                        .cmd
                        .contains(&format!("{reserved} is one of goatcore"))
                    && ph[0].cmd.contains("reserved tiers (INFRA, BREAKGLASS"),
                "{reserved}: {}",
                ph[0].cmd
            );
            assert!(
                !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
                "{reserved}: nothing minted"
            );
        }
        // A tier of people, a person's capability or device, or a holding lane: refused.
        for person in PERSON_TIERS.iter().copied().chain([
            "PROBATION-DEVELOPER",
            "PROBATION-POD",
            "QUARANTINED",
        ]) {
            declare(person);
            let ph = gate();
            assert!(
                ph[0].n == 1
                    && ph[0].cmd.contains(&format!("{person} is a"))
                    && ph[0].cmd.contains("ADR 1275 2e"),
                "{person}: {}",
                ph[0].cmd
            );
            assert!(
                !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
                "{person}: nothing minted"
            );
        }
        // The reserved tiers are exactly the groups goatcore's own types declare.
        let mut own: Vec<&str> = DECLARABLE_GROUPS.iter().map(|(g, _)| *g).collect();
        own.sort_unstable();
        own.dedup();
        let mut reserved = RESERVED_GROUPS.to_vec();
        reserved.sort_unstable();
        assert_eq!(own, reserved);
        // A type of goatcore's declaring the same site group is still refused.
        assert!(
            declared_group_problem(t.path(), "zagros", "obs", false, "SENSOR-FEED")
                .unwrap()
                .contains("is not a group a obs type may declare")
        );
        assert_eq!(
            declared_group_problem(t.path(), "zagros", "acme-gauge", true, "SENSOR-FEED"),
            None
        );
    }

    /// A goat-processors node joins its account's FUSION group and no other
    /// (ADR 1275 2d), where before it was refused at phase 10 (GB-430). The
    /// same checks as for any declared group: the taxonomy has FUSION, and a
    /// rule declares PLATFORM-ADMIN reaching it one way, at least on SSH,
    /// which is how join-node finishes the node in phases 11 to 14. FUSION is
    /// goat-processors' alone: obs, breakglass and an overlay's type may not
    /// declare it.
    #[test]
    fn a_goat_processors_node_joins_fusion_and_no_other_group() {
        let t = joiner_checkout();
        let acl = t.path().join("ops/ansible");
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        let ph = plan1(t.path(), &opts("zagros-b", "goat-processors", "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0]
                    .cmd
                    .contains("GB-431: --class goat-processors declares the NetBird groups FUSION")
                && ph[0]
                    .cmd
                    .contains("the taxonomy of zagros has no FUSION group"),
            "{}",
            ph[0].cmd
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")),
            "nothing minted"
        );
        std::fs::write(acl.join("netbird_acl_taxonomy.yml"), "netbird_acl_taxonomy:\n  zagros:\n    site_prefix: ZG\n    groups:\n    - suffix: INFRA\n    - suffix: FUSION\n    - suffix: PLATFORM-ADMIN\n").unwrap();
        let matrix = |rule: &str| {
            std::fs::write(acl.join("netbird_acl_matrix.yml"), format!("netbird_acl_matrix:\n  zagros:\n    site_prefix: ZG\n    rules:\n    - {rule}\n")).unwrap()
        };
        // A rule whose ports leave out SSH is not the admin reaching the node.
        matrix("{name: web, sources: [PLATFORM-ADMIN], destinations: [FUSION], protocol: tcp, ports: [\"443\"], action: accept, bidirectional: false}");
        let ph = plan1(t.path(), &opts("zagros-b", "goat-processors", "zagros")).unwrap();
        assert!(
            ph[0].n == 1
                && ph[0].cmd.contains(
                    "no rule of the rule intents of zagros declares PLATFORM-ADMIN reaching FUSION"
                ),
            "{}",
            ph[0].cmd
        );
        let admin = "{name: ssh, sources: [PLATFORM-ADMIN], destinations: [FUSION], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}";
        // The admin reaching it is not enough: INFRA must reach it on tcp 22
        // too (ADR 1275 2d), so a site whose FUSION rules narrow that reach is
        // refused before the node changes. A rule whose ports leave out SSH, a
        // drop rule and another tier reaching it do not count.
        for infra in ["", "\n    - {name: web, sources: [INFRA], destinations: [FUSION], protocol: tcp, ports: [\"443\"], action: accept, bidirectional: false}", "\n    - {name: drop, sources: [INFRA], destinations: [FUSION], protocol: tcp, ports: [\"22\"], action: drop, bidirectional: false}", "\n    - {name: dev, sources: [DEVELOPER], destinations: [FUSION], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}"] {
            matrix(&format!("{admin}{infra}"));
            let ph = plan1(t.path(), &opts("zagros-b", "goat-processors", "zagros")).unwrap();
            assert!(ph[0].n == 1 && ph[0].cmd.contains("GB-431: --class goat-processors declares the NetBird groups FUSION") && ph[0].cmd.contains("no rule of the rule intents of zagros lets INFRA reach FUSION on tcp 22"), "{infra}: {}", ph[0].cmd);
            assert!(!ph.iter().any(|p| p.cmd.contains("mesh-enroll-host.yml")), "nothing minted");
        }
        // INFRA on any port, or on SSH (either direction flag: the rule gives
        // INFRA the reach both ways or one), is the reach.
        for infra in ["{name: infra-ssh, sources: [INFRA], destinations: [FUSION], protocol: tcp, ports: [\"22\"], action: accept, bidirectional: false}", "{name: infra-all, sources: [INFRA], destinations: [PLATFORM-ADMIN, FUSION], protocol: all, action: accept, bidirectional: true}"] {
            matrix(&format!("{admin}\n    - {infra}"));
            let ph = plan1(t.path(), &opts("zagros-b", "goat-processors", "zagros")).unwrap();
            assert!(!ph.iter().any(|p| p.cmd.contains("GB-43")), "{infra}: {}", ph[0].cmd);
            assert!(ph.iter().any(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml")), "{infra}: enrols");
        }
        let ph = plan1(t.path(), &opts("zagros-b", "goat-processors", "zagros")).unwrap();
        let p10 = ph
            .iter()
            .find(|p| p.n == 10 && p.cmd.contains("mesh-enroll-host.yml"))
            .expect("goat-processors enrols");
        assert!(
            p10.cmd
                .contains("-e '{\"mesh_enroll_group_names\":[\"ZG-FUSION\"]}'"),
            "{}",
            p10.cmd
        );
        assert!(!ph.iter().any(|p| p.cmd.contains("mesh_enroll_groups_from_peer") || names(&t, &p.cmd, "P2P")), "never the founder peer's groups, never P2P");
        for other in ["obs", "breakglass", "core", "acme"] {
            let not = declared_group_problem(t.path(), "zagros", other, false, "FUSION").unwrap();
            assert!(
                not.contains(&format!("FUSION is not a group a {other} type may declare")),
                "{not}"
            );
        }
        assert!(
            declared_group_problem(t.path(), "zagros", "goat-processors", false, "INFRA").is_some(),
            "never the substrate tier"
        );
        assert!(declared_group_problem(
            t.path(),
            "zagros",
            "goat-processors",
            false,
            "PLATFORM-ADMIN"
        )
        .is_some());
    }

    /// An obs machine at a joining site sits in its own group, not under the
    /// site's, so the site facts its plays read must resolve for it: each
    /// missing one is named in one refusal (GB-454), before anything runs. A
    /// founder site's obs host (standup's obs leg) and other classes are not
    /// judged, and a value from the machine's own host_vars counts.
    #[test]
    fn an_obs_machine_at_a_joining_site_needs_the_site_facts_its_plays_read() {
        let t = joiner_checkout();
        let targets = targets::load(t.path()).unwrap();
        let obs = targets.require("obs").unwrap();
        let ogv = t.path().join("ops/ansible/group_vars/zagros_b_obs_hosts");
        std::fs::create_dir_all(&ogv).unwrap();
        std::fs::write(
            ogv.join("vars.yml"),
            "obs_scrape_targets:\n  - {name: core, addr: \"192.0.2.10:9100\", job: node}\n",
        )
        .unwrap();
        let err = obs_site_facts(t.path(), obs, &opts("zagros-b", "obs", "zagros")).unwrap_err();
        assert_eq!(
            err.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-454")
        );
        let e = err.to_string();
        assert!(
            e.contains("node-x, an obs machine at the joining site zagros-b"),
            "{e}"
        );
        for k in OBS_SITE_FACTS {
            assert!(e.contains(k), "{k} named: {e}");
        }
        // The LUKS play checks each entry's own passphrase, so no variable name
        // or router_role is a site fact the machine must carry.
        assert!(
            !e.contains("luks_passphrase_envvar") && !e.contains("router_role"),
            "{e}"
        );
        assert!(e.contains("group_vars/zagros_b_obs_hosts"), "{e}");
        // Five in the group, the sixth in the machine's own host_vars: nothing missing.
        std::fs::write(
            ogv.join("vars.yml"),
            "obs_scrape_targets:\n  - {name: core, addr: \"192.0.2.10:9100\", job: node}\nnetbird_version: \"0.75.1\"\nmesh_enrollment_url: \"https://netbird.example.net:443\"\nsite_enrollment_dns: netbird.example.net\njoin_founder_site: zagros\nsite_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        let e = obs_site_facts(t.path(), obs, &opts("zagros-b", "obs", "zagros"))
            .unwrap_err()
            .to_string();
        assert!(
            e.contains("does not resolve site_id:"),
            "only the one left: {e}"
        );
        std::fs::create_dir_all(t.path().join("ops/ansible/host_vars")).unwrap();
        std::fs::write(
            t.path().join("ops/ansible/host_vars/node-x.yml"),
            "site_id: zagros-b\n",
        )
        .unwrap();
        obs_site_facts(t.path(), obs, &opts("zagros-b", "obs", "zagros")).unwrap();
        // An empty value is not a value.
        std::fs::write(
            t.path().join("ops/ansible/host_vars/node-x.yml"),
            "site_id: \"\"\n",
        )
        .unwrap();
        assert!(
            obs_site_facts(t.path(), obs, &opts("zagros-b", "obs", "zagros"))
                .unwrap_err()
                .to_string()
                .contains("site_id")
        );
        // Not judged: a core at the same site, and an obs host at a founder site.
        let core = targets.require("core").unwrap();
        obs_site_facts(t.path(), core, &opts("zagros-b", "core", "zagros")).unwrap();
        obs_site_facts(t.path(), obs, &opts("zagros", "obs", "zagros")).unwrap();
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

    /// A network-jump machine's phase 13 mints its SPIRE join token for
    /// spire_trust_domain, which the spire role derives from site_id and
    /// site_dns_zone read for the machine itself; its group is not the site's,
    /// so it takes neither from there. A run that reaches phase 13 is refused
    /// at its first phase (GB-589), naming each one it does not resolve, unless
    /// the machine resolves spire_trust_domain itself.
    #[test]
    fn a_network_jump_machine_needs_its_spire_trust_domain_before_any_phase() {
        let t = joiner_checkout();
        let targets = targets::load(t.path()).unwrap();
        let nj = targets.require("network-jump").unwrap();
        let g = t
            .path()
            .join("ops/ansible/group_vars/zagros_network_jump_hosts");
        std::fs::create_dir_all(&g).unwrap();
        std::fs::write(g.join("vars.yml"), "site_id: zagros\n").unwrap();
        let o = opts("zagros", "network-jump", "zagros");
        let e = spire_trust_domain_facts(t.path(), nj, &o)
            .unwrap()
            .expect("refused");
        assert!(
            e.starts_with(
                "GB-589: node-x, a network-jump machine at zagros, does not resolve site_dns_zone"
            ),
            "{e}"
        );
        assert!(
            !e.contains("site_id,") && e.contains("group_vars/zagros_network_jump_hosts/vars.yml"),
            "{e}"
        );
        assert!(e.contains("spire_trust_domain"), "names the other way: {e}");
        std::fs::write(g.join("vars.yml"), "herd_connector_image: x\n").unwrap();
        let e = spire_trust_domain_facts(t.path(), nj, &o)
            .unwrap()
            .expect("refused");
        assert!(
            e.contains("does not resolve site_id, site_dns_zone"),
            "both named at once: {e}"
        );
        std::fs::write(
            g.join("vars.yml"),
            "site_id: zagros\nsite_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        assert_eq!(spire_trust_domain_facts(t.path(), nj, &o).unwrap(), None);
        std::fs::write(
            g.join("vars.yml"),
            "spire_trust_domain: zagros.zagros.example.org\n",
        )
        .unwrap();
        assert_eq!(spire_trust_domain_facts(t.path(), nj, &o).unwrap(), None);
        // Not judged: a run that does not reach phase 13, and a class with no SPIRE agent.
        std::fs::write(g.join("vars.yml"), "site_id: zagros\n").unwrap();
        assert_eq!(
            spire_trust_domain_facts(
                t.path(),
                nj,
                &Options {
                    to: 12,
                    ..opts("zagros", "network-jump", "zagros")
                }
            )
            .unwrap(),
            None
        );
        assert_eq!(
            spire_trust_domain_facts(
                t.path(),
                nj,
                &Options {
                    from: 14,
                    ..opts("zagros", "network-jump", "zagros")
                }
            )
            .unwrap(),
            None
        );
        assert!(spire_trust_domain_facts(
            t.path(),
            nj,
            &Options {
                from: 13,
                to: 13,
                ..opts("zagros", "network-jump", "zagros")
            }
        )
        .unwrap()
        .is_some());
        let bg = targets.require("breakglass").unwrap();
        assert_eq!(
            spire_trust_domain_facts(t.path(), bg, &opts("zagros", "breakglass", "zagros"))
                .unwrap(),
            None
        );
    }

    /// NetBird's SSH client configuration on the operator machine makes every
    /// ssh to a covered peer run `netbird ssh detect`, a bare connection to its
    /// port 22; join-node and doctor --target warn, naming the file and the one
    /// command, and go on.
    #[test]
    fn netbird_ssh_detect_on_the_operator_machine_is_a_warning_naming_the_fix() {
        let conf = "# NetBird SSH client configuration\n# Generated automatically - do not edit manually\n\nMatch host \"100.64.77.58,mgmt-zagros-01.netbird.selfhosted,mgmt-zagros-01,100.64.59.217,beta-phone-1.netbird.selfhosted,beta-phone-1\" exec \"/usr/bin/netbird ssh detect %h %p\"\n    PreferredAuthentications password,publickey,keyboard-interactive\n    ProxyCommand /usr/bin/netbird ssh proxy %h %p\n";
        assert!(netbird_ssh_detect_covers(conf, "beta-phone-1", &[]));
        assert!(
            netbird_ssh_detect_covers(conf, "node-x", &["100.64.59.217"]),
            "by its address"
        );
        assert!(
            !netbird_ssh_detect_covers(conf, "beta-phone", &[]),
            "a name is matched whole"
        );
        assert!(!netbird_ssh_detect_covers(conf, "node-x", &["192.0.2.9"]));
        assert!(
            !netbird_ssh_detect_covers("# NetBird SSH client configuration\n", "beta-phone-1", &[]),
            "no Match block: SSH config management is off"
        );
        assert!(
            !netbird_ssh_detect_covers(
                "Match host \"beta-phone-1\" exec \"/bin/true\"\n",
                "beta-phone-1",
                &[]
            ),
            "another Match exec is not NetBird's detection"
        );
        let w = operator_ssh_warning_from(conf, "beta-phone-1", &[]).expect("a warning");
        assert!(w.ok && w.name == "operator-ssh" && w.detail.starts_with("warning: /etc/ssh/ssh_config.d/99-netbird.conf makes every ssh from this machine to beta-phone-1"), "{}", w.detail);
        assert_eq!(
            w.fix.as_deref(),
            Some("sudo netbird service reconfigure --service-env NB_DISABLE_SSH_CONFIG=true")
        );
        assert!(operator_ssh_warning_from("", "beta-phone-1", &[]).is_none());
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

    /// Phase 9's preflight verifies the management against the goatnet's root
    /// where the site serves the goatnet's own certificates: the root reaches
    /// the preflight alone, as an exported PEM; an ACME site, or a checkout
    /// with no root, sends none.
    #[test]
    fn phase_9_gives_the_preflight_the_goatnets_root_on_a_lan_site() {
        let t = joiner_checkout();
        let p9 = |t: &tempfile::TempDir| {
            plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap()
                .into_iter()
                .find(|p| p.n == 9 && p.cmd.contains("preflight-enrollment.sh"))
                .unwrap()
                .cmd
        };
        assert!(
            !p9(&t).contains("NETBIRD_MANAGEMENT_CA_PEM"),
            "no root in the checkout: none sent"
        );
        let ca = t.path().join("ops/enrollment/ca/zagros");
        std::fs::create_dir_all(&ca).unwrap();
        std::fs::write(ca.join("root-cert.pem"), "-----BEGIN CERTIFICATE-----\n").unwrap();
        let cmd = p9(&t);
        assert!(
            cmd.contains("printf 'export NETBIRD_MANAGEMENT_CA_PEM=%q\\n' \"$(cat '")
                && cmd.contains("/ops/enrollment/ca/zagros/root-cert.pem')\"; cat '"),
            "{cmd}"
        );
        let vars = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        let text = std::fs::read_to_string(&vars).unwrap();
        std::fs::write(&vars, format!("{text}dashboard_cert_delivery_mode: acme\n")).unwrap();
        assert!(
            !p9(&t).contains("NETBIRD_MANAGEMENT_CA_PEM"),
            "an ACME site sends none"
        );
    }

    /// A joiner of a LAN founder enrols at the founder's name (netbird.<zone>),
    /// which the founder's LAN zone answers and the joiner's machine does not
    /// yet ask: phase 9's preflight found the name unreachable (000). Phase 9
    /// writes it into the node's hosts file from the founder's zone file, before
    /// the preflight. A founder with no LAN zone in the checkout gets no step.
    #[test]
    fn phase_9_writes_a_lan_founders_enrolment_name_before_the_preflight() {
        let t = joiner_checkout();
        let ph =
            |t: &tempfile::TempDir| plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let hosts_step = |phases: &[Phase]| {
            phases
                .iter()
                .position(|p| p.n == 9 && p.cmd.contains("/etc/hosts"))
        };
        assert_eq!(
            hosts_step(&ph(&t)),
            None,
            "no LAN zone of the founder: no step"
        );
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_hosts/vars.yml"),
            "lan_dns_zone: example.net\n",
        )
        .unwrap();
        let dns = t.path().join("ops/dns/zagros");
        std::fs::create_dir_all(&dns).unwrap();
        std::fs::write(dns.join("example.net.hosts"), "# the zone\n192.0.2.10    mgmt-zagros-01.example.net\n192.0.2.10    netbird.example.net\n").unwrap();
        let phases = ph(&t);
        let at = hosts_step(&phases).expect("a hosts step at phase 9");
        let pre = phases
            .iter()
            .position(|p| p.n == 9 && p.cmd.contains("preflight-enrollment.sh"))
            .unwrap();
        assert!(at < pre, "before the preflight");
        let cmd = &phases[at].cmd;
        assert_eq!(phases[at].kind, "T");
        assert!(
            cmd.contains(
                "192.0.2.10 netbird.example.net  # join-node: the enrolment name of zagros"
            ),
            "{cmd}"
        );
        assert!(
            cmd.contains("sudo cp") && cmd.contains("getent hosts"),
            "{cmd}"
        );
        // The name the step writes is the one the preflight checks.
        assert!(
            phases[pre].cmd.contains("https://netbird.example.net"),
            "{}",
            phases[pre].cmd
        );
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

    /// Gate row H2: only phase 1 is a person's step. Phase 9 sends no setup
    /// key; phase 10 mints it where the NetBird database is (the founder's
    /// first host for a joiner, the site's own for a founder), enrols the node,
    /// proves the kernel ACL plane, and records the mesh address, the core
    /// pair's for a core node and only the mesh inventory line for another class.
    /// Phase 0 comes before phase 1 in every plan: a read-only GATE that
    /// runs join-readiness.py for the site and node, over the run's own
    /// transport, and names no site but the one given (its secrets come from
    /// the site's configuration); a joining core's phase 0 then warns about
    /// Spock peers that do not answer. Phases 1 to 15 keep their numbers.
    #[test]
    fn phase_0_reads_the_goatnet_before_phase_1_and_keeps_the_numbering() {
        let t = joiner_checkout();
        for (class, via) in [("core", "mesh"), ("core", "door"), ("obs", "mesh")] {
            let ph = plan(
                t.path(),
                &Options {
                    via,
                    ..opts("zagros-b", class, "zagros")
                },
            )
            .unwrap();
            let first = &ph[0];
            assert_eq!(
                (first.n, first.kind),
                (0, "GATE"),
                "{class}/{via}: {}",
                first.label
            );
            assert!(
                first
                    .cmd
                    .contains("/ops/scripts/join-readiness.py' zagros-b --node node-x --converge "),
                "{}",
                first.cmd
            );
            assert!(
                first
                    .cmd
                    .contains("ansible-preflight.sh -i inventory/mgmt-hosts.ini"),
                "{}",
                first.cmd
            );
            let over = if via == "door" {
                "inventory/doors-groupvars.ini"
            } else {
                "inventory/mgmt-hosts-mesh.ini"
            };
            assert!(first.cmd.contains(over), "{via}: {}", first.cmd);
            assert!(
                first.writes.is_empty(),
                "phase 0 writes nothing in the checkout"
            );
            // A joining core also hears which Spock peers do not answer, in phase 0.
            let zero = if class == "core" { 2 } else { 1 };
            assert_eq!(
                ph.iter().filter(|p| p.n == 0).count(),
                zero,
                "{class}/{via}"
            );
            assert!(ph[zero].n >= 1);
            assert_eq!(ph.iter().map(|p| p.n).max(), Some(15));
        }
    }

    /// GBI-48: phase 10 mints a joiner node's setup key on the founder's
    /// first host, whatever the node's class, so phase 0 pings that host over
    /// the run's own transport and stops before phase 1 when it does not
    /// answer (GB-518). A run that ends before phase 10 does not need it, and
    /// a founder's own node mints at home.
    #[test]
    fn phase_0_checks_the_founders_mint_host_for_every_joiner_class() {
        let t = joiner_checkout();
        for (class, via) in [
            ("core", "mesh"),
            ("core", "door"),
            ("obs", "mesh"),
            ("obs", "door"),
        ] {
            let ph = plan(
                t.path(),
                &Options {
                    via,
                    ..opts("zagros-b", class, "zagros")
                },
            )
            .unwrap();
            assert!(
                ph[0].cmd.contains(" --mint-group zagros_hosts --play "),
                "{class}/{via}: {}",
                ph[0].cmd
            );
            assert!(
                ph[0].label.contains("first host of zagros_hosts")
                    && ph[0].label.contains("GB-518"),
                "{}",
                ph[0].label
            );
            let short = plan(
                t.path(),
                &Options {
                    via,
                    to: 9,
                    ..opts("zagros-b", class, "zagros")
                },
            )
            .unwrap();
            assert!(
                !short[0].cmd.contains("--mint-group"),
                "a run that stops before phase 10 mints nothing: {}",
                short[0].cmd
            );
        }
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        let ph = plan(t.path(), &opts("zagros", "core", "zagros")).unwrap();
        assert!(!ph[0].cmd.contains("--mint-group"), "{}", ph[0].cmd);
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

    /// A value a site's vars.yml or the project's goatbuilder.yaml declares
    /// reaches the phases as written, never as shell: every planned command
    /// runs through bash, with a hostile founder site, enrolment name, SSH user
    /// and AWS profile and stand-ins for every program it starts, and nothing
    /// the values hold is executed. The stand-ins record what they were given,
    /// and the founder reaches the signal-federation gate as written.
    #[test]
    fn declared_values_reach_join_node_phases_without_shell_interpolation() {
        let t = tempfile::tempdir().unwrap();
        let root = t.path();
        let marker = root.join("pwned");
        let m = marker.display().to_string();
        assert!(!m.contains(char::is_whitespace), "{m}");
        let founder = format!("za$(touch${{IFS}}{m})b`touch${{IFS}}{m}`");
        let repo = root.join("repo");
        let gv = repo.join("ops/ansible/group_vars/zagros_b_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(
            gv.join("vars.yml"),
            format!("goatnet_founder: false\njoin_founder_site: {founder}\nsite_enrollment_dns: e$(touch${{IFS}}{m})x\nsite_dns_zone: zagros.example.org\ngrant_keyd_standby: true\n"),
        )
        .unwrap();
        // The founder's management name, hostile too (GB-497).
        let fgv = repo
            .join("ops/ansible/group_vars")
            .join(format!("{}_hosts", founder.replace('-', "_")));
        std::fs::create_dir_all(&fgv).unwrap();
        std::fs::write(
            fgv.join("mgmt.yml"),
            format!("public_mgmt_fqdn: \"n$(touch${{IFS}}{m})x\"\n"),
        )
        .unwrap();
        std::fs::create_dir_all(repo.join("ops/goatbuilder")).unwrap();
        std::fs::write(
            repo.join("ops/goatbuilder/goatbuilder.yaml"),
            format!("deploy:\n  ssh_user: \"u$(touch${{IFS}}{m})\"\n  aws_profile: \"p$(touch${{IFS}}{m})\"\n"),
        )
        .unwrap();
        // Stand-ins for every program the phases start, each recording its argv.
        let log = root.join("argv.log");
        let stub = format!("#!/bin/sh\nfor a; do printf '%s\\n' \"$a\"; done >> '{}'\nprintf -- '--\\n' >> '{}'\nexit 0\n", log.display(), log.display());
        let bin = root.join("bin");
        std::fs::create_dir_all(&bin).unwrap();
        let exe = |p: &Path| crate::test_support::executable(p, &stub);
        for b in [
            "python3",
            "ansible-playbook",
            "ansible",
            "go",
            "netbird",
            "sudo",
        ] {
            exe(&bin.join(b));
        }
        // ssh runs what it is piped (`... | ssh <node> 'bash -s'`) as the node would.
        let ssh = bin.join("ssh");
        crate::test_support::executable(&ssh, &format!("#!/bin/sh\nfor a; do printf '%s\\n' \"$a\"; done >> '{}'\nfor a; do [ \"$a\" = 'bash -s' ] && exec bash -s; done\nexit 0\n", log.display()));
        for s in [
            "ops/scripts/with-aws",
            "ops/scripts/ansible-preflight.sh",
            "ops/scripts/seed-ssh-key.sh",
            "ops/scripts/door-open.sh",
            "ops/scripts/phone-node-provision.sh",
            "ops/scripts/phone-node-ssh.sh",
            "ops/scripts/join-node-reach.sh",
        ] {
            exe(&repo.join(s));
        }
        std::fs::write(repo.join("ops/preflight-enrollment.sh"), "true\n").unwrap();
        // The site's leaf-cert manifest, which the certificate steps read.
        std::fs::create_dir_all(repo.join("ops/enrollment/manifests")).unwrap();
        std::fs::write(repo.join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n").unwrap();
        exe(&repo.join("ops/scripts/mint-site-certs.sh"));
        // The goatnet's mesh zone, which the joiner's mesh DNS step serves.
        std::fs::create_dir_all(repo.join("ops/dns/zagros")).unwrap();
        std::fs::write(
            repo.join("ops/dns/zagros/mesh-hosts"),
            "100.127.0.1 isitup.zagros.zagros.example.org\n",
        )
        .unwrap();
        std::fs::create_dir_all(repo.join("ops/ansible/inventory")).unwrap();
        let path = format!("{}:/usr/bin:/bin", bin.display());
        let mut ran = 0;
        for (class, vias) in [
            ("core", &["mesh", "door"][..]),
            ("obs", &["mesh", "door"]),
            ("phone", &["usb"]),
            ("phone-peer", &["usb"]),
        ] {
            for via in vias.iter().copied() {
                let o = Options {
                    ack: "",
                    env: "zagros",
                    site: "zagros-b",
                    node: "node-x",
                    class,
                    address: (via != "usb").then_some("192.0.2.30"),
                    pass_var: None,
                    via,
                    from: 1,
                    to: 15,
                    dry_run: true,
                    parallel: false,
                    graph: crate::standup::GraphView::Main,
                    bundle: None,
                };
                for ph in plan(&repo, &o)
                    .unwrap()
                    .into_iter()
                    .filter(|p| p.kind != "MANUAL")
                {
                    let out = Command::new("bash")
                        .args(["-c", &ph.cmd])
                        .current_dir(&repo)
                        .env("PATH", &path)
                        .env("HOME", root)
                        .output()
                        .unwrap();
                    let _ = out;
                    ran += 1;
                    assert!(
                        !marker.exists(),
                        "phase {} ({}) ran a declared value as shell: {}",
                        ph.n,
                        ph.label,
                        ph.cmd
                    );
                }
            }
        }
        assert!(ran > 20, "{ran} commands");
        let argv = std::fs::read_to_string(&log).unwrap_or_default();
        assert!(
            argv.lines().any(|l| l == founder),
            "the founder reaches the gate as written:\n{argv}"
        );
    }

    /// Gate rows H3 to H5, the plan of a phone node over USB. Phase 1 is
    /// attaching the phone and is the one manual step; phase 2 prepares the VM
    /// and then gates on its integrity checks, and reads no password; the
    /// config preflight judges the site with the class's declarations at
    /// phases 3, 7 and 12; the node is in the site's core group and converges
    /// as a core joiner; until phase 12 ssh names the configuration the run
    /// wrote and the plays its inventory line, after the goatnet's own; from
    /// phase 12 the plays use the mesh inventories alone.
    #[test]
    fn a_phone_node_is_prepared_checked_and_reached_over_usb_until_enrolled() {
        let t = joiner_checkout();
        let o = Options {
            via: "usb",
            ..opts("zagros-b", "phone", "zagros")
        };
        let ph = plan1(t.path(), &o).unwrap();
        let base = usb_base(t.path(), "zagros-b", "node-x");
        assert_eq!(ph.iter().filter(|p| p.kind == "MANUAL").count(), 0);
        assert!(
            ph[0].kind == "GATE"
                && ph[0].label.contains("the phone answers over USB")
                && ph[0].cmd.ends_with("/ops/scripts/join-node-reach.sh' usb"),
            "{}",
            ph[0].cmd
        );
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
            ph.iter()
                .all(|p| !p.cmd.contains("seed-ssh-key.sh") && !p.cmd.contains("_NODE_PASS")),
            "a phone node reads no first-login password"
        );
        for n in [3, 7, 12] {
            let gate = &ph.iter().find(|p| p.n == n).unwrap().cmd;
            assert!(
                gate.contains("standup-config-preflight.py' zagros_b_hosts --class phone"),
                "phase {n}: {gate}"
            );
        }
        // A core joiner's converge, in the site's core group.
        assert_eq!(
            ph.iter()
                .filter(|p| p.label.contains("[core, joiner]")
                    && p.kind != "GATE"
                    && !p.cmd.contains("spock-drift-watch.yml"))
                .count(),
            7
        );
        assert_eq!(
            ph.iter()
                .filter(|p| p.cmd.contains("spock-drift-watch.yml"))
                .count(),
            2,
            "drift-watch at the founder and the node"
        );
        assert_eq!(
            ph.iter()
                .filter(|p| p.cmd.contains("spock-seed-current-check.yml"))
                .count(),
            2,
            "a phone joiner's seed is checked too"
        );
        assert_eq!(
            targets::load(t.path())
                .unwrap()
                .require("phone")
                .unwrap()
                .group("zagros-b"),
            "zagros_b_hosts"
        );
        let ssh = format!("ssh -F '{base}.ssh' <deploy.ssh_user>@node-x ");
        let usb_inv = format!(
            "-i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini -i '{base}.ini' "
        );
        for p in ph
            .iter()
            .filter(|p| (4..=11).contains(&p.n) && p.kind != "T" || p.n == 4)
        {
            if p.cmd.contains("ansible-preflight.sh") {
                assert!(p.cmd.contains(&usb_inv), "phase {}: {}", p.n, p.cmd);
            } else if p.cmd.contains("ssh ") {
                assert!(p.cmd.contains(&ssh), "phase {}: {}", p.n, p.cmd);
            }
        }
        assert!(
            ph.iter().filter(|p| p.cmd.contains(&ssh)).count() >= 3,
            "phases 4, 9 and 10 reach the node over USB"
        );
        for p in ph.iter().filter(|p| p.n >= 12) {
            assert!(
                !p.cmd.contains("-usb."),
                "phase {} is after enrolment: {}",
                p.n,
                p.cmd
            );
        }
        let p14 = ph.iter().find(|p| p.n == 14).unwrap();
        assert!(p14.cmd.contains("inventory-hosts.py zagros_b_hosts --inventory inventory/mgmt-hosts-mesh.ini --ssh-target --user <deploy.ssh_user> --host node-x") && p14.cmd.contains("ssh \"$t\" 'sudo systemctl unmask"), "{}", p14.cmd);
        // Every other class and transport plans as before: no phone script, no USB file.
        for class in ["core", "obs"] {
            for via in ["mesh", "door"] {
                let ph = plan1(
                    t.path(),
                    &Options {
                        via,
                        ..opts("zagros-b", class, "zagros")
                    },
                )
                .unwrap();
                assert!(
                    ph.iter().all(|p| !p.cmd.contains("phone-node-")
                        && !p.cmd.contains("-usb.")
                        && !p.cmd.contains("--class phone")),
                    "{class} {via}"
                );
            }
        }
    }

    /// A phone node and the USB transport are taken together, a node on a USB
    /// cable takes no --address, and a phone node joins: a site that is not a
    /// joiner is refused (GB-301). Each is refused before any phase is planned.
    #[test]
    fn a_phone_node_is_refused_without_usb_with_an_address_or_at_a_founder() {
        let t = joiner_checkout();
        let refusal = |o: &Options| {
            execute(t.path(), o)
                .err()
                .map(|e| e.to_string())
                .unwrap_or_default()
        };
        assert!(
            refusal(&opts("zagros-b", "phone", "zagros")).contains("--class phone with --via mesh")
        );
        assert!(refusal(&Options {
            via: "usb",
            ..opts("zagros-b", "core", "zagros")
        })
        .contains("--class core with --via usb"));
        assert!(refusal(&Options {
            via: "usb",
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "phone", "zagros")
        })
        .contains("a phone node has no LAN address"));
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        let founder = refusal(&Options {
            via: "usb",
            ..opts("zagros", "phone", "zagros")
        });
        assert!(
            founder.contains("GB-301") || founder.contains("a phone node joins a goatnet"),
            "{founder}"
        );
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

    /// A phone peer is taken with the USB transport and no --address, as a
    /// phone node is; unlike a phone node it is not a site's core, so a
    /// founder site is not refused for it (GB-301 is the full member's).
    #[test]
    fn a_phone_peer_is_refused_without_usb_or_with_an_address_and_not_at_a_founder() {
        let t = joiner_checkout();
        let refusal = |o: &Options| {
            execute(t.path(), o)
                .err()
                .map(|e| e.to_string())
                .unwrap_or_default()
        };
        assert!(refusal(&opts("zagros-b", "phone-peer", "zagros"))
            .contains("--class phone-peer with --via mesh"));
        assert!(refusal(&Options {
            via: "usb",
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "phone-peer", "zagros")
        })
        .contains("a phone node has no LAN address"));
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        let founder = refusal(&Options {
            via: "usb",
            ..opts("zagros", "phone-peer", "zagros")
        });
        assert!(!founder.contains("GB-301"), "{founder}");
    }

    /// A run without --address is refused with GB-242 only when a phase in
    /// its range reaches the node at its LAN address: phases 1 to 11, and
    /// phase 14 through the env door. From phase 12 on over the mesh the node
    /// is reached at its mesh address, so a resume there needs no --address.
    #[test]
    fn a_run_from_phase_12_over_the_mesh_is_not_asked_for_an_address() {
        let t = joiner_checkout();
        let code = |o: &Options| {
            execute(t.path(), o).err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), e.to_string()))
            })
        };
        let run = |from, via| Options {
            dry_run: false,
            from,
            to: 15,
            via,
            ..opts("zagros-b", "core", "zagros")
        };
        // No SSH user is declared, so a run that passes the address check
        // stops at GB-251, before any host.
        let (c, msg) = code(&run(12, "mesh")).expect("refused before any host");
        assert_eq!(
            c, "GB-251",
            "a resume from 12 over the mesh is not asked for --address: {msg}"
        );
        let gb = t.path().join("ops/goatbuilder");
        std::fs::create_dir_all(&gb).unwrap();
        std::fs::write(gb.join("goatbuilder.yaml"), "deploy:\n  ssh_user: ops\n").unwrap();
        let (c, msg) = code(&run(1, "mesh")).expect("phase 1 reaches the LAN address");
        assert_eq!(c, "GB-242", "{msg}");
        assert!(msg.contains("phase 1 ("), "{msg}");
        let (c, msg) =
            code(&run(12, "door")).expect("through the door phase 14 reaches the LAN address");
        assert_eq!(c, "GB-242", "{msg}");
        assert!(msg.contains("phase 14 ("), "{msg}");
    }

    /// One line per service the site does not run yet: its name, a dash, and the
    /// model's reason verbatim. A checkout with no model gets one `not read`
    /// line under the heading, naming the missing script, and no list.
    #[test]
    fn what_the_site_does_not_run_reads_as_the_models_reason() {
        assert_eq!(
            not_run_line("isitup", "`isitup_enabled` is false in group_vars"),
            "isitup \u{2014} `isitup_enabled` is false in group_vars"
        );
        let t = tempfile::tempdir().unwrap();
        let rows = not_run(t.path(), &opts("zagros-b", "core", "zagros"), None);
        assert_eq!(
            rows.len(),
            2,
            "{:?}",
            rows.iter().map(|r| &r.detail).collect::<Vec<_>>()
        );
        assert_eq!(rows[0].name, "not-run-heading");
        assert!(
            rows[0]
                .detail
                .starts_with("What zagros-b does not run yet:")
                && rows[0]
                    .detail
                    .contains("ops/goatbuilder/endstate/endstate.py model zagros-b"),
            "{}",
            rows[0].detail
        );
        assert_eq!(rows[1].name, "not-run");
        assert_eq!(rows[1].detail, "not read: ops/goatbuilder/endstate/endstate.py is not in this checkout; this list of what the site does not run yet is left out");
        assert!(
            rows.iter().all(|r| r.ok),
            "a missing list is a stated line, not a refusal"
        );
    }

    /// A gap names what closes it: its gate rows, or, when no gate row does,
    /// the decision it waits on (a site's own SPIRE server: ADR 1164).
    #[test]
    fn a_gap_names_its_gate_row_or_the_decision_it_waits_on() {
        let t = tempfile::tempdir().unwrap();
        let d = t.path().join("ops/goatbuilder/endstate");
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("endstate.py"), "import json\nprint(json.dumps({'services': {'portal': {'present': True, 'gap': {'row': 'I1, I4', 'why': 'w1'}}, 'spire': {'present': True, 'gap': {'row': '', 'why': 'w2', 'decision': 'ADR 1164'}}}}))\n").unwrap();
        let rows: Vec<String> = not_run(t.path(), &opts("zagros-b", "core", "zagros"), None)
            .into_iter()
            .filter(|r| r.name == "not-run")
            .map(|r| r.detail)
            .collect();
        assert_eq!(
            rows,
            vec![
                "portal \u{2014} declared, not yet built at this site: w1 (gate row I1, I4)"
                    .to_string(),
                "spire \u{2014} declared, not yet built at this site: w2 (ADR 1164)".to_string(),
            ]
        );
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
        let source = include_str!("joinnode.rs");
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

    /// In island mode (`inter_site_spock_topology: explicit`) a joiner's own
    /// Spock wiring checks a reverse subscription on every peer
    /// its `inter_site_spock_peers` names, but phase 13 mirrored only on the
    /// founder, so the wiring failed at the first other peer. Each other peer
    /// it names now gets the same mirror, after the founder's and before the
    /// joiner's wiring runs again; a joiner that names no other peer gets none.
    #[test]
    fn in_island_mode_every_peer_a_joiner_names_gets_the_mirror() {
        let t = joiner_checkout();
        let vars = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        let base = std::fs::read_to_string(&vars).unwrap();
        std::fs::write(&vars, format!("{base}inter_site_spock_topology: explicit\ninter_site_spock_peers:\n  - zagros\n  - zagros-b\n  - gamma-c\n")).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.n == 13 && p.label.contains(needle))
        };
        let founder = at("the founder-side mirror on zagros_hosts").expect("the founder's mirror");
        let peer = at("the peer-side mirror on gamma_c_hosts").expect("the other peer's mirror");
        let again = at("the joiner's Spock wiring again").expect("the joiner's wiring");
        assert!(
            founder < peer && peer < again,
            "both mirrors come before the joiner's wiring asserts them"
        );
        // A peer besides the founder that does not answer ends its mirror and its
        // drift-watch as owed; the founder's must run.
        assert!(ph[peer].cmd.contains("spock-mesh-wire.yml --limit gamma_c_hosts -e '{\"inter_site_spock_peers\":[\"zagros-b\"],\"ory_spock_reconcile_history\":false,\"spock_peer_owed_if_down\":true}'"), "{}", ph[peer].cmd);
        assert!(
            !ph[founder].cmd.contains("spock_peer_owed_if_down"),
            "{}",
            ph[founder].cmd
        );
        let watch = |g: &str| {
            ph.iter()
                .find(|p| {
                    p.cmd
                        .contains(&format!("spock-drift-watch.yml --limit {g}"))
                })
                .map(|p| p.cmd.clone())
                .unwrap()
        };
        assert!(
            watch("gamma_c_hosts").ends_with(
                "spock-drift-watch.yml --limit gamma_c_hosts -e spock_peer_owed_if_down=true"
            ),
            "{}",
            watch("gamma_c_hosts")
        );
        assert!(
            watch("zagros_hosts").ends_with("spock-drift-watch.yml --limit zagros_hosts"),
            "{}",
            watch("zagros_hosts")
        );
        assert_eq!(
            ph.iter()
                .filter(|p| p.label.contains("peer-side mirror"))
                .count(),
            1,
            "the founder and the joiner itself are not mirrored again"
        );

        std::fs::write(&vars, &base).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            !ph.iter().any(|p| p.label.contains("peer-side mirror")),
            "no explicit topology: the founder's mirror alone"
        );
    }

    /// A checkout with one founder and one joiner site, for the plan tests
    /// that must also run in a public clone.
    /// Whether a phase's command names `what`, read without the checkout's
    /// path: every command starts by changing into the checkout, and a check of
    /// what the command does must not depend on where the checkout lives.
    fn names(t: &tempfile::TempDir, cmd: &str, what: &str) -> bool {
        cmd.replace(&*t.path().to_string_lossy(), "<checkout>")
            .contains(what)
    }

    fn joiner_checkout() -> tempfile::TempDir {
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

    /// A Spock peer that is down is named before anything changes: a joining
    /// core's phase 0 runs spock-peers-answer.yml on its site's group, after
    /// the readiness gate and before phase 1, as a warning. A node of another
    /// class replicates nothing and runs none.
    #[test]
    fn a_joining_core_hears_in_phase_0_which_spock_peers_do_not_answer() {
        let t = joiner_checkout();
        let ph = plan(
            t.path(),
            &Options {
                address: Some("192.0.2.9"),
                ..opts("zagros-b", "core", "zagros")
            },
        )
        .unwrap();
        let warn = ph
            .iter()
            .position(|p| p.cmd.contains("spock-peers-answer.yml"))
            .expect("a joining core is warned about unread peers");
        assert_eq!((ph[warn].n, ph[warn].kind), (0, "GATE"));
        assert!(
            ph[warn]
                .cmd
                .ends_with("spock-peers-answer.yml -e target=zagros_b_hosts"),
            "{}",
            ph[warn].cmd
        );
        let ready = ph
            .iter()
            .position(|p| p.cmd.contains("join-readiness.py"))
            .unwrap();
        let first = ph.iter().position(|p| p.n == 1).unwrap();
        assert!(
            ready < warn && warn < first,
            "after the readiness gate, before phase 1"
        );
        let obs = plan(
            t.path(),
            &Options {
                address: Some("192.0.2.9"),
                ..opts("zagros-b", "obs", "zagros")
            },
        );
        if let Ok(obs) = obs {
            assert!(
                !obs.iter().any(|p| p.cmd.contains("spock-peers-answer.yml")),
                "a node that replicates nothing runs none"
            );
        }
    }

    /// GBI-5: in a terminal whose python3 lacks PyYAML, phase 3 stopped on
    /// "needs PyYAML" after the run's own probe had found an interpreter that
    /// has it. A run is now refused before any phase, with GB-610, naming the
    /// first phase in range that runs a python3 script and the interpreter
    /// that can; a python3 with PyYAML, a range without such a phase, or a
    /// manual phase is not refused.
    #[test]
    fn a_python3_without_pyyaml_is_refused_before_any_phase_runs() {
        let ph = |n: u32, kind: &'static str, cmd: &str| Phase {
            n,
            kind,
            label: format!("phase {n}"),
            cmd: cmd.into(),
            writes: vec![],
        };
        let phases = vec![
            ph(1, "GATE", "'/r/ops/scripts/join-node-reach.sh' ssh goat@192.0.2.9 node-x"),
            ph(2, "MANUAL", "python3 '/r/ops/scripts/x.py'"),
            ph(3, "GATE", "python3 '/r/ops/scripts/standup-config-preflight.py' zagros_b_hosts --before-enrolment"),
            ph(12, "GATE", "cd /r/ops/ansible && d=$(python3 ../scripts/inventory-hosts.py g --ssh-target)"),
        ];
        let e = python_refusal(&phases, 0, 15, false, Some("/opt/ansible/bin/python"))
            .expect("refused");
        let text = format!("{e:#}");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-610"),
            "{text}"
        );
        assert!(
            text.contains("phase 3 (\"phase 3\")")
                && text.contains("/opt/ansible/bin/python can")
                && text.contains("pip install pyyaml"),
            "{text}"
        );
        assert!(
            python_refusal(&phases, 0, 15, true, None).is_none(),
            "a python3 with PyYAML runs"
        );
        assert!(
            python_refusal(&phases, 1, 2, false, None).is_none(),
            "no phase in 1..=2 runs python3 (phase 2 is manual)"
        );
        let e = python_refusal(&phases, 12, 12, false, None)
            .expect("a $(python3 ...) word is a python3 run");
        assert!(
            !format!("{e:#}").contains(" can, "),
            "no other interpreter is named when none was found"
        );
    }

    /// GBI-5: when the interpreter GB-610 found sits in a virtual environment
    /// (an `activate` script beside it), the refusal names the line that
    /// activates it; an interpreter with no `activate` beside it gets the
    /// general advice.
    #[test]
    fn gb610_names_the_line_that_activates_the_environment_it_found() {
        let t = tempfile::tempdir().unwrap();
        let bin = t.path().join("venvs/goat/bin");
        std::fs::create_dir_all(&bin).unwrap();
        std::fs::write(bin.join("activate"), "").unwrap();
        let py = bin.join("python3").display().to_string();
        let phases = vec![Phase {
            n: 3,
            kind: "GATE",
            label: "phase 3".into(),
            cmd: "python3 '/r/x.py'".into(),
            writes: vec![],
        }];
        let text = format!(
            "{:#}",
            python_refusal(&phases, 0, 15, false, Some(&py)).expect("refused")
        );
        let line = format!(". {}", sh_word(&bin.join("activate").display().to_string()));
        assert!(
            text.contains(&format!("`{line}`")) && text.contains("pip install pyyaml"),
            "{text}"
        );
        let bare = t.path().join("opt/bin/python3").display().to_string();
        let text = format!(
            "{:#}",
            python_refusal(&phases, 0, 15, false, Some(&bare)).expect("refused")
        );
        assert!(
            !text.contains("activate`")
                && text.contains("Activate the Python environment that carries PyYAML"),
            "{text}"
        );
    }

    /// A machine installed with its own login account is reached as that
    /// account by every direct SSH step (phases 1, 2, 3 and 14), not as the
    /// checkout's one `deploy.ssh_user`: the node's `ansible_user` on its
    /// inventory line, else its group's `[<group>:vars]`, else its group_vars,
    /// as the Ansible phases already reach it. With none declared, the
    /// checkout's account, as before.
    #[test]
    fn every_direct_ssh_step_logs_in_as_the_account_the_inventory_declares_for_the_node() {
        let direct = |ph: &[Phase]| {
            ph.iter()
                .filter(|p| [1, 2, 3, 14].contains(&p.n) && !p.cmd.contains("inventory-hosts.py"))
                .map(|p| p.cmd.clone())
                .collect::<Vec<_>>()
                .join("\n")
        };
        let o = Options {
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "core", "zagros")
        };
        let inv = |t: &tempfile::TempDir, text: &str| {
            std::fs::write(t.path().join("ops/ansible/inventory/mgmt-hosts.ini"), text).unwrap()
        };
        let cases: [(&str, Option<&str>, &str); 4] = [
            ("[zagros_b_hosts]\ncore-b\nnode-x ansible_host=192.0.2.9 ansible_user=goat\n", None, "goat"),
            ("[zagros_b_hosts]\ncore-b\nnode-x ansible_host=192.0.2.9\n[zagros_b_hosts:vars]\nansible_user=goat\n", None, "goat"),
            ("[zagros_b_hosts]\ncore-b\nnode-x ansible_host=192.0.2.9\n", Some("ansible_user: goat\n"), "goat"),
            ("[zagros_b_hosts]\ncore-b\nnode-x ansible_host=192.0.2.9\n", None, "operator"),
        ];
        for (ini, gv, want) in cases {
            let t = joiner_checkout();
            std::fs::create_dir_all(t.path().join("ops/goatbuilder")).unwrap();
            std::fs::write(
                t.path().join("ops/goatbuilder/goatbuilder.yaml"),
                "deploy:\n  ssh_user: operator\n",
            )
            .unwrap();
            inv(&t, ini);
            if let Some(g) = gv {
                std::fs::write(
                    t.path()
                        .join("ops/ansible/group_vars/zagros_b_hosts/ssh.yml"),
                    g,
                )
                .unwrap();
            }
            let text = direct(&plan(t.path(), &o).unwrap());
            for n in [1, 2, 3] {
                assert!(
                    plan(t.path(), &o)
                        .unwrap()
                        .iter()
                        .any(|p| p.n == n && p.cmd.contains(&format!("{want}@192.0.2.9"))),
                    "phase {n} reaches {want}@192.0.2.9 for\n{ini}\n{text}"
                );
            }
            let other = if want == "goat" { "operator@" } else { "goat@" };
            assert!(
                !text.contains(other),
                "no direct step logs in as {other} for\n{ini}\n{text}"
            );
        }
    }

    /// A run without --address was refused with GB-242 whatever --from was.
    /// It is refused only when a phase in range reaches the node at its LAN
    /// address: phases before 12, and phase 14 through the env door; a resume
    /// from phase 12 over the mesh reaches it at its mesh address.
    #[test]
    fn a_resume_from_phase_12_over_the_mesh_needs_no_address() {
        let t = joiner_checkout();
        let mesh = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            address_refusal(&mesh, 12, 15).is_none(),
            "from 12 over the mesh"
        );
        let e = address_refusal(&mesh, 1, 15).expect("phase 1 reaches the LAN address");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-242"),
            "{e}"
        );
        assert!(format!("{e}").contains("phase 1 ("), "{e}");
        let lan: std::collections::BTreeSet<u32> = mesh
            .iter()
            .filter(|p| p.cmd.contains(NO_ADDRESS))
            .map(|p| p.n)
            .collect();
        assert!(
            lan.iter().all(|n| *n <= 11),
            "over the mesh only phases up to 11 reach the LAN address: {lan:?}"
        );
        let door = plan(
            t.path(),
            &Options {
                via: "door",
                ..opts("zagros-b", "core", "zagros")
            },
        )
        .unwrap();
        let e = address_refusal(&door, 12, 15)
            .expect("through the door phase 14 reaches the LAN address");
        assert!(format!("{e}").contains("phase 14 ("), "{e}");
    }

    /// The gate reads the inventories the agent's play is given, from join-node's
    /// `-i <file>` words: strict pairs, or the plan is refused (GB-491).
    #[test]
    fn the_gate_takes_the_plays_inventories_as_strict_pairs_or_refuses() {
        assert_eq!(gate_inventories("-i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini -i inventory/zagros-b-network-jump.ini", "n").unwrap(),
                   " --inventory inventory/mgmt-hosts.ini --inventory inventory/mgmt-hosts-mesh.ini --inventory inventory/zagros-b-network-jump.ini");
        assert_eq!(
            gate_inventories("  -i a.ini   -i b.ini ", "n").unwrap(),
            " --inventory a.ini --inventory b.ini"
        );
        // A word outside a pair would shift every later file out of its pair:
        // refused, never a shorter list.
        for bad in [
            "",
            "-i",
            "x -i a.ini -i b.ini",
            "-i a.ini x -i b.ini",
            "-i a.ini -e v -i b.ini",
            "-i a.ini -i",
            "-i -i b.ini",
            "-i a.ini --inventory b.ini",
        ] {
            let e = gate_inventories(bad, "node-x").expect_err(bad);
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-491"),
                "{bad:?}: {e}"
            );
            assert!(
                e.to_string().contains("node-x") && e.to_string().contains("undecided"),
                "{e}"
            );
        }
    }

    /// A network-jump machine gets an agent-only SPIRE node that attests to
    /// its own site's server (ADR 1164). The site declares the path the
    /// attestation port is reached on: a LAN address by default, or the
    /// server's mesh address by switch; with neither, the plan is refused
    /// (GB-490). Before the agent attests, the live NetBird policy is checked:
    /// on the mesh path, the one site-scoped rule; on the LAN path, no such
    /// rule left (GB-491).
    /// A server that is no mesh peer by its declared configuration, its
    /// mesh_ip_a outside 100.64.0.0/10 and no mesh address recorded for it in
    /// inventory/mgmt-hosts-mesh.ini, cannot be reached by a mesh rule: the
    /// plan drops the live-policy gate for the LAN path and checks at run time
    /// that still no mesh address is recorded for it. Any recorded address, a
    /// NetBird-range or unset mesh_ip_a, or the mesh path keeps the gate.
    #[test]
    fn the_lan_path_gate_is_dropped_only_for_a_server_that_is_no_mesh_peer() {
        let t = joiner_checkout();
        let inv = t.path().join("ops/ansible/inventory");
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b router_role=A\n",
        )
        .unwrap();
        let mesh = inv.join("mgmt-hosts-mesh.ini");
        let hv = t.path().join("ops/ansible/host_vars/core-b.yml");
        std::fs::create_dir_all(hv.parent().unwrap()).unwrap();
        let nj = || plan(t.path(), &opts("zagros-b", "network-jump", "zagros")).expect("planned");
        let rule_gate = |ph: &[Phase]| {
            ph.iter()
                .find(|p| p.kind == "GATE" && p.cmd.contains("spire-mesh-rule-check.py"))
                .map(|p| p.cmd.clone())
        };
        let peer_gate = |ph: &[Phase]| {
            ph.iter()
                .find(|p| {
                    p.kind == "GATE" && p.label.contains("no mesh peer, no mesh rule can reach it")
                })
                .map(|p| (p.label.clone(), p.cmd.clone()))
        };
        // Both hold: no rule gate; a run-time check that no address is recorded.
        std::fs::write(
            &hv,
            "spire_server_bind_address: 192.0.2.2\nmesh_ip_a: 192.0.2.2\n",
        )
        .unwrap();
        std::fs::write(
            &mesh,
            "[zagros_b_hosts]\nnode-x ansible_host=100.127.0.21\n",
        )
        .unwrap();
        let ph = nj();
        assert!(rule_gate(&ph).is_none(), "{:?}", rule_gate(&ph));
        let (label, cmd) = peer_gate(&ph).expect("the no-mesh-peer gate");
        assert!(
            label.contains("core-b")
                && label.contains("192.0.2.2")
                && label.contains("100.64.0.0/10"),
            "{label}"
        );
        let at = |ph: &[Phase], what: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(what))
                .unwrap_or_else(|| panic!("{what}"))
        };
        assert!(
            ph.iter().position(|p| p.label == label).unwrap() < at(&ph, " spire-agent-deploy.yml ")
        );
        // The run-time check passes while no address is recorded, and stops
        // the run (exit 2, GB-491) once one is, or when the file is missing.
        let run = || {
            std::process::Command::new("bash")
                .arg("-c")
                .arg(&cmd)
                .output()
                .unwrap()
        };
        assert!(
            run().status.success(),
            "{}",
            String::from_utf8_lossy(&run().stderr)
        );
        std::fs::write(&mesh, "[zagros_hosts]\ncore-b ansible_host=100.127.0.4\n").unwrap();
        let o = run();
        assert_eq!(o.status.code(), Some(2));
        assert!(
            String::from_utf8_lossy(&o.stderr).contains("GB-491"),
            "{}",
            String::from_utf8_lossy(&o.stderr)
        );
        std::fs::remove_file(&mesh).unwrap();
        assert!(
            !run().status.success(),
            "a missing mesh inventory is not read as no address"
        );
        // Any recorded address for the server, under any group, keeps the gate.
        for recorded in [
            "[zagros_b_hosts]\ncore-b ansible_host=100.127.0.4\n",
            "[zagros_hosts]\ncore-b ansible_host=100.127.0.4\n",
            "[mesh]\ncore-b\n",
        ] {
            std::fs::write(&mesh, recorded).unwrap();
            let ph = nj();
            assert!(
                rule_gate(&ph).is_some_and(|g| g.contains(" --absent")) && peer_gate(&ph).is_none(),
                "{recorded}"
            );
        }
        // A NetBird-range or unset mesh_ip_a keeps the gate (the first needs
        // the switch to bind there, so bind on the LAN beside it).
        std::fs::write(
            &mesh,
            "[zagros_b_hosts]\nnode-x ansible_host=100.127.0.21\n",
        )
        .unwrap();
        for vars in [
            "spire_server_bind_address: 192.0.2.2\nmesh_ip_a: 100.127.0.4\n",
            "spire_server_bind_address: 192.0.2.2\n",
        ] {
            std::fs::write(&hv, vars).unwrap();
            let ph = nj();
            assert!(
                rule_gate(&ph).is_some_and(|g| g.contains(" --absent")) && peer_gate(&ph).is_none(),
                "{vars}"
            );
        }
        // The mesh path always keeps its gate.
        std::fs::write(&hv, "spire_server_bind_address: \"{{ mesh_ip_a }}\"\nspire_server_bind_on_mesh: true\nmesh_ip_a: 192.0.2.2\n").unwrap();
        let ph = nj();
        assert!(
            rule_gate(&ph).is_some_and(|g| !g.contains(" --absent")) && peer_gate(&ph).is_none()
        );
    }

    /// A server whose mesh_ip_a is not a NetBird address (a goatlite's is its
    /// LAN address) has no mesh address apart from its LAN one: a bind there
    /// without the switch is the LAN path. In 100.64.0.0/10 the switch is still
    /// required (GB-490).
    #[test]
    fn a_server_with_no_distinct_mesh_address_binds_its_lan_address_without_the_switch() {
        let t = joiner_checkout();
        let inv = t.path().join("ops/ansible/inventory");
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b router_role=A\n",
        )
        .unwrap();
        // The server is a mesh peer here, so the LAN path keeps its gate.
        std::fs::write(
            inv.join("mgmt-hosts-mesh.ini"),
            "[zagros_b_hosts]\ncore-b ansible_host=100.127.0.4\n",
        )
        .unwrap();
        let hv = t.path().join("ops/ansible/host_vars/core-b.yml");
        std::fs::create_dir_all(hv.parent().unwrap()).unwrap();
        let nj = || plan(t.path(), &opts("zagros-b", "network-jump", "zagros"));
        for (addr, ok) in [
            ("192.0.2.2", true),
            ("100.128.0.1", true),
            ("100.63.255.255", true),
            ("100.64.0.1", false),
            ("100.127.255.254", false),
            ("100.100.0.9", false),
        ] {
            std::fs::write(
                &hv,
                format!("spire_server_bind_address: {addr}\nmesh_ip_a: {addr}\n"),
            )
            .unwrap();
            match nj() {
                Ok(ph) => {
                    assert!(ok, "{addr} needs the switch");
                    let g = ph
                        .iter()
                        .find(|p| p.kind == "GATE" && p.cmd.contains("spire-mesh-rule-check.py"))
                        .expect("the rule gate");
                    assert!(
                        g.cmd.contains(" --absent"),
                        "{addr} is the LAN path: {}",
                        g.cmd
                    );
                }
                Err(e) => {
                    let c = e
                        .downcast_ref::<goat_errors::Coded>()
                        .map(|c| c.code.clone());
                    assert!(!ok && c.as_deref() == Some("GB-490"), "{addr}: {c:?} {e}");
                }
            }
        }
    }

    #[test]
    fn a_network_jump_machine_attests_to_its_sites_server_on_a_declared_path() {
        let t = joiner_checkout();
        let inv = t.path().join("ops/ansible/inventory");
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b router_role=A ansible_host=192.0.2.20\n",
        )
        .unwrap();
        let spire = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/spire.yml");
        let hv = t.path().join("ops/ansible/host_vars/core-b.yml");
        std::fs::create_dir_all(hv.parent().unwrap()).unwrap();
        let nj = || plan(t.path(), &opts("zagros-b", "network-jump", "zagros"));
        let refused = || {
            nj().err()
                .and_then(|e| {
                    e.downcast_ref::<goat_errors::Coded>()
                        .map(|c| (c.code.clone(), c.to_string()))
                })
                .expect("refused")
        };
        let gate = |ph: &[Phase]| {
            ph.iter()
                .find(|p| p.kind == "GATE" && p.cmd.contains("spire-mesh-rule-check.py"))
                .expect("the rule gate")
                .cmd
                .clone()
        };
        // Neither path declared, or only what server-bind.yml refuses or
        // keeps on loopback: refused when the plan is made.
        for body in [
            None,
            Some("spire_server_bind_address: 127.0.0.1\n"),
            Some("spire_server_bind_address: 0.0.0.0\n"),
            Some("spire_server_bind_on_mesh: false\n"),
            Some("spire_server_bind_address: \"::\"\n"),
            Some("spire_server_bind_address: core-b.zagros.example.org\n"),
            Some("spire_server_bind_address: \"{{ mesh_ip_a }}\"\n"),
            Some("spire_server_bind_on_mesh: true\n"),
            Some("spire_server_bind_address: 192.0.2.20\nspire_server_bind_on_mesh: true\n"),
            Some("spire_server_bind_address: \"{{ lan_ip }}\"\n"),
        ] {
            match body {
                Some(b) => std::fs::write(&spire, b).unwrap(),
                None => {
                    let _ = std::fs::remove_file(&spire);
                }
            }
            let (c, m) = refused();
            assert_eq!(c, "GB-490", "{body:?}: {m}");
            assert!(
                m.contains("spire_server_bind_address")
                    && m.contains("spire_server_bind_on_mesh")
                    && m.contains("core-b"),
                "{m}"
            );
        }
        // The LAN path: the gate checks that no mesh rule is left for any of
        // the site's network-jump machines, then the agent attests to the
        // site's A host, before the type's own play.
        std::fs::write(&spire, "spire_server_bind_address: 192.0.2.20\n").unwrap();
        let ph = nj().unwrap();
        let g = gate(&ph);
        assert!(
            g.contains("with-secrets")
                && g.contains("--token-env ZAGROS_NB_API_TOKEN")
                && g.contains("--url https://netbird.zagros.example.org ")
                && g.contains(" --absent"),
            "{g}"
        );
        assert!(g.contains("--ca-site zagros ") && g.contains("--jump-group zagros_b_network_jump_hosts --server-host core-b --inventory-dir inventory --inventory inventory/mgmt-hosts.ini --inventory inventory/mgmt-hosts-mesh.ini"), "{g}");
        let at = |ph: &[Phase], what: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(what))
                .unwrap_or_else(|| panic!("{what}"))
        };
        let agent = &ph[at(&ph, " spire-agent-deploy.yml ")];
        assert_eq!((agent.n, agent.kind), (13, "A"));
        let a = &agent.cmd;
        assert!(
            a.contains("-l node-x")
                && a.contains("-e spire_agent_ca_holder=core-b")
                && a.contains(r#"-e '{"spire_agent_site_id":"zagros-b"}'"#),
            "{a}"
        );
        assert!(
            !a.contains(" -e site_id="),
            "an extra site_id would make the holder's site match any: {a}"
        );
        assert!(
            a.contains(
                "spire_agent_server_address={{ hostvars[\"core-b\"].spire_server_bind_address }}"
            ) && a.contains("-e spire_agent_server_port=8081"),
            "{a}"
        );
        assert!(
            at(&ph, "spire-mesh-rule-check.py") < at(&ph, " spire-agent-deploy.yml ")
                && at(&ph, " spire-agent-deploy.yml ") < at(&ph, "herd-connector-deploy.yml")
        );
        // The values Ansible gives the server: its host_vars and its
        // inventory line win over the group's, and group_vars/all counts.
        std::fs::write(
            &hv,
            "spire_server_bind_address: \"{{ mesh_ip_a }}\"\nspire_server_bind_on_mesh: true\n",
        )
        .unwrap();
        assert!(
            !gate(&nj().unwrap()).contains("--absent"),
            "host_vars put the server on the mesh path"
        );
        std::fs::remove_file(&spire).unwrap();
        assert!(
            !gate(&nj().unwrap()).contains("--absent"),
            "host_vars alone declare it"
        );
        std::fs::remove_file(&hv).unwrap();
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b router_role=A spire_server_bind_address=192.0.2.20\n",
        )
        .unwrap();
        assert!(
            gate(&nj().unwrap()).contains("--absent"),
            "the inventory line declares it"
        );
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b router_role=A\n",
        )
        .unwrap();
        std::fs::write(
            t.path().join("ops/ansible/group_vars/all.yml"),
            "spire_server_bind_address: 192.0.2.20\n",
        )
        .unwrap();
        assert!(
            gate(&nj().unwrap()).contains("--absent"),
            "group_vars/all declares it"
        );
        // A port join-node cannot read is refused, not taken as 8081.
        std::fs::write(&spire, "spire_server_host_port: \"{{ spire_port }}\"\n").unwrap();
        assert_eq!(refused().0, "GB-490");
        std::fs::write(&spire, "spire_server_host_port: 8083\n").unwrap();
        let ph = nj().unwrap();
        assert!(
            gate(&ph).contains("--port 8083")
                && ph
                    .iter()
                    .any(|p| p.cmd.contains("-e spire_agent_server_port=8083"))
        );
        std::fs::remove_file(t.path().join("ops/ansible/group_vars/all.yml")).unwrap();
        std::fs::write(&spire, "spire_server_bind_address: 192.0.2.20\n").unwrap();
        // The founder's API is the one its own configuration names; a joining
        // site's zone is never taken for it.
        std::fs::remove_file(
            t.path()
                .join("ops/ansible/group_vars/zagros_hosts/mgmt.yml"),
        )
        .unwrap();
        let (c, m) = refused();
        assert!(
            c == "GB-491" && m.contains("group_vars/zagros_hosts"),
            "{c}: {m}"
        );
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_hosts/mgmt.yml"),
            "site_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        assert!(gate(&nj().unwrap()).contains("--url https://zagros.example.org "));
        // The site's server is its one router_role A host, or its one host
        // when none sets router_role; anything else is refused (GB-483).
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b ansible_host=192.0.2.20\n",
        )
        .unwrap();
        assert!(nj()
            .unwrap()
            .iter()
            .any(|p| p.cmd.contains("-e spire_agent_ca_holder=core-b")));
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b ansible_host=192.0.2.20\ncore-c ansible_host=192.0.2.21\n",
        )
        .unwrap();
        assert_eq!(refused().0, "GB-483");
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b router_role=A\ncore-c router_role=A\n",
        )
        .unwrap();
        assert_eq!(refused().0, "GB-483");
    }

    fn host_vars(t: &tempfile::TempDir, body: &str) {
        let hv = t.path().join("ops/ansible/host_vars");
        std::fs::create_dir_all(&hv).unwrap();
        std::fs::write(hv.join("node-x.yml"), body).unwrap();
    }

    const LUKS_NODE: &str = "luks_installer_partitions:\n  - {name: root, device: /dev/nvme0n1p3, expected_vg: ubuntu-vg, unlock_class: tpm2, passphrase: \"{{ lookup('env', 'ZAGROS_B_CORE_A_LUKS_PASS') }}\"}\nluks_encrypted_lvs:\n  - {name: docker-data, vg: ubuntu-vg, mount_point: /opt/docker-data}\n";

    /// Gate row C1: with a site bundle, its package mirror is the node's first
    /// apt source, ahead of every phase-5 step that installs a package (the site
    /// cache, LUKS, the baseline), and it is removed before the closing gate
    /// (docs/design/site-bundle.md section 5). With no bundle, neither step.
    #[test]
    fn a_bundles_package_mirror_is_the_nodes_first_source_and_is_removed_before_the_gate() {
        let t = joiner_checkout();
        host_vars(&t, LUKS_NODE);
        let b = Path::new("/bundles/site-bundle-zagros-b");
        for class in ["core", "obs"] {
            let group = if class == "core" {
                "zagros_b_hosts"
            } else {
                "zagros_b_obs_hosts"
            };
            let ph = plan(
                t.path(),
                &Options {
                    bundle: Some(b),
                    ..opts("zagros-b", class, "zagros")
                },
            )
            .unwrap();
            let src = ph.iter().position(|p| p.cmd.contains(&format!("standup-bundle-sources.yml -e target={group} -e standup_bundle=/bundles/site-bundle-zagros-b -l node-x"))).unwrap_or_else(|| panic!("{class}: no bundle source"));
            assert_eq!((ph[src].n, ph[src].kind), (5, "A"), "{class}");
            for play in [
                " site-cache-client.yml ",
                " mgmt-host-luks.yml ",
                " mgmt-host-baseline.yml ",
            ] {
                let at = ph
                    .iter()
                    .position(|p| p.cmd.contains(play))
                    .unwrap_or_else(|| panic!("{class}: no{play}"));
                assert!(src < at, "{class}: {play} runs before the bundle source");
            }
            let gone = ph.iter().position(|p| p.cmd.contains(&format!("standup-bundle-sources.yml -e target={group} -e standup_bundle_state=absent -l node-x"))).unwrap_or_else(|| panic!("{class}: no removal"));
            assert!(
                ph[gone + 1..].iter().all(|p| p.kind == "GATE"),
                "{class}: a step after the removal changes the node: {:?}",
                ph[gone + 1..].iter().map(|p| &p.label).collect::<Vec<_>>()
            );
            let none = plan(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
            assert!(
                !none
                    .iter()
                    .any(|p| p.cmd.contains("standup-bundle-sources.yml")),
                "{class}: a run with no bundle lists its source"
            );
        }
    }

    /// Gate rows I3 and C1: a node that declares LUKS entries is encrypted in
    /// phase 5, before the baseline installs Docker, so Docker's data-root is
    /// on the mounted encrypted LV (#1823). The step is mgmt-host-luks.yml
    /// narrowed to the node.
    #[test]
    fn a_node_with_luks_entries_is_encrypted_before_the_baseline() {
        let t = joiner_checkout();
        host_vars(&t, LUKS_NODE);
        for class in ["core", "obs"] {
            let ph = plan(t.path(), &opts("zagros-b", class, "zagros")).unwrap();
            let luks = ph
                .iter()
                .position(|p| p.cmd.contains(" mgmt-host-luks.yml "))
                .unwrap_or_else(|| panic!("{class}: no LUKS step"));
            let base = ph
                .iter()
                .position(|p| p.cmd.contains(" mgmt-host-baseline.yml "))
                .unwrap();
            assert_eq!((ph[luks].n, ph[luks].kind), (5, "A"), "{class}");
            assert!(
                luks < base && ph[base].n == 5,
                "{class}: LUKS before the baseline"
            );
            let group = if class == "core" {
                "zagros_b_hosts"
            } else {
                "zagros_b_obs_hosts"
            };
            // apt reaches the site cache before the LUKS role installs its
            // packages: the baseline's own site-cache-client role, as a play of
            // its own, is phase 5's first step.
            let cache = ph
                .iter()
                .position(|p| p.cmd.contains(" site-cache-client.yml "))
                .unwrap_or_else(|| panic!("{class}: no site-cache step"));
            assert_eq!(
                (ph[cache].n, ph[cache].kind, cache + 1),
                (5, "A", luks),
                "{class}: the cache step, then LUKS"
            );
            assert!(
                ph[cache].cmd.contains(&format!(
                    "site-cache-client.yml -e target={group} -l node-x"
                )),
                "{class}: {}",
                ph[cache].cmd
            );
            assert!(
                ph[luks].cmd.contains(&format!(
                    "mgmt-host-luks.yml -e target={group} -e site_id=zagros-b -l node-x"
                )),
                "{class}: {}",
                ph[luks].cmd
            );
            // And again right after the baseline, whose reboot locks a volume
            // that does not unlock at boot; only the LUKS play reopens it.
            assert_eq!((ph[base + 1].n, ph[base + 1].kind), (5, "A"), "{class}");
            assert_eq!(
                ph[base + 1].cmd,
                ph[luks].cmd,
                "{class}: LUKS again after the baseline"
            );
        }
    }

    /// A LUKS list set to text that is not a template (an inventory line
    /// `luks_encrypted_lvs=[]`) is not a list the plan can read: refused at the
    /// run's first phase (GB-481), not counted as declared.
    #[test]
    fn a_luks_list_set_to_plain_text_is_refused() {
        let t = joiner_checkout();
        let inv = t.path().join("ops/ansible/inventory");
        std::fs::create_dir_all(&inv).unwrap();
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_b_hosts]\nnode-x luks_encrypted_lvs=[]\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .find(|p| p.cmd.contains("GB-481"))
            .expect("refused");
        assert_eq!((gate.n, gate.kind), (1, "GATE"));
        assert!(
            gate.cmd.contains("luks_encrypted_lvs") && gate.cmd.contains("not a list"),
            "{}",
            gate.cmd
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains(" mgmt-host-luks.yml ")),
            "no LUKS step from it"
        );
    }

    /// A node that declares no LUKS entry gets a SKIP row in phase 5 saying so,
    /// and one whose site declares `luks_volumes_mgmt_host: []` says that is the
    /// declared exclusion.
    #[test]
    fn a_node_without_luks_entries_skips_the_step_and_says_why() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let skip = ph
            .iter()
            .find(|p| p.n == 5 && p.kind == "SKIP")
            .expect("a SKIP row in phase 5");
        assert!(
            skip.cmd.contains("node-x declares no LUKS entry"),
            "{}",
            skip.cmd
        );
        assert!(!ph.iter().any(|p| p.cmd.contains(" mgmt-host-luks.yml ")));
        assert!(
            !ph.iter().any(|p| p.cmd.contains(" site-cache-client.yml ")),
            "the baseline's own role points apt at the cache, as before"
        );
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
            format!(
                "{}luks_volumes_mgmt_host: []\n",
                std::fs::read_to_string(
                    t.path()
                        .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml")
                )
                .unwrap()
            ),
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let skip = ph
            .iter()
            .find(|p| p.n == 5 && p.kind == "SKIP")
            .expect("a SKIP row in phase 5");
        assert!(skip.cmd.contains("the declared exclusion"), "{}", skip.cmd);
    }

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

    /// A LUKS list given as a template (`luks_encrypted_lvs: "{{ site_lvs }}"`)
    /// is declared: Ansible resolves it, so phase 5 runs the LUKS step and
    /// GB-481 does not refuse the node.
    #[test]
    fn a_templated_luks_list_counts_as_declared() {
        let t = joiner_checkout();
        host_vars(
            &t,
            "platform_family: host-class\nluks_encrypted_lvs: \"{{ site_lvs }}\"\n",
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter()
                .any(|p| p.n == 5 && p.cmd.contains(" mgmt-host-luks.yml ")),
            "the LUKS step runs"
        );
        assert!(!ph.iter().any(|p| p.cmd.contains("GB-481")));
    }

    /// Gate row I3, a joining site's secrets: phase 3 of a joiner's core node
    /// runs join-site-secrets.py with the site and its founder, after the
    /// read-only checks and before phase 4 changes the node. An obs node and a
    /// founder site run no such step.
    #[test]
    fn a_joiners_core_node_takes_its_shared_secrets_from_the_founder_in_phase_3() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = ph
            .iter()
            .position(|p| p.cmd.contains("join-site-secrets.py"))
            .expect("a secrets step");
        assert_eq!((ph[at].n, ph[at].kind), (3, "T"));
        assert!(
            ph[at]
                .cmd
                .ends_with("/ops/scripts/join-site-secrets.py' zagros-b --founder zagros"),
            "{}",
            ph[at].cmd
        );
        assert!(
            ph[at].label.contains("taken from zagros's") && ph[at].label.contains("GB-353"),
            "{}",
            ph[at].label
        );
        assert!(
            ph[..at].iter().all(|p| p.n <= 3) && ph[at + 1].n == 4,
            "the last step of phase 3"
        );
        assert!(plan(t.path(), &opts("zagros-b", "obs", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("join-site-secrets.py")));
        std::fs::write(t.path().join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"), "goatnet_founder: true\nsite_enrollment_dns: netbird.example.net\nsite_dns_zone: zagros.example.org\n").unwrap();
        assert!(
            plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap()
                .iter()
                .all(|p| !p.cmd.contains("join-site-secrets.py")),
            "a founder's come from standup"
        );
    }

    /// GBI-16: site-bootstrap.yml asserts the site's required_env_vars (else its
    /// profile's list) before any task, and phase 13 runs it. join-node checks
    /// the same list in phase 3, with the code standup's phase 1 uses, after the
    /// joiner's secrets step and before phase 4, so an unset name stops the run
    /// before the node changes. A founder site's standby is checked the same way;
    /// a site that declares neither key has no list.
    #[test]
    fn site_bootstraps_required_env_vars_are_checked_in_phase_3() {
        let t = joiner_checkout();
        let gate = |ph: &[Phase]| {
            ph.iter().position(|p| {
                p.kind == "GATE" && p.cmd.contains("/ops/scripts/standup-required-inputs.py' ")
            })
        };
        assert!(
            gate(&plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap()).is_none(),
            "no required_env_vars, no profile: no list"
        );
        let vars = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        let joiner = std::fs::read_to_string(&vars).unwrap();
        std::fs::write(&vars, format!("{joiner}mgmt_stack_profile: full\n")).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = gate(&ph).expect("phase 3 checks site-bootstrap's required env vars");
        assert_eq!(ph[at].n, 3);
        assert!(
            ph[at]
                .cmd
                .ends_with("/ops/scripts/standup-required-inputs.py' zagros-b --env-gate")
                && ph[at].cmd.contains("/ops/scripts/with-secrets' python3 "),
            "{}",
            ph[at].cmd
        );
        let secrets = ph
            .iter()
            .position(|p| p.cmd.contains("join-site-secrets.py"))
            .expect("a secrets step");
        assert!(
            secrets < at && at < ph.iter().position(|p| p.n == 4).unwrap(),
            "after the secrets step, before phase 4"
        );
        assert!(
            ph.iter()
                .any(|p| p.n == 13 && p.cmd.contains("--skip-tags after-ory")),
            "phase 13 still runs site-bootstrap"
        );
        std::fs::write(
            &vars,
            format!("{joiner}required_env_vars:\n  - ZAGROS_B_PG_PASS\n"),
        )
        .unwrap();
        assert!(
            gate(&plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap()).is_some(),
            "an explicit list alone is checked"
        );
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(
            gvf.join("vars.yml"),
            "goatnet_founder: true\nintra_site_pair: true\nmgmt_stack_profile: full\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros", "core", "zagros")).unwrap();
        let at = gate(&ph).expect("a founder site's standby is checked too");
        assert!(
            ph[at].n == 3 && ph[at].cmd.ends_with("' zagros --env-gate"),
            "{}",
            ph[at].cmd
        );
    }

    /// `goatnet_founder` is read as site-bootstrap reads it
    /// (`goatnet_founder | default(true) | bool`): only the top-level key, and
    /// Ansible's booleans, so `False`, `"false"`, `no` and `off` declare a
    /// joiner, and a nested or commented-out key, or none, a founder.
    #[test]
    fn goatnet_founder_is_read_as_ansible_reads_it() {
        for (line, joiner) in [
            ("goatnet_founder: false", true),
            ("goatnet_founder: False", true),
            ("goatnet_founder: \"false\"", true),
            ("goatnet_founder: no", true),
            ("goatnet_founder: 'no'", true),
            ("goatnet_founder: off", true),
            ("goatnet_founder: true", false),
            ("goatnet_founder: yes", false),
            ("goatnet_founder: \"True\"", false),
            ("", false),
            ("site:\n  goatnet_founder: false", false),
            ("# goatnet_founder: false", false),
        ] {
            let t = joiner_checkout();
            let vars = t
                .path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
            let text = std::fs::read_to_string(&vars).unwrap().replacen(
                "goatnet_founder: false\n",
                &format!("{line}\n"),
                1,
            );
            std::fs::write(&vars, text).unwrap();
            let ph = plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap_or_else(|e| panic!("{line:?}: {e:#}"));
            let is_joiner = ph.iter().any(|p| p.label.contains("[core, joiner]"));
            assert_eq!(is_joiner, joiner, "{line:?}");
        }
    }

    /// A goatnet whose founder serves its zone with LAN DNS (a goatlite on one
    /// LAN) has no mesh zone, so a joiner's mesh DNS replica has nothing to
    /// serve, and GB-280 stopped the run. Peers resolve the zone through the
    /// founder's LAN DNS, so the joiner's names must be in the founder's zone
    /// file: the plan is refused (GB-615) naming each line the founder's file
    /// lacks, and with them, phase 13 reloads the founder's LAN DNS in place of
    /// a replica. A joiner with no LAN zone of its own gets a SKIP line; a
    /// founder that does not run LAN DNS is still refused with GB-280.
    #[test]
    fn a_joiner_of_a_lan_dns_goatnet_puts_its_names_in_the_founders_zone() {
        let t = joiner_checkout();
        let w = |p: &str, s: &str| {
            let f = t.path().join(p);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, s).unwrap();
        };
        std::fs::remove_file(t.path().join("ops/dns/zagros/mesh-hosts")).unwrap();
        w(
            "ops/ansible/group_vars/zagros_hosts/lan.yml",
            "site_id: zagros\nlan_coredns_enabled: true\nlan_dns_zone: zagros.example.org\n",
        );
        let founder =
            "192.0.2.10    mgmt-zagros-01.zagros.example.org isitup.zagros.zagros.example.org\n";
        w("ops/dns/zagros/zagros.example.org.hosts", founder);
        w(
            "ops/ansible/group_vars/zagros_b_hosts/lan.yml",
            "site_id: zagros-b\nlan_coredns_enabled: true\nlan_dns_zone: zagros.example.org\n",
        );
        w("ops/dns/zagros-b/zagros.example.org.hosts", &format!("{founder}192.0.2.20    mgmt-zagros-b-01.zagros.example.org oauth2.zagros-b.zagros.example.org\n"));
        let o = opts("zagros-b", "core", "zagros");
        let Err(e) = plan(t.path(), &o) else {
            panic!("a founder's zone without the joiner's names is refused")
        };
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-615"),
            "{e}"
        );
        let text = e.to_string();
        for want in [
            "ops/dns/zagros/zagros.example.org.hosts",
            "192.0.2.20    mgmt-zagros-b-01.zagros.example.org",
            "192.0.2.20    oauth2.zagros-b.zagros.example.org",
        ] {
            assert!(text.contains(want), "{want:?} in {text}");
        }
        assert!(
            !text.contains("isitup.zagros.zagros.example.org"),
            "a name the founder's file has is not asked for: {text}"
        );
        // With the joiner's names in the founder's file: the founder's LAN DNS
        // is reloaded in phase 13, and no mesh replica or token gate is planned.
        w("ops/dns/zagros/zagros.example.org.hosts", &format!("{founder}192.0.2.20    mgmt-zagros-b-01.zagros.example.org oauth2.zagros-b.zagros.example.org\n"));
        let ph = plan(t.path(), &o).unwrap();
        let lan = ph
            .iter()
            .find(|p| {
                p.cmd
                    .contains("lan-coredns-deploy.yml -e target=zagros_hosts")
            })
            .expect("the founder's LAN DNS is reloaded");
        assert_eq!((lan.n, lan.kind), (13, "A"), "{}", lan.label);
        assert!(
            lan.label
                .contains("ops/dns/zagros/zagros.example.org.hosts"),
            "{}",
            lan.label
        );
        assert!(
            ph.iter()
                .all(|p| !p.cmd.contains("goat-coredns.yml") && !p.cmd.contains("GB-281")),
            "no mesh replica on a LAN DNS goatnet"
        );
        // A joiner with no LAN zone of its own: a SKIP line says why.
        std::fs::remove_file(t.path().join("ops/dns/zagros-b/zagros.example.org.hosts")).unwrap();
        w(
            "ops/ansible/group_vars/zagros_b_hosts/lan.yml",
            "site_id: zagros-b\nlan_dns_zone: zagros.example.org\n",
        );
        let ph = plan(t.path(), &o).unwrap();
        assert!(
            ph.iter().any(|p| p.n == 13
                && p.kind == "SKIP"
                && p.label.contains("[mesh DNS]")
                && p.label.contains("LAN DNS")),
            "a SKIP line names the LAN DNS"
        );
        // A founder whose LAN zone is not the goatnet's zone: GB-280.
        w(
            "ops/ansible/group_vars/zagros_hosts/lan.yml",
            "site_id: zagros\nlan_coredns_enabled: true\nlan_dns_zone: zagros.lan\n",
        );
        w(
            "ops/dns/zagros/zagros.lan.hosts",
            "192.0.2.10    mgmt-zagros-01.zagros.lan\n",
        );
        let Err(e) = plan(t.path(), &o) else {
            panic!("another zone than the goatnet's")
        };
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-280"),
            "{e}"
        );
        // A founder that runs no LAN DNS still has no zone to serve: GB-280.
        w(
            "ops/ansible/group_vars/zagros_hosts/lan.yml",
            "site_id: zagros\nlan_dns_zone: zagros.example.org\n",
        );
        let Err(e) = plan(t.path(), &o) else {
            panic!("no zone to serve")
        };
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-280"),
            "{e}"
        );
    }

    /// Gate row I3: a joiner's core node runs its own mesh DNS replica in
    /// phase 13, after Ory and signal federation (ADR 1235). A gate first
    /// refuses an unset or unresolved founder API token (GB-281); the play
    /// then serves the goatnet's zone on the node, registers the site's own
    /// nameserver group through the founder's management, and lists the
    /// node's replica first and the founder's second. A site with no zone to
    /// serve is refused when the plan is made (GB-280). Other classes run no
    /// mesh DNS.
    #[test]
    fn a_joiner_core_node_runs_its_mesh_dns_replica_after_ory() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no phase runs {needle}"))
        };
        let (ory, fed, gate, dns) = (
            at("ory-deploy.yml"),
            at("signal-federation-check.py"),
            at("GB-281"),
            at("goat-coredns.yml"),
        );
        assert!(
            ory < fed && fed < gate && gate + 1 == dns,
            "{ory} {fed} {gate} {dns}"
        );
        assert_eq!(
            (ph[gate].n, ph[gate].kind, ph[dns].n, ph[dns].kind),
            (13, "GATE", 13, "A")
        );
        assert!(
            ph[gate].cmd.contains("with-secrets") && ph[gate].cmd.contains("ZAGROS_NB_API_TOKEN"),
            "{}",
            ph[gate].cmd
        );
        let c = &ph[dns].cmd;
        for want in [
            " -l node-x ",
            "-e mesh_dns_zone_dir_name=zagros ",
            "-e netbird_nameserver_group_name=zagros-b-mesh-dns ",
            "-e netbird_api=https://netbird.zagros.example.org/api ",
            "-e netbird_api_token_envvar=ZAGROS_NB_API_TOKEN ",
            "-e mesh_dns_peer_replica_group=zagros_hosts",
        ] {
            assert!(c.contains(want), "{want:?} in {c}");
        }
        // After mesh DNS, phase 13 holds only the single-host obs step.
        assert!(
            ph[dns + 1..]
                .iter()
                .all(|p| p.n > 13 || p.label.starts_with("[obs, single-host]")),
            "mesh DNS ends phase 13 but for the obs step"
        );
        // Other classes run no mesh DNS.
        assert!(plan(t.path(), &opts("zagros-b", "obs", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("goat-coredns.yml")));
        // No zone to serve: refused when the plan is made.
        std::fs::remove_file(t.path().join("ops/dns/zagros/mesh-hosts")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-280"),
            "{e}"
        );
        assert!(e.to_string().contains("zagros.example.org"), "{e}");
    }

    /// Class 5 (GB-560): NetBird assigns a nameserver group's id, so only the
    /// goatnet's hub creates one. With a hub named, the joiner's node gets the
    /// zone's replica and writes no NetBird object (mesh_dns_register_group
    /// false); the site's group is then written by goat-coredns.yml's NetBird
    /// part run on the hub's group, through the hub's management, listing the
    /// joiner's replica first and the founder's second, so the play's class-5
    /// check judges the hub. The hub's own handset group is never touched.
    #[test]
    fn a_joiners_mesh_dns_group_is_written_at_the_hub() {
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        std::fs::write(gvd.join("all.yml"), "goatnet_hub_site: zagros\n").unwrap();
        // Phase 13's goat-coredns.yml steps, as (label, command).
        let steps = || -> Vec<(String, String)> {
            plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap()
                .into_iter()
                .filter(|p| p.cmd.contains("goat-coredns.yml"))
                .map(|p| (p.label, p.cmd))
                .collect()
        };
        let dns = steps();
        assert_eq!(dns.len(), 2, "{dns:#?}");
        let (node, hub) = (&dns[0].1, &dns[1].1);
        // No step runs the play at the joiner with the group write on.
        for (_, c) in dns.iter().filter(|(_, c)| c.contains(" -l node-x ")) {
            assert!(c.contains("-e mesh_dns_register_group=false"), "{c}");
        }
        assert!(
            node.contains(" goat-coredns.yml -l node-x ")
                && node.contains("-e mesh_dns_register_group=false"),
            "{node}"
        );
        // The play asserts its API token before any task (whatever the switch),
        // so the node's run names the hub's token too, and its gate comes first.
        assert!(
            node.contains("-e netbird_api_token_envvar=ZAGROS_NB_API_TOKEN"),
            "{node}"
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .position(|p| p.kind == "GATE" && p.cmd.contains("GB-281"))
            .expect("the token gate");
        assert!(
            ph[gate + 1].cmd.contains("mesh_dns_register_group=false"),
            "the gate comes before the node's run: {}",
            ph[gate + 1].cmd
        );
        assert!(!node.contains("netbird-nameserver"), "{node}");
        for want in [
            " goat-coredns.yml -l zagros_hosts --tags netbird-nameserver ",
            "-e netbird_nameserver_group_name=zagros-b-mesh-dns ",
            "-e mesh_dns_group_site=zagros-b ",
            "-e netbird_nameserver_domain=zagros.example.org ",
            "-e netbird_api=https://netbird.zagros.example.org/api ",
            "-e netbird_api_token_envvar=ZAGROS_NB_API_TOKEN ",
            "-e handset_dns_enabled=false",
            r#"'{"mesh_dns_servers": [{"host": "node-x", "mesh_ip": "{{ hostvars[\"node-x\"].mesh_ip_a }}"}, {"host": "{{ groups[\"zagros_hosts\"][0] }}", "mesh_ip": "{{ hostvars[groups[\"zagros_hosts\"][0]].mesh_ip_a }}"}]}'"#,
        ] {
            assert!(hub.contains(want), "{want:?} in {hub}");
        }
        assert!(!hub.contains("mesh_dns_register_group=false"), "{hub}");
        assert!(dns[1].0.contains("hub (zagros"), "{}", dns[1].0);
        // The joiner's own handset group, when it turns handset DNS on, is
        // written at the hub under the joiner's names.
        std::fs::write(
            gvd.join("zagros_b_hosts/handset.yml"),
            "handset_dns_enabled: true\n",
        )
        .unwrap();
        let hub = steps()[1].1.clone();
        for want in [
            "-e handset_dns_enabled=true ",
            "-e handset_dns_group_name=zagros-b-handset-dns ",
            "-e handset_dns_group_member=ZAGROS-B-HANDSET",
        ] {
            assert!(hub.contains(want), "{want:?} in {hub}");
        }
        // No hub named: one step at the node, as before (one site: class 5
        // has nothing to decide).
        std::fs::remove_file(gvd.join("all.yml")).unwrap();
        let dns = steps();
        assert_eq!(dns.len(), 1);
        assert!(
            dns[0].1.contains(" -l node-x ") && !dns[0].1.contains("mesh_dns_register_group"),
            "{}",
            dns[0].1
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

    /// The site's SPIRE server publishes its host port beside the NetBird
    /// management container's on the same host: the same port is refused
    /// when the plan is made (GB-484), not left to a docker bind error in
    /// phase 13. Each port is the site's group's, else `all`'s, else its
    /// default (the spire role's, and mgmt-host.yml's 8080); a templated one
    /// is not judged.
    #[test]
    fn a_joiners_spire_port_on_the_management_port_is_refused() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        std::fs::write(
            a.join("group_vars/zagros_b_hosts/site.yml"),
            "site_id: zagros-b\n",
        )
        .unwrap();
        std::fs::create_dir_all(a.join("roles/spire/defaults")).unwrap();
        std::fs::write(
            a.join("roles/spire/defaults/main.yml"),
            "spire_server_host_port: \"8081\"\n",
        )
        .unwrap();
        let ports = |text: &str| {
            std::fs::write(a.join("group_vars/zagros_b_hosts/ports.yml"), text).unwrap();
            plan(t.path(), &opts("zagros-b", "core", "zagros"))
        };
        let code = |r: Result<Vec<Phase>>| {
            r.err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), c.to_string()))
            })
        };
        for (why, text) in [
            (
                "the management port on the spire role's default",
                "mgmt_container_host_port: \"8081\"\n",
            ),
            (
                "both set, one a number",
                "mgmt_container_host_port: 8083\nspire_server_host_port: \"8083\"\n",
            ),
            (
                "the spire port on the management default",
                "spire_server_host_port: \"8080\"\n",
            ),
        ] {
            let (c, m) = code(ports(text)).unwrap_or_else(|| panic!("{why}: not refused"));
            assert_eq!(c, "GB-484", "{why}: {m}");
            assert!(
                m.contains("spire_server_host_port") && m.contains("mgmt_container_host_port"),
                "{why}: {m}"
            );
        }
        for (why, text) in [
            ("defaults apart", ""),
            (
                "moved apart, as goatlite does",
                "mgmt_container_host_port: \"8081\"\nspire_server_host_port: \"8083\"\n",
            ),
            (
                "templated",
                "mgmt_container_host_port: \"{{ mgmt_port }}\"\n",
            ),
        ] {
            assert!(ports(text).is_ok(), "{why}");
        }
        // group_vars/all counts where the site's group sets nothing.
        std::fs::write(
            a.join("group_vars/all.yml"),
            "mgmt_container_host_port: \"8081\"\n",
        )
        .unwrap();
        assert_eq!(code(ports("")).map(|c| c.0).as_deref(), Some("GB-484"));
        std::fs::remove_file(a.join("group_vars/all.yml")).unwrap();
    }

    /// A site runs one SPIRE server, so one CA in its trust domain (a second
    /// server at a site is ADR 1236's, proposed and not built), on its
    /// router_role A host (its inventory line, or host_vars). A core node is
    /// refused (GB-483) before any phase when another host of the site's group
    /// in the base inventory is A, or when its own role is set and is not A.
    #[test]
    fn a_second_core_node_at_a_joining_site_runs_no_second_spire_server() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        std::fs::write(
            a.join("group_vars/zagros_b_hosts/site.yml"),
            "site_id: zagros-b\n",
        )
        .unwrap();
        std::fs::create_dir_all(a.join("inventory")).unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        let core = |inv: &str| {
            std::fs::write(a.join("inventory/mgmt-hosts.ini"), inv).unwrap();
            plan(t.path(), &opts("zagros-b", "core", "zagros"))
        };
        let code = |r: Result<Vec<Phase>>| {
            r.err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), c.to_string()))
            })
        };
        // The node alone in its group, with or without a role: planned.
        assert!(core("[zagros_b_hosts]\nnode-x\n")
            .unwrap()
            .iter()
            .any(|p| p.cmd.contains("spire-deploy.yml")));
        // Other machines of the group with no role (a phone), the node not listed yet: planned.
        assert!(
            core("[zagros_b_hosts]\nzagros-b-phone-1\nzagros-b-core-1\n")
                .unwrap()
                .iter()
                .any(|p| p.cmd.contains("spire-deploy.yml"))
        );
        // The site's A host beside a B host: planned.
        assert!(core("[zagros_hosts]\nmgmt-a router_role=A\n[zagros_b_hosts]\nnode-x router_role=A site_name=zagros-b-a\nnode-y router_role=B\n").unwrap().iter().any(|p| p.cmd.contains("spire-deploy.yml")));
        for (why, inv) in [
            (
                "another host is A, the node has no role",
                "[zagros_b_hosts]\nnode-y router_role=A\nnode-x\n",
            ),
            (
                "another host is A, the node is not listed yet",
                "[zagros_b_hosts]\nnode-y router_role=A\n",
            ),
            (
                "the node is B, no host is A",
                "[zagros_b_hosts]\nnode-x router_role=B\nnode-y\n",
            ),
            (
                "two A hosts",
                "[zagros_b_hosts]\nnode-x router_role=A\nnode-y router_role=A\n",
            ),
        ] {
            let (c, m) = code(core(inv)).unwrap_or_else(|| panic!("{why}: not refused"));
            assert_eq!(c, "GB-483", "{why}: {m}");
            assert!(
                m.contains("node-y") && m.contains("router_role"),
                "{why}: {m}"
            );
        }
        // A role the site's group_vars (else all) give every host: two A hosts, refused;
        // the node alone with it: planned.
        for file in ["group_vars/zagros_b_hosts/roles.yml", "group_vars/all.yml"] {
            std::fs::write(a.join(file), "router_role: A\n").unwrap();
            let (c, m) = code(core("[zagros_b_hosts]\nnode-y\nnode-x\n"))
                .unwrap_or_else(|| panic!("role from {file}: not refused"));
            assert_eq!(c, "GB-483", "role from {file}: {m}");
            assert!(
                core("[zagros_b_hosts]\nnode-x\n").is_ok(),
                "role from {file}, one host"
            );
            std::fs::remove_file(a.join(file)).unwrap();
        }
        // The node is the site's B host beside its one A host: its streaming
        // standby, which runs no SPIRE server (the standby test below).
        assert!(
            !core("[zagros_b_hosts]\nnode-y router_role=A\nnode-x router_role=B\n")
                .unwrap()
                .iter()
                .any(|p| p.cmd.contains("spire-deploy.yml"))
        );
        // host_vars names the role over the inventory line.
        std::fs::write(a.join("host_vars/node-x.yml"), "router_role: A\n").unwrap();
        std::fs::write(a.join("host_vars/node-y.yml"), "router_role: B\n").unwrap();
        assert!(core("[zagros_b_hosts]\nnode-y router_role=A\nnode-x router_role=B\n").is_ok());
        std::fs::remove_file(a.join("host_vars/node-x.yml")).unwrap();
        std::fs::remove_file(a.join("host_vars/node-y.yml")).unwrap();
        // Other classes run no SPIRE, so are not judged.
        std::fs::write(
            a.join("inventory/mgmt-hosts.ini"),
            "[zagros_b_hosts]\nnode-y router_role=A\nnode-x router_role=B\n",
        )
        .unwrap();
        assert!(plan(t.path(), &opts("zagros-b", "obs", "zagros")).is_ok());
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

    /// A joining site's SPIRE server federates with its founder's (ADR 1164
    /// D2) and with nothing else from this step: a joining site whose
    /// group_vars (its own group, else `all`) name another trust domain in
    /// spire_federates_with, or federated edges (live or retired), as a
    /// spire.yml copied from a founder that federates with a partner does, is
    /// refused (GB-482) before its server is planned. The founder's own entry
    /// and the switch pass to GB-467's check.
    #[test]
    fn a_joiner_carrying_spire_federation_keys_is_refused() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        std::fs::write(gv.join("zagros_b_hosts/site.yml"), "site_id: zagros-b\n").unwrap();
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        std::fs::write(
            gv.join("zagros_hosts/vars.yml"),
            "site_id: zagros\nsite_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros"));
        let code = |r: Result<Vec<Phase>>| {
            r.err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), c.to_string()))
            })
        };
        let founders = "spire_federates_with:\n  - trust_domain: zagros.zagros.example.org\n    endpoint_spiffe_id: \"spiffe://zagros.zagros.example.org/spire/server\"\n";
        // The switch and the founder's own entry: not this check's (GB-467 judges them).
        for text in ["spire_federation_enabled: true\n", founders, "spire_federation_enabled: false\nspire_federates_with: []\nspire_trust_sync_federated_edges: []\n"] {
            std::fs::write(gv.join("zagros_b_hosts/spire.yml"), text).unwrap();
            assert_ne!(code(core()).map(|c| c.0).as_deref(), Some("GB-482"), "{text}");
        }
        let partner_beside =
            format!("{founders}  - trust_domain: \"spiffe://partner.example.org\"\n");
        for (key, text) in [
            ("partner.example.org", "spire_federates_with:\n  - trust_domain: partner.example.org\n    bundle_b64: \"AAAA\"\n"),
            ("partner.example.org", partner_beside.as_str()),
            ("spire_trust_sync_federated_edges", "spire_trust_sync_federated_edges:\n  - {name: edge-a}\n"),
            ("spire_trust_sync_federated_edges_retired", "spire_trust_sync_federated_edges_retired:\n  - {name: edge-b}\n"),
        ] {
            for file in ["zagros_b_hosts/spire.yml", "all.yml"] {
                // The site's own group sets nothing when `all` carries it: its value would win.
                std::fs::write(gv.join("zagros_b_hosts/spire.yml"), "").unwrap();
                std::fs::write(gv.join(file), text).unwrap();
                let (c, m) = code(core()).unwrap_or_else(|| panic!("{key} in {file}: not refused"));
                assert_eq!(c, "GB-482", "{key} in {file}: {m}");
                assert!(m.contains(key) && m.contains(&format!("group_vars/{}", file.trim_end_matches("/spire.yml").trim_end_matches(".yml"))), "{key} in {file}: {m}");
                if file == "all.yml" {
                    std::fs::remove_file(gv.join(file)).unwrap();
                }
            }
        }
        // The site's own empty list wins over `all`.
        std::fs::write(
            gv.join("all.yml"),
            "spire_trust_sync_federated_edges:\n  - {name: edge-a}\n",
        )
        .unwrap();
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            "spire_trust_sync_federated_edges: []\n",
        )
        .unwrap();
        assert_ne!(
            code(core()).map(|c| c.0).as_deref(),
            Some("GB-482"),
            "the site's own empty list wins"
        );
        std::fs::remove_file(gv.join("all.yml")).unwrap();
        // Only the core node runs the site's server, so only its plan is judged.
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            "spire_trust_sync_federated_edges:\n  - {name: edge-a}\n",
        )
        .unwrap();
        assert!(plan(t.path(), &opts("zagros-b", "obs", "zagros")).is_ok());
    }

    /// A joining site whose federation entries are in `group_vars/all` is
    /// judged as one whose entries are in its own group: with the founder's
    /// trust domain readable, an entry for another trust domain is refused
    /// (GB-482); with it templated, every entry is refused (GB-482), since none
    /// can be shown to be the founder's, and the switch alone in `all` is
    /// refused (GB-468) like the switch in the site's group.
    #[test]
    fn a_joiners_federation_declared_in_all_is_judged_as_its_own() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        std::fs::write(
            gv.join("zagros_b_hosts/site.yml"),
            "site_id: zagros-b\nsite_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros"));
        let code = |r: Result<Vec<Phase>>| {
            r.err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), c.to_string()))
            })
        };
        let partner = "spire_federation_enabled: true\nspire_federates_with:\n  - trust_domain: partner.example.org\n    bundle_b64: \"AAAA\"\n";
        let founder = "spire_federates_with:\n  - trust_domain: zagros.zagros.example.org\n    endpoint_spiffe_id: \"spiffe://zagros.zagros.example.org/spire/server\"\n    bundle_endpoint_url: \"https://100.127.0.9:8444\"\n    bootstrap_from: mgmt-zagros-01\n";
        for (founder_vars, why) in [
            (
                "site_id: zagros\nsite_dns_zone: zagros.example.org\n",
                "the founder's trust domain readable",
            ),
            (
                "site_id: zagros\nspire_trust_domain: \"{{ goatnet_name }}.zagros.lan\"\n",
                "the founder's trust domain templated",
            ),
        ] {
            std::fs::write(gv.join("zagros_hosts/vars.yml"), founder_vars).unwrap();
            std::fs::write(gv.join("all.yml"), partner).unwrap();
            let (c, m) = code(core())
                .unwrap_or_else(|| panic!("a partner entry in all, {why}: not refused"));
            assert_eq!(c, "GB-482", "{why}: {m}");
            assert!(m.contains("group_vars/all"), "{why}: {m}");
        }
        // The founder's trust domain templated: its own entry cannot be judged
        // its founder's, and the message says how to make it judgeable.
        std::fs::write(gv.join("all.yml"), founder).unwrap();
        let (c, m) = code(core()).expect("an entry beside a templated founder name");
        assert_eq!(c, "GB-482", "{m}");
        assert!(m.contains("set spire_trust_domain plainly in the founder's group_vars, or its site_id and site_dns_zone"), "{m}");
        // The switch alone in all, the founder's trust domain templated: GB-468, as in the site's group.
        std::fs::write(gv.join("all.yml"), "spire_federation_enabled: true\n").unwrap();
        let (c, m) = code(core()).expect("the switch in all: not refused");
        assert_eq!(c, "GB-468", "{m}");
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            "spire_federation_enabled: true\n",
        )
        .unwrap();
        std::fs::remove_file(gv.join("all.yml")).unwrap();
        assert_eq!(
            code(core()).map(|c| c.0).as_deref(),
            Some("GB-468"),
            "the switch in the site's group"
        );
        // The site's own false wins over all, and nothing is declared: not judged, a SKIP.
        std::fs::write(gv.join("all.yml"), "spire_federation_enabled: true\n").unwrap();
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            "spire_federation_enabled: false\n",
        )
        .unwrap();
        assert!(core()
            .unwrap()
            .iter()
            .any(|p| p.kind == "SKIP" && p.label.contains("not federated by this run")));
    }

    /// The checks above read group_vars files; Ansible also applies host_vars,
    /// the inventory line and parent groups. So phase 13 judges the same rules
    /// again on the node's effective values (`ansible-inventory --host`), as a
    /// gate before the site's own spire-deploy.yml: with the founder's trust
    /// domain when both can be read, else naming the sites that cannot.
    #[test]
    fn a_joiners_spire_federation_is_judged_again_on_the_nodes_effective_values() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        let gate = |ph: &[Phase]| {
            let g = ph
                .iter()
                .position(|p| {
                    p.kind == "GATE" && p.cmd.contains("spire-federation-effective-check.py")
                })
                .expect("the effective-values gate");
            let d = ph
                .iter()
                .position(|p| p.cmd.contains("spire-deploy.yml -e target=zagros_b_hosts"))
                .expect("the site's spire-deploy");
            assert!(
                g < d,
                "the gate runs before the site's own SPIRE server is deployed"
            );
            assert!(ph[g].cmd.contains("cd '") && ph[g].cmd.contains("/ops/ansible' && python3 ../scripts/spire-federation-effective-check.py zagros-b "), "{}", ph[g].cmd);
            assert!(
                ph[g].cmd.contains(" -i inventory/mgmt-hosts.ini"),
                "{}",
                ph[g].cmd
            );
            assert!(
                ph[g].label.contains("GB-482") && ph[g].label.contains("GB-468"),
                "{}",
                ph[g].label
            );
            ph[g].cmd.clone()
        };
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let cmd = gate(&core());
        assert!(
            cmd.contains("--unread zagros") && !cmd.contains("--founder-td"),
            "{cmd}"
        );
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        std::fs::write(
            gv.join("zagros_hosts/vars.yml"),
            "site_id: zagros\nsite_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        std::fs::write(gv.join("zagros_b_hosts/site.yml"), "site_id: zagros-b\n").unwrap();
        // Both trust domains read: the two sites declare their federation (GB-467).
        let decl = |td: &str, host: &str| {
            format!("spire_federation_enabled: true\nspire_federation_publish_bundle_endpoint: true\nspire_federation_bundle_host_bind: \"{{{{ mesh_ip_a }}}}\"\nspire_federates_with:\n  - trust_domain: {td}\n    endpoint_spiffe_id: \"spiffe://{td}/spire/server\"\n    bundle_endpoint_url: \"https://100.127.0.9:8444\"\n    bootstrap_from: {host}\n")
        };
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            decl("zagros.zagros.example.org", "mgmt-zagros-01"),
        )
        .unwrap();
        std::fs::write(
            gv.join("zagros_hosts/spire.yml"),
            decl("zagros-b.zagros.example.org", "node-x"),
        )
        .unwrap();
        let cmd = gate(&core());
        assert!(
            cmd.contains("--founder-td zagros.zagros.example.org") && !cmd.contains("--unread"),
            "{cmd}"
        );
    }

    /// A sibling's federation entry takes its bundle from `bootstrap_from`
    /// alone: an entry that also carries `bundle_b64` is refused (GB-467) in
    /// either site's group_vars.
    #[test]
    fn a_sibling_entry_carrying_a_pasted_bundle_is_refused() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        std::fs::write(
            gv.join("zagros_hosts/vars.yml"),
            "site_id: zagros\nsite_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        std::fs::write(gv.join("zagros_b_hosts/site.yml"), "site_id: zagros-b\n").unwrap();
        let decl = |td: &str, host: &str, extra: &str| {
            format!("spire_federation_enabled: true\nspire_federation_publish_bundle_endpoint: true\nspire_federation_bundle_host_bind: \"{{{{ mesh_ip_a }}}}\"\nspire_federates_with:\n  - trust_domain: {td}\n    endpoint_spiffe_id: \"spiffe://{td}/spire/server\"\n    bundle_endpoint_url: \"https://100.127.0.9:8444\"\n    bootstrap_from: {host}\n{extra}")
        };
        let code = || {
            plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .err()
                .and_then(|e| {
                    e.downcast_ref::<goat_errors::Coded>()
                        .map(|c| (c.code.clone(), c.to_string()))
                })
        };
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            decl("zagros.zagros.example.org", "mgmt-zagros-01", ""),
        )
        .unwrap();
        std::fs::write(
            gv.join("zagros_hosts/spire.yml"),
            decl("zagros-b.zagros.example.org", "node-x", ""),
        )
        .unwrap();
        assert_eq!(code(), None, "declared on both sides: planned");
        for (file, td, host) in [
            (
                "zagros_b_hosts",
                "zagros.zagros.example.org",
                "mgmt-zagros-01",
            ),
            ("zagros_hosts", "zagros-b.zagros.example.org", "node-x"),
        ] {
            std::fs::write(
                gv.join(format!("{file}/spire.yml")),
                decl(td, host, "    bundle_b64: \"AAAA\"\n"),
            )
            .unwrap();
            let (c, m) = code().unwrap_or_else(|| panic!("bundle_b64 in {file}: not refused"));
            assert_eq!(c, "GB-467", "{file}: {m}");
            assert!(
                m.contains("bundle_b64") && m.contains(&format!("group_vars/{file}")),
                "{file}: {m}"
            );
            std::fs::write(gv.join(format!("{file}/spire.yml")), decl(td, host, "")).unwrap();
        }
    }

    /// Gate row I3, ADR 1164: a joining site's core node runs the site's key
    /// service in standby, after its data router (which admits it) and its own
    /// SPIRE server (which issues its SVID): grant-keyd-deploy.yml, limited to
    /// the node, reading the standby the site declares in its own group_vars
    /// (grant-keyd is single-homed: ADR 1287, `single_homed_role` in
    /// ops/pins/fleet-pins.yaml), refused (GB-487) without it; only when the
    /// group pins an image that knows standby, the list of which is refused
    /// (GB-486) when it cannot be read; otherwise a SKIP line names the image
    /// to pin and the join goes on. Other classes run none.
    #[test]
    fn a_joiners_core_node_runs_its_key_service_in_standby() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let refused = || {
            plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .err()
                .and_then(|e| {
                    e.downcast_ref::<goat_errors::Coded>()
                        .map(|c| (c.code.clone(), c.to_string()))
                })
                .expect("refused")
        };
        // The standby is the site's declared state, in its own group_vars, so
        // every later run of the play keeps it: refused when absent, false, or
        // set in group_vars/all (which would make the founder's a standby too).
        std::fs::remove_file(gv.join("zagros_b_hosts/grant_keyd.yml")).unwrap();
        let (c, m) = refused();
        assert_eq!(c, "GB-487", "{m}");
        assert!(
            m.contains("grant_keyd_standby: true") && m.contains("group_vars/zagros_b_hosts"),
            "{m}"
        );
        std::fs::write(
            gv.join("zagros_b_hosts/grant_keyd.yml"),
            "grant_keyd_standby: false\n",
        )
        .unwrap();
        let (c, m) = refused();
        assert_eq!(c, "GB-487", "{m}");
        assert!(m.contains("designed, not built"), "{m}");
        assert!(
            m.contains("true, yes, on or 1"),
            "the values Ansible reads as true are named: {m}"
        );
        // What Ansible's bool reads as true is a standby here too.
        for yes in ["true", "True", "yes", "\"YES\"", "on", "'1'", "1"] {
            std::fs::write(
                gv.join("zagros_b_hosts/grant_keyd.yml"),
                format!("grant_keyd_standby: {yes}\n"),
            )
            .unwrap();
            assert!(
                plan(t.path(), &opts("zagros-b", "core", "zagros")).is_ok(),
                "grant_keyd_standby: {yes}"
            );
        }
        std::fs::write(gv.join("all.yml"), "grant_keyd_standby: \"yes\"\n").unwrap();
        assert_eq!(refused().0, "GB-487", "yes in group_vars/all");
        std::fs::remove_file(gv.join("all.yml")).unwrap();
        std::fs::write(
            gv.join("zagros_b_hosts/grant_keyd.yml"),
            "grant_keyd_standby: true\n",
        )
        .unwrap();
        std::fs::write(gv.join("all.yml"), "grant_keyd_standby: true\n").unwrap();
        let (c, m) = refused();
        assert_eq!(c, "GB-487", "{m}");
        assert!(m.contains("group_vars/all"), "{m}");
        std::fs::remove_file(gv.join("all.yml")).unwrap();
        // Only the core node runs the key service, so only its plan is judged.
        std::fs::remove_file(gv.join("zagros_b_hosts/grant_keyd.yml")).unwrap();
        assert!(plan(t.path(), &opts("zagros-b", "obs", "zagros")).is_ok());
        std::fs::write(
            gv.join("zagros_b_hosts/grant_keyd.yml"),
            "grant_keyd_standby: true\n",
        )
        .unwrap();
        // No image known to carry standby: a SKIP line naming what to pin, and
        // the join goes on to the steps after it.
        let ph = core();
        let skip = ph
            .iter()
            .position(|p| p.kind == "SKIP" && p.label.starts_with("[key service]"))
            .expect("skip line");
        assert!(ph[skip].label.contains("grant-keyd standby: skipped, needs grant_keyd_image >= a grant-keyd image built with standby (ops/goatbuilder/image-features.yaml is not in this checkout)"), "{}", ph[skip].label);
        assert!(ph.iter().all(|p| !p.cmd.contains("grant-keyd-deploy.yml")));
        assert!(
            ph[skip + 1..]
                .iter()
                .any(|p| p.cmd.contains("goat-coredns.yml")),
            "the join continues"
        );
        std::fs::create_dir_all(t.path().join("ops/goatbuilder")).unwrap();
        std::fs::write(
            t.path().join("ops/goatbuilder/image-features.yaml"),
            "grant-keyd:\n  standby:\n    images: []\n",
        )
        .unwrap();
        let ph = core();
        let skip = ph
            .iter()
            .find(|p| p.kind == "SKIP" && p.label.starts_with("[key service]"))
            .expect("skip line");
        assert!(
            skip.label
                .contains("(ops/goatbuilder/image-features.yaml lists none yet)"),
            "{}",
            skip.label
        );
        // A list that cannot be read is refused, not read as empty (GB-486).
        for bad in [
            "grant-keyd: [\n",
            "grant-keyd:\n  standby:\n    images: sha256:abc\n",
            "grant-keyd:\n  standby:\n    images: [7]\n",
        ] {
            std::fs::write(t.path().join("ops/goatbuilder/image-features.yaml"), bad).unwrap();
            let (c, m) = refused();
            assert_eq!(c, "GB-486", "{bad:?}: {m}");
            assert!(m.contains("ops/goatbuilder/image-features.yaml"), "{m}");
        }
        // The list names an image, and the group pins another: still skipped, naming both.
        let (old, new) = ("1".repeat(64), "2".repeat(64));
        std::fs::write(
            t.path().join("ops/goatbuilder/image-features.yaml"),
            format!("grant-keyd:\n  standby:\n    images: [\"sha256:{new}\"]\n"),
        )
        .unwrap();
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/pins.yml"),
            format!("grant_keyd_image: \"ghcr.io/example-org/grant-keyd@sha256:{old}\"\n"),
        )
        .unwrap();
        let ph = core();
        let skip = ph
            .iter()
            .find(|p| p.kind == "SKIP" && p.label.starts_with("[key service]"))
            .expect("skip line");
        assert!(
            skip.label.contains(&format!(">= grant-keyd@sha256:{new}"))
                && skip.label.contains(&format!("pins sha256:{old}")),
            "{}",
            skip.label
        );
        // Pinned to an image that knows standby: the step runs after the router
        // and the site's own SPIRE server, limited to the node, with the site's
        // declared state and no extra-var that would outrank it.
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/pins.yml"),
            format!("grant_keyd_image: \"ghcr.io/{{{{ ghcr_org }}}}/grant-keyd@sha256:{new}\"\n"),
        )
        .unwrap();
        let ph = core();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no phase runs {needle}"))
        };
        let (spire, router, keyd) = (
            at("spire-deploy.yml -e target=zagros_b_hosts"),
            at("zenoh-deploy.yml"),
            at("grant-keyd-deploy.yml"),
        );
        assert!(spire < router && router < keyd, "{spire} {router} {keyd}");
        assert_eq!((ph[keyd].n, ph[keyd].kind), (13, "A"));
        assert!(
            ph[keyd]
                .cmd
                .ends_with("grant-keyd-deploy.yml -e target=zagros_b_hosts -l node-x"),
            "{}",
            ph[keyd].cmd
        );
        assert!(
            !ph[keyd].cmd.contains("grant_keyd_standby"),
            "{}",
            ph[keyd].cmd
        );
        assert!(
            ph[keyd]
                .label
                .contains("grant_keyd_standby: true in group_vars/zagros_b_hosts"),
            "{}",
            ph[keyd].label
        );
        assert!(plan(t.path(), &opts("zagros-b", "obs", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("grant-keyd-deploy.yml")));
    }

    /// ADR 1164 D2: a joining site's SPIRE server and its founder's recognise
    /// each other by federation. With both trust domains readable, the plan
    /// is refused (GB-467) until both sites' group_vars declare it, naming
    /// each line per group; declared, the founder's server is deployed again,
    /// on the host the joining site names for its bundle, after the site's
    /// own SPIRE step and before the router. Not judged when a trust domain
    /// cannot be read.
    #[test]
    fn a_joiner_and_its_founder_federate_their_spire_servers() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros"));
        // No founder trust domain to read and no federation declared: a SKIP
        // line, no founder step.
        let ph = core().unwrap();
        assert!(ph.iter().all(|p| !p.label.contains("federates with")));
        assert!(ph.iter().any(|p| p.kind == "SKIP"
            && p.label
                .contains("neither site's group_vars declares SPIRE federation with the other")));
        // Federation declared by the joining site, the founder's trust domain unreadable: refused.
        std::fs::write(
            gv.join("zagros_b_hosts/fed.yml"),
            "spire_federation_enabled: true\n",
        )
        .unwrap();
        let e = core().expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-468"),
            "{e}"
        );
        assert!(e.to_string().contains("trust domain of zagros"), "{e}");
        std::fs::remove_file(gv.join("zagros_b_hosts/fed.yml")).unwrap();
        // The founder's entry naming this node counts; one for another site does not.
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        std::fs::write(gv.join("zagros_hosts/fed.yml"), "spire_federates_with:\n  - {trust_domain: other.example.org, bootstrap_from: other-core-1}\n").unwrap();
        assert!(core().is_ok());
        std::fs::write(gv.join("zagros_hosts/fed.yml"), "spire_federates_with:\n  - {trust_domain: zagros-b.example.org, bootstrap_from: node-x}\n").unwrap();
        assert_eq!(
            core()
                .err()
                .and_then(|e| e
                    .downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.clone()))
                .as_deref(),
            Some("GB-468")
        );
        std::fs::remove_file(gv.join("zagros_hosts/fed.yml")).unwrap();
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        std::fs::write(
            gv.join("zagros_hosts/vars.yml"),
            "site_id: zagros\nsite_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        std::fs::write(gv.join("zagros_b_hosts/site.yml"), "site_id: zagros-b\n").unwrap();
        let refused = || {
            core()
                .err()
                .and_then(|e| {
                    e.downcast_ref::<goat_errors::Coded>()
                        .map(|c| (c.code.clone(), c.to_string()))
                })
                .expect("refused")
        };
        let (code, m) = refused();
        assert_eq!(code, "GB-467", "{m}");
        for want in [
            "to group_vars/zagros_b_hosts/spire.yml",
            "to group_vars/zagros_hosts/spire.yml",
            "spire_federation_enabled: true",
            "trust_domain: zagros.zagros.example.org",
            "trust_domain: zagros-b.zagros.example.org",
            "bootstrap_from: node-x",
            "spiffe://zagros.zagros.example.org/spire/server",
        ] {
            assert!(m.contains(want), "{want:?} in {m}");
        }
        let decl = |td: &str, host: &str| {
            format!("spire_federation_enabled: true\nspire_federation_publish_bundle_endpoint: true\nspire_federation_bundle_host_bind: \"{{{{ mesh_ip_a }}}}\"\nspire_federates_with:\n  - trust_domain: {td}\n    endpoint_spiffe_id: \"spiffe://{td}/spire/server\"\n    bundle_endpoint_url: \"https://100.127.0.9:8444\"\n    bootstrap_from: {host}\n")
        };
        // Only the joining site declares it: the founder's lines are named.
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            decl("zagros.zagros.example.org", "mgmt-zagros-01"),
        )
        .unwrap();
        let (code, m) = refused();
        assert_eq!(code, "GB-467", "{m}");
        assert!(
            !m.contains("to group_vars/zagros_b_hosts")
                && m.contains("to group_vars/zagros_hosts/spire.yml"),
            "{m}"
        );
        // A bundle endpoint left on loopback.
        std::fs::write(
            gv.join("zagros_hosts/spire.yml"),
            decl("zagros-b.zagros.example.org", "node-x").replace("{{ mesh_ip_a }}", "127.0.0.1"),
        )
        .unwrap();
        assert_eq!(refused().0, "GB-467");
        // Both declare it: the founder's server is deployed again on the host
        // the joining site names, after the site's own server, before the router.
        std::fs::write(
            gv.join("zagros_hosts/spire.yml"),
            decl("zagros-b.zagros.example.org", "node-x"),
        )
        .unwrap();
        let ph = core().unwrap();
        let at = |f: &dyn Fn(&Phase) -> bool| ph.iter().position(f).expect("planned");
        let own = at(&|p| p.cmd.contains("spire-deploy.yml -e target=zagros_b_hosts"));
        let founder = at(&|p| p.cmd.contains("spire-deploy.yml -e target=zagros_hosts"));
        let router = at(&|p| p.cmd.contains("zenoh-deploy.yml"));
        // Before it, a gate proves the host already runs the founder's server;
        // after it, a gate proves each server holds the other's bundle.
        assert!(
            own < founder - 2 && founder + 2 == router,
            "{own} {founder} {router}"
        );
        let (before, password, after) = (&ph[founder - 2], &ph[founder - 1], &ph[founder + 1]);
        assert_eq!(
            (before.kind, password.kind, after.kind),
            ("GATE", "GATE", "GATE")
        );
        assert!(
            password.cmd.contains("GB-466") && password.cmd.contains("ZAGROS_SPIRE_DB_PASS"),
            "{}",
            password.cmd
        );
        assert!(
            ph[founder]
                .cmd
                .contains("'spire_db_password={{ lookup(\"env\", \"ZAGROS_SPIRE_DB_PASS\") }}'"),
            "{}",
            ph[founder].cmd
        );
        assert!(before.cmd.contains("spire-server-check.yml -e target=zagros_hosts -l mgmt-zagros-01 -e spire_expected_trust_domain=zagros.zagros.example.org"), "{}", before.cmd);
        for want in ["-l node-x -e spire_expected_trust_domain=zagros-b.zagros.example.org -e spire_expected_federated_bundle=zagros.zagros.example.org -e spire_check_bundle_endpoint_url=https://100.127.0.9:8444", "-l mgmt-zagros-01 -e spire_expected_trust_domain=zagros.zagros.example.org -e spire_expected_federated_bundle=zagros-b.zagros.example.org"] {
            assert!(after.cmd.contains(want), "{want:?} in {}", after.cmd);
        }
        let c = &ph[founder].cmd;
        for want in [
            "--match mgmt-zagros-01 --require GB-355",
            "spire-deploy.yml -e target=zagros_hosts -l mgmt-zagros-01 -e spire_enabled=true",
            "ZAGROS_PG_PASS",
        ] {
            assert!(c.contains(want), "{want:?} in {c}");
        }
        // A host pattern is not a host name.
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            decl("zagros.zagros.example.org", "mgmt-*"),
        )
        .unwrap();
        assert_eq!(refused().0, "GB-467");
        // Two entries for one trust domain.
        let one = decl("zagros.zagros.example.org", "mgmt-zagros-01");
        let entry = &one[one.find("  - trust_domain").unwrap()..];
        std::fs::write(gv.join("zagros_b_hosts/spire.yml"), format!("{one}{entry}")).unwrap();
        let (code, m) = refused();
        assert!(
            code == "GB-467"
                && m.contains(
                    "one spire_federates_with entry for zagros.zagros.example.org, not 2"
                ),
            "{m}"
        );
        // A URL whose port is not the endpoint's, behind a fragment or a path.
        for url in [
            "https://100.127.0.9:8443/#:8444",
            "https://100.127.0.9:8443/x:8444",
        ] {
            std::fs::write(
                gv.join("zagros_b_hosts/spire.yml"),
                one.replace("https://100.127.0.9:8444", url),
            )
            .unwrap();
            std::fs::write(
                gv.join("zagros_hosts/port.yml"),
                "spire_federation_bundle_host_port: \"8444\"\n",
            )
            .unwrap();
            assert_eq!(refused().0, "GB-467", "{url}");
        }
        // The founder publishes on another port than the entry names.
        std::fs::write(gv.join("zagros_b_hosts/spire.yml"), one.clone()).unwrap();
        std::fs::write(
            gv.join("zagros_hosts/port.yml"),
            "spire_federation_bundle_host_port: \"9443\"\n",
        )
        .unwrap();
        let (code, m) = refused();
        assert!(code == "GB-467" && m.contains(":9443"), "{m}");
        std::fs::remove_file(gv.join("zagros_hosts/port.yml")).unwrap();
        assert!(core().is_ok());
    }

    /// A joining site's group is a member of the goatnet it joins, in the pin
    /// tables (tutorial 2, "The pins"): the end-state model decides each
    /// pin-governed service there, health publishers included, and a site off
    /// the goatnet would get none of them. Refused before any phase (GB-582),
    /// naming the row to add; the lite sidecar counts as the fleet table does.
    #[test]
    fn a_joiner_whose_group_is_off_the_goatnets_members_is_refused() {
        let t = joiner_checkout();
        let pins = t.path().join("ops/pins");
        std::fs::create_dir_all(&pins).unwrap();
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros"));
        let code = |r: Result<Vec<Phase>>| {
            r.err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), c.to_string()))
            })
        };
        let not_582 = |r: Result<Vec<Phase>>| {
            assert!(code(r).is_none_or(|(c, m)| c != "GB-582" || panic!("{m}")))
        };
        // The founder's goatnet lists only the founder: refused, for every class.
        std::fs::write(
            pins.join("fleet-pins.yaml"),
            "goatnets:\n  zagros:\n    members: [zagros_hosts]\ncomponents: {}\n",
        )
        .unwrap();
        let (c, m) = code(core()).expect("refused");
        assert_eq!(c, "GB-582", "{m}");
        assert!(
            m.contains("zagros_b_hosts")
                && m.contains("goatnets.zagros.members")
                && m.contains("ops/pins/fleet-pins.yaml"),
            "{m}"
        );
        assert_eq!(
            code(plan(t.path(), &opts("zagros-b", "obs", "zagros")))
                .map(|(c, _)| c)
                .as_deref(),
            Some("GB-582")
        );
        // A grown goatlite's goatnet is in the lite sidecar: the fix names that table.
        std::fs::write(
            pins.join("fleet-pins.yaml"),
            "goatnets: {}\ncomponents: {}\n",
        )
        .unwrap();
        std::fs::write(
            pins.join("lite-pins.yaml"),
            "goatnets:\n  zagros:\n    members:\n      - zagros_hosts\ncomponents: {}\n",
        )
        .unwrap();
        let (c, m) = code(core()).expect("refused");
        assert!(
            c == "GB-582" && m.contains("ops/pins/lite-pins.yaml"),
            "{m}"
        );
        // Listed: passes this check.
        std::fs::write(pins.join("lite-pins.yaml"), "goatnets:\n  zagros:\n    members:\n      - zagros_hosts\n      - zagros_b_hosts\ncomponents: {}\n").unwrap();
        not_582(core());
    }

    /// The membership check fails closed: a joining site listed in another
    /// goatnet's members than its founder's is refused, naming both, and a pin
    /// table that is there and does not parse is refused, naming it, instead of
    /// being read as listing no one (GB-582).
    #[test]
    fn a_joiner_in_another_goatnet_or_an_unreadable_pin_table_is_refused() {
        let t = joiner_checkout();
        let pins = t.path().join("ops/pins");
        std::fs::create_dir_all(&pins).unwrap();
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros"));
        let code = |r: Result<Vec<Phase>>| {
            r.err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), c.to_string()))
            })
        };
        // Listed, in a different goatnet from the founder's.
        std::fs::write(pins.join("fleet-pins.yaml"), "goatnets:\n  zagros:\n    members: [zagros_hosts]\n  kavir:\n    members: [zagros_b_hosts]\ncomponents: {}\n").unwrap();
        let (c, m) = code(core()).expect("refused");
        assert_eq!(c, "GB-582", "{m}");
        assert!(
            m.contains("kavir")
                && m.contains("goatnets.zagros.members")
                && m.contains("ops/pins/fleet-pins.yaml"),
            "{m}"
        );
        // The lite sidecar is there and does not parse: refused, naming it,
        // even though the fleet table lists the site with its founder.
        std::fs::write(
            pins.join("fleet-pins.yaml"),
            "goatnets:\n  zagros:\n    members: [zagros_hosts, zagros_b_hosts]\ncomponents: {}\n",
        )
        .unwrap();
        std::fs::write(
            pins.join("lite-pins.yaml"),
            "goatnets:\n  zagros:\n    members: [zagros_hosts\n",
        )
        .unwrap();
        let (c, m) = code(core()).expect("refused");
        assert_eq!(c, "GB-582", "{m}");
        assert!(
            m.contains("ops/pins/lite-pins.yaml") && m.contains("does not parse"),
            "{m}"
        );
        // The lite sidecar is there and cannot be read as text: refused, naming
        // it and the read error. Only a table that is not in the checkout is
        // read as listing no one.
        std::fs::write(
            pins.join("lite-pins.yaml"),
            [0x67u8, 0x6f, 0xff, 0xfe, 0x0a],
        )
        .unwrap();
        let (c, m) = code(core()).expect("refused");
        assert_eq!(c, "GB-582", "{m}");
        assert!(
            m.contains("ops/pins/lite-pins.yaml") && m.contains("cannot be read"),
            "{m}"
        );
        std::fs::remove_file(pins.join("lite-pins.yaml")).unwrap();
        assert!(
            code(core()).is_none_or(|(c, m)| c != "GB-582" || panic!("{m}")),
            "a table not in the checkout lists none"
        );
    }

    /// ADR 1164 D1: a joining site runs SPIRE under its own trust domain. A
    /// name that resolves to the founder's (set in group_vars/all, or the same
    /// name in both sites' groups) is refused before any phase (GB-464); a name
    /// of each site's own, derived or pinned, passes; a templated name is not
    /// judged; only the core node is.
    #[test]
    fn a_joiner_under_the_founders_spire_trust_domain_is_refused() {
        let t = joiner_checkout();
        let gv = t.path().join("ops/ansible/group_vars");
        let core = || plan(t.path(), &opts("zagros-b", "core", "zagros"));
        let code = |r: Result<Vec<Phase>>| {
            r.err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), c.to_string()))
            })
        };
        // Passing GB-464; GB-467 (the two servers' federation) may still refuse.
        let not_464 = |r: Result<Vec<Phase>>| {
            assert!(code(r).is_none_or(|(c, m)| c != "GB-464" || panic!("{m}")))
        };
        // Derived per site: site_id differs, so the names differ.
        std::fs::create_dir_all(gv.join("zagros_hosts")).unwrap();
        std::fs::write(
            gv.join("zagros_hosts/vars.yml"),
            "site_id: zagros\nsite_dns_zone: zagros.example.org\n",
        )
        .unwrap();
        std::fs::write(gv.join("zagros_b_hosts/site.yml"), "site_id: zagros-b\n").unwrap();
        not_464(core());
        // Each site pins its own name.
        std::fs::write(
            gv.join("zagros_hosts/spire.yml"),
            "spire_trust_domain: zagros.zagros.lan\n",
        )
        .unwrap();
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            "spire_trust_domain: zagros-b.zagros.lan\n",
        )
        .unwrap();
        not_464(core());
        // The same name in both sites' groups.
        std::fs::write(
            gv.join("zagros_b_hosts/spire.yml"),
            "spire_trust_domain: zagros.zagros.lan\n",
        )
        .unwrap();
        let (c, m) = code(core()).expect("refused");
        assert_eq!(c, "GB-464", "{m}");
        assert!(
            m.contains("zagros.zagros.lan") && m.contains("group_vars/zagros_b_hosts"),
            "{m}"
        );
        // Set once for the whole goatnet in group_vars/all.
        for f in ["zagros_hosts/spire.yml", "zagros_b_hosts/spire.yml"] {
            std::fs::remove_file(gv.join(f)).unwrap();
        }
        std::fs::create_dir_all(gv.join("all")).unwrap();
        std::fs::write(
            gv.join("all/spire.yml"),
            "spire_trust_domain: zagros.zagros.lan\n",
        )
        .unwrap();
        let (c, m) = code(core()).expect("refused");
        assert_eq!(c, "GB-464", "{m}");
        assert!(m.contains("set in group_vars/all"), "{m}");
        // Only the core node runs a site's SPIRE server; other classes are not judged.
        not_464(plan(t.path(), &opts("zagros-b", "obs", "zagros")));
        // A templated name is not resolved here, so it is not judged.
        std::fs::write(
            gv.join("all/spire.yml"),
            "spire_trust_domain: \"{{ goatnet_name }}.zagros.lan\"\n",
        )
        .unwrap();
        core().unwrap();
    }

    /// The joiner's bootstrap passes carry site_id as a play variable (the
    /// generic wrapper, or the site's own wrapper when it keeps one), never as
    /// `-e site_id`, which would reach every host and leave the Spock roles
    /// with no peer. Ory is staged across both sides in the order that lets
    /// each step pass: joiner node + repset, founder subscription, joiner
    /// subscription + reconcile.
    #[test]
    fn a_joiner_bootstraps_with_a_play_var_and_stages_ory() {
        let t = joiner_checkout();
        let o = opts("zagros-b", "core", "zagros");
        let ph = plan(t.path(), &o).unwrap();
        // The bootstrap passes and Ory's staging; the seed checks between them are tested on their own.
        let core: Vec<&Phase> = ph
            .iter()
            .filter(|p| {
                p.label.contains("[core, joiner]")
                    && !p.cmd.contains("spock-seed-current-check.yml")
                    && !p.cmd.contains("spock-join-replication-declared.yml")
                    && !p.cmd.contains("spock-drift-watch.yml")
            })
            .collect();
        assert_eq!(
            core.len(),
            7,
            "{:?}",
            core.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        // Once the seed has reached the wire: drift-watch at the founder, then
        // at the node, each without a peer override, so each reads every peer
        // site its own group_vars wire (ADR 1205 D10's alert counts each one).
        let after = ph
            .iter()
            .position(|p| p.cmd.contains("seed_check_phase=after"))
            .unwrap();
        let drift: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.cmd.contains("spock-drift-watch.yml"))
            .collect();
        assert_eq!(
            drift.len(),
            2,
            "{:?}",
            drift.iter().map(|p| &p.cmd).collect::<Vec<_>>()
        );
        assert!(
            drift[0]
                .cmd
                .ends_with("spock-drift-watch.yml --limit zagros_hosts"),
            "{}",
            drift[0].cmd
        );
        assert!(
            drift[1]
                .cmd
                .ends_with("spock-drift-watch.yml --limit node-x"),
            "{}",
            drift[1].cmd
        );
        assert!(drift
            .iter()
            .all(|p| !p.cmd.contains("inter_site_spock_peers") && p.kind == "A" && p.n == 13));
        assert!(
            ph[after + 1]
                .cmd
                .contains("spock-drift-watch.yml --limit zagros_hosts"),
            "{}",
            ph[after + 1].label
        );
        for i in [0, 3] {
            assert!(
                core[i]
                    .cmd
                    .contains("-l node-x site-bootstrap-for.yml -e bootstrap_site=zagros-b "),
                "{}",
                core[i].cmd
            );
            assert!(!core[i].cmd.contains("-e site_id="), "{}", core[i].cmd);
            assert!(
                core[i].cmd.contains("_PG_PASS\")"),
                "secrets still reach the play: {}",
                core[i].cmd
            );
            // A joiner mints no account: no bootstrap owner, so no OWNER_EMAIL to set.
            assert!(
                !core[i].cmd.contains("bootstrap_owner_email")
                    && !core[i].cmd.contains("OWNER_EMAIL"),
                "{}",
                core[i].cmd
            );
        }
        assert!(
            core[0].cmd.contains("-e participates_in_spock=false"),
            "{}",
            core[0].cmd
        );
        assert!(
            core[3]
                .cmd
                .contains("-e ory_spock_wire_subscriptions=false"),
            "{}",
            core[3].cmd
        );
        assert!(
            core[4]
                .cmd
                .contains("spock-mesh-wire.yml --limit zagros_hosts")
                && core[4]
                    .cmd
                    .contains("\"inter_site_spock_peers\":[\"zagros-b\"]")
                && core[4]
                    .cmd
                    .contains("\"ory_spock_reconcile_history\":false"),
            "{}",
            core[4].cmd
        );
        // The founder's hub-directive applier, after the founder-side mirror
        // installed the ledger (ADR 1311).
        assert!(
            core[5]
                .cmd
                .ends_with("site-bootstrap-for.yml -e bootstrap_site=zagros --tags hub-directives"),
            "{}",
            core[5].cmd
        );
        assert!(
            core[6].cmd.ends_with("spock-mesh-wire.yml --limit node-x"),
            "{}",
            core[6].cmd
        );
        assert!(!core[4].cmd.contains("-e site_id") && !core[6].cmd.contains("-e site_id"));

        // A site that keeps its own wrapper gets it.
        std::fs::write(t.path().join("ops/ansible/zagros-b-bootstrap.yml"), "---\n").unwrap();
        let ph = plan(t.path(), &o).unwrap();
        let core: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.label.contains("[core, joiner]") && p.kind != "GATE")
            .collect();
        assert!(
            core[0]
                .cmd
                .contains("-l node-x zagros-b-bootstrap.yml -e 'postgres_superuser_password="),
            "{}",
            core[0].cmd
        );
    }

    /// Phase 15 is standup's acceptance line: the end-state model into the
    /// state directory, the values, then the rows with `--endstate`.
    #[test]
    fn phase_15_derives_the_end_state_and_passes_it_to_the_rows() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let last = ph.last().unwrap();
        assert_eq!(last.n, 15);
        let model = format!(
            "{}/endstate-zagros-b.json",
            crate::settings::state_dir_abs(t.path())
        );
        assert!(
            last.cmd
                .contains(&format!("endstate.py' model zagros-b > '{model}' && ")),
            "{}",
            last.cmd
        );
        assert!(
            last.cmd
                .contains(&format!("--endstate '{model}' --all-eligible --by-layer")),
            "{}",
            last.cmd
        );
    }

    /// Pass 1 runs site-bootstrap's `stack` plays only: the `after-ory` plays
    /// end on the management service, which waits for Hydra, and Ory is the
    /// next step. Pass 3, after Ory, runs the `after-ory` plays only, as
    /// standup's joiner does: the stack plays read nothing pass 3 changes.
    #[test]
    fn pass_1_runs_the_stack_plays_only_and_pass_3_the_after_ory_plays() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let core: Vec<&Phase> = ph
            .iter()
            .filter(|p| {
                p.label.contains("[core, joiner]")
                    && !p.cmd.contains("spock-join-replication-declared.yml")
            })
            .collect();
        assert!(
            core[0].label.contains("pass 1") && core[0].cmd.ends_with(" --skip-tags after-ory"),
            "{}",
            core[0].cmd
        );
        assert!(
            core[1].cmd.contains("ory-deploy.yml"),
            "Ory follows pass 1: {}",
            core[1].cmd
        );
        assert!(
            core[4].label.contains("pass 3")
                && core[4]
                    .cmd
                    .ends_with(" -e ory_spock_wire_subscriptions=false --skip-tags stack"),
            "{}",
            core[4].cmd
        );
    }

    /// A stand-in for the end-state model: prints `services` (JSON) as the
    /// model's services, whatever site it is asked about.
    /// Every file under `dir`, recursively.
    fn walkdir_files(dir: &Path) -> Vec<std::path::PathBuf> {
        let mut out = Vec::new();
        let mut stack = vec![dir.to_path_buf()];
        while let Some(d) = stack.pop() {
            for e in std::fs::read_dir(&d).unwrap().flatten() {
                let p = e.path();
                if p.is_dir() {
                    stack.push(p);
                } else {
                    out.push(p);
                }
            }
        }
        out
    }

    fn fake_model(repo: &Path, services: &str) {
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

    /// Gate row I3, the health publishers: after the data router, a joiner's
    /// core node runs each health publisher the end-state model marks present
    /// at the site, in a fixed order, for the site's core group limited to the
    /// node; one marked absent or undecided does not run. A publisher marked
    /// present whose play is not in the checkout is refused at plan time
    /// (GB-288). With no model to read, the plan says so on a SKIP line.
    #[test]
    fn a_joiners_core_node_runs_the_publishers_the_model_marks_present() {
        let t = joiner_checkout();
        // No model: a SKIP line says the publishers are not deployed, and why.
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let skip = ph
            .iter()
            .find(|p| p.label.starts_with("[health publishers]"))
            .expect("a line for the publishers");
        assert_eq!(skip.kind, "SKIP");
        assert!(skip.label.contains("not read"), "{}", skip.label);
        // The model marks fabric-crawler and fabric-health present, mesh-health absent, time-health undecided.
        fake_model(
            t.path(),
            r#"{"fabric-crawler": {"present": true}, "fabric-health": {"present": true}, "mesh-health": {"present": false}, "time-health": {"present": null}}"#,
        );
        // Each present publisher's leaf is in the manifest (GB-364 otherwise).
        std::fs::write(t.path().join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: fabric-crawler\n    cn: fabric-crawler\n").unwrap();
        for play in ["fabric-health-deploy.yml", "fabric-crawler-deploy.yml"] {
            std::fs::write(t.path().join("ops/ansible").join(play), "---\n").unwrap();
        }
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let pubs: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.label.starts_with("[health publishers]"))
            .collect();
        assert_eq!(
            pubs.len(),
            2,
            "{:?}",
            pubs.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert!(
            pubs[0]
                .cmd
                .ends_with("fabric-health-deploy.yml -e target=zagros_b_hosts -l node-x"),
            "{}",
            pubs[0].cmd
        );
        assert!(
            pubs[1]
                .cmd
                .ends_with("fabric-crawler-deploy.yml -e target=zagros_b_hosts -l node-x"),
            "{}",
            pubs[1].cmd
        );
        assert!(pubs.iter().all(|p| p.n == 13 && p.kind == "A"));
        let router = ph
            .iter()
            .position(|p| p.cmd.contains("zenoh-deploy.yml"))
            .unwrap();
        assert!(
            ph.iter()
                .position(|p| p.cmd.contains("fabric-health-deploy.yml"))
                .unwrap()
                > router
        );
        // Present, and no play in the checkout: refused when the plan is made.
        std::fs::remove_file(t.path().join("ops/ansible/fabric-crawler-deploy.yml")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-288"),
            "{e}"
        );
        assert!(e.to_string().contains("fabric-crawler"), "{e}");
    }

    /// Gate row I3 (#725): a joining site that declares its own MinIO and
    /// audit subscriber gets both on its core node, in phase 13 after the
    /// health publishers, MinIO first, each limited to the node; neither is
    /// then named as a service no step builds. Each credential their plays
    /// read is required in phase 3, before the node changes (GB-462), by name.
    /// Not declared: nothing is added.
    #[test]
    fn a_joiners_core_node_deploys_its_declared_minio_then_audit_subscriber() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        std::fs::write(a.join("fabric-health-deploy.yml"), "---\n").unwrap();
        // The plays name the variables that read the credentials; the site's
        // group_vars say which environment variables hold them.
        std::fs::write(
            a.join("minio-bootstrap.yml"),
            "---\n# minio_root_user minio_root_password\n",
        )
        .unwrap();
        std::fs::write(
            a.join("audit-subscriber-deploy.yml"),
            "---\n# audit_subscriber_s3_access_key\n",
        )
        .unwrap();
        let gv = a.join("group_vars/zagros_b_hosts/storage.yml");
        std::fs::write(&gv, "minio_root_user: \"{{ lookup('env', 'ZAGROS_B_MINIO_ROOT_USER') }}\"\nminio_root_password: \"{{ lookup('env', 'ZAGROS_B_MINIO_ROOT_PASSWORD') }}\"\naudit_subscriber_s3_access_key: \"{{ lookup('env', 'ZAGROS_B_AUDIT_SUBSCRIBER_S3_ACCESS_KEY') }}\"\n").unwrap();
        std::fs::write(t.path().join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: audit-subscriber\n    cn: audit-subscriber\n").unwrap();
        // Declared at the site, but on another of its machines: not this run's.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "minio": {"present": true, "class": "mgmt", "hosts": ["node-y"]}, "audit-subscriber": {"present": true, "class": "mgmt", "hosts": ["node-y"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter().all(|p| !p.label.starts_with("[site storage]")),
            "{:#?}",
            ph.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        // Not declared: no storage step and no storage gate.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "minio": {"present": false, "class": "mgmt", "hosts": ["node-x"]}, "audit-subscriber": {"present": null, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter().all(|p| !p.label.starts_with("[site storage]")),
            "{:#?}",
            ph.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        // Declared: both, in order, after the publishers.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "minio": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "audit-subscriber": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |play: &str| {
            ph.iter()
                .position(|p| {
                    p.n == 13
                        && p.cmd
                            .ends_with(&format!("{play} -e target=zagros_b_hosts -l node-x"))
                })
                .unwrap_or_else(|| {
                    panic!(
                        "{play} not run: {:#?}",
                        ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                    )
                })
        };
        let (publisher, minio, audit) = (
            at("fabric-health-deploy.yml"),
            at("minio-bootstrap.yml"),
            at("audit-subscriber-deploy.yml"),
        );
        assert!(
            publisher < minio && minio < audit,
            "publishers, then MinIO, then the audit subscriber"
        );
        assert_eq!(ph[minio].kind, "A");
        assert!(
            ph[minio]
                .label
                .starts_with("[site storage] minio (minio-bootstrap.yml)"),
            "{}",
            ph[minio].label
        );
        // Each credential, by name, gated in phase 3 before any later phase.
        let gates: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.label.starts_with("[site storage]") && p.kind == "GATE")
            .collect();
        let first_later = ph.iter().position(|p| p.n > 3).unwrap();
        for env in [
            "ZAGROS_B_MINIO_ROOT_USER",
            "ZAGROS_B_MINIO_ROOT_PASSWORD",
            "ZAGROS_B_AUDIT_SUBSCRIBER_S3_ACCESS_KEY",
        ] {
            let g = gates
                .iter()
                .find(|g| g.cmd.contains(&format!("require-secret.sh' GB-462 {env} ")))
                .unwrap_or_else(|| {
                    panic!(
                        "no gate for {env}: {:#?}",
                        gates.iter().map(|g| &g.cmd).collect::<Vec<_>>()
                    )
                });
            assert_eq!(g.n, 3);
            assert!(g.cmd.contains("/ops/scripts/with-secrets' "), "{}", g.cmd);
            assert!(ph.iter().position(|p| std::ptr::eq(p, *g)).unwrap() < first_later);
        }
        // A name that is not a variable name is refused before any command is
        // built from it (GB-462), naming the file it came from: here the real
        // audit subscriber's role computes its S3 key's name from a site_id
        // that carries shell.
        let real = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible");
        std::fs::copy(
            real.join("audit-subscriber-deploy.yml"),
            a.join("audit-subscriber-deploy.yml"),
        )
        .unwrap();
        for role in ["audit-subscriber", "rollback-ledger"] {
            for f in walkdir_files(&real.join("roles").join(role)) {
                let dest = a
                    .join("roles")
                    .join(role)
                    .join(f.strip_prefix(real.join("roles").join(role)).unwrap());
                std::fs::create_dir_all(dest.parent().unwrap()).unwrap();
                std::fs::copy(&f, &dest).unwrap();
            }
        }
        std::fs::write(&gv, "site_id: \"zagros-b$(touch /tmp/pwned)\"\naudit_subscriber_s3_endpoint: \"http://127.0.0.1:9000\"\n").unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros"))
            .expect_err("a hostile name is refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-462"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("ops/ansible/group_vars/zagros_b_hosts/storage.yml"),
            "{e}"
        );
        std::fs::write(
            a.join("audit-subscriber-deploy.yml"),
            "---\n# audit_subscriber_s3_access_key\n",
        )
        .unwrap();
        std::fs::remove_dir_all(a.join("roles")).unwrap();
        std::fs::write(&gv, "minio_root_user: \"{{ lookup('env', 'ZAGROS_B_MINIO_ROOT_USER') }}\"\nminio_root_password: \"{{ lookup('env', 'ZAGROS_B_MINIO_ROOT_PASSWORD') }}\"\naudit_subscriber_s3_access_key: \"{{ lookup('env', 'ZAGROS_B_AUDIT_SUBSCRIBER_S3_ACCESS_KEY') }}\"\n").unwrap();
        // Built, so not named as a service no step builds.
        let rows = not_run_rows(t.path(), &opts("zagros-b", "core", "zagros"));
        assert!(
            !rows
                .iter()
                .any(|d| d.starts_with("minio ") || d.starts_with("audit-subscriber ")),
            "{rows:#?}"
        );
        // The audit subscriber with no leaf in the manifest: refused at plan time (GB-463).
        std::fs::write(t.path().join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n").unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-463"),
            "{e}"
        );
        assert!(e.to_string().contains("audit-subscriber"), "{e}");
        // Declared, and no play in the checkout: refused at plan time (GB-463).
        std::fs::remove_file(a.join("minio-bootstrap.yml")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-463"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("minio (ops/ansible/minio-bootstrap.yml)"),
            "{e}"
        );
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

    #[test]
    fn a_joiners_core_node_runs_its_admin_surfaces_once_a_write_class_opens() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "id-admin-console-deploy.yml",
            "onboard-runner-deploy.yml",
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("id-admin-console-deploy.yml"),
            "---\n# id_admin_console_kratos_admin_token\n",
        )
        .unwrap();
        let gv = a.join("group_vars/zagros_b_hosts/island.yml");
        let island = "island_write_classes: [1]\ngoatnet_hub_site: zagros\nid_admin_console_kratos_admin_token: \"{{ lookup('env', 'ZAGROS_B_KRATOS_ADMIN_TOKEN') }}\"\n";
        std::fs::write(&gv, island).unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        g3_record(t.path(), &["1"]);
        let surfaces = r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#;
        // Still gaps in the model (no class open): no admin step.
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": {"row": "I1, I4", "why": "w"}}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": {"row": "I1, I4", "why": "w"}}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter().all(|p| !p.label.starts_with("[admin surfaces]")),
            "{:#?}",
            ph.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        // Present, with no gap: the three, in order, limited to the node.
        fake_model(t.path(), surfaces);
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |play: &str| {
            ph.iter()
                .position(|p| {
                    p.n == 13
                        && p.cmd
                            .contains(&format!(" {play} -e target=zagros_b_hosts -l node-x"))
                })
                .unwrap_or_else(|| {
                    panic!(
                        "{play} not run: {:#?}",
                        ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                    )
                })
        };
        let (portal, console, runner) = (
            at("portal-deploy.yml"),
            at("id-admin-console-deploy.yml"),
            at("onboard-runner-deploy.yml"),
        );
        // The portal's and the console's stores provision their databases as
        // the Postgres superuser: those two plays get the site's password, as
        // the spire, ory and obs steps do, and phase 3 requires it by name.
        let pg = "-e 'postgres_superuser_password={{ lookup(\"env\", \"ZAGROS_B_PG_PASS\") }}'";
        assert!(
            ph[portal].cmd.ends_with(pg) && ph[console].cmd.ends_with(pg),
            "{}\n{}",
            ph[portal].cmd,
            ph[console].cmd
        );
        assert!(
            !ph[runner].cmd.contains("postgres_superuser_password"),
            "the runner keeps no database: {}",
            ph[runner].cmd
        );
        let pg_gate = ph
            .iter()
            .find(|p| {
                p.kind == "GATE"
                    && p.cmd
                        .contains("require-secret.sh' GB-480 ZAGROS_B_PG_PASS ")
            })
            .unwrap_or_else(|| {
                panic!(
                    "no GB-480 gate for the Postgres password: {:#?}",
                    ph.iter()
                        .filter(|p| p.kind == "GATE")
                        .map(|p| &p.cmd)
                        .collect::<Vec<_>>()
                )
            });
        assert_eq!(pg_gate.n, 3);
        assert!(
            portal < console && console < runner,
            "portal, then the console, then the runner"
        );
        assert_eq!(ph[console].kind, "A");
        assert!(
            ph[console]
                .label
                .starts_with("[admin surfaces] id-admin-console (id-admin-console-deploy.yml)"),
            "{}",
            ph[console].label
        );
        // The console's client at the hub: checked in phase 3, written in
        // phase 13 between the portal and the console, which signs in with it.
        let hub_args = "site-oidc-client-at-hub.yml -e target=zagros_hosts -e joining_site_group=zagros_b_hosts -e site_oidc_surface=id-console";
        let hub_tail = "-e joining_site_id=zagros-b -e expected_goatnet_hub=zagros";
        let check = ph
            .iter()
            .position(|p| {
                p.cmd.contains(&format!(
                    "{hub_args} -e site_oidc_client_check_only=true {hub_tail}"
                ))
            })
            .unwrap_or_else(|| {
                panic!(
                    "no hub check: {:#?}",
                    ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                )
            });
        assert_eq!((ph[check].n, ph[check].kind), (3, "GATE"));
        assert!(
            ph[check].cmd.contains(
                "GB-513: the hub refused the checks for the id-console client of zagros-b"
            ),
            "{}",
            ph[check].cmd
        );
        let write = ph
            .iter()
            .position(|p| {
                p.cmd.contains(&format!(
                    "{hub_args} -e site_oidc_client_check_only=false {hub_tail}"
                ))
            })
            .unwrap_or_else(|| {
                panic!(
                    "no hub write: {:#?}",
                    ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                )
            });
        assert_eq!((ph[write].n, ph[write].kind), (13, "A"));
        assert!(
            portal < write && write + 1 == console,
            "the client is written at the hub just before the console's play"
        );
        assert!(ph[console].cmd.contains(" -e target=zagros_b_hosts -l node-x -e id_admin_console_oidc_client_at_hub=true -e 'id_admin_console_oauth2_proxy_oidc_client_id=id-console-{{ site_id }}' "), "{}", ph[console].cmd);
        for other in [portal, runner] {
            assert!(
                !ph[other].cmd.contains("oidc_client_at_hub")
                    && !ph[other].cmd.contains("site-oidc-client-at-hub.yml"),
                "{}",
                ph[other].cmd
            );
        }
        assert_eq!(
            ph.iter()
                .filter(|p| p.cmd.contains("site-oidc-client-at-hub.yml"))
                .count(),
            2,
            "one check and one write"
        );
        let g = ph
            .iter()
            .find(|p| {
                p.kind == "GATE"
                    && p.cmd
                        .contains("require-secret.sh' GB-480 ZAGROS_B_KRATOS_ADMIN_TOKEN ")
            })
            .unwrap_or_else(|| {
                panic!(
                    "no GB-480 gate: {:#?}",
                    ph.iter()
                        .filter(|p| p.kind == "GATE")
                        .map(|p| &p.cmd)
                        .collect::<Vec<_>>()
                )
            });
        assert_eq!(g.n, 3);
        assert!(
            g.label
                .starts_with("[admin surfaces] ZAGROS_B_KRATOS_ADMIN_TOKEN"),
            "{}",
            g.label
        );
        let rows = not_run_rows(t.path(), &opts("zagros-b", "core", "zagros"));
        assert!(
            !rows.iter().any(|d| d.starts_with("portal ")
                || d.starts_with("id-admin-console ")
                || d.starts_with("onboard-runner ")),
            "{rows:#?}"
        );
        // Each missing piece the guard needs: refused before any phase (GB-479).
        let refused = |why: &str| {
            let e = plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .err()
                .unwrap_or_else(|| panic!("{why}: not refused"));
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-479"),
                "{why}: {e}"
            );
            e.to_string()
        };
        std::fs::write(a.join("host_vars/node-x.yml"), "router_role: B\n").unwrap();
        assert!(refused("no site").contains("goatnet_site, in host_vars/node-x"));
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        std::fs::write(
            &gv,
            island.replace("island_write_classes: [1]", "island_write_classes: []"),
        )
        .unwrap();
        assert!(refused("no class").contains("island_write_classes"));
        std::fs::write(&gv, island.replace("goatnet_hub_site: zagros\n", "")).unwrap();
        assert!(refused("no hub").contains("goatnet_hub_site"));
        std::fs::write(&gv, island).unwrap();
        // No hub play in the checkout: GB-513, before any phase.
        std::fs::remove_file(a.join("site-oidc-client-at-hub.yml")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-513"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("ops/ansible/site-oidc-client-at-hub.yml"),
            "{e}"
        );
        // Without the id console, no hub play is needed and none runs.
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            !ph.iter()
                .any(|p| p.cmd.contains("site-oidc-client-at-hub.yml")),
            "{:#?}",
            ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
        );
        std::fs::write(a.join("site-oidc-client-at-hub.yml"), "---\n").unwrap();
        fake_model(t.path(), surfaces);
        // Declared, and no play in the checkout: GB-463.
        std::fs::remove_file(a.join("onboard-runner-deploy.yml")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-463"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("onboard-runner (ops/ansible/onboard-runner-deploy.yml)"),
            "{e}"
        );
    }

    /// GBI-41: the console's Traefik router is rendered only by the site's
    /// Traefik play, so the console's play is followed at once by it, limited
    /// to the node: lan-traefik-routes.yml at a LAN site, traefik-acme.yml at
    /// an internet site (dashboard_cert_delivery_mode: acme).
    #[test]
    fn a_joiners_console_is_followed_by_its_sites_traefik_router() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "id-admin-console-deploy.yml",
            "onboard-runner-deploy.yml",
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("id-admin-console-deploy.yml"),
            "---\n# id_admin_console_kratos_admin_token\n",
        )
        .unwrap();
        std::fs::write(a.join("group_vars/zagros_b_hosts/island.yml"), "island_write_classes: [1]\ngoatnet_hub_site: zagros\nid_admin_console_kratos_admin_token: \"{{ lookup('env', 'ZAGROS_B_KRATOS_ADMIN_TOKEN') }}\"\n").unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        g3_record(t.path(), &["1"]);
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let console_at = |ph: &[Phase]| {
            ph.iter()
                .position(|p| {
                    p.n == 13
                        && p.cmd.contains(
                            " id-admin-console-deploy.yml -e target=zagros_b_hosts -l node-x",
                        )
                })
                .unwrap_or_else(|| {
                    panic!(
                        "the console's play is not run: {:#?}",
                        ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                    )
                })
        };
        // A LAN site: lan-traefik-routes.yml, limited to the node, right after it.
        std::fs::write(a.join("lan-traefik-routes.yml"), "---\n").unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let console = console_at(&ph);
        let next = ph
            .get(console + 1)
            .unwrap_or_else(|| panic!("nothing after the console's play"));
        assert_eq!((next.n, next.kind), (13, "A"));
        assert!(next.cmd.ends_with(" lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -e lan_routes_check_console_dns=true -l node-x"), "{}", next.cmd);
        assert!(next.label.starts_with("[admin surfaces] id-admin-console's Traefik router (lan-traefik-routes.yml), limited to the node"), "{}", next.label);
        let acme_after: Vec<&String> = ph[console..]
            .iter()
            .map(|p| &p.cmd)
            .filter(|c| c.contains(" traefik-acme.yml "))
            .collect();
        assert!(
            acme_after.is_empty(),
            "a LAN site runs traefik-acme.yml after the console: {acme_after:#?}"
        );
        // An internet site: traefik-acme.yml, limited to the node, right after it.
        let vars = a.join("group_vars/zagros_b_hosts/vars.yml");
        let text = std::fs::read_to_string(&vars).unwrap();
        std::fs::write(&vars, format!("{text}dashboard_cert_delivery_mode: acme\n")).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let console = console_at(&ph);
        let next = ph
            .get(console + 1)
            .unwrap_or_else(|| panic!("nothing after the console's play"));
        assert_eq!((next.n, next.kind), (13, "A"));
        assert!(
            next.cmd
                .ends_with(" traefik-acme.yml -e target=zagros_b_hosts -l node-x"),
            "{}",
            next.cmd
        );
        assert!(next.label.starts_with("[admin surfaces] id-admin-console's Traefik router (traefik-acme.yml), limited to the node"), "{}", next.label);
        let after: Vec<&Phase> = ph[console + 1..]
            .iter()
            .filter(|p| p.cmd.contains("traefik-acme.yml"))
            .collect();
        assert_eq!(
            after.len(),
            1,
            "one Traefik step after the console: {:#?}",
            after.iter().map(|p| &p.cmd).collect::<Vec<_>>()
        );
    }

    /// The goatnet's hub is the founder, zagros: its group declares its
    /// site_id and names itself the hub, and the checkout has the play that
    /// writes a joining site's id console client there.
    fn console_hub_at_founder(repo: &Path) {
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

    /// The gate G3 record the admin-write guard reads
    /// (`ops/ansible/files/island-write-class-g3.json`), with `passed` the
    /// classes that have passed.
    fn g3_record(repo: &Path, passed: &[&str]) {
        let map: serde_json::Map<String, serde_json::Value> = ["1", "2", "3", "4", "5"]
            .iter()
            .map(|c| (c.to_string(), serde_json::Value::Bool(passed.contains(c))))
            .collect();
        let f = repo.join("ops/ansible/files");
        std::fs::create_dir_all(&f).unwrap();
        std::fs::write(
            f.join("island-write-class-g3.json"),
            serde_json::json!({ "passed": map }).to_string(),
        )
        .unwrap();
    }

    /// Gate row I4: a class is opened only once its gate G3 has passed. When
    /// island_write_classes lists a class the G3 record does not pass, or
    /// there is no record, the run is refused before any phase (GB-475),
    /// naming the class: the admin-write guard would refuse every admin
    /// surface at the node.
    #[test]
    fn a_listed_class_whose_g3_has_not_passed_is_refused_before_any_phase() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "id-admin-console-deploy.yml",
            "onboard-runner-deploy.yml",
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("group_vars/zagros_b_hosts/island.yml"),
            "island_write_classes: [1, 3]\ngoatnet_hub_site: zagros\n",
        )
        .unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let refused = |why: &str| {
            let e = plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .err()
                .unwrap_or_else(|| panic!("{why}: not refused"));
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-475"),
                "{why}: {e}"
            );
            e.to_string()
        };
        let e = refused("no record");
        assert!(
            e.contains("ops/ansible/files/island-write-class-g3.json"),
            "{e}"
        );
        g3_record(t.path(), &["1"]);
        let e = refused("class 3 not passed");
        assert!(e.contains("class 3") && !e.contains("class 1"), "{e}");
        assert!(
            e.contains("ops/ansible/group_vars/zagros_b_hosts/island.yml"),
            "names where the list is: {e}"
        );
        // A record whose value is not exactly true does not pass the class.
        std::fs::write(
            a.join("files/island-write-class-g3.json"),
            r#"{"passed": {"1": true, "3": "true"}}"#,
        )
        .unwrap();
        assert!(refused("a string").contains("class 3"));
        // A class listed twice, not side by side, is named once.
        std::fs::write(
            a.join("group_vars/zagros_b_hosts/island.yml"),
            "island_write_classes: [3, 2, 3]\ngoatnet_hub_site: zagros\n",
        )
        .unwrap();
        g3_record(t.path(), &["1"]);
        let e = refused("3 listed twice");
        assert!(
            e.contains("has not passed for class 2, class 3 (")
                && e.matches("class 3").count() == 1,
            "{e}"
        );
        std::fs::write(
            a.join("group_vars/zagros_b_hosts/island.yml"),
            "island_write_classes: [1, 3]\ngoatnet_hub_site: zagros\n",
        )
        .unwrap();
        g3_record(t.path(), &["1", "3"]);
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter()
                .any(|p| p.label.starts_with("[admin surfaces] portal")),
            "{:#?}",
            ph.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
    }

    /// A health publisher join-node deploys runs with its own leaf, which
    /// phase 13 mints from the site's leaf manifest and stages onto the node.
    /// A publisher the model marks present whose leaf the manifest does not
    /// carry is refused when the plan is made (GB-364), naming the publisher
    /// and the manifest, not at staging or at deploy. A publisher marked absent
    /// needs no leaf.
    #[test]
    fn a_publisher_it_deploys_with_no_leaf_in_the_manifest_is_refused_at_plan_time() {
        let t = joiner_checkout();
        for play in ["fabric-health-deploy.yml", "mesh-health-deploy.yml"] {
            std::fs::write(t.path().join("ops/ansible").join(play), "---\n").unwrap();
        }
        // mesh-health present, and the manifest carries only fabric-health's leaf.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true}, "mesh-health": {"present": true}}"#,
        );
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-364"),
            "{e}"
        );
        let text = e.to_string();
        assert!(
            text.contains("mesh-health") && !text.contains("fabric-health,"),
            "names the publisher with no leaf: {text}"
        );
        assert!(
            text.contains("ops/enrollment/manifests/zagros-b-certs.yaml"),
            "names the manifest: {text}"
        );
        // Marked absent: no leaf needed.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true}, "mesh-health": {"present": false}}"#,
        );
        assert!(plan(t.path(), &opts("zagros-b", "core", "zagros")).is_ok());
        // The manifest gains the leaf: the plan is made, and stages it.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true}, "mesh-health": {"present": true}}"#,
        );
        std::fs::write(t.path().join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: mesh-health\n    cn: mesh-health\n").unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let stage = ph
            .iter()
            .find(|p| p.cmd.contains("stage-service-leaves.yml"))
            .expect("a staging step");
        assert!(
            stage
                .cmd
                .ends_with(r#"-e '{"leaf_only": ["fabric-health", "mesh-health"]}'"#),
            "{}",
            stage.cmd
        );
    }

    /// Row 9: the seed carries the founder's data, and the subscriptions
    /// from the founder carry only later writes (synchronize_data false). A
    /// founder write after the seed and before the subscriptions exist is never
    /// sent, so a joiner's core node checks its seed tables against the
    /// founder's twice: before pass 3 wires Spock, and after the joiner's Spock
    /// wiring, once the new subscriptions have caught up. Each check is a
    /// phase-13 GATE, limited to the node. A founder site seeds nothing, so its
    /// plan has neither.
    #[test]
    fn a_joiners_seed_is_checked_current_before_and_after_spock_is_wired() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no phase runs {needle}"))
        };
        let (seed, before, pass3, again, after) = (
            at("site-seed-from-peer.yml"),
            at("spock-seed-current-check.yml -e site_id=zagros-b -e seed_check_phase=before"),
            ph.iter()
                .position(|p| p.label.contains("pass 3"))
                .expect("pass 3"),
            ph.iter()
                .position(|p| p.label.contains("Spock wiring again"))
                .expect("the wiring again"),
            at("spock-seed-current-check.yml -e site_id=zagros-b -e seed_check_phase=after"),
        );
        assert!(
            seed < before && before + 1 == pass3 && again + 1 == after,
            "{seed} {before} {pass3} {again} {after}"
        );
        for i in [before, after] {
            assert_eq!((ph[i].n, ph[i].kind), (13, "GATE"), "{}", ph[i].label);
            assert!(ph[i].cmd.contains(" -l node-x "), "{}", ph[i].cmd);
            assert!(ph[i].label.contains("GB-367"), "{}", ph[i].label);
        }
        // A founder seeds nothing.
        std::fs::write(t.path().join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"), "goatnet_founder: true\nsite_enrollment_dns: netbird.example.net\nsite_dns_zone: zagros.example.org\n").unwrap();
        assert!(plan(t.path(), &opts("zagros-b", "core", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("spock-seed-current-check.yml")));
    }

    /// Phase 13's wiring runs its Spock roles only where a host's own
    /// variables declare replication, so before it changes anything (before
    /// pass 1, after the check of a site's copy of the seed play) the node and
    /// its founder are asked (GB-417), read-only, with the node and the
    /// founder's group named as the play's own variables. A founder site wires nothing and is not asked.
    #[test]
    fn a_joiner_and_its_founder_are_asked_to_declare_replication_before_phase_13_changes_anything()
    {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .position(|p| p.cmd.contains("spock-join-replication-declared.yml"))
            .expect("a check that replication is declared");
        let pass1 = ph
            .iter()
            .position(|p| p.label.contains("pass 1"))
            .expect("pass 1");
        assert_eq!(
            gate,
            ph.iter().position(|p| p.n == 13).unwrap(),
            "phase 13's first step"
        );
        assert_eq!(gate + 1, pass1, "right before pass 1");
        assert_eq!((ph[gate].n, ph[gate].kind), (13, "GATE"));
        assert!(ph[gate].cmd.ends_with("spock-join-replication-declared.yml -e join_check_node=node-x -e join_check_site=zagros-b -e join_check_founder_group=zagros_hosts"), "{}", ph[gate].cmd);
        assert!(!ph[gate].cmd.contains("-e site_id"), "{}", ph[gate].cmd);
        assert!(ph[gate].label.contains("GB-417"), "{}", ph[gate].label);
        // After the check of a site's own copy of the seed play.
        std::fs::write(
            t.path().join("ops/ansible/zagros-b-seed-from-peer.yml"),
            "---\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let copy = ph
            .iter()
            .position(|p| p.cmd.contains("check-site-play-current.py"))
            .unwrap();
        assert_eq!(
            ph.iter()
                .position(|p| p.cmd.contains("spock-join-replication-declared.yml")),
            Some(copy + 1)
        );
        // A founder wires nothing.
        std::fs::write(t.path().join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"), "goatnet_founder: true\nsite_enrollment_dns: netbird.example.net\nsite_dns_zone: zagros.example.org\n").unwrap();
        assert!(plan(t.path(), &opts("zagros-b", "core", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("spock-join-replication-declared.yml")));
    }

    /// The same gate holds both sides to the management tables' replication
    /// (ADR 1084 D1): spock_mesh_databases pulling netbird_mgmt, whose repset is
    /// the seed's own table list. The check reads that list from the file the
    /// seed play loads it from, so the two cannot name different tables, and
    /// the plan's line says what it asks.
    #[test]
    fn the_replication_gate_asks_for_the_management_tables_the_seed_compares() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .find(|p| p.cmd.contains("spock-join-replication-declared.yml"))
            .expect("the gate");
        assert!(gate.label.contains("netbird_mgmt"), "{}", gate.label);
        let defaults = "roles/spock-mesh-peering/defaults/main.yml";
        let seed: Vec<serde_yaml::Value> = serde_yaml::from_str(
            &std::fs::read_to_string(repo().join("ops/ansible/site-seed-from-peer.yml")).unwrap(),
        )
        .unwrap();
        assert!(
            seed[0]["vars_files"]
                .as_sequence()
                .unwrap()
                .iter()
                .any(|f| f.as_str() == Some(defaults)),
            "the seed reads its tables from {defaults}"
        );
        let check: Vec<serde_yaml::Value> = serde_yaml::from_str(
            &std::fs::read_to_string(
                repo().join("ops/ansible/spock-join-replication-declared.yml"),
            )
            .unwrap(),
        )
        .unwrap();
        let tables = check[0]["vars"]["spock_mesh_netbird_mgmt_tables"]
            .as_str()
            .expect("the check names the seed's table list");
        assert!(
            tables.contains(&format!("'/{defaults}'"))
                && tables.ends_with(".spock_mesh_netbird_mgmt_tables }}"),
            "{tables}"
        );
        // Only that variable: the whole file as play vars would set spock_mesh_databases above the hosts' own.
        assert!(check[0].get("vars_files").is_none());
    }

    /// A joining site that keeps its own copy of the seed play
    /// (`<site>-seed-from-peer.yml`) has it checked against the generic play
    /// it was derived from (GB-362, ops/scripts/check-site-play-current.py),
    /// as a phase-13 GATE before phase 13 changes anything. A site that keeps
    /// no copy gets no such step, so its plan is unchanged.
    #[test]
    fn a_joiners_copy_of_the_seed_play_is_checked_before_phase_13_changes_anything() {
        let t = joiner_checkout();
        let none = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            !none
                .iter()
                .any(|p| p.cmd.contains("check-site-play-current.py")),
            "no copy, no check"
        );
        std::fs::write(
            t.path().join("ops/ansible/zagros-b-seed-from-peer.yml"),
            "---\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .position(|p| p.cmd.contains("check-site-play-current.py"))
            .expect("a check of the site's copy");
        let first13 = ph.iter().position(|p| p.n == 13).unwrap();
        assert_eq!(gate, first13, "the check is phase 13's first step");
        assert_eq!((ph[gate].n, ph[gate].kind), (13, "GATE"));
        assert!(
            ph[gate].cmd.ends_with(&format!(
                "check-site-play-current.py' --repo '{}' zagros-b seed-from-peer.yml",
                t.path().display()
            )),
            "{}",
            ph[gate].cmd
        );
        assert!(ph[gate].label.contains("GB-362"), "{}", ph[gate].label);
        assert!(
            ph.iter()
                .any(|p| p.cmd.contains(" zagros-b-seed-from-peer.yml")),
            "the seed runs the site's copy"
        );
    }

    /// STAGED_SERVICES is stage-service-leaves.yml's service_leaf_map.
    #[test]
    fn the_staged_services_are_the_staging_plays() {
        let text =
            std::fs::read_to_string(repo().join("ops/ansible/stage-service-leaves.yml")).unwrap();
        let plays: Vec<serde_yaml::Value> = serde_yaml::from_str(&text).unwrap();
        let map = plays[0]["vars"]["service_leaf_map"].as_mapping().unwrap();
        let mut keys: Vec<&str> = map.keys().filter_map(|k| k.as_str()).collect();
        let mut ours = STAGED_SERVICES.to_vec();
        keys.sort_unstable();
        ours.sort_unstable();
        assert_eq!(keys, ours);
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
    fn not_run_rows(repo: &Path, o: &Options) -> Vec<String> {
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

    /// Gate row I3, a single-host joiner's obs stack: with no `has_obs_host:
    /// true`, the core run's last phase-13 step runs `obs.yml` on the node,
    /// once `obs_colocated_site_zones` is declared. With no hub the goatnet
    /// names, Grafana is off: Prometheus, Alertmanager and the exporters count
    /// as built, and Grafana is named with gate row I3. Without the declaration
    /// the step is a SKIP that names it, and the four are named. A site with
    /// its own obs host gets no such step.
    #[test]
    fn a_single_host_joiner_runs_its_obs_stack_with_grafana_off() {
        let t = joiner_checkout();
        let gv = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        let text = std::fs::read_to_string(&gv).unwrap();
        fake_model(
            t.path(),
            r#"{
                "prometheus": {"present": true, "class": "obs", "hosts": ["node-x"]},
                "alertmanager": {"present": true, "class": "obs", "hosts": ["node-x"]},
                "grafana": {"present": true, "class": "obs", "hosts": ["node-x"]},
                "obs-exporters": {"present": true, "class": "obs", "hosts": ["node-x"]}
            }"#,
        );
        let o = opts("zagros-b", "core", "zagros");
        let i3 = |svc: &str| {
            format!("{svc} \u{2014} declared at node-x, and no join-node step builds it yet (gate row I3)")
        };

        // Not declared: a SKIP that names the declaration, and all four named.
        let ph = plan(t.path(), &o).unwrap();
        let skip = ph
            .iter()
            .find(|p| p.label.starts_with("[obs, single-host]"))
            .unwrap();
        assert_eq!(skip.kind, "SKIP");
        assert!(
            skip.label.contains("obs_colocated_site_zones") && skip.label.contains("--from 13"),
            "{}",
            skip.label
        );
        assert!(
            !ph.iter()
                .any(|p| p.kind == "A" && p.cmd.contains(" obs.yml ")),
            "no obs.yml step without the declaration"
        );
        assert_eq!(
            not_run_rows(t.path(), &o),
            ["prometheus", "alertmanager", "grafana", "obs-exporters"]
                .map(i3)
                .to_vec()
        );

        // Declared: the step runs obs.yml on the node, Grafana off, last in phase 13.
        std::fs::write(
            &gv,
            format!("{text}obs_colocated_site_zones:\n  zagros-b: zagros.example.org\n"),
        )
        .unwrap();
        let ph = plan(t.path(), &o).unwrap();
        let last13 = ph.iter().rfind(|p| p.n == 13).unwrap();
        assert_eq!(last13.kind, "A");
        assert!(
            last13.label.starts_with("[obs, single-host]")
                && last13.label.contains("ZAGROS_B_POSTGRES_EXPORTER_PASS"),
            "{}",
            last13.label
        );
        assert!(
            last13
                .cmd
                .contains("obs.yml -e target=zagros_b_hosts -l node-x -e grafana_enabled=false"),
            "{}",
            last13.cmd
        );
        assert!(
            last13.cmd.contains("lookup(\"env\", \"ZAGROS_B_PG_PASS\")"),
            "{}",
            last13.cmd
        );
        assert_eq!(not_run_rows(t.path(), &o), vec![i3("grafana")]);

        // A site with its own obs host: no obs.yml step on the core node.
        std::fs::write(&gv, format!("{text}has_obs_host: true\nobs_colocated_site_zones:\n  zagros-b: zagros.example.org\n")).unwrap();
        let ph = plan(t.path(), &o).unwrap();
        assert!(
            !ph.iter().any(|p| p.label.starts_with("[obs, single-host]")),
            "a site with an obs host gets no single-host obs step"
        );
    }

    /// Gate row I3, Grafana at a single-host joiner: its OAuth2 client is a
    /// Hydra client, which only the goatnet's hub writes (write inventory
    /// K15). Once the goatnet names its hub and a group of the inventory is
    /// that hub, the core run writes the site's client, `grafana-<site_id>`,
    /// at the hub's Hydra, then runs `obs.yml` with Grafana on and no client
    /// write of its own; Grafana counts as built, and its two credentials are
    /// required in phase 3 (GB-472). Every site group names the same hub;
    /// join-node refuses an inventory that disagrees (GB-513): a hub no group
    /// is, the joining site as the hub, or a joining site whose hub differs
    /// from group_vars/all's. No group naming a hub leaves Grafana off and
    /// named; a site that turns Grafana off gets no client and names nothing.
    #[test]
    fn a_single_host_joiners_grafana_takes_its_client_from_the_hub() {
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        let gv = gvd.join("zagros_b_hosts/vars.yml");
        let text = format!(
            "{}obs_colocated_site_zones:\n  zagros-b: zagros.example.org\nsite_id: zagros-b\n",
            std::fs::read_to_string(&gv).unwrap()
        );
        std::fs::create_dir_all(gvd.join("zagros_hosts")).unwrap();
        // No zone for the founder: its SPIRE trust domain is not read, so the
        // two sites' federation (D2, its own test) is not judged here.
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        fake_model(
            t.path(),
            r#"{
                "prometheus": {"present": true, "class": "obs", "hosts": ["node-x"]},
                "alertmanager": {"present": true, "class": "obs", "hosts": ["node-x"]},
                "grafana": {"present": true, "class": "obs", "hosts": ["node-x"]},
                "obs-exporters": {"present": true, "class": "obs", "hosts": ["node-x"]}
            }"#,
        );
        let o = opts("zagros-b", "core", "zagros");
        let i3 = |svc: &str| {
            format!("{svc} \u{2014} declared at node-x, and no join-node step builds it yet (gate row I3)")
        };
        fn obs_steps(ph: &[Phase]) -> Vec<&Phase> {
            ph.iter()
                .filter(|p| p.n == 13 && p.label.starts_with("[obs, single-host]"))
                .collect()
        }

        // The hub is zagros, named in group_vars/all: the client at its
        // Hydra, then obs.yml with Grafana on.
        let all = gvd.join("all.yml");
        std::fs::write(&gv, &text).unwrap();
        std::fs::write(&all, "goatnet_hub_site: zagros\n").unwrap();
        let ph = plan(t.path(), &o).unwrap();
        let steps = obs_steps(&ph);
        assert_eq!(
            steps.len(),
            2,
            "{:#?}",
            steps.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert!(steps[0].cmd.ends_with("grafana-oidc-client-at-hub.yml -e target=zagros_hosts -e joining_site_group=zagros_b_hosts -e joining_site_id=zagros-b -e expected_goatnet_hub=zagros"), "{}", steps[0].cmd);
        assert!(steps[0].label.contains("hub (zagros"), "{}", steps[0].label);
        assert!(steps[1].cmd.contains("obs.yml -e target=zagros_b_hosts -l node-x -e obs_grafana_oidc_client_at_hub=true -e 'obs_grafana_oidc_client_id=grafana-{{ site_id }}'"), "{}", steps[1].cmd);
        assert!(
            !steps[1].cmd.contains("grafana_enabled=false"),
            "{}",
            steps[1].cmd
        );
        assert_eq!(
            ph.iter().rfind(|p| p.n == 13).unwrap().cmd,
            steps[1].cmd,
            "obs.yml is phase 13's last step"
        );
        // Each with the length obs.yml and the hub play require, so a short
        // one stops the run in phase 3, before the node changes.
        for (env, min) in [
            ("ZAGROS_B_GRAFANA_ADMIN_PASS", 16),
            ("ZAGROS_B_GRAFANA_OIDC_CLIENT_SECRET", 32),
        ] {
            let g = ph
                .iter()
                .find(|p| p.kind == "GATE" && p.label.contains(env))
                .unwrap_or_else(|| panic!("no gate for {env}"));
            assert_eq!(g.n, 3, "{}", g.label);
            assert!(
                g.cmd.contains(&format!("require-secret.sh' GB-472 {env} ")),
                "{}",
                g.cmd
            );
            assert!(g.cmd.ends_with(&format!("' {min}")), "{}", g.cmd);
            assert!(
                g.label.contains(&format!("at least {min} characters")),
                "{}",
                g.label
            );
        }
        assert!(
            not_run_rows(t.path(), &o)
                .iter()
                .all(|d| !d.starts_with("grafana ")),
            "{:#?}",
            not_run_rows(t.path(), &o)
        );

        let refused = |why: &str| {
            let Err(e) = plan(t.path(), &o) else {
                panic!("{why}: the plan is refused")
            };
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-513"),
                "{why}: {e}"
            );
            let e = e.to_string();
            assert!(e.contains("every site group names the same hub; join-node refuses an inventory that disagrees"), "{why}: {e}");
            e
        };
        // A hub no group of the inventory is: refused.
        std::fs::write(&all, "goatnet_hub_site: elsewhere\n").unwrap();
        refused("no group is the hub");

        // An intra-site pair hub is named <site>_a; a plain site of that id is not it.
        std::fs::write(
            gvd.join("zagros_hosts/vars.yml"),
            "site_id: zagros\nintra_site_pair: true\n",
        )
        .unwrap();
        std::fs::write(&all, "goatnet_hub_site: zagros_a\n").unwrap();
        assert!(obs_steps(&plan(t.path(), &o).unwrap())[0]
            .cmd
            .contains("target=zagros_hosts"));
        std::fs::write(&all, "goatnet_hub_site: zagros\n").unwrap();
        refused("zagros is not the pair's node name");
        // A pair that declares its node's name keeps it (GB-644): zagros, not zagros_a.
        std::fs::write(
            gvd.join("zagros_hosts/vars.yml"),
            "site_id: zagros\nintra_site_pair: true\nspock_node_name: zagros\n",
        )
        .unwrap();
        assert!(obs_steps(&plan(t.path(), &o).unwrap())[0]
            .cmd
            .contains("target=zagros_hosts"));
        std::fs::write(&all, "goatnet_hub_site: zagros_a\n").unwrap();
        refused("zagros_a is not the declared node name");
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();

        // group_vars/all names the joining site, or the joining site names
        // itself alone: refused.
        std::fs::write(&all, "goatnet_hub_site: zagros_b\n").unwrap();
        assert!(refused("all names the joiner").contains("zagros-b's own group (zagros_b_hosts)"));
        std::fs::remove_file(&all).unwrap();
        std::fs::write(&gv, format!("{text}goatnet_hub_site: zagros_b\n")).unwrap();
        assert!(
            refused("the joiner names itself").contains("group_vars/zagros_b_hosts/ says zagros_b")
        );
        // The joining site names another hub than group_vars/all: refused.
        std::fs::write(&all, "goatnet_hub_site: zagros\n").unwrap();
        assert!(refused("the joiner disagrees")
            .contains("group_vars/all says zagros, and group_vars/zagros_b_hosts/ says zagros_b"));
        // The founder's group alone names the hub, and the joiner agrees.
        std::fs::remove_file(&all).unwrap();
        std::fs::write(
            gvd.join("zagros_hosts/hub.yml"),
            "goatnet_hub_site: zagros\n",
        )
        .unwrap();
        std::fs::write(&gv, format!("{text}goatnet_hub_site: zagros\n")).unwrap();
        assert_eq!(obs_steps(&plan(t.path(), &o).unwrap()).len(), 2);
        std::fs::remove_file(gvd.join("zagros_hosts/hub.yml")).unwrap();
        std::fs::write(&gv, &text).unwrap();
        // No group names a hub: Grafana off and named, no client, no gate.
        let ph = plan(t.path(), &o).unwrap();
        let steps = obs_steps(&ph);
        assert_eq!(
            steps.len(),
            1,
            "{:#?}",
            steps.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert!(
            steps[0].cmd.contains(" obs.yml ") && steps[0].cmd.contains("-e grafana_enabled=false"),
            "{}",
            steps[0].cmd
        );
        assert!(
            steps[0].label.contains("names no hub (goatnet_hub_site)"),
            "{}",
            steps[0].label
        );
        assert!(!ph
            .iter()
            .any(|p| p.label.contains("GRAFANA_OIDC_CLIENT_SECRET")));
        assert_eq!(not_run_rows(t.path(), &o), vec![i3("grafana")]);

        // Grafana turned off at the site: no client, no gate.
        std::fs::write(&all, "goatnet_hub_site: zagros\n").unwrap();
        std::fs::write(&gv, format!("{text}grafana_enabled: false\n")).unwrap();
        let ph = plan(t.path(), &o).unwrap();
        let steps = obs_steps(&ph);
        assert_eq!(
            steps.len(),
            1,
            "{:#?}",
            steps.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert!(
            steps[0].cmd.contains("-e grafana_enabled=false")
                && !ph
                    .iter()
                    .any(|p| p.cmd.contains("grafana-oidc-client-at-hub.yml")),
            "{}",
            steps[0].cmd
        );
        assert!(!ph
            .iter()
            .any(|p| p.label.contains("GRAFANA_OIDC_CLIENT_SECRET")));
    }

    /// Gate rows I3 and I1: a joining site that runs the read-only NetBird
    /// dashboard (`netbird_dashboard_read_only`; mesh-change-control.md §2).
    /// The end-state model then marks the dashboard present with no gap, and
    /// the core run writes the site's public client, `netbird-dashboard-<site_id>`,
    /// at the hub's Hydra (a Hydra client is a hub-only write, write inventory
    /// K15), then runs `dashboard-deploy.yml` on the node, read-only, with the
    /// client at the hub and the site's management audience. It reads no
    /// secret. The run is refused before any phase (GB-476) when the goatnet
    /// names no hub a group of the inventory is, the site declares no
    /// `auth_audience`, or the site is the hub.
    #[test]
    fn a_read_only_joiner_takes_its_dashboard_client_from_the_hub() {
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        let gv = gvd.join("zagros_b_hosts/vars.yml");
        let base = format!(
            "{}site_id: zagros-b\n",
            std::fs::read_to_string(&gv).unwrap()
        );
        std::fs::create_dir_all(gvd.join("zagros_hosts")).unwrap();
        // No zone for the founder: its SPIRE trust domain is not read, so SPIRE
        // federation (D2, judged elsewhere) is not judged here.
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        // The hub, as the founder's group names it.
        std::fs::write(
            gvd.join("zagros_hosts/hub.yml"),
            "goatnet_hub_site: zagros\n",
        )
        .unwrap();
        fake_model(
            t.path(),
            r#"{"netbird-dashboard": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": null}}"#,
        );
        let o = opts("zagros-b", "core", "zagros");
        fn steps(ph: &[Phase]) -> Vec<&Phase> {
            ph.iter()
                .filter(|p| p.n == 13 && p.label.starts_with("[read-only dashboard]"))
                .collect()
        }
        let ro = format!("{base}netbird_dashboard_read_only: true\nauth_audience: zagros-b-mgmt\n");

        // The hub is zagros: the client at its Hydra, then the dashboard, read-only.
        std::fs::write(&gv, format!("{ro}goatnet_hub_site: zagros\n")).unwrap();
        let ph = plan(t.path(), &o).unwrap();
        let st = steps(&ph);
        assert_eq!(
            st.len(),
            2,
            "{:#?}",
            st.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert!(st[0].cmd.ends_with("dashboard-oidc-client-at-hub.yml -e target=zagros_hosts -e joining_site_group=zagros_b_hosts -e expected_goatnet_hub=zagros -e dashboard_oidc_client_check_only=false"), "{}", st[0].cmd);
        assert!(
            st[0].label.contains("hub (zagros")
                && st[0].label.contains("netbird-dashboard-<site_id>"),
            "{}",
            st[0].label
        );
        assert!(
            st[1].cmd.contains("dashboard-deploy.yml -e target=zagros_b_hosts -l node-x -e netbird_dashboard_read_only=true -e netbird_dashboard_oidc_client_at_hub=true -e 'netbird_dashboard_oidc_client_id=netbird-dashboard-{{ site_id }}' -e 'netbird_dashboard_oidc_audience={{ auth_audience }}'"),
            "{}",
            st[1].cmd
        );
        assert!(
            !ph.iter()
                .any(|p| p.cmd.contains("DASHBOARD_OIDC_CLIENT_SECRET")
                    || p.label.contains("DASHBOARD_OIDC_CLIENT_SECRET")),
            "a public client reads no secret"
        );
        assert!(
            not_run_rows(t.path(), &o)
                .iter()
                .all(|d| !d.starts_with("netbird-dashboard ")),
            "{:#?}",
            not_run_rows(t.path(), &o)
        );

        // Phase 3 runs the hub play's checks alone, before the node changes;
        // phase 13 passes the switch false, whatever group_vars say.
        let check = ph
            .iter()
            .find(|p| p.n == 3 && p.label.starts_with("[read-only dashboard]"))
            .expect("phase 3 runs the hub's checks");
        assert_eq!(check.kind, "GATE");
        assert!(check.cmd.contains("dashboard-oidc-client-at-hub.yml -e target=zagros_hosts -e joining_site_group=zagros_b_hosts -e expected_goatnet_hub=zagros -e dashboard_oidc_client_check_only=true ||"), "{}", check.cmd);
        assert!(check.cmd.contains("echo 'GB-476: "), "{}", check.cmd);
        assert_eq!(
            ph.iter()
                .filter(|p| p.cmd.contains("dashboard_oidc_client_check_only=true"))
                .count(),
            1
        );

        // The switch is read as Ansible's bool reads it (ansible-core 2.20).
        for (flag, on) in [
            ("True", true),
            ("yes", true),
            ("\"true\"", true),
            ("on", true),
            ("1", true),
            ("1.0", true),
            ("TRUE", true),
            ("false", false),
            ("no", false),
            ("0", false),
            ("off", false),
            ("''", false),
            ("y", false),
            ("t", false),
            ("\"  true  \"", false),
        ] {
            std::fs::write(&gv, format!("{base}netbird_dashboard_read_only: {flag}\nauth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\n")).unwrap();
            assert_eq!(
                steps(&plan(t.path(), &o).unwrap()).len(),
                if on { 2 } else { 0 },
                "netbird_dashboard_read_only: {flag}"
            );
        }
        // As Ansible reads the group's vars: a second file of the group, a key the
        // file repeats (the last wins), and group_vars/all.yml under the group.
        // A repeated key keeps its last value.
        let all_yml = gvd.join("all.yml");
        let second = gvd.join("zagros_b_hosts/dashboard.yml");
        for (vars, second_file, all_file, want) in [
            (format!("{base}auth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\n"), "netbird_dashboard_read_only: true\n", "", Some(2)),
            (format!("{base}netbird_dashboard_read_only: false\nauth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\nnetbird_dashboard_read_only: true\n"), "", "", Some(2)),
            (format!("{base}netbird_dashboard_read_only: true\nauth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\nnetbird_dashboard_read_only: false\n"), "", "", Some(0)),
            (format!("{base}auth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\n"), "", "netbird_dashboard_read_only: true\n", Some(2)),
            (format!("{base}netbird_dashboard_read_only: false\nauth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\n"), "", "netbird_dashboard_read_only: true\n", Some(0)),
        ] {
            std::fs::write(&gv, &vars).unwrap();
            std::fs::write(&second, second_file).unwrap();
            std::fs::write(&all_yml, all_file).unwrap();
            let what = format!("{vars}\n--- dashboard.yml\n{second_file}--- all.yml\n{all_file}");
            match (plan(t.path(), &o), want) {
                (Ok(ph), Some(n)) => assert_eq!(steps(&ph).len(), n, "{what}"),
                (Err(e), None) => assert!(e.to_string().contains("duplicate entry"), "{what}: {e}"),
                (r, w) => panic!("{what}: {:?} for {w:?}", r.map(|ph| steps(&ph).len())),
            }
        }
        std::fs::remove_file(&second).unwrap();
        std::fs::write(&all_yml, "").unwrap();

        // Refused before any phase: no hub a group is, no audience, the site is the hub,
        // an audience only group_vars/all declares (not the site's own). An audience
        // another group declares too is the hub's phase-3 check's to refuse.
        let all = gvd.join("all");
        std::fs::create_dir_all(&all).unwrap();
        for (vars, all_vars, hub_vars, what, code) in [
            (
                format!("{ro}goatnet_hub_site: elsewhere\n"),
                "",
                "",
                "goatnet_hub_site",
                "GB-513",
            ),
            (
                format!("{base}netbird_dashboard_read_only: true\ngoatnet_hub_site: zagros\n"),
                "",
                "",
                "auth_audience",
                "GB-476",
            ),
            (
                format!("{ro}goatnet_hub_site: zagros_b\n"),
                "",
                "",
                "group_vars/zagros_b_hosts/ says zagros_b",
                "GB-513",
            ),
            (
                format!("{base}netbird_dashboard_read_only: true\ngoatnet_hub_site: zagros\n"),
                "auth_audience: zagros-b-mgmt\n",
                "",
                "auth_audience",
                "GB-476",
            ),
        ] {
            std::fs::write(&gv, &vars).unwrap();
            std::fs::write(all.join("zz-audience.yml"), all_vars).unwrap();
            std::fs::write(
                gvd.join("zagros_hosts/vars.yml"),
                format!("site_id: zagros\n{hub_vars}"),
            )
            .unwrap();
            let Err(err) = plan(t.path(), &o) else {
                panic!("{what}: the plan was made")
            };
            assert_eq!(
                err.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some(code),
                "{what}: {err}"
            );
            let err = err.to_string();
            assert!(
                err.contains(what) && err.contains("Nothing on the node was changed"),
                "{what}: {err}"
            );
        }

        std::fs::write(all.join("zz-audience.yml"), "").unwrap();
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();

        // Without the flag: no step; the model's gap names it.
        std::fs::write(
            &gv,
            format!("{base}auth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\n"),
        )
        .unwrap();
        assert!(steps(&plan(t.path(), &o).unwrap()).is_empty());
    }

    /// GBI-26: a joining site's run that deploys its read-only NetBird
    /// dashboard ends with the sign-in step: the dashboard's address, the
    /// founder's login (no bootstrap password at a joiner), and the one
    /// /etc/hosts line with the four names a sign-in resolves under
    /// `<site_id>.<site_dns_zone>`, at the node's mesh address once phase 10
    /// has recorded it. A run that deploys no dashboard prints no such step.
    #[test]
    fn a_read_only_joiners_run_ends_with_the_dashboard_sign_in() {
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        let gv = gvd.join("zagros_b_hosts/vars.yml");
        let base = format!(
            "{}site_id: zagros-b\nauth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\n",
            std::fs::read_to_string(&gv).unwrap()
        );
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        std::fs::write(
            gvd.join("zagros_hosts/hub.yml"),
            "goatnet_hub_site: zagros\n",
        )
        .unwrap();
        fake_model(
            t.path(),
            r#"{"netbird-dashboard": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": null}}"#,
        );
        let o = opts("zagros-b", "core", "zagros");
        let sign_in = |o: &Options| {
            execute(t.path(), o)
                .unwrap()
                .checks
                .into_iter()
                .filter(|c| c.name == "sign-in")
                .map(|c| c.detail)
                .collect::<Vec<_>>()
        };
        let names = "dashboard.zagros-b.zagros.example.org mgmt.zagros-b.zagros.example.org oauth2.zagros-b.zagros.example.org auth.zagros-b.zagros.example.org";

        // No dashboard at the site: no sign-in step.
        std::fs::write(&gv, &base).unwrap();
        assert!(sign_in(&o).is_empty(), "{:?}", sign_in(&o));

        // The read-only dashboard: before phase 10 records the node's mesh
        // address, the line says where it comes from.
        std::fs::write(&gv, format!("{base}netbird_dashboard_read_only: true\n")).unwrap();
        let rows = sign_in(&o);
        assert_eq!(rows.len(), 1, "{rows:?}");
        assert!(
            rows[0].contains(
                "https://dashboard.zagros-b.zagros.example.org/ with the login you use at zagros"
            ),
            "{}",
            rows[0]
        );
        assert!(
            rows[0].contains("no bootstrap password") && !rows[0].contains(".bootstrap-passwords"),
            "{}",
            rows[0]
        );
        assert!(rows[0].contains(&format!("'<node-x's mesh address, which phase 10 records in ops/ansible/inventory/mgmt-hosts-mesh.ini> {names}'")), "{}", rows[0]);

        // Once the mesh inventory gives the node its address, the line carries it.
        std::fs::write(
            t.path().join("ops/ansible/inventory/mgmt-hosts-mesh.ini"),
            "[zagros_b_hosts]\nnode-x ansible_host=100.64.0.7\n",
        )
        .unwrap();
        let rows = sign_in(&o);
        assert!(
            rows[0].ends_with(&format!("'100.64.0.7 {names}'")),
            "{}",
            rows[0]
        );

        // A plan that stops before phase 13 deploys nothing, so says nothing.
        assert!(sign_in(&Options {
            to: 12,
            ..opts("zagros-b", "core", "zagros")
        })
        .is_empty());
    }

    /// The read-only dashboard's client takes its hub as the OIDC surfaces and
    /// Grafana do: every site group names the same hub, the joining site
    /// never names itself, and each run of the hub play is told that hub.
    /// A joiner whose vars.yml is a copy of the founder's (tutorial 2, item 1)
    /// carries the founder's audience template, auth_audience: "{{
    /// netbird_dashboard_oidc_client_id | default('netbird-dashboard') }}": with
    /// no client id of its own it resolves to the founder's audience, and the
    /// hub play refuses it. The run is refused before any phase (GB-476),
    /// naming the line to add; with the site's own client id it plans.
    #[test]
    fn a_read_only_joiner_with_the_founders_audience_template_names_its_own_client_id() {
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        let gv = gvd.join("zagros_b_hosts/vars.yml");
        let base = format!(
            "{}site_id: zagros-b\n",
            std::fs::read_to_string(&gv).unwrap()
        );
        std::fs::create_dir_all(gvd.join("zagros_hosts")).unwrap();
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        std::fs::write(
            gvd.join("zagros_hosts/hub.yml"),
            "goatnet_hub_site: zagros\n",
        )
        .unwrap();
        fake_model(
            t.path(),
            r#"{"netbird-dashboard": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": null}}"#,
        );
        let o = opts("zagros-b", "core", "zagros");
        let copied = format!("{base}netbird_dashboard_read_only: true\ngoatnet_hub_site: zagros\nauth_audience: \"{{{{ netbird_dashboard_oidc_client_id | default('netbird-dashboard') }}}}\"\n");
        std::fs::write(&gv, &copied).unwrap();
        let Err(e) = plan(t.path(), &o) else {
            panic!("the founder's audience is refused")
        };
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-476"),
            "{e}"
        );
        let e = e.to_string();
        assert!(
            e.contains("netbird_dashboard_oidc_client_id: \"netbird-dashboard-zagros-b\""),
            "{e}"
        );
        for own in [
            "netbird-dashboard-zagros-b",
            "netbird-dashboard-{{ site_id }}",
        ] {
            std::fs::write(
                &gv,
                format!("{copied}netbird_dashboard_oidc_client_id: \"{own}\"\n"),
            )
            .unwrap();
            assert!(plan(t.path(), &o).is_ok(), "{own}");
        }
        // Another site's client id is not the site's own.
        std::fs::write(
            &gv,
            format!("{copied}netbird_dashboard_oidc_client_id: netbird-dashboard\n"),
        )
        .unwrap();
        assert!(plan(t.path(), &o).is_err());
    }

    #[test]
    fn a_read_only_dashboard_takes_the_hub_every_site_group_names() {
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        let gv = gvd.join("zagros_b_hosts/vars.yml");
        let ro = format!("{}site_id: zagros-b\nnetbird_dashboard_read_only: true\nauth_audience: zagros-b-mgmt\n", std::fs::read_to_string(&gv).unwrap());
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        fake_model(
            t.path(),
            r#"{"netbird-dashboard": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": null}}"#,
        );
        let o = opts("zagros-b", "core", "zagros");
        let refused = |why: &str, words: &[&str]| {
            let Err(e) = plan(t.path(), &o) else {
                panic!("{why}: the plan was made")
            };
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-513"),
                "{why}: {e}"
            );
            let e = e.to_string();
            assert!(e.contains("every site group names the same hub; join-node refuses an inventory that disagrees"), "{why}: {e}");
            for w in words {
                assert!(e.contains(w), "{why}: {w} not in {e}");
            }
        };
        // Consistent: the founder's group and the joining site name zagros.
        std::fs::write(
            gvd.join("zagros_hosts/hub.yml"),
            "goatnet_hub_site: zagros\n",
        )
        .unwrap();
        std::fs::write(&gv, format!("{ro}goatnet_hub_site: zagros\n")).unwrap();
        let ph = plan(t.path(), &o).unwrap();
        let runs: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.cmd.contains("dashboard-oidc-client-at-hub.yml"))
            .collect();
        let cmds: Vec<&String> = runs.iter().map(|p| &p.cmd).collect();
        assert_eq!(cmds.len(), 2, "{cmds:#?}");
        assert!(
            cmds.iter()
                .all(|c| c.contains("-e expected_goatnet_hub=zagros")),
            "{cmds:#?}"
        );
        // The joining site names itself the hub.
        std::fs::write(&gv, format!("{ro}goatnet_hub_site: zagros_b\n")).unwrap();
        refused(
            "the joiner names itself",
            &["group_vars/zagros_b_hosts/ says zagros_b"],
        );
        // Another site group disagrees.
        std::fs::write(&gv, format!("{ro}goatnet_hub_site: zagros\n")).unwrap();
        std::fs::write(
            t.path().join("ops/ansible/inventory/mgmt-hosts.ini"),
            "[zagros_b_hosts]\ncore-b\n[zagros_hosts]\ncore-a\n[zagros_c_hosts]\ncore-c\n",
        )
        .unwrap();
        std::fs::create_dir_all(gvd.join("zagros_c_hosts")).unwrap();
        std::fs::write(
            gvd.join("zagros_c_hosts/hub.yml"),
            "goatnet_hub_site: zagros_c\n",
        )
        .unwrap();
        refused(
            "another site group disagrees",
            &["group_vars/zagros_c_hosts/ says zagros_c"],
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

    /// Each service a plan step is held to build is an end-state catalog
    /// service, and each play named is in this repository.
    #[test]
    fn each_built_service_is_a_catalog_service_with_its_play() {
        let text =
            std::fs::read_to_string(repo().join("ops/goatbuilder/endstate/catalog.yaml")).unwrap();
        let catalog: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
        for (play, services) in BUILDERS
            .iter()
            .chain([("site-bootstrap.yml", &BOOTSTRAP_BUILDS[..])].iter())
        {
            assert!(
                repo().join("ops/ansible").join(play).is_file(),
                "no ops/ansible/{play}"
            );
            for s in *services {
                assert!(
                    catalog["services"].get(*s).is_some(),
                    "{s} is not an end-state catalog service"
                );
            }
        }
    }

    /// Gate row I3, the certificates: before the data router, a joiner's core
    /// node mints the site's leaves from its manifest and stages the service
    /// leaves the manifest carries onto the node. A site with no manifest is
    /// refused when the plan is made (GB-286), and so is a manifest with no
    /// router leaf, which the router's play reads (GB-287).
    #[test]
    fn a_joiners_core_node_mints_and_stages_its_leaves_before_the_router() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no phase runs {needle}"))
        };
        let (mint, stage, router) = (
            at("mint-site-certs.sh"),
            at("stage-service-leaves.yml"),
            at("zenoh-deploy.yml"),
        );
        // Between the staged leaves and the router: only the site's own SPIRE
        // steps (its gates and server, and its federation or the line that says
        // why it is not federated).
        assert!(
            at("signal-federation-verify.yml") < mint && mint < stage && stage < router,
            "{mint} {stage} {router}"
        );
        assert!(
            ph[stage + 1..router]
                .iter()
                .all(|p| p.label.starts_with("[spire]"))
                && ph[stage + 3].cmd.contains("spire-deploy.yml"),
            "{:?}",
            ph[stage + 1..router]
                .iter()
                .map(|p| &p.label)
                .collect::<Vec<_>>()
        );
        assert_eq!(
            (ph[mint].n, ph[mint].kind, ph[stage].n, ph[stage].kind),
            (13, "T", 13, "A")
        );
        assert!(
            ph[mint]
                .cmd
                .ends_with("/ops/scripts/mint-site-certs.sh' zagros-b"),
            "{}",
            ph[mint].cmd
        );
        assert!(ph[stage].cmd.contains("stage-service-leaves.yml -e target=zagros_b_hosts -l node-x -e leaf_src_dir=/s/zagros-b-leaves "), "{}", ph[stage].cmd);
        assert!(
            ph[stage]
                .cmd
                .ends_with(r#"-e '{"leaf_only": ["fabric-health"]}'"#),
            "{}",
            ph[stage].cmd
        );
        // No router leaf in the manifest: refused at plan time.
        let m = t
            .path()
            .join("ops/enrollment/manifests/zagros-b-certs.yaml");
        std::fs::write(&m, "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n").unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-287"),
            "{e}"
        );
        // No manifest at all: refused at plan time.
        std::fs::remove_file(&m).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-286"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("ops/enrollment/manifests/zagros-b-certs.yaml"),
            "{e}"
        );
    }

    /// A site that declares its own audit-subscriber mints its leaf from the
    /// manifest like any other service leaf, so the staging step stages it
    /// too, into the directory the audit-subscriber role reads.
    #[test]
    fn a_manifests_audit_subscriber_leaf_is_staged() {
        let t = joiner_checkout();
        let m = t
            .path()
            .join("ops/enrollment/manifests/zagros-b-certs.yaml");
        std::fs::write(&m, "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: audit-subscriber\n    cn: audit-subscriber\n").unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let stage = ph
            .iter()
            .find(|p| p.cmd.contains("stage-service-leaves.yml"))
            .expect("a staging step");
        assert!(
            stage
                .cmd
                .ends_with(r#"-e '{"leaf_only": ["fabric-health", "audit-subscriber"]}'"#),
            "{}",
            stage.cmd
        );
        assert!(stage.label.contains("audit-subscriber"), "{}", stage.label);
    }

    /// A joiner's core node runs its own node_exporter in phase 13, for the site's
    /// core group, limited to the node, bound to its mesh address only (the play
    /// sets the role's listen address from mesh_ip_a when asked), so an
    /// observability machine scrapes it over the mesh and no LAN-wide listener
    /// opens. The plan never names a listen address itself.
    #[test]
    fn a_joiners_core_node_runs_its_own_exporter_on_its_mesh_address() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let ex: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.cmd.contains("node-exporter-deploy.yml"))
            .collect();
        assert_eq!(
            ex.len(),
            1,
            "{:?}",
            ex.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert_eq!((ex[0].n, ex[0].kind), (13, "A"));
        assert!(ex[0].cmd.ends_with("node-exporter-deploy.yml -e target=zagros_b_hosts -e node_exporter_listen_on_mesh=true -l node-x"), "{}", ex[0].cmd);
        assert!(
            !ex[0].cmd.contains("node_exporter_listen_addr"),
            "{}",
            ex[0].cmd
        );
        assert!(ex[0].label.contains("mesh address only"), "{}", ex[0].label);
        let play = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../ops/ansible/node-exporter-deploy.yml"),
        )
        .unwrap();
        assert!(
            play.contains("when: node_exporter_listen_on_mesh | default(false) | bool")
                && play.contains("node_exporter_listen_addr: \"{{ mesh_ip_a }}\""),
            "the play binds the mesh address when asked"
        );
        let obs = plan(t.path(), &opts("zagros-b", "obs", "zagros"));
        assert!(
            obs.map(|ph| !ph
                .iter()
                .any(|p| p.cmd.contains("node-exporter-deploy.yml")))
                .unwrap_or(true),
            "the core type's step, not another type's"
        );
    }

    /// Gate row I3, the data router: a joiner's core node runs zenoh-deploy.yml
    /// for its site's core group, limited to the node, in phase 13 after the
    /// Spock wiring and signal federation (on, or declared off). A founder's
    /// core node and the other classes run no router step of join-node's.
    #[test]
    fn a_joiners_core_node_deploys_its_data_router_after_signal_federation() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let router: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.cmd.contains("zenoh-deploy.yml"))
            .collect();
        assert_eq!(
            router.len(),
            1,
            "{:?}",
            router.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert_eq!((router[0].n, router[0].kind), (13, "A"));
        assert!(router[0].cmd.ends_with("zenoh-deploy.yml -e target=zagros_b_hosts -e zenoh_slot_fragment_bootstrap_if_unassigned=true -l node-x"), "the first-render check, as standup phase 9 asks for it: {}", router[0].cmd);
        assert!(
            !router[0].cmd.contains("zenoh_slot_fragment_bootstrap="),
            "never the role's switch itself: {}",
            router[0].cmd
        );
        let at = |needle: &str| ph.iter().position(|p| p.cmd.contains(needle)).unwrap();
        assert!(
            at("signal-federation-verify.yml") < at("zenoh-deploy.yml"),
            "after the federation proof"
        );
        assert!(ph[at("zenoh-deploy.yml") + 1..]
            .iter()
            .all(|p| p.n > 13 || !p.cmd.contains("signal-federation")));
        // Federation declared off: the router still runs, after the SKIP.
        let gv = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        let mut text = std::fs::read_to_string(&gv).unwrap();
        text.push_str("signal_federation_absent_reason: one node holds every peer\n");
        std::fs::write(&gv, text).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let skip = ph
            .iter()
            .position(|p| p.kind == "SKIP" && p.label.starts_with("[signal federation]"))
            .unwrap();
        let router = ph
            .iter()
            .position(|p| p.cmd.contains("zenoh-deploy.yml"))
            .expect("the router runs with federation off");
        assert!(skip < router);
        // Other classes, and a founder's core node, run no router step of join-node's.
        for class in ["obs", "breakglass", "network-jump"] {
            assert!(
                plan(t.path(), &opts("zagros-b", class, "zagros"))
                    .unwrap()
                    .iter()
                    .all(|p| !p.cmd.contains("zenoh-deploy.yml")),
                "{class}"
            );
        }
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        assert!(plan(t.path(), &opts("zagros", "core", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("zenoh-deploy.yml")));
    }

    /// After the Spock wiring, a joiner's core node runs signal federation:
    /// the repo gate first, then the joiner's token and proxy before the
    /// founder's, the routers, the joiner's tunnel, the founder's relay pins,
    /// and the delivery proof last. Nothing in it names a site but the two
    /// the checkout declares.
    #[test]
    fn a_joiner_core_node_federates_signal_after_the_spock_wiring() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let rewire = ph
            .iter()
            .position(|p| p.label.contains("Spock wiring again"))
            .unwrap();
        let fed: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.label.starts_with("[signal federation]"))
            .collect();
        assert_eq!(
            fed.len(),
            7,
            "{:?}",
            fed.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        let first = ph
            .iter()
            .position(|p| p.label.starts_with("[signal federation]"))
            .unwrap();
        assert!(
            ph[rewire + 1].cmd.contains("seed_check_phase=after"),
            "the seed check follows the Spock wiring: {}",
            ph[rewire + 1].label
        );
        let drift = ph
            .iter()
            .filter(|p| p.cmd.contains("spock-drift-watch.yml"))
            .count();
        assert!(
            ph[rewire + 2..rewire + 2 + drift]
                .iter()
                .all(|p| p.cmd.contains("spock-drift-watch.yml")),
            "drift-watch follows the seed check"
        );
        assert_eq!(
            first,
            rewire + 2 + drift,
            "federation follows the Spock wiring, its seed check and drift-watch directly"
        );
        assert!(fed.iter().all(|p| p.n == 13));
        assert_eq!(fed[0].kind, "GATE");
        assert!(
            fed[0].cmd.ends_with(
                "signal-federation-check.py' zagros-b --peer zagros --resolve --require-env"
            ),
            "{}",
            fed[0].cmd
        );
        assert!(
            fed[1]
                .cmd
                .ends_with("signal-federation-transport.yml -e federation_site=zagros-b"),
            "joiner first: {}",
            fed[1].cmd
        );
        assert!(
            fed[2]
                .cmd
                .ends_with("signal-federation-transport.yml -e federation_site=zagros"),
            "{}",
            fed[2].cmd
        );
        assert!(
            fed[3]
                .cmd
                .contains("traefik-acme.yml -e target=zagros_b_hosts")
                && fed[3]
                    .cmd
                    .contains("traefik-acme.yml -e target=zagros_hosts"),
            "{}",
            fed[3].cmd
        );
        assert!(
            fed[4].cmd.contains("-i inventory/hosts-zagros.ini")
                && fed[4]
                    .cmd
                    .contains("site-rathole-client.yml -e rathole_client_target=zagros_b_hosts"),
            "{}",
            fed[4].cmd
        );
        assert!(fed[5].cmd.contains("-i inventory/zagros-goat-relay-alias.ini") && fed[5].cmd.contains("relay-ingress-add-site.yml -e target=goat_relay_hosts -e founder_site=zagros -e join_site=zagros-b"), "{}", fed[5].cmd);
        assert_eq!(fed[6].kind, "GATE");
        assert!(fed[6].cmd.ends_with("signal-federation-verify.yml -e federation_site=zagros-b -e federation_peer_site=zagros"), "{}", fed[6].cmd);
        assert!(fed.iter().all(|p| !p.cmd.contains("-e site_id")));
        // A founder keeping its own rathole-client play gets it.
        std::fs::write(
            t.path().join("ops/ansible/zagros-rathole-client.yml"),
            "---\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(ph.iter().any(|p| p
            .cmd
            .contains(" zagros-rathole-client.yml -e rathole_client_target=zagros_b_hosts")));
        // The missing relay inventory stops the step with how to make it.
        let step = ph
            .iter()
            .find(|p| p.cmd.contains("relay-ingress-add-site.yml"))
            .unwrap();
        let o = Command::new("bash")
            .args(["-euo", "pipefail", "-c", &step.cmd])
            .output()
            .unwrap();
        assert!(
            !o.status.success()
                && String::from_utf8_lossy(&o.stdout)
                    .contains("generate-relays.sh zagros terraform-zagros")
        );
    }

    /// GB-641 and the order of phase 13: a LAN joiner's front door runs
    /// lan-traefik-routes.yml before the site services deploy lan-coredns.
    /// When the run plans the console's own Traefik run (after lan-coredns),
    /// the front door leaves the DNS check to it, and that run passes the
    /// check on explicitly; when it plans none, the front door checks.
    #[test]
    fn a_lan_joiners_console_dns_is_checked_only_after_its_lan_dns_is_deployed() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "id-admin-console-deploy.yml",
            "onboard-runner-deploy.yml",
            "lan-traefik-routes.yml",
            "lan-coredns-deploy.yml",
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("id-admin-console-deploy.yml"),
            "---\n# id_admin_console_kratos_admin_token\n",
        )
        .unwrap();
        std::fs::write(a.join("group_vars/zagros_b_hosts/island.yml"), "island_write_classes: [1]\ngoatnet_hub_site: zagros\nid_admin_console_kratos_admin_token: \"{{ lookup('env', 'ZAGROS_B_KRATOS_ADMIN_TOKEN') }}\"\n").unwrap();
        let gv = a.join("group_vars/zagros_b_hosts/vars.yml");
        let base = std::fs::read_to_string(&gv).unwrap();
        std::fs::write(
            &gv,
            format!("{base}signal_federation_absent_reason: one node holds every peer\n"),
        )
        .unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        std::fs::create_dir_all(t.path().join("ops/dns/zagros-b")).unwrap();
        std::fs::write(t.path().join("ops/dns/zagros-b/zagros-b.lan.hosts"), "192.0.2.20    mgmt-zagros-b-01.zagros-b.lan oauth2.zagros-b.zagros-b.lan admin.auth.zagros-b.zagros-b.lan\n").unwrap();
        g3_record(t.path(), &["1"]);
        fake_model(
            t.path(),
            r#"{"lan-coredns": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let cmds: Vec<&String> = ph.iter().map(|p| &p.cmd).collect();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.n == 13 && p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no step runs {needle}: {cmds:#?}"))
        };
        let door = ph
            .iter()
            .position(|p| p.label.starts_with("[front door]"))
            .unwrap_or_else(|| panic!("no front door: {cmds:#?}"));
        let dns = at(" lan-coredns-deploy.yml -e target=zagros_b_hosts");
        let console = at(" id-admin-console-deploy.yml -e target=zagros_b_hosts -l node-x");
        let router = console + 1;
        // The front door comes before the LAN DNS, and does not ask it.
        assert!(
            door < dns,
            "the front door runs before lan-coredns: {cmds:#?}"
        );
        assert!(
            ph[door].cmd.contains(" lan-traefik-routes.yml ")
                && ph[door]
                    .cmd
                    .contains(" -e lan_routes_check_console_dns=false "),
            "{}",
            ph[door].cmd
        );
        // The console's router comes after the LAN DNS, and asks it strictly.
        assert!(
            dns < console,
            "lan-coredns runs before the console: {cmds:#?}"
        );
        assert!(ph[router].cmd.ends_with(" lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -e lan_routes_check_console_dns=true -l node-x"), "{}", ph[router].cmd);
        // Only the front door turns the check off.
        assert_eq!(
            cmds.iter()
                .filter(|c| c.contains("lan_routes_check_console_dns=false"))
                .count(),
            1,
            "{cmds:#?}"
        );
        // With the console on this node, no extra step: its own Traefik run asks.
        assert!(
            ph.iter().all(|p| !p
                .label
                .starts_with("[site services] the identity console's name")),
            "{cmds:#?}"
        );
        assert!(ph[door].label.ends_with("by a strict run of the play's DNS tasks after lan-coredns is deployed, later in this run"), "{}", ph[door].label);
        // The console placed on another node of the site, lan-coredns on this
        // one: the front door defers, and a strict run of the play's DNS tasks
        // follows lan-coredns, so the run still ends with the question asked.
        fake_model(
            t.path(),
            r#"{"lan-coredns": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-y"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let cmds: Vec<&String> = ph.iter().map(|p| &p.cmd).collect();
        let door = ph
            .iter()
            .position(|p| p.label.starts_with("[front door]"))
            .unwrap_or_else(|| panic!("no front door: {cmds:#?}"));
        let dns = ph
            .iter()
            .position(|p| {
                p.n == 13
                    && p.cmd
                        .contains(" lan-coredns-deploy.yml -e target=zagros_b_hosts")
            })
            .unwrap_or_else(|| panic!("no lan-coredns: {cmds:#?}"));
        assert!(ph[door].cmd.ends_with(" lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -e lan_routes_check_console_dns=false -l node-x"), "{}", ph[door].cmd);
        assert!(door < dns, "{cmds:#?}");
        let check = &ph[dns + 1];
        assert!(
            check
                .label
                .starts_with("[site services] the identity console's name in the site's LAN DNS"),
            "{}",
            check.label
        );
        assert!(check.cmd.ends_with(" lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -e lan_routes_check_console_dns=true --tags console-dns -l node-x"), "{}", check.cmd);
        assert!(
            cmds.iter()
                .all(|c| !c.contains("id-admin-console-deploy.yml")),
            "no console here: {cmds:#?}"
        );
        // No lan-coredns in this run and no console's Traefik run: the door asks.
        fake_model(
            t.path(),
            r#"{"id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-y"]}, "goat-docs": {"present": false, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let cmds: Vec<&String> = ph.iter().map(|p| &p.cmd).collect();
        let door = ph
            .iter()
            .position(|p| p.label.starts_with("[front door]"))
            .unwrap_or_else(|| panic!("no front door: {cmds:#?}"));
        assert!(
            ph[door].cmd.ends_with(
                " lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -l node-x"
            ),
            "{}",
            ph[door].cmd
        );
        assert!(
            cmds.iter()
                .all(|c| !c.contains("lan_routes_check_console_dns")),
            "{cmds:#?}"
        );
    }

    /// Gate row I3, the front door: a joiner's core node that declares signal
    /// federation off still gets its front door, after the data router, for
    /// the site's core group limited to the node. Its profile is the site's
    /// declaration: `dashboard_cert_delivery_mode: acme` is an internet site,
    /// whose door is traefik-acme.yml; anything else is a LAN site, whose door
    /// is lan-traefik-routes.yml. With federation on, the federation steps set
    /// up the door (traefik-acme.yml), and no second door step runs.
    #[test]
    fn a_joiner_gets_its_front_door_with_signal_federation_off() {
        let t = joiner_checkout();
        let gv = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        let base = std::fs::read_to_string(&gv).unwrap();
        fn door(ph: &[Phase]) -> Vec<&Phase> {
            ph.iter()
                .filter(|p| p.label.starts_with("[front door]"))
                .collect()
        }
        // Federation on: the federation steps own the door.
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            door(&ph).is_empty(),
            "{:?}",
            door(&ph).iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert_eq!(
            ph.iter()
                .filter(|p| p.cmd.contains("traefik-acme.yml"))
                .count(),
            1
        );
        // Federation off, a LAN site: the LAN routes, after the router.
        std::fs::write(
            &gv,
            format!("{base}signal_federation_absent_reason: one node holds every peer\n"),
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let d = door(&ph);
        assert_eq!(
            d.len(),
            1,
            "{:?}",
            d.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert_eq!((d[0].n, d[0].kind), (13, "A"));
        // No console's Traefik run is planned at this site: the door asks the LAN DNS itself.
        assert!(
            d[0].cmd.ends_with(
                "lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -l node-x"
            ),
            "{}",
            d[0].cmd
        );
        let at = |needle: &str| ph.iter().position(|p| p.cmd.contains(needle)).unwrap();
        assert!(
            at("zenoh-deploy.yml") < at("lan-traefik-routes.yml"),
            "after the router"
        );
        // Federation off, an internet site: traefik-acme.yml, limited to the node.
        std::fs::write(&gv, format!("{base}signal_federation_absent_reason: one node holds every peer\ndashboard_cert_delivery_mode: acme\n")).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let d = door(&ph);
        assert_eq!(d.len(), 1);
        assert!(
            d[0].cmd
                .ends_with("traefik-acme.yml -e target=zagros_b_hosts -l node-x"),
            "{}",
            d[0].cmd
        );
        assert!(ph.iter().all(|p| !p.cmd.contains("lan-traefik-routes.yml")));
        // Other classes, and a founder's core node, get no door step here.
        for class in ["obs", "breakglass", "network-jump"] {
            assert!(
                door(&plan(t.path(), &opts("zagros-b", class, "zagros")).unwrap()).is_empty(),
                "{class}"
            );
        }
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        assert!(door(&plan(t.path(), &opts("zagros", "core", "zagros")).unwrap()).is_empty());
    }

    /// A joiner that declares federation off with a reason gets the gate (the
    /// two sides must agree) and a SKIP, and no federation play runs.
    #[test]
    fn a_joiner_that_declares_federation_off_gets_the_gate_and_a_skip() {
        let t = joiner_checkout();
        let gv = t
            .path()
            .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml");
        let mut text = std::fs::read_to_string(&gv).unwrap();
        text.push_str("signal_federation_absent_reason: one node holds every peer\n");
        std::fs::write(&gv, text).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let fed: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.label.starts_with("[signal federation]"))
            .collect();
        assert_eq!(
            fed.iter().map(|p| p.kind).collect::<Vec<_>>(),
            vec!["GATE", "SKIP"]
        );
        assert!(ph
            .iter()
            .all(|p| !p.cmd.contains("signal-federation-transport.yml")
                && !p.cmd.contains("relay-ingress-add-site.yml")));
        // A founder site's core node has no federation phase of its own.
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        assert!(plan(t.path(), &opts("zagros", "core", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.label.starts_with("[signal federation]")));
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

    /// Phase 12's TBD_ gate reads values, not comments: the scaffold's header
    /// ("# Every TBD_ below is a decision this scaffold refused to guess"),
    /// which tutorial 2's joiner copies with the founder's vars.yml, failed the
    /// gate at every tutorial joiner. A TBD_ value still refuses, with a comment after it too.
    #[test]
    fn phase_12_refuses_a_tbd_value_not_a_comment_naming_tbd() {
        let t = joiner_checkout();
        let phases = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let p12 = &phases
            .iter()
            .find(|p| p.n == 12 && p.cmd.contains("TBD_"))
            .expect("phase 12's TBD_ gate")
            .cmd;
        let start = p12.find("! grep -rnE").expect("the gate's grep");
        let gate = &p12[start..start + p12[start..].find(" && ").unwrap()];
        let g = t.path().join("ops/ansible/group_vars/zagros_b_hosts");
        let passes = || {
            std::process::Command::new("sh")
                .arg("-c")
                .arg(gate)
                .status()
                .unwrap()
                .success()
        };
        std::fs::write(g.join("spire.yml"), "# SCAFFOLDED from group_vars/zagros_hosts/spire.yml for zagros_b_hosts.\n# Every TBD_ below is a decision this scaffold refused to guess: a secret,\nspire_server_bind_address: 192.0.2.20\n").unwrap();
        assert!(passes(), "a comment naming TBD_ passes: {gate}");
        std::fs::write(
            g.join("spire.yml"),
            "spire_server_bind_address: TBD_SPIRE_BIND   # was: 192.0.2.10\n",
        )
        .unwrap();
        assert!(!passes(), "a TBD_ value refuses: {gate}");
        std::fs::write(g.join("spire.yml"), "  mesh_ip_a: TBD_ZAGROS_B_MESH_IP_A\n").unwrap();
        assert!(!passes(), "an indented TBD_ value refuses: {gate}");
        // The refusal names the file, the line and the key it found.
        let out = std::process::Command::new("sh")
            .arg("-c")
            .arg(gate)
            .output()
            .unwrap();
        let err = String::from_utf8_lossy(&out.stderr);
        assert!(
            err.contains("zagros_b_hosts/")
                && err.contains("spire.yml:1:")
                && err.contains("mesh_ip_a: TBD_ZAGROS_B_MESH_IP_A"),
            "{err}"
        );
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

    /// Phase 14 leaves the node taking its updates again: it unmasks the apt
    /// timers phase 4 masked and starts them, which unmasking alone does not do
    /// until the next boot. Over the mesh and through a door alike.
    #[test]
    fn phase_14_unmasks_the_apt_timers_and_starts_them() {
        let t = joiner_checkout();
        for via in ["mesh", "door"] {
            let o = Options {
                via,
                ..opts("zagros-b", "core", "zagros")
            };
            let ph = plan(t.path(), &o).unwrap();
            let p4 = ph.iter().find(|p| p.n == 4).unwrap();
            assert!(
                p4.cmd
                    .contains("systemctl mask --now apt-daily.timer apt-daily-upgrade.timer"),
                "{via}: {}",
                p4.cmd
            );
            let p14 = ph.iter().find(|p| p.n == 14).unwrap();
            assert!(
                p14.cmd.contains("'sudo systemctl unmask apt-daily.timer apt-daily-upgrade.timer && sudo systemctl enable --now apt-daily.timer apt-daily-upgrade.timer'"),
                "{via}: {}",
                p14.cmd
            );
            assert!(
                p14.label.starts_with("unmask and start the apt timers"),
                "{via}: {}",
                p14.label
            );
        }
    }

    /// Phase 15's goat rows run `goat` on the site's first management machine
    /// when the site declares assay_probe_enabled (probe_via,
    /// ops/validation/generate-values.py), so phase 14 installs the probe
    /// identity there, and with it the goat CLI, as standup's phase 12 does
    /// for a site it stands up: the same step, for this site and its group.
    #[test]
    fn phase_14_installs_the_acceptance_probe_identity_before_phase_15() {
        let t = joiner_checkout();
        for via in ["mesh", "door"] {
            let o = Options {
                via,
                ..opts("zagros-b", "core", "zagros")
            };
            let ph = plan(t.path(), &o).unwrap();
            let at = ph
                .iter()
                .position(|p| p.label.starts_with("the acceptance probe identity"))
                .unwrap_or_else(|| panic!("{via}: no probe step"));
            let probe = &ph[at];
            assert_eq!(probe.n, 14, "{via}: {}", probe.label);
            assert_eq!(ph[at + 1].n, 15, "{via}: the acceptance line follows it");
            assert_eq!(
                probe.cmd,
                crate::standup::assay_probe_identity_cmd(
                    &t.path().display().to_string(),
                    "zagros-b",
                    "zagros_b_hosts"
                ),
                "{via}"
            );
            assert!(
                probe
                    .cmd
                    .contains("/ops/ansible/group_vars/zagros_b_hosts/vars.yml'"),
                "{via}: {}",
                probe.cmd
            );
            assert!(
                probe.cmd.contains(
                    "/ops/scripts/create-assay-probe-identity.sh' zagros-b --from-config"
                ),
                "{via}: {}",
                probe.cmd
            );
        }
    }

    /// `--via door` gives every play the base inventory and the door override,
    /// never the mesh override too, and the plan opens with the door step.
    /// Under `--progress json` join-node's graph is one event: a node per phase
    /// with join-node-dag.yaml's id, the first step's label, and the chain of
    /// phases as edges in both modes.
    #[test]
    fn join_node_graph_event_is_its_chain_of_phases() {
        use crate::standup::GraphView;
        let ph = |n: u32, label: &str| Phase {
            n,
            kind: "A",
            label: label.into(),
            cmd: "true".into(),
            writes: Vec::new(),
        };
        let phases = vec![
            ph(1, "the node answers"),
            ph(2, "seed the SSH key"),
            ph(2, "the key works"),
            ph(13, "the type's plays"),
        ];
        for parallel in [false, true] {
            let g = graph_event(
                &phases,
                &Options {
                    parallel,
                    graph: GraphView::Main,
                    ..opts("zagros", "core", "zagros")
                },
            );
            assert_eq!(g["mode"], if parallel { "max-speed" } else { "sequential" });
            let ids: Vec<&str> = g["nodes"]
                .as_array()
                .unwrap()
                .iter()
                .map(|n| n["id"].as_str().unwrap())
                .collect();
            assert_eq!(ids, ["phase-1", "phase-2", "phase-13"]);
            assert_eq!(g["nodes"][1]["label"], "seed the SSH key");
            assert_eq!(
                g["edges"],
                serde_json::json!([["phase-1", "phase-2"], ["phase-2", "phase-13"]])
            );
        }
    }

    #[test]
    fn join_node_draws_its_chain_in_each_mode() {
        use crate::standup::GraphView;
        let ph = |n: u32, label: &str| Phase {
            n,
            kind: "A",
            label: label.into(),
            cmd: "true".into(),
            writes: Vec::new(),
        };
        let phases = vec![
            ph(1, "the node answers"),
            ph(2, "seed the SSH key"),
            ph(2, "the key works"),
            ph(13, "the type's plays"),
        ];
        let o = |parallel: bool, graph: GraphView| Options {
            parallel,
            graph,
            ..opts("zagros", "core", "zagros")
        };
        let a = crate::rungraph::Charset::Ascii;
        assert_eq!(
            draw(&phases, &o(false, GraphView::Main), a),
            [
                "graph: join-node node-x, mode sequential, main stages",
                "*   1  the node answers",
                "*   2  seed the SSH key (2 steps)",
                "*  13  the type's plays"
            ]
        );
        assert_eq!(
            draw(&phases, &o(true, GraphView::Main), a),
            [
                "graph: join-node node-x, mode max-speed, main stages",
                "       (a chain: max-speed runs the order sequential does)",
                "*   1  the node answers",
                "*   2  seed the SSH key (2 steps)",
                "*  13  the type's plays"
            ]
        );
        assert_eq!(
            draw(&phases, &o(false, GraphView::Detailed), a),
            [
                "graph: join-node node-x, mode sequential, detailed",
                "    1  the node answers",
                "*      the node answers",
                "|   2  seed the SSH key (2 steps)",
                "*      seed the SSH key",
                "*      the key works",
                "|  13  the type's plays",
                "*      the type's plays"
            ]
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

    /// At a joiner site an obs node skips the utility leg (the state of record
    /// stays with the founder) and says why; a founder site's obs node runs it.
    #[test]
    fn a_joiner_obs_node_skips_the_state_of_record_leg() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "obs", "zagros")).unwrap();
        assert!(
            ph.iter().all(|p| !p.cmd.contains("ansible-preflight.sh")
                || !p.cmd.contains("utility-host-bootstrap.yml")),
            "a joiner never runs the utility play"
        );
        let skip = ph
            .iter()
            .find(|p| p.kind == "SKIP" && p.n != 5)
            .expect("a SKIP line for the utility leg");
        assert!(
            skip.label
                .contains("state of record stays with the founder zagros"),
            "{}",
            skip.label
        );
        assert!(ph.iter().any(|p| p
            .cmd
            .contains("obs-host-bootstrap.yml -e target=zagros_b_obs_hosts")));

        let gv = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(gv.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        std::fs::write(
            t.path().join("ops/ansible/utility-host-bootstrap.yml"),
            "---\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros", "obs", "zagros")).unwrap();
        assert!(
            ph.iter().all(|p| p.kind != "SKIP" || p.n == 5),
            "only phase 5's disk-encryption line may skip"
        );
        assert!(ph.iter().any(|p| p
            .cmd
            .contains("utility-host-bootstrap.yml -e target=zagros_obs_hosts")));
    }

    /// join-node is judged by the fresh-source check once, before its first
    /// play, as standup is: a dry run names the check, and every phase runs
    /// with the trunk it pinned, so a checkout at this build's release tag is
    /// judged against the tag at every play too.
    #[test]
    fn join_node_runs_the_fresh_source_check_first_and_pins_its_trunk() {
        let t = joiner_checkout();
        let o = Options {
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "core", "zagros")
        };
        let r = execute(t.path(), &o).unwrap();
        let probe = r
            .checks
            .iter()
            .position(|c| c.name == "probe" && c.detail.contains("fresh-source.sh --repo"));
        let first = r.checks.iter().position(|c| c.name == "phase");
        assert!(
            probe.is_some() && probe < first,
            "{:?}",
            r.checks
                .iter()
                .map(|c| format!("{} {}", c.name, c.detail))
                .collect::<Vec<_>>()
        );
        let c = phase_bash(
            t.path(),
            "true",
            Some("0123456789abcdef0123456789abcdef01234567"),
        );
        assert!(c.get_envs().any(|(k, v)| k == crate::fresh::TRUNK_ENV
            && v == Some(std::ffi::OsStr::new(
                "0123456789abcdef0123456789abcdef01234567"
            ))));
        let c = phase_bash(t.path(), "true", None);
        assert!(!c.get_envs().any(|(k, _)| k == crate::fresh::TRUNK_ENV));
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

    /// Phase 6 lets through only the pre-enrolment wt0 check: a clean run and a
    /// run whose sole failure is that check pass; any other failure stops.
    #[test]
    fn phase_six_masks_only_the_wt0_absent_check() {
        let t = joiner_checkout();
        std::fs::create_dir_all(t.path().join("ops/scripts")).unwrap();
        // Stands in for with-aws + ansible: prints FAKE_LOG, exits FAKE_RC.
        let stub = t.path().join("ops/scripts/with-aws");
        crate::test_support::executable(
            &stub,
            "#!/bin/bash\nprintf '%s\\n' \"$FAKE_LOG\"\nexit \"$FAKE_RC\"\n",
        );
        let p6 = plan(t.path(), &opts("zagros-b", "core", "zagros"))
            .unwrap()
            .into_iter()
            .find(|p| p.n == 6)
            .unwrap();
        // A failing run keeps its log (mktemp); TMPDIR puts it in the fixture,
        // so the test leaves nothing in the system temp directory.
        let run = |log: &str, rc: &str| {
            Command::new("bash")
                .args(["-euo", "pipefail", "-c", &p6.cmd])
                .env("FAKE_LOG", log)
                .env("FAKE_RC", rc)
                .env("TMPDIR", t.path())
                .output()
                .unwrap()
        };
        let wt0 = "TASK [wireguard-kmod : check current wt0 driver] ***\nok: [node-x]\nTASK [wireguard-kmod : verify wt0 is kernelspace wireguard] ***\nFAILED - RETRYING: [node-x]: verify wt0 is kernelspace wireguard (12 retries left).\nfatal: [node-x]: FAILED! => {\"attempts\": 12, \"cmd\": \"ip -d link show wt0\", \"stderr\": \"Device \\\"wt0\\\" does not exist.\"}";
        let other = "TASK [wireguard-kmod : install the module] ***\nfatal: [node-x]: FAILED! => {\"msg\": \"modprobe: FATAL: Module wireguard not found\"}";
        let unreachable = "TASK [Gathering Facts] ***\nfatal: [node-x]: UNREACHABLE! => {\"msg\": \"ssh: connect to host timed out\"}";
        assert!(run("PLAY RECAP ok=9 failed=0", "0").status.success());
        let o = run(wt0, "2");
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stdout));
        assert!(String::from_utf8_lossy(&o.stdout).contains("expected; phase 11 re-runs it"));
        for log in [other, unreachable, &format!("{wt0}\n{other}")] {
            let o = run(log, "2");
            assert!(!o.status.success(), "must surface: {log}");
            assert!(String::from_utf8_lossy(&o.stdout)
                .contains("something other than the pre-enrolment wt0 check"));
        }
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

    /// A dry run prints the clock step in phase 3, after the config preflight
    /// and before phase 4 masks the apt timers, and runs nothing.
    #[test]
    fn a_dry_run_prints_the_clock_step_before_anything_on_the_node_changes() {
        let t = joiner_checkout();
        let r = execute(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let rows: Vec<&str> = r.checks.iter().map(|c| c.detail.as_str()).collect();
        let at = |needle: &str| {
            rows.iter()
                .position(|d| d.contains(needle))
                .unwrap_or_else(|| panic!("no row {needle}"))
        };
        assert!(
            at("standup-config-preflight.py") < at("join-node-clock-check.py")
                && at("join-node-clock-check.py") < at("=== Phase 4 ")
        );
        assert!(
            rows[at("join-node-clock-check.py") - 1]
                .starts_with("=== Phase 3 [GATE] the node's clock"),
            "{rows:?}"
        );
        assert!(
            rows.iter()
                .all(|d| !d.contains(">> clock:") && !d.contains("GB-297")),
            "a dry run reads no clock"
        );
    }
}
