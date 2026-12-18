//! The push converger: `deploy` on real hosts, the verb that replaces
//! ops/scripts/deploy-component.sh behind the parity gate
//! (goatbuilder-conformance.md §The parity gate). Every decision the script
//! makes is made here in the same order, from the same files, with the same
//! words, so `deploy --dry-run` and the script's `--dry-run` agree line for line
//! and the CI parity check can say so:
//!
//!   1. the component and the goatnet's member groups from the pins (C1: the
//!      declared ref, never the tree's);
//!   2. the play, through any `import_playbook` alias, and its target mode;
//!   3. every secret the play templates, named before any host is touched;
//!   4. the transport — the mesh when the laptop is on the profile or reaches
//!      the goatnet's mesh host on tcp/22, the door when the registry has one,
//!      the base inventory otherwise;
//!   5. per group: run the play through ansible-preflight.sh, then read the
//!      deploy ledger back from every host and call it done only when the
//!      newest row names the declared digest AND says the deploy finished (C7,
//!      F-530).
//!
//! The Ansible run itself stays `ansible-preflight.sh` under `aws-vault`: that
//! wrapper is the stale-tree guard and the secrets resolver, not the driver.

use crate::runner::Cmd;
use std::collections::{BTreeMap, BTreeSet};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::time::Duration;

use anyhow::Result;
use serde::Serialize;

use crate::doctor::{resolve_target_mode, secrets_needed};
use crate::shared::{ok, refused};
use crate::{Check, Report, EXIT_NOT_CONVERGED, EXIT_REFUSED};

/// What the pins say about one component on one goatnet.
#[derive(Debug, Clone, Serialize)]
pub struct Resolved {
    pub var: String,
    pub ledger: String,
    pub play: PathBuf,
    pub hosts_play: PathBuf,
    pub target_flag: String,
    pub write_role: String,
    /// GB-373: a host with no ledger row may carry it as a streaming standby of
    /// its group's primary (fleet-pins `replicated_standby: true`, [`crate::standby`]).
    pub replicated_standby: bool,
    pub members: Vec<String>,
    pub skipped: Vec<String>,
}

/// The transport the run will use.
#[derive(Debug, Clone, Serialize)]
pub struct Transport {
    pub kind: String,
    pub detail: String,
    pub inventories: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Plan {
    pub component: String,
    pub goatnet: String,
    pub name: String,
    pub resolved: Resolved,
    /// A read-only plan of a component with no deploy play: why none resolves.
    pub no_play: Option<String>,
    pub secrets: BTreeMap<String, String>,
    pub secrets_missing: Vec<String>,
    /// What the declared posture said is available when the plan was made, so
    /// a reader of the plan (the run's inputs) need not ask it again.
    pub available: std::collections::HashSet<String>,
    pub transport: Transport,
    pub wants: BTreeMap<String, String>,
    /// The member groups where [`THEN_ACME`], and the ones where [`THEN_LAN`],
    /// runs after the component's play ([`then_groups`]); both empty for a
    /// component with no play after its own, and for a run that plays nothing.
    pub then_acme: Vec<String>,
    pub then_lan: Vec<String>,
}

pub struct Options<'a> {
    pub component: &'a str,
    pub goatnet: &'a str,
    pub only_group: Option<&'a str>,
    /// One machine of `only_group`: the play, and the reading back, touch no other.
    pub node: Option<&'a str>,
    pub dry_run: bool,
    pub verify_only: bool,
    /// Who is accepting the rollout (C4, and ADR 1211's ack gate: a `none` or
    /// `restore-required` rollout proceeds only with this set, and it is recorded).
    pub ack: &'a str,
    /// The release ladder (ADR 1120, GB-373): judged before any transport or host.
    pub ladder: crate::ladder::Mode<'a>,
}

fn yaml(path: &Path) -> Result<serde_yaml::Value> {
    let text = std::fs::read_to_string(path)
        .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", path.display())))?;
    serde_yaml::from_str(&text).map_err(|e| {
        goat_errors::coded("GB-326", format!("{} is not YAML: {e}", path.display())).into()
    })
}

fn s(v: Option<&serde_yaml::Value>) -> String {
    v.and_then(|x| x.as_str()).unwrap_or("").to_string()
}

/// What the pins alone say about one component on one goatnet: its var, its
/// ledger and the member groups that run it. Reading a ledger needs only this.
#[derive(Debug, Clone)]
pub struct Declared {
    pub var: String,
    pub ledger: String,
    pub members: Vec<String>,
    pub skipped: Vec<String>,
}

/// What looking for a component's deploy playbook found.
pub enum Play {
    Found(std::path::PathBuf),
    /// `deploy_playbook:` names a file that is not there.
    DeclaredMissing,
    /// Nothing declared, and no `<ledger>-deploy.yml` or `<component>-deploy.yml`.
    NotNamed,
}

/// The one lookup: the declared `deploy_playbook:` wins, then the two names.
pub fn find_play(ansible: &Path, declared: &str, ledger: &str, component: &str) -> Play {
    if !declared.is_empty() {
        let p = ansible.join(declared);
        return if p.is_file() {
            Play::Found(p)
        } else {
            Play::DeclaredMissing
        };
    }
    [
        format!("{ledger}-deploy.yml"),
        format!("{component}-deploy.yml"),
    ]
    .iter()
    .map(|n| ansible.join(n))
    .find(|p| p.is_file())
    .map_or(Play::NotNamed, Play::Found)
}

/// The component whose deploy runs a play after its own, on the same group and
/// hosts. id-admin-console's Traefik router is rendered only by the site's
/// Traefik play, from `id_admin_console_enabled`, so the console's play is
/// followed by it (id-admin-console-deploy.yml, step 4 of its pre-flight);
/// without it the console's name is served Traefik's default certificate.
/// ops/scripts/deploy-component.sh names the same plays.
pub const THEN_COMPONENT: &str = "id-admin-console";
/// The Traefik play of a group that takes its certificate by ACME
/// (`dashboard_cert_delivery_mode: acme`, as standup reads it).
pub const THEN_ACME: &str = "traefik-acme.yml";
/// The Traefik play of a LAN group: the internal-CA routes.
pub const THEN_LAN: &str = "lan-traefik-routes.yml";

/// The site's Traefik play, by its certificate delivery.
pub fn then_play(acme: bool) -> &'static str {
    if acme {
        THEN_ACME
    } else {
        THEN_LAN
    }
}

/// The member groups where `component`'s deploy runs [`THEN_ACME`] after its
/// own play, and the ones where it runs [`THEN_LAN`]; both empty for any other
/// component. Refused when a play a group needs is not in the checkout.
pub fn then_groups(
    repo: &Path,
    component: &str,
    members: &[String],
) -> Result<(Vec<String>, Vec<String>)> {
    if component != THEN_COMPONENT {
        return Ok((Vec::new(), Vec::new()));
    }
    let (acme, lan): (Vec<String>, Vec<String>) = members.iter().cloned().partition(|g| {
        crate::federate::preflight::group_var(repo, g, "dashboard_cert_delivery_mode").as_deref()
            == Some("acme")
    });
    for (groups, play) in [(&acme, THEN_ACME), (&lan, THEN_LAN)] {
        if !groups.is_empty() && !repo.join("ops/ansible").join(play).is_file() {
            return Err(goat_errors::coded("GB-005", format!("{THEN_COMPONENT}'s router is rendered by ops/ansible/{play}, which is not here")).into());
        }
    }
    Ok((acme, lan))
}

/// The plan's line for the play after the component's own, in both avenues'
/// words; none when the component has no play after its own.
pub fn then_line(acme: &[String], lan: &[String]) -> Option<String> {
    let c = THEN_COMPONENT;
    match (acme.is_empty(), lan.is_empty()) {
        (true, true) => None,
        (false, true) => Some(format!("{THEN_ACME} -e target=<group> after it on [{}]: it renders {c}'s router", acme.join(" "))),
        (true, false) => Some(format!("{THEN_LAN} -e target=<group> after it on [{}]: it renders {c}'s router", lan.join(" "))),
        (false, false) => Some(format!("{THEN_ACME} -e target=<group> after it on [{}], {THEN_LAN} on [{}]: they render {c}'s router", acme.join(" "), lan.join(" "))),
    }
}

/// Step 1: the pins. Same refusals, same words, as the script's inline Python.
pub fn resolve(
    repo: &Path,
    component: &str,
    goatnet: &str,
    only_group: Option<&str>,
) -> Result<Resolved> {
    let d = declared(repo, component, goatnet, only_group)?;
    let pins = yaml(&repo.join("ops/pins/fleet-pins.yaml"))?;
    let comp = pins
        .get("components")
        .and_then(|c| c.get(component))
        .cloned()
        .unwrap_or_default();
    let ledger = d.ledger.clone();
    let ansible = repo.join("ops/ansible");
    let declared_play = s(comp.get("deploy_playbook"));
    // A release component with no play of its own runs the one that installs a
    // release file (gate J23).
    let carries_play = comp.get("release").and_then(|r| r.get("play")).is_some();
    let release_play = ansible.join(if carries_play {
        crate::release_deploy::ARCHIVE_PLAY
    } else {
        crate::release_deploy::PLAY
    });
    let is_release = comp.get("artifact_type").and_then(|v| v.as_str()) == Some("release");
    let source = crate::pins::load_table(&repo.join("ops/pins/fleet-pins.yaml"))
        .ok()
        .and_then(|t| t.components.get(component).and_then(crate::source::of));
    if let Some(src) = &source {
        // Its play is in another repository, at a pinned commit (gate J26).
        let play = crate::source::fetch(repo, component, src)?.play;
        let mode = resolve_target_mode(play.parent().unwrap_or(&ansible), &play)?;
        return Ok(Resolved {
            var: d.var,
            ledger,
            play,
            hosts_play: mode.play,
            target_flag: mode.mode.trim_end_matches("<group>").to_string(),
            write_role: placement(
                &s(comp.get("one_host_var")),
                &s(comp.get("single_homed_role")),
            ),
            replicated_standby: replicated_standby(&comp),
            members: d.members,
            skipped: d.skipped,
        });
    }
    if is_release && carries_play && !release_play.is_file() {
        // Never another play in its place: one the tree names after it, or the
        // one that installs the file and never runs the archive's.
        return Err(goat_errors::coded(
            "GB-005",
            format!(
                "{component}'s play is in its release, and ops/ansible/{} is not here",
                crate::release_deploy::ARCHIVE_PLAY
            ),
        )
        .into());
    }
    let play = match find_play(&ansible, &declared_play, &ledger, component) {
        // The archive's own play wins over one the tree happens to name after it.
        _ if is_release && carries_play => release_play,
        Play::Found(p) => p,
        Play::NotNamed if is_release && release_play.is_file() => release_play,
        Play::DeclaredMissing => {
            return Err(goat_errors::coded("GB-005", format!("{component} declares deploy_playbook: {declared_play}, which is not in ops/ansible/")).into());
        }
        Play::NotNamed => {
            return Err(anyhow::Error::from(goat_errors::coded(
                "GB-005",
                format!("no deploy playbook for {component} (looked for {ledger}-deploy.yml, {component}-deploy.yml; declare deploy_playbook in fleet-pins.yaml if it is named otherwise)"),
            )));
        }
    };
    let mode = resolve_target_mode(&ansible, &play)?;
    let target_flag = mode.mode.trim_end_matches("<group>").to_string();
    Ok(Resolved {
        var: d.var,
        ledger,
        play,
        hosts_play: mode.play,
        target_flag,
        write_role: placement(
            &s(comp.get("one_host_var")),
            &s(comp.get("single_homed_role")),
        ),
        replicated_standby: replicated_standby(&comp),
        members: d.members,
        skipped: d.skipped,
    })
}

/// [`resolve`] for a run that only reads the ledgers (`verify`, `deploy
/// --verify-only`). Reading runs no play, so a component with no deploy play
/// (GB-005) is still read on the member groups the pins name, as `status` reads
/// it. Then the play fields are empty and the second value says why there is no play.
pub fn resolve_to_read(
    repo: &Path,
    component: &str,
    goatnet: &str,
    only_group: Option<&str>,
) -> Result<(Resolved, Option<String>)> {
    let e = match resolve(repo, component, goatnet, only_group) {
        Ok(r) => return Ok((r, None)),
        Err(e) => e,
    };
    if e.downcast_ref::<goat_errors::Coded>()
        .map(|c| c.code.as_str())
        != Some("GB-005")
    {
        return Err(e);
    }
    let d = declared(repo, component, goatnet, only_group)?;
    let pins = yaml(&repo.join("ops/pins/fleet-pins.yaml"))?;
    let comp = pins
        .get("components")
        .and_then(|c| c.get(component))
        .cloned()
        .unwrap_or_default();
    let resolved = Resolved {
        var: d.var,
        ledger: d.ledger,
        play: PathBuf::new(),
        hosts_play: PathBuf::new(),
        target_flag: String::new(),
        write_role: placement(
            &s(comp.get("one_host_var")),
            &s(comp.get("single_homed_role")),
        ),
        replicated_standby: replicated_standby(&comp),
        members: d.members,
        skipped: d.skipped,
    };
    Ok((resolved, Some(format!("{e:#}"))))
}

/// `replicated_standby: true` in a component's fleet-pins entry (GB-373).
fn replicated_standby(comp: &serde_yaml::Value) -> bool {
    comp.get("replicated_standby").and_then(|v| v.as_bool()) == Some(true)
}

/// Where in each member group a component runs, as `write_role` carries it: a
/// router_role letter for a single-homed component (`single_homed_role:`, ADR
/// 1084 §D3), `host:<var>` for one that runs on the one host a group variable
/// names (`one_host_var:`), or empty for every host of the group.
pub(crate) fn placement(one_host_var: &str, single_homed_role: &str) -> String {
    if one_host_var.is_empty() {
        single_homed_role.to_string()
    } else {
        format!("{ONE_HOST}{one_host_var}")
    }
}

const ONE_HOST: &str = "host:";

/// The words for a placement, in both avenues' notes.
pub(crate) fn placement_text(write_role: &str, host: Option<&str>) -> String {
    match write_role.strip_prefix(ONE_HOST) {
        Some(var) => format!("on one host, {var}={}", host.unwrap_or("?")),
        None => format!("single-homed on router_role={write_role}"),
    }
}

/// The host a group's `var` names: group_vars/<group>/*.yml in name order (a
/// later file wins, as Ansible loads them), then group_vars/all.yml. A value
/// that is not a plain host name (unset, empty, or templated) cannot be read
/// here, and verification must not guess it.
pub(crate) fn one_host(repo: &Path, group: &str, var: &str) -> std::result::Result<String, String> {
    let gv = repo.join("ops/ansible/group_vars");
    let mut files: Vec<PathBuf> = std::fs::read_dir(gv.join(group))
        .map(|d| {
            d.filter_map(|e| e.ok())
                .map(|e| e.path())
                .filter(|p| p.extension().is_some_and(|x| x == "yml"))
                .collect()
        })
        .unwrap_or_default();
    files.sort();
    let mut found: Option<serde_yaml::Value> = None;
    for f in &files {
        if let Some(v) = std::fs::read_to_string(f)
            .ok()
            .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
            .and_then(|d| d.get(var).cloned())
        {
            found = Some(v);
        }
    }
    if found.is_none() {
        found = std::fs::read_to_string(gv.join("all.yml"))
            .ok()
            .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
            .and_then(|d| d.get(var).cloned());
    }
    match found.as_ref().and_then(|v| v.as_str()).map(str::trim) {
        Some(h) if !h.is_empty() && !h.contains("{{") => Ok(h.to_string()),
        Some(h) if h.contains("{{") => Err(format!("{var} for {group} is templated ({h}); the one host it names cannot be read from the checkout")),
        _ => Err(format!("{var} is not set for {group} in ops/ansible/group_vars; the component runs on the one host it names")),
    }
}

/// The pins half of [`resolve`]: var, ledger and members, without the play.
pub fn declared(
    repo: &Path,
    component: &str,
    goatnet: &str,
    only_group: Option<&str>,
) -> Result<Declared> {
    // The merged table: a lite goatnet is declared in the sidecar, never in fleet-pins.yaml.
    let table = crate::pins::load_table(&repo.join("ops/pins/fleet-pins.yaml"))?;
    let pins = serde_yaml::to_value(
        serde_json::json!({"goatnets": table.goatnets, "components": table.components}),
    )
    .map_err(|e| goat_errors::coded("GB-322", format!("could not serialize: {e}")))?;
    let comp = pins
        .get("components")
        .and_then(|c| c.get(component))
        .ok_or_else(|| goat_errors::coded("GB-001", format!("unknown component {component:?}")))?;
    let g = pins
        .get("goatnets")
        .and_then(|g| g.get(goatnet))
        .ok_or_else(|| {
            let mut known: Vec<String> = pins
                .get("goatnets")
                .and_then(|g| g.as_mapping())
                .map(|m| {
                    m.keys()
                        .filter_map(|k| k.as_str().map(String::from))
                        .collect()
                })
                .unwrap_or_default();
            known.sort();
            goat_errors::coded(
                "GB-002",
                format!("unknown goatnet {goatnet:?}; known: {known:?}"),
            )
        })?;
    let deviations = comp.get("deviations").and_then(|d| d.as_mapping());
    // An opt-in component this goatnet did not opt in to: no member runs it, and
    // there is nothing to deploy or verify (the script avenue, same words).
    if table
        .components
        .get(component)
        .is_some_and(|c| crate::pins::opted_out(c, goatnet))
    {
        return Err(goat_errors::coded("GB-003", format!("goatnet {goatnet:?} does not run component {component:?}: it is opt-in, and the goatnet does not list it under opt_in:")).into());
    }
    let is_absent = |scope: &str| -> bool {
        deviations
            .and_then(|d| d.get(serde_yaml::Value::String(scope.to_string())))
            .and_then(|v| v.get("absent"))
            .and_then(|a| a.as_bool())
            .unwrap_or(false)
    };
    let declared: Vec<String> = g
        .get("members")
        .and_then(|m| m.as_sequence())
        .map(|seq| {
            seq.iter()
                .filter_map(|x| x.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default();
    let (members, skipped) = match only_group {
        Some(req) => {
            if !declared.iter().any(|m| m == req) {
                return Err(goat_errors::coded(
                    "GB-003",
                    format!("--group {req:?} is not a member of goatnet {goatnet:?}"),
                )
                .into());
            }
            // The script takes the FIRST deviation scope that exists, member before goatnet.
            let scope = [req, goatnet].into_iter().find(|sc| {
                deviations
                    .map(|d| d.contains_key(serde_yaml::Value::String(sc.to_string())))
                    .unwrap_or(false)
            });
            if scope.map(is_absent).unwrap_or(false) {
                return Err(goat_errors::coded(
                    "GB-003",
                    format!("--group {req:?} does not run component {component:?} (absent: true)"),
                )
                .into());
            }
            (vec![req.to_string()], vec![])
        }
        None => {
            let members = declared.iter().filter(|m| !is_absent(m)).cloned().collect();
            let skipped = declared.iter().filter(|m| is_absent(m)).cloned().collect();
            (members, skipped)
        }
    };
    let var = s(comp.get("var"));
    if var.is_empty() {
        return Err(goat_errors::coded(
            "GB-004",
            format!("component {component:?} declares no var in fleet-pins.yaml"),
        )
        .into());
    }
    let ledger = {
        let l = s(comp.get("ledger_component"));
        if l.is_empty() {
            component.to_string()
        } else {
            l
        }
    };
    Ok(Declared {
        var,
        ledger,
        members,
        skipped,
    })
}

/// Open group `g`'s verify step, one of deploy's five, as its own phase.
fn verify_phase(g: &str) {
    crate::runner::phase(
        &format!("verify:{g}"),
        &format!("every host of {g} names the declared ref"),
        "",
    );
}

/// A verify step the deploy skips for group `g` is still a phase of the record,
/// with `why` as its verdict, so `runs diff` sees it go from skipped to checked.
fn skipped_verify(g: &str, why: &str) {
    verify_phase(g);
    crate::runner::skipped(why);
}

/// The mesh probe a deploy starts: what a dry run prints, and what runs.
fn netbird_status_cmd() -> Cmd {
    let mut c = Cmd::new("netbird");
    c.arg("status");
    c
}

fn netbird_status() -> (String, String) {
    let out = netbird_status_cmd().output();
    let text = out
        .map(|o| String::from_utf8_lossy(&o.stdout).to_string())
        .unwrap_or_default();
    let field = |key: &str| {
        text.lines()
            .find(|l| l.starts_with(key))
            .map(|l| l[key.len()..].trim().to_string())
            .unwrap_or_default()
    };
    (field("Profile:"), field("Management:"))
}

/// The first `ansible_host=` of the first member group in the mesh inventory.
fn mesh_host(repo: &Path, members: &[String]) -> Option<String> {
    let text =
        std::fs::read_to_string(repo.join("ops/ansible/inventory/mgmt-hosts-mesh.ini")).ok()?;
    for g in members {
        let header = format!("[{g}]");
        let mut inside = false;
        for line in text.lines() {
            let t = line.trim();
            if t == header {
                inside = true;
                continue;
            }
            if inside && t.starts_with('[') {
                break;
            }
            if inside {
                if let Some(i) = t.find("ansible_host=") {
                    let v: String = t[i + "ansible_host=".len()..]
                        .chars()
                        .take_while(|c| !c.is_whitespace())
                        .collect();
                    if !v.is_empty() {
                        return Some(v);
                    }
                }
            }
        }
    }
    None
}

fn reachable(host: &str, port: u16) -> bool {
    let addr: Option<SocketAddr> = format!("{host}:{port}")
        .to_socket_addrs()
        .ok()
        .and_then(|mut a| a.next());
    addr.map(|a| TcpStream::connect_timeout(&a, Duration::from_secs(3)).is_ok())
        .unwrap_or(false)
}

fn has_door(repo: &Path, name: &str) -> bool {
    yaml(&repo.join("ops/ansible/inventory/doors.yaml"))
        .ok()
        .and_then(|d| {
            d.get("doors")
                .and_then(|x| x.get(name))
                .and_then(|x| x.get("type"))
                .and_then(|t| t.as_str())
                .map(|t| t == "ssm")
        })
        .unwrap_or(false)
}

/// Step 4: the transport: the mesh, the door, or the base inventory. The mesh is
/// decided by the profile or the first host; deploy-component.sh asks every host
/// and reads each one's name before it writes. Its inventories
/// also carry each member group's typed inventory ([`typed_inventories`]).
pub fn transport(repo: &Path, name: &str, members: &[String], dry_run: bool) -> Result<Transport> {
    let mut t = base_transport(repo, name, members, dry_run)?;
    for i in typed_inventories(repo, members)? {
        if !t.inventories.contains(&i) {
            t.inventories.push(i);
        }
    }
    Ok(t)
}

/// The inventory a target type names for a member group of its own
/// (network-jump: inventory/{site}-network-jump.ini), when the checkout has
/// that file. A typed group's machines are listed there alone, so without it
/// Ansible answers for none of them.
fn typed_inventories(repo: &Path, members: &[String]) -> Result<Vec<String>> {
    let targets = crate::targets::load(repo)?;
    let mut out = Vec::new();
    for g in members {
        for ty in targets.names().into_iter().filter_map(|n| targets.get(n)) {
            let Some(site) = site_of_group(&ty.group_template(), g) else {
                continue;
            };
            if ty.group(&site) != *g {
                continue;
            }
            if let Some(i) = ty
                .inventory(&site)
                .filter(|i| repo.join("ops/ansible").join(i).is_file())
            {
                if !out.contains(&i) {
                    out.push(i);
                }
            }
        }
    }
    Ok(out)
}

/// The site a group template gives `group`: `{site_us}_network_jump_hosts`
/// and `zagros_network_jump_hosts` give `zagros`. None when the template holds
/// no site or does not match.
fn site_of_group(template: &str, group: &str) -> Option<String> {
    let (key, at) = ["{site_us}", "{site}"]
        .iter()
        .find_map(|k| template.find(k).map(|at| (*k, at)))?;
    let mid = group
        .strip_prefix(&template[..at])?
        .strip_suffix(&template[at + key.len()..])?;
    (!mid.is_empty()).then(|| {
        if key == "{site_us}" {
            mid.replace('_', "-")
        } else {
            mid.to_string()
        }
    })
}

fn base_transport(repo: &Path, name: &str, members: &[String], dry_run: bool) -> Result<Transport> {
    let (profile, mgmt) = netbird_status();
    let mesh = mesh_host(repo, members);
    let base = "inventory/mgmt-hosts.ini".to_string();
    if profile == name && mgmt == "Connected" {
        return Ok(Transport {
            kind: "mesh".into(),
            detail: format!("mesh (this laptop is on the {name} profile)"),
            inventories: vec![base, "inventory/mgmt-hosts-mesh.ini".into()],
        });
    }
    // GOAT_MESH_PROBE=0 skips the three-second reach test (CI has no mesh; the
    // parity gate runs both sides without it). The script honours the same variable.
    let probe = std::env::var("GOAT_MESH_PROBE")
        .map(|v| v != "0")
        .unwrap_or(true);
    if let (Some(h), true) = (&mesh, probe) {
        if reachable(h, 22) {
            return Ok(Transport {
                kind: "mesh".into(),
                detail: format!(
                    "mesh (this laptop reaches {h}:22; netbird profile reads '{profile}')"
                ),
                inventories: vec![base, "inventory/mgmt-hosts-mesh.ini".into()],
            });
        }
    }
    if has_door(repo, name) {
        let opener = repo.join("ops/scripts/door-open.sh");
        // GOAT_DOOR_OPEN=0 decides the door without opening it: CI's parity gates
        // pin the path where nothing is reachable, and an SSM door there only times out.
        let open = std::env::var("GOAT_DOOR_OPEN")
            .map(|v| v != "0")
            .unwrap_or(true);
        if !dry_run && open {
            let st = Cmd::new(&opener)
                .arg(name)
                .output()
                .map(|o| o.status.success())
                .unwrap_or(false);
            if !st {
                return Err(
                    goat_errors::coded("GB-006", format!("door to {name} did not open")).into(),
                );
            }
        }
        return Ok(Transport {
            kind: "door".into(),
            detail: format!("door ({} {name})", opener.display()),
            inventories: vec![base, "inventory/doors-groupvars.ini".into()],
        });
    }
    Ok(Transport {
        kind: "direct".into(),
        detail: "direct (mgmt-hosts.ini)".into(),
        inventories: vec![base],
    })
}

pub(crate) fn want(repo: &Path, group: &str, var: &str) -> Option<String> {
    let text = std::fs::read_to_string(
        repo.join("ops/ansible/group_vars")
            .join(group)
            .join("pins.yml"),
    )
    .ok()?;
    let line = text.lines().find(|l| l.starts_with(&format!("{var}:")))?;
    let v = pin_value(&line[var.len() + 1..]);
    if v.is_empty() {
        None
    } else {
        Some(v)
    }
}

/// The value of a pins.yml line as YAML reads it, which is what Ansible
/// installs: quotes removed and a trailing `# comment` dropped. A value that is
/// not a YAML string is returned as written, and [`digest_pinned`] refuses it.
/// The script avenue reads the line the same way (`pin_ref`, PyYAML).
pub(crate) fn pin_value(raw: &str) -> String {
    let raw = raw.trim();
    match serde_yaml::from_str::<serde_yaml::Value>(raw) {
        Ok(serde_yaml::Value::String(s)) => s,
        _ => raw.to_string(),
    }
}

/// Steps 1–4 without touching a host: what a run would do.
pub fn plan(repo: &Path, o: &Options) -> Result<Plan> {
    let (resolved, no_play) = if o.verify_only {
        resolve_to_read(repo, o.component, o.goatnet, o.only_group)?
    } else {
        (resolve(repo, o.component, o.goatnet, o.only_group)?, None)
    };
    let name = o.goatnet.replace('_', "-");
    // With no play there is nothing to template, so no secret is asked for.
    let mut secrets = if no_play.is_some() {
        BTreeMap::new()
    } else {
        secrets_needed(
            repo,
            &resolved.members,
            o.component,
            &resolved.ledger,
            &resolved.hosts_play,
        )
    };
    // The play after the component's own templates its own secrets, named here
    // with the component's, before any host.
    let (then_acme, then_lan) = if o.verify_only {
        (Vec::new(), Vec::new())
    } else {
        then_groups(repo, o.component, &resolved.members)?
    };
    for (groups, play) in [(&then_acme, THEN_ACME), (&then_lan, THEN_LAN)] {
        if !groups.is_empty() {
            secrets.extend(secrets_needed(
                repo,
                groups,
                "traefik",
                "traefik",
                &repo.join("ops/ansible").join(play),
            ));
        }
    }
    // Presence is the declared posture's (ADR 1204): under a value store the
    // values are in its file, not yet in this shell.
    let have = crate::secrets::available(repo, &secret_names(&secrets));
    let secrets_missing: Vec<String> = secrets
        .values()
        .filter(|e| !crate::doctor::satisfied(&have, e))
        .cloned()
        .collect();
    // A run that refuses for a secret opens no door; reading ledgers needs none.
    let no_door = o.dry_run || (!o.verify_only && !secrets_missing.is_empty());
    let transport = transport(repo, &name, &resolved.members, no_door)?;
    let mut wants = BTreeMap::new();
    for g in &resolved.members {
        if let Some(w) = want(repo, g, &resolved.var) {
            wants.insert(g.clone(), w);
        }
    }
    Ok(Plan {
        component: o.component.into(),
        goatnet: o.goatnet.into(),
        name,
        resolved,
        no_play,
        secrets,
        secrets_missing,
        available: have,
        transport,
        wants,
        then_acme,
        then_lan,
    })
}

/// The variables a plan's play templates from the environment, each once, in
/// order: the names the presence probe asks for, and no others.
fn secret_names(secrets: &BTreeMap<String, String>) -> Vec<String> {
    secrets
        .values()
        .cloned()
        .collect::<std::collections::BTreeSet<_>>()
        .into_iter()
        .collect()
}
fn not_done(name: &str, detail: String) -> Check {
    Check {
        name: name.to_string(),
        ok: false,
        detail,
        fix: None,
    }
}

pub(crate) fn render_ref(r: &str) -> String {
    match crate::settings::ghcr_org_global() {
        Some(org) => r.replace("{{ ghcr_org }}", &org),
        None => r.to_string(),
    }
}

/// One host's inventory name: no Ansible pattern, list or wildcard.
/// The base inventory every deploy loads first.
const BASE_INVENTORY: &str = "ops/ansible/inventory/mgmt-hosts.ini";

/// Why `node` is not one host of `group` in the base inventory, or None when it
/// is. The group's hosts include its child groups' (`[g:children]`), as an
/// Ansible pattern takes them; a name that is a group there is refused. The
/// script avenue reads the file the same way (deploy-component.sh, --node).
pub(crate) fn node_refusal(repo: &Path, group: &str, node: &str) -> Option<String> {
    let text = match std::fs::read_to_string(repo.join(BASE_INVENTORY)) {
        Ok(t) => t,
        Err(e) => {
            return Some(format!(
                "--node {node} cannot be checked: {BASE_INVENTORY} cannot be read ({e})"
            ))
        }
    };
    let (mut hosts, mut children): (BTreeMap<String, Vec<String>>, BTreeMap<String, Vec<String>>) =
        (BTreeMap::new(), BTreeMap::new());
    let mut section: Option<(String, &str)> = None;
    for line in text.lines().map(str::trim) {
        if line.is_empty() || line.starts_with('#') || line.starts_with(';') {
            continue;
        }
        if let Some(sec) = line.strip_prefix('[').and_then(|l| l.strip_suffix(']')) {
            let (g, kind) = sec.split_once(':').unwrap_or((sec, ""));
            hosts.entry(g.to_string()).or_default();
            section = Some((
                g.to_string(),
                if kind == "children" {
                    "children"
                } else if kind.is_empty() {
                    "hosts"
                } else {
                    "vars"
                },
            ));
            continue;
        }
        let word = line
            .split_whitespace()
            .next()
            .unwrap_or_default()
            .to_string();
        match &section {
            Some((g, "hosts")) => hosts.entry(g.clone()).or_default().push(word),
            Some((g, "children")) => children.entry(g.clone()).or_default().push(word),
            _ => {}
        }
    }
    if hosts.contains_key(node) || children.contains_key(node) {
        return Some(format!(
            "--node {node} is a group in {BASE_INVENTORY}, not one machine: name a host of {group}"
        ));
    }
    let (mut seen, mut todo, mut members) =
        (BTreeSet::new(), vec![group.to_string()], BTreeSet::new());
    while let Some(g) = todo.pop() {
        if seen.insert(g.clone()) {
            members.extend(hosts.get(&g).cloned().unwrap_or_default());
            todo.extend(children.get(&g).cloned().unwrap_or_default());
        }
    }
    (!members.contains(node)).then(|| format!("--node {node} is not a host of {group} in {BASE_INVENTORY}: name one machine of the group"))
}

fn node_name(n: &str) -> bool {
    regex::Regex::new(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
        .unwrap()
        .is_match(n)
        && !["all", "ungrouped"].contains(&n)
}

/// The deploy play's arguments for group `g`: the inventories, the play, the
/// target as two words, the accepted risk (ADR 1211), and each of `extra` (a
/// release component's variables) as its own `-e`.
pub(crate) fn deploy_args(
    repo: &Path,
    inv: &[String],
    play: &Path,
    target_flag: &str,
    g: &str,
    accept: Option<&str>,
    extra: &[String],
) -> Vec<String> {
    let mut args = inv.to_vec();
    if crate::source::is_play(repo, play) {
        // Ansible reads group_vars and host_vars beside the play or an inventory
        // file: this one names no host, and is beside the checkout's own.
        args.extend(["-i".to_string(), crate::source::VARS_HERE.to_string()]);
    }
    args.push(crate::source::play_word(repo, play));
    // The flag and its value, two words: `-e`, `<var>=<group>` or `-l`, `<group>`.
    match target_flag.split_once(' ') {
        Some((flag, value)) => {
            args.push(flag.to_string());
            args.push(format!("{value}{g}"));
            // A play targeted by -e is also limited to the group: the same hosts,
            // and the limit the rehearsal gate in ansible-preflight.sh resolves
            // the run's hosts with (ops/release/rehearsal_gate.py). A --node
            // run's own -l comes after this one and narrows it to the machine.
            if flag == "-e" {
                args.extend(["-l".to_string(), g.to_string()]);
            }
        }
        None => args.push(format!("{target_flag}{g}")),
    }
    if let Some(accept) = accept {
        args.push("-e".into());
        args.push(format!("{{\"rollback_preflight_accept\": {accept}}}"));
    }
    // The data router's play may render a router whose live config names no
    // certificate (a pin move on a site router the portal does not run beside):
    // its first-render check turns the role's bootstrap on only where that render
    // takes access from no one (tasks/zenoh-slot-fragment-first-render.yml), as
    // standup phase 9 and join-node ask it to.
    if play.file_name().and_then(|f| f.to_str()) == Some(ZENOH_PLAY) {
        args.push("-e".into());
        args.push(ZENOH_BOOTSTRAP_IF_UNASSIGNED.into());
    }
    for e in extra {
        args.push("-e".into());
        args.push(e.clone());
    }
    args
}

/// The data router's deploy play.
pub(crate) const ZENOH_PLAY: &str = "zenoh-deploy.yml";
/// The extra var every run of [`ZENOH_PLAY`] carries.
pub(crate) const ZENOH_BOOTSTRAP_IF_UNASSIGNED: &str =
    "zenoh_slot_fragment_bootstrap_if_unassigned=true";

/// Run `ansible-preflight.sh` (or `ansible`/`ansible-inventory`) from ops/ansible under ops/scripts/with-aws, as the script does.
pub(crate) fn ansible_cmd(repo: &Path, tool: &str, args: &[String]) -> Cmd {
    // AWS credentials through ops/scripts/with-aws (ADR 1204): aws-vault where the
    // team uses it, a plain AWS profile or none where it does not.
    let mut c = Cmd::new("../scripts/with-aws");
    c.current_dir(repo.join("ops/ansible"));
    c.env("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES");
    // A checkout that needs no AWS (a LAN goatlite, or deploy.cloud: none) is
    // never sent to aws-vault, as the standup's plays are not; a GOAT_AWS_MODE
    // the person set is theirs and is kept.
    if crate::settings::sets_aws_mode_none_with(repo, &|k| std::env::var(k).ok()) {
        c.env("GOAT_AWS_MODE", "none");
    }
    c.arg(crate::settings::aws_profile(repo)).arg("--");
    if tool == "preflight" {
        c.arg("../scripts/ansible-preflight.sh");
    } else {
        c.arg(tool);
    }
    c.args(args);
    // `-v` logs the line when it runs: the runner traces every command.
    c
}

pub(crate) fn inventory_args(t: &Transport) -> Vec<String> {
    t.inventories
        .iter()
        .flat_map(|i| ["-i".to_string(), i.clone()])
        .collect()
}

/// The hosts of a group that are NOT the single-homed writer (ADR 1084 §D3, F-547).
pub(crate) fn skip_hosts(repo: &Path, t: &Transport, group: &str, write_role: &str) -> Vec<String> {
    if write_role.is_empty() {
        return vec![];
    }
    if write_role.starts_with(ONE_HOST) {
        // The same split verification uses; an unreadable one skips nobody.
        return expected_hosts(repo, t, group, write_role)
            .map(|(_, skip)| skip)
            .unwrap_or_default();
    }
    let mut args = inventory_args(t);
    args.push("--list".into());
    let out = ansible_cmd(repo, "ansible-inventory", &args).output();
    let Ok(out) = out else { return vec![] };
    let Ok(inv) = serde_json::from_slice::<serde_json::Value>(&out.stdout) else {
        return vec![];
    };
    let hosts: Vec<String> = inv
        .get(group)
        .and_then(|g| g.get("hosts"))
        .and_then(|h| h.as_array())
        .map(|a| {
            a.iter()
                .filter_map(|x| x.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default();
    let meta = inv
        .get("_meta")
        .and_then(|m| m.get("hostvars"))
        .cloned()
        .unwrap_or_default();
    hosts
        .into_iter()
        .filter(|h| {
            meta.get(h)
                .and_then(|v| v.get("router_role"))
                .and_then(|r| r.as_str())
                .unwrap_or("A")
                .to_uppercase()
                != write_role.to_uppercase()
        })
        .collect()
}

/// The hosts of a group (and its child groups, as an ansible pattern targets them) that
/// must answer a ledger read, and the single-homed non-writers that need not
/// (ADR 1084 §D3). Unlike [`skip_hosts`], a failed or unreadable inventory is an error:
/// verification must not read "nothing to check" as "converged" (#1545).
pub(crate) fn expected_hosts(
    repo: &Path,
    t: &Transport,
    group: &str,
    write_role: &str,
) -> std::result::Result<(Vec<String>, Vec<String>), String> {
    let mut args = inventory_args(t);
    args.push("--list".into());
    let out = ansible_cmd(repo, "ansible-inventory", &args)
        .output()
        .map_err(|e| format!("cannot run ansible-inventory: {e}"))?;
    if !out.status.success() {
        return Err(format!(
            "ansible-inventory exited {}",
            out.status
                .code()
                .map_or("by signal".into(), |c| c.to_string())
        ));
    }
    let inv: serde_json::Value = serde_json::from_slice(&out.stdout)
        .map_err(|_| "ansible-inventory output is not JSON".to_string())?;
    match write_role.strip_prefix(ONE_HOST) {
        Some(var) => split_one_host(&inv, group, var, &one_host(repo, group, var)?),
        None => Ok(split_expected(&inv, group, write_role)),
    }
}

/// A one-host component's split: (the host `var` names, the group's other hosts).
/// A host that is not in the group is an error: nothing would be verified.
fn split_one_host(
    inv: &serde_json::Value,
    group: &str,
    var: &str,
    host: &str,
) -> std::result::Result<(Vec<String>, Vec<String>), String> {
    let (all, _) = split_expected(inv, group, "");
    if !all.iter().any(|h| h == host) {
        return Err(format!("{var} for {group} names {host}, which is not a host of {group} in the loaded inventories"));
    }
    Ok(all.into_iter().partition(|h| h == host))
}

/// [`expected_hosts`] on an inventory already read: (expected, skipped).
fn split_expected(
    inv: &serde_json::Value,
    group: &str,
    write_role: &str,
) -> (Vec<String>, Vec<String>) {
    let strs = |v: Option<&serde_json::Value>| -> Vec<String> {
        v.and_then(|h| h.as_array())
            .map(|a| {
                a.iter()
                    .filter_map(|x| x.as_str().map(String::from))
                    .collect()
            })
            .unwrap_or_default()
    };
    let (mut hosts, mut seen, mut todo) = (
        Vec::<String>::new(),
        std::collections::HashSet::new(),
        vec![group.to_string()],
    );
    while let Some(g) = todo.pop() {
        if !seen.insert(g.clone()) {
            continue;
        }
        let entry = inv.get(&g);
        for h in strs(entry.and_then(|e| e.get("hosts"))) {
            if !hosts.contains(&h) {
                hosts.push(h);
            }
        }
        todo.extend(strs(entry.and_then(|e| e.get("children"))));
    }
    let meta = inv.get("_meta").and_then(|m| m.get("hostvars"));
    let writer = write_role.to_uppercase();
    hosts.into_iter().partition(|h| {
        writer.is_empty()
            || meta
                .and_then(|m| m.get(h))
                .and_then(|v| v.get("router_role"))
                .and_then(|r| r.as_str())
                .unwrap_or("A")
                .to_uppercase()
                == writer
    })
}

/// `deploy` on real hosts. Exit 0 when every host's ledger names the declared
/// digest with `action: deploy`; 3 otherwise; 1 when refused before any host.
pub fn deploy(repo: &Path, o: &Options) -> Result<Report> {
    if !o.dry_run && !o.verify_only {
        crate::source::record_tags();
    }
    let (mut report, graded) = deploy_graded(repo, o)?;
    if o.verify_only {
        report.machines = Some(graded);
    }
    Ok(report)
}

/// [`deploy`], with every host row it graded as a machines entry: what the push
/// converger's `observe_on` reads its outcomes from (gate D).
pub(crate) fn deploy_graded(repo: &Path, o: &Options) -> Result<(Report, Vec<crate::Machine>)> {
    // This converger is push. An environment declared to pull is refused before
    // any step: the pull converger is not built, and pushing would change what
    // the declaration means once it is.
    if !o.verify_only {
        crate::converger::refuse_pull_agent(repo, o.goatnet)?;
    }
    if let Some(n) = o.node {
        // It is an Ansible pattern below: one host's name, and nothing wider.
        if o.only_group.is_none() || !node_name(n) {
            return Err(goat_errors::coded(
                "GB-003",
                format!("--node {n:?} is one machine's inventory name, with the --group it is in"),
            )
            .into());
        }
        // And a host of that group, read from the base inventory before any door
        // opens or play runs: a group's name would play on all its hosts.
        if let Some(why) = node_refusal(repo, o.only_group.unwrap_or_default(), n) {
            return Err(goat_errors::coded("GB-003", why).into());
        }
    }
    let mut checks = Vec::new();
    // `verify`'s machines list (gate D): one entry per host row graded below.
    let mut graded: Vec<crate::Machine> = Vec::new();
    let name = o.goatnet.replace('_', "-");
    // The runner frames and records each step's commands under it
    // (crates/goatbuilder/src/runner.rs); the names are the five steps, the
    // last two once per group.
    crate::runner::phase("prep", "the rollout facts and the ack gate", "");

    // Prep phase (ADR 1211): the reversibility readout, first, before anything
    // is cut — the three facts, then the ack gate. A `none` or
    // `restore-required` rollout is not cleanly reversible, so it proceeds only
    // with an explicit --ack, whose acceptance is recorded in the ledger row. It
    // does NOT hard-block: a stateful cutover stays possible, knowingly.
    let accept_var: Option<String> = {
        let facts = crate::preflight::declaration(repo, o.component)
            .ok()
            .map(|d| crate::preflight::grade_facts(&d));
        match &facts {
            Some(f) => {
                // The readout is informational here (ok rows): the prep phase prints
                // the three facts, it does not flip the deploy's convergence verdict.
                // The ack gate below is what enforces; `goatbuilder preflight` is where
                // an undeclared fact grades not-clean.
                checks.push(ok(&format!("{name}/preflight/state"), format!("State: {}", f.state)));
                checks.push(ok(&format!("{name}/preflight/rollback"), format!("Rollback: {}", f.rollback)));
                checks.push(ok(&format!("{name}/preflight/scope"), format!("Scope: {}", f.scope)));
                checks.push(ok(&format!("{name}/preflight"), format!("prep: {}", crate::preflight::readout_line(f))));
            }
            None => checks.push(ok(&format!("{name}/preflight"), "prep: rollout facts unavailable from the pins (the resolve below refuses an unknown component)".into())),
        }
        let mut accept = None;
        if !o.dry_run && !o.verify_only {
            if let Some(f) = &facts {
                if let Some(kind) = crate::preflight::needs_ack(f) {
                    if o.ack.trim().is_empty() {
                        checks.push(refused(
                            &format!("{name}/preflight/ack"),
                            format!("rollback: {kind} — this rollout is not cleanly reversible (undo is not a pin flip)"),
                            "re-run with --ack \"<your name>\": the readout and the accepted risk are written into the deploy ledger row",
                        ));
                        return Ok((Report::new("deploy", checks, EXIT_REFUSED), graded));
                    }
                    accept = Some(crate::preflight::accepted_risk_json(f, o.ack));
                }
            }
        }
        accept
    };

    // Release ladder (ADR 1120, GB-373), as deploy-component.sh applies it:
    // after the pins resolve and before the fresh-source check, the secrets and
    // any transport. Each member group's declared digest must be what the rung
    // below pins (ops/release/ladder_gate.py), and that rung must have
    // converged on it (a --verify-only read of its ledgers; a dry run names the
    // read). A verify-only run deploys nothing and is not judged.
    let mut ladder_skip: Option<String> = None;
    // What a dry run found that a real run refuses before any host. A dry run
    // runs every check that touches no host, prints each refusal as a FAIL row,
    // goes on to print the whole plan, and exits 1 (refused) at the end.
    let mut would_refuse: Vec<String> = Vec::new();
    let ladder_judged = !o.verify_only && o.ladder != crate::ladder::Mode::NotJudged;
    if ladder_judged {
        let r = resolve(repo, o.component, o.goatnet, o.only_group)?;
        let wants: Vec<(String, String)> = r
            .members
            .iter()
            .map(|g| (g.clone(), want(repo, g, &r.var).unwrap_or_default()))
            .collect();
        let gate = match crate::ladder::check(repo, o.component, o.goatnet, &wants, o.ladder) {
            Ok(g) => g,
            Err(e) if o.dry_run => {
                checks.push(not_done(&format!("{name}/ladder"), format!("{e:#}")));
                would_refuse.push("ladder".into());
                Default::default()
            }
            Err(e) => return Err(e),
        };
        // The probes the gate started, as every dry-run probe is printed (C11).
        if o.dry_run {
            checks.extend(gate.ran.iter().map(|l| ok("probe-ran", l.clone())));
        }
        for (g, msg) in gate.passed {
            checks.push(ok(&format!("{name}/{g}/ladder"), msg));
        }
        ladder_skip = gate.skip;
        for lg in &gate.lower {
            if o.dry_run {
                checks.push(ok(
                    &format!("{name}/ladder"),
                    crate::ladder::dry_confirm_line(o.component, lg),
                ));
                continue;
            }
            checks.push(ok(
                &format!("{name}/ladder"),
                crate::ladder::confirming_line(o.component, lg, o.goatnet),
            ));
            let below = Options {
                component: o.component,
                goatnet: lg,
                only_group: None,
                node: None,
                dry_run: false,
                verify_only: true,
                ack: o.ack,
                ladder: o.ladder,
            };
            let (r, _) = deploy_graded(repo, &below)?;
            if !r.ok {
                return Err(crate::ladder::not_converged(o.component, lg, o.goatnet));
            }
            checks.extend(r.checks);
        }
    }

    // Fresh source (C3): once, before the secrets gate and the transport (a door
    // opens there), as the script orders it; every play of this run is then
    // judged against the same trunk commit (ops/scripts/fresh-source.sh). A dry
    // run runs it too: it reads the checkout and the trunk, never a host.
    let mut trunk = String::new();
    if o.verify_only && o.dry_run {
        checks.extend(crate::fresh::release_tag_probe(repo).map(|c| ok("probe-ran", c.line())));
        checks.push(ok("probe", crate::fresh::command(repo).line()));
    }
    if !o.verify_only {
        resolve(repo, o.component, o.goatnet, o.only_group)?;
        crate::runner::phase("fresh-source", "the checkout is current with the trunk", "");
        if o.dry_run {
            checks.extend(crate::fresh::release_tag_probe(repo).map(|c| ok("probe-ran", c.line())));
            checks.push(ok("probe-ran", crate::fresh::command(repo).line()));
        }
        // A dry run reports a check that could not be made as a refusal (a real
        // run stops on it), and still prints the plan.
        let f = match crate::fresh::check(repo) {
            Ok(f) => f,
            Err(e) if o.dry_run => crate::fresh::Fresh {
                trunk: String::new(),
                check: Check {
                    name: "fresh-source".into(),
                    ok: false,
                    detail: format!("{e:#}"),
                    fix: None,
                },
            },
            Err(e) => return Err(e),
        };
        let refused = f.refused();
        trunk = f.trunk.clone();
        checks.push(f.check);
        if refused {
            if !o.dry_run {
                return Ok((Report::new("deploy", checks, EXIT_REFUSED), graded));
            }
            would_refuse.push("fresh-source".into());
        }
    }
    // A pin with no digest (C1): deploy installs only a digest-pinned ref, and
    // refuses any other before any host, whatever fresh-source said of the tree.
    // Before plan(), which opens a door.
    if !o.verify_only {
        let r = resolve(repo, o.component, o.goatnet, o.only_group)?;
        let mut unpinned = false;
        for g in &r.members {
            let Some(w) = want(repo, g, &r.var).filter(|w| !digest_pinned(w)) else {
                continue;
            };
            unpinned = true;
            checks.push(refused(
                &format!("{name}/{g}/digest"),
                no_digest_line(&r.var, g, &w),
                "pin the ref by its digest (<image>:<tag>@sha256:<digest>) in ops/pins/fleet-pins.yaml, then: goatbuilder pins",
            ));
        }
        if unpinned {
            if !o.dry_run {
                return Ok((Report::new("deploy", checks, EXIT_REFUSED), graded));
            }
            would_refuse.push("digest".into());
        }
    }
    // The goatnet's signed intent (GB-383), as `pins --check` verifies it: offline,
    // from the checkout, before plan() opens a door. What is deployed is then what
    // the goatnet's CA signed. --verify-only deploys nothing and is not judged.
    if !o.verify_only {
        let intent = crate::pins::check_goatnet(repo, o.goatnet);
        if let (true, Some(line)) = (o.dry_run, &intent.ran) {
            checks.push(ok("probe-ran", line.clone()));
        }
        if intent.why.is_empty() {
            checks.push(ok(
                &format!("{name}/intent"),
                format!("signed intent verified: {}", intent.detail),
            ));
        } else {
            checks.push(refused(
                &format!("{name}/intent"),
                intent_line(o.goatnet, &intent.why),
                "goatbuilder pins --check says what differs; regenerate with goatbuilder pins, re-sign the intent, and commit both",
            ));
            if !o.dry_run {
                return Ok((Report::new("deploy", checks, EXIT_REFUSED), graded));
            }
            would_refuse.push("intent".into());
        }
    }
    // A release component's files, fetched and verified here before any host
    // and before plan() opens a door (GB-381). A dry run does the same and says
    // what a real run would refuse; a verify-only run compares each host's file
    // with them, and its dry run reads nothing.
    let release = crate::release_deploy::component(repo, o.component);
    let mut releases: BTreeMap<
        String,
        std::result::Result<crate::release_deploy::Release, String>,
    > = BTreeMap::new();
    if let Some(c) = release.as_ref().filter(|_| !(o.dry_run && o.verify_only)) {
        let r = if o.verify_only {
            resolve_to_read(repo, o.component, o.goatnet, o.only_group)?.0
        } else {
            resolve(repo, o.component, o.goatnet, o.only_group)?
        };
        for g in &r.members {
            let Some(w) = want(repo, g, &r.var) else {
                continue;
            };
            let row = format!("{name}/{g}/release");
            match crate::release_deploy::fetch(repo, c, &w) {
                Ok(f) => {
                    checks.push(ok(&row, f.line()));
                    releases.insert(g.clone(), Ok(f));
                }
                Err(e) if o.verify_only => {
                    releases.insert(g.clone(), Err(crate::release_deploy::not_compared(&e)));
                }
                Err(e) => {
                    checks.push(refused(
                        &row,
                        crate::release_deploy::refusal(&e),
                        "goatbuilder explain GB-381 says what each check means",
                    ));
                    if !o.dry_run {
                        return Ok((Report::new("deploy", checks, EXIT_REFUSED), graded));
                    }
                    would_refuse.push("release".into());
                    releases.insert(g.clone(), Err(crate::release_deploy::refusal(&e)));
                }
            }
        }
    }
    would_refuse.dedup();
    crate::runner::phase(
        "transport",
        "the secrets, and how the hosts are reached",
        "",
    );
    let p = plan(repo, o)?;
    // Every value the run uses, with its source (gate row F2): the run record
    // carries it, and a dry run prints it. A secret by its source only.
    // Listing reads the secrets posture; a dry run prints those probes too.
    let (listed, listing_probes) = crate::secrets::probes_of(|| {
        crate::inputs::deploy::plan_inputs(repo, o, &p, &|k: &str| std::env::var(k).ok())
    });
    crate::inputs::record(&listed);
    let r = &p.resolved;
    if !r.skipped.is_empty() {
        checks.push(ok(
            &format!("{}/skipped", p.name),
            format!("absent: true, topology not skew: {}", r.skipped.join(" ")),
        ));
    }
    if !p.secrets_missing.is_empty() {
        let detail = format!(
            "{} on {} templates {} variable(s) from your environment; NOT SET: {}",
            p.component,
            p.name,
            p.secrets.len(),
            p.secrets_missing.join(" ")
        );
        let fix_text = crate::secrets::hint(repo, &p.secrets_missing);
        let fix = fix_text.as_str();
        if o.dry_run {
            // A real run refuses here, before any host; a dry run says so and
            // goes on printing the plan.
            checks.push(refused(
                &format!("{}/{}/secrets", p.name, p.component),
                detail,
                fix,
            ));
            would_refuse.push("secrets".into());
        } else if o.verify_only {
            // Reading the ledgers back templates nothing: the secrets gate belongs to the play.
            checks.push(ok(
                &format!("{}/{}/secrets", p.name, p.component),
                format!("{detail}; not needed for --verify-only (no play runs)"),
            ));
        } else {
            checks.push(refused(
                &format!("{}/{}/secrets", p.name, p.component),
                detail,
                fix,
            ));
            return Ok((Report::new("deploy", checks, EXIT_REFUSED), graded));
        }
    }
    checks.push(ok(
        &format!("{}/transport", p.name),
        format!(
            "groups [{}] via {}",
            r.members.join(" "),
            p.transport.detail
        ),
    ));
    match &p.no_play {
        Some(why) => checks.push(ok(
            &format!("{}/playbook", p.name),
            format!(
                "none: {why}; reading the ledgers runs no play; ledger component {}",
                r.ledger
            ),
        )),
        None => checks.push(ok(
            &format!("{}/playbook", p.name),
            format!(
                "{} {}<group>; ledger component {}",
                r.play.file_name().unwrap_or_default().to_string_lossy(),
                r.target_flag,
                r.ledger
            ),
        )),
    }
    if let Some(line) = then_line(&p.then_acme, &p.then_lan) {
        checks.push(ok(&format!("{}/then-playbook", p.name), line));
    }
    // The probes this dry run started itself, in plan(): the secrets posture
    // (secrets::available) and the mesh status (transport); their answers are
    // in the rows above.
    if o.dry_run {
        let names = secret_names(&p.secrets);
        if !names.is_empty() {
            checks.push(ok(
                "probe-ran",
                crate::secrets::available_cmd(repo, &names).line(),
            ));
        }
        checks.push(ok("probe-ran", netbird_status_cmd().line()));
        checks.extend(listing_probes.iter().map(|l| ok("probe-ran", l.clone())));
        checks.extend(crate::inputs::rows(&listed));
    }
    // Each play's output goes to $GOAT_DEPLOY_LOG_DIR when it is set, else to a
    // new directory of this run under the temp directory, this user only
    // (crate::scratch). That directory is kept after the run: a failed play's
    // row names its log. A dry run makes none and shows where it would be.
    let logdir = match std::env::var("GOAT_DEPLOY_LOG_DIR") {
        Ok(d) => d,
        Err(_) if o.dry_run => format!(
            "{}/goat-deploy-<new>",
            std::env::var("TMPDIR").unwrap_or_else(|_| "/tmp".into())
        ),
        Err(_) => crate::scratch::private_dir("goat-deploy-")
            .map_err(|e| {
                goat_errors::coded(
                    "GB-254",
                    format!("no private temporary directory for the plays' logs: {e}"),
                )
            })?
            .keep()
            .display()
            .to_string(),
    };
    let ts = stamp();
    let inv = inventory_args(&p.transport);
    let mut rc_not_converged = false;
    let mut verified = 0usize;
    // The registry token's store probes: a real run starts them with its first
    // play (registry_token::apply), so a dry run prints them there.
    let mut token_probes = if o.dry_run {
        crate::registry_token::dry_run_probes(repo)
    } else {
        Vec::new()
    };
    for g in &r.members {
        let Some(w) = p.wants.get(g) else {
            checks.push(ok(
                &format!("{}/{g}", p.name),
                format!(
                    "no {} in group_vars/{g}/pins.yml — nothing declared, skipping",
                    r.var
                ),
            ));
            continue;
        };
        let digest = w.rsplit('@').next().unwrap_or(w).to_string();
        let log = format!("{logdir}/goat-deploy-{}-{g}-{ts}.log", p.component);
        // The ledger rows as they stand before the play: the only reliable way to say
        // afterwards whether this run wrote a row or found one (a row's own ts is the
        // play's fact-gathering time, which a fact cache can make stale).
        crate::runner::phase(&format!("deploy:{g}"), &format!("the play on {g}"), "");
        // What is read back: the group, or the one machine of it.
        let who = o.node.unwrap_or(g);
        let before = if o.dry_run || o.verify_only {
            String::new()
        } else {
            read_tails(repo, &inv, who, &r.ledger)?
        };
        if !o.verify_only {
            let extra: Vec<String> = match releases.get(g) {
                Some(Ok(f)) => vec![format!("@{}", f.vars.display())],
                _ => vec![],
            };
            let mut args = deploy_args(
                repo,
                &inv,
                &r.play,
                &r.target_flag,
                g,
                accept_var.as_deref(),
                &extra,
            );
            if let Some(n) = o.node {
                args.extend(["-l".to_string(), n.to_string()]);
            }
            if o.dry_run {
                checks.push(ok(
                    "probe",
                    ledger_read_cmd(repo, &inv, who, &r.ledger).line_from(repo),
                ));
                // The play's line, built from the argv a real run starts, in the
                // directory it starts in.
                checks.extend(token_probes.drain(..).map(|l| ok("probe", l)));
                checks.push(ok(
                    &format!("{}/{g}/deploy", p.name),
                    format!(
                        "DRY: deploying {}: {} > {log}",
                        render_ref(w),
                        ansible_cmd(repo, "preflight", &args).line_from(repo)
                    ),
                ));
            } else {
                checks.push(ok(
                    &format!("{}/{g}/deploy", p.name),
                    format!("deploying {}", render_ref(w)),
                ));
                let mut cmd = ansible_cmd(repo, "preflight", &args);
                // The hosts pull with the registry read token minted for this play.
                crate::registry_token::apply(repo, &mut cmd);
                if let Some(roles) = crate::source::roles_path(repo, &r.play) {
                    cmd.env("ANSIBLE_ROLES_PATH", roles);
                }
                if !trunk.is_empty() {
                    cmd.env(crate::fresh::TRUNK_ENV, &trunk);
                }
                // The ladder was judged above, lower-rung convergence included:
                // ansible-preflight.sh does not judge the play again, and a skip
                // goes into the ledger row the play writes (ladder_skip).
                if ladder_judged {
                    cmd.env(crate::ladder::CHECKED_ENV, "1");
                }
                if let Some(skip) = &ladder_skip {
                    cmd.env(crate::ladder::SKIP_ENV, skip);
                }
                let out = cmd.output().map_err(|e| {
                    goat_errors::coded(
                        "GB-320",
                        format!("could not start ansible-preflight.sh: {e}"),
                    )
                })?;
                let text = format!(
                    "{}{}",
                    String::from_utf8_lossy(&out.stdout),
                    String::from_utf8_lossy(&out.stderr)
                );
                let _ = std::fs::write(&log, &text);
                let recap: Vec<&str> = text
                    .lines()
                    .skip_while(|l| !l.contains("PLAY RECAP"))
                    .skip(1)
                    .take(8)
                    .filter(|l| l.contains("ok="))
                    .collect();
                if recap.is_empty() && text.contains("skipping: no hosts matched") {
                    checks.push(ok(&format!("{}/{g}/hosts", p.name), "no host of this group in the loaded inventories (declared, not built?) — nothing deployed, skipping".into()));
                    skipped_verify(
                        g,
                        "not checked: no host of this group is in the inventories",
                    );
                    continue;
                }
                // A nonzero exit is a failed deploy even when a clean recap printed (#1545).
                let bad = !out.status.success()
                    || recap.is_empty()
                    || recap
                        .iter()
                        .any(|l| recap_count(l, "unreachable") > 0 || recap_count(l, "failed") > 0);
                if bad {
                    // fatal: lines from the play, and the wrapper's own refusal (a stale
                    // checkout is refused by ansible-preflight before any play runs).
                    let fatal: Vec<String> = text
                        .lines()
                        .filter(|l| l.contains("fatal:") || l.contains("REFUSE"))
                        .take(3)
                        .map(|l| l.chars().take(200).collect())
                        .collect();
                    checks.push(not_done(
                        &format!("{}/{g}/deploy", p.name),
                        format!("deploy FAILED — log {log}; {}", fatal.join(" | ")),
                    ));
                    // F5: the play's output, kept in its log, matched against the
                    // error catalog under the deploy step's key.
                    checks.extend(crate::explain_phase::interpreted(
                        "deploy",
                        "deploy",
                        Some(&log),
                    ));
                    rc_not_converged = true;
                    skipped_verify(g, "not checked: the deploy failed");
                    continue;
                }
                for l in recap {
                    checks.push(ok(&format!("{}/{g}/recap", p.name), l.trim().to_string()));
                }
            }
            // The play after the component's own (the site's Traefik play), on
            // the same group and hosts, once that play has landed.
            let then_name = if p.then_acme.contains(g) {
                Some(THEN_ACME)
            } else if p.then_lan.contains(g) {
                Some(THEN_LAN)
            } else {
                None
            };
            if let Some(then_name) = then_name {
                let then_play = repo.join("ops/ansible").join(then_name);
                let mut args = deploy_args(repo, &inv, &then_play, "-e target=", g, None, &[]);
                if let Some(n) = o.node {
                    args.extend(["-l".to_string(), n.to_string()]);
                }
                let then_log = format!("{logdir}/goat-deploy-{}-{g}-{ts}-then.log", p.component);
                if o.dry_run {
                    checks.extend(token_probes.drain(..).map(|l| ok("probe", l)));
                    checks.push(ok(
                        &format!("{}/{g}/then", p.name),
                        format!(
                            "DRY: then {then_name}: {} > {then_log}",
                            ansible_cmd(repo, "preflight", &args).line_from(repo)
                        ),
                    ));
                } else {
                    checks.push(ok(
                        &format!("{}/{g}/then", p.name),
                        format!("then {then_name}, for {}'s router", p.component),
                    ));
                    let mut cmd = ansible_cmd(repo, "preflight", &args);
                    crate::registry_token::apply(repo, &mut cmd);
                    if !trunk.is_empty() {
                        cmd.env(crate::fresh::TRUNK_ENV, &trunk);
                    }
                    if ladder_judged {
                        cmd.env(crate::ladder::CHECKED_ENV, "1");
                    }
                    let out = cmd.output().map_err(|e| {
                        goat_errors::coded(
                            "GB-320",
                            format!("could not start ansible-preflight.sh: {e}"),
                        )
                    })?;
                    let text = format!(
                        "{}{}",
                        String::from_utf8_lossy(&out.stdout),
                        String::from_utf8_lossy(&out.stderr)
                    );
                    let _ = std::fs::write(&then_log, &text);
                    let recap: Vec<&str> = text
                        .lines()
                        .skip_while(|l| !l.contains("PLAY RECAP"))
                        .skip(1)
                        .take(8)
                        .filter(|l| l.contains("ok="))
                        .collect();
                    let bad = !out.status.success()
                        || recap.is_empty()
                        || recap.iter().any(|l| {
                            recap_count(l, "unreachable") > 0 || recap_count(l, "failed") > 0
                        });
                    if bad {
                        let fatal: Vec<String> = text
                            .lines()
                            .filter(|l| l.contains("fatal:") || l.contains("REFUSE"))
                            .take(3)
                            .map(|l| l.chars().take(200).collect())
                            .collect();
                        checks.push(not_done(
                            &format!("{}/{g}/then", p.name),
                            format!("{then_name} FAILED — log {then_log}; {}", fatal.join(" | ")),
                        ));
                        // The component's ledger is still read below; the group is not converged.
                        rc_not_converged = true;
                    } else {
                        for l in recap {
                            checks.push(ok(
                                &format!("{}/{g}/then-recap", p.name),
                                l.trim().to_string(),
                            ));
                        }
                    }
                }
            }
        }
        verify_phase(g);
        // Served payloads (goat-get, goat-docs): what the surface serves is versioned by
        // role vars, not by its image; the same module as the script judges them.
        let served_note = match served_declared(repo, &r.ledger, g) {
            Ok(w) if w.is_empty() => String::new(),
            Ok(w) => format!(" and served payloads {w}"),
            Err(e) => format!(" and served payloads UNRESOLVED ({e})"),
        };
        if o.dry_run {
            checks.push(ok(&format!("{}/{g}/verify", p.name), format!("DRY: would read /var/lib/goat/{}/deploy-history.jsonl on {who} and require ref digest {digest}{served_note}", r.ledger)));
            if let Some(c) = &release {
                checks.push(ok(
                    "probe",
                    crate::release_deploy::file_read_cmd(repo, &inv, who, &c.name).line_from(repo),
                ));
                checks.push(ok(&format!("{}/{g}/file", p.name), format!("DRY: would read the file {} runs on each host of {g} and require the pin's", c.name)));
            }
            continue;
        }
        // The inventory says which hosts MUST answer: a failed read, or a host that
        // never returns a row, is not convergence (#1545).
        let (expected, skip) = match expected_hosts(repo, &p.transport, g, &r.write_role) {
            Ok(x) => x,
            Err(e) => {
                checks.push(not_done(
                    &format!("{}/{g}/inventory", p.name),
                    format!("inventory read FAILED — {e}"),
                ));
                rc_not_converged = true;
                continue;
            }
        };
        // The one host a one-host component runs on, before --node narrows the list.
        let placed_on = expected.first().cloned();
        let expected = match o.node {
            Some(n) if !expected.iter().chain(&skip).any(|h| h == n) => {
                checks.push(not_done(
                    &format!("{}/{n}", p.name),
                    format!("NOT converged — {n} is not a host of {g} in the loaded inventories"),
                ));
                rc_not_converged = true;
                continue;
            }
            Some(n) => expected.into_iter().filter(|h| h == n).collect(),
            None => expected,
        };
        if !skip.is_empty() {
            checks.push(ok(
                &format!("{}/{g}/single-homed", p.name),
                format!(
                    "{} — not expected on: {}",
                    placement_text(&r.write_role, placed_on.as_deref()),
                    skip.join(" ")
                ),
            ));
        }
        if expected.is_empty() {
            checks.push(ok(&format!("{}/{g}/hosts", p.name), format!("no host of this group is expected to carry {} in the loaded inventories — nothing to verify", r.ledger)));
            continue;
        }
        let group_failed_before = rc_not_converged;
        rc_not_converged = false;
        let (rows, ledger_status) = read_tails_status(repo, &inv, who, &r.ledger)?;
        // A release component's file, as each host has it installed.
        let installed = match &release {
            Some(c) => {
                let out = crate::release_deploy::file_read_cmd(repo, &inv, who, &c.name)
                    .output()
                    .map_err(|e| {
                        goat_errors::coded("GB-320", format!("could not start ansible: {e}"))
                    })?;
                String::from_utf8_lossy(&out.stdout).to_string()
            }
            None => String::new(),
        };
        let mut answered = std::collections::HashSet::new();
        // Hosts with no row for a component their primary carries by replication,
        // judged once every host has answered (GB-373).
        let mut standbys: Vec<String> = Vec::new();
        for line in rows.lines().filter(|l| !l.trim().is_empty()) {
            let host = line.split_whitespace().next().unwrap_or("").to_string();
            if skip.contains(&host) {
                checks.push(ok(
                    &format!("{}/{host}", p.name),
                    if r.write_role.starts_with(ONE_HOST) {
                        format!(
                            "skipped — runs {}",
                            placement_text(&r.write_role, placed_on.as_deref())
                        )
                    } else {
                        format!(
                            "skipped — single-homed on router_role={} (ADR 1084 §D3)",
                            r.write_role
                        )
                    },
                ));
                continue;
            }
            answered.insert(host.clone());
            if line.contains("| UNREACHABLE!") || line.contains("| FAILED!") {
                // Never "not converged": a host that cannot be read is unknown (C7). A read
                // that FAILED (become refused, no python) read no ledger either.
                let why = if line.contains("| FAILED!") {
                    "the ledger read FAILED on the host"
                } else {
                    "host unreachable"
                };
                checks.push(not_done(
                    &format!("{}/{host}", p.name),
                    format!("unknown — {why}; its ledger was not read"),
                ));
                let reason = if line.contains("| FAILED!") {
                    "unreadable"
                } else {
                    "unreachable"
                };
                graded.push(crate::Machine::new(
                    &p.name,
                    &host,
                    &p.component,
                    "unknown",
                    reason,
                    &format!("{}/{host}", p.name),
                ));
                rc_not_converged = true;
                continue;
            }
            let tail: String = line
                .split_once(">>")
                .map(|x| x.1)
                .unwrap_or(line)
                .trim()
                .chars()
                .take(140)
                .collect();
            let names_digest = line.contains(&digest);
            let finished =
                line.contains("\"action\": \"deploy\"") || line.contains("\"action\":\"deploy\"");
            if names_digest && finished {
                // Say whether this run wrote the row or found it: a no-change converge is a
                // true verdict (C7), but the reader must see that nothing moved.
                let how = row_provenance(&before, &host, line, o.verify_only);
                let file = release.as_ref().map(|_| match releases.get(g) {
                    Some(Ok(f)) => crate::release_deploy::judge(
                        &f.shas(),
                        installed
                            .lines()
                            .find(|l| l.split_whitespace().next() == Some(host.as_str())),
                    ),
                    Some(Err(why)) => crate::release_deploy::File::Unread(why.clone()),
                    None => crate::release_deploy::File::Unread(
                        "the release was not verified here".into(),
                    ),
                });
                match file {
                    Some(crate::release_deploy::File::Off(why)) => {
                        checks.push(not_done(
                            &format!("{}/{host}", p.name),
                            format!("NOT converged — ledger on {digest}, but {why}"),
                        ));
                        graded.push(crate::Machine::new(
                            &p.name,
                            &host,
                            &p.component,
                            "pending",
                            "other-ref",
                            &format!("{}/{host}", p.name),
                        ));
                        rc_not_converged = true;
                        continue;
                    }
                    Some(crate::release_deploy::File::Unread(why)) => {
                        checks.push(not_done(&format!("{}/{host}", p.name), format!("unknown — ledger on {digest}, but its file was not compared: {why}")));
                        graded.push(crate::Machine::new(
                            &p.name,
                            &host,
                            &p.component,
                            "unknown",
                            "unreadable",
                            &format!("{}/{host}", p.name),
                        ));
                        rc_not_converged = true;
                        continue;
                    }
                    Some(crate::release_deploy::File::Pinned(note)) => {
                        checks.push(ok(&format!("{}/{host}/file", p.name), note))
                    }
                    None => {}
                }
                match served_check(repo, &r.ledger, g, line) {
                    (true, note) => {
                        checks.push(ok(
                            &format!("{}/{host}", p.name),
                            format!("converged on {digest} — {how}"),
                        ));
                        graded.push(crate::Machine::new(
                            &p.name,
                            &host,
                            &p.component,
                            "converged",
                            "declared",
                            &format!("{}/{host}", p.name),
                        ));
                        if !note.is_empty() {
                            checks.push(ok(&format!("{}/{host}/served", p.name), note));
                        }
                    }
                    (false, note) => {
                        checks.push(not_done(
                            &format!("{}/{host}", p.name),
                            format!("NOT converged — image on {digest}, but {note}"),
                        ));
                        graded.push(crate::Machine::new(
                            &p.name,
                            &host,
                            &p.component,
                            "pending",
                            "served-off",
                            &format!("{}/{host}", p.name),
                        ));
                        rc_not_converged = true;
                    }
                }
            } else if names_digest {
                checks.push(not_done(
                    &format!("{}/{host}", p.name),
                    not_deploy_reason(line, &digest, &tail),
                ));
                graded.push(crate::Machine::new(
                    &p.name,
                    &host,
                    &p.component,
                    "pending",
                    "unfinished",
                    &format!("{}/{host}", p.name),
                ));
                rc_not_converged = true;
            } else if r.replicated_standby && line.contains("NO_LEDGER") {
                standbys.push(host.clone());
            } else {
                checks.push(not_done(
                    &format!("{}/{host}", p.name),
                    format!("NOT converged — ledger tail: {tail}"),
                ));
                // A row that names any image digest is another ref; none at all is no record.
                let reason = if line.contains("@sha256:") {
                    "other-ref"
                } else {
                    "no-record"
                };
                graded.push(crate::Machine::new(
                    &p.name,
                    &host,
                    &p.component,
                    "pending",
                    reason,
                    &format!("{}/{host}", p.name),
                ));
                rc_not_converged = true;
            }
        }
        // GB-373: such a host counts as converged only when, read live, its
        // postgres-a is in recovery and streaming from a host of this group whose
        // own row names the pin. A promoted standby needs a row of its own.
        if !standbys.is_empty() {
            // With --node, the primary's row was not read above: read the group's.
            let group_rows = match o.node {
                Some(_) => read_tails(repo, &inv, g, &r.ledger)?,
                None => rows.clone(),
            };
            let mut args = inv.clone();
            args.push(g.to_string());
            args.extend([
                "-m".into(),
                "shell".into(),
                "-a".into(),
                crate::standby::PROBE.into(),
                "-o".into(),
            ]);
            let probe = ansible_cmd(repo, "ansible", &args).output().map_err(|e| {
                goat_errors::coded("GB-320", format!("could not start ansible: {e}"))
            })?;
            let probe = String::from_utf8_lossy(&probe.stdout);
            for v in crate::standby::judge(&r.ledger, g, &digest, &standbys, &group_rows, &probe) {
                let (state, reason) = if v.converged {
                    checks.push(ok(&format!("{}/{}", p.name, v.host), v.words));
                    ("converged", "declared")
                } else {
                    checks.push(not_done(&format!("{}/{}", p.name, v.host), v.words));
                    rc_not_converged = true;
                    ("pending", "no-record")
                };
                graded.push(crate::Machine::new(
                    &p.name,
                    &v.host,
                    &p.component,
                    state,
                    reason,
                    &format!("{}/{}", p.name, v.host),
                ));
            }
        }
        if let Some(code) = ledger_status {
            checks.push(not_done(
                &format!("{}/{g}/ledger", p.name),
                format!("ledger read FAILED (exit {code})"),
            ));
            rc_not_converged = true;
        }
        // Every expected host must answer; silence is not proof.
        for h in expected.iter().filter(|h| !answered.contains(*h)) {
            checks.push(not_done(
                &format!("{}/{h}", p.name),
                "NOT converged — no ledger row came back from this host".into(),
            ));
            graded.push(crate::Machine::new(
                &p.name,
                h,
                &p.component,
                "unknown",
                "no-answer",
                &format!("{}/{h}", p.name),
            ));
            rc_not_converged = true;
        }
        if !rc_not_converged {
            verified += 1;
        }
        rc_not_converged |= group_failed_before;
    }
    if !o.dry_run && !rc_not_converged && verified == 0 {
        checks.push(not_done(
            &format!("{}/{}/verified", p.name, p.component),
            format!(
                "nothing was verified — no group had a host expected to carry {}",
                r.ledger
            ),
        ));
        rc_not_converged = true;
    }
    // A dry run reads no ledger, so it must not say every ledger agrees
    // (docs/design/goatbuilder-output.md, rule 2).
    if o.dry_run && !would_refuse.is_empty() {
        let line = format!(
            "{} on {}: DRY: a real run would refuse before any host ({}); nothing was read",
            p.component,
            p.goatnet,
            would_refuse.join(" ")
        );
        checks.push(not_done(&format!("{}/{}", p.name, p.component), line));
        return Ok((Report::new("deploy", checks, EXIT_REFUSED), graded));
    }
    let verdict = if o.dry_run {
        format!(
            "{} on {}: DRY: nothing was read; a real run reads every host's ledger",
            p.component, p.goatnet
        )
    } else if rc_not_converged {
        format!(
            "{} on {}: NOT converged everywhere (see above)",
            p.component, p.goatnet
        )
    } else {
        format!(
            "{} on {}: every host's ledger names the declared ref",
            p.component, p.goatnet
        )
    };
    if rc_not_converged {
        checks.push(not_done(&format!("{}/{}", p.name, p.component), verdict));
    } else {
        checks.push(ok(&format!("{}/{}", p.name, p.component), verdict));
    }
    Ok((Report::new("deploy", checks, EXIT_NOT_CONVERGED), graded))
}

/// A ref is digest-pinned when its last `@` part is `sha256:` followed by
/// exactly 64 lowercase hex characters (an OCI digest), and it holds no `#`: a
/// value [`pin_value`] could not read as a YAML string keeps its comment, and a
/// digest in a comment pins nothing. The script avenue applies the same test.
pub(crate) fn digest_pinned(r: &str) -> bool {
    !r.contains('#')
        && r.rsplit_once('@')
            .and_then(|(_, d)| d.strip_prefix("sha256:"))
            .is_some_and(|h| {
                h.len() == 64
                    && h.bytes()
                        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            })
}

/// GB-383, in the words the script prints.
fn intent_line(goatnet: &str, why: &[String]) -> String {
    format!("GB-383 REFUSE — the signed intent of goatnet {goatnet} does not verify; nothing is deployed that its CA did not sign: {}", why.join("; "))
}

/// GB-382, in the words the script prints.
fn no_digest_line(var: &str, group: &str, want: &str) -> String {
    format!("GB-382 REFUSE — {var} in group_vars/{group}/pins.yml is {want}, with no @sha256: digest; deploy installs only a digest-pinned ref (contract C1)")
}

/// The payloads a serving surface (goat-get, goat-docs) should serve to one member group,
/// as main declares them: `ops/scripts/served-payloads.py declared`, the module the script
/// calls too. Empty when the component serves nothing but its image.
pub(crate) fn served_declared(
    repo: &Path,
    ledger: &str,
    group: &str,
) -> std::result::Result<String, String> {
    let out = Cmd::new(crate::endstate::python())
        .arg(repo.join("ops/scripts/served-payloads.py"))
        .args(["declared", "--repo"])
        .arg(repo)
        .args(["--ledger", ledger, "--group", group])
        .output()
        .map_err(|e| format!("cannot run python3: {e}"))?;
    let text = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
        return Err(if text.is_empty() { err } else { text });
    }
    Ok(if text == "{}" { String::new() } else { text })
}

/// One host's newest row against the declared served payloads: (as declared, the line to print).
/// `served-payloads.py check` decides, so the verdict and its words are the script's.
pub(crate) fn served_check(repo: &Path, ledger: &str, group: &str, line: &str) -> (bool, String) {
    use std::io::Write;
    let child = Cmd::new(crate::endstate::python())
        .arg(repo.join("ops/scripts/served-payloads.py"))
        .args(["check", "--repo"])
        .arg(repo)
        .args(["--ledger", ledger, "--group", group])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn();
    let Ok(mut child) = child else {
        return (false, "served payloads: cannot run python3".into());
    };
    if let Some(mut stdin) = child.stdin.take() {
        let _ = stdin.write_all(line.as_bytes());
    }
    match child.wait_with_output() {
        Ok(o) => {
            let mut text = String::from_utf8_lossy(&o.stdout).trim().to_string();
            if text.is_empty() {
                text = String::from_utf8_lossy(&o.stderr).trim().to_string();
            }
            (o.status.success(), text)
        }
        Err(e) => (false, format!("served payloads: {e}")),
    }
}

/// The count a PLAY RECAP line gives for `field` (`failed`, `unreachable`, …); 0 when the
/// field is absent or unparseable.
fn recap_count(line: &str, field: &str) -> u32 {
    line.split_whitespace()
        .find_map(|w| w.strip_prefix(field)?.strip_prefix('=')?.parse().ok())
        .unwrap_or(0)
}

/// The ad-hoc `ansible` words that read the newest ledger row of every host of a group.
pub(crate) fn ledger_read_args(inv: &[String], group: &str, ledger: &str) -> Vec<String> {
    let mut args = inv.to_vec();
    args.push(group.to_string());
    args.extend([
        "-m".into(),
        "shell".into(),
        "-a".into(),
        format!(
            "tail -n 1 /var/lib/goat/{ledger}/deploy-history.jsonl 2>/dev/null || echo NO_LEDGER"
        ),
        "-o".into(),
    ]);
    args
}

/// The ledger read a deploy starts on `group`: what a dry run prints, and what runs.
fn ledger_read_cmd(repo: &Path, inv: &[String], group: &str, ledger: &str) -> Cmd {
    ansible_cmd(repo, "ansible", &ledger_read_args(inv, group, ledger))
}

/// The newest ledger row per host of a group, one `host | … | (stdout) <row>` line each
/// (ansible `-o`); `NO_LEDGER` where the file is absent.
fn read_tails(repo: &Path, inv: &[String], group: &str, ledger: &str) -> Result<String> {
    let out = ledger_read_cmd(repo, inv, group, ledger)
        .output()
        .map_err(|e| goat_errors::coded("GB-320", format!("could not start ansible: {e}")))?;
    Ok(String::from_utf8_lossy(&out.stdout).to_string())
}

/// [`read_tails`], plus the ledger read's failure: `Some(exit code)` when ansible did
/// not exit 0 (an unreachable or failed host), `None` when it did.
pub(crate) fn read_tails_status(
    repo: &Path,
    inv: &[String],
    group: &str,
    ledger: &str,
) -> Result<(String, Option<String>)> {
    let out = ledger_read_cmd(repo, inv, group, ledger)
        .output()
        .map_err(|e| goat_errors::coded("GB-320", format!("could not start ansible: {e}")))?;
    let failed = (!out.status.success()).then(|| {
        out.status
            .code()
            .map_or("by signal".into(), |c| c.to_string())
    });
    Ok((String::from_utf8_lossy(&out.stdout).to_string(), failed))
}

/// Whether a converged row was written by this run or found already there, decided by
/// comparing the host's row before the play with the row after — never by the row's own
/// `ts`, which is the play's fact-gathering time and can be the fact cache's.
fn row_provenance(before: &str, host: &str, line: &str, verify_only: bool) -> String {
    let mut row_ts = ledger_row_ts(line).unwrap_or_else(|| "no ts".into());
    if let Some(p) = ledger_row_field(line, "promoted_at") {
        row_ts = format!("{row_ts}, finished {p}");
    }
    if verify_only {
        return format!("ledger row ts {row_ts}");
    }
    let prior = before
        .lines()
        .find(|l| l.split_whitespace().next() == Some(host));
    if prior == Some(line) {
        format!("already at the declared ref (row ts {row_ts}); this run wrote no new ledger row")
    } else {
        format!("ledger row written by this run (row ts {row_ts})")
    }
}

#[cfg(test)]
mod expected_hosts_tests {
    use super::*;

    #[test]
    fn a_group_and_its_children_must_all_answer() {
        let inv = serde_json::json!({"g": {"hosts": ["a"], "children": ["c"]}, "c": {"hosts": ["b", "a"]}});
        let (mut want, skip) = split_expected(&inv, "g", "");
        want.sort();
        assert_eq!(
            (want, skip),
            (vec!["a".to_string(), "b".to_string()], vec![])
        );
    }

    #[test]
    fn a_single_homed_component_expects_only_its_writer_and_unset_roles_read_as_a() {
        let inv = serde_json::json!({"g": {"hosts": ["a", "b", "c"]}, "_meta": {"hostvars": {"b": {"router_role": "B"}, "c": {"router_role": "a"}}}});
        assert_eq!(
            split_expected(&inv, "g", "A"),
            (
                vec!["a".to_string(), "c".to_string()],
                vec!["b".to_string()]
            )
        );
    }

    #[test]
    fn a_one_host_component_names_its_placement_and_reads_the_host_from_group_vars() {
        assert_eq!(placement("map_host", ""), "host:map_host");
        assert_eq!(placement("", "A"), "A");
        assert_eq!(
            placement_text("host:map_host", Some("b")),
            "on one host, map_host=b"
        );
        assert_eq!(placement_text("A", None), "single-homed on router_role=A");
        let d = crate::testdir::path("goatbuilder-one-host-");
        let g = d.join("ops/ansible/group_vars");
        std::fs::create_dir_all(g.join("zagros_hosts")).unwrap();
        std::fs::create_dir_all(g.join("zagros_b_hosts")).unwrap();
        std::fs::write(g.join("zagros_hosts/a.yml"), "map_host: early\n").unwrap();
        std::fs::write(g.join("zagros_hosts/map.yml"), "map_host: \"mgmt-a\"\n").unwrap();
        std::fs::write(
            g.join("zagros_b_hosts/map.yml"),
            "map_host: \"{{ groups[x][0] }}\"\n",
        )
        .unwrap();
        assert_eq!(
            one_host(&d, "zagros_hosts", "map_host"),
            Ok("mgmt-a".to_string())
        );
        assert!(one_host(&d, "zagros_b_hosts", "map_host")
            .unwrap_err()
            .contains("is templated"));
        assert!(one_host(&d, "zagros_hosts", "other_host")
            .unwrap_err()
            .contains("is not set for zagros_hosts"));
        std::fs::write(g.join("all.yml"), "other_host: mgmt-z\n").unwrap();
        assert_eq!(
            one_host(&d, "zagros_hosts", "other_host"),
            Ok("mgmt-z".to_string())
        );
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn a_one_host_component_expects_only_the_host_its_var_names() {
        let inv = serde_json::json!({"g": {"hosts": ["a", "b"], "children": ["c"]}, "c": {"hosts": ["d"]}});
        assert_eq!(
            split_one_host(&inv, "g", "map_host", "d"),
            Ok((
                vec!["d".to_string()],
                vec!["a".to_string(), "b".to_string()]
            ))
        );
        assert!(split_one_host(&inv, "g", "map_host", "z")
            .unwrap_err()
            .contains("map_host for g names z, which is not a host of g"));
    }

    #[test]
    fn an_absent_group_expects_nobody() {
        assert_eq!(
            split_expected(&serde_json::json!({}), "g", ""),
            (vec![], vec![])
        );
    }

    #[test]
    fn a_child_cycle_terminates() {
        let inv =
            serde_json::json!({"g": {"children": ["c"]}, "c": {"hosts": ["a"], "children": ["g"]}});
        assert_eq!(split_expected(&inv, "g", "").0, vec!["a".to_string()]);
    }
}

#[cfg(test)]
mod provenance_tests {
    use super::*;

    const OLD: &str = "thor | CHANGED | rc=0 | (stdout) {\"ts\": \"2026-09-15T18:21:22Z\", \"component\": \"netvis\", \"ref\": \"x@sha256:aa\", \"action\": \"deploy\"}";
    const NEW: &str = "thor | CHANGED | rc=0 | (stdout) {\"ts\": \"2026-10-28T07:36:28Z\", \"component\": \"netvis\", \"ref\": \"x@sha256:bb\", \"action\": \"deploy\"}";

    #[test]
    fn any_nonzero_failed_or_unreachable_count_is_read() {
        let l = "thor : ok=40   changed=2    unreachable=0    failed=3    skipped=1    rescued=0    ignored=0";
        assert_eq!(recap_count(l, "failed"), 3);
        assert_eq!(recap_count(l, "unreachable"), 0);
        assert_eq!(recap_count("thor : ok=1 failed=12", "failed"), 12);
        assert_eq!(recap_count("thor : ok=1", "failed"), 0);
    }

    #[test]
    fn a_row_identical_to_the_one_found_before_the_play_means_nothing_changed() {
        let how = row_provenance(OLD, "thor", OLD, false);
        assert!(
            how.starts_with("already at the declared ref (row ts 2026-09-15T18:21:22Z)"),
            "{how}"
        );
    }

    #[test]
    fn a_row_different_from_the_one_before_the_play_was_written_by_this_run() {
        let how = row_provenance(OLD, "thor", NEW, false);
        assert_eq!(
            how,
            "ledger row written by this run (row ts 2026-10-28T07:36:28Z)"
        );
    }

    #[test]
    fn verify_only_reports_the_ts_and_claims_nothing_about_this_run() {
        let how = row_provenance("", "thor", NEW, true);
        assert_eq!(how, "ledger row ts 2026-10-28T07:36:28Z");
    }

    #[test]
    fn a_stale_cached_ts_does_not_decide_the_verdict() {
        // The new row carries an OLDER ts than the run (the fact cache's clock); it is
        // still "written by this run" because the row itself differs from the one found.
        let stale = "thor | CHANGED | rc=0 | (stdout) {\"ts\": \"2026-09-01T00:00:00Z\", \"ref\": \"x@sha256:cc\", \"action\": \"deploy\"}";
        let how = row_provenance(OLD, "thor", stale, false);
        assert!(how.starts_with("ledger row written by this run"), "{how}");
    }

    #[test]
    fn a_promoted_row_says_when_it_finished() {
        let row = "thor | CHANGED | rc=0 | (stdout) {\"ts\": \"2026-10-29T17:24:46Z\", \"ref\": \"x@sha256:dd\", \"action\": \"deploy\", \"promoted_at\": \"2026-10-29T17:32:10Z\"}";
        assert_eq!(
            row_provenance("", "thor", row, true),
            "ledger row ts 2026-10-29T17:24:46Z, finished 2026-10-29T17:32:10Z"
        );
    }

    #[test]
    fn a_rollback_row_is_not_called_an_unfinished_play() {
        let d = "sha256:0123456789abaaaa";
        let row = format!("thor | CHANGED | rc=0 | (stdout) {{\"ts\": \"2026-10-29T17:14:19Z\", \"action\": \"rollback\", \"ref\": \"ghcr.io/x/demo:v0.2.0@sha256:3a4954cd0000000000\", \"prior_ref\": \"ghcr.io/x/demo:v0.2.1@{d}\"}}");
        assert_eq!(
            not_deploy_reason(&row, d, "t"),
            "NOT converged — rolled back from ghcr.io/x/demo:v0.2.1@sha256:0123456789ab to ghcr.io/x/demo:v0.2.0@sha256:3a4954cd0000 at 2026-10-29T17:14:19Z; the host is not at the declared ref"
        );
        let pending = format!(
            "thor | CHANGED | rc=0 | (stdout) {{\"action\": \"pending\", \"ref\": \"h@{d}\"}}"
        );
        assert!(
            not_deploy_reason(&pending, d, "t").contains("the play did not finish on this host")
        );
        let back = format!("thor | CHANGED | rc=0 | (stdout) {{\"ts\": \"T\", \"action\": \"rollback\", \"ref\": \"h@{d}\", \"prior_ref\": \"h@sha256:99\"}}");
        assert!(not_deploy_reason(&back, d, "t")
            .starts_with("NOT converged — rolled back TO the declared ref at T"));
    }

    #[test]
    fn a_row_without_ts_still_gets_a_verdict() {
        let bare =
            "thor | CHANGED | rc=0 | (stdout) {\"ref\": \"x@sha256:dd\", \"action\": \"deploy\"}";
        assert_eq!(
            row_provenance(OLD, "thor", bare, false),
            "ledger row written by this run (row ts no ts)"
        );
    }
}

/// The `ts` a ledger row carries (ISO, as the rollback-ledger role writes it), read
/// from the raw line so a row with extra fields or spacing still yields it.
pub(crate) fn ledger_row_ts(line: &str) -> Option<String> {
    ledger_row_field(line, "ts")
}

/// A string field of a ledger row, read from the raw line. `promoted_at` is the
/// host's clock when the promote handler marked the row a deploy: the end of the
/// play, where `ts` is its start.
pub(crate) fn ledger_row_field(line: &str, key: &str) -> Option<String> {
    let pat = format!("\"{key}\":");
    let i = line.find(&pat)?;
    let rest = &line[i + pat.len()..];
    let start = rest.find('"')? + 1;
    let end = rest[start..].find('"')? + start;
    Some(rest[start..end].to_string())
}

/// `image@sha256:<12>` — enough of a ref to tell two apart in one line.
fn short_ref(r: &str) -> String {
    match r.split_once("@sha256:") {
        Some((name, d)) => format!("{name}@sha256:{}", &d[..d.len().min(12)]),
        None => r.to_string(),
    }
}

/// Why a host whose newest row names the declared digest is still not converged.
/// A rollback row names the declared digest as its `prior_ref`: the host was moved
/// AWAY from it, which is the opposite of an unfinished play. deploy-component.sh
/// prints the same words.
pub(crate) fn not_deploy_reason(line: &str, digest: &str, tail: &str) -> String {
    let row = line
        .find('{')
        .zip(line.rfind('}'))
        .and_then(|(i, j)| serde_json::from_str::<serde_json::Value>(&line[i..=j]).ok());
    let field = |k: &str| {
        row.as_ref()
            .and_then(|r| r.get(k))
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string()
    };
    if field("action") == "rollback" {
        let (to, from, ts) = (field("ref"), field("prior_ref"), field("ts"));
        if to.contains(digest) {
            return format!("NOT converged — rolled back TO the declared ref at {ts} (from {}); a rollback row is not a deploy: deploy it to record convergence", short_ref(&from));
        }
        return format!("NOT converged — rolled back from {} to {} at {ts}; the host is not at the declared ref", short_ref(&from), short_ref(&to));
    }
    format!("NOT converged — ledger names the ref but the row is not action=deploy (the play did not finish on this host): {tail}")
}

/// The same UTC stamp for callers outside this module (release's worktree and branch names).
pub fn stamp_pub() -> String {
    stamp()
}

fn stamp() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    // UTC yyyymmddThhmmssZ without a date crate.
    let days = secs / 86_400;
    let (y, m, d) = civil_from_days(days as i64);
    let rem = secs % 86_400;
    format!(
        "{y:04}{m:02}{d:02}T{:02}{:02}{:02}Z",
        rem / 3600,
        (rem % 3600) / 60,
        rem % 60
    )
}

fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn repo() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    /// The target reaches ansible-playbook as two argv words, the flag and its
    /// value, in both modes: `-e <var>=<group>` and `-l <group>`. As one word
    /// (`"-e target=<group>"`) it parsed only because argparse took the rest of
    /// the word as the value and ansible stripped its leading space.
    #[test]
    fn a_ref_is_digest_pinned_only_with_a_sha256_digest_after_its_last_at() {
        let d = "3c".repeat(32);
        assert!(digest_pinned(&format!(
            "ghcr.io/example-org/portal:v1@sha256:{d}"
        )));
        assert!(digest_pinned(&format!(
            "{{{{ ghcr_org }}}}/portal@sha256:{d}"
        )));
        assert!(!digest_pinned("ghcr.io/example-org/portal:v1"));
        assert!(!digest_pinned("ghcr.io/example-org/portal:v1@sha256:"));
        assert!(!digest_pinned(&format!(
            "ghcr.io/example-org/portal@sha256:{d}@v1"
        )));
        assert!(!digest_pinned(&format!(
            "ghcr.io/example-org/portal@sha512:{d}"
        )));
    }

    /// Exactly 64 lowercase hex characters: one short, one long, or a non-hex
    /// character is not a digest.
    #[test]
    fn a_digest_is_exactly_64_lowercase_hex_characters() {
        let d = "3c".repeat(32);
        assert!(!digest_pinned("ghcr.io/example-org/portal:v1@sha256:3c3c"));
        assert!(!digest_pinned(&format!(
            "ghcr.io/example-org/portal:v1@sha256:{}",
            &d[1..]
        )));
        assert!(!digest_pinned(&format!(
            "ghcr.io/example-org/portal:v1@sha256:{d}0"
        )));
        assert!(!digest_pinned(&format!(
            "ghcr.io/example-org/portal:v1@sha256:{}g",
            &d[1..]
        )));
        assert!(!digest_pinned(&format!(
            "ghcr.io/example-org/portal:v1@sha256:{}",
            d.to_uppercase()
        )));
    }

    /// The value is what YAML reads, so a digest in a trailing comment pins nothing.
    #[test]
    fn a_pin_value_is_read_as_yaml_and_a_comment_is_not_part_of_it() {
        let d = "3c".repeat(32);
        assert_eq!(
            pin_value(&format!(
                " ghcr.io/example-org/portal:v1  # was @sha256:{d}"
            )),
            "ghcr.io/example-org/portal:v1"
        );
        assert!(!digest_pinned(&pin_value(&format!(
            " ghcr.io/example-org/portal:v1  # was @sha256:{d}"
        ))));
        assert_eq!(
            pin_value(&format!(
                " \"ghcr.io/example-org/portal:v1@sha256:{d}\"  # pinned"
            )),
            format!("ghcr.io/example-org/portal:v1@sha256:{d}")
        );
        assert_eq!(
            pin_value(&format!(" 'ghcr.io/example-org/portal:v1@sha256:{d}'")),
            format!("ghcr.io/example-org/portal:v1@sha256:{d}")
        );
        assert_eq!(pin_value(" "), "");
    }

    #[test]
    fn the_target_is_two_argv_words() {
        let inv = vec!["-i".to_string(), "inventory/mgmt-hosts.ini".to_string()];
        let play = Path::new("/r/ops/ansible/microscope-deploy.yml");
        let argv = |flag: &str, accept: Option<&str>| -> Vec<String> {
            let c = ansible_cmd(
                Path::new("/r"),
                "preflight",
                &deploy_args(
                    Path::new("/r"),
                    &inv,
                    play,
                    flag,
                    "zagros_dev_hosts",
                    accept,
                    &[],
                ),
            );
            c.get_args()
                .map(|a| a.to_string_lossy().to_string())
                .collect()
        };
        let head = |v: &[&str]| -> Vec<String> {
            let mut out: Vec<String> = vec![
                crate::settings::aws_profile(Path::new("/r")),
                "--".into(),
                "../scripts/ansible-preflight.sh".into(),
            ];
            out.extend(v.iter().map(|s| s.to_string()));
            out
        };
        assert_eq!(
            argv("-e target=", None),
            head(&[
                "-i",
                "inventory/mgmt-hosts.ini",
                "microscope-deploy.yml",
                "-e",
                "target=zagros_dev_hosts",
                "-l",
                "zagros_dev_hosts"
            ])
        );
        assert_eq!(
            argv("-l ", None),
            head(&[
                "-i",
                "inventory/mgmt-hosts.ini",
                "microscope-deploy.yml",
                "-l",
                "zagros_dev_hosts"
            ])
        );
        assert_eq!(
            argv("-e target=", Some("true")),
            head(&[
                "-i",
                "inventory/mgmt-hosts.ini",
                "microscope-deploy.yml",
                "-e",
                "target=zagros_dev_hosts",
                "-l",
                "zagros_dev_hosts",
                "-e",
                "{\"rollback_preflight_accept\": true}"
            ])
        );
    }

    /// The data router's play carries the first-render flag on a deploy and a
    /// rollback alike, before any extra vars; no other play carries it.
    #[test]
    fn the_data_routers_play_asks_for_the_first_render_check() {
        let zenoh = Path::new("/r/ops/ansible/zenoh-deploy.yml");
        let args = deploy_args(
            Path::new("/r"),
            &[],
            zenoh,
            "-e target=",
            "zagros_b_hosts",
            Some("true"),
            &["@/x/vars.json".to_string()],
        );
        assert_eq!(
            args[1..],
            [
                "-e",
                "target=zagros_b_hosts",
                "-l",
                "zagros_b_hosts",
                "-e",
                "{\"rollback_preflight_accept\": true}",
                "-e",
                "zenoh_slot_fragment_bootstrap_if_unassigned=true",
                "-e",
                "@/x/vars.json"
            ]
        );
        let other = deploy_args(
            Path::new("/r"),
            &[],
            Path::new("/r/ops/ansible/spire-deploy.yml"),
            "-e target=",
            "zagros_b_hosts",
            None,
            &[],
        );
        assert!(
            !other.iter().any(|a| a.contains("bootstrap_if_unassigned")),
            "{other:?}"
        );
    }

    /// The pins resolution agrees with the script on this repository's real components.
    #[test]
    fn resolves_microscope_on_zagros_dev_like_the_script() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = resolve(&repo(), "microscope", "zagros_dev", None).unwrap();
        assert_eq!(r.members, vec!["zagros_dev_hosts"]);
        assert_eq!(r.target_flag, "-e target=");
        assert!(r.hosts_play.ends_with("microscope.yml"));
        assert_eq!(r.ledger, "microscope");
    }

    #[test]
    fn unknown_component_and_goatnet_are_refused_in_the_scripts_words() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let e = resolve(&repo(), "no-such", "zagros_dev", None)
            .unwrap_err()
            .to_string();
        assert_eq!(e, "unknown component \"no-such\"");
        let e = resolve(&repo(), "microscope", "nowhere", None)
            .unwrap_err()
            .to_string();
        assert!(
            e.starts_with("unknown goatnet \"nowhere\"; known: ["),
            "{e}"
        );
    }

    #[test]
    fn a_group_outside_the_goatnet_is_refused_before_anything() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let e = resolve(&repo(), "microscope", "zagros_dev", Some("zagros_hosts"))
            .unwrap_err()
            .to_string();
        assert_eq!(
            e,
            "--group \"zagros_hosts\" is not a member of goatnet \"zagros_dev\""
        );
    }

    /// A lite goatnet lives in the sidecar (ADR 1213), and the rollout verbs see it:
    /// `preflight <c> --env <lite goatnet>` said "unknown goatnet; known: []".
    #[test]
    fn a_goatnet_declared_only_in_the_lite_sidecar_is_known() {
        let d = crate::testdir::path("goatbuilder-push-lite-");
        std::fs::create_dir_all(d.join("ops/pins")).unwrap();
        std::fs::write(d.join("ops/pins/fleet-pins.yaml"), "goatnets: {}\ncomponents:\n  alpha:\n    var: alpha_image\n    fleet: \"a@sha256:1\"\n").unwrap();
        std::fs::write(
            d.join("ops/pins/lite-pins.yaml"),
            "goatnets:\n  pasture:\n    members: [pasture_hosts]\ncomponents: {}\n",
        )
        .unwrap();
        let got = declared(&d, "alpha", "pasture", None).unwrap();
        assert_eq!(got.members, vec!["pasture_hosts"]);
        let e = declared(&d, "alpha", "nowhere", None)
            .unwrap_err()
            .to_string();
        assert!(e.contains("known: [\"pasture\"]"), "{e}");
        let _ = std::fs::remove_dir_all(&d);
    }

    /// An opt-in component runs only on a goatnet whose row lists it under
    /// `opt_in:`; any other goatnet does not deploy or verify it (GB-003).
    #[test]
    fn an_opt_in_component_runs_only_where_a_goatnet_opts_in() {
        let d = crate::testdir::path("goatbuilder-push-opt-in-");
        std::fs::create_dir_all(d.join("ops/pins")).unwrap();
        std::fs::write(d.join("ops/pins/fleet-pins.yaml"), "goatnets:\n  zagros:\n    members: [zagros_a_hosts, zagros_b_hosts]\n    opt_in: [map]\n  other:\n    members: [other_hosts]\ncomponents:\n  map:\n    var: map_image\n    opt_in: true\n    fleet: \"m@sha256:1\"\n    deviations:\n      zagros_b_hosts:\n        absent: true\n        reason: one site\n").unwrap();
        let got = declared(&d, "map", "zagros", None).unwrap();
        assert_eq!(
            (got.members, got.skipped),
            (
                vec!["zagros_a_hosts".to_string()],
                vec!["zagros_b_hosts".to_string()]
            )
        );
        for group in [None, Some("other_hosts")] {
            let e = declared(&d, "map", "other", group).unwrap_err();
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-003")
            );
            assert!(e.to_string().contains("goatnet \"other\" does not run component \"map\": it is opt-in, and the goatnet does not list it under opt_in:"), "{e}");
        }
        let _ = std::fs::remove_dir_all(&d);
    }

    /// A release component resolves as any other; with no play of its own it
    /// runs the release-file play.
    #[test]
    fn a_release_component_runs_the_release_file_play() {
        let d = crate::testdir::path("goatbuilder-push-release-");
        std::fs::create_dir_all(d.join("ops/pins")).unwrap();
        std::fs::create_dir_all(d.join("ops/ansible")).unwrap();
        std::fs::write(d.join("ops/pins/fleet-pins.yaml"), "goatnets:\n  zagros:\n    members: [zagros_hosts]\ncomponents:\n  tool:\n    var: tool_file\n    artifact_type: release\n    fleet: \"example-org/tool@v1.0.0@sha256:1\"\n  svc:\n    var: svc_image\n    fleet: \"a@sha256:1\"\n").unwrap();
        std::fs::write(
            d.join("ops/ansible").join(crate::release_deploy::PLAY),
            "- name: r\n  hosts: \"{{ target | mandatory }}\"\n  tasks: []\n",
        )
        .unwrap();
        let r = resolve(&d, "tool", "zagros", None).unwrap();
        assert_eq!(
            (
                r.play.file_name().unwrap().to_str().unwrap(),
                r.target_flag.as_str()
            ),
            (crate::release_deploy::PLAY, "-e target=")
        );
        // An image component is never given it.
        let e = resolve(&d, "svc", "zagros", None).unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-005")
        );
        let args = deploy_args(
            Path::new("/r"),
            &[],
            &r.play,
            &r.target_flag,
            "zagros_hosts",
            None,
            &["@/x/vars.json".to_string()],
        );
        assert_eq!(
            args[1..],
            [
                "-e",
                "target=zagros_hosts",
                "-l",
                "zagros_hosts",
                "-e",
                "@/x/vars.json"
            ]
        );
        // One whose archive carries its play runs the wrapper that imports it, over
        // a play the tree names after it; with no wrapper, none.
        let pins = std::fs::read_to_string(d.join("ops/pins/fleet-pins.yaml")).unwrap();
        std::fs::write(d.join("ops/pins/fleet-pins.yaml"), pins.replace("    fleet: \"example-org/tool@v1.0.0@sha256:1\"\n", "    fleet: \"example-org/tool@v1.0.0@sha256:1\"\n    release: {play: deploy/play.yml}\n")).unwrap();
        std::fs::write(
            d.join("ops/ansible/tool-deploy.yml"),
            "- name: t\n  hosts: \"{{ target | mandatory }}\"\n  tasks: []\n",
        )
        .unwrap();
        let e = resolve(&d, "tool", "zagros", None).unwrap_err().to_string();
        assert!(e.contains("tool's play is in its release, and ops/ansible/release-archive-play.yml is not here"), "{e}");
        std::fs::write(
            d.join("ops/ansible")
                .join(crate::release_deploy::ARCHIVE_PLAY),
            "- name: r\n  hosts: \"{{ target | mandatory }}\"\n  tasks: []\n",
        )
        .unwrap();
        assert_eq!(
            resolve(&d, "tool", "zagros", None)
                .unwrap()
                .play
                .file_name()
                .unwrap()
                .to_str()
                .unwrap(),
            crate::release_deploy::ARCHIVE_PLAY
        );
        let _ = std::fs::remove_dir_all(&d);
    }

    /// Reading the ledgers runs no play: `verify` reads a component with no
    /// deploy play on the member groups the pins name, as `status` does, and says
    /// there is no play. A deploy of it is still refused (GB-005).
    #[test]
    fn a_component_with_no_deploy_play_is_read_on_its_members() {
        let d = crate::testdir::path("goatbuilder-push-read-no-play-");
        std::fs::create_dir_all(d.join("ops/pins")).unwrap();
        std::fs::create_dir_all(d.join("ops/ansible")).unwrap();
        std::fs::write(
            d.join("ops/pins/fleet-pins.yaml"),
            "goatnets:\n  zagros:\n    members: [zagros_a_hosts, zagros_b_hosts]\ncomponents:\n  svc:\n    var: svc_image\n    ledger_component: svc-ledger\n    single_homed_role: c\n    fleet: \"a@sha256:1\"\n    deviations:\n      zagros_b_hosts:\n        absent: true\n        reason: one site\n",
        )
        .unwrap();
        let read = |dry_run| Options {
            component: "svc",
            goatnet: "zagros",
            only_group: None,
            node: None,
            dry_run,
            verify_only: true,
            ack: "",
            ladder: Default::default(),
        };
        let r = deploy(&d, &read(true)).unwrap();
        let play = r
            .checks
            .iter()
            .find(|c| c.name == "zagros/playbook")
            .expect("a playbook row");
        assert!(
            play.ok
                && play.detail.starts_with("none: no deploy playbook for svc")
                && play
                    .detail
                    .ends_with("reading the ledgers runs no play; ledger component svc-ledger"),
            "{}",
            play.detail
        );
        let groups = r
            .checks
            .iter()
            .find(|c| c.name == "zagros/transport")
            .expect("a transport row");
        assert!(
            groups.detail.starts_with("groups [zagros_a_hosts] via"),
            "{}",
            groups.detail
        );
        assert!(
            r.checks.iter().all(|c| !c.name.ends_with("/secrets")),
            "{:?}",
            r.checks
        );
        let (got, why) = resolve_to_read(&d, "svc", "zagros", None).unwrap();
        assert_eq!(
            (
                got.var.as_str(),
                got.ledger.as_str(),
                got.write_role.as_str()
            ),
            ("svc_image", "svc-ledger", "c")
        );
        assert_eq!(
            (got.members, got.skipped),
            (
                vec!["zagros_a_hosts".to_string()],
                vec!["zagros_b_hosts".to_string()]
            )
        );
        assert!(got.play.as_os_str().is_empty() && why.is_some());
        // A deploy, dry or real, still needs the play.
        for dry_run in [false, true] {
            let o = Options {
                verify_only: false,
                ..read(dry_run)
            };
            let e = deploy(&d, &o).unwrap_err();
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-005"),
                "{e:#}"
            );
        }
        // With a play, a read resolves as a deploy does and gives no reason.
        std::fs::write(
            d.join("ops/ansible/svc-ledger-deploy.yml"),
            "- name: s\n  hosts: \"{{ target | mandatory }}\"\n  tasks: []\n",
        )
        .unwrap();
        let (got, why) = resolve_to_read(&d, "svc", "zagros", None).unwrap();
        assert!(got.play.ends_with("svc-ledger-deploy.yml") && why.is_none());
        // Every other refusal stands.
        let e = resolve_to_read(&d, "nope", "zagros", None).unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-001")
        );
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn stamp_is_utc_compact() {
        assert_eq!(civil_from_days(0), (1970, 1, 1));
        assert_eq!(civil_from_days(20_754), (2026, 10, 28));
        assert!(stamp().ends_with('Z'));
        assert_eq!(stamp().len(), 16);
    }
}

#[cfg(test)]
mod pull_agent_tests {
    use super::*;

    /// A real-host deploy to a pull-agent environment is refused before any
    /// step runs, in a dry run too: its plan would be a push.
    #[test]
    fn deploy_refuses_a_pull_agent_environment_before_any_step() {
        let t = tempfile::tempdir().unwrap();
        let fixture = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../ops/goatbuilder/fixtures/standup/goatbuilder.yaml");
        let text = std::fs::read_to_string(fixture).unwrap().replacen(
            "- name: dev\n    converger: push-ansible",
            "- name: dev\n    converger: pull-agent",
            1,
        );
        std::fs::create_dir_all(t.path().join("ops/goatbuilder")).unwrap();
        std::fs::write(t.path().join("ops/goatbuilder/goatbuilder.yaml"), text).unwrap();
        for dry_run in [false, true] {
            let o = Options {
                component: "portal",
                goatnet: "dev",
                only_group: None,
                node: None,
                dry_run,
                verify_only: false,
                ack: "",
                ladder: Default::default(),
            };
            let e = deploy(t.path(), &o).unwrap_err();
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some(crate::converger::PULL_NOT_BUILT),
                "{e:#}"
            );
        }
    }
}

#[cfg(test)]
mod more_tests {
    use super::*;

    /// The phase catalog (ops/phases/catalog.yaml) describes deploy as this file
    /// runs it: one entry for each step the runner opens (`runner::phase`: prep,
    /// fresh-source, transport, then deploy and verify once per group) and for
    /// the plan's `playbook` row, and no other; and every script an entry's
    /// `runs` names is one this code starts.
    #[test]
    fn the_phase_catalog_describes_deploys_steps() {
        let source = include_str!("push.rs");
        let opened = regex::Regex::new(r#"runner::phase\(\s*&?(?:format!\()?"([a-z-]+)"#).unwrap();
        let mut steps: std::collections::BTreeSet<String> = opened
            .captures_iter(source)
            .map(|c| c[1].to_string())
            .collect();
        assert!(
            source.contains("/playbook\", p.name)"),
            "the plan's playbook row"
        );
        steps.insert("playbook".to_string());
        let entries = goat_errors::phases::phases().of("deploy");
        let keys: std::collections::BTreeSet<String> =
            entries.iter().map(|e| e.phase.to_string()).collect();
        assert_eq!(
            keys, steps,
            "the catalog's deploy entries are the steps push.rs runs"
        );
        let code = [source, include_str!("fresh.rs"), include_str!("secrets.rs")].concat();
        for e in &entries {
            for part in e.runs.split(", ") {
                let Some(w) = part.split_whitespace().next() else {
                    continue;
                };
                if !w.contains('/') {
                    continue;
                }
                let name = w.rsplit('/').next().unwrap_or(w);
                assert!(
                    code.contains(name),
                    "deploy step {}: `runs` names {w}, which deploy does not start",
                    e.phase
                );
            }
        }
    }

    fn repo() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../..")
            .canonicalize()
            .unwrap()
    }

    #[test]
    fn civil_dates_from_days_cover_the_epoch_leap_days_and_year_ends() {
        assert_eq!(civil_from_days(0), (1970, 1, 1));
        assert_eq!(civil_from_days(19_723), (2024, 1, 1));
        assert_eq!(civil_from_days(19_782), (2024, 2, 29));
        assert_eq!(civil_from_days(19_783), (2024, 3, 1));
        assert_eq!(civil_from_days(20_818), (2026, 12, 31));
        assert_eq!(civil_from_days(11_016), (2000, 2, 29));
    }

    #[test]
    fn the_stamp_is_utc_basic_iso() {
        let s = stamp();
        assert_eq!(s.len(), 16, "{s}");
        assert_eq!(&s[8..9], "T");
        assert!(s.ends_with('Z'));
        assert!(
            s[0..8].chars().all(|c| c.is_ascii_digit())
                && s[9..15].chars().all(|c| c.is_ascii_digit())
        );
    }

    #[test]
    fn a_ledger_row_ts_is_read_from_the_raw_line() {
        let line = r#"thor | CHANGED | rc=0 | (stdout) {"ts": "2026-10-28T07:36:28Z", "ref": "x"}"#;
        assert_eq!(ledger_row_ts(line).as_deref(), Some("2026-10-28T07:36:28Z"));
        assert_eq!(
            ledger_row_ts(r#"{"ts":"2026-01-01T00:00:00Z"}"#).as_deref(),
            Some("2026-01-01T00:00:00Z")
        );
        assert_eq!(ledger_row_ts("NO_LEDGER"), None);
    }

    #[test]
    fn inventory_args_pair_each_inventory_with_its_flag() {
        let t = Transport {
            kind: "mesh".into(),
            detail: String::new(),
            inventories: vec!["a.ini".into(), "b.ini".into()],
        };
        assert_eq!(inventory_args(&t), vec!["-i", "a.ini", "-i", "b.ini"]);
        let none = Transport {
            kind: "x".into(),
            detail: String::new(),
            inventories: vec![],
        };
        assert!(inventory_args(&none).is_empty());
    }

    #[test]
    fn render_ref_resolves_the_org_template() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = render_ref("ghcr.io/{{ ghcr_org }}/netvis:sha-1@sha256:aa");
        assert!(!r.contains("{{"), "{r}");
    }

    #[test]
    fn resolve_finds_the_var_play_and_members_for_a_declared_component() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = resolve(&repo(), "netvis", "zagros_dev", None).unwrap();
        assert_eq!(r.var, "netvis_image");
        assert_eq!(r.ledger, "netvis");
        assert!(
            r.members.contains(&"zagros_dev_hosts".to_string()),
            "{:?}",
            r.members
        );
        assert!(
            r.play.ends_with("netvis-deploy.yml"),
            "{}",
            r.play.display()
        );
        assert!(
            r.target_flag.starts_with("-e target=") || r.target_flag.starts_with("-l "),
            "{}",
            r.target_flag
        );
    }

    #[test]
    fn resolve_follows_an_alias_play_to_the_one_that_declares_hosts() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = resolve(&repo(), "microscope", "zagros_dev", None).unwrap();
        assert!(
            r.play.ends_with("microscope-deploy.yml"),
            "{}",
            r.play.display()
        );
        assert!(
            r.hosts_play.ends_with("microscope.yml"),
            "the alias's imported play declares hosts: {}",
            r.hosts_play.display()
        );
        assert_eq!(r.target_flag, "-e target=");
    }

    #[test]
    fn resolve_skips_absent_deviations_as_topology() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let r = resolve(&repo(), "microscope", "zagros", None).unwrap();
        assert!(
            !r.skipped.is_empty(),
            "single-homed microscope has absent joiner groups"
        );
        for g in &r.skipped {
            assert!(!r.members.contains(g), "{g} is both skipped and a member");
        }
    }

    #[test]
    fn resolve_refuses_an_unknown_component_goatnet_or_foreign_group() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let e = resolve(&repo(), "no-such", "zagros_dev", None)
            .unwrap_err()
            .to_string();
        assert!(e.contains("unknown component"), "{e}");
        let e = resolve(&repo(), "netvis", "nowhere", None)
            .unwrap_err()
            .to_string();
        assert!(
            e.contains("unknown goatnet") && e.contains("zagros_dev"),
            "{e}"
        );
        assert!(
            resolve(&repo(), "netvis", "zagros_dev", Some("zagros_hosts")).is_err(),
            "a group from another goatnet is refused"
        );
    }
}

#[cfg(test)]
mod typed_inventory_tests {
    use super::*;

    /// A typed group's machine is listed only in the inventory its target type
    /// names (network-jump: inventory/{site}-network-jump.ini). The transport
    /// loads that file too, so diff, status and deploy reach the machine; a
    /// group whose type file is absent adds nothing.
    #[test]
    fn a_typed_groups_own_inventory_is_loaded() {
        let t = tempfile::tempdir().unwrap();
        let inv = t.path().join("ops/ansible/inventory");
        std::fs::create_dir_all(&inv).unwrap();
        std::fs::write(
            inv.join("mgmt-hosts.ini"),
            "[zagros_hosts]\nzagros-core-1 ansible_host=192.0.2.10\n",
        )
        .unwrap();
        std::fs::write(
            inv.join("zagros-network-jump.ini"),
            "[zagros_network_jump_hosts]\nzagros-network-jump-1 ansible_host=192.0.2.20\n",
        )
        .unwrap();
        // No mesh inventory and no door in the fixture: the transport is direct.
        let members = [
            "zagros_hosts".to_string(),
            "zagros_network_jump_hosts".to_string(),
        ];
        let tr = transport(t.path(), "zagros", &members, true).unwrap();
        assert_eq!(
            tr.inventories,
            [
                "inventory/mgmt-hosts.ini",
                "inventory/zagros-network-jump.ini"
            ],
            "{tr:?}"
        );
        assert_eq!(tr.detail, "direct (mgmt-hosts.ini)");
        // Another site's jump group: its file is not in the checkout, so nothing is added.
        let tr = transport(
            t.path(),
            "zagros",
            &["beta_network_jump_hosts".to_string()],
            true,
        )
        .unwrap();
        assert_eq!(tr.inventories, ["inventory/mgmt-hosts.ini"], "{tr:?}");
    }
}
