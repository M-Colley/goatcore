//! `standup`: a site from nothing to verified — the verb that replaces
//! ops/scripts/goat-standup.sh behind the parity gate, and the one-hour
//! goatnet's measuring stick (goatbuilder.md §"Standing up a goatnet in an hour").
//!
//! The real path is the script's phases, in its order, with its words: the
//! fail-closed gates in phase 1, the host baseline, secrets and certs, the
//! mgmt stack in two passes around Ory, the internet-only relay and TLS
//! phases, the two operator-fired pauses (8, 11), the declared ACL first in
//! phase 12, the service surface, the acceptance gate, and the rescue classes
//! plus the cross-goatnet surfaces in phase 14 (ADR 1183). Phases are 1..14,
//! whole numbers, no gaps. A site that declares
//! an observability host gets it built in PARALLEL legs that join before the
//! phase that needs them (P11). `--dry-run` prints every phase and command and
//! runs nothing; `--from`/`--to` resume; every phase is idempotent.
//!
//! On a fixture (`--mock`) the scripted converger stands in for the hosts: every
//! component declared for the site is published class by class in the
//! doctrine's phase order, observed until its record names the ref, and the
//! time from declared to verified is reported — the number the one-hour target
//! is measured against once the same shape runs on hardware.

use std::collections::BTreeMap;
use std::path::Path;
use std::process::Stdio;

use crate::runner::Cmd;

use anyhow::Result;
use serde::Deserialize;

use crate::config;
use crate::converger::Converger;
use crate::targets::{self, Play, Targets, Values};
use crate::verbs::Fixture;
use crate::{Check, Report, EXIT_NOT_CONVERGED, EXIT_OK, EXIT_REFUSED};

pub struct Options<'a> {
    pub env: &'a str,
    pub site: &'a str,
    pub profile: Option<&'a str>,
    pub from: u32,
    pub to: u32,
    pub skip_obs: bool,
    pub obs_only: bool,
    pub dry_run: bool,
    /// Maximum-speed mode (`--mode max-speed`): the legs and the image pull run
    /// beside the phases and phase 12 runs in waves. Off is sequential: one step
    /// at a time, each leg and the pull joined where it starts
    /// (docs/design/goatbuilder-run-graph.md).
    pub parallel: bool,
    /// The view of the run's graph drawn before its first step.
    pub graph: GraphView,
    /// A site bundle (`goatbuilder bundle`): its images are loaded on the hosts
    /// before the pre-pull, which then fetches only what the bundle lacked.
    pub bundle: Option<&'a std::path::Path>,
    /// Run the acceptance phase (13) on a goatlite, where it is off by default.
    /// Every other goatnet runs it always.
    pub check: bool,
    /// Who accepts the risk of a listed service whose rollout is not cleanly
    /// reversible (ADR 1211): its deploy takes it, and its ledger row records it.
    pub ack: &'a str,
}

/// How a run runs its steps (docs/design/goatbuilder-run-graph.md, "The two modes").
#[derive(Copy, Clone, Debug, PartialEq, Eq, clap::ValueEnum)]
pub enum RunMode {
    /// One step at a time, the observability legs and the image pull included.
    Sequential,
    /// Everything the graph allows side by side: the legs and the image pull
    /// beside the phases, and phase 12 in waves.
    MaxSpeed,
}

/// The view of the run's graph drawn before its first step.
#[derive(Copy, Clone, Debug, Default, PartialEq, Eq, clap::ValueEnum)]
pub enum GraphView {
    /// One node per phase, with the legs and where they join.
    #[default]
    Main,
    /// Every step inside every phase, and which may run together.
    Detailed,
}

/// One phase, as the script's `step <n> <kind> <label> <command>`.
#[derive(Debug, Clone)]
struct Phase {
    n: u32,
    kind: &'static str,
    label: String,
    cmd: String,
    /// The one phase whose success ends the run so the operator can reload
    /// the environment it just wrote (the Forgejo bot token).
    stop_after: bool,
}

/// The plan in the script's order: phases, the background legs and their
/// joins, and the rescue-class skips that print outside the phase gate.
#[derive(Debug, Clone)]
enum Event {
    Phase(Phase),
    LegStart {
        leg: &'static str,
        label: String,
        cmd: String,
        log: String,
    },
    LegJoin {
        leg: &'static str,
        at: u32,
    },
    /// Every pinned image pulled on the site's hosts in the background
    /// (standup-image-pull.yml), started after phase 2 and joined before phase 5.
    /// Its banners are `phase` rows, so the table prints them as section titles.
    PullStart {
        label: String,
        cmd: String,
        log: String,
    },
    PullJoin {
        at: u32,
    },
    /// The relay's unattended-renewal proof (relay-renewal-proof.yml, a full
    /// ACME round trip) on an internet site, started right after phase 7's
    /// relay tier and joined before phase 13. `phase` rows, as the image pull.
    RenewalStart {
        label: String,
        cmd: String,
        log: String,
    },
    RenewalJoin {
        at: u32,
    },
    Skip {
        n: u32,
        kind: &'static str,
        label: String,
        lines: Vec<String>,
    },
}

/// What the script reads from the site's group_vars before any phase, and the
/// derived names every command string carries.
pub(crate) struct Site {
    pub(crate) repo: String,
    pub(crate) site: String,
    pub(crate) group: String,
    pub(crate) upper: String,
    pub(crate) obs_group: String,
    pub(crate) state_dir: String,
    pub(crate) ansible_pre: String,
    pub(crate) inv: &'static str,
    pub(crate) profile: String,
    pub(crate) joiner: bool,
    pub(crate) join_founder_site: String,
    pub(crate) join_founder_group: String,
    pub(crate) acl_site: String,
    pub(crate) mgmt_fqdn: String,
    /// `traefik_acme_dns_provider` (the script's ACME_DNS_PROVIDER): `azure`
    /// changes the phase-7 ACME command; anything else is the Cloudflare path.
    pub(crate) acme_dns_provider: String,
    pub(crate) intra_pair: bool,
    /// The site's group_vars turn on a dashboard fence
    /// (dashboard_oauth2_proxy_enabled or netbird_dashboard_split_enabled), so
    /// phase 10 runs dashboard-fence-deploy.yml after the dashboard.
    pub(crate) fenced: bool,
    pub(crate) obs: bool,
    pub(crate) obs_why: String,
    pub(crate) group_vars_exists: bool,
    /// Who the bootstrap belongs to: a goatlite's declared `lite.admin`, else
    /// `$OWNER_EMAIL` for the phase's own shell to expand as it always has.
    pub(crate) owner_email: String,
    /// A goatlite run (ADR 1213): `<repo>/goatlite.yaml` is `preset: lite` and
    /// names this site. Phase 1 renders the config surface first, phase 4 mints
    /// the CA when the manifest's root is missing, the profile is LAN, no obs host.
    pub(crate) lite: bool,
    /// `<UPPER>_NB_API_TOKEN` is available under the declared secrets posture,
    /// so a LAN site needs no phase-11 first-login step.
    pub(crate) nb_token_available: bool,
    /// Phase 11 mints the bootstrap NetBird identity itself (ADR 1274): the site
    /// declares `goatnet_founder: true` and the posture keeps a store copy
    /// (env-file, sops, git-crypt, 1password). Otherwise phase 11 stays the
    /// person's step.
    pub(crate) phase11_mint: bool,
    /// A joining internet site's mesh DNS (ADR 1235): the goatnet's zone it
    /// serves as its own nameserver group. `None` for a founder, a LAN site,
    /// or a joiner that names no founder.
    pub(crate) mesh_dns: Option<crate::joinnode::MeshDns>,
    /// Where a joining site's nameserver group is written when the goatnet
    /// names a hub (class 5, GB-560); None writes it through the founder's
    /// management with the site's own run.
    pub(crate) mesh_dns_hub: Option<(String, crate::joinnode::MeshDnsHub)>,
    /// The checkout's machine types (ops/goatbuilder/targets/): which group_vars
    /// key declares each optional machine, and the plays that build it.
    pub(crate) targets: Targets,
    /// The obs host's three legs, from its type's file.
    pub(crate) obs_legs: [Vec<Play>; 3],
    /// `site_dns_zone` in the site's group_vars: the zone its dashboard,
    /// management, Hydra and Kratos names sit under (`<name>.<site>.<zone>`).
    pub(crate) site_dns_zone: String,
    /// The peers besides the founder a joining site's Spock wiring subscribes
    /// to, each owed the mirror before it (island mode, [`spock_mirror_peers`]).
    pub(crate) spock_peers: Vec<String>,
}

impl Site {
    /// The founder a joining site takes its shared values from: `Some(founder)`
    /// when the site declares `goatnet_founder: false` and names
    /// `join_founder_site`, else `None` (a founder, or a joiner that names no
    /// founder). Every value a joiner shares with its founder (the secrets every
    /// site holds alike, the bootstrap NetBird token) is read from here.
    pub(crate) fn joiner_founder(&self) -> Option<&str> {
        (self.joiner && !self.join_founder_site.is_empty())
            .then_some(self.join_founder_site.as_str())
    }

    /// The founder's name for a per-site variable: `<FOUNDER, - as _, upper>_<suffix>`
    /// (`NB_API_TOKEN` gives `ALPHA_NB_API_TOKEN` for founder `alpha`), on a joiner
    /// that names its founder; `None` elsewhere.
    pub(crate) fn founder_var(&self, suffix: &str) -> Option<String> {
        self.joiner_founder()
            .map(|f| format!("{}_{suffix}", f.replace('-', "_").to_uppercase()))
    }

    /// The variables that answer for the site's bootstrap NetBird token: its own
    /// `<SITE>_NB_API_TOKEN` and, on a joining site, the founder's, which it takes
    /// (ADR 1274: NetBird's users and tokens replicate from the founder, so a
    /// joiner never mints one).
    pub(crate) fn nb_token_names(&self) -> Vec<String> {
        std::iter::once(format!("{}_NB_API_TOKEN", self.upper))
            .chain(self.founder_var("NB_API_TOKEN"))
            .collect()
    }
}

pub(crate) const INV: &str = "-i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini";

/// The site a standup runs for: `--site` when given; otherwise, on a goatlite
/// run, the lite goatnet's own name — from the `--mock` fixture's config when
/// there is one, else `<repo>/goatlite.yaml` — when its `lite.name` or derived
/// environment name is `env`. Anything else still needs `--site`, in the words
/// clap would have used.
pub fn site_for(
    repo: &Path,
    fixture: Option<&config::Config>,
    env: &str,
    site: Option<&str>,
) -> Result<String> {
    if let Some(s) = site {
        return Ok(s.to_string());
    }
    let lite_name = |c: &config::Config| {
        c.preset.as_deref() == Some("lite")
            && c.lite
                .as_ref()
                .map(|l| l.name == env || l.env_name() == env)
                .unwrap_or(false)
    };
    if let Some(c) = fixture.filter(|c| lite_name(c)) {
        return Ok(c.lite.as_ref().expect("checked").name.clone());
    }
    let root = repo.join("goatlite.yaml");
    if fixture.is_none() && root.is_file() {
        // A file that does not load is the cause; a missing --site would be a wrong answer.
        // The config's own code when it carries one, else GB-025 (it does not validate).
        let c = config::load(&root).map_err(|e| {
            let code = e.downcast_ref::<goat_errors::Coded>().map(|c| c.code.clone()).unwrap_or_else(|| "GB-025".into());
            goat_errors::coded(&code, format!("{e:#}\n\n(the site is derived from goatlite.yaml when --site is left out, so fix that file or pass --site)"))
        })?;
        if lite_name(&c) {
            return Ok(c.lite.expect("checked").name);
        }
    }
    Err(goat_errors::coded("GB-243", format!("the following required arguments were not provided:\n  --site <SITE>\n\n(--site may be omitted only on a goatlite run: {} with preset lite and lite.name {env})", if fixture.is_some() { "the fixture's goatbuilder.yaml" } else { "goatlite.yaml at the checkout root" })).into())
}

/// The goatlite config for a run (ADR 1213): `<repo>/goatlite.yaml`, when it
/// exists, is `preset: lite` and its `lite.name` is this site. Read with the
/// same loader as any config, so a file that does not validate refuses the run
/// rather than being skipped.
pub fn resolve_lite(repo: &Path, site: &str) -> Result<Option<config::Config>> {
    let path = repo.join("goatlite.yaml");
    if !path.is_file() {
        return Ok(None);
    }
    // A goatlite.yaml that is not lite, or names another goatnet, is not this
    // run's: it is left alone, whatever its state. One that names this site is
    // validated in full, and a malformed one refuses the run.
    let raw = config::load_value(&path)?;
    let names_this_site = raw.get("preset").and_then(|p| p.as_str()) == Some("lite")
        && raw
            .get("lite")
            .and_then(|l| l.get("name"))
            .and_then(|n| n.as_str())
            == Some(site);
    if !names_this_site {
        return Ok(None);
    }
    Ok(Some(config::load(&path)?))
}

/// `grep -qE '^[[:space:]]*<key>:[[:space:]]*<value>'` over a file.
pub(crate) fn gv_matches(file: &Path, key: &str, value: &str) -> bool {
    std::fs::read_to_string(file)
        .map(|t| {
            t.lines().any(|l| {
                gv_line_value(l, key)
                    .map(|v| v.starts_with(value))
                    .unwrap_or(false)
            })
        })
        .unwrap_or(false)
}

/// The first `<key>:` line's second word, quotes stripped — the script's
/// `grep | head -1 | awk '{print $2}' | tr -d '"\''`.
fn gv_first(file: &Path, key: &str) -> String {
    std::fs::read_to_string(file)
        .ok()
        .and_then(|t| {
            t.lines().find_map(|l| {
                gv_line_value(l, key).map(|v| {
                    v.split_whitespace()
                        .next()
                        .unwrap_or("")
                        .replace(['"', '\''], "")
                })
            })
        })
        .unwrap_or_default()
}

fn gv_line_value<'a>(line: &'a str, key: &str) -> Option<&'a str> {
    let t = line.trim_start();
    let rest = t.strip_prefix(key)?;
    let rest = rest.strip_prefix(':')?;
    Some(rest.trim_start())
}

/// `gv_value` in the script: one group_vars value read as YAML, folded
/// scalars included, whitespace collapsed; None when the key is absent.
pub(crate) fn gv_value(file: &Path, key: &str) -> Option<String> {
    let text = std::fs::read_to_string(file).ok()?;
    let doc: serde_yaml::Value = serde_yaml::from_str(&text).ok()?;
    let v = doc.get(key)?;
    let s = match v {
        serde_yaml::Value::Bool(b) => {
            if *b {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        serde_yaml::Value::String(s) => s.clone(),
        serde_yaml::Value::Number(n) => n.to_string(),
        serde_yaml::Value::Null => return None,
        other => serde_yaml::to_string(other).unwrap_or_default(),
    };
    Some(s.split_whitespace().collect::<Vec<_>>().join(" "))
}

/// The sites besides `founder` a joining `site` names as its Spock peers in
/// island mode (`inter_site_spock_topology: explicit`, `inter_site_spock_peers`
/// in its group_vars). Its own wiring at phase 6 asserts each one's reverse
/// subscription, so each is owed the mirror the founder gets. Any other
/// topology, or no such list, owes none beyond the founder.
pub(crate) fn spock_mirror_peers(gv: &Path, site: &str, founder: &str) -> Vec<String> {
    let doc: Option<serde_yaml::Value> = std::fs::read_to_string(gv)
        .ok()
        .and_then(|t| serde_yaml::from_str(&t).ok());
    let Some(doc) = doc.filter(|d| {
        d.get("inter_site_spock_topology").and_then(|v| v.as_str()) == Some("explicit")
    }) else {
        return Vec::new();
    };
    doc.get("inter_site_spock_peers")
        .and_then(|v| v.as_sequence())
        .map(|peers| {
            peers
                .iter()
                .filter_map(|p| p.as_str())
                .filter(|p| *p != site && *p != founder && !p.is_empty())
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

/// The site's first host, as inputs::standup lists it (`FOUNDER_HOST`): the
/// host of the site's group whose inventory line declares `router_role=A` (the
/// core pair's A side, ADR 1282's `core-a-...`), else, where no host declares
/// it, the hosts named `mgmt-<site>-01*`. The plays that run on that host alone
/// are limited to it (`-l`, [`FOUNDER_LIMIT`]), and [`founder_check`] finds it.
pub(crate) fn founder_limit(site: &str) -> String {
    format!("the host declaring router_role=A, else mgmt-{site}-01*")
}

/// The `-l` value of a founder-limited play: the host [`founder_check`] found,
/// earlier in the same command.
const FOUNDER_LIMIT: &str = "\"$FOUNDER_HOST\"";

/// The check a founder-limited play runs first, in its own command, from
/// ops/ansible: it reads the two management inventories for the site's first
/// host ([`founder_limit`]) into FOUNDER_HOST, which the play is limited to, or
/// GB-355 refuses the play. The host is found by its declared role, not its
/// name, so a founder named by ADR 1282 is found as one named mgmt-<site>-01.
/// Without the check, a limit that selects no host of the group let ansible
/// print "skipping: no hosts matched" and exit 0 having done nothing. It runs
/// when the play does, not when the plan is made: before phase 1 a site may
/// have no hosts in the inventory yet.
fn founder_check(group: &str, site: &str) -> String {
    format!("FOUNDER_HOST=\"$(python3 ../scripts/inventory-hosts.py {group} --inventory inventory/mgmt-hosts.ini --inventory inventory/mgmt-hosts-mesh.ini --first-host {site} --require GB-355)\"")
}

/// `python3 ops/scripts/inventory-hosts.py <groups...> [--ssh-target]`, one line per host.
pub(crate) fn inventory_hosts(repo: &Path, groups: &[&str], ssh_target: bool) -> Vec<String> {
    let mut c = Cmd::new("python3");
    c.arg(repo.join("ops/scripts/inventory-hosts.py"))
        .args(groups);
    if ssh_target {
        c.arg("--ssh-target")
            .arg("--inventory")
            .arg(repo.join("ops/ansible/inventory/mgmt-hosts.ini"))
            .arg("--inventory")
            .arg(repo.join("ops/ansible/inventory/mgmt-hosts-mesh.ini"));
    }
    c.output()
        .ok()
        .map(|o| {
            String::from_utf8_lossy(&o.stdout)
                .lines()
                .filter(|l| !l.trim().is_empty())
                .map(String::from)
                .collect()
        })
        .unwrap_or_default()
}

/// Why the obs leg cannot run in this tree, when its utility play is absent.
pub(crate) fn obs_play_missing(repo: &Path) -> Option<String> {
    if repo
        .join("ops/ansible/utility-host-bootstrap.yml")
        .is_file()
    {
        return None;
    }
    Some("has_obs_host: true, but ops/ansible/utility-host-bootstrap.yml is not in this tree, so the obs leg cannot run.".to_string())
}

/// A declared value as one POSIX shell word, always single-quoted: each `'` is
/// written as `'\''`, so the shell passes the value on exactly as written. For a
/// value with no `'` this is the plain `'value'` the plans have always carried.
pub(crate) fn sh_quote(v: &str) -> String {
    format!("'{}'", v.replace('\'', "'\\''"))
}

/// A declared value as one shell word, quoted only when it needs to be: a value of
/// letters, digits and `_ . / : = @ % + , -` stands as it is, a leading `~/` keeps
/// meaning the home directory, and anything else is `sh_quote`d. Today's values
/// (`default`, `~/.goat/state/...`) therefore read exactly as they always have.
pub(crate) fn sh_word(v: &str) -> String {
    let plain = |s: &str| {
        !s.is_empty()
            && s.chars()
                .all(|c| c.is_ascii_alphanumeric() || "_./:=@%+,-".contains(c))
    };
    match v.strip_prefix("~/") {
        Some(rest) if plain(rest) => v.to_string(),
        Some(rest) => format!("~/{}", sh_quote(rest)),
        None if plain(v) => v.to_string(),
        None => sh_quote(v),
    }
}

/// What reading a site takes from this process's environment, passed in so a
/// test can fix it rather than read what another test is changing.
struct SiteEnv {
    /// `GOAT_AWS_PROFILE`, when set and not empty.
    aws_profile: Option<String>,
    /// The home directory a declared `~/` state directory is under.
    home: String,
}

impl SiteEnv {
    fn process() -> Self {
        SiteEnv {
            aws_profile: std::env::var("GOAT_AWS_PROFILE")
                .ok()
                .filter(|s| !s.is_empty()),
            home: std::env::var("HOME").unwrap_or_default(),
        }
    }
}

pub(crate) fn read_site(repo: &Path, o: &Options) -> Result<Site> {
    read_site_in(repo, o, &SiteEnv::process())
}

fn read_site_in(repo: &Path, o: &Options, env: &SiteEnv) -> Result<Site> {
    let site = o.site.to_string();
    let site_us = site.replace('-', "_");
    let group = format!("{site_us}_hosts");
    let obs_group = format!("{site_us}_obs_hosts");
    let upper = site_us.to_uppercase();
    let gv = repo
        .join("ops/ansible/group_vars")
        .join(&group)
        .join("vars.yml");
    let lite_cfg = resolve_lite(repo, &site)?;
    let lite = lite_cfg.is_some();
    // A goatlite grown to the internet (goatlite.md §6) declares its own AWS profile,
    // lite.internet.aws_profile or else its name, read after GOAT_AWS_PROFILE and
    // before the project's (the script reads the same order).
    let lite_internet_aws = lite_cfg
        .as_ref()
        .and_then(|c| c.lite.as_ref())
        .and_then(|l| {
            l.internet.as_ref().map(|i| {
                i.aws_profile
                    .clone()
                    .filter(|p| !p.is_empty())
                    .unwrap_or_else(|| l.name.clone())
            })
        });
    let aws = env
        .aws_profile
        .clone()
        .or_else(|| lite_internet_aws.clone())
        .or_else(|| crate::settings::declared_aws_profile(repo))
        .unwrap_or_else(|| "default".to_string());
    // A goatlite declares its administrator (lite.admin), so the run uses that
    // rather than an OWNER_EMAIL the person must remember to export: phase 5
    // expanded "$OWNER_EMAIL" in its arguments and died before Ansible, and
    // phase 11 named a file on the host after it.
    // A goatlite grown into a full config carries that administrator as
    // deploy.owner (goatlite-growth.md §6); an exported OWNER_EMAIL wins over it.
    let owner_email = bootstrap_owner(
        lite_cfg
            .as_ref()
            .and_then(|c| c.lite.as_ref())
            .map(|l| l.admin.clone()),
        std::env::var("OWNER_EMAIL").is_ok_and(|v| !v.is_empty()),
        crate::settings::deploy_owner(repo),
    );

    let targets = targets::load(repo)?;
    let obs_flag = targets
        .require("obs")?
        .site
        .as_ref()
        .map(|k| k.declared_by.clone())
        .unwrap_or_default();
    let obs_legs = [
        targets.obs_leg("baseline")?.plays.clone(),
        targets.obs_leg("utility")?.plays.clone(),
        targets.obs_leg("stack")?.plays.clone(),
    ];
    let (obs, obs_why) = if o.skip_obs {
        (false, "--skip-obs".to_string())
    } else if lite {
        (
            false,
            "goatlite: a lite site has no observability host (ADR 1213)".to_string(),
        )
    } else if !gv_matches(&gv, &obs_flag, "true") {
        (
            false,
            format!("{obs_flag} is not true in group_vars/{group}/vars.yml"),
        )
    } else if !repo
        .join("ops/ansible/group_vars")
        .join(&obs_group)
        .is_dir()
    {
        (false, format!("{obs_flag}: true but no config surface at group_vars/{obs_group}/ (scaffold: standup-config-preflight.py {obs_group} --scaffold-plan)"))
    } else if inventory_hosts(repo, &[&obs_group], false).is_empty() {
        (
            false,
            format!("{obs_flag}: true but no host in inventory group [{obs_group}] yet"),
        )
    } else {
        (true, String::new())
    };
    if o.obs_only && !obs {
        return Err(goat_errors::coded(
            "GB-248",
            format!("--obs-only: no obs leg to run — {obs_why}"),
        )
        .into());
    }
    // Refuse here rather than at phase 2, after the core leg has started beside it.
    if obs {
        if let Some(missing) = obs_play_missing(repo) {
            return Err(goat_errors::coded(
                "GB-248",
                format!(
                    "{missing} Re-run with --skip-obs to stand up the site without its obs host."
                ),
            )
            .into());
        }
    }

    let profile = match o.profile {
        Some(p) => p.to_string(),
        None if lite => {
            if lite_internet_aws.is_some() {
                "internet".to_string()
            } else {
                "lan".to_string()
            }
        }
        None => {
            if gv_matches(&gv, "dashboard_cert_delivery_mode", "acme") {
                "internet".to_string()
            } else {
                "lan".to_string()
            }
        }
    };
    if profile != "lan" && profile != "internet" {
        return Err(goat_errors::coded(
            "GB-242",
            format!("bad --profile '{profile}' (want lan|internet)"),
        )
        .into());
    }
    let joiner = gv_matches(&gv, "goatnet_founder", "false");
    // The posture is asked only where it decides phase 11: a declared founder
    // that is not also declared a joiner. A posture that cannot answer plans
    // the person's step (fails closed).
    let founder = declares_founder(&gv, lite);
    let phase11_mint = !joiner
        && founder
        && crate::secrets::store_declared(repo).is_some_and(|st| phase11_mints(founder, &st));
    let join_founder_site = if joiner {
        gv_first(&gv, "join_founder_site")
    } else {
        String::new()
    };
    if joiner && join_founder_site.is_empty() {
        return Err(goat_errors::coded("GB-250", format!("group_vars/{group}/vars.yml declares goatnet_founder: false and no join_founder_site — a joiner must name the founder it takes its shared values from")).into());
    }
    let join_founder_group = if join_founder_site.is_empty() {
        String::new()
    } else {
        format!("{}_hosts", join_founder_site.replace('-', "_"))
    };
    let acl_site = if joiner {
        join_founder_site.clone()
    } else {
        site.clone()
    };
    // The ACL site names the token variable phase 12 reads (<SITE>_NB_API_TOKEN),
    // so a founder site that cannot make a variable name is refused here.
    let upper_acl = acl_site.replace('-', "_").to_uppercase();
    if !acl_site.is_empty()
        && !upper_acl
            .chars()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
    {
        // A joiner's ACL site is its founder's (join_founder_site); a founder's is itself.
        let source = if joiner {
            format!("join_founder_site {acl_site:?} in group_vars/{group}/vars.yml")
        } else {
            format!("the site {acl_site:?}")
        };
        return Err(goat_errors::coded("GB-263", format!("{source} is not a site id: phase 12 reads the token variable {upper_acl}_NB_API_TOKEN named after it, so it may hold only letters, digits, - and _")).into());
    }
    // A joining internet site serves the goatnet's mesh zone as its own
    // nameserver group (ADR 1235); a site with no zone to serve is refused
    // here, before any phase (GB-280).
    let mesh_dns = if joiner && profile == "internet" && !join_founder_site.is_empty() {
        Some(crate::joinnode::mesh_dns_values(
            repo,
            &gv,
            &site,
            &join_founder_site,
        )?)
    } else {
        None
    };
    let mesh_dns_hub = match &mesh_dns {
        Some(m) => match crate::joinnode::declared_hub(repo, &group) {
            Some((hub, hub_group)) => Some((
                hub.clone(),
                crate::joinnode::mesh_dns_at_hub(
                    repo,
                    &site,
                    &group,
                    &join_founder_group,
                    m,
                    &hub,
                    &hub_group,
                )?,
            )),
            None => None,
        },
        None => None,
    };
    let spock_peers = if joiner {
        spock_mirror_peers(&gv, &site, &join_founder_site)
    } else {
        Vec::new()
    };
    let mut s = Site {
        targets,
        obs_legs,
        mesh_dns,
        mesh_dns_hub,
        repo: repo.display().to_string(),
        group_vars_exists: repo.join("ops/ansible/group_vars").join(&group).is_dir(),
        owner_email,
        site,
        group,
        upper,
        obs_group,
        state_dir: crate::settings::expand_under(&crate::settings::state_dir(repo), &env.home),
        // A LAN goatlite reaches its one box directly at its inventory address and
        // declares no cloud, so no play needs AWS. with-aws defaults to
        // aws-vault whenever aws-vault is installed (ADR 1204), so without this
        // every play asked the operator's keychain, once per play. On the internet
        // profile the relay plays reach AWS (SSM, Secrets Manager), so it stays.
        ansible_pre: format!("OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES {}../scripts/with-aws {} -- ../scripts/ansible-preflight.sh",
                             // A grown goatlite declares the same as deploy.cloud: none.
                             if (lite || crate::settings::declares_no_cloud(repo)) && profile == "lan" { "GOAT_AWS_MODE=none " } else { "" }, sh_word(&aws)),
        inv: INV,
        profile,
        joiner,
        join_founder_site,
        join_founder_group,
        acl_site,
        mgmt_fqdn: mgmt_fqdn(&gv, lite_cfg.as_ref().and_then(|c| c.lite.as_ref())),
        acme_dns_provider: gv_first(&gv, "traefik_acme_dns_provider"),
        site_dns_zone: gv_first(&gv, "site_dns_zone"),
        spock_peers,
        intra_pair: gv_matches(&gv, "intra_site_pair", "true"),
        fenced: gv_matches(&gv, "dashboard_oauth2_proxy_enabled", "true") || gv_matches(&gv, "netbird_dashboard_split_enabled", "true"),
        obs,
        obs_why,
        lite,
        nb_token_available: false,
        phase11_mint,
    };
    // A LAN site pauses for the first login (phase 11) only while the bootstrap
    // NetBird token is not available under the declared posture (ADR 1204). A
    // joining site, on either profile, takes the founder's (ADR 1274), so its
    // pause waits on the founder's token, or its own where it holds one.
    s.nb_token_available = (s.profile == "lan" || s.joiner) && {
        let names = s.nb_token_names();
        let have = crate::secrets::available(repo, &names);
        names.iter().any(|n| have.contains(n))
    };
    Ok(s)
}

/// The postures phase 11's mint can store the bootstrap token under and read
/// it back from (ops/scripts/standup-bootstrap-token.py, ADR 1274).
const PHASE11_STORES: &[&str] = &["env-file", "sops", "git-crypt", "1password"];

/// Whether phase 11 is the run's own step: the site is declared a founder
/// ([`declares_founder`]; unset is not enough, the step itself refuses it,
/// GB-435) and the posture keeps a store copy (GB-436 otherwise).
fn phase11_mints(founder: bool, store: &str) -> bool {
    founder && PHASE11_STORES.contains(&store)
}

/// The management API's name (public_mgmt_fqdn). A goatlite whose group_vars phase 1
/// has not rendered yet gets the name the render writes, netbird.<zone>, the zone being
/// lite.internet.zone when it is grown to the internet, else lite.zone or <name>.lan
/// (ops/scripts/goatlite-render.py): the plan is made before phase 1, and phase 12 in
/// the same run reaches the API at this name.
fn mgmt_fqdn(gv: &Path, lite: Option<&config::Lite>) -> String {
    match lite {
        Some(l) if !gv.is_file() => {
            let zone = match &l.internet {
                Some(i) => i.zone.clone(),
                None => l
                    .zone
                    .clone()
                    .filter(|z| !z.trim().is_empty())
                    .unwrap_or_else(|| format!("{}.lan", l.name)),
            };
            format!(
                "netbird.{}",
                zone.trim().to_lowercase().trim_end_matches('.')
            )
        }
        _ => gv_first(gv, "public_mgmt_fqdn"),
    }
}

/// Whether the site is declared a founder: its group_vars say
/// `goatnet_founder: true`, or it is a goatlite whose group_vars phase 1 has not
/// rendered yet. The render writes `goatnet_founder: true` for every goatlite
/// (ops/scripts/goatlite-render.py), so the plan made before phase 1 is the plan
/// the run carries out.
fn declares_founder(gv: &Path, lite: bool) -> bool {
    gv_matches(gv, "goatnet_founder", "true") || (lite && !gv.is_file())
}

/// Phase 11's /etc/hosts step: the four names a dashboard sign-in resolves
/// under `<site>.<zone>` (the dashboard, the management API, Hydra as the
/// dashboard's AUTH_AUTHORITY, Kratos), on one line at the first host's mesh
/// address, which phase 8 records as mesh_ip_a. A site that declares no
/// site_dns_zone is told where it goes. ops/scripts/goat-standup.sh and
/// ops/scripts/standup-bootstrap-token.py print the same words.
fn dashboard_hosts_step(site: &str, group: &str, zone: &str) -> String {
    let names = dashboard_host_names(site, zone);
    format!("pin the four dashboard hosts in /etc/hosts as one line at the first host's mesh address (mesh_ip_a in group_vars/{group}/vars.yml): '<mesh_ip_a> {names}'")
}

/// The four names a dashboard sign-in resolves, space-separated: the
/// dashboard, the management API, Hydra (the dashboard's AUTH_AUTHORITY,
/// `https://oauth2.<site_id>.<site_dns_zone>/`) and Kratos, each under
/// `<site>.<zone>`; `<site_dns_zone>` where the site declares none.
/// join-node's sign-in step at a joining site prints the same names.
pub(crate) fn dashboard_host_names(site: &str, zone: &str) -> String {
    let z = if zone.is_empty() {
        "<site_dns_zone>"
    } else {
        zone
    };
    ["dashboard", "mgmt", "oauth2", "auth"]
        .map(|n| format!("{n}.{site}.{z}"))
        .join(" ")
}

/// Phase 11 on a joining site while the founder's token is not available: the
/// person stores the founder's token, never a first login or a mint here.
fn joiner_phase11_cmd(founder_token: &str, upper: &str, resume: &str) -> String {
    format!("a joining site takes the founder's bootstrap NetBird token (ADR 1274): NetBird's users and tokens replicate from the founder, so this site never logs in first and never mints one. Store {founder_token} under the declared secrets posture (goatbuilder secrets hint {founder_token} says where); the founder site's standup made it in its phase 11. Each later phase of this run reads it as {upper}_NB_API_TOKEN, in its own environment only. THEN resume: {resume} --from 12")
}

/// Phase 11 on a founder whose posture keeps a store copy (ADR 1274): the
/// bootstrap NetBird identity minted, stored, read back, then switched on, and
/// its token checked through the API.
fn phase11_mint_rows(
    r: &str,
    site: &str,
    g: &str,
    profile: &str,
    resume: &str,
    owner: &str,
) -> [Phase; 2] {
    [
        Phase { n: 11, kind: "T", label: "the bootstrap NetBird identity: made with the management image's own service-user commands, its token stored under the declared posture and read back before it is switched on (ADR 1274)".into(), cmd: format!("python3 '{r}/ops/scripts/standup-bootstrap-token.py' {site} --group {g} --profile {profile} --resume {} --owner {}", sh_quote(&format!("{resume} --from 12")), phase11_owner_word(owner)), stop_after: false },
        Phase { n: 11, kind: "GATE", label: "the bootstrap NetBird token authenticates as its service user".into(), cmd: format!("python3 '{r}/ops/scripts/netbird-service-identities.py' {site} --group {g} --live --only netbird-infra"), stop_after: false },
    ]
}

fn or_q(s: &str) -> &str {
    if s.is_empty() {
        "?"
    } else {
        s
    }
}

/// The plan, in the script's order. `resume` is how the operator re-enters
/// this verb (printed in the manual steps' instructions).
/// The playbook a phase runs for `site`: the site's own `<site>-<suffix>` when
/// it keeps one under ops/ansible, else the generic `site-<suffix>`.
/// The check that runs right before a site's own copy of a generic play,
/// as (label, command): that the copy was derived from the generic play as it
/// is now (`# derived-from: site-<suffix> sha256:<hex>`), or imports it
/// (ops/scripts/check-site-play-current.py, GB-362). None when the site keeps
/// no copy, so a site that runs the generic play gets no extra step.
pub(crate) fn site_play_gate(
    repo: &Path,
    r: &str,
    site: &str,
    suffix: &str,
) -> Option<(String, String)> {
    let own = format!("{site}-{suffix}");
    if !repo.join("ops/ansible").join(&own).is_file() {
        return None;
    }
    Some((
        format!("ops/ansible/{own} was derived from the current site-{suffix} (GB-362)"),
        format!(
            "python3 '{r}/ops/scripts/check-site-play-current.py' --repo '{r}' {site} {suffix}"
        ),
    ))
}

/// The site-bootstrap invocation for one site with site_id as a PLAY
/// variable: the site's own `<site>-bootstrap.yml` when it keeps one (it sets
/// site_id itself), else the generic wrapper `site-bootstrap-for.yml -e
/// bootstrap_site=<site>`. Never `site-bootstrap.yml -e site_id=<site>`: an
/// extra var sets site_id on every inventory host, so the Spock roles' walk
/// over the other sites' hostvars sees only this site and wires no peer.
pub(crate) fn bootstrap_play(repo: &Path, site: &str) -> String {
    let own = format!("{site}-bootstrap.yml");
    if repo.join("ops/ansible").join(&own).is_file() {
        own
    } else {
        format!("site-bootstrap-for.yml -e bootstrap_site={site}")
    }
}

pub(crate) fn site_play(repo: &Path, site: &str, suffix: &str) -> String {
    let own = format!("{site}-{suffix}");
    if repo.join("ops/ansible").join(&own).is_file() {
        own
    } else {
        format!("site-{suffix}")
    }
}

/// The site's group_vars declare where its hosts enrol: a `mesh_enrollment_url`
/// of https in any file of `group_vars/<group>/`, as mesh-enroll-host.yml reads it.
fn enrol_declared(repo: &Path, group: &str) -> bool {
    std::fs::read_dir(repo.join("ops/ansible/group_vars").join(group))
        .map(|d| {
            d.flatten().any(|e| {
                gv_value(&e.path(), "mesh_enrollment_url")
                    .is_some_and(|v| v.starts_with("https://"))
            })
        })
        .unwrap_or(false)
}

fn plan(repo: &Path, s: &Site, o: &Options, resume: &str) -> Vec<Event> {
    let r = &s.repo;
    let g = &s.group;
    let site = &s.site;
    let u = &s.upper;
    let oe = &s.owner_email;
    let pre = &s.ansible_pre;
    let inv = s.inv;
    let og = &s.obs_group;
    let p = |n: u32, kind: &'static str, label: String, cmd: String| {
        Event::Phase(Phase {
            n,
            kind,
            label,
            cmd,
            stop_after: false,
        })
    };
    // The founder-limited plays: the limit, and the check each runs first (GB-355).
    let fc = founder_check(g, site);
    let lim = FOUNDER_LIMIT;

    let rh = format!("{}_relay_health", site.replace('-', "_"));
    let obs_values = Values {
        site: site.clone(),
        group: og.clone(),
        founder: String::new(),
        kept: None,
    };
    let [leg_o1, leg_o2, leg_o3] = s
        .obs_legs
        .each_ref()
        .map(|plays| obs_values.command(plays, r, pre, inv, ""));
    // --bundle: the bundle's package mirror is each host's first apt source from
    // before the first package is installed (phase 2) until the run's last phase
    // removes it (docs/design/site-bundle.md section 5).
    let sources = |grp: &str| {
        o.bundle.map(|b| format!("{pre} {inv} standup-bundle-sources.yml -e target={grp} -e standup_bundle={} && ", sh_word(&b.display().to_string()))).unwrap_or_default()
    };
    let unsources = |grp: &str| {
        format!(
            "{pre} {inv} standup-bundle-sources.yml -e target={grp} -e standup_bundle_state=absent"
        )
    };
    let leg_o1 = if o.bundle.is_some() {
        format!("cd '{r}/ops/ansible' && {}{leg_o1}", sources(og))
    } else {
        leg_o1
    };
    let bundle_removed = |n: u32, grps: &[&String]| {
        p(n, "A", "the site bundle's package source removed from the hosts (each host's own apt sources, as before the run)".into(), format!("cd '{r}/ops/ansible' && {}", grps.iter().map(|grp| unsources(grp)).collect::<Vec<_>>().join(" && ")))
    };
    // The stack publishes on the host's mesh address (roles/obs-host), and
    // phase 8 enrols the site's core group only: on an internet site the stack
    // leg enrols the obs hosts first, where their group declares
    // mesh_enrollment_url, and phase 12 puts their peers in the INFRA group.
    let obs_declares =
        format!("grep -qsE '^[[:space:]]*mesh_enrollment_url:' group_vars/{og}/*.yml");
    let leg_o3 = if s.profile == "internet" {
        format!("cd '{r}/ops/ansible' && if {obs_declares}; then {pre} {inv} mesh-enroll-host.yml -e target={og} -e mesh_enroll_mint_group={g} -e mesh_ips_out={}; else echo 'group_vars/{og} declares no mesh_enrollment_url — the obs hosts are not enrolled on the mesh'; fi && {leg_o3}", sh_quote(&format!("{}/standup-{site}-obs-mesh-ips.json", s.state_dir)))
    } else {
        leg_o3
    };

    // The goatnet's mutation lock (ADR 1294): another holder's unexpired lock on
    // a goatnet this site's group belongs to stops the run here, before anything
    // changes; so does a lock that cannot be read.
    let lock_gate =
        format!("python3 '{r}/ops/scripts/goatnet-lock.py' --repo '{r}' check-groups {g}");
    let mut ev = Vec::new();
    if o.obs_only {
        ev.push(p(
            1,
            "GATE",
            "the goatnet's mutation lock is free or yours (ADR 1294)".into(),
            lock_gate.clone(),
        ));
        ev.push(p(
            2,
            "A",
            "[obs] observability host: baseline + LUKS".into(),
            leg_o1,
        ));
        ev.push(p(
            2,
            "A",
            "[obs] observability host: utility (Forgejo)".into(),
            leg_o2,
        ));
        ev.push(p(
            9,
            "A",
            "[obs] observability host: stack (Prometheus/Alertmanager/Grafana)".into(),
            leg_o3,
        ));
        if o.bundle.is_some() {
            ev.push(bundle_removed(9, &[og]));
        }
        return ev;
    }

    let obs_arg = if s.obs {
        format!("--obs {og}")
    } else {
        String::new()
    };
    if s.lite {
        // goatlite (ADR 1213 D3): the preset derives the file set the engines read
        // — inventory group, group_vars, cert manifest, pins row, door entry — into
        // the checkout FIRST, then the unchanged phases run over it.
        ev.push(p(1, "GATE", "goatlite: render the config surface from goatlite.yaml (idempotent; an edited file is reported, never overwritten)".into(), format!("python3 '{r}/ops/scripts/goatlite-render.py' --site {site}")));
        // Then the env-file store every later phase reads, created here rather than by
        // hand: it needs the rendered groups, and the phases after it load it (LP-007).
        // standup-phase-run runs these two lines without loading the store.
        ev.push(p(1, "GATE", "goatlite: create the local secrets store (strong random values; a value already there is kept)".into(), format!("python3 '{r}/ops/secrets/posture.py' init --if-env-file --env {site}")));
    }
    // goatlite is one box, one operator and no outside account: there is no
    // second holder to keep out, and its first run may not grow (goatlite-growth.md §1).
    if !s.lite {
        ev.push(p(
            1,
            "GATE",
            "the goatnet's mutation lock is free or yours (ADR 1294)".into(),
            lock_gate.clone(),
        ));
    }
    ev.push(p(
        1,
        "GATE",
        "config preflight (fail-closed)".into(),
        format!("python3 '{r}/ops/scripts/standup-config-preflight.py' {g} {obs_arg}"),
    ));
    // Up to the manual step only: phase 11 issues the service token phase 12
    // reads, so scanning all fourteen phases here refused every first run.
    ev.push(p(1, "GATE", "every input the phases before the manual step will reach is set (one static scan of the plays; changes nothing)".into(), format!("python3 '{r}/ops/scripts/standup-required-inputs.py' {site} --profile {} --to 11", s.profile)));
    ev.push(p(
        1,
        "GATE",
        format!(
            "the NetBird ACL for {} is declared, with no Default All->All (ADR 1185)",
            or_q(&s.acl_site)
        ),
        format!(
            "python3 '{r}/ops/scripts/netbird-policy-posture.py' {} --declared",
            sh_quote(&s.acl_site)
        ),
    ));
    // Every binary a later phase would compile on this machine, built here
    // with its time printed: a stand-up does not compile inside a phase.
    // A goatlite's first run has a step budget of its own and keeps its plays'
    // build-if-absent tasks; it gains no step here.
    if !s.lite {
        ev.push(p(1, "GATE", "controller builds: every binary a later phase would compile is built here, each timed (a current one costs nothing)".into(), format!("'{r}/ops/scripts/controller-builds.sh'")));
    }
    ev.push(p(
        1,
        "GATE",
        "establish the env-door (off-profile transport)".into(),
        format!("python3 '{r}/ops/scripts/generate-door-inventory.py' {site}"),
    ));
    let obs_grp = if s.obs { og.as_str() } else { "" };
    // What the preflight is told about this run: phase 2 still ahead (its sysctls,
    // presync and container engine are then "set by phase 2", not failures), and
    // the site's own disk-encryption declaration (goatlite's VM shape declares
    // luks_volumes_mgmt_host: [] — an unencrypted root is then the declared
    // exclusion). goat-standup.sh computes the same two from the same facts.
    let pending = if o.from <= 2 {
        " --baseline-pending"
    } else {
        ""
    };
    ev.push(p(1, "GATE", "host preflight (measure the targets; changes nothing)".into(), format!(
        "hosts=$(python3 '{r}/ops/scripts/inventory-hosts.py' {g} {obs_grp});    enc=$(grep -qE '^luks_volumes_mgmt_host:[[:space:]]*\\[\\]' '{r}/ops/ansible/group_vars/{g}/vars.yml' 2>/dev/null && echo '--disk-encryption declared-off');    if [ -z \"$hosts\" ]; then echo '    no hosts in inventory for {g} yet — nothing to measure (normal before phase 1)';    else python3 '{r}/ops/scripts/standup-host-preflight.py' $hosts $enc{pending}         --inventory '{r}/ops/ansible/inventory/mgmt-hosts.ini'         --inventory '{r}/ops/ansible/inventory/mgmt-hosts-mesh.ini'; fi")));
    // Each host is encrypted before the baseline installs Docker, so Docker's
    // data-root is created on the mounted encrypted LV: apt reaches the site
    // cache first (the baseline's own role, as a play of its own), then Tang
    // (each LUKS volume binds to its siblings' Tang), LUKS, and the baseline;
    // then LUKS again, because the baseline reboots a host whose upgrade asks
    // for it, which locks a volume that does not unlock at boot (passphrase or
    // FIDO2), and only the LUKS play reopens and mounts it.
    // A goatlite has no obs host, so no site cache, and its first run may not
    // grow (gate row G2): it skips the cache step.
    let cache = if s.lite {
        String::new()
    } else {
        format!("{pre} {inv} site-cache-client.yml -e target={g} && ")
    };
    ev.push(p(2, "A", "host baseline + LUKS (this site's nodes only)".into(), format!("cd '{r}/ops/ansible' && {}{cache}{pre} {inv} tang-server.yml -e target={g} && {pre} {inv} mgmt-host-luks.yml -e target={g} -e site_id={site} && {pre} {inv} mgmt-host-baseline.yml -e target={g} -e site_id={site} && {pre} {inv} mgmt-host-luks.yml -e target={g} -e site_id={site}", sources(g))));
    // A run that stops before a leg's phase starts no leg: `--to 1` runs the
    // gates and changes no host. A leg is joined only by a run that reaches
    // the phase that needs it.
    if s.obs && o.to >= 2 {
        ev.push(Event::LegStart {
            leg: "host",
            label: "observability host: baseline + LUKS, then utility (Forgejo)".into(),
            cmd: format!("{leg_o1} && {leg_o2}"),
            log: format!("{}/standup-{site}-obs-host.log", s.state_dir),
        });
    }
    // Every pinned image, pulled on the box in parallel with phases 3 and 4 and
    // joined before phase 5 (goatlite.md §11 measure 2). Only when phase 5 is in
    // range: a resume past it pulls inside its plays, as before.
    let pull = o.from <= 5 && o.to >= 5;
    if pull {
        ev.push(Event::PullStart {
            label: format!("every pinned image for {g}, pulled on its hosts in parallel (joined before phase 5)"),
            cmd: format!("cd '{r}/ops/ansible' && {pre} {inv} standup-image-pull.yml -e target={g}{}", o.bundle.map(|b| format!(" -e standup_bundle={}", sh_word(&b.display().to_string()))).unwrap_or_default()),
            log: format!("{}/standup-{site}-images.log", s.state_dir),
        });
    }
    // A joiner takes the values every site shares from its founder, with
    // join-node's step; minting its own would split the goatnet's NetBird
    // datastore key, replicator, Kratos cipher and Ory network id.
    match s.joiner_founder() {
        Some(founder) => {
            let (label, cmd) = crate::joinnode::joiner_site_secrets_step(r, site, founder);
            ev.push(p(3, "T", label, cmd));
        }
        None => ev.push(p(
            3,
            "T",
            "generate per-instance secrets".into(),
            format!("'{r}/ops/scripts/newsite-secrets.sh' {site}"),
        )),
    }
    // goatlite (goatlite.md §5 row 5): no CA root is handed out of band; phase 4
    // mints one when the manifest's root does not exist, then the leaves. A
    // joiner's leaves are signed by its founder's CA, so it never asks for one
    // (GB-588; mint-site-certs.sh refuses it too).
    let mint_ca = if s.lite && !s.joiner {
        " --mint-ca-if-missing"
    } else {
        ""
    };
    ev.push(p(
        4,
        "T",
        "mint leaf certs".into(),
        format!("'{r}/ops/scripts/mint-site-certs.sh' {site}{mint_ca}"),
    ));
    let state = crate::settings::state_dir(repo);
    let ca_key = sh_word(&format!("{state}/{site}-ca/ca.key.age"));
    let no_key = sh_quote(&format!("name_snapshot: no {state}/{site}-ca/ca.key.age — generate ran, SIGN manually with ops/enrollment/cmd/name-snapshot-sign"));
    let audit = sh_word(&crate::settings::ca_audit_log(repo));
    ev.push(p(4, "T", "name-fallback snapshot (generate + sign)".into(), format!(
        "if grep -qE 'name_snapshot_enabled:[[:space:]]*true' '{r}/ops/ansible/group_vars/{g}/vars.yml' 2>/dev/null; then      python3 '{r}/ops/dns/generate-mesh-hosts.py';      if [ -f {ca_key} ]; then        ( cd '{r}/ops/enrollment' && go run ./cmd/name-snapshot-sign --snapshot '{r}/ops/dns/{site}/name-snapshot.json' --root-key {ca_key} --age-identity ~/.config/age/keys.txt --audit-log {audit} );      else echo {no_key}; fi;    else echo 'name_snapshot_enabled not true for {g} — skipping (ADR 1082)'; fi")));

    let owner_arg = owner_word(oe);
    let ev_secrets = format!("-e bootstrap_owner_email={owner_arg} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}' -e 'netbird_encryption_key={{{{ lookup(\"env\", \"{u}_NB_ENCKEY\") }}}}' -e 'pgbackrest_cipher_pass={{{{ lookup(\"env\", \"{u}_BKP_KEY\") }}}}'");
    // A joiner's bootstrap carries site_id as a play variable (bootstrap_play):
    // as an extra var it would reach every host and the Spock roles would find
    // no peer. A founder keeps the plain form.
    let (sb, ev_bootstrap) = if s.joiner {
        (bootstrap_play(repo, site), ev_secrets.clone())
    } else {
        (
            "site-bootstrap.yml".to_string(),
            format!("-e site_id={site} {ev_secrets}"),
        )
    };
    let ev_p1 = if s.joiner {
        if s.intra_pair {
            format!("{ev_bootstrap} -e participates_in_spock=false")
        } else {
            format!("{ev_bootstrap} -e participates_in_spock=false -e has_durable_independent_state=true")
        }
    } else {
        ev_bootstrap.clone()
    };
    if pull {
        ev.push(Event::PullJoin { at: 5 });
    }
    // Phase 5 runs site-bootstrap's `stack` plays only. The account seed waits
    // for the netbird schema, which management-a writes only once it can reach
    // Hydra, so the seed and every play after it run in phase 6, after
    // ory-deploy. Any refusal here is a real one and fails the phase.
    ev.push(p(5, "A", "mgmt-stack (site-bootstrap up to the account seed; the seed needs Ory and runs in phase 6)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} {sb} {ev_p1} --skip-tags after-ory")));
    let internet = s.profile == "internet";
    if internet {
        // site-rathole-client.yml is the generic play; a site that keeps its
        // own <site>-rathole-client.yml gets that one instead.
        let rathole_play = site_play(repo, site, "rathole-client.yml");
        if s.joiner {
            // A joiner owns no relays: it shares its founder's fleet (ADR 1085),
            // so it connects to them from the founder's relay inventory.
            let jfs = &s.join_founder_site;
            ev.push(p(5, "T", format!("[joiner] generate the founder's ({}) relay inventory from terraform", or_q(jfs)), format!("{{ [ -n {q} ] || {{ echo 'joiner: join_founder_site not set in group_vars/{g}/vars.yml'; exit 1; }}; }} && '{r}/ops/ansible/inventory/generate-relays.sh' {w} {tf}", q = sh_quote(jfs), w = sh_word(jfs), tf = sh_word(&format!("terraform-{jfs}")))));
            ev.push(p(5, "A", format!("[joiner] relay-connect to the founder's ({}) relays (rathole-client, {rathole_play})", or_q(jfs)), format!("cd '{r}/ops/ansible' && {pre} -i {} {inv} {rathole_play} -e rathole_client_target={g}", sh_word(&format!("inventory/hosts-{jfs}.ini")))));
        } else {
            // The relay inventory first: phase 5's relay connection and phase 7's
            // relay tier both pass ansible the file this writes.
            ev.push(p(
                5,
                "T",
                "[internet] generate relay inventory from terraform".into(),
                format!("'{r}/ops/ansible/inventory/generate-relays.sh' {site} terraform-{site}"),
            ));
            ev.push(p(5, "A", format!("[internet] relay-connect (rathole-client, {rathole_play})"), format!("cd '{r}/ops/ansible' && {pre} -i inventory/hosts-{site}.ini {inv} {rathole_play} -e rathole_client_target={g}")));
        }
    }
    ev.push(p(6, "A", "ory (kratos/hydra/ui)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} ory-deploy.yml --limit {g} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}'")));
    let jfs = &s.join_founder_site;
    let jfg = &s.join_founder_group;
    // The founder a joiner joins, as one shell word each place it is used.
    let (jfs_q, jfg_q) = (sh_quote(jfs), sh_quote(jfg));
    if s.joiner {
        // site-seed-from-peer.yml is the generic play; a site that keeps its
        // own <site>-seed-from-peer.yml gets that one instead.
        let seed_play = site_play(repo, site, "seed-from-peer.yml");
        if let Some((label, cmd)) = site_play_gate(repo, r, site, "seed-from-peer.yml") {
            ev.push(p(6, "GATE", label, cmd));
        }
        ev.push(p(6, "A", format!("[joiner] seed-from-peer (pass 2 — data-only copy from founder {}; guarded)", or_q(jfs)), format!("cd '{r}/ops/ansible' && {{ [ -n {jfs_q} ] || {{ echo 'joiner: group_vars/{g}/vars.yml must set join_founder_site (the founder site-id to seed from)'; exit 1; }}; }} && {pre} {inv} {seed_play} -e site_id={site}")));
    }
    // The rest of site-bootstrap, now that Ory is up: the seed's schema wait is
    // bounded (netbird_schema_wait_seconds) and names its cause. A joiner's
    // pass 3 turns Spock on, which only the after-ory plays read, so it skips
    // the stack plays as a founder does (no_stack_play_reads_what_a_joiners_pass_3_changes).
    if s.joiner {
        // Ory (Phase 7D) is staged across both sides: see join-node phase 13.
        ev.push(p(6, "A", "[joiner] re-run site-bootstrap with Spock on (pass 3; Ory node + repset only; prints + saves the setup key)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} {sb} {ev_bootstrap} -e ory_spock_wire_subscriptions=false --skip-tags stack")));
    } else {
        ev.push(p(6, "A", "the rest of site-bootstrap: wait for the netbird schema, seed the account, print + save the setup key".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} {sb} {ev_bootstrap} --skip-tags stack")));
    }
    if s.joiner {
        ev.push(p(6, "A", format!("[joiner] founder-side mirror (spock-mesh-wire on {}, peer={site} only — both-direction subscriptions)", or_q(jfg)), format!("cd '{r}/ops/ansible' && {{ [ -n {jfg_q} ] || {{ echo 'joiner: join_founder_site not set in group_vars/{g}/vars.yml'; exit 1; }}; }} && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false}}'", sh_word(jfg))));
        // Island mode: every other peer the joiner names gets the same mirror,
        // since the joiner's wiring next asserts each one's reverse subscription.
        for peer in &s.spock_peers {
            let pg = format!("{}_hosts", peer.replace('-', "_"));
            ev.push(p(6, "A", format!("[joiner] peer-side mirror (spock-mesh-wire on {pg}, peer={site} only — both-direction subscriptions; inter_site_spock_peers in group_vars/{g}/vars.yml names it)"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false,\"spock_peer_owed_if_down\":true}}'", sh_word(&pg))));
        }
        ev.push(p(6, "A", "[joiner] the joiner's Spock wiring again, now that the founder's half exists (Ory subscription + history reconcile)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {g}")));
        // Drift-watch at each site wired here, each reading itself and every
        // peer site its own group_vars wire: the count SpockCeilingRefused
        // alerts on (ADR 1205 D10). As join-node phase 13.
        // A peer besides the founder that does not answer ends as owed, as its
        // mirror does (spock_peer_owed_if_down).
        let mut watched = vec![(jfg.to_string(), "")];
        watched.extend(s.spock_peers.iter().map(|p| {
            (
                format!("{}_hosts", p.replace('-', "_")),
                " -e spock_peer_owed_if_down=true",
            )
        }));
        watched.push((g.to_string(), ""));
        for (w, owed) in &watched {
            ev.push(p(6, "A", format!("[joiner] drift-watch on {w}, reading its own site and every peer site it wires (spock-drift-watch.yml)"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-drift-watch.yml --limit {}{owed}", sh_word(w))));
        }
    }
    if internet {
        // A joiner's certificate is under its founder's zone: the token is the
        // one its own group_vars declare as cloudflare_api_token, which
        // traefik-acme.yml reads when no -e names another.
        // An Azure DNS site's play reads the service principal from the
        // group's own env lookups, so the command passes no credential; the
        // `test -n` lets standup-phase-run name an empty client secret.
        if s.acme_dns_provider == "azure" {
            let need = if s.joiner {
                String::new()
            } else {
                format!("test -n \"$(printenv AZURE_DNS_CLIENT_SECRET_{u})\" && ")
            };
            ev.push(p(
                7,
                "A",
                "[internet] public TLS certificate (traefik-acme)".into(),
                format!("cd '{r}/ops/ansible' && {need}{pre} {inv} traefik-acme.yml -e target={g}"),
            ));
        } else {
            let cf = if s.joiner {
                String::new()
            } else {
                format!(
                    " -e 'cf_api_token={{{{ lookup(\"env\", \"CLOUDFLARE_API_TOKEN_{u}\") }}}}'"
                )
            };
            ev.push(p(
                7,
                "A",
                "[internet] public TLS certificate (traefik-acme)".into(),
                format!("cd '{r}/ops/ansible' && {pre} {inv} traefik-acme.yml -e target={g}{cf}"),
            ));
        }
    }
    if internet && !s.joiner {
        // The relay's renewal proof (a full ACME round trip, minutes) runs
        // beside phases 8 to 12 when the run reaches acceptance, which joins
        // it; a run that stops earlier keeps it inside the relay tier. A
        // resume from 8 to 12 proves it again from its first step: a run that
        // stopped in those phases took its proof with it.
        let renewal = o.from <= 12 && o.to >= 13;
        let later = if renewal && in_range(7, o) {
            " -e relay_renewal_proof_later=true"
        } else {
            ""
        };
        // The relay tier is goat-relay (goat-relay-colocated.yml: the goat-relay
        // data plane with its certbot deploy hook, coturn STUN, then rathole) on
        // the hosts of the relay inventory, through the alias that names them
        // goat_relay_hosts (ops/scripts/standup-relay-alias.sh: kept when the
        // overlay has one, refused over a goat_relay_hosts group the relay
        // inventory declares itself, written otherwise).
        let alias = sh_word(&format!("inventory/{site}-goat-relay-alias.ini"));
        let hosts = sh_word(&format!("inventory/hosts-{site}.ini"));
        ev.push(p(7, "T", format!("[internet] the relay hosts as goat_relay_hosts (inventory/{site}-goat-relay-alias.ini, kept when it exists)"), format!("'{r}/ops/scripts/standup-relay-alias.sh' {site}")));
        ev.push(p(7, "A", "[internet] relay tier (goat-relay + coturn + rathole + TLS renewal)".into(), format!("cd '{r}/ops/ansible' && {pre} -i {hosts} -i {alias} goat-relay-colocated.yml --skip-tags archive_load -e target=goat_relay_hosts -e deploy_coturn=true -e goat_relay_le_http01=true -e 'relay_secret={{{{ lookup(\"env\", \"{u}_RELAY_SECRET\") }}}}' -e 'cloudflare_api_token={{{{ lookup(\"env\", \"CLOUDFLARE_API_TOKEN_{u}\") }}}}'{later}")));
        if renewal {
            ev.push(Event::RenewalStart {
                label: "the relay's unattended TLS renewal proven (certbot --dry-run), beside the phases up to 12 (joined before phase 13)".into(),
                cmd: format!("cd '{r}/ops/ansible' && {pre} -i inventory/hosts-{site}.ini relay-renewal-proof.yml -e goat_relay_le_http01=true -e 'nb_relay_auth_secret={{{{ lookup(\"env\", \"{u}_RELAY_SECRET\") }}}}'"),
                log: format!("{}/standup-{site}-relay-renewal.log", s.state_dir),
            });
        }
    }
    if internet {
        if s.joiner {
            // The founder's relay inventory again: phase 5 wrote it, but a run
            // resumed from phase 6 or 7 on a fresh checkout does not hold it.
            ev.push(p(7, "T", format!("[joiner] generate the founder's ({}) relay inventory from terraform", or_q(jfs)), format!("{{ [ -n {jfs_q} ] || {{ echo 'joiner: join_founder_site not set in group_vars/{g}/vars.yml'; exit 1; }}; }} && '{r}/ops/ansible/inventory/generate-relays.sh' {w} {tf}", w = sh_word(jfs), tf = sh_word(&format!("terraform-{jfs}")))));
            ev.push(p(7, "A", format!("[joiner] wire {site} into the founder ({}) relay ingress + re-render", or_q(jfs)), format!("cd '{r}/ops/ansible' && {{ [ -n {jfs_q} ] || {{ echo 'joiner: join_founder_site not set in group_vars/{g}/vars.yml'; exit 1; }}; }} && {{ ls {hosts} >/dev/null 2>&1 || {{ echo {missing}; exit 1; }}; }} && {pre} -i {hosts} -i {alias} {inv} relay-ingress-add-site.yml -e target=goat_relay_hosts -e {founder} -e join_site={site}",
                hosts = sh_word(&format!("inventory/hosts-{jfs}.ini")),
                missing = sh_quote(&format!("founder relay inventory inventory/hosts-{jfs}.ini missing — generate it first: inventory/generate-relays.sh {jfs} terraform-{jfs}")),
                alias = sh_word(&format!("inventory/{jfs}-goat-relay-alias.ini")),
                founder = sh_word(&format!("founder_site={jfs}")))));
        }
        // Phase 8, scripted (goatbuilder-speed.md): enrol with a single-use key
        // against the declared mesh_enrollment_url, then record the mesh IPs and
        // re-mint the router pair. A host already enrolled mints nothing.
        let mesh_ips = format!("{}/standup-{site}-mesh-ips.json", s.state_dir);
        ev.push(p(8, "A", "[internet] mesh-enroll the hosts (a single-use key each, the declared enrolment URL)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} mesh-enroll-host.yml -e target={g} -e mesh_ips_out={}", sh_quote(&mesh_ips))));
        ev.push(p(8, "T", "[internet] record the mesh IPs (group_vars, mesh inventory, cert manifest) and re-mint the router cert".into(), format!("python3 '{r}/ops/scripts/standup-mesh-record.py' {site} --ips {}", sh_quote(&mesh_ips))));
        if !s.joiner {
            // The goatnet's own relay-health box (ADR 1058): a new goatnet's box
            // cannot enrol before the goatnet exists, so a founder enrols it here
            // and records its mesh address.
            let rh_ips = sh_quote(&format!(
                "{}/standup-{site}-relay-health-mesh-ips.json",
                s.state_dir
            ));
            ev.push(p(8, "A", "[internet] mesh-enroll the goatnet's relay-health box (only where the goatnet declares one)".into(), format!("cd '{r}/ops/ansible' && if [ -f inventory/{site}-relay-health.ini ]; then {pre} {inv} -i inventory/{site}-relay-health.ini mesh-enroll-host.yml -e target={rh} -e mesh_enroll_mint_group={g} -e mesh_ips_out={rh_ips} ; else echo 'no inventory/{site}-relay-health.ini — this goatnet declares no relay-health box; skipping'; fi")));
            ev.push(p(8, "T", "[internet] record the relay-health box's mesh address (its inventory line, relay_health_mesh_ip)".into(), format!("if [ -f '{r}/ops/ansible/inventory/{site}-relay-health.ini' ]; then python3 '{r}/ops/scripts/standup-relay-health-record.py' {site} --ips {rh_ips} ; else echo 'no relay-health box declared; nothing to record'; fi")));
        }
    }
    // A joiner turns signal federation on here, after its Spock wiring (phase 6)
    // and its mesh enrolment (phase 8), with join-node phase 13's own rows
    // (signal-federation-pair.md): the gate first, the delivery proof last.
    if s.joiner {
        let gv = repo.join("ops/ansible/group_vars").join(g).join("vars.yml");
        let (rows, _) = crate::joinnode::signal_federation_rows(repo, r, &gv, site, jfs, pre, inv);
        ev.extend(
            rows.into_iter()
                .map(|(kind, label, cmd)| p(9, kind, label, cmd)),
        );
    }
    // The portal comes in phase 12, so a fresh site has no slot fragment here.
    // The play then renders without one only when no holder can be cut off
    // (ops/ansible/tasks/zenoh-slot-fragment-first-render.yml); otherwise the
    // role's refusal stands.
    ev.push(p(9, "A", "zenoh router".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} zenoh-deploy.yml -e target={g} -e zenoh_slot_fragment_bootstrap_if_unassigned=true")));
    let spire_label = if s.joiner {
        "SPIRE server on this site (workload identity)"
    } else {
        "SPIRE server on this site, the founder (workload identity)"
    };
    ev.push(p(9, "A", spire_label.into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} spire-deploy.yml -e target={g} -l {lim} -e spire_enabled=true -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}'")));
    if s.obs && o.to >= 9 {
        ev.push(Event::LegStart { leg: "stack", label: "observability host: stack (Prometheus/Alertmanager/Grafana) — needs obs_scrape_targets".into(), cmd: leg_o3, log: format!("{}/standup-{site}-obs-stack.log", s.state_dir) });
    }
    if !internet {
        ev.push(p(10, "A", "[lan] LAN service surface (dashboard + DNS + TLS routes + STUN)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} site-services.yml --tags lan-dns,traefik,stun -e target={g} -e site_id={site} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}' -e 'netbird_encryption_key={{{{ lookup(\"env\", \"{u}_NB_ENCKEY\") }}}}'")));
        ev.push(p(10, "A", "[lan] TLS routes for the mgmt stack (file certs)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} lan-traefik-routes.yml -e target={g} -e site_id={site}")));
        ev.push(p(10, "A", "[lan] dashboard".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} dashboard-deploy.yml -e site_id={site}")));
        // The dashboard's fences (dashboard-fence-deploy.yml), only where the
        // site's group_vars turn one on: Traefik already sends the dashboard
        // through the everyday fence when dashboard_oauth2_proxy_enabled is
        // set, and a site without either switch (a goatlite) gets no step.
        if s.fenced {
            ev.push(p(10, "A", "[lan] fences in front of the dashboard (each only where its switch is on: dashboard_oauth2_proxy_enabled, netbird_dashboard_split_enabled)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} dashboard-fence-deploy.yml -e target={g}")));
        }
        // Phase 11 on a LAN site (goatlite.md §5 row 6): on a declared founder
        // whose posture keeps a store copy, the run makes the bootstrap identity
        // itself (ADR 1274). Elsewhere, the same first login and bootstrap token
        // the internet branch pauses for, printed only while the token is not
        // yet available under the declared posture.
        if s.phase11_mint {
            ev.extend(phase11_mint_rows(r, site, g, &s.profile, resume, oe).map(Event::Phase));
        } else if !s.nb_token_available {
            if let Some(f) = s.founder_var("NB_API_TOKEN") {
                ev.push(p(
                    11,
                    "MANUAL",
                    "[joiner] the founder's bootstrap NetBird token".into(),
                    joiner_phase11_cmd(&f, &s.upper, resume),
                ));
            } else {
                ev.push(p(11, "MANUAL", "[lan] first login, admin-promote, the bootstrap NetBird token".into(), format!("handbook §'Phase 11' has the exact block; on a LAN site the dashboard is the dashboard.* name under this site's zone (site_dns_zone in group_vars/{g}/vars.yml), resolved by the host's LAN CoreDNS: point the laptop's DNS at the host or pin the names in /etc/hosts. Read the one-time password from /opt/mgmt-host/.bootstrap-passwords/{oe}.txt on the host, log in; re-run the phase-10 LAN service line ONCE (promotes you to admin — the UI 403s until then); create service user svc-{site}-netbird-infra (Team > Service Users, role admin), create its token, and store it as {u}_NB_API_TOKEN under the declared secrets posture (goatbuilder secrets hint {u}_NB_API_TOKEN says where). THEN resume: {resume} --from 12")));
            }
        }
    } else {
        ev.push(p(10, "A", "[internet] dashboard".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} dashboard-deploy.yml -e site_id={site}")));
        let oidc_play = site_play(repo, site, "oidc-clients.yml");
        ev.push(p(
            10,
            "A",
            format!("[internet] register OIDC clients ({oidc_play})"),
            format!("cd '{r}/ops/ansible' && {pre} {inv} {oidc_play} -e target={g}"),
        ));
        if s.fenced {
            ev.push(p(10, "A", "[internet] fences in front of the dashboard (each only where its switch is on: dashboard_oauth2_proxy_enabled, netbird_dashboard_split_enabled)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} dashboard-fence-deploy.yml -e target={g}")));
        }
        if s.phase11_mint {
            ev.extend(phase11_mint_rows(r, site, g, &s.profile, resume, oe).map(Event::Phase));
        } else if let Some(f) = s.founder_var("NB_API_TOKEN") {
            // A joining internet site takes the founder's token too (ADR 1274).
            if !s.nb_token_available {
                ev.push(p(
                    11,
                    "MANUAL",
                    "[joiner] the founder's bootstrap NetBird token".into(),
                    joiner_phase11_cmd(&f, &s.upper, resume),
                ));
            }
        } else {
            ev.push(p(11, "MANUAL", "[internet] first login, admin-promote, the bootstrap NetBird token".into(), format!("handbook §'Phase 11' has the exact block. In short: enroll YOUR laptop (netbird up), {}, read the one-time password from /opt/mgmt-host/.bootstrap-passwords/{oe}.txt, log in; re-run the phase-10 dashboard-deploy line ONCE (promotes you to admin — the UI 403s until then); create service user svc-{site}-netbird-infra (Team > Service Users, role admin), create its token, add 'export {u}_NB_API_TOKEN=<token>' to .envrc.local.d/30-site-services.envrc and store it in 1Password as {site}-netbird / api_token. THEN resume: {resume} --from 12", dashboard_hosts_step(site, g, &s.site_dns_zone))));
        }
    }
    let fqdn = &s.mgmt_fqdn;
    if !s.joiner {
        // One ansible-playbook run of the two plays, in order: groups, then the
        // cutover in enforce mode, which creates every declared policy before it
        // applies the Default-policy action (goatlite.md §11 measure 3).
        // This play runs on this machine, not through ansible-preflight, so the
        // goatnet lock is checked in front of it (ADR 1294); a goatlite has none.
        let lock_first = if s.lite {
            String::new()
        } else {
            format!("{lock_gate} && ")
        };
        ev.push(p(12, "A", "declared NetBird ACL: groups, then policies, then enforce (one play run)".into(), format!("{lock_first}cd '{r}/ops/ansible' && ansible-playbook -i localhost, --connection local netbird-acl-bootstrap.yml netbird-acl-cutover.yml -e target_site={site} -e mode=enforce -e confirm_cutover=YES -e netbird_mgmt_url={}", sh_word(&format!("https://{fqdn}")))));
    }
    // join-node phase 10 mints a new node's key with the groups the founder's own
    // peer holds, and the ACL step makes the groups with no peers: the site's
    // own hosts go in its INFRA group here. A LAN site has no phase 8, so its
    // hosts are enrolled first. Both only where the site declares where its
    // hosts enrol (mesh_enrollment_url); a goatlite declares none.
    if !s.joiner && enrol_declared(repo, g) {
        if !internet {
            let mesh_ips = format!("{}/standup-{site}-mesh-ips.json", s.state_dir);
            ev.push(p(12, "A", "[lan] enrol the site's own hosts on its mesh (a single-use key each; a LAN site has no phase 8)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} mesh-enroll-host.yml -e target={g} -e mesh_ips_out={}", sh_quote(&mesh_ips))));
        }
        ev.push(p(12, "A", "the site's own hosts' peers in its INFRA group (join-node mints a new node's key with the founder peer's groups)".into(), format!("cd '{r}/ops/ansible' && {pre} -i localhost, {inv} netbird-infra-peers.yml -e target_site={site} -e site_group={g} -e netbird_mgmt_url={url}{obs_infra}{rh_infra}", url = sh_word(&format!("https://{fqdn}")), obs_infra = if s.obs && s.profile == "internet" { format!(" && if {obs_declares}; then {pre} -i localhost, {inv} netbird-infra-peers.yml -e target_site={site} -e site_group={og} -e netbird_mgmt_url={}; fi", sh_word(&format!("https://{fqdn}"))) } else { String::new() }, rh_infra = if s.profile == "internet" && !s.joiner { format!(" && if [ -f inventory/{site}-relay-health.ini ]; then {pre} -i localhost, {inv} -i inventory/{site}-relay-health.ini netbird-infra-peers.yml -e target_site={site} -e site_group={rh} -e netbird_mgmt_url={}; fi", sh_word(&format!("https://{fqdn}"))) } else { String::new() })));
    }
    let acl_upper = s.acl_site.replace('-', "_").to_uppercase();
    ev.push(p(
        12,
        "GATE",
        format!(
            "the live NetBird account holds only the declared ACL for {}, and no All-group rule",
            s.acl_site
        ),
        format!(
            "python3 '{r}/ops/scripts/netbird-policy-posture.py' {} --url {} --token-env {}",
            sh_quote(&s.acl_site),
            sh_word(&format!("https://{fqdn}")),
            sh_word(&format!("{acl_upper}_NB_API_TOKEN"))
        ),
    ));
    ev.push(p(
        12,
        "T",
        "mint the NetBird service identities this goatnet needs (creates only what is missing)"
            .into(),
        format!(
            "python3 '{r}/ops/scripts/netbird-service-identities.py' {site} --group {g} --mint"
        ),
    ));
    ev.push(p(
        12,
        "GATE",
        "every required NetBird service identity is present and verified".into(),
        format!(
            "python3 '{r}/ops/scripts/netbird-service-identities.py' {site} --group {g} --live"
        ),
    ));
    // With phase 11 automated nobody signs in during the standup: a person in
    // the Ory admin group who signs in afterwards (a goatlite's admin is) is
    // promoted by the existing reconcile timer (ADR 1274), installed here.
    if s.phase11_mint {
        ev.push(p(12, "A", "the dashboard's admin reconcile: a person in the Ory admin group (PLATFORM-ADMIN) who signs in becomes a NetBird admin (the netbird-admin-reconcile timer, installed and run once; ADR 1274)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} netbird-admin-reconcile.yml -e target={g}")));
    }
    // The founder alone holds the NetBird store the play writes: a node join-node
    // added to the site's own group has no postgres-a, and the play failed there.
    if !s.joiner {
        ev.push(p(12, "A", "netbird account baseline (mesh-DNS nameserver group; no policy)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} goat-netbird-account-init.yml --limit {lim}")));
    }
    if internet {
        match (&s.mesh_dns, &s.mesh_dns_hub) {
            // A joining site's replica of the goatnet's zone, as its own
            // nameserver group, written through the founder's management.
            // On a goatnet that names a hub, only the hub creates a nameserver
            // group (class 5, GB-560): the site's run deploys the replica and
            // writes no NetBird object, and the group is written by the play's
            // NetBird part run on the hub's group, as join-node does.
            (Some(m), Some((hub, h))) => {
                ev.push(p(12, "GATE", format!("[internet, joiner] the hub's management API token ({}) resolves, before the site changes; the play asserts it on every run", h.token), crate::joinnode::mesh_dns_token_gate(r, &h.token)));
                ev.push(p(12, "A", format!("[internet, joiner] mesh CoreDNS: a replica of the goatnet's zone ({}, ops/dns/{}/mesh-hosts); it writes no NetBird object: the site's nameserver group is written at the goatnet's hub, next", m.zone, m.dir), format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml --limit {g} -e mesh_dns_zone_dir_name={} -e mesh_coredns_smoke_test_name={} -e netbird_api_token_envvar={} -e mesh_dns_register_group=false", sh_word(&m.dir), sh_word(&m.first_name), sh_word(&h.token))));
                ev.push(p(12, "A", format!("[internet, joiner] the site's own nameserver group {}, its replica first and {jfs}'s second, written at the goatnet's hub ({hub}, {}; goat-coredns.yml's NetBird part, whose class-5 check judges the hub)", m.group_name, h.group), crate::joinnode::mesh_dns_hub_cmd(r, pre, inv, m, h, &format!("{{{{ groups[\\\"{g}\\\"][0] }}}}"), &format!("groups[\\\"{g}\\\"][0]"))));
            }
            (Some(m), None) => {
                ev.push(p(12, "GATE", format!("[internet, joiner] the founder's management API token ({}) resolves, before anything registers the site's nameserver group", m.token), crate::joinnode::mesh_dns_token_gate(r, &m.token)));
                ev.push(p(12, "A", format!("[internet, joiner] mesh CoreDNS: a replica of the goatnet's zone ({}, ops/dns/{}/mesh-hosts), as the site's own nameserver group {}, this replica first and {jfs}'s second, written through {jfs}'s management (ADR 1235)", m.zone, m.dir, m.group_name), format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml --limit {g} -e mesh_dns_zone_dir_name={} -e mesh_coredns_smoke_test_name={} -e netbird_nameserver_group_name={} -e netbird_api={} -e netbird_api_token_envvar={} -e mesh_dns_peer_replica_group={}", sh_word(&m.dir), sh_word(&m.first_name), sh_word(&m.group_name), sh_word(&m.api), sh_word(&m.token), sh_word(&m.peer_group))));
            }
            (None, _) => ev.push(p(12, "A", "[internet] mesh CoreDNS (only if this site has a mesh zone)".into(), format!("cd '{r}' && python3 ops/dns/generate-mesh-hosts.py && {{ if [ -f ops/dns/{site}/mesh-hosts ]; then cd ops/ansible && {pre} {inv} goat-coredns.yml --limit {g}; else echo '    no ops/dns/{site}/mesh-hosts — this site declares no mesh zone; skipping mesh CoreDNS'; fi; }}"))),
        }
    }
    // The admin surfaces through the pins, as phase 14 plans a type's services:
    // a component the site's member of a fleet-pins.yaml goatnet declares absent
    // runs no play here. A goatlite's sidecar marks a component with no fleet
    // value absent while its group_vars pin the image, so it is not read here.
    let pins = crate::pins::load_table(&repo.join("ops/pins/fleet-pins.yaml")).ok();
    let absent = |c: &str| {
        pins.as_ref()
            .and_then(|t| crate::pins::declared_absent(t, c, g).filter(|gn| !t.lite.contains(gn)))
            .map(|_| format!("SKIPPED — ops/pins/fleet-pins.yaml declares {c} absent on {g}"))
    };
    let portal_absent = absent("portal");
    let row12 = |ev: &mut Vec<Event>, label: &str, skip: Option<String>, cmd: String| match skip {
        Some(why) => {
            if in_range(12, o) {
                ev.push(Event::Skip {
                    n: 12,
                    kind: "A",
                    label: label.to_string(),
                    lines: vec![why],
                });
            }
        }
        None => ev.push(p(12, "A", label.to_string(), cmd)),
    };
    row12(&mut ev, "portal (registry, certificate minting, grant rows)", portal_absent.clone(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} portal-deploy.yml -e target={g} -l {lim} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}'"));
    if s.obs && o.to >= 12 {
        ev.push(Event::LegJoin {
            leg: "host",
            at: 12,
        });
    }
    // The bot lives on the goatnet's Forgejo, which goatcore does not deploy: a
    // goatnet that declares no pub/sub state forge skips the mint and goes on.
    let forge = repo
        .join(format!("ops/ansible/group_vars/{g}/pubsub-state.yml"))
        .is_file();
    if s.obs && !forge && in_range(12, o) {
        ev.push(Event::Skip { n: 12, kind: "T", label: "mint the pubsub-state mirror bot on the obs host's Forgejo (once; skipped when FORGEJO_PUBSUB_TOKEN is set)".into(), lines: vec![
            format!("SKIPPED — no group_vars/{g}/pubsub-state.yml: this goatnet declares no Forgejo for the pub/sub state mirror"),
            "goatcore ships no Forgejo role; to turn the mirror on, run a Forgejo for this goatnet and declare it (ops/ansible/roles/pubsub-state-repo/README.md)".into()] });
    }
    if s.obs && forge {
        let obs_ssh = sh_quote(
            &inventory_hosts(repo, &[og], true)
                .into_iter()
                .next()
                .unwrap_or_default(),
        );
        ev.push(Event::Phase(Phase { n: 12, kind: "T", label: "mint the pubsub-state mirror bot on the obs host's Forgejo (once; skipped when FORGEJO_PUBSUB_TOKEN is set)".into(), cmd: format!("if [ -n \"${{FORGEJO_PUBSUB_TOKEN:-}}\" ]; then echo '    FORGEJO_PUBSUB_TOKEN already set — bot minted; skipping';    else '{r}/ops/scripts/forgejo-mint-pubsub-bot.sh' {obs_ssh}      && eval \"$('{r}/ops/scripts/envrc-var.sh' FORGEJO_PUBSUB_TOKEN)\"      && '{r}/ops/scripts/standup-keep-secret' FORGEJO_PUBSUB_TOKEN      && echo '    token loaded from the operator envrc; the run continues'; fi"), stop_after: true }));
    }
    ev.push(p(12, "GATE", "every input the phases after the manual step will reach is set (the NetBird service token phase 11 issues)".into(), format!("python3 '{r}/ops/scripts/standup-required-inputs.py' {site} --profile {} --from 12", s.profile)));
    ev.push(p(12, "A", "pubsub-state Repl mirror (Block 86)".into(), format!("cd '{r}/ops/ansible' && if ls group_vars/{g}/pubsub-state.yml >/dev/null 2>&1; then {pre} {inv} pubsub-state-mirror-deploy.yml -e target={g}; else echo 'no group_vars/{g}/pubsub-state.yml — the pub/sub state mirror is not configured for this goatnet; skipping. It needs a Forgejo you run for this goatnet (goatcore ships no Forgejo role): see ops/ansible/roles/pubsub-state-repo/README.md, then re-run --from 12'; fi")));
    row12(&mut ev, "onboarding intake front desk (public, ADR 1062 stage 1)", portal_absent.map(|w| format!("{w}, and the intake forwards to that portal")), format!("cd '{r}/ops/ansible' && {pre} {inv} onboard-intake-deploy.yml -e target={g} -e site_id={site}"));
    row12(&mut ev, "onboard-runner (auto-mint on approval, ADR 1062 stage 3)", absent("onboard-runner"), format!("cd '{r}/ops/ansible' && {pre} {inv} onboard-runner-deploy.yml -e target={g} -e site_id={site}"));
    row12(&mut ev, "grant-keyd (encryption key distribution)", absent("grant-keyd"), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} grant-keyd-deploy.yml -e target={g} -l {lim}"));
    // The site services site-services.yml imports that no earlier phase runs,
    // as goat-standup.sh: each only when a file of the site's group_vars sets its flag, on
    // the founder mgmt host, and a failed play fails the step. Not on a
    // goatlite: its first run does not grow (goatlite-growth.md §8).
    if !s.lite {
        row12(&mut ev, "id-admin console (single-homed admin surface; opt-in via id_admin_console_enabled)", absent("id-admin-console"), format!("cd '{r}/ops/ansible' && if grep -qE '^[[:space:]]*id_admin_console_enabled:[[:space:]]*.?(true|True|TRUE|yes|Yes|YES|on|On|ON|1).?[[:space:]]*(#.*)?$' group_vars/{g}/*.yml 2>/dev/null; then {fc} && {pre} {inv} id-admin-console-deploy.yml -e target={g} -l {lim}; else echo 'id_admin_console_enabled not true for {g} — console not requested, skipping'; fi"));
        row12(&mut ev, "isitup status page (opt-in via isitup_enabled)", absent("isitup"), format!("cd '{r}/ops/ansible' && if grep -qE '^[[:space:]]*isitup_enabled:[[:space:]]*.?(true|True|TRUE|yes|Yes|YES|on|On|ON|1).?[[:space:]]*(#.*)?$' group_vars/{g}/*.yml 2>/dev/null; then {fc} && {pre} {inv} isitup-deploy.yml -e target={g} -l {lim}; else echo 'isitup_enabled not true for {g} — status page not requested, skipping'; fi"));
    }
    ev.push(p(12, "A", "notional pub/sub (synthetic vendors — opt-in via synth_vendors_enabled)".into(), format!("cd '{r}/ops/ansible' && {{ [ ! -e group_vars/{g}/synth-vendors.yml ] || [ -r group_vars/{g}/synth-vendors.yml ] || {{ echo 'cannot read group_vars/{g}/synth-vendors.yml' >&2; false; }}; }} && if grep -qE '^[[:space:]]*synth_vendors_enabled:[[:space:]]*.?(true|True|TRUE|yes|Yes|YES|on|On|ON|1).?[[:space:]]*(#.*)?$' group_vars/{g}/synth-vendors.yml 2>/dev/null && grep -qsE '^[[:space:]]*portal_identity_model:[[:space:]]*.?per-uuid-slot-pool.?[[:space:]]*(#.*)?$' group_vars/{g}/*.yml; then {pre} {inv} zenoh-synth-vendors-slot-pool-deploy.yml -e target={g}; else echo 'synth_vendors_enabled not true for {g}, or its portal_identity_model is not per-uuid-slot-pool (the slot-pool synth play onboards into a slot pool only, and a per-vendor goatnet runs its synth path by hand) — skipping'; fi")));
    if internet && !s.joiner {
        ev.push(p(12, "A", "[internet] dead-man watcher on the goatnet's relay-health box (only where its group declares deadman_watch_enabled)".into(), format!("cd '{r}/ops/ansible' && if [ -f inventory/{site}-relay-health.ini ]; then {pre} -i inventory/{site}-relay-health.ini deadman-watch-deploy.yml -e target={rh}; else echo 'no inventory/{site}-relay-health.ini — this goatnet declares no relay-health box; skipping'; fi")));
    }
    if !s.lite || o.check {
        ev.push(p(12, "T", "the acceptance probe identity on the first management machine (only where the goatnet declares assay_probe_enabled)".into(), assay_probe_identity_cmd(r, site, g)));
    }
    if s.obs && o.to >= 13 {
        ev.push(Event::LegJoin {
            leg: "stack",
            at: 13,
        });
    }
    if ev.iter().any(|e| matches!(e, Event::RenewalStart { .. })) {
        ev.push(Event::RenewalJoin { at: 13 });
    }
    // The site's declared end state (ADR 1206) goes with the values: a row whose
    // `requires` names only services the site declares absent reads N/A, so a
    // one-box goatnet is graded against what it declares, not against the fleet.
    let sd = &s.state_dir;
    // On a goatlite the acceptance phase is off by default (goatlite.md §11
    // measure 4): `--check` runs it here, `goatbuilder assay <site>` at any time.
    let acceptance = "acceptance suite (values derived from config; all applicable rows green)";
    if s.lite && !o.check {
        if in_range(13, o) {
            ev.push(Event::Skip { n: 13, kind: "GATE", label: acceptance.into(), lines: vec![
                "SKIPPED — goatlite (ADR 1213): the acceptance phase is off by default; --check runs it in the standup".into(),
                format!("run it on its own at any time: goatbuilder assay {site}")] });
        }
    } else {
        ev.push(p(
            13,
            "GATE",
            acceptance.into(),
            crate::assay::phase13(Path::new(r), site, sd).phase_line(),
        ));
    }

    // Phase 14 — the two rescue classes (ADR 1183): declared-but-not-inventoried is a
    // real state and prints its reason outside the phase gate, as the script does.
    let gv = repo.join("ops/ansible/group_vars").join(g).join("vars.yml");
    for (t, keys) in s.targets.phase_14() {
        let values = Values::new(t, site, &s.join_founder_site).sourced(repo, t);
        let rgroup = &values.group;
        let flag = &keys.declared_by;
        // The label of the first entry for this kind of site; a type with none
        // for it says so, rather than building nothing in silence.
        let applying: Vec<_> = t.phases.iter().filter(|e| e.applies(s.joiner)).collect();
        let label = applying
            .iter()
            .copied()
            .chain(t.phases.iter())
            .find(|e| e.label.is_some())
            .map(|e| e.text(&values))
            .unwrap_or_default();
        let declared = gv_value(&gv, flag).unwrap_or_default();
        if declared != "True" && declared != "true" {
            let why = keys
                .absent_reason
                .as_ref()
                .and_then(|k| gv_value(&gv, k))
                .filter(|w| !w.is_empty())
                .unwrap_or_else(|| {
                    "(none recorded — the phase-1 config gate refuses this; ADR 1183)".to_string()
                });
            ev.push(Event::Skip {
                n: 14,
                kind: "A",
                label,
                lines: vec![
                    format!("SKIPPED — {flag} is not true in group_vars/{g}/vars.yml"),
                    format!("declared reason: {why}"),
                ],
            });
            continue;
        }
        if inventory_hosts(repo, &[rgroup], false).is_empty() {
            ev.push(Event::Skip { n: 14, kind: "A", label, lines: vec![format!("SKIPPED — {flag}: true but no host in inventory group [{rgroup}] yet."), "Declared and not yet built is a real state; add the host when the box arrives.".to_string()] });
            continue;
        }
        // The type's own inventory after the base and before the transport's
        // override, as join-node passes it: the override is loaded last, so the
        // machine is reached by it (and its family read in that order).
        let typed = t.inventory_arg(repo, site);
        let inv_type = match inv.strip_suffix(" -i inventory/mgmt-hosts-mesh.ini") {
            Some(base) => format!("{base}{typed} -i inventory/mgmt-hosts-mesh.ini"),
            None => format!("{inv} {}", typed.trim_start()),
        };
        if applying.is_empty() {
            let kind = if s.joiner { "joiner" } else { "founder" };
            ev.push(Event::Skip { n: 14, kind: "A", label, lines: vec![format!("SKIPPED — no phase entry of the type {} is for a {kind} site (each names the other with when:)", t.name)] });
            continue;
        }
        for e in applying {
            if let Some(b) = &e.builtin {
                // A built-in standup may name is join-node's alone.
                ev.push(Event::Skip { n: 14, kind: "A", label: format!("[{}] the built-in step {b}", t.name), lines: vec![format!("SKIPPED — join-node runs {b} when it finishes the machine; standup builds the type's plays only")] });
                continue;
            }
            match &e.skip {
                Some(reason) => ev.push(Event::Skip {
                    n: 14,
                    kind: "A",
                    label: e.text(&values),
                    lines: vec![format!("SKIPPED — {}", values.render(reason))],
                }),
                None => ev.push(p(
                    14,
                    "A",
                    e.text(&values),
                    values.command(&e.plays, r, pre, &inv_type, ""),
                )),
            }
        }
        // The services its type lists, through deploy itself, on the type's
        // machines at this site (check_targets refused any it cannot have).
        for c in &t.services {
            let label = format!("[{}] service {c}", t.name);
            match crate::services::on(repo, &t.name, c, o.env, rgroup) {
                Ok(crate::services::Service::Absent) => ev.push(Event::Skip {
                    n: 14,
                    kind: "A",
                    label,
                    lines: vec![format!(
                        "SKIPPED — ops/pins/fleet-pins.yaml declares {c} absent on {rgroup}"
                    )],
                }),
                Ok(crate::services::Service::Pinned(pin)) => {
                    let (cmd, unacked) = crate::services::deploy_command(
                        repo,
                        r,
                        "standup",
                        c,
                        &crate::services::Onto {
                            goatnet: o.env,
                            group: rgroup,
                            node: None,
                        },
                        o.ack,
                    );
                    let note = if unacked.is_some() {
                        " (its rollout needs --ack: a run refuses before phase 1 without it)"
                    } else {
                        ""
                    };
                    ev.push(p(14, "A", format!("{label}: {pin}, deployed to {rgroup} and read back from its ledger{note}"), cmd));
                }
                Err(e) => ev.push(Event::Skip {
                    n: 14,
                    kind: "A",
                    label,
                    lines: vec![format!("SKIPPED — {e:#}")],
                }),
            }
        }
    }
    if s.lite {
        // A stand-up deploys the relay-health role on this goatnet's own box
        // and no other (--only): a stand-up of one goatnet changes no other.
        // A goatlite has no relay-health box (ADR 1213) and skips.
        ev.push(Event::Skip { n: 14, kind: "A", label: "join the cross-goatnet surfaces (this goatnet's own relay-health box)".into(), lines: vec![
            "SKIPPED — goatlite (ADR 1213): one box on its own LAN; it has no relay-health box".into(),
            "declared reason: cross-env.yaml carries this goatnet as relay_health absent; the overviews pick its roster row up on their next deploy".into()] });
    } else if crate::settings::declares_no_cross_goatnet(repo) {
        // A goatlite grown into a full config keeps to its own boxes: grow writes
        // deploy.cross_goatnet: false (goatlite-growth.md §6).
        ev.push(Event::Skip { n: 14, kind: "A", label: "join the cross-goatnet surfaces (this goatnet's own relay-health box)".into(), lines: vec![
            "SKIPPED — declared: deploy.cross_goatnet: false; this goatnet joins no cross-goatnet surface".into()] });
    } else if s.joiner {
        // The relay-health box is the goatnet's, built with its founder; a
        // joining site has none of its own and no entry in cross-env.yaml.
        ev.push(Event::Skip { n: 14, kind: "A", label: "join the cross-goatnet surfaces (this goatnet's own relay-health box)".into(), lines: vec![
            format!("SKIPPED — a joining site: the relay-health box is the goatnet's, stood up with its founder {}; cross-env.yaml names the goatnet, not this site", or_q(&s.join_founder_site))] });
    } else {
        ev.push(p(
            14,
            "A",
            "join the cross-goatnet surfaces (this goatnet's own relay-health box)".into(),
            format!("'{r}/ops/goatnets/cross-env-apply.sh' --require {site} --only {site}"),
        ));
    }
    if o.bundle.is_some() {
        ev.push(bundle_removed(
            14,
            &if s.obs { vec![g, og] } else { vec![g] },
        ));
    }
    ev
}

/// The acceptance probe identity, and with it the goat CLI, on the site's first
/// management machine, where the acceptance rows run `goat` when the site's
/// group declares assay_probe_enabled (`ops/scripts/create-assay-probe-identity.sh`);
/// a group that does not declare it skips the step. Standup's phase 12 and
/// join-node's phase 14 run it.
pub(crate) fn assay_probe_identity_cmd(r: &str, site: &str, g: &str) -> String {
    format!("if grep -qE '^[[:space:]]*assay_probe_enabled:[[:space:]]*.?(true|True|TRUE|yes|Yes|YES|on|On|ON|1).?[[:space:]]*(#.*)?$' '{r}/ops/ansible/group_vars/{g}/vars.yml' 2>/dev/null; then '{r}/ops/scripts/create-assay-probe-identity.sh' {site} --from-config; else echo 'assay_probe_enabled not true for {g} — no probe identity requested, skipping'; fi")
}

/// Every command the plan runs, in order: each phase that is not a manual
/// step (whose text is instructions for a person), each leg and the image
/// pull. What `goatbuilder inputs standup` must give a source for.
#[cfg(test)]
pub(crate) fn plan_commands(repo: &Path, s: &Site, o: &Options) -> Vec<String> {
    plan(repo, s, o, "goatbuilder standup")
        .into_iter()
        .filter_map(|e| match e {
            Event::Phase(p) if p.kind != "MANUAL" && in_range(p.n, o) => Some(p.cmd),
            Event::LegStart { cmd, .. }
            | Event::PullStart { cmd, .. }
            | Event::RenewalStart { cmd, .. } => Some(cmd),
            _ => None,
        })
        .collect()
}

/// One row per executed step in `<state_dir>/<file>`, with the columns
/// goat-standup.sh writes (ts, phase, label, seconds, rc, cause), so every run
/// reads back the same way: standup writes `standup-<site>-timings.tsv`,
/// join-node `join-node-<site>-<node>-timings.tsv`, teardown
/// `teardown-<site>-timings.tsv`. The cause is `ok` for a step that passed,
/// the catalog code a failed step's output matched, `uncatalogued` when no code
/// covers it ([`crate::explain_phase::cause`]), and `operator` for phase 11.
pub(crate) fn record_timing(
    state_dir: &str,
    file: &str,
    n: u32,
    label: &str,
    secs: u64,
    rc: i32,
    cause: &str,
) {
    append_row(
        state_dir,
        file,
        &format!(
            "{}\t{n}\t{label}\t{secs}\t{rc}\t{cause}",
            crate::push::stamp_pub()
        ),
    );
}

/// A stop with no duration yet: the run left at step `n` (`operator` at
/// phase 11, `stopped` after a phase that stops the run on purpose). The
/// resumed run closes an `operator` row ([`close_operator_stop`]).
pub(crate) fn record_stop(state_dir: &str, file: &str, n: u32, label: &str, cause: &str) {
    append_row(
        state_dir,
        file,
        &format!("{}\t{n}\t{label}\t-\t-\t{cause}", crate::push::stamp_pub()),
    );
}

/// The controller as a measured input (docs/design/goatbuilder-speed.md, "The
/// controller as a measured input"): its cores, load and free memory
/// ([`crate::controller`], read in process, so the plan is unchanged), written
/// as the run's first row of the timings file (phase = the run's first phase,
/// cause `controller`), as goat-standup.sh writes it, and shown; with a note
/// when the load or the memory would slow the run.
fn record_controller(
    state_dir: &str,
    file: &str,
    from: u32,
    facts: &crate::controller::Facts,
) -> Vec<Check> {
    let text = crate::controller::line(facts);
    record_timing(
        state_dir,
        file,
        from,
        &format!("controller: {text}"),
        0,
        0,
        "controller",
    );
    let mut rows = vec![row("controller", text)];
    if let Some(why) = crate::controller::warning(facts) {
        rows.push(row(
            "note",
            format!("WARN — the controller would slow this run: {why}"),
        ));
    }
    rows
}

/// The variable that names a run's start-up trace directory to
/// ops/scripts/standup-phase-run. A helper command that is no step (reading the
/// stored service tokens) is run without it.
const STARTUP_TRACE_DIR: &str = "GOAT_STARTUP_TRACE_DIR";

/// Where a run keeps each step's start-up trace: one file per step, mode 0600,
/// made by ops/scripts/standup-phase-run, holding layer names and times only.
pub(crate) fn startup_trace_dir(state_dir: &str, site: &str) -> String {
    format!("{state_dir}/standup-{site}-startup")
}

fn append_row(state_dir: &str, file: &str, line: &str) {
    use std::io::Write;
    let dir = Path::new(state_dir);
    if std::fs::create_dir_all(dir).is_err() {
        return;
    }
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(dir.join(file))
    {
        let _ = writeln!(f, "{line}");
    }
}

fn row_time(ts: &str) -> Option<chrono::NaiveDateTime> {
    chrono::NaiveDateTime::parse_from_str(ts, "%Y%m%dT%H%M%SZ").ok()
}

/// A run resumed `--from <from>` after the operator step: when the file's last
/// row is an open `operator` row for an earlier phase, write its closing row,
/// with the wall time from the stop to `now`. The seconds written, or None
/// when there was no open row to close.
pub(crate) fn close_operator_stop(
    state_dir: &str,
    file: &str,
    from: u32,
    now: chrono::NaiveDateTime,
) -> Option<u64> {
    let text = std::fs::read_to_string(Path::new(state_dir).join(file)).ok()?;
    let last: Vec<&str> = text.lines().last()?.split('\t').collect();
    let [ts, n, label, "-", "-", "operator"] = last[..] else {
        return None;
    };
    if n.parse::<u32>().ok()? >= from {
        return None;
    }
    let secs = (now - row_time(ts)?).num_seconds().max(0) as u64;
    append_row(
        state_dir,
        file,
        &format!(
            "{}\t{n}\t{label}\t{secs}\t0\toperator",
            now.format("%Y%m%dT%H%M%SZ")
        ),
    );
    Some(secs)
}

/// The founder run's numbers (docs/design/goatbuilder-hardware-measurement.md,
/// "What the binary prints and keeps"), read from a standup timings file: from
/// the latest phase-1 row to `now`, the wall time across every resume; phase
/// 11's closed row; the total without it; and the stops. A stop is an open row
/// (the operator step, or a deliberate stop) or a failed step; a failed step is
/// a defect stop, named by its cause. None when the file has no phase-1 row.
pub(crate) fn run_evidence(file: &str, now: chrono::NaiveDateTime) -> Option<String> {
    let rows: Vec<Vec<&str>> = file
        .lines()
        .map(|l| l.split('\t').collect())
        .filter(|r: &Vec<&str>| r.len() >= 5)
        .collect();
    let first = rows.iter().rposition(|r| r[1] == "1")?;
    let rows = &rows[first..];
    let start = row_time(rows[0][0])? - chrono::Duration::seconds(rows[0][3].parse().unwrap_or(0));
    let total = (now - start).num_seconds().max(0) as u64;
    let cause = |r: &Vec<&str>| r.get(5).copied().unwrap_or("").to_string();
    let p11: Option<u64> = rows
        .iter()
        .rev()
        .find(|r| r[1] == "11" && r[3] != "-")
        .and_then(|r| r[3].parse().ok());
    let (mut operator, mut deliberate, mut defects) = (0, 0, Vec::new());
    for r in rows {
        match (r[3], r[4]) {
            ("-", _) if cause(r) == "operator" => operator += 1,
            ("-", _) => deliberate += 1,
            (_, "0") => {}
            _ => defects.push(match cause(r).as_str() {
                "" => format!("exit {}", r[4]),
                c => c.to_string(),
            }),
        }
    }
    let p11_text = match p11 {
        Some(p) => format!(
            "phase 11 {p}s, without phase 11 {}s ({} min)",
            total.saturating_sub(p),
            total.saturating_sub(p) / 60
        ),
        None => "phase 11 not recorded".to_string(),
    };
    let mut parts = Vec::new();
    if operator > 0 {
        parts.push((operator, "the operator step".to_string()));
    }
    if deliberate > 0 {
        parts.push((
            deliberate,
            format!(
                "{} on purpose",
                if deliberate == 1 { "a stop" } else { "stops" }
            ),
        ));
    }
    if !defects.is_empty() {
        parts.push((
            defects.len(),
            format!(
                "{}: {}",
                if defects.len() == 1 {
                    "a defect"
                } else {
                    "defects"
                },
                defects.join(", ")
            ),
        ));
    }
    let n: usize = parts.iter().map(|p| p.0).sum();
    let stops = match n {
        0 => "no stops".to_string(),
        1 => format!("1 stop ({})", parts[0].1),
        _ => format!(
            "{n} stops ({})",
            parts
                .iter()
                .map(|(k, w)| format!("{k} {w}"))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    };
    let slowest: Vec<String> = slowest_phases(rows)
        .iter()
        .take(3)
        .map(|(n, secs)| format!("{n} {secs}s"))
        .collect();
    let slowest = if slowest.is_empty() {
        String::new()
    } else {
        format!("; slowest phases: {}", slowest.join(", "))
    };
    Some(format!(
        "since phase 1: {total}s ({} min), {p11_text}; {stops}{slowest}",
        total / 60
    ))
}

/// Each phase's time across resumes, slowest first, phase 11 left out (it is
/// reported on its own): the wall time of each stretch of consecutive rows of
/// one phase, from the earliest step's start (its row's time less its seconds)
/// to the latest row, summed over the phase's stretches. Steps run side by side
/// in phase 12's waves count once; a failed step ends its stretch, so the time
/// until the resume is not the phase's, nor is the wait after an open row.
fn slowest_phases(rows: &[Vec<&str>]) -> Vec<(u32, u64)> {
    let mut by: BTreeMap<u32, u64> = BTreeMap::new();
    let mut stretch: Option<(u32, chrono::NaiveDateTime, chrono::NaiveDateTime)> = None;
    let mut end = |s: &mut Option<(u32, chrono::NaiveDateTime, chrono::NaiveDateTime)>| {
        if let Some((n, a, b)) = s.take() {
            *by.entry(n).or_default() += (b - a).num_seconds().max(0) as u64;
        }
    };
    for r in rows {
        let (Ok(n), Ok(secs), Some(t)) = (r[1].parse::<u32>(), r[3].parse::<i64>(), row_time(r[0]))
        else {
            // An open row is a stop: the wait until the resume is no phase's.
            end(&mut stretch);
            continue;
        };
        if n == 11 {
            continue;
        }
        let start = t - chrono::Duration::seconds(secs);
        match &mut stretch {
            Some((m, a, b)) if *m == n => {
                *a = (*a).min(start);
                *b = (*b).max(t);
            }
            _ => {
                end(&mut stretch);
                stretch = Some((n, start, t));
            }
        }
        if r[4] != "0" {
            end(&mut stretch);
        }
    }
    end(&mut stretch);
    let mut v: Vec<(u32, u64)> = by.into_iter().collect();
    v.sort_by(|x, y| y.1.cmp(&x.1).then(x.0.cmp(&y.0)));
    v
}

/// The run's timing line: total wall-clock and the slowest phases first, so the
/// next run knows where its hour went.
pub(crate) fn timing_summary(t: &[(u32, String, u64)], total: u64) -> String {
    let mut by: Vec<&(u32, String, u64)> = t.iter().collect();
    by.sort_by_key(|x| std::cmp::Reverse(x.2));
    let top: Vec<String> = by
        .iter()
        .take(5)
        .map(|(n, l, s)| format!("{n} {l} {s}s"))
        .collect();
    format!(
        "total {total}s ({} min) over {} phases; slowest: {}",
        total / 60,
        t.len(),
        top.join("; ")
    )
}

/// One step of the stand-up's graph (ops/goatbuilder/standup-dag.yaml), the
/// file goat-standup.sh reads too. A run reads phase 12's wave steps only.
#[derive(Debug, Clone, Deserialize)]
struct DagStep {
    id: String,
    #[serde(default)]
    phase: u32,
    label: String,
    #[serde(default)]
    needs: Vec<String>,
    #[serde(default)]
    leg: Option<String>,
    #[serde(default)]
    serial: Option<String>,
}

#[derive(Debug, Deserialize)]
struct DagFile {
    #[serde(default)]
    steps: Vec<DagStep>,
    /// Each phase's name, as the drawing's main stages print it.
    #[serde(default)]
    phases: BTreeMap<u32, String>,
}

/// Phase 12's wave steps (not a leg, not pinned serial), as standup-dag.py
/// --shell gives goat-standup.sh.
fn load_dag(repo: &Path) -> Vec<DagStep> {
    std::fs::read_to_string(repo.join("ops/goatbuilder/standup-dag.yaml"))
        .ok()
        .and_then(|t| serde_yaml::from_str::<DagFile>(&t).ok())
        .map(|d| {
            d.steps
                .into_iter()
                .filter(|x| x.phase == 12 && x.leg.is_none() && x.serial.is_none())
                .collect()
        })
        .unwrap_or_default()
}

/// Every step of the stand-up's graph file, the legs included.
fn load_graph(repo: &Path) -> Vec<DagStep> {
    std::fs::read_to_string(repo.join("ops/goatbuilder/standup-dag.yaml"))
        .ok()
        .and_then(|t| serde_yaml::from_str::<DagFile>(&t).ok())
        .map(|d| d.steps)
        .unwrap_or_default()
}

/// A label without the tags a plan puts before it ("[internet] ", "[obs] ").
fn untagged(label: &str) -> &str {
    let mut l = label;
    while l.starts_with('[') {
        match l.split_once("] ") {
            Some((_, rest)) => l = rest,
            None => break,
        }
    }
    l
}

/// The graph file's node for a step of phase `n`: the phase's node whose label
/// starts the step's, or is found anywhere in it when it starts with "*" (as
/// standup_graph_covers_every_step.rs matches them).
fn graph_node<'d>(dag: &'d [DagStep], n: u32, label: &str) -> Option<&'d DagStep> {
    let l = untagged(label);
    dag.iter().find(|d| {
        d.leg.is_none()
            && d.phase == n
            && match d.label.strip_prefix('*') {
                Some(rest) => l.contains(rest),
                None => l.starts_with(d.label.as_str()),
            }
    })
}

/// The run's graph as the `--progress json` `graph` event's fields
/// (goatbuilder-run-graph.md, "The drawing at the start of a run"): every step
/// of the run as a node with the graph file's id, and the order the run keeps
/// as edges. Maximum speed runs phase 12's waves by their needs, and each leg
/// from the step before it to the step it joins before; sequential is one chain.
fn graph_event(events: &[Event], dag: &[DagStep], o: &Options) -> serde_json::Value {
    let mode = if o.parallel {
        "max-speed"
    } else {
        "sequential"
    };
    let leg_name = |leg: &str| format!("obs-{leg}");
    let joins: Vec<(String, u32)> = events
        .iter()
        .filter_map(|e| match e {
            Event::LegJoin { leg, at } => Some((leg_name(leg), *at)),
            Event::PullJoin { at } => Some(("pull".to_string(), *at)),
            Event::RenewalJoin { at } => Some(("renewal".to_string(), *at)),
            _ => None,
        })
        .collect();
    let mut nodes: Vec<serde_json::Value> = Vec::new();
    let mut edges: Vec<(String, String)> = Vec::new();
    // What the next step waits for; the legs still running and where each joins;
    // the phase-12 steps running in waves, with their needs.
    let mut ready: Vec<String> = Vec::new();
    let mut open: Vec<(String, u32)> = Vec::new();
    let mut segment: Vec<(String, Vec<String>)> = Vec::new();
    let mut entry: Vec<String> = Vec::new();
    let mut last_phase = 0;
    let sinks = |segment: &[(String, Vec<String>)]| -> Vec<String> {
        segment
            .iter()
            .filter(|(id, _)| !segment.iter().any(|(_, needs)| needs.contains(id)))
            .map(|(id, _)| id.clone())
            .collect()
    };
    for e in events {
        let (leg, label) = match e {
            Event::LegStart { leg, label, .. } => (leg_name(leg), label),
            Event::PullStart { label, .. } => ("pull".to_string(), label),
            Event::RenewalStart { label, .. } => ("renewal".to_string(), label),
            Event::Phase(ph) if in_range(ph.n, o) => {
                let d = graph_node(dag, ph.n, &ph.label);
                let id = d
                    .map(|d| d.id.clone())
                    .unwrap_or_else(|| format!("{}:{}", ph.n, untagged(&ph.label)));
                nodes.push(serde_json::json!({"id": id, "phase": ph.n, "label": ph.label, "leg": null, "serial": d.and_then(|d| d.serial.clone())}));
                last_phase = ph.n;
                let joined: Vec<String> = open
                    .iter()
                    .filter(|(_, at)| *at <= ph.n)
                    .map(|(id, _)| id.clone())
                    .collect();
                open.retain(|(_, at)| *at > ph.n);
                let wave = o.parallel && d.is_some_and(|d| d.phase == 12 && d.serial.is_none());
                if wave {
                    if segment.is_empty() {
                        entry = ready.iter().chain(&joined).cloned().collect();
                    } else {
                        entry.extend(joined);
                    }
                    let needs: Vec<String> = d.map(|d| d.needs.clone()).unwrap_or_default();
                    let inside: Vec<&String> = needs
                        .iter()
                        .filter(|n| segment.iter().any(|(id, _)| id == *n))
                        .collect();
                    if inside.is_empty() {
                        edges.extend(entry.iter().map(|f| (f.clone(), id.clone())));
                    } else {
                        edges.extend(inside.into_iter().map(|f| (f.clone(), id.clone())));
                    }
                    segment.push((id, needs));
                } else {
                    if !segment.is_empty() {
                        ready = sinks(&segment);
                        segment.clear();
                    }
                    edges.extend(ready.iter().chain(&joined).map(|f| (f.clone(), id.clone())));
                    ready = vec![id];
                }
                continue;
            }
            _ => continue,
        };
        if !segment.is_empty() {
            ready = sinks(&segment);
            segment.clear();
        }
        let d = dag.iter().find(|d| d.leg.as_deref() == Some(leg.as_str()));
        let id = d.map(|d| d.id.clone()).unwrap_or_else(|| leg.clone());
        nodes.push(serde_json::json!({"id": id, "phase": d.map(|d| d.phase).unwrap_or(last_phase), "label": label, "leg": leg, "serial": d.and_then(|d| d.serial.clone())}));
        edges.extend(ready.iter().map(|f| (f.clone(), id.clone())));
        if o.parallel {
            if let Some((_, at)) = joins.iter().find(|(name, _)| *name == leg) {
                open.push((id, *at));
            }
        } else {
            ready = vec![id];
        }
    }
    serde_json::json!({"mode": mode, "nodes": nodes, "edges": edges.into_iter().map(|(a, b)| [a, b]).collect::<Vec<_>>()})
}

/// The graph step a phase-12 label belongs to: matched by the start of the label
/// after any "[internet] ", "[lan] " or "[joiner] " tag, as dag_index does.
fn dag_lookup<'d>(dag: &'d [DagStep], label: &str) -> Option<&'d DagStep> {
    let mut l = label;
    for tag in ["[internet] ", "[lan] ", "[joiner] "] {
        l = l.strip_prefix(tag).unwrap_or(l);
    }
    dag.iter().find(|d| l.starts_with(d.label.as_str()))
}

/// The images standup-image-pull.sh says it fetched over the network ("pulled
/// <image>" lines, each once): with a site bundle, the ones the bundle lacked.
pub(crate) fn fetched_images(log: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for l in log.lines() {
        let l = l
            .trim()
            .trim_start_matches('"')
            .trim_end_matches(['"', ',']);
        if let Some(img) = l.strip_prefix("pulled ") {
            if !img.is_empty() && !out.iter().any(|x| x == img) {
                out.push(img.to_string());
            }
        }
    }
    out
}

/// Sequential mode: each leg and the image pull joined where it starts, so
/// nothing runs beside the step that follows (docs/design/goatbuilder-run-graph.md).
fn sequential(events: Vec<Event>) -> Vec<Event> {
    let mut out: Vec<Event> = Vec::new();
    let mut joins: Vec<Event> = events
        .iter()
        .filter(|e| {
            matches!(
                e,
                Event::LegJoin { .. } | Event::PullJoin { .. } | Event::RenewalJoin { .. }
            )
        })
        .cloned()
        .collect();
    for e in events {
        match &e {
            Event::LegJoin { .. } | Event::PullJoin { .. } | Event::RenewalJoin { .. } => continue,
            Event::LegStart { leg, .. } => {
                let leg = *leg;
                out.push(e);
                if let Some(i) = joins
                    .iter()
                    .position(|j| matches!(j, Event::LegJoin { leg: l, .. } if *l == leg))
                {
                    out.push(joins.remove(i));
                }
            }
            Event::PullStart { .. } => {
                out.push(e);
                if let Some(i) = joins
                    .iter()
                    .position(|j| matches!(j, Event::PullJoin { .. }))
                {
                    out.push(joins.remove(i));
                }
            }
            Event::RenewalStart { .. } => {
                out.push(e);
                if let Some(i) = joins
                    .iter()
                    .position(|j| matches!(j, Event::RenewalJoin { .. }))
                {
                    out.push(joins.remove(i));
                }
            }
            _ => out.push(e),
        }
    }
    out
}

/// Each phase's name in the drawing, from the graph file's `phases:` map.
fn phase_names(repo: &Path) -> BTreeMap<u32, String> {
    std::fs::read_to_string(repo.join("ops/goatbuilder/standup-dag.yaml"))
        .ok()
        .and_then(|t| serde_yaml::from_str::<DagFile>(&t).ok())
        .map(|d| d.phases)
        .unwrap_or_default()
}

/// A phase as the drawing names it: the graph file's name for it, else its
/// first step's label up to its detail (rungraph::short_name).
fn phase_name(names: &BTreeMap<u32, String>, n: u32, first_label: &str) -> String {
    names
        .get(&n)
        .cloned()
        .unwrap_or_else(|| crate::rungraph::short_name(first_label))
}

/// The run's graph, drawn before its first step (docs/design/goatbuilder-run-graph.md,
/// "The drawing at the start of a run"): the phases down a spine, each leg in
/// its own lane from the step it starts after to the phase it joins before,
/// and in the detailed view every step under its phase, phase 12's waves each
/// a row of nodes side by side. Sequential draws the same spine with each leg
/// a node on it where it runs.
fn draw(
    events: &[Event],
    dag: &[DagStep],
    alone: &[(String, String)],
    names: &BTreeMap<u32, String>,
    o: &Options,
    site: &str,
    cs: crate::rungraph::Charset,
) -> Vec<String> {
    use crate::rungraph::{count, render, Row};
    let mode = if o.parallel {
        "max-speed"
    } else {
        "sequential"
    };
    let view = match o.graph {
        GraphView::Main => "main stages",
        GraphView::Detailed => "detailed",
    };
    let leg_name = |leg: &str| format!("obs-{leg}");
    // The steps in the run's range, in order, and where each leg starts and joins.
    enum Item<'e> {
        Step(&'e Phase),
        Leg(String, &'e str),
        Join(String, u32),
    }
    let mut items: Vec<Item> = Vec::new();
    for e in events {
        match e {
            Event::Phase(ph) if in_range(ph.n, o) => items.push(Item::Step(ph)),
            Event::LegStart { leg, label, .. } => items.push(Item::Leg(leg_name(leg), label)),
            Event::PullStart { label, .. } => items.push(Item::Leg("pull".into(), label)),
            Event::LegJoin { leg, at } => items.push(Item::Join(leg_name(leg), *at)),
            Event::PullJoin { at } => items.push(Item::Join("pull".into(), *at)),
            Event::RenewalStart { label, .. } => items.push(Item::Leg("renewal".into(), label)),
            Event::RenewalJoin { at } => items.push(Item::Join("renewal".into(), *at)),
            _ => {}
        }
    }
    let waved = |ph: &Phase| o.parallel && ph.n == 12 && dag_lookup(dag, &ph.label).is_some();
    // Each phase's line: its number, its name, how many steps it has and how
    // many of them run in waves.
    let head = |n: u32, first: &Phase| -> String {
        let steps: Vec<&Phase> = items
            .iter()
            .filter_map(|it| {
                if let Item::Step(p) = it {
                    Some(*p)
                } else {
                    None
                }
            })
            .filter(|p| p.n == n)
            .collect();
        let w = if o.parallel {
            steps.iter().filter(|p| waved(p)).count()
        } else {
            0
        };
        format!(
            "{n:>2}  {}{}",
            phase_name(names, n, &first.label),
            count(steps.len(), w)
        )
    };
    // A leg is named by its own label: up to its detail in the main stages,
    // whole in the detailed view. Where it joins is its own row.
    let leg_text = |name: &str, label: &str| -> String {
        match o.graph {
            GraphView::Main => format!("    {name}: {}", crate::rungraph::short_name(label)),
            GraphView::Detailed => format!("    {name}: {label}"),
        }
    };
    let mut rows: Vec<Row> = Vec::new();
    let leg = |rows: &mut Vec<Row>, name: &str, label: &str| {
        let text = leg_text(name, label);
        rows.push(if o.parallel {
            Row::Fork {
                leg: name.to_string(),
                text,
            }
        } else {
            Row::Node(text)
        });
    };
    let join = |rows: &mut Vec<Row>, name: &str, at: u32| {
        if !o.parallel {
            return;
        }
        // Legs that join before the same phase merge on one row.
        if let Some(Row::Join { legs, text }) = rows.last_mut() {
            if text.ends_with(&format!(" before {at}")) {
                legs.push(name.to_string());
                *text = format!("    {} join before {at}", legs.join(", "));
                return;
            }
        }
        rows.push(Row::Join {
            legs: vec![name.to_string()],
            text: format!("    {name} joins before {at}"),
        });
    };
    let mut last_phase: Option<u32> = None;
    match o.graph {
        GraphView::Main => {
            for it in &items {
                match it {
                    Item::Step(ph) if last_phase != Some(ph.n) => {
                        last_phase = Some(ph.n);
                        rows.push(Row::Node(head(ph.n, ph)));
                    }
                    Item::Step(_) => {}
                    Item::Leg(name, label) => leg(&mut rows, name, label),
                    Item::Join(name, at) => join(&mut rows, name, *at),
                }
            }
        }
        GraphView::Detailed => {
            let say_alone = |label: &str, rows: &mut Vec<Row>| {
                let mut l = label;
                for tag in ["[internet] ", "[lan] ", "[joiner] "] {
                    l = l.strip_prefix(tag).unwrap_or(l);
                }
                if let Some((_, why)) = alone.iter().find(|(a, _)| l.starts_with(a.as_str())) {
                    rows.push(Row::Note(format!("      alone: {why}")));
                }
            };
            // Phase 12's steps that run in waves, until a step that does not.
            let mut segment: Vec<&Phase> = Vec::new();
            let flush = |segment: &mut Vec<&Phase>, rows: &mut Vec<Row>| {
                if segment.is_empty() {
                    return;
                }
                let q: Vec<(String, Vec<String>)> = segment
                    .iter()
                    .map(|p| {
                        let d = dag_lookup(dag, &p.label).expect("a queued step is in the graph");
                        (d.id.clone(), d.needs.clone())
                    })
                    .collect();
                let w = waves(&q);
                let max = w.iter().copied().max().unwrap_or(0);
                for wave in 1..=max {
                    let ids: Vec<String> = q
                        .iter()
                        .zip(&w)
                        .filter(|(_, x)| **x == wave)
                        .map(|(s, _)| s.0.clone())
                        .collect();
                    rows.push(Row::Wave {
                        head: format!("    wave {wave} of {max}:"),
                        steps: ids.iter().map(|id| format!("      {id}")).collect(),
                    });
                }
                segment.clear();
            };
            for it in &items {
                if let Item::Step(ph) = it {
                    if last_phase != Some(ph.n) {
                        flush(&mut segment, &mut rows);
                        last_phase = Some(ph.n);
                        rows.push(Row::Head(head(ph.n, ph)));
                    }
                }
                match it {
                    Item::Step(ph) if waved(ph) => segment.push(*ph),
                    Item::Step(ph) => {
                        flush(&mut segment, &mut rows);
                        rows.push(Row::Node(format!("    {}", ph.label)));
                        say_alone(&ph.label, &mut rows);
                    }
                    Item::Leg(name, label) => {
                        flush(&mut segment, &mut rows);
                        leg(&mut rows, name, label);
                    }
                    Item::Join(name, at) => {
                        flush(&mut segment, &mut rows);
                        join(&mut rows, name, *at);
                    }
                }
            }
            flush(&mut segment, &mut rows);
        }
    }
    render(
        &format!("graph: standup {site}, mode {mode}, {view}"),
        &rows,
        cs,
    )
}

/// The phase-12 steps pinned to run alone, each with its reason, from the graph.
fn alone_steps(repo: &Path) -> Vec<(String, String)> {
    std::fs::read_to_string(repo.join("ops/goatbuilder/standup-dag.yaml"))
        .ok()
        .and_then(|t| serde_yaml::from_str::<DagFile>(&t).ok())
        .map(|d| {
            d.steps
                .into_iter()
                .filter_map(|x| x.serial.map(|why| (x.label, why)))
                .collect()
        })
        .unwrap_or_default()
}

/// Each queued step's wave: one more than the latest wave among the queued steps
/// it needs; a need the site never queued is met.
/// The events in the order a `--parallel` run executes them. The run queues
/// each phase-12 step the graph places in a wave and runs the queue, as waves,
/// when the next event is not a phase-12 step; a phase-12 step it does not
/// queue (a `serial:` gate such as inputs-after) runs where it stands. So in
/// each block of consecutive phase-12 steps the unqueued ones come first, in
/// plan order, and the queued ones after them. Sequential runs keep the plan's
/// order.
fn run_order(events: &[Event], dag: &[DagStep], o: &Options) -> Vec<Event> {
    if !o.parallel {
        return events.to_vec();
    }
    let mut out: Vec<Event> = Vec::with_capacity(events.len());
    let mut queued: Vec<Event> = Vec::new();
    for e in events {
        match e {
            Event::Phase(ph) if ph.n == 12 => {
                if in_range(ph.n, o) && dag_lookup(dag, &ph.label).is_some() {
                    queued.push(e.clone());
                } else {
                    out.push(e.clone());
                }
            }
            _ => {
                out.append(&mut queued);
                out.push(e.clone());
            }
        }
    }
    out.append(&mut queued);
    out
}

fn waves(q: &[(String, Vec<String>)]) -> Vec<usize> {
    let mut w = vec![1usize; q.len()];
    loop {
        let mut changed = false;
        for i in 0..q.len() {
            for need in &q[i].1 {
                for j in 0..q.len() {
                    if &q[j].0 == need && w[i] <= w[j] {
                        w[i] = w[j] + 1;
                        changed = true;
                    }
                }
            }
        }
        if !changed {
            return w;
        }
    }
}

struct Queued {
    id: String,
    needs: Vec<String>,
    label: String,
    cmd: String,
}

/// Run the queued phase-12 steps wave by wave. Returns the ids that failed in the
/// first failing wave (empty when every wave passed).
fn flush_waves(
    repo: &Path,
    s: &Site,
    rs: &mut RunState,
    q: &mut Vec<Queued>,
    checks: &mut Vec<Check>,
    timings: &mut Vec<(u32, String, u64)>,
) -> Result<Vec<String>> {
    if q.is_empty() {
        return Ok(Vec::new());
    }
    let pairs: Vec<(String, Vec<String>)> =
        q.iter().map(|x| (x.id.clone(), x.needs.clone())).collect();
    let w = waves(&pairs);
    let max = w.iter().copied().max().unwrap_or(0);
    std::fs::create_dir_all(&s.state_dir).ok();
    for wave in 1..=max {
        let idx: Vec<usize> = (0..q.len()).filter(|i| w[*i] == wave).collect();
        let ids: String = idx.iter().map(|i| format!(" {}", q[*i].id)).collect();
        checks.push(row(
            "phase",
            format!("=== Phase 12 wave {wave} of {max}:{ids} ==="),
        ));
        let mut kids = Vec::new();
        for i in &idx {
            let log = format!("{}/standup-{}-12-{}.log", s.state_dir, s.site, q[*i].id);
            let f = std::fs::File::create(&log).map_err(|e| {
                goat_errors::coded(
                    "GB-254",
                    format!("{}: {e}", std::path::Path::new(&(&log)).display()),
                )
            })?;
            crate::runner::phase_node("12", &q[*i].label, "", &q[*i].id);
            let child = site_phase_command(repo, s, &q[*i].cmd, rs)
                .current_dir(repo)
                .stdin(Stdio::null())
                .stdout(Stdio::from(f.try_clone().map_err(|e| {
                    goat_errors::coded("GB-254", format!("{log}: {e}"))
                })?))
                .stderr(Stdio::from(f))
                .logged_at(&log)
                .spawn()
                .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
            kids.push((*i, child, std::time::Instant::now(), log));
        }
        let mut failed = Vec::new();
        for (i, mut child, t0, log) in kids {
            let status = child.wait().map_err(|e| {
                goat_errors::coded("GB-322", format!("could not wait for bash: {e}"))
            })?;
            crate::runner::background_done(&log, status.code());
            let secs = t0.elapsed().as_secs();
            let rc = status.code().unwrap_or(1);
            checks.push(row(
                "time",
                format!("phase 12 {} took {secs}s (exit {rc})", q[i].id),
            ));
            timings.push((12, q[i].label.clone(), secs));
            let cause = if status.success() {
                "ok".to_string()
            } else {
                crate::explain_phase::cause("standup", "12", Some(&log))
            };
            record_timing(
                &s.state_dir,
                &format!("standup-{}-timings.tsv", s.site),
                12,
                &q[i].label,
                secs,
                rc,
                &cause,
            );
            if !status.success() {
                let tail: Vec<String> = std::fs::read_to_string(&log)
                    .unwrap_or_default()
                    .lines()
                    .rev()
                    .take(15)
                    .map(String::from)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                    .collect();
                for l in tail {
                    checks.push(row("log", format!("| {l}")));
                }
                // F5: a wave step is recorded under phase 12, with its own log.
                checks.extend(interpreted("12", Some(&log)));
                failed.push(q[i].id.clone());
            }
        }
        if !failed.is_empty() {
            return Ok(failed
                .into_iter()
                .map(|f| format!("{f} (wave {wave} of {max})"))
                .collect());
        }
        // A wave that held the mint: the waves after it get the tokens it made.
        if let Some(i) = idx.iter().find(|i| is_identity_mint(&q[**i].cmd)) {
            rs.minted = minted_tokens(repo, s, &q[*i].cmd, rs);
            rs.withhold();
        }
    }
    q.clear();
    Ok(Vec::new())
}

/// The value of `export NAME="…"` as ops/scripts/envrc-var.sh prints it from the
/// operator envrc, or None.
fn envrc_export(repo: &Path, name: &str) -> Option<String> {
    let out = Cmd::new(repo.join("ops/scripts/envrc-var.sh"))
        .arg(name)
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let line = String::from_utf8_lossy(&out.stdout).trim().to_string();
    let v = line.strip_prefix(&format!("export {name}="))?;
    let v = v.trim_matches('"').trim_matches('\'').to_string();
    (!v.is_empty()).then_some(v)
}

/// F5 (docs/design/goatbuilder-legibility.md, step 7): the `interpreted` row
/// for a failed step, its output in `log` matched against the error catalog
/// (explain_phase::failed_phase), as federate does. `key` is the step's key in
/// standup's phase catalog, the one the runner recorded it under: a phase
/// number, `image-pull` or `observability-leg-<leg>`. None when the catalog has
/// no such step.
/// A background step (the relay's renewal proof) in its own process group,
/// with a watcher in that group. Dropped before its join (the run stopped in
/// phases 8 to 12, or at the person's step), it kills the whole group; and the
/// watcher kills the group once `owner` (goatbuilder) is gone, by a signal or a
/// closed terminal, which no destructor sees. Nothing the step started
/// outlives the run on this machine.
struct Background {
    child: Option<std::process::Child>,
    watcher: Option<std::process::Child>,
}

impl Background {
    fn spawn(mut c: crate::runner::Cmd, owner: u32) -> std::io::Result<Background> {
        c.process_group(0);
        let child = c.spawn()?;
        let pgid = child.id() as i32;
        let watcher = crate::runner::Cmd::new("bash")
            .args([
                "-c",
                "while kill -0 \"$1\" 2>/dev/null; do sleep 2; done; kill -s TERM 0",
                "background-watch",
                &owner.to_string(),
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .process_group(pgid)
            .spawn()
            .ok();
        Ok(Background {
            child: Some(child),
            watcher,
        })
    }

    /// The step, for its join; the watcher is stopped, the group left alone.
    fn take(&mut self) -> Option<std::process::Child> {
        if let Some(mut w) = self.watcher.take() {
            let _ = w.kill();
            let _ = w.wait();
        }
        self.child.take()
    }
}

impl Drop for Background {
    fn drop(&mut self) {
        if let Some(mut c) = self.child.take() {
            let group = format!("-{}", c.id());
            let _ = crate::runner::Cmd::new("sh")
                .args(["-c", "kill -s TERM -- \"$1\" 2>/dev/null", "kill", &group])
                .stdin(Stdio::null())
                .status();
            let _ = c.wait();
        }
        if let Some(mut w) = self.watcher.take() {
            let _ = w.wait();
        }
    }
}

fn interpreted(key: &str, log: Option<&str>) -> Option<Check> {
    crate::explain_phase::interpreted("standup", key, log)
}

fn row(name: &str, detail: String) -> Check {
    Check {
        name: name.into(),
        ok: true,
        detail,
        fix: None,
    }
}

/// The last standup phase. Phases are 1..=LAST_PHASE, whole numbers, no gaps.
pub const LAST_PHASE: u32 = 14;

/// `--from`/`--to` for standup and teardown: a phase number 1..=14. A lettered
/// id (6b, 7b, 12m, …) is from the numbering previously ; it is refused
/// with the phase it became, the same words goat-standup.sh prints.
pub fn phase_arg(v: &str) -> std::result::Result<u32, String> {
    let moved = match v {
        "0" | "0b" => Some(
            "phases start at 1 now; the gates are phase 1, the host baseline phase 2".to_string(),
        ),
        "6b" => Some("phase 6b is now part of phase 5".to_string()),
        "7a" | "7b" | "7c" => Some(format!("phase {v} is now part of phase 6")),
        "9b" | "9c" => Some(format!("phase {v} is now part of phase 7")),
        "12m" => Some("the first-login step is now phase 11".to_string()),
        _ => None,
    };
    if let Some(m) = moved {
        return Err(m);
    }
    match v.parse::<u32>() {
        Ok(n) if (1..=LAST_PHASE).contains(&n) => Ok(n),
        _ => Err(format!("want a phase number 1..{LAST_PHASE} (docs/operations/goatnet-standup.md §\"Phase numbers\")")),
    }
}

/// The goatnet lock, checked for a run that starts past phase 1: None when the
/// goatnet is free or the lock is this session's, else the script's refusal.
fn lock_before_resume(repo: &Path, group: &str) -> Option<String> {
    let mut c = crate::lock::command(repo, &["check-groups".into(), group.into()]);
    match c.output() {
        Ok(out) if out.status.success() => None,
        Ok(out) => Some(
            format!(
                "{}{}",
                String::from_utf8_lossy(&out.stdout),
                String::from_utf8_lossy(&out.stderr)
            )
            .trim()
            .to_string(),
        ),
        Err(e) => Some(format!(
            "GB-517: could not run {}: {e}",
            crate::lock::SCRIPT
        )),
    }
}

fn in_range(n: u32, o: &Options) -> bool {
    n >= o.from && n <= o.to
}

/// One planned standup line, run the way goat-standup.sh runs it: through
/// ops/scripts/standup-phase-run, which refuses an empty `$(printenv NAME)` or
/// an empty variable a play reads with `lookup("env", "NAME")`, naming it, and
/// under a value store reads the store afresh for each phase.
fn phase_command(repo: &Path, cmd: &str) -> Cmd {
    let mut c = Cmd::new(repo.join("ops/scripts/standup-phase-run"));
    c.arg(cmd);
    if let Some(p) = crate::secrets::test_lite_config() {
        c.env("GOAT_LITE_CONFIG", p);
    }
    c
}

/// The phase environment a run of this site would set, for a test that runs a
/// planned line the way the runner does.
#[cfg(test)]
pub(crate) fn phase_env_of(repo: &Path, o: &Options) -> Vec<(&'static str, String)> {
    phase_env(&read_site(repo, o).expect("the site reads"))
}

/// The mirror bot's Forgejo token, and the phases that read it: the step that
/// mints it (and skips when it is set), and the mirror play, which can run the
/// checkout play. No other phase child is given it: least privilege for child
/// processes.
const PUBSUB_TOKEN: &str = "FORGEJO_PUBSUB_TOKEN";
const PUBSUB_TOKEN_READERS: &[&str] = &[
    "forgejo-mint-pubsub-bot.sh",
    "pubsub-state-mirror-deploy.yml",
    "pubsub-state-checkout-deploy.yml",
];

/// Whether a phase's command runs one of [`PUBSUB_TOKEN_READERS`].
fn reads_pubsub_token(cmd: &str) -> bool {
    PUBSUB_TOKEN_READERS.iter().any(|r| cmd.contains(r))
}

/// What a real run learns as it goes and hands its phase children: the trunk
/// commit the fresh-source check pinned (every play is judged against it), and
/// the mirror bot's token once it is known. Kept here and passed to each child
/// with `Cmd::env`; the process environment, which every thread shares, is never
/// written.
#[derive(Debug, Default, Clone, PartialEq)]
struct RunState {
    trunk: Option<String>,
    pubsub_token: Option<String>,
    /// The service tokens this run's own mint step made (or found in the
    /// store), by variable name. The mint stores each one and writes a
    /// reference; a run whose shell already holds resolved values reads no new
    /// reference, so the steps after the mint found them empty. Held here and
    /// handed to each later phase child; never written to disk.
    minted: Vec<(String, String)>,
}

impl RunState {
    /// The secret values this run holds, withheld from every line of output
    /// from now on (crate::redact, #1586).
    fn withhold(&self) {
        for v in self
            .pubsub_token
            .iter()
            .chain(self.minted.iter().map(|(_, v)| v))
        {
            crate::redact::known(v);
        }
    }

    /// A run's state before its first phase: the token, when the operator's
    /// environment already holds it.
    fn from_operator() -> Self {
        RunState {
            trunk: None,
            pubsub_token: std::env::var(PUBSUB_TOKEN).ok().filter(|v| !v.is_empty()),
            minted: Vec::new(),
        }
    }
}

/// The step that mints the goatnet's NetBird service identities.
fn is_identity_mint(cmd: &str) -> bool {
    cmd.contains("netbird-service-identities.py") && cmd.contains(" --mint")
}

/// Parse `--emit-env` output: NAME=value records, each ended by a NUL.
fn parse_emitted(out: &[u8]) -> Vec<(String, String)> {
    out.split(|b| *b == 0)
        .filter_map(|rec| {
            let rec = std::str::from_utf8(rec).ok()?;
            let (k, v) = rec.split_once('=')?;
            let name_ok = !k.is_empty()
                && k.chars()
                    .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_');
            (name_ok && !v.is_empty()).then(|| (k.to_string(), v.to_string()))
        })
        .collect()
}

/// After the mint step: the tokens it made, read once from the tool that made
/// them (`--emit-env`), over a pipe. Its output is never logged or printed.
/// A failure here leaves the list empty: the gate step that follows refuses a
/// missing identity by name.
fn minted_tokens(repo: &Path, s: &Site, cmd: &str, rs: &RunState) -> Vec<(String, String)> {
    let emit = cmd.replacen(" --mint", " --emit-env", 1);
    let out = site_phase_command(repo, s, &emit, rs)
        .env_remove(STARTUP_TRACE_DIR)
        .current_dir(repo)
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output();
    match out {
        Ok(o) if o.status.success() => parse_emitted(&o.stdout),
        _ => Vec::new(),
    }
}

/// The command a resume past phase 12 loads the site's service tokens with:
/// one read of the store, every required token or a refusal naming the rest.
fn resume_tokens_command(repo: &Path, s: &Site) -> String {
    format!("python3 '{}/ops/scripts/netbird-service-identities.py' {} --group {} --emit-env --require-all", repo.display(), s.site, s.group)
}

/// The service tokens for a run that starts past the mint, or the refusal text.
fn resumed_tokens(repo: &Path, s: &Site, rs: &RunState) -> Result<Vec<(String, String)>, String> {
    let out = site_phase_command(repo, s, &resume_tokens_command(repo, s), rs)
        .env_remove(STARTUP_TRACE_DIR)
        .current_dir(repo)
        .stdin(Stdio::null())
        .output();
    match out {
        Ok(o) if o.status.success() => Ok(parse_emitted(&o.stdout)
            .into_iter()
            .filter(|(k, _)| k != "GOAT_EMIT_COMPLETE")
            .collect()),
        Ok(o) => Err(String::from_utf8_lossy(&o.stderr).trim().to_string()),
        Err(e) => Err(format!(
            "GB-394: could not read the site's service tokens: {e}"
        )),
    }
}

/// The goatbuilder a phase that calls goatbuilder runs, when the person set
/// none: this one, on PATH or not, as join-node's phases do.
fn phase_goatbuilder(set: Option<std::ffi::OsString>) -> Option<std::path::PathBuf> {
    match set {
        Some(_) => None,
        None => std::env::current_exe().ok(),
    }
}

/// `phase_command` with the site's phase environment (`phase_env`) and the run's
/// state: the pinned trunk for every phase, and the mirror bot's token for a
/// phase that reads it, removed from every other phase's environment.
fn site_phase_command(repo: &Path, s: &Site, cmd: &str, rs: &RunState) -> Cmd {
    let mut c = phase_command(repo, cmd);
    c.envs(phase_env(s));
    c.env(STARTUP_TRACE_DIR, startup_trace_dir(&s.state_dir, &s.site));
    if let Some(exe) = phase_goatbuilder(std::env::var_os("GOATBUILDER_BIN")) {
        c.env("GOATBUILDER_BIN", exe);
    }
    if let Some(t) = &rs.trunk {
        c.envs([(crate::fresh::TRUNK_ENV, t.as_str())]);
    }
    if !reads_pubsub_token(cmd) {
        c.env_remove(PUBSUB_TOKEN);
    } else if let Some(t) = &rs.pubsub_token {
        c.envs([(PUBSUB_TOKEN, t.as_str())]);
    }
    c.envs(rs.minted.iter().map(|(k, v)| (k.as_str(), v.as_str())));
    c
}

/// The variable a declared administrator address reaches the bootstrap phases
/// in. The command line reads it inside double quotes, so the phase's shell
/// expands it once and never parses the address itself.
pub(crate) const OWNER_VAR: &str = "GOAT_BOOTSTRAP_OWNER_EMAIL";

/// The bootstrap owner's word on a phase's command line: `"$OWNER_EMAIL"` when no
/// administrator is declared, for that shell to expand as it always has;
/// otherwise `"$(printenv GOAT_BOOTSTRAP_OWNER_EMAIL)"`, the variable `phase_env`
/// sets. That is still data inside double quotes, and ops/scripts/standup-phase-run
/// refuses it by name when it is empty (a command copied by hand without it).
/// The owner word phase 11's step prints in its manual steps: a declared
/// address as data (as [`owner_word`]), else the placeholder itself, quoted, so
/// the step needs no OWNER_EMAIL in its shell, as the MANUAL row does not.
fn phase11_owner_word(owner: &str) -> String {
    if owner == "$OWNER_EMAIL" {
        "'$OWNER_EMAIL'".to_string()
    } else {
        owner_word(owner)
    }
}

/// The bootstrap owner a plan carries: a goatlite's lite.admin; else an exported
/// OWNER_EMAIL, which wins over deploy.owner; else deploy.owner; else the
/// placeholder "$OWNER_EMAIL", which phase 1's input scan refuses unset (GB-060).
/// ops/scripts/goat-standup.sh decides the same, and phase 1 scans its plan.
fn bootstrap_owner(
    lite_admin: Option<String>,
    owner_email_exported: bool,
    deploy_owner: Option<String>,
) -> String {
    lite_admin
        .or(if owner_email_exported {
            None
        } else {
            deploy_owner
        })
        .unwrap_or_else(|| "$OWNER_EMAIL".to_string())
}

fn owner_word(owner: &str) -> String {
    if owner == "$OWNER_EMAIL" {
        "\"$OWNER_EMAIL\"".to_string()
    } else {
        format!("\"$(printenv {OWNER_VAR})\"")
    }
}

/// The values a site's phases read from their environment rather than from
/// their command line: a declared administrator address, as data, and on a
/// joining site the names of its NetBird token and the founder's it takes.
fn phase_env(s: &Site) -> Vec<(&'static str, String)> {
    let mut env = if s.owner_email == "$OWNER_EMAIL" {
        Vec::new()
    } else {
        vec![(OWNER_VAR, s.owner_email.clone())]
    };
    // A joining site's NetBird token is the founder's (ADR 1274). The names only:
    // standup-phase-run hands the founder's value over under the site's own name,
    // after the store is loaded, in the phase's environment only.
    if let Some(f) = s.founder_var("NB_API_TOKEN") {
        env.push((
            "GOAT_JOINER_NB_TOKEN_AS",
            format!("{}_NB_API_TOKEN", s.upper),
        ));
        env.push(("GOAT_JOINER_NB_TOKEN_FROM", f));
    }
    env
}

/// `standup` on real hosts: the plan, printed; executed unless `--dry-run`.
/// Before any phase: each of the site's machines that declares a platform
/// family is one its type accepts (GB-376), and, for a run, every play the
/// site's optional machines converge with is in this tree (GB-377).
/// A founder's CA id is one value (GB-617): `mint-site-certs.sh` makes the CA
/// the site's cert manifest names (`ca.ca_id`), and phase 12 signs the portal's
/// certificate under `goat_ca_id` in the site's group_vars
/// (`portal_cert_sign_ca_id`). When both are set and differ, refuse before the
/// first phase, naming both files and values. A goatlite renders its own
/// group_vars and a joiner trusts its founder's CA, so neither is judged here;
/// a missing manifest is phase 4's to refuse.
fn check_ca_id(repo: &Path, s: &Site) -> Result<()> {
    if s.joiner || s.lite {
        return Ok(());
    }
    let manifest_rel = format!("ops/enrollment/manifests/{}-certs.yaml", s.site);
    let Some(ca_id) = std::fs::read_to_string(repo.join(&manifest_rel))
        .ok()
        .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
        .and_then(|m| {
            m.get("ca")?
                .get("ca_id")?
                .as_str()
                .map(|v| v.trim().to_string())
        })
        .filter(|v| !v.is_empty())
    else {
        return Ok(());
    };
    let dir = format!("ops/ansible/group_vars/{}", s.group);
    let mut files: Vec<std::path::PathBuf> = std::fs::read_dir(repo.join(&dir))
        .map(|rd| {
            rd.flatten()
                .map(|e| e.path())
                .filter(|p| p.extension().is_some_and(|x| x == "yml" || x == "yaml"))
                .collect()
        })
        .unwrap_or_default();
    files.sort();
    for f in files {
        // A templated value is Ansible's to resolve, not a CA id to compare.
        let Some(v) = gv_value(&f, "goat_ca_id").filter(|v| !v.contains("{{")) else {
            continue;
        };
        if v != ca_id {
            let vars_rel = format!(
                "{dir}/{}",
                f.file_name().unwrap_or_default().to_string_lossy()
            );
            return Err(goat_errors::coded(
                "GB-617",
                format!("{vars_rel} sets goat_ca_id: {v}, and {manifest_rel} names the site's CA ca.ca_id: {ca_id}. Phase 12 signs the portal's certificate under goat_ca_id, so both must name the CA mint-site-certs.sh made: set goat_ca_id in {vars_rel} to {ca_id}"),
            )
            .into());
        }
        return Ok(());
    }
    Ok(())
}

fn check_targets(repo: &Path, s: &Site, o: &Options) -> Result<()> {
    let gv = repo
        .join("ops/ansible/group_vars")
        .join(&s.group)
        .join("vars.yml");
    let declared: Vec<_> = s
        .targets
        .phase_14()
        .filter(|(_, k)| {
            matches!(
                gv_value(&gv, &k.declared_by).as_deref(),
                Some("True" | "true")
            )
        })
        .map(|(t, _)| t)
        .collect();
    let obs = s.targets.require("obs")?;
    if targets::any_family_declared(repo) {
        let built = std::iter::once(s.targets.require("core")?)
            .chain(s.obs.then_some(obs))
            .chain(declared.iter().copied());
        for t in built {
            for node in inventory_hosts(repo, &[&t.group(&s.site)], false) {
                s.targets
                    .check_family_in_group(repo, t, &s.site, &node, s.joiner)?;
            }
        }
    }
    // A service a type lists that it cannot have, before any phase (GB-384),
    // for the machines of the type phase 14 builds here.
    if in_range(14, o) && !o.obs_only {
        for t in declared
            .iter()
            .filter(|t| !inventory_hosts(repo, &[&t.group(&s.site)], false).is_empty())
        {
            for c in &t.services {
                let group = t.group(&s.site);
                if let crate::services::Service::Pinned(_) =
                    crate::services::on(repo, &t.name, c, o.env, &group)?
                {
                    // A run that would stop at phase 14 for a missing --ack
                    // stops here, before phase 1.
                    if let (false, (_, Some(why))) = (
                        o.dry_run,
                        crate::services::deploy_command(
                            repo,
                            &s.repo,
                            "standup",
                            c,
                            &crate::services::Onto {
                                goatnet: o.env,
                                group: &group,
                                node: None,
                            },
                            o.ack,
                        ),
                    ) {
                        return Err(crate::services::ack_refusal(why));
                    }
                }
            }
        }
    }
    if o.dry_run {
        return Ok(());
    }
    // A machine phase 14 builds has the inputs its type needs (GB-414), before
    // any phase of the run.
    if in_range(14, o) && !o.obs_only {
        for t in &declared {
            for node in inventory_hosts(repo, &[&t.group(&s.site)], false) {
                s.targets.declarations(repo, t, &s.site, &node)?;
            }
        }
    }
    targets::unverified_refusal(repo)?;
    // The legs of an obs host start at phases 2 and 9.
    if s.obs && (in_range(2, o) || in_range(9, o)) {
        if let Some(e) = targets::missing_play_refusal(
            repo,
            &obs.name,
            s.obs_legs.iter().flatten(),
            ". --skip-obs stands the site up without its obs host",
        ) {
            return Err(e);
        }
    }
    if in_range(14, o) && !o.obs_only {
        for t in declared
            .iter()
            .filter(|t| !inventory_hosts(repo, &[&t.group(&s.site)], false).is_empty())
        {
            let plays = || {
                t.phases
                    .iter()
                    .filter(|e| e.applies(s.joiner))
                    .flat_map(|e| &e.plays)
            };
            if let Some(e) = targets::missing_play_refusal(
                repo,
                &t.name,
                plays(),
                ". Phases 1 to 13 run without it: --to 13",
            ) {
                return Err(e);
            }
            if let Some(e) = targets::source_refusal(repo, t, plays()) {
                return Err(e);
            }
        }
    }
    Ok(())
}

/// A site that declares `goatnet_founder: false` joins a goatnet that already
/// has a founder, and its first machine is join-node's (phases 1 to 15), as is
/// every further machine there; standup builds a founder site only. Refused
/// before phase 1, so nothing is planned or run, and the refusal names the
/// command to run instead.
fn refuse_a_joiner(repo: &Path, env: &str, site: &str) -> Result<()> {
    let group = format!("{}_hosts", site.replace('-', "_"));
    let gv = repo
        .join("ops/ansible/group_vars")
        .join(&group)
        .join("vars.yml");
    if !gv_matches(&gv, "goatnet_founder", "false") {
        return Ok(());
    }
    Err(goat_errors::coded(
        "GB-611",
        format!("group_vars/{group}/vars.yml declares goatnet_founder: false, so {site} joins a goatnet that has a founder: join-node builds its first machine and every later one, and standup builds only a founder site. Run: goatbuilder join-node {env} --site {site} --node <first core> --class core --dry-run, then the same without --dry-run (docs/tutorials/02-first-federated-node.md)"),
    )
    .into())
}

pub fn standup(repo: &Path, o: &Options) -> Result<Report> {
    // A goatlite run (ADR 1213) declares its one environment in <repo>/goatlite.yaml,
    // not in this repository's own config; either file may declare the environment,
    // and a checkout with no config of its own (the open-source export) has only the first.
    let lite_cfg = resolve_lite(repo, o.site)?;
    let own = repo.join("ops/goatbuilder/goatbuilder.yaml");
    let cfg = if lite_cfg.is_some() && !own.is_file() {
        None
    } else {
        Some(config::load(&own)?)
    };
    let env = cfg
        .iter()
        .flat_map(|c| c.environments.iter())
        .find(|e| e.name == o.env)
        .or_else(|| {
            lite_cfg
                .as_ref()
                .and_then(|c| c.environments.iter().find(|e| e.name == o.env))
        });
    let Some(env) = env else {
        let mut declared: Vec<&str> = cfg
            .iter()
            .flat_map(|c| c.environments.iter())
            .map(|e| e.name.as_str())
            .collect();
        declared.extend(
            lite_cfg
                .iter()
                .flat_map(|c| c.environments.iter().map(|e| e.name.as_str())),
        );
        return Err(goat_errors::coded(
            "GB-241",
            format!("unknown environment \"{}\"; declared: {declared:?}", o.env),
        )
        .into());
    };
    if !env.sites.is_empty() && !env.sites.iter().any(|s| s.name == o.site) {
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
    }
    refuse_a_joiner(repo, o.env, o.site)?;
    let s = read_site(repo, o)?;
    let resume = format!("goatbuilder standup {} --site {}", o.env, s.site);
    let (from, to) = if o.obs_only { (1, 14) } else { (o.from, o.to) };
    let o = &Options { from, to, ..*o };
    check_targets(repo, &s, o)?;
    check_ca_id(repo, &s)?;
    let planned = plan(repo, &s, o, &resume);
    let events = if o.parallel {
        planned
    } else {
        sequential(planned)
    };
    let bundle_line = match o.bundle {
        Some(b) => Some(crate::bundle::check_for(b, o.env, o.site)?),
        None => None,
    };
    if let Some(b) = o.bundle {
        // An offline run fetches nothing: the bundle covers it, or the run stops
        // here, before phase 1, naming each item it lacks (GB-548).
        if std::env::var("GOAT_DEPLOY_OFFLINE").is_ok_and(|v| v == "1") {
            crate::bundle_coverage::check(repo, b, o.site)?;
        }
    }
    // Every value the run uses, with its source (gate row F2): the run record
    // carries it, and a dry run prints it. A secret by its source only.
    // Listing reads the secrets posture; a dry run prints those probes too.
    let (listed, listing_probes) = crate::secrets::probes_of(|| {
        crate::inputs::standup::site_inputs(repo, &s, o, &|k: &str| std::env::var(k).ok())
    });
    crate::inputs::record(&listed);
    let mut checks = vec![row(
        "banner",
        format!(
            "standup: site={}  group={}  profile={}  obs={}  {}",
            s.site,
            s.group,
            s.profile,
            if s.obs {
                format!("{} (parallel leg)", s.obs_group)
            } else {
                format!("none — {}", s.obs_why)
            },
            if o.dry_run {
                "(DRY RUN — nothing executes)"
            } else {
                ""
            }
        ),
    )];
    // The bundle's signature, or that it has none (ADR 1279 decision 4).
    checks.extend(bundle_line.map(|l| row("note", l)));
    // A goatlite's surface is not authored: phase 1 renders it from goatlite.yaml.
    if !o.obs_only && !s.group_vars_exists && !s.lite {
        checks.push(Check { name: "banner".into(), ok: true, detail: format!("!! ops/ansible/group_vars/{} does not exist. This goatnet has no config surface yet, so nothing below can run. Author it first — it is a FILE INVENTORY (~30 files), not a single vars.yml: ops/scripts/standup-config-preflight.py {} --scaffold-plan; an inventory group [{}]; a cert manifest ops/enrollment/manifests/{}-certs.yaml (copy TEMPLATE-certs.yaml). Full pre-phase list: docs/operations/goatnet-standup.md §\"Before phase 1\".", s.group, s.group, s.group, s.site), fix: None });
    }
    // Fresh source (C3): once, before phase 1 touches a host. Every play then goes
    // through ansible-preflight.sh judged against the same trunk commit, so a merge
    // landing during a long standup does not stop it half way.
    // A dry run names its probes: the secrets posture, which on a LAN site it
    // ran itself in read_site (its answer decides the phase-11 pause), and the
    // fresh-source check, which only a real run starts.
    if o.dry_run {
        if s.profile == "lan" || s.joiner {
            checks.push(row(
                "probe-ran",
                crate::secrets::available_cmd(repo, &s.nb_token_names()).line(),
            ));
        }
        // read_site asked the posture which store is in force on a declared
        // founder (its answer decides whether phase 11 mints, ADR 1274).
        if !s.joiner
            && declares_founder(
                &repo
                    .join("ops/ansible/group_vars")
                    .join(&s.group)
                    .join("vars.yml"),
                s.lite,
            )
        {
            checks.push(row("probe-ran", crate::secrets::store_cmd(repo).line()));
        }
        checks.extend(listing_probes.iter().map(|l| row("probe-ran", l.clone())));
        checks.extend(crate::fresh::release_tag_probe(repo).map(|c| row("probe-ran", c.line())));
        checks.push(row("probe", crate::fresh::command(repo).line()));
    }
    let mut rs = RunState::from_operator();
    rs.withhold();
    if !o.dry_run {
        let f = crate::fresh::check(repo)?;
        let refused = f.refused();
        if !f.trunk.is_empty() {
            rs.trunk = Some(f.trunk.clone());
        }
        checks.push(f.check);
        if refused {
            return Ok(Report::new("standup", checks, crate::EXIT_REFUSED));
        }
    }

    let mut legs: BTreeMap<&'static str, (std::process::Child, String)> = BTreeMap::new();
    let mut pulling: Option<(std::process::Child, String)> = None;
    let mut renewing: Option<(Background, String)> = None;
    let mut timings: Vec<(u32, String, u64)> = Vec::new();
    let dag = load_dag(repo);
    let mut queue: Vec<Queued> = Vec::new();
    let run_started = std::time::Instant::now();
    let timing_file = format!("standup-{}-timings.tsv", s.site);
    // A run resumed after the operator step closes that step's open row first,
    // with the wall time the person took.
    if !o.dry_run {
        let now = chrono::Utc::now().naive_utc();
        if let Some(secs) = close_operator_stop(&s.state_dir, &timing_file, o.from, now) {
            checks.push(row(
                "time",
                format!("phase 11 (the operator step) took {secs}s"),
            ));
            timings.push((11, "the operator step".into(), secs));
        }
        checks.extend(record_controller(
            &s.state_dir,
            &timing_file,
            o.from,
            &crate::controller::read(),
        ));
    }
    let mut exit = EXIT_OK;
    // A run that starts past the mint (--from 13 or 14) runs no step that hands
    // later steps the service tokens earlier phases minted, and the acceptance
    // reads them. Load them once, before any step; a required token the store
    // does not hold stops the run here, named (GB-394).
    // A run that starts past phase 1 (--from N) skips phase 1's lock gate: the
    // lock is checked here instead, before any step (ADR 1294). A goatlite has none.
    if !o.dry_run && !s.lite && o.from > 1 && exit == EXIT_OK {
        if let Some(refusal) = lock_before_resume(repo, &s.group) {
            checks.push(Check { name: "failed".into(), ok: false, detail: refusal, fix: Some(format!("goatbuilder lock status; the lock is checked before any step of a run that starts past phase 1 ({resume} --from {})", o.from)) });
            exit = EXIT_REFUSED;
        }
    }
    if !o.dry_run && !o.obs_only && o.from > 12 && o.to >= 13 {
        match resumed_tokens(repo, &s, &rs) {
            Ok(got) => {
                rs.minted = got;
                rs.withhold();
            }
            Err(missing) => {
                checks.push(Check {
                    name: "failed".into(),
                    ok: false,
                    detail: missing,
                    fix: Some(
                        "resume from phase 12, which mints what is missing: --from 12".into(),
                    ),
                });
                exit = EXIT_REFUSED;
            }
        }
    }
    // Drawn in the order the run below executes: a phase-12 step that is not
    // queued runs where it stands, before the queued ones of its block.
    let drawn = run_order(&events, &load_dag(repo), o);
    checks.extend(
        draw(
            &drawn,
            &load_dag(repo),
            &alone_steps(repo),
            &phase_names(repo),
            o,
            &s.site,
            crate::rungraph::charset(),
        )
        .into_iter()
        .map(|l| row("graph", l)),
    );
    crate::progress::graph(graph_event(&events, &load_graph(repo), o));
    'run: for ev in &events {
        if exit != EXIT_OK {
            break 'run;
        }
        let leaving_12 = !matches!(ev, Event::Phase(ph) if ph.n == 12);
        if leaving_12 && !queue.is_empty() {
            let failed = flush_waves(repo, &s, &mut rs, &mut queue, &mut checks, &mut timings)?;
            if !failed.is_empty() {
                let prof = if s.profile != "lan" {
                    format!(" --profile {}", s.profile)
                } else {
                    String::new()
                };
                checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Phase 12 FAILED: {} (GB-331). Steps in that wave that passed stay done; no later wave has run.", failed.join(", ")), fix: Some(format!("every phase-12 step is idempotent: fix each failure named above, then resume: {resume} --from 12 --parallel{prof}")) });
                exit = EXIT_REFUSED;
                break 'run;
            }
        }
        match ev {
            Event::Skip {
                n,
                kind,
                label,
                lines,
            } => {
                checks.push(row("phase", format!("=== Phase {n} [{kind}] {label} ===")));
                for l in lines {
                    checks.push(row("note", l.clone()));
                }
            }
            Event::LegStart {
                leg,
                label,
                cmd,
                log,
            } => {
                checks.push(row(
                    "leg",
                    format!("=== Observability leg \"{leg}\" [A ∥] {label} ==="),
                ));
                checks.push(row("cmd", cmd.clone()));
                checks.push(row("note", format!("(log: {log})")));
                if o.dry_run {
                    continue;
                }
                if let Some(d) = Path::new(log).parent() {
                    std::fs::create_dir_all(d).map_err(|e| {
                        goat_errors::coded(
                            "GB-254",
                            format!("{}: {e}", std::path::Path::new(&(d)).display()),
                        )
                    })?;
                }
                let f = std::fs::File::create(log).map_err(|e| {
                    goat_errors::coded(
                        "GB-254",
                        format!("{}: {e}", std::path::Path::new(&(log)).display()),
                    )
                })?;
                crate::runner::phase(&format!("observability-leg-{leg}"), label, "");
                let child = site_phase_command(repo, &s, cmd, &rs)
                    .current_dir(repo)
                    .stdin(Stdio::null())
                    .stdout(Stdio::from(f.try_clone().map_err(|e| {
                        goat_errors::coded("GB-254", format!("{log}: {e}"))
                    })?))
                    .stderr(Stdio::from(f))
                    .logged_at(log)
                    .spawn()
                    .map_err(|e| {
                        goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                    })?;
                legs.insert(leg, (child, log.clone()));
            }
            Event::PullStart { label, cmd, log } => {
                checks.push(row("phase", format!("=== Image pull [A ∥] {label} ===")));
                checks.push(row("cmd", cmd.clone()));
                checks.push(row("note", format!("(log: {log})")));
                if o.dry_run {
                    continue;
                }
                if let Some(d) = Path::new(log).parent() {
                    std::fs::create_dir_all(d).map_err(|e| {
                        goat_errors::coded(
                            "GB-254",
                            format!("{}: {e}", std::path::Path::new(&(d)).display()),
                        )
                    })?;
                }
                let f = std::fs::File::create(log).map_err(|e| {
                    goat_errors::coded(
                        "GB-254",
                        format!("{}: {e}", std::path::Path::new(&(log)).display()),
                    )
                })?;
                crate::runner::phase("image-pull", label, "");
                let child = site_phase_command(repo, &s, cmd, &rs)
                    .current_dir(repo)
                    .stdin(Stdio::null())
                    .stdout(Stdio::from(f.try_clone().map_err(|e| {
                        goat_errors::coded("GB-254", format!("{log}: {e}"))
                    })?))
                    .stderr(Stdio::from(f))
                    .logged_at(log)
                    .spawn()
                    .map_err(|e| {
                        goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                    })?;
                pulling = Some((child, log.clone()));
            }
            Event::PullJoin { at } => {
                if o.dry_run {
                    checks.push(row(
                        "phase",
                        format!("=== join the image pull before phase {at} ==="),
                    ));
                    continue;
                }
                let Some((mut child, log)) = pulling.take() else {
                    continue;
                };
                checks.push(row(
                    "phase",
                    format!("=== join the image pull before phase {at} (waiting) ==="),
                ));
                let status = child.wait().map_err(|e| {
                    goat_errors::coded("GB-322", format!("could not wait for bash: {e}"))
                })?;
                crate::runner::background_done(&log, status.code());
                let text = std::fs::read_to_string(&log).unwrap_or_default();
                let tail: Vec<String> = text
                    .lines()
                    .rev()
                    .take(25)
                    .map(String::from)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                    .collect();
                for l in tail {
                    checks.push(row("log", format!("| {l}")));
                }
                // With a bundle, each image the pull still fetched is one the bundle lacked.
                if o.bundle.is_some() {
                    for img in fetched_images(&text) {
                        checks.push(row(
                            "fetched",
                            format!("fetched over the network, not in the bundle: {img}"),
                        ));
                    }
                }
                if !status.success() {
                    let rc = status.code().unwrap_or(1);
                    let prof = if s.profile != "lan" {
                        format!(" --profile {}", s.profile)
                    } else {
                        String::new()
                    };
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Image pull FAILED — exit {rc} (GB-333; full log: {log}). Phase {at} and every later phase run these images, so the run stops here; the log names each image that could not be pulled."), fix: Some(format!("a private package needs GHCR_READ_TOKEN on the laptop (phase 2 logs the box in with it); a pin naming an image the registry no longer has needs a new pin in ops/pins/. Then resume: {resume} --from {at}{prof}")) });
                    checks.extend(interpreted("image-pull", Some(&log)));
                    exit = EXIT_REFUSED;
                    break 'run;
                }
            }
            Event::RenewalStart { label, cmd, log } => {
                checks.push(row(
                    "phase",
                    format!("=== Relay renewal proof [A ∥] {label} ==="),
                ));
                checks.push(row("cmd", cmd.clone()));
                checks.push(row("note", format!("(log: {log})")));
                if o.dry_run {
                    continue;
                }
                if let Some(d) = Path::new(log).parent() {
                    std::fs::create_dir_all(d).map_err(|e| {
                        goat_errors::coded("GB-254", format!("{}: {e}", d.display()))
                    })?;
                }
                let f = std::fs::File::create(log)
                    .map_err(|e| goat_errors::coded("GB-254", format!("{log}: {e}")))?;
                crate::runner::phase("relay-renewal-proof", label, "");
                let mut c = site_phase_command(repo, &s, cmd, &rs);
                c.current_dir(repo)
                    .stdin(Stdio::null())
                    .stdout(Stdio::from(f.try_clone().map_err(|e| {
                        goat_errors::coded("GB-254", format!("{log}: {e}"))
                    })?))
                    .stderr(Stdio::from(f))
                    .logged_at(log);
                let bg = Background::spawn(c, std::process::id()).map_err(|e| {
                    goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                })?;
                renewing = Some((bg, log.clone()));
            }
            Event::RenewalJoin { at } => {
                if o.dry_run {
                    checks.push(row(
                        "phase",
                        format!("=== join the relay renewal proof before phase {at} ==="),
                    ));
                    continue;
                }
                let Some((mut bg, log)) = renewing.take() else {
                    continue;
                };
                let Some(mut child) = bg.take() else { continue };
                checks.push(row(
                    "phase",
                    format!("=== join the relay renewal proof before phase {at} (waiting) ==="),
                ));
                let status = child.wait().map_err(|e| {
                    goat_errors::coded("GB-322", format!("could not wait for bash: {e}"))
                })?;
                crate::runner::background_done(&log, status.code());
                let tail: Vec<String> = std::fs::read_to_string(&log)
                    .unwrap_or_default()
                    .lines()
                    .rev()
                    .take(25)
                    .map(String::from)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                    .collect();
                for l in tail {
                    checks.push(row("log", format!("| {l}")));
                }
                if !status.success() {
                    let rc = status.code().unwrap_or(1);
                    let prof = if s.profile != "lan" {
                        format!(" --profile {}", s.profile)
                    } else {
                        String::new()
                    };
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Relay renewal proof FAILED — exit {rc} (GB-500; full log: {log}). The relay's certificate cannot be renewed unattended; phases up to {at} have run, and the run stops before acceptance."), fix: Some(format!("fix the cause the log names (the DNS-01 token's scope or the challenge record are the usual ones), then: {resume} --from 7{prof}")) });
                    checks.extend(interpreted("relay-renewal-proof", Some(&log)));
                    exit = EXIT_REFUSED;
                    break 'run;
                }
            }
            Event::LegJoin { leg, at } => {
                if o.dry_run {
                    checks.push(row(
                        "leg",
                        format!("=== join observability leg \"{leg}\" before phase {at} ==="),
                    ));
                    continue;
                }
                let Some((mut child, log)) = legs.remove(leg) else {
                    continue;
                };
                checks.push(row(
                    "leg",
                    format!("=== join observability leg \"{leg}\" before phase {at} (waiting) ==="),
                ));
                let status = child.wait().map_err(|e| {
                    goat_errors::coded("GB-322", format!("could not wait for bash: {e}"))
                })?;
                crate::runner::background_done(&log, status.code());
                let tail: Vec<String> = std::fs::read_to_string(&log)
                    .unwrap_or_default()
                    .lines()
                    .rev()
                    .take(25)
                    .map(String::from)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                    .collect();
                for l in tail {
                    checks.push(row("log", format!("| {l}")));
                }
                if !status.success() {
                    let rc = status.code().unwrap_or(1);
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Observability leg \"{leg}\" FAILED — exit {rc} (GB-334; full log: {log}). The core phases up to {at} have run; phase {at} needs this leg, so the run stops here."), fix: Some(format!("fix the cause (the log names it; obs_scrape_targets unset is the usual one for the stack leg), then: {resume} --obs-only && {resume} --from {at}")) });
                    checks.extend(interpreted(&format!("observability-leg-{leg}"), Some(&log)));
                    exit = EXIT_REFUSED;
                    break 'run;
                }
            }
            Event::Phase(ph) => {
                if !in_range(ph.n, o) {
                    continue;
                }
                checks.push(row(
                    "phase",
                    format!("=== Phase {} [{}] {} ===", ph.n, ph.kind, ph.label),
                ));
                checks.push(row("cmd", ph.cmd.clone()));
                let step = if ph.n == 12 {
                    dag_lookup(&dag, &ph.label)
                } else {
                    None
                };
                if let Some(d) = step {
                    checks.push(row(
                        "note",
                        format!(
                            "needs: {}",
                            if d.needs.is_empty() {
                                "nothing".to_string()
                            } else {
                                d.needs.join(" ")
                            }
                        ),
                    ));
                }
                if o.dry_run {
                    continue;
                }
                if let (true, Some(d)) = (o.parallel, step) {
                    queue.push(Queued {
                        id: d.id.clone(),
                        needs: d.needs.clone(),
                        label: ph.label.clone(),
                        cmd: ph.cmd.clone(),
                    });
                    checks.push(row("note", "(queued for the phase-12 waves)".into()));
                    continue;
                }
                if ph.kind == "MANUAL" {
                    checks.push(row(
                        "note",
                        format!(
                            "^ OPERATOR STEP — run the above, then re-run with --from {}",
                            ph.n + 1
                        ),
                    ));
                    crate::runner::stopped(&ph.n.to_string(), &ph.label, &format!("an operator step: do it as the run's table shows, then re-run with --from {}", ph.n + 1));
                    // The person's work happens between this process and the
                    // next: an open row, closed by the run resumed after it.
                    record_stop(&s.state_dir, &timing_file, ph.n, &ph.label, "operator");
                    break 'run;
                }
                let t0 = std::time::Instant::now();
                crate::runner::phase(&ph.n.to_string(), &ph.label, "");
                let status = site_phase_command(repo, &s, &ph.cmd, &rs)
                    .current_dir(repo)
                    .status()
                    .map_err(|e| {
                        goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                    })?;
                let secs = t0.elapsed().as_secs();
                let rc_now = status.code().unwrap_or(1);
                checks.push(row(
                    "time",
                    format!("phase {} took {secs}s (exit {rc_now})", ph.n),
                ));
                timings.push((ph.n, ph.label.clone(), secs));
                // F5: the failed phase's output, matched against the error catalog
                // (explain_phase::failed_phase), as federate does; the runner kept it
                // in a log. Its code is the row's cause.
                let phase_id = ph.n.to_string();
                let log = if status.success() {
                    None
                } else {
                    crate::explain_phase::runner_log(&phase_id)
                };
                let cause = if status.success() {
                    "ok".to_string()
                } else {
                    crate::explain_phase::cause("standup", &phase_id, log.as_deref())
                };
                record_timing(
                    &s.state_dir,
                    &timing_file,
                    ph.n,
                    &ph.label,
                    secs,
                    rc_now,
                    &cause,
                );
                if !status.success() {
                    let rc = status.code().unwrap_or(1);
                    let prof = if s.profile != "lan" {
                        format!(" --profile {}", s.profile)
                    } else {
                        String::new()
                    };
                    checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Phase {} (\"{}\") FAILED — exit {rc} (GB-331). No later phase has run; the site is left partway through phase {}. Read the error above; docs/operations/goatnet-standup.md \"The run\" table has this phase's \"Worked when\" and the Troubleshooting table lists the common failures by symptom + fix.", ph.n, ph.label, ph.n), fix: Some(format!("fix the cause, then resume — every phase is idempotent: {resume} --from {}{prof}", ph.n)) });
                    // No row when standup's phase catalog has no such phase.
                    checks.extend(interpreted(&phase_id, log.as_deref()));
                    exit = EXIT_REFUSED;
                    break 'run;
                }
                // The mint stored its tokens and wrote references; the steps after it
                // read their environment. Hand them the tokens from here on.
                if is_identity_mint(&ph.cmd) {
                    rs.minted = minted_tokens(repo, &s, &ph.cmd, &rs);
                    rs.withhold();
                }
                // The bot step loaded its token into its own shell; this process runs every
                // later phase in a fresh one, so load the same one variable here and go on.
                if ph.stop_after && rs.pubsub_token.is_none() {
                    rs.pubsub_token = envrc_export(repo, PUBSUB_TOKEN);
                    rs.withhold();
                }
                if ph.stop_after && rs.pubsub_token.is_none() {
                    checks.push(row("note", format!("stopped after this phase on purpose: reload the environment it wrote, then resume: {resume} --from {}", ph.n)));
                    record_stop(&s.state_dir, &timing_file, ph.n, &ph.label, "stopped");
                    break 'run;
                }
            }
        }
    }
    if exit == EXIT_OK && !queue.is_empty() {
        let failed = flush_waves(repo, &s, &mut rs, &mut queue, &mut checks, &mut timings)?;
        if !failed.is_empty() {
            checks.push(Check {
                name: "failed".into(),
                ok: false,
                detail: format!("!! Phase 12 FAILED: {} (GB-331).", failed.join(", ")),
                fix: Some(format!(
                    "fix each failure named above, then resume: {resume} --from 12 --parallel"
                )),
            });
            exit = EXIT_REFUSED;
        }
    }
    if o.dry_run {
        checks.extend(crate::inputs::rows(&listed));
        let manual = if s.phase11_mint {
            "Phase 11 mints the bootstrap NetBird identity itself (ADR 1274); no step pauses the run."
        } else {
            "The one manual step (phase 11 first login) pauses the run; resume with --from <next>."
        };
        checks.push(row("footer", format!("PLAN complete ({} profile). Remove --dry-run to execute. {manual} Read docs/operations/goatnet-standup.md first.", s.profile)));
    } else if o.obs_only && exit == EXIT_OK {
        checks.push(row("footer", format!("obs leg complete for {}.", s.site)));
    }
    if !o.dry_run && !timings.is_empty() {
        let mut line = timing_summary(&timings, run_started.elapsed().as_secs());
        // The founder run's numbers, across every resume, from the record.
        let record =
            std::fs::read_to_string(Path::new(&s.state_dir).join(&timing_file)).unwrap_or_default();
        if let Some(ev) = run_evidence(&record, chrono::Utc::now().naive_utc()) {
            line.push_str(&format!("; {ev}"));
        }
        checks.push(row("timings", line));
    }
    // One that has ended already gets its step's end; one still running ends as
    // not waited for (runner::end).
    if let Some((mut child, log)) = pulling {
        if let Ok(Some(st)) = child.try_wait() {
            crate::runner::background_done(&log, st.code());
        }
        checks.push(row(
            "note",
            format!("the image pull is still running in the background (log: {log})"),
        ));
    }
    // A leg still running when the run stopped early is left to finish; its log names it.
    for (leg, (mut child, log)) in legs {
        if let Ok(Some(st)) = child.try_wait() {
            crate::runner::background_done(&log, st.code());
        }
        checks.push(row(
            "note",
            format!("obs leg {leg} still running in the background (log: {log})"),
        ));
    }
    let mut r = Report::new("standup", checks, EXIT_REFUSED);
    r.exit = exit;
    r.ok = exit == EXIT_OK;
    Ok(r)
}

// ---------------------------------------------------------------------------
// The rehearsal on a fixture.
// ---------------------------------------------------------------------------

/// `standup:` in the fixture's converger.yaml: the site, its classes'
/// machines, and the doctrine's phase order as class → components.
#[derive(Debug, Deserialize)]
struct MockScript {
    standup: MockStandup,
}

#[derive(Debug, Deserialize)]
struct MockStandup {
    env: String,
    site: String,
    /// Class → machines. A key `<site>/<class>` names another site's class: a
    /// joiner's standup changes its founder (the founder-side mirror, phase 7),
    /// and the rehearsal records that on the founder's machines.
    classes: BTreeMap<String, Vec<String>>,
    phases: Vec<MockPhase>,
    /// Records an earlier standup left on this environment that `status` must
    /// still expect, as component → machines — a joiner's rehearsal starts from
    /// a goatnet whose founder already converged.
    #[serde(default)]
    carried: BTreeMap<String, Vec<String>>,
}

#[derive(Debug, Deserialize)]
struct MockPhase {
    phase: u32,
    class: String,
    components: Vec<String>,
}

/// What a fixture rehearsal honours from the command line, as a real run does.
#[derive(Clone, Copy)]
pub struct MockRun {
    pub dry_run: bool,
    pub from: u32,
    pub to: u32,
}

impl MockRun {
    /// A real rehearsal of every phase.
    #[cfg(test)]
    pub const ALL: MockRun = MockRun {
        dry_run: false,
        from: 1,
        to: u32::MAX,
    };
}

/// Observations per machine before a pending machine is called not converged.
const MOCK_MAX_TICKS: u32 = 8;

/// The class scope a fixture declares, as component → the machines that carry
/// it; `None` when the fixture rehearses no standup (every machine carries
/// every component, as `fixtures/basic/` does). `status` reads this so a
/// component declared for one class is never reported pending on another.
pub fn class_scope(root: &Path) -> Option<BTreeMap<String, Vec<String>>> {
    let text = std::fs::read_to_string(root.join("converger.yaml")).ok()?;
    let script: MockScript = serde_yaml::from_str(&text).ok()?;
    let mut out: BTreeMap<String, Vec<String>> = BTreeMap::new();
    for (c, machines) in &script.standup.carried {
        let e = out.entry(c.clone()).or_default();
        for m in machines {
            if !e.contains(m) {
                e.push(m.clone());
            }
        }
    }
    for ph in &script.standup.phases {
        let machines = script
            .standup
            .classes
            .get(&ph.class)
            .cloned()
            .unwrap_or_default();
        for c in &ph.components {
            let e = out.entry(c.clone()).or_default();
            for m in &machines {
                if !e.contains(m) {
                    e.push(m.clone());
                }
            }
        }
    }
    Some(out)
}

/// `standup --mock <fixture>`: declare every component for every class, in
/// the phase order the fixture states, converge each through the scripted
/// converger, verify every record, and report declared → verified time.
pub fn mock(
    fixture: &mut Fixture,
    env: &str,
    site: &str,
    actor: &str,
    run: MockRun,
) -> Result<Report> {
    let text = std::fs::read_to_string(fixture.root.join("converger.yaml")).map_err(|e| {
        goat_errors::coded(
            "GB-254",
            format!(
                "{}: {e}",
                std::path::Path::new(&(fixture.root.join("converger.yaml"))).display()
            ),
        )
    })?;
    let script: MockScript = serde_yaml::from_str(&text)
        .map_err(|e| goat_errors::coded("GB-024", format!("converger.yaml has no standup: section (goatbuilder-conformance.md §\"Rehearsing a standup on the fixture\"): {e}")))?;
    let m = script.standup;
    if m.env != env {
        return Err(goat_errors::coded(
            "GB-249",
            format!("the fixture rehearses environment '{}', not '{env}'", m.env),
        )
        .into());
    }
    if m.site != site {
        return Err(goat_errors::coded(
            "GB-249",
            format!("the fixture rehearses site '{}', not '{site}'", m.site),
        )
        .into());
    }
    let declared_site = fixture
        .config
        .environments
        .iter()
        .find(|e| e.name == env)
        .and_then(|e| e.sites.iter().find(|s| s.name == site));
    let Some(declared_site) = declared_site else {
        return Err(goat_errors::coded(
            "GB-247",
            format!("site '{site}' is not declared for environment '{env}' in goatbuilder.yaml"),
        )
        .into());
    };
    let env_sites = &fixture
        .config
        .environments
        .iter()
        .find(|e| e.name == env)
        .expect("found above")
        .sites;
    for ph in &m.phases {
        if let Some((other, class)) = ph.class.split_once('/') {
            // Another site's class: only the founder this joiner attaches to.
            if declared_site.joins.as_deref() != Some(other) {
                return Err(goat_errors::coded("GB-249", format!("phase {}: class '{}' names site '{other}', but '{site}' joins {} — a standup may touch only the founder it attaches to", ph.phase, ph.class, declared_site.joins.as_deref().map(|j| format!("'{j}'")).unwrap_or_else(|| "no site".into()))).into());
            }
            let Some(founder) = env_sites.iter().find(|s| s.name == other) else {
                return Err(goat_errors::coded(
                    "GB-247",
                    format!(
                        "phase {}: site '{other}' is not declared for environment '{env}'",
                        ph.phase
                    ),
                )
                .into());
            };
            if !founder.classes.contains_key(class) {
                return Err(goat_errors::coded("GB-247", format!("phase {}: class '{class}' is not declared at site '{other}' in goatbuilder.yaml", ph.phase)).into());
            }
        } else if !declared_site.classes.contains_key(&ph.class) {
            return Err(goat_errors::coded(
                "GB-247",
                format!(
                    "phase {}: class '{}' is not declared at site '{site}' in goatbuilder.yaml",
                    ph.phase, ph.class
                ),
            )
            .into());
        }
        if !m.classes.contains_key(&ph.class) {
            return Err(goat_errors::coded(
                "GB-249",
                format!(
                    "phase {}: class '{}' has no machines in converger.yaml standup.classes",
                    ph.phase, ph.class
                ),
            )
            .into());
        }
    }
    // A dry run records nothing, so it needs no actor.
    if !run.dry_run {
        crate::verbs::attributed(actor)?;
    }
    let started = std::time::Instant::now();
    let mut checks = Vec::new();
    let mut all_converged = true;
    let mut machines_touched = std::collections::BTreeSet::new();
    let mut components = 0usize;
    for ph in m
        .phases
        .iter()
        .filter(|ph| ph.phase >= run.from && ph.phase <= run.to)
    {
        let machines = &m.classes[&ph.class];
        checks.push(row(
            "phase",
            format!(
                "=== Phase {} [{}] {} ===",
                ph.phase,
                ph.class,
                ph.components.join(", ")
            ),
        ));
        for component in &ph.components {
            components += 1;
            let declared = fixture.declared_ref(env, component)?;
            if !declared.contains("@sha256:") {
                checks.push(Check {
                    name: format!("{env}/{site}/{}/{component}/declaration", ph.class),
                    ok: false,
                    detail: format!("{declared} is a mutable tag; a standup declares digests (C1)"),
                    fix: Some(
                        "pin the declaration to <image>@sha256:<digest> in declared/pins.yaml"
                            .into(),
                    ),
                });
                all_converged = false;
                continue;
            }
            if run.dry_run {
                machines_touched.extend(machines.iter().cloned());
                checks.push(row(
                    &format!("{env}/{site}/{}/{component}/plan", ph.class),
                    format!(
                        "DRY: would publish {} and observe {} machine(s)",
                        crate::verbs::short(&declared),
                        machines.len()
                    ),
                ));
                continue;
            }
            let serial = fixture
                .converger
                .publish(env, component, &declared, actor)?;
            checks.push(row(
                &format!("{env}/{site}/{}/{component}/publish", ph.class),
                format!(
                    "serial {serial}: {} by {actor}",
                    crate::verbs::short(&declared)
                ),
            ));
            let mut ticks = 0;
            loop {
                ticks += 1;
                let observed =
                    fixture
                        .converger
                        .observe_on(env, component, &declared, Some(machines))?;
                let pending = observed
                    .values()
                    .any(|o| *o == crate::converger::Outcome::Pending);
                if !pending || ticks >= MOCK_MAX_TICKS {
                    break;
                }
            }
            for machine in machines {
                machines_touched.insert(machine.clone());
                let name = format!("{env}/{site}/{}/{machine}/{component}", ph.class);
                match fixture.converger.read_record(env, machine, component) {
                    Ok(Some(r)) if r.reference == declared => checks.push(row(
                        &name,
                        format!(
                            "converged on {} after {ticks} observation{}",
                            crate::verbs::short(&declared),
                            if ticks == 1 { "" } else { "s" }
                        ),
                    )),
                    Ok(_) => {
                        all_converged = false;
                        checks.push(Check {
                            name,
                            ok: false,
                            detail: format!("pending after {ticks} observations"),
                            fix: None,
                        });
                    }
                    Err(e) => {
                        all_converged = false;
                        checks.push(Check {
                            name,
                            ok: false,
                            detail: format!("unknown: {e}"),
                            fix: None,
                        });
                    }
                }
            }
        }
    }
    let elapsed = started.elapsed();
    if run.dry_run {
        checks.push(row(
            "plan",
            format!(
                "DRY: {components} component(s) on {} machine(s); nothing was published or read",
                machines_touched.len()
            ),
        ));
    } else {
        checks.push(row(
            "measured",
            format!(
                "declared → verified: {} component{} on {} machine{} in {} ms{}",
                components,
                if components == 1 { "" } else { "s" },
                machines_touched.len(),
                if machines_touched.len() == 1 { "" } else { "s" },
                elapsed.as_millis(),
                if all_converged {
                    " — every record names its declared ref"
                } else {
                    " — NOT every record names its declared ref (exit 3)"
                }
            ),
        ));
    }
    let exit = if checks.iter().any(|c| c.fix.is_some()) {
        EXIT_REFUSED
    } else if all_converged {
        EXIT_OK
    } else {
        EXIT_NOT_CONVERGED
    };
    let mut r = Report::new("standup", checks, exit);
    r.exit = exit;
    r.ok = exit == EXIT_OK;
    Ok(r)
}

// ---------------------------------------------------------------------------
// teardown — standup's mirror: a site from verified to nothing, records kept.
// ---------------------------------------------------------------------------

/// `teardown --mock <fixture>`: every component the site's standup declared,
/// in REVERSE phase order, gets an `action: teardown` row on each machine of
/// its class. Nothing earlier in any record is removed (history is evidence),
/// and `status` afterwards reads the site as torn down, not as pending.
pub fn teardown_mock(fixture: &mut Fixture, env: &str, site: &str, run: MockRun) -> Result<Report> {
    let text = std::fs::read_to_string(fixture.root.join("converger.yaml")).map_err(|e| {
        goat_errors::coded(
            "GB-254",
            format!(
                "{}: {e}",
                std::path::Path::new(&(fixture.root.join("converger.yaml"))).display()
            ),
        )
    })?;
    let script: MockScript = serde_yaml::from_str(&text).map_err(|e| {
        goat_errors::coded(
            "GB-024",
            format!("converger.yaml has no standup: section: {e}"),
        )
    })?;
    let m = script.standup;
    if m.env != env || m.site != site {
        return Err(goat_errors::coded(
            "GB-249",
            format!(
                "the fixture rehearses {}/{}, not {env}/{site}",
                m.env, m.site
            ),
        )
        .into());
    }
    let started = std::time::Instant::now();
    let mut checks = Vec::new();
    let mut rows = 0usize;
    for ph in m
        .phases
        .iter()
        .rev()
        .filter(|ph| ph.phase >= run.from && ph.phase <= run.to)
    {
        // Another site's class (a joiner's founder-side mirror) is not this
        // site's to remove: the founder keeps running.
        if ph.class.contains('/') {
            checks.push(row(
                "skip",
                format!(
                    "phase {} [{}]: another site's class — left running",
                    ph.phase, ph.class
                ),
            ));
            continue;
        }
        let machines = m.classes.get(&ph.class).cloned().unwrap_or_default();
        checks.push(row(
            "phase",
            format!(
                "=== Teardown of phase {} [{}] {} ===",
                ph.phase,
                ph.class,
                ph.components.join(", ")
            ),
        ));
        for component in ph.components.iter().rev() {
            for machine in &machines {
                let name = format!("{env}/{site}/{}/{machine}/{component}", ph.class);
                match fixture.converger.read_record(env, machine, component) {
                    Ok(Some(r)) if r.action == "teardown" => {
                        checks.push(row(&name, "already torn down — nothing to do (C5)".into()))
                    }
                    Ok(Some(_)) if run.dry_run => {
                        rows += 1;
                        checks.push(row(&name, "DRY: would tear down; nothing changed".into()));
                    }
                    Ok(Some(_)) => {
                        fixture.converger.record_teardown(env, machine, component)?;
                        rows += 1;
                        checks.push(row(&name, "torn down; earlier rows kept".into()));
                    }
                    Ok(None) => {
                        checks.push(row(&name, "never deployed here — nothing to do".into()))
                    }
                    Err(e) => checks.push(Check {
                        name,
                        ok: false,
                        detail: format!("unknown: {e}"),
                        fix: None,
                    }),
                }
            }
        }
    }
    if run.dry_run {
        checks.push(row(
            "plan",
            format!(
                "DRY: {rows} record{} would be appended; nothing changed",
                if rows == 1 { "" } else { "s" }
            ),
        ));
    } else {
        checks.push(row(
            "measured",
            format!(
                "verified → torn down: {rows} record{} appended in {} ms; no record removed",
                if rows == 1 { "" } else { "s" },
                started.elapsed().as_millis()
            ),
        ));
    }
    let exit = if checks.iter().any(|c| !c.ok) {
        EXIT_NOT_CONVERGED
    } else {
        EXIT_OK
    };
    let mut r = Report::new("teardown", checks, exit);
    r.exit = exit;
    r.ok = exit == EXIT_OK;
    Ok(r)
}

/// How one standup step comes down (ops/goatbuilder/teardown.yaml, the file
/// ops/scripts/goat-teardown.sh reads too).
#[derive(Debug, Clone, Deserialize)]
struct TeardownDecl {
    label: String,
    action: String,
    #[serde(default)]
    component: String,
    #[serde(default)]
    dirs: Vec<TeardownDir>,
    #[serde(default)]
    why: String,
    /// `obs`: the step runs against the site's observability host group.
    #[serde(default)]
    target: String,
    /// service-stop: the shared compose project's working directory, and the
    /// compose service names to stop in it.
    #[serde(default)]
    project: String,
    #[serde(default)]
    services: Vec<String>,
    /// systemd-stop: the unit names (globs allowed).
    #[serde(default)]
    units: Vec<String>,
    /// command: the line run on the operator machine ({repo} and {site} filled in).
    #[serde(default)]
    run: String,
}

/// The actions `--services` runs: each stops something and keeps its data, or
/// (`forget-stale`) clears a copy on the operator machine that the standing
/// control plane proves stale.
const SERVICE_ACTIONS: [&str; 4] = [
    "compose-down",
    "service-stop",
    "systemd-stop",
    "forget-stale",
];

/// The command that takes a runnable step down (the same string
/// ops/goatbuilder/teardown-plan.py prints), or None for keep/refused/designed.
fn teardown_cmd(s: &Site, d: &TeardownDecl) -> Result<Option<String>> {
    let group = if d.target == "obs" {
        s.obs_group.clone()
    } else {
        s.group.clone()
    };
    let pre = format!("cd '{}/ops/ansible' && {} {}", s.repo, s.ansible_pre, s.inv);
    Ok(match d.action.as_str() {
        "compose-down" => {
            let dirs: Vec<TeardownDir> = d.dirs.iter().map(|x| TeardownDir { var: x.var.clone(), default: x.default.replace("<site>", &s.site) }).collect();
            let dirs = serde_json::to_string(&dirs).map_err(|e| goat_errors::coded("GB-322", format!("could not serialize: {e}")))?;
            Some(format!("{pre} teardown-compose.yml -e target={group} -e teardown_component={} -e 'teardown_dirs={dirs}'", d.component))
        }
        "service-stop" => Some(format!("{pre} teardown-service-stop.yml -e target={group} -e teardown_component={} -e teardown_project={} -e 'teardown_services={}'", d.component, d.project, serde_json::to_string(&d.services).map_err(|e| goat_errors::coded("GB-322", format!("could not serialize: {e}")))?)),
        "systemd-stop" => Some(format!("{pre} teardown-systemd.yml -e target={group} -e teardown_component={} -e 'teardown_units={}'", d.component, serde_json::to_string(&d.units).map_err(|e| goat_errors::coded("GB-322", format!("could not serialize: {e}")))?)),
        "command" | "forget-stale" => Some(d.run.replace("{repo}", &s.repo).replace("{site}", &s.site)),
        _ => None,
    })
}

fn teardown_what(action: &str, component: &str) -> String {
    match action {
        "compose-down" => format!("stop {component}, volumes kept"),
        "service-stop" => {
            format!("stop {component} in its shared compose project, containers and volumes kept")
        }
        "systemd-stop" => format!("stop and disable {component}, unit files kept"),
        "forget-stale" => format!(
            "clear {component} the standing control plane proves stale, on the operator machine"
        ),
        _ => format!("{component} on the operator machine"),
    }
}

#[derive(Debug, Clone, Deserialize, serde::Serialize)]
struct TeardownDir {
    var: String,
    default: String,
}

#[derive(Debug, Deserialize)]
struct TeardownFile {
    #[serde(default)]
    steps: Vec<TeardownDecl>,
}

fn load_teardown(repo: &Path) -> Result<Vec<TeardownDecl>> {
    let p = repo.join("ops/goatbuilder/teardown.yaml");
    let t = std::fs::read_to_string(&p)
        .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", p.display())))?;
    Ok(serde_yaml::from_str::<TeardownFile>(&t)
        .map_err(|e| {
            goat_errors::coded(
                "GB-326",
                format!("{} is not the teardown declaration: {e}", p.display()),
            )
        })?
        .steps)
}

fn teardown_decl<'d>(decls: &'d [TeardownDecl], label: &str) -> Option<&'d TeardownDecl> {
    let mut l = label;
    for tag in ["[internet] ", "[lan] ", "[joiner] "] {
        l = l.strip_prefix(tag).unwrap_or(l);
    }
    decls.iter().find(|d| l.starts_with(d.label.as_str()))
}

/// A failed stop's timings cause and its `interpreted` row: the catalogued
/// error its log names ([`crate::explain_phase::catalogued`]), else
/// `uncatalogued` and no row.
fn teardown_failure(log: Option<&str>) -> (String, Option<Check>) {
    match crate::explain_phase::catalogued(log) {
        Some(m) => {
            let at = log
                .map(|l| format!(". Its output: {l}"))
                .unwrap_or_default();
            let row = Check {
                name: "interpreted".into(),
                ok: false,
                detail: format!("{}: {}. Likely: {}{at}", m.code, m.title, m.cause),
                fix: Some(m.fix),
            };
            (m.code, Some(row))
        }
        None => ("uncatalogued".to_string(), None),
    }
}

/// One step a teardown takes down: a step the stand-up applied, with the steps
/// it needed in the stand-up (indices into the list, always earlier ones).
#[derive(Debug, Clone)]
struct DownStep<'e> {
    n: u32,
    head: String,
    label: &'e str,
    /// The leg's name for an observability leg, as the drawing names it.
    leg: Option<String>,
    needs: Vec<usize>,
}

/// The applied steps of the plan, in plan order, each with what it needed
/// (docs/design/goatbuilder-run-graph.md: teardown walks the stand-up's graph
/// with every edge reversed). The phases are a chain; phase 12's wave steps
/// need what the graph file says they need, and the step after the waves needs
/// them all; a leg needs the step before it starts, and the first step at or
/// after the phase it joins before needs the leg.
fn down_steps<'e>(
    events: &'e [Event],
    decls: &[TeardownDecl],
    waves: &[DagStep],
    o: &Options,
) -> Vec<DownStep<'e>> {
    let join_at = |want: &str| {
        events.iter().find_map(|e| match e {
            Event::LegJoin { leg, at } if *leg == want => Some(*at),
            _ => None,
        })
    };
    let mut steps: Vec<DownStep> = Vec::new();
    let mut wave_ids: Vec<(usize, String)> = Vec::new();
    let mut last: Option<usize> = None;
    let mut joining: Vec<(usize, u32)> = Vec::new();
    for e in events {
        let (n, head, label, leg) = match e {
            Event::Phase(p) if p.kind == "A" => {
                (p.n, format!("phase {} [A]", p.n), p.label.as_str(), None)
            }
            Event::Phase(p)
                if p.kind == "T"
                    && teardown_decl(decls, &p.label)
                        .is_some_and(|d| d.action == "forget-stale") =>
            {
                (p.n, format!("phase {} [T]", p.n), p.label.as_str(), None)
            }
            Event::LegStart { leg, label, .. } => (
                if *leg == "stack" { 9 } else { 2 },
                format!("observability leg \"{leg}\" [A ∥]"),
                label.as_str(),
                Some(*leg),
            ),
            _ => continue,
        };
        if n < o.from || n > o.to {
            continue;
        }
        let i = steps.len();
        let mut needs: Vec<usize> = Vec::new();
        match (leg, dag_lookup(waves, label).filter(|_| n == 12)) {
            (Some(name), _) => {
                needs.extend(last);
                if let Some(at) = join_at(name) {
                    joining.push((i, at));
                }
                steps.push(DownStep {
                    n,
                    head,
                    label,
                    leg: Some(format!("obs-{name}")),
                    needs,
                });
                continue;
            }
            (None, Some(d)) => {
                needs.extend(
                    d.needs
                        .iter()
                        .filter_map(|id| wave_ids.iter().find(|(_, w)| w == id).map(|(j, _)| *j)),
                );
                if needs.is_empty() {
                    needs.extend(last);
                }
                // A leg joined before phase 12 is needed by every wave step.
                needs.extend(joining.iter().filter(|(_, at)| *at <= n).map(|(j, _)| *j));
                wave_ids.push((i, d.id.clone()));
            }
            (None, None) => {
                if wave_ids.is_empty() {
                    needs.extend(last);
                } else {
                    // The waves' last steps; an earlier wave step comes down after them.
                    let needed: Vec<usize> =
                        steps.iter().flat_map(|x| x.needs.iter().copied()).collect();
                    needs.extend(
                        wave_ids
                            .drain(..)
                            .map(|(j, _)| j)
                            .filter(|j| !needed.contains(j)),
                    );
                }
                joining.retain(|(j, at)| {
                    let joins = *at <= n;
                    if joins {
                        needs.push(*j);
                    }
                    !joins
                });
                last = Some(i);
            }
        }
        steps.push(DownStep {
            n,
            head,
            label,
            leg: None,
            needs,
        });
    }
    steps
}

/// Each step's layer in the reversed graph: a step comes down only after every
/// step that needed it, so its layer is one more than the latest layer among
/// the steps that needed it, and 0 when none did.
fn down_layers(steps: &[DownStep]) -> Vec<usize> {
    let mut layer = vec![0usize; steps.len()];
    for i in (0..steps.len()).rev() {
        for &j in &steps[i].needs {
            layer[j] = layer[j].max(layer[i] + 1);
        }
    }
    layer
}

/// The teardown's graph, drawn before its first stop (goatbuilder-run-graph.md,
/// "The drawing at the start of a run"), on the stand-up's spine: sequential
/// draws the stops in their order, one node each; maximum speed draws the
/// reversed graph's layers, the stops of a layer a row of nodes side by side.
/// The main stages name each phase and leg once; the detailed view every stop.
fn draw_teardown(
    steps: &[DownStep],
    layer: &[usize],
    names: &BTreeMap<u32, String>,
    o: &Options,
    site: &str,
    cs: crate::rungraph::Charset,
) -> Vec<String> {
    use crate::rungraph::{render, Row};
    let mode = if o.parallel {
        "max-speed"
    } else {
        "sequential"
    };
    let view = match o.graph {
        GraphView::Main => "main stages",
        GraphView::Detailed => "detailed",
    };
    let node = |d: &DownStep| match &d.leg {
        Some(l) => l.clone(),
        // A phase is named once, by the graph file or its first step.
        None => format!(
            "{} {}",
            d.n,
            phase_name(
                names,
                d.n,
                steps
                    .iter()
                    .find(|x| x.leg.is_none() && x.n == d.n)
                    .map_or(d.label, |x| x.label)
            )
        ),
    };
    let name = |d: &DownStep| match &d.leg {
        Some(l) => format!("{l}: {}", untagged(d.label)),
        None => format!("{} {}", d.n, untagged(d.label)),
    };
    let dedup = |v: Vec<String>| {
        v.into_iter().fold(Vec::<String>::new(), |mut a, p| {
            if !a.contains(&p) {
                a.push(p);
            }
            a
        })
    };
    let pad = |s: String| match s.split_once(' ') {
        Some((n, rest)) if n.parse::<u32>().is_ok() => format!("{n:>2}  {rest}"),
        _ => format!("    {s}"),
    };
    let mut rows: Vec<Row> = Vec::new();
    match (o.graph, o.parallel) {
        (GraphView::Main, false) => rows.extend(
            dedup(steps.iter().rev().map(node).collect())
                .into_iter()
                .map(|s| Row::Node(pad(s))),
        ),
        (GraphView::Detailed, false) => {
            rows.extend(steps.iter().rev().map(|d| Row::Node(pad(name(d)))))
        }
        (view, true) => {
            let top = layer.iter().copied().max().unwrap_or(0);
            for k in 0..=top {
                let at: Vec<&DownStep> = steps
                    .iter()
                    .zip(layer)
                    .filter(|(_, l)| **l == k)
                    .map(|(d, _)| d)
                    .rev()
                    .collect();
                if at.is_empty() {
                    continue;
                }
                // Each stop of a layer on its own lane: the main stages name
                // each phase and leg once, the detailed view every stop.
                let parts: Vec<String> = match view {
                    GraphView::Main => dedup(at.iter().map(|d| node(d)).collect()),
                    GraphView::Detailed => at.iter().map(|d| name(d)).collect(),
                };
                rows.push(Row::Wave {
                    head: format!("    layer {} of {}:", k + 1, top + 1),
                    steps: parts.into_iter().map(|p| format!("      {p}")).collect(),
                });
            }
        }
    }
    render(
        &format!("graph: teardown {site}, mode {mode}, {view}, the stand-up's graph reversed"),
        &rows,
        cs,
    )
}

/// `teardown <env> --site <s>`: the standup's applied steps on the stand-up's
/// graph with every edge reversed, each coming down as
/// ops/goatbuilder/teardown.yaml declares, its graph drawn before the first
/// stop. Without `--services` it refuses (exit 3) when any reached step would
/// destroy data, is not built, or is undeclared — a half-removed site is worse
/// than a standing one. With `--services` it stops every compose-down service,
/// volumes kept, proves each stop on the host, and lists what it left in place.
pub fn teardown(repo: &Path, o: &Options, services: bool) -> Result<Report> {
    let s = read_site(repo, o)?;
    let resume = format!("goatbuilder teardown {} --site {}", o.env, s.site);
    let decls = load_teardown(repo)?;
    let events = plan(
        repo,
        &s,
        &Options {
            from: 1,
            to: 14,
            ..*o
        },
        &resume,
    );
    let mut checks = vec![row(
        "banner",
        format!(
            "teardown: site={}  group={}  {}",
            s.site,
            s.group,
            if o.dry_run {
                "(DRY RUN — nothing executes)"
            } else {
                ""
            }
        ),
    )];
    // The applied phases ([A], and a [T] step declared forget-stale: a tool
    // step leaves nothing on a host) and the observability legs, in plan
    // order, each with what it needed in the stand-up; a leg counts as the
    // phase it starts with (host 2, stack 9).
    let down = down_steps(&events, &decls, &load_dag(repo), o);
    let layer = down_layers(&down);
    checks.extend(
        draw_teardown(
            &down,
            &layer,
            &phase_names(repo),
            o,
            &s.site,
            crate::rungraph::charset(),
        )
        .into_iter()
        .map(|l| row("graph", l)),
    );
    let mut cmds: Vec<(usize, (u32, String, String, String))> = Vec::new();
    let mut blocking: Vec<String> = Vec::new();
    for (i, DownStep { n, head, label, .. }) in down.iter().enumerate().rev() {
        checks.push(row("phase", format!("=== Teardown of {head} {label} ===")));
        let Some(d) = teardown_decl(&decls, label) else {
            checks.push(row("note", "undeclared: no line in ops/goatbuilder/teardown.yaml says how this step comes down".into()));
            blocking.push(format!("{n} {label} (undeclared)"));
            continue;
        };
        if let Some(cmd) = teardown_cmd(&s, d)? {
            let why = if d.why.is_empty() {
                String::new()
            } else {
                format!(" ({})", d.why)
            };
            checks.push(row(
                "note",
                format!(
                    "{}: {}{why}",
                    d.action,
                    teardown_what(&d.action, &d.component)
                ),
            ));
            checks.push(row("cmd", cmd.clone()));
            if SERVICE_ACTIONS.contains(&d.action.as_str()) || !services {
                cmds.push((i, (*n, label.to_string(), d.component.clone(), cmd)));
            } else {
                blocking.push(format!("{n} {label} ({})", d.action));
            }
        } else {
            checks.push(row("note", format!("{}: {}", d.action, d.why)));
            if d.action == "refused" || d.action == "designed" {
                blocking.push(format!("{n} {label} ({})", d.action));
            }
        }
    }
    if !blocking.is_empty() && !services {
        checks.push(row("phase", format!("=== Teardown verdict: refused: {} step(s) cannot come down by this teardown (data, not built, or undeclared): {}. --services stops the services only and leaves those in place. ===", blocking.len(), blocking.join("; "))));
        if !o.dry_run {
            checks.push(Check { name: "refused".into(), ok: false, detail: "a reached step would destroy data, is not built, or is undeclared; nothing was touched".into(), fix: Some(format!("{resume} --services   (stop the services, keep the account and data); read the order with --dry-run")) });
        }
        let mut r = Report::new("teardown", checks, EXIT_REFUSED);
        r.exit = if o.dry_run { EXIT_OK } else { EXIT_REFUSED };
        r.ok = o.dry_run;
        return Ok(r);
    }
    let left = if blocking.is_empty() {
        String::new()
    } else {
        format!("; {} step(s) left in place", blocking.len())
    };
    checks.push(row("phase", format!("=== Teardown verdict: {} step(s) come down, volumes kept{left}. Records go to teardown.jsonl; deploy-history.jsonl is untouched. ===", cmds.len())));
    if o.dry_run {
        return Ok(Report::new("teardown", checks, EXIT_OK));
    }
    // Sequential: one stop at a time, in the reverse of the stand-up's order.
    // Maximum speed: the reversed graph's layers, each one's stops side by side.
    let layers: Vec<Vec<(u32, String, String, String)>> = if o.parallel {
        let top = cmds.iter().map(|(i, _)| layer[*i]).max().unwrap_or(0);
        (0..=top)
            .map(|k| {
                cmds.iter()
                    .filter(|(i, _)| layer[*i] == k)
                    .map(|(_, c)| c.clone())
                    .collect::<Vec<_>>()
            })
            .filter(|l| !l.is_empty())
            .collect()
    } else {
        cmds.iter().map(|(_, c)| vec![c.clone()]).collect()
    };
    let (ran, ok) = run_teardown_steps(repo, &s.state_dir, &s.site, &resume, &layers)?;
    checks.extend(ran);
    if !ok {
        let mut r = Report::new("teardown", checks, EXIT_REFUSED);
        r.exit = EXIT_REFUSED;
        return Ok(r);
    }
    Ok(Report::new("teardown", checks, EXIT_OK))
}

/// What a stop's play found on the host, from the result file it writes
/// (ops/ansible/tasks/teardown-result.yml): Some(true) when the component was
/// there and came down, Some(false) for `nothing to stop`, None when the step
/// wrote no result (a `command` step, or an older play).
fn teardown_found(result: &Path) -> Option<bool> {
    match std::fs::read_to_string(result).ok()?.trim() {
        "stopped" => Some(true),
        "nothing to stop" => Some(false),
        _ => None,
    }
}

/// The run's last row: how many stops took a component down, and how many
/// found nothing of theirs on the host, from what each host said.
fn teardown_outcome(stopped: usize, absent: usize, unreported: usize) -> String {
    let mut s = format!("{stopped} stop(s) took a component down");
    if absent > 0 {
        s.push_str(&format!(
            "; {absent} found nothing of theirs on the host and wrote no row"
        ));
    }
    if unreported > 0 {
        s.push_str(&format!(
            "; {unreported} ran and reported nothing of the host"
        ));
    }
    s
}

/// Run teardown's stops (phase, step label, component, command) layer by
/// layer: a layer of one stop runs it in the foreground; a layer of several
/// runs them side by side, each with its own log and result file, and waits
/// for all of them. Each stop is timed into `<state_dir>/teardown-<site>-timings.tsv`
/// as standup times its phases. A layer with a failed stop is the last: its
/// other stops finish, and no later layer starts. The rows, and whether every
/// stop passed.
fn run_teardown_steps(
    repo: &Path,
    state_dir: &str,
    site: &str,
    resume: &str,
    layers: &[Vec<(u32, String, String, String)>],
) -> Result<(Vec<Check>, bool)> {
    let file = format!("teardown-{site}-timings.tsv");
    let started = std::time::Instant::now();
    let mut checks = Vec::new();
    let mut timings: Vec<(u32, String, u64)> = Vec::new();
    let mut ok = true;
    // Each stop's play writes what it found on the host to this file
    // (ops/ansible/tasks/teardown-result.yml): `stopped`, or `nothing to stop`
    // for a component that was never deployed there.
    let result = Path::new(state_dir).join(format!(".teardown-{site}-result"));
    let (mut stopped, mut absent, mut unreported) = (0, 0, 0);
    let mut found = |checks: &mut Vec<Check>, component: &str, result: &Path| match teardown_found(
        result,
    ) {
        Some(true) => stopped += 1,
        Some(false) => {
            absent += 1;
            checks.push(row("note", format!("{component}: nothing of it is on the host (never deployed there); nothing stopped, no teardown.jsonl row")));
        }
        None => unreported += 1,
    };
    let fix = format!("fix the cause, then re-run — every stop is idempotent: {resume} --services");
    for layer in layers {
        if let [(n, label, component, cmd)] = layer.as_slice() {
            let t0 = std::time::Instant::now();
            let _ = std::fs::remove_file(&result);
            // Each stop is a phase of the run, so the runner keeps its output in
            // a log of its own and the failure below can read it.
            let key = format!("teardown-{n}");
            crate::runner::phase(&key, &format!("teardown of {component}"), "");
            let status = Cmd::new("bash")
                .args(["-euo", "pipefail", "-c", cmd])
                .current_dir(repo)
                .env("GOAT_TEARDOWN_RESULT", &result)
                .status()
                .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
            let rc = status.code().unwrap_or(1);
            let secs = t0.elapsed().as_secs();
            checks.push(row(
                "time",
                format!("teardown {component} took {secs}s (exit {rc})"),
            ));
            timings.push((*n, label.clone(), secs));
            let (cause, interpreted) = if status.success() {
                ("ok".to_string(), None)
            } else {
                teardown_failure(crate::explain_phase::runner_log(&key).as_deref())
            };
            record_timing(state_dir, &file, *n, label, secs, rc, &cause);
            if !status.success() {
                let named = if cause == "uncatalogued" {
                    String::new()
                } else {
                    format!("; its output names {cause}")
                };
                checks.push(Check { name: "failed".into(), ok: false, detail: format!("teardown of {component} FAILED — exit {rc} (GB-335{named}); the services before it are down, nothing after it ran"), fix: Some(fix.clone()) });
                checks.extend(interpreted);
                ok = false;
                break;
            }
            found(&mut checks, component, &result);
            continue;
        }
        // Side by side: each stop with its own log and result file.
        let names: Vec<&str> = layer.iter().map(|(_, _, c, _)| c.as_str()).collect();
        checks.push(row(
            "phase",
            format!("=== Teardown side by side: {} ===", names.join(" | ")),
        ));
        let mut running = Vec::new();
        for (n, label, component, cmd) in layer {
            let log = format!("{state_dir}/teardown-{site}-{n}-{component}.log");
            let res = Path::new(state_dir).join(format!(".teardown-{site}-{component}-result"));
            let _ = std::fs::remove_file(&res);
            if let Some(d) = Path::new(&log).parent() {
                std::fs::create_dir_all(d)
                    .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", d.display())))?;
            }
            let f = std::fs::File::create(&log)
                .map_err(|e| goat_errors::coded("GB-254", format!("{log}: {e}")))?;
            crate::runner::phase_node(
                &format!("teardown-{n}"),
                &format!("teardown of {component}"),
                "",
                component,
            );
            let child = Cmd::new("bash")
                .args(["-euo", "pipefail", "-c", cmd])
                .current_dir(repo)
                .env("GOAT_TEARDOWN_RESULT", &res)
                .stdin(Stdio::null())
                .stdout(Stdio::from(f.try_clone().map_err(|e| {
                    goat_errors::coded("GB-254", format!("{log}: {e}"))
                })?))
                .stderr(Stdio::from(f))
                .logged_at(&log)
                .spawn()
                .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
            running.push((
                *n,
                label,
                component,
                log,
                res,
                std::time::Instant::now(),
                child,
                None::<(i32, u64)>,
            ));
        }
        // Every stop of the layer runs to its end, each timed when it ends.
        while running.iter().any(|r| r.7.is_none()) {
            for r in running.iter_mut().filter(|r| r.7.is_none()) {
                if let Some(st) = r.6.try_wait().map_err(|e| {
                    goat_errors::coded("GB-322", format!("could not wait for bash: {e}"))
                })? {
                    crate::runner::background_done(&r.3, st.code());
                    r.7 = Some((st.code().unwrap_or(1), r.5.elapsed().as_secs()));
                }
            }
            std::thread::sleep(std::time::Duration::from_millis(200));
        }
        let mut failed = Vec::new();
        for (n, label, component, log, res, _, _, done) in &running {
            let (rc, secs) = done.unwrap_or((1, 0));
            checks.push(row(
                "time",
                format!("teardown {component} took {secs}s (exit {rc})"),
            ));
            timings.push((*n, label.to_string(), secs));
            let (cause, interpreted) = if rc == 0 {
                ("ok".to_string(), None)
            } else {
                teardown_failure(Some(log))
            };
            record_timing(state_dir, &file, *n, label, secs, rc, &cause);
            if rc != 0 {
                let named = if cause == "uncatalogued" {
                    String::new()
                } else {
                    format!("; its output names {cause}")
                };
                checks.push(Check { name: "failed".into(), ok: false, detail: format!("teardown of {component} FAILED — exit {rc} (GB-335{named}; log: {log}); the other stops beside it ran to their end, no later stop ran"), fix: Some(fix.clone()) });
                checks.extend(interpreted);
                failed.push(component);
            } else {
                found(&mut checks, component, res);
            }
            let _ = std::fs::remove_file(res);
        }
        if !failed.is_empty() {
            ok = false;
            break;
        }
    }
    let _ = std::fs::remove_file(&result);
    if stopped + absent + unreported > 0 {
        checks.push(row(
            "outcome",
            teardown_outcome(stopped, absent, unreported),
        ));
    }
    if !timings.is_empty() {
        checks.push(row(
            "timings",
            timing_summary(&timings, started.elapsed().as_secs()),
        ));
    }
    Ok((checks, ok))
}

#[cfg(test)]
mod tests {

    /// The bootstrap owner: a goatlite's lite.admin; else an exported OWNER_EMAIL,
    /// which wins over deploy.owner; else deploy.owner; else "$OWNER_EMAIL" for the
    /// phase's shell, which phase 1 refuses unset (GB-060). goat-standup.sh decides
    /// the same, so the plan phase 1's scan reads agrees with this one.
    #[test]
    fn the_bootstrap_owner_is_lite_admin_then_owner_email_then_deploy_owner() {
        let a = |s: &str| Some(s.to_string());
        assert_eq!(
            bootstrap_owner(a("lite@example.org"), true, a("deploy@example.org")),
            "lite@example.org"
        );
        assert_eq!(
            bootstrap_owner(None, true, a("deploy@example.org")),
            "$OWNER_EMAIL"
        );
        assert_eq!(
            bootstrap_owner(None, false, a("deploy@example.org")),
            "deploy@example.org"
        );
        assert_eq!(bootstrap_owner(None, false, None), "$OWNER_EMAIL");
    }

    use super::*;
    use std::process::Command;

    /// Gate row C5: a teardown stop that fails prints its own code on its failed
    /// row, so a drill log of it holds no uncoded error.
    #[test]
    fn a_failed_teardown_stop_prints_its_code() {
        let t = crate::testdir::path("gb-teardown-fail-");
        std::fs::create_dir_all(&t).unwrap();
        let steps = [(
            7,
            "goat-zenoh".to_string(),
            "goat-zenoh".to_string(),
            "exit 3".to_string(),
        )];
        let (rows, ok) = run_teardown_steps(
            &t,
            &t.display().to_string(),
            "zagros",
            "goatbuilder teardown zagros --site zagros",
            &steps.iter().cloned().map(|s| vec![s]).collect::<Vec<_>>(),
        )
        .unwrap();
        assert!(!ok);
        let failed: Vec<&Check> = rows.iter().filter(|c| c.name == "failed").collect();
        assert_eq!(failed.len(), 1, "{rows:?}");
        assert!(failed[0].detail.contains("GB-335"), "{}", failed[0].detail);
        assert!(
            failed[0].detail.contains("FAILED — exit 3"),
            "{}",
            failed[0].detail
        );
    }

    /// Both drivers run a planned line through the one runner that refuses an empty
    /// `$(printenv NAME)` or `lookup("env", "NAME")` (tests/test_standup_phase_run.py
    /// tests its refusal).
    #[test]
    fn a_phase_runs_through_the_shared_runner() {
        let c = phase_command(Path::new("/r"), "true");
        assert_eq!(c.get_program(), "/r/ops/scripts/standup-phase-run");
        assert_eq!(c.get_args().collect::<Vec<_>>(), vec!["true"]);
        let sh = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/goat-standup.sh"),
        )
        .unwrap();
        assert_eq!(sh.matches("ops/scripts/standup-phase-run\"").count(), 6, "the serial step (twice), the waves, the legs, the image pull and the relay renewal proof");
    }

    fn repo_root() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    #[test]
    fn every_applied_step_of_a_joiners_plan_has_a_teardown_declaration() {
        let decls = load_teardown(&repo_root()).unwrap();
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        // Steps no declaration covered before signal federation joined the plan:
        // the joiner's phase 6 rows. Pinned here so a new undeclared step
        // fails; declaring one of these removes it from the list.
        let known = |l: &str| {
            [
                "[joiner] seed-from-peer",
                "[joiner] founder-side mirror",
                "[joiner] the joiner's Spock wiring again",
            ]
            .iter()
            .any(|k| l.starts_with(k))
        };
        for joiner in [true, false] {
            let undeclared: Vec<String> = plan(&repo_root(), &test_site(joiner), &o, "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p)
                        if p.kind == "A"
                            && teardown_decl(&decls, &p.label).is_none()
                            && !known(&p.label) =>
                    {
                        Some(format!("phase {}: {}", p.n, p.label))
                    }
                    _ => None,
                })
                .collect();
            assert!(
                undeclared.is_empty(),
                "joiner={joiner}: no teardown declaration for {undeclared:#?}"
            );
        }
        // A joiner's signal federation leaves founder-side state; teardown refuses it and says why.
        let d = teardown_decl(&decls, "[signal federation] the joiner's tunnel to every alpha relay (site-rathole-client.yml, service rathole_client_service_name)").unwrap();
        assert_eq!(d.action, "refused");
        assert!(d.why.contains("founder-side federation state"), "{}", d.why);
    }

    /// With a site bundle, its package mirror is each host's first apt source
    /// before the first package is installed (phase 2, ahead of the site cache,
    /// the core hosts' baseline and the obs hosts'), and the run's last step
    /// removes it from every host it was added to (docs/design/site-bundle.md
    /// section 5). With no bundle, neither step is in the plan.
    #[test]
    fn a_bundles_package_mirror_is_listed_before_phase_2_and_removed_last() {
        let b = Path::new("/bundles/site-bundle-zagros");
        let with = |bundle: Option<&'static Path>, obs_only: bool| Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle,
            check: false,
        };
        let src = |grp: &str| {
            format!("standup-bundle-sources.yml -e target={grp} -e standup_bundle=/bundles/site-bundle-zagros && ")
        };
        let gone = |grp: &str| {
            format!("standup-bundle-sources.yml -e target={grp} -e standup_bundle_state=absent")
        };
        for joiner in [true, false] {
            let site = test_site(joiner);
            let phases: Vec<Phase> = plan(&repo_root(), &site, &with(Some(b), false), "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p),
                    _ => None,
                })
                .collect();
            let two = phases
                .iter()
                .find(|p| p.n == 2 && p.label.starts_with("host baseline"))
                .expect("phase 2");
            let at = two.cmd.find(&src(&site.group)).unwrap_or_else(|| {
                panic!("joiner={joiner}: no bundle source in phase 2: {}", two.cmd)
            });
            for later in ["tang-server.yml", "mgmt-host-baseline.yml"] {
                assert!(
                    two.cmd.find(later).is_some_and(|i| i > at),
                    "joiner={joiner}: {later} before the bundle source: {}",
                    two.cmd
                );
            }
            if let Some(cache) = two.cmd.find("site-cache-client.yml") {
                assert!(
                    cache > at,
                    "joiner={joiner}: the site cache before the bundle source: {}",
                    two.cmd
                );
            }
            let obs = phases
                .iter()
                .find(|p| p.label == "[obs] observability host: baseline + LUKS")
                .map(|p| p.cmd.clone());
            let leg = plan(&repo_root(), &site, &with(Some(b), false), "RESUME")
                .into_iter()
                .find_map(|e| match e {
                    Event::LegStart {
                        leg: "host", cmd, ..
                    } => Some(cmd),
                    _ => None,
                });
            if let Some(cmd) = obs.or(leg) {
                assert!(cmd.contains(&src(&site.obs_group)), "joiner={joiner}: the obs hosts' baseline runs without the bundle source: {cmd}");
            }
            let last = phases.last().unwrap();
            assert_eq!(last.n, 14, "joiner={joiner}");
            assert!(
                last.cmd.contains(&gone(&site.group)),
                "joiner={joiner}: {}",
                last.cmd
            );
            assert_eq!(
                last.cmd.contains(&gone(&site.obs_group)),
                site.obs,
                "joiner={joiner}: {}",
                last.cmd
            );
            let none: Vec<String> = plan(&repo_root(), &site, &with(None, false), "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p.cmd),
                    Event::LegStart { cmd, .. } => Some(cmd),
                    _ => None,
                })
                .filter(|c| c.contains("standup-bundle-sources.yml"))
                .collect();
            assert!(
                none.is_empty(),
                "joiner={joiner}: a run with no bundle lists its source: {none:?}"
            );
            let obs_only: Vec<Phase> = plan(&repo_root(), &site, &with(Some(b), true), "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p),
                    _ => None,
                })
                .collect();
            // The goatnet lock gate comes first (ADR 1294); the obs leg's first step lists the source.
            let first_obs = obs_only
                .iter()
                .find(|p| p.label.starts_with("[obs]"))
                .expect("an obs step");
            assert!(
                first_obs.cmd.contains(&src(&site.obs_group)),
                "joiner={joiner}: {}",
                first_obs.cmd
            );
            assert!(
                obs_only
                    .last()
                    .unwrap()
                    .cmd
                    .contains(&gone(&site.obs_group)),
                "joiner={joiner}"
            );
        }
    }

    /// Phase 2 encrypts each host before the baseline installs Docker, so
    /// Docker's data-root is created on the mounted encrypted LV: apt reaches the
    /// site cache first, then Tang, LUKS, and the baseline (#1823). The label,
    /// which the teardown declarations key on, is unchanged.
    #[test]
    fn phase_2_encrypts_before_the_baseline_installs_docker() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for joiner in [true, false] {
            let p2 = plan(&repo_root(), &test_site(joiner), &o, "RESUME")
                .into_iter()
                .find_map(|e| match e {
                    Event::Phase(p) if p.n == 2 && p.kind == "A" => Some(p),
                    _ => None,
                })
                .expect("phase 2 applies");
            assert_eq!(p2.label, "host baseline + LUKS (this site's nodes only)");
            // LUKS runs again after the baseline: the baseline's reboot locks a
            // volume that does not unlock at boot (passphrase, FIDO2), and only
            // the LUKS play reopens and mounts it.
            let plays: Vec<&str> = p2
                .cmd
                .split(" && ")
                .filter_map(|s| s.split_whitespace().find(|w| w.ends_with(".yml")))
                .collect();
            assert_eq!(
                plays,
                [
                    "site-cache-client.yml",
                    "tang-server.yml",
                    "mgmt-host-luks.yml",
                    "mgmt-host-baseline.yml",
                    "mgmt-host-luks.yml"
                ],
                "{}",
                p2.cmd
            );
        }
    }

    #[test]
    fn teardown_declarations_match_labels_and_name_their_dirs_as_the_script_does() {
        let decls = load_teardown(&repo_root()).unwrap();
        assert_eq!(
            teardown_decl(&decls, "portal (registry, certificate minting, grant rows)")
                .unwrap()
                .action,
            "compose-down"
        );
        assert_eq!(
            teardown_decl(
                &decls,
                "[internet] relay tier (goat-relay + coturn + rathole + TLS renewal)"
            )
            .unwrap()
            .action,
            "refused"
        );
        assert_eq!(
            teardown_decl(&decls, "break-glass node (ADR 1114)")
                .unwrap()
                .action,
            "keep"
        );
        let intake = teardown_decl(&decls, "onboarding intake front desk (public)").unwrap();
        assert_eq!(
            serde_json::to_string(&intake.dirs).unwrap(),
            r#"[{"var":"onboard_intake_dir","default":"/opt/onboard-intake"},{"var":"intake_mesh_advisory_compose_dir","default":"/opt/intake-mesh-advisory"}]"#
        );
        assert!(teardown_decl(&decls, "a step nobody declared").is_none());
    }

    /// The founder run's numbers come from the record: from the latest phase-1
    /// row, the wall time across resumes, phase 11's closed row, and every stop
    /// (an open row, or a failed step); a failed step is a defect stop.
    #[test]
    fn the_run_evidence_reads_the_founder_numbers_from_the_record() {
        let file = "20270101T095000Z\t1\told run\t5\t0\tok\n\
20270101T100010Z\t1\tgates\t10\t0\tok\n\
20270101T100500Z\t3\tcerts\t290\t0\tok\n\
20270101T101000Z\t7\ttls\t300\t4\tX-SSH-001\n\
20270101T102000Z\t7\ttls\t300\t0\tok\n\
20270101T102100Z\t11\tfirst login\t-\t-\toperator\n\
20270101T103100Z\t11\tfirst login\t600\t0\toperator\n\
20270101T104000Z\t14\tcross\t60\t0\tok\n";
        let now = chrono::NaiveDate::from_ymd_opt(2027, 1, 1)
            .unwrap()
            .and_hms_opt(10, 40, 0)
            .unwrap();
        let s = run_evidence(file, now).unwrap();
        assert_eq!(s, "since phase 1: 2400s (40 min), phase 11 600s, without phase 11 1800s (30 min); 2 stops (1 the operator step, 1 a defect: X-SSH-001); slowest phases: 7 600s, 3 290s, 14 60s");
        assert!(
            run_evidence("20270101T100010Z\t3\tcerts\t10\t0\tok\n", now).is_none(),
            "no phase-1 row, no founder numbers"
        );
    }

    /// A phase's time across resumes is the wall time of each stretch of its
    /// rows, summed: steps run side by side in waves count once, and the time
    /// between a failed step and its resume is not the phase's.
    #[test]
    fn the_slowest_phases_are_wall_time_across_resumes() {
        let file = "20270101T100010Z\t1\tgates\t10\t0\tok\n\
20270101T100030Z\t12\ta\t30\t0\tok\n\
20270101T100031Z\t12\tb\t31\t0\tok\n\
20270101T100100Z\t12\tc\t29\t0\tok\n\
20270101T100200Z\t13\td\t20\t5\tuncatalogued\n\
20270101T101000Z\t13\td\t50\t0\tok\n";
        let now = chrono::NaiveDate::from_ymd_opt(2027, 1, 1)
            .unwrap()
            .and_hms_opt(10, 10, 0)
            .unwrap();
        let s = run_evidence(file, now).unwrap();
        assert!(
            s.ends_with("; slowest phases: 13 70s, 12 60s, 1 10s"),
            "{s}"
        );
    }

    /// The controller is a measured input: a run's first timings row carries
    /// its cores, load and free memory, at the run's first phase, cause
    /// `controller`; it is shown, with a warning when the load would slow the
    /// run, and a phase-1 row after it is still the run's start (run_evidence).
    #[test]
    fn a_run_records_its_controller_first() {
        let t = tempfile::tempdir().unwrap();
        let d = t.path().to_str().unwrap();
        let facts = crate::controller::Facts {
            cores: Some(2),
            load: Some([1.75, 1.0, 0.5]),
            mem_available_mb: Some(4000),
        };
        let rows = record_controller(d, "f.tsv", 1, &facts);
        assert_eq!(
            rows.iter().map(|c| c.name.as_str()).collect::<Vec<_>>(),
            vec!["controller", "note"],
            "{rows:?}"
        );
        assert_eq!(
            rows[0].detail,
            "cores=2 load1=1.75 load5=1.00 load15=0.50 mem_available_mb=4000"
        );
        assert!(
            rows[1].detail.starts_with(
                "WARN — the controller would slow this run: the one-minute load is 1.75 on 2 cores"
            ),
            "{}",
            rows[1].detail
        );
        record_timing(d, "f.tsv", 1, "config preflight", 2, 0, "ok");
        let text = std::fs::read_to_string(t.path().join("f.tsv")).unwrap();
        let first: Vec<&str> = text.lines().next().unwrap().split('\t').collect();
        assert_eq!(
            &first[1..],
            &[
                "1",
                &format!("controller: {}", rows[0].detail),
                "0",
                "0",
                "controller"
            ]
        );
        let now = chrono::Utc::now().naive_utc() + chrono::Duration::seconds(5);
        assert!(
            run_evidence(&text, now).unwrap().contains("no stops"),
            "the controller row is no stop"
        );
    }

    /// Every step a run starts names where its start-up trace goes.
    #[test]
    fn a_step_names_its_startup_trace_directory() {
        assert_eq!(
            startup_trace_dir("/s", "zagros"),
            "/s/standup-zagros-startup"
        );
        let sh = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/goat-standup.sh"),
        )
        .unwrap();
        assert!(
            sh.contains("GOAT_STARTUP_TRACE_DIR=\"$STATE_DIR/standup-$SITE-startup\""),
            "both avenues name the same directory"
        );
    }

    /// With a bundle, the images the pre-pull still fetched are named, each once.
    #[test]
    fn the_images_a_bundle_lacked_are_read_from_the_pull_log() {
        let log = "standup-image-pull: 3 of 3\n  \"pulled ghcr.io/x/a@sha256:1\",\npulled ghcr.io/x/b@sha256:2\npulled ghcr.io/x/a@sha256:1\nok\n";
        assert_eq!(
            fetched_images(log),
            ["ghcr.io/x/a@sha256:1", "ghcr.io/x/b@sha256:2"]
        );
        assert!(fetched_images("nothing pulled here\n").is_empty());
    }

    fn graph_events() -> Vec<Event> {
        let ph = |n: u32, label: &str| {
            Event::Phase(Phase {
                n,
                kind: "A",
                label: label.into(),
                cmd: "true".into(),
                stop_after: false,
            })
        };
        vec![
            ph(1, "config preflight (fail-closed)"),
            ph(2, "host baseline + LUKS (this site's nodes only)"),
            Event::LegStart { leg: "host", label: "observability host: baseline + LUKS, then utility (Forgejo)".into(), cmd: "true".into(), log: "/s/h.log".into() },
            Event::PullStart { label: "every pinned image for z_hosts".into(), cmd: "true".into(), log: "/s/p.log".into() },
            ph(3, "generate per-instance secrets"),
            Event::PullJoin { at: 5 },
            ph(5, "mgmt-stack (site-bootstrap up to the account seed)"),
            ph(12, "declared NetBird ACL: groups, then policies, then enforce (one play run)"),
            ph(12, "the live NetBird account holds only the declared ACL for z, and no All-group rule"),
            ph(12, "mint the NetBird service identities this goatnet needs (creates only what is missing)"),
            Event::LegJoin { leg: "host", at: 12 },
            ph(13, "acceptance suite (values derived from config)"),
        ]
    }

    /// The drawing's order is the run's: a phase-12 step the run does not queue
    /// (the serial gate inputs-after) comes before the queued steps of its block,
    /// which run as waves when the block ends; sequential keeps the plan's order.
    #[test]
    fn the_drawing_takes_the_order_a_parallel_run_executes() {
        let dag = load_dag(&repo_root());
        let ph = |n: u32, label: &str| {
            Event::Phase(Phase {
                n,
                kind: "A",
                label: label.into(),
                cmd: "true".into(),
                stop_after: false,
            })
        };
        let gate = "every input the phases after the manual step will reach is set";
        let acl = "declared NetBird ACL: groups, then policies, then enforce (one play run)";
        let mint =
            "mint the NetBird service identities this goatnet needs (creates only what is missing)";
        assert!(
            dag_lookup(&dag, gate).is_none()
                && dag_lookup(&dag, acl).is_some()
                && dag_lookup(&dag, mint).is_some()
        );
        let events = vec![
            ph(11, "x"),
            ph(12, acl),
            ph(12, gate),
            ph(12, mint),
            Event::LegJoin {
                leg: "host",
                at: 13,
            },
            ph(13, "y"),
        ];
        let order = |parallel: bool| -> Vec<String> {
            let o = Options {
                ack: "",
                env: "e",
                site: "z",
                profile: None,
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only: false,
                dry_run: true,
                parallel,
                graph: GraphView::Detailed,
                bundle: None,
                check: false,
            };
            run_order(&events, &dag, &o)
                .iter()
                .map(|e| match e {
                    Event::Phase(p) => p.label.split(' ').next().unwrap_or("").to_string(),
                    _ => "join".into(),
                })
                .collect()
        };
        assert_eq!(order(true), ["x", "every", "declared", "mint", "join", "y"]);
        assert_eq!(
            order(false),
            ["x", "declared", "every", "mint", "join", "y"]
        );
    }

    /// Sequential mode joins each leg and the image pull where it starts.
    #[test]
    fn sequential_joins_each_leg_and_the_pull_where_it_starts() {
        let kinds: Vec<String> = sequential(graph_events())
            .iter()
            .map(|e| match e {
                Event::Phase(p) => p.n.to_string(),
                Event::LegStart { leg, .. } => format!("start-{leg}"),
                Event::LegJoin { leg, .. } => format!("join-{leg}"),
                Event::PullStart { .. } => "start-pull".into(),
                Event::PullJoin { .. } => "join-pull".into(),
                _ => "other".into(),
            })
            .collect();
        assert_eq!(
            kinds,
            [
                "1",
                "2",
                "start-host",
                "join-host",
                "start-pull",
                "join-pull",
                "3",
                "5",
                "12",
                "12",
                "12",
                "13"
            ]
        );
    }

    /// The drawing, byte for byte, in both modes and both views and in both
    /// charsets, against the golden files tests/test_standup_dag_draw.py holds
    /// the scripts avenue's port to (crates/goatbuilder/tests/fixtures/run-graph/small-*).
    /// Every line fits the page; the ASCII drawing is ASCII. Regenerate after an
    /// intended change: GOATBUILDER_GOLDEN=overwrite cargo test -p goatbuilder the_drawing.
    #[test]
    fn the_drawing_in_each_mode_and_view() {
        use crate::rungraph::{Charset, WIDTH};
        let dag = load_dag(&repo_root());
        let alone = alone_steps(&repo_root());
        let names = phase_names(&repo_root());
        let o = |parallel: bool, graph: GraphView| Options {
            ack: "",
            env: "e",
            site: "z",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel,
            graph,
            bundle: None,
            check: false,
        };
        let dir = repo_root().join("crates/goatbuilder/tests/fixtures/run-graph");
        for (mode, parallel) in [("max-speed", true), ("sequential", false)] {
            let events = if parallel {
                graph_events()
            } else {
                sequential(graph_events())
            };
            for (view, graph) in [("main", GraphView::Main), ("detailed", GraphView::Detailed)] {
                for (suffix, cs) in [("", Charset::Unicode), ("-ascii", Charset::Ascii)] {
                    let drawn = draw(&events, &dag, &alone, &names, &o(parallel, graph), "z", cs)
                        .join("\n")
                        + "\n";
                    let file = dir.join(format!("small-{mode}-{view}{suffix}.txt"));
                    if std::env::var("GOATBUILDER_GOLDEN").as_deref() == Ok("overwrite") {
                        std::fs::write(&file, &drawn).unwrap();
                    }
                    let want = std::fs::read_to_string(&file)
                        .unwrap_or_else(|e| panic!("{}: {e}", file.display()));
                    assert_eq!(drawn, want, "{}", file.display());
                    for l in drawn.lines() {
                        assert!(l.chars().count() <= WIDTH, "{}: {l}", file.display());
                        assert!(
                            cs != Charset::Ascii || l.is_ascii(),
                            "{}: {l}",
                            file.display()
                        );
                    }
                }
            }
        }
        // Both modes' main stages draw the same phase nodes in the same order,
        // and the same legs: sequential on the spine, maximum speed in lanes.
        let nodes = |parallel: bool| -> (Vec<String>, Vec<String>) {
            let events = if parallel {
                graph_events()
            } else {
                sequential(graph_events())
            };
            let drawn = draw(
                &events,
                &dag,
                &alone,
                &names,
                &o(parallel, GraphView::Main),
                "z",
                Charset::Ascii,
            );
            let text: Vec<&str> = drawn
                .iter()
                .skip(1)
                .filter(|l| l.contains('*'))
                .map(|l| l.trim_start_matches(['*', '|', '-', ' ', '+']))
                .collect();
            let phases = text
                .iter()
                .filter_map(|t| {
                    t.split_whitespace()
                        .next()
                        .filter(|w| w.parse::<u32>().is_ok())
                })
                .map(String::from)
                .collect();
            let legs = text
                .iter()
                .filter_map(|t| t.split_once(':').map(|(l, _)| l.to_string()))
                .collect();
            (phases, legs)
        };
        assert_eq!(nodes(true), nodes(false));
        assert_eq!(nodes(true).1, ["obs-host", "pull"]);
    }

    /// Under `--progress json` the graph is one event (goatbuilder-run-graph.md,
    /// "The drawing at the start of a run"): the run's steps as nodes, with the
    /// graph file's ids, and the order the run keeps as edges. Maximum speed runs
    /// phase 12's waves by their needs and the legs from where they start to
    /// where they join; sequential is one chain.
    #[test]
    fn the_graph_event_holds_the_runs_nodes_and_edges() {
        let dag = load_graph(&repo_root());
        let o = |parallel: bool| Options {
            ack: "",
            env: "e",
            site: "z",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let ids = |g: &serde_json::Value| {
            g["nodes"]
                .as_array()
                .unwrap()
                .iter()
                .map(|n| n["id"].as_str().unwrap().to_string())
                .collect::<Vec<_>>()
        };
        let edges = |g: &serde_json::Value| {
            g["edges"]
                .as_array()
                .unwrap()
                .iter()
                .map(|e| format!("{}>{}", e[0].as_str().unwrap(), e[1].as_str().unwrap()))
                .collect::<Vec<_>>()
        };

        let max = graph_event(&graph_events(), &dag, &o(true));
        assert_eq!(max["mode"], "max-speed");
        assert_eq!(
            ids(&max),
            [
                "config-preflight",
                "host-baseline",
                "obs-host-leg",
                "image-pull",
                "secrets",
                "mgmt-stack",
                "acl",
                "acl-gate",
                "si-mint",
                "acceptance"
            ]
        );
        let leg = &max["nodes"][2];
        assert_eq!(
            (
                leg["phase"].as_u64(),
                leg["leg"].as_str(),
                leg["serial"].is_null()
            ),
            (Some(2), Some("obs-host"), true),
            "{leg}"
        );
        assert_eq!(
            max["nodes"][6]["label"],
            "declared NetBird ACL: groups, then policies, then enforce (one play run)"
        );
        assert!(max["nodes"][6]["leg"].is_null(), "{}", max["nodes"][6]);
        assert_eq!(
            edges(&max),
            [
                "config-preflight>host-baseline",
                "host-baseline>obs-host-leg",
                "host-baseline>image-pull",
                "host-baseline>secrets",
                "secrets>mgmt-stack",
                "image-pull>mgmt-stack",
                "mgmt-stack>acl",
                "obs-host-leg>acl",
                "acl>acl-gate",
                "acl>si-mint",
                "acl-gate>acceptance",
                "si-mint>acceptance",
            ]
        );

        let seq = graph_event(&sequential(graph_events()), &dag, &o(false));
        assert_eq!(seq["mode"], "sequential");
        assert_eq!(ids(&seq), ids(&max), "the same steps in both modes");
        assert_eq!(
            edges(&seq),
            [
                "config-preflight>host-baseline",
                "host-baseline>obs-host-leg",
                "obs-host-leg>image-pull",
                "image-pull>secrets",
                "secrets>mgmt-stack",
                "mgmt-stack>acl",
                "acl>acl-gate",
                "acl-gate>si-mint",
                "si-mint>acceptance",
            ]
        );
    }

    #[test]
    fn a_row_carries_its_cause_and_an_open_stop_has_no_duration() {
        let t = tempfile::tempdir().unwrap();
        let d = t.path().to_str().unwrap();
        record_timing(d, "f.tsv", 3, "certs", 12, 0, "ok");
        record_stop(d, "f.tsv", 11, "first login", "operator");
        let text = std::fs::read_to_string(t.path().join("f.tsv")).unwrap();
        let rows: Vec<Vec<&str>> = text.lines().map(|l| l.split('\t').collect()).collect();
        assert_eq!(&rows[0][1..], &["3", "certs", "12", "0", "ok"]);
        assert_eq!(&rows[1][1..], &["11", "first login", "-", "-", "operator"]);
        let later = chrono::NaiveDateTime::parse_from_str(rows[1][0], "%Y%m%dT%H%M%SZ").unwrap()
            + chrono::Duration::seconds(75);
        assert_eq!(close_operator_stop(d, "f.tsv", 12, later), Some(75));
        assert_eq!(
            close_operator_stop(d, "f.tsv", 12, later),
            None,
            "closed once"
        );
        let text = std::fs::read_to_string(t.path().join("f.tsv")).unwrap();
        assert!(
            text.lines()
                .last()
                .unwrap()
                .ends_with("\t11\tfirst login\t75\t0\toperator"),
            "{text}"
        );
    }

    /// goat-standup.sh writes phase 11 as standup does: an open row at the
    /// operator step, closed by the resumed run (ops/scripts/standup-timings-close.py,
    /// tested by tests/test_standup_timings_close.py).
    #[test]
    fn the_script_records_the_operator_step_too() {
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        assert!(
            sh.contains(
                r#""$n" "$label" '-' '-' operator >> "$STATE_DIR/standup-$SITE-timings.tsv""#
            ),
            "the open row"
        );
        assert!(
            sh.contains(
                r#"standup-timings-close.py" "$STATE_DIR/standup-$SITE-timings.tsv" "$FROM""#
            ),
            "the close"
        );
    }

    /// goat-standup.sh writes the same six columns, so either driver's runs read back the same way.
    #[test]
    fn the_script_writes_the_cause_column_too() {
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        let rows: Vec<&str> = sh
            .lines()
            .filter(|l| l.contains("printf") && l.contains("standup-$SITE-timings.tsv"))
            .collect();
        assert_eq!(
            rows.len(),
            4,
            "a step, a wave step, the operator step and the controller: {rows:?}"
        );
        for l in rows {
            assert!(l.contains(r"'%s\t%s\t%s\t%s\t%s\t%s\n'"), "{l}");
        }
    }

    /// Each stop teardown runs is a row in <state_dir>/teardown-<site>-timings.tsv,
    /// with standup's columns; a failed stop is the last row, with its exit code,
    /// and the run's summary carries the timing line.
    /// A synthetic plan: phase 2, the host leg after it (joining before 12),
    /// phase 5, phase 12's waves (w2 needs w1; w3 needs nothing), phase 14.
    fn down_fixture() -> (Vec<Event>, Vec<DagStep>) {
        let ph = |n: u32, label: &str| {
            Event::Phase(Phase {
                n,
                kind: "A",
                label: label.into(),
                cmd: "true".into(),
                stop_after: false,
            })
        };
        let ev = vec![
            ph(2, "host baseline"),
            Event::LegStart {
                leg: "host",
                label: "observability host".into(),
                cmd: "true".into(),
                log: "l".into(),
            },
            ph(5, "mgmt-stack"),
            ph(12, "first wave step"),
            ph(12, "second wave step"),
            ph(12, "third wave step"),
            Event::LegJoin {
                leg: "host",
                at: 12,
            },
            ph(14, "cross-goatnet surfaces"),
        ];
        let d = |id: &str, label: &str, needs: &[&str]| DagStep {
            id: id.into(),
            phase: 12,
            label: label.into(),
            needs: needs.iter().map(|x| x.to_string()).collect(),
            leg: None,
            serial: None,
        };
        (
            ev,
            vec![
                d("w1", "first wave", &[]),
                d("w2", "second wave", &["w1"]),
                d("w3", "third wave", &[]),
            ],
        )
    }

    fn down_options(parallel: bool, graph: GraphView) -> Options<'static> {
        Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel,
            graph,
            bundle: None,
            check: false,
        }
    }

    /// Teardown walks the stand-up's graph with every edge reversed: a step
    /// comes down only after every step that needed it. Phase 14 first; then
    /// the wave steps nothing else in phase 12 needed, side by side; the wave
    /// step they needed; then the host leg, which every wave step needed, beside
    /// phase 5; then phase 2.
    #[test]
    fn teardown_walks_the_standups_graph_with_every_edge_reversed() {
        let (ev, dag) = down_fixture();
        let o = down_options(true, GraphView::Detailed);
        let down = down_steps(&ev, &[], &dag, &o);
        let names: Vec<String> = down
            .iter()
            .map(|d| d.leg.clone().unwrap_or_else(|| d.label.to_string()))
            .collect();
        assert_eq!(
            names,
            [
                "host baseline",
                "obs-host",
                "mgmt-stack",
                "first wave step",
                "second wave step",
                "third wave step",
                "cross-goatnet surfaces"
            ]
        );
        let layer = down_layers(&down);
        assert_eq!(layer, vec![4, 3, 3, 2, 1, 1, 0]);
        let names = BTreeMap::new();
        let td = |o: &Options| {
            draw_teardown(
                &down,
                &layer,
                &names,
                o,
                "zagros",
                crate::rungraph::Charset::Ascii,
            )
        };
        let drawn = td(&o);
        assert_eq!(
            drawn,
            [
                "graph: teardown zagros, mode max-speed, detailed, the stand-up's graph reversed",
                "*        layer 1 of 5: 14 cross-goatnet surfaces",
                "|-.      layer 2 of 5:",
                "* |        12 third wave step",
                "| *        12 second wave step",
                "|-'",
                "*        layer 3 of 5: 12 first wave step",
                "|-.      layer 4 of 5:",
                "* |        5 mgmt-stack",
                "| *        obs-host: observability host",
                "|-'",
                "*        layer 5 of 5: 2 host baseline",
            ]
        );
        let main = td(&down_options(true, GraphView::Main));
        assert_eq!(main[1], "*        layer 1 of 5: 14 cross-goatnet surfaces");
        assert_eq!(
            main[2], "*        layer 2 of 5: 12 first wave step",
            "one phase on two lanes is one node in the main stages"
        );
        assert_eq!(
            &main[4..7],
            [
                "|-.      layer 4 of 5:",
                "* |        5 mgmt-stack",
                "| *        obs-host"
            ]
        );
        // Sequential keeps the reverse of the stand-up's order, one node each.
        let seq = td(&down_options(false, GraphView::Main));
        assert_eq!(
            &seq[1..],
            [
                "*  14  cross-goatnet surfaces",
                "*  12  first wave step",
                "*   5  mgmt-stack",
                "*      obs-host",
                "*   2  host baseline"
            ]
        );
        let seq = td(&down_options(false, GraphView::Detailed));
        assert_eq!(seq.len(), 8);
        assert_eq!(seq[7], "*   2  host baseline");
        // A range cuts the graph: --from 5 leaves phase 2 and the leg it starts with.
        let cut = down_steps(&ev, &[], &dag, &Options { from: 5, ..o });
        assert_eq!(cut.len(), 5);
        assert!(cut.iter().all(|d| d.leg.is_none()));
    }

    /// Maximum speed runs a layer's stops side by side, each with its own log,
    /// and lets each run to its end; a failed stop ends the teardown after its
    /// layer, naming its log, and no later layer starts.
    #[test]
    fn a_layer_of_stops_runs_side_by_side_and_a_failure_ends_the_teardown_after_it() {
        let t = tempfile::tempdir().unwrap();
        let state = t.path().join("state");
        let stop =
            |n: u32, c: &str, cmd: &str| (n, format!("{c} step"), c.to_string(), cmd.to_string());
        // Each stop marks its start, then waits up to 10 s for the other's mark: run one after the other,
        // the first finds no mark and exits 9, so the side-by-side proof reads no clock.
        let meet = |me: &str, other: &str| {
            format!("touch {me}-started; for _ in $(seq 100); do [ -e {other}-started ] && break; sleep 0.1; done; [ -e {other}-started ] || exit 9")
        };
        let layers = vec![
            vec![
                stop(
                    12,
                    "portal",
                    &format!(
                        "{}; echo 'portal stopped'; exit 4",
                        meet("portal", "grant-keyd")
                    ),
                ),
                stop(
                    12,
                    "grant-keyd",
                    &format!(
                        "{}; printf stopped > \"$GOAT_TEARDOWN_RESULT\"",
                        meet("grant-keyd", "portal")
                    ),
                ),
            ],
            vec![stop(9, "zenoh", "touch later-ran")],
        ];
        let (checks, ok) = run_teardown_steps(
            t.path(),
            state.to_str().unwrap(),
            "zagros",
            "RESUME",
            &layers,
        )
        .unwrap();
        assert!(!ok);
        assert!(
            !t.path().join("later-ran").exists(),
            "no later layer starts after a failure"
        );
        let failed: Vec<&Check> = checks.iter().filter(|c| c.name == "failed").collect();
        assert_eq!(failed.len(), 1, "{checks:?}");
        let log = format!("{}/teardown-zagros-12-portal.log", state.display());
        assert!(
            failed[0]
                .detail
                .contains("teardown of portal FAILED — exit 4")
                && failed[0].detail.contains(&log),
            "{}",
            failed[0].detail
        );
        assert_eq!(std::fs::read_to_string(&log).unwrap(), "portal stopped\n");
        assert!(
            checks
                .iter()
                .any(|c| c.name == "outcome"
                    && c.detail.starts_with("1 stop(s) took a component down")),
            "{checks:?}"
        );
        let rows = std::fs::read_to_string(state.join("teardown-zagros-timings.tsv")).unwrap();
        assert_eq!(rows.lines().count(), 2, "{rows}");
    }

    /// `teardown --mode max-speed` on a real plan draws the reversed graph before
    /// its first stop and keeps the verdict it had.
    #[test]
    fn teardown_draws_its_graph_before_the_first_stop() {
        let o = Options {
            ack: "",
            env: "zagros_dev",
            site: "zagros-dev",
            profile: None,
            from: 12,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: true,
            graph: GraphView::Detailed,
            bundle: None,
            check: false,
        };
        let r = teardown(&repo_root(), &o, true).unwrap();
        let first_graph = r.checks.iter().position(|c| c.name == "graph").unwrap();
        let first_stop = r
            .checks
            .iter()
            .position(|c| c.detail.starts_with("=== Teardown of "))
            .unwrap();
        assert!(first_graph < first_stop, "{:?}", r.checks);
        assert!(r.checks[first_graph]
            .detail
            .starts_with("graph: teardown zagros-dev, mode max-speed, detailed"));
        assert!(
            r.checks.iter().any(|c| c.name == "graph"
                && (c.detail.contains("\u{252c}") || c.detail.contains("|-."))),
            "phase 12's independent stops share a layer, a lane each: {:?}",
            r.checks
        );
    }

    #[test]
    fn teardown_records_each_stop_it_ran_in_its_timings_file() {
        let t = tempfile::tempdir().unwrap();
        let state = t.path().join("state");
        let steps = vec![
            (
                14,
                "cross-goatnet surfaces".to_string(),
                "cross-env".to_string(),
                "true".to_string(),
            ),
            (
                12,
                "portal".to_string(),
                "goat-zenoh-portal".to_string(),
                "exit 3".to_string(),
            ),
            (
                12,
                "grant-keyd".to_string(),
                "grant-keyd".to_string(),
                "true".to_string(),
            ),
        ];
        let layers: Vec<Vec<_>> = steps.into_iter().map(|s| vec![s]).collect();
        let (checks, ok) = run_teardown_steps(
            t.path(),
            state.to_str().unwrap(),
            "zagros",
            "RESUME",
            &layers,
        )
        .unwrap();
        assert!(!ok);
        let text = std::fs::read_to_string(state.join("teardown-zagros-timings.tsv")).unwrap();
        let rows: Vec<Vec<&str>> = text.lines().map(|l| l.split('\t').collect()).collect();
        assert_eq!(rows.len(), 2, "{rows:?}");
        assert_eq!(&rows[0][1..3], &["14", "cross-goatnet surfaces"]);
        assert_eq!(rows[0][4], "0");
        assert_eq!(&rows[1][1..3], &["12", "portal"]);
        assert_eq!(rows[1][4], "3");
        assert!(
            checks
                .iter()
                .any(|c| c.name == "timings" && c.detail.starts_with("total ")),
            "{checks:?}"
        );
        assert!(
            checks
                .iter()
                .any(|c| c.name == "failed" && c.detail.contains("goat-zenoh-portal")),
            "{checks:?}"
        );
    }

    /// A stop that fails names the catalogued error its output carries: the
    /// playbook preflight's refusal of a checkout behind origin/main is
    /// X-ANSIBLE-005, not "uncatalogued", and the row says what to run.
    #[test]
    fn a_failed_stop_names_the_catalogued_error_in_its_log() {
        let t = tempfile::tempdir().unwrap();
        let log = t.path().join("002-probe.log");
        std::fs::write(&log, "\nansible-preflight: REFUSE — local main is 2 commit(s) behind 0123456789abcdef0123456789abcdef01234567.\n\n  local  HEAD: 89abcdef0123456789abcdef0123456789abcdef\n\nFast-forward to 0123456789abcdef0123456789abcdef01234567 and re-run:\n\n  git -C /home/u/goatcore pull --ff-only origin main\n").unwrap();
        let (cause, row) = teardown_failure(Some(log.to_str().unwrap()));
        assert_eq!(cause, "X-ANSIBLE-005");
        let row = row.unwrap();
        assert_eq!(row.name, "interpreted");
        assert!(!row.ok);
        assert!(row.detail.starts_with("X-ANSIBLE-005: the preflight refused a stale or unsafe checkout. Likely: local main behind origin"), "{}", row.detail);
        assert!(
            row.fix
                .as_deref()
                .unwrap()
                .contains("git pull --ff-only origin main"),
            "{row:?}"
        );
        // fastlane's refusal keeps its own code; the preflight's no longer
        // reads as one (GB-021 matched any "REFUSE — ").
        std::fs::write(&log, "\nfastlane: REFUSE — tag not found\n").unwrap();
        assert_eq!(teardown_failure(Some(log.to_str().unwrap())).0, "GB-021");
        std::fs::write(&log, "REFUSE — --ref is required\n").unwrap();
        assert_eq!(teardown_failure(Some(log.to_str().unwrap())).0, "GB-021");
        std::fs::write(&log, "something no catalog entry names\n").unwrap();
        for log in [Some(log.to_str().unwrap()), None] {
            let (cause, row) = teardown_failure(log);
            assert_eq!(cause, "uncatalogued");
            assert!(row.is_none(), "{row:?}");
        }
    }

    /// Each stop's play says what it found on the host; a component that was
    /// never deployed there is counted as found absent, not as come down.
    #[test]
    fn a_stop_counts_what_the_host_said_it_found() {
        let t = tempfile::tempdir().unwrap();
        let f = t.path().join(".teardown-w6-result");
        assert_eq!(
            teardown_found(&f),
            None,
            "no file: the step reported nothing"
        );
        std::fs::write(&f, "stopped").unwrap();
        assert_eq!(teardown_found(&f), Some(true));
        std::fs::write(&f, "nothing to stop\n").unwrap();
        assert_eq!(teardown_found(&f), Some(false));
        std::fs::write(&f, "something else").unwrap();
        assert_eq!(teardown_found(&f), None);
        assert_eq!(teardown_outcome(3, 0, 0), "3 stop(s) took a component down");
        assert_eq!(teardown_outcome(1, 5, 1), "1 stop(s) took a component down; 5 found nothing of theirs on the host and wrote no row; 1 ran and reported nothing of the host");
        // The play writes exactly the words the driver reads.
        let play =
            std::fs::read_to_string(repo_root().join("ops/ansible/tasks/teardown-result.yml"))
                .unwrap();
        assert!(
            play.contains("'stopped'") && play.contains("'nothing to stop'"),
            "{play}"
        );
        for p in [
            "teardown-compose.yml",
            "teardown-service-stop.yml",
            "teardown-systemd.yml",
        ] {
            let text = std::fs::read_to_string(repo_root().join("ops/ansible").join(p)).unwrap();
            assert!(
                text.contains("tasks/teardown-result.yml"),
                "{p} reports what it found"
            );
        }
    }

    /// The LAN surfaces a goatlite stands up at phase 10 and the SPIRE agent
    /// beside the server come down with --services; the rehearsal found all
    /// three left running.
    #[test]
    fn the_lan_surfaces_and_the_spire_agent_come_down() {
        let decls = load_teardown(&repo_root()).unwrap();
        let dns = teardown_decl(
            &decls,
            "[lan] LAN service surface (dashboard + DNS + TLS routes + STUN)",
        )
        .unwrap();
        assert_eq!(
            (dns.action.as_str(), dns.component.as_str()),
            ("compose-down", "lan-dns")
        );
        assert_eq!(
            serde_json::to_string(&dns.dirs).unwrap(),
            r#"[{"var":"lan_coredns_dir","default":"/opt/lan-dns"}]"#
        );
        let routes =
            teardown_decl(&decls, "[lan] TLS routes for the mgmt stack (file certs)").unwrap();
        assert_eq!(
            (routes.action.as_str(), routes.component.as_str()),
            ("service-stop", "traefik")
        );
        let spire = teardown_decl(
            &decls,
            "SPIRE server on this site, the founder (workload identity)",
        )
        .unwrap();
        assert_eq!(
            serde_json::to_string(&spire.services).unwrap(),
            r#"["spire-server","spire-agent"]"#
        );
    }

    #[test]
    fn a_full_teardown_of_a_live_site_is_refused_and_services_only_is_not() {
        let o = Options {
            ack: "",
            env: "zagros_dev",
            site: "zagros-dev",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let full = teardown(&repo_root(), &o, false).unwrap();
        assert!(full
            .checks
            .iter()
            .any(|c| c.detail.starts_with("=== Teardown verdict: refused:")));
        let svc = teardown(&repo_root(), &Options { from: 12, ..o }, true).unwrap();
        assert!(svc
            .checks
            .iter()
            .any(|c| c.detail.contains("step(s) come down, volumes kept")));
        assert!(
            svc.checks
                .iter()
                .filter(|c| c.detail.contains("teardown-compose.yml"))
                .count()
                >= 4
        );
    }

    /// Phase 8 is two scripted steps on an internet site, the play's IP file
    /// handed to the recorder, and no step of the run is manual but phase 11.
    #[test]
    fn phase_8_enrols_and_records_with_no_pause() {
        // The fixture site, not a real goatnet's config, so the test holds in any
        // checkout (a goatcore tree carries no goatnet).
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(false);
        s.profile = "internet".into();
        let ev = plan(&repo_root(), &s, &o, "RESUME");
        let p8: Vec<&Phase> = ev
            .iter()
            .filter_map(|e| {
                if let Event::Phase(p) = e {
                    Some(p)
                } else {
                    None
                }
            })
            .filter(|p| p.n == 8)
            .collect();
        assert_eq!(
            p8.iter().map(|p| p.kind).collect::<Vec<_>>(),
            vec!["A", "T", "A", "T"]
        );
        // The founder's relay-health box: enrolled with a key minted on the first host, then recorded.
        let rh_ips = format!("{}/standup-zagros-relay-health-mesh-ips.json", s.state_dir);
        assert!(p8[2].cmd.contains(&format!("-i inventory/zagros-relay-health.ini mesh-enroll-host.yml -e target=zagros_relay_health -e mesh_enroll_mint_group=zagros_hosts -e mesh_ips_out='{rh_ips}'")), "{}", p8[2].cmd);
        assert!(
            p8[3].cmd.contains(&format!(
                "standup-relay-health-record.py' zagros --ips '{rh_ips}'"
            )),
            "{}",
            p8[3].cmd
        );
        let ips = format!("{}/standup-zagros-mesh-ips.json", s.state_dir);
        assert!(
            p8[0].cmd.contains(&format!(
                "mesh-enroll-host.yml -e target=zagros_hosts -e mesh_ips_out='{ips}'"
            )),
            "{}",
            p8[0].cmd
        );
        assert!(
            p8[1]
                .cmd
                .ends_with(&format!("standup-mesh-record.py' zagros --ips '{ips}'")),
            "{}",
            p8[1].cmd
        );
        let manual: Vec<u32> = ev
            .iter()
            .filter_map(|e| {
                if let Event::Phase(p) = e {
                    Some(p)
                } else {
                    None
                }
            })
            .filter(|p| p.kind == "MANUAL")
            .map(|p| p.n)
            .collect();
        assert_eq!(manual, vec![11]);
    }

    /// Phase 10 runs the dashboard's fences after the dashboard on both
    /// profiles (gate row J28) where the site's group_vars turn a fence on: on
    /// a LAN site straight after it, on an internet site after the OIDC
    /// clients. A site that turns neither on (a goatlite) gets no step.
    #[test]
    fn phase_10_runs_the_dashboard_fences_after_the_dashboard() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for (profile, after) in [
            ("lan", "[lan] dashboard"),
            ("internet", "[internet] register OIDC clients"),
        ] {
            let mut s = test_site(false);
            s.profile = profile.into();
            let unfenced = plan(&repo_root(), &s, &o, "RESUME");
            assert!(
                !unfenced.iter().any(
                    |e| matches!(e, Event::Phase(p) if p.cmd.contains("dashboard-fence-deploy.yml"))
                ),
                "{profile}: a site with no fence switch on gets no fence step"
            );
            s.fenced = true;
            let ev = plan(&repo_root(), &s, &o, "RESUME");
            let p10: Vec<&Phase> = ev
                .iter()
                .filter_map(|e| {
                    if let Event::Phase(p) = e {
                        Some(p)
                    } else {
                        None
                    }
                })
                .filter(|p| p.n == 10)
                .collect();
            let at = p10
                .iter()
                .position(|p| {
                    p.label
                        .starts_with(&format!("[{profile}] fences in front of the dashboard"))
                })
                .unwrap_or_else(|| panic!("{profile}: phase 10 has no fence step"));
            assert!(
                p10[at - 1].label.starts_with(after),
                "{profile}: the fences follow {after}, not {}",
                p10[at - 1].label
            );
            assert!(
                p10[at]
                    .cmd
                    .contains("dashboard-fence-deploy.yml -e target=zagros_hosts"),
                "{}",
                p10[at].cmd
            );
            assert!(
                p10[at].cmd.contains("-l \"$FOUNDER_HOST\""),
                "the fences are limited to the founder: {}",
                p10[at].cmd
            );
            assert_eq!(p10[at].kind, "A");
        }
        let decls = load_teardown(&repo_root()).unwrap();
        let d = teardown_decl(
            &decls,
            "[lan] fences in front of the dashboard (each only where its switch is on)",
        )
        .unwrap();
        assert_eq!(
            d.label, "fences in front of the dashboard",
            "the fences come down as themselves, not as the dashboard"
        );
    }

    /// Every step the standup applies now has a built way down or a reason it
    /// stays: no `designed` declaration is left, the router's compose path is
    /// the site's, the shared-project services stop by name, the tunnel client
    /// stops by unit, and the cross-goatnet removal is a command `--services`
    /// leaves in place.
    #[test]
    fn the_rest_of_the_teardown_is_declared_and_built() {
        let decls = load_teardown(&repo_root()).unwrap();
        assert!(
            decls.iter().all(|d| d.action != "designed"),
            "a step is still only designed"
        );
        let o = Options {
            ack: "",
            env: "zagros_prod",
            site: "zagros-prod",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let s = read_site(&repo_root(), &o).unwrap();
        let cmd = |label: &str| {
            teardown_cmd(&s, teardown_decl(&decls, label).unwrap())
                .unwrap()
                .unwrap()
        };
        assert!(cmd("zenoh router")
            .contains(r#"{"var":"goat_zenoh_compose_dir","default":"/opt/zagros-prod-zenoh"}"#));
        assert!(cmd("[internet] dashboard").contains(r#"teardown-service-stop.yml -e target=zagros_prod_hosts -e teardown_component=netbird-dashboard -e teardown_project=/opt/mgmt-host -e 'teardown_services=["dashboard","dashboard-admin"]'"#));
        assert!(cmd("[internet] relay-connect (rathole-client, site-rathole-client.yml)").contains(r#"teardown-systemd.yml -e target=zagros_prod_hosts -e teardown_component=rathole-client -e 'teardown_units=["rathole-client@*.service"]'"#));
        assert!(cmd("observability host: stack (Prometheus)")
            .contains("-e target=zagros_prod_obs_hosts"));
        assert!(cmd("join the cross-goatnet surfaces")
            .ends_with("/ops/goatnets/cross-env-apply.sh' --absent zagros-prod"));
        let svc = teardown(&repo_root(), &Options { from: 13, ..o }, true).unwrap();
        assert!(
            svc.checks.iter().any(|c| c
                .detail
                .contains("0 step(s) come down, volumes kept; 1 step(s) left in place")),
            "--services leaves the cross-env removal in place"
        );
        let full = teardown(&repo_root(), &Options { from: 13, ..o }, false).unwrap();
        assert!(
            full.checks
                .iter()
                .any(|c| c.detail.contains("1 step(s) come down")),
            "a full teardown of phase 14 runs the cross-env removal"
        );
    }

    /// The service-identity mint is a tool step ([T]): teardown walks it only
    /// because it is declared forget-stale, and runs its stale-token clear in a
    /// full teardown and under `--services` alike (issue #1525). No other tool
    /// step is walked.
    #[test]
    fn teardown_clears_stale_service_identity_tokens_under_services() {
        let decls = load_teardown(&repo_root()).unwrap();
        let d = teardown_decl(
            &decls,
            "mint the NetBird service identities this goatnet needs (creates only what is missing)",
        )
        .unwrap();
        assert_eq!(d.action, "forget-stale");
        let o = Options {
            ack: "",
            env: "zagros_dev",
            site: "zagros-dev",
            profile: None,
            from: 12,
            to: 12,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let clear = "/ops/scripts/netbird-service-identities.py' zagros-dev --clear-stale zagros-dev </dev/null";
        let svc = teardown(&repo_root(), &o, true).unwrap();
        assert!(
            svc.checks.iter().any(|c| c
                .detail
                .starts_with("=== Teardown of phase 12 [T] mint the NetBird service identities")),
            "{:#?}",
            svc.checks
        );
        assert!(
            svc.checks
                .iter()
                .any(|c| c.name == "cmd" && c.detail.ends_with(clear)),
            "{:#?}",
            svc.checks
        );
        assert!(!svc.checks.iter().any(|c| c.detail.contains("mint the NetBird service identities this goatnet needs (creates only what is missing) (forget-stale)")), "--services runs it, not leaves it");
        let walked_tools: Vec<&str> = svc
            .checks
            .iter()
            .filter(|c| c.detail.contains(" [T] "))
            .map(|c| c.detail.as_str())
            .collect();
        assert_eq!(walked_tools.len(), 1, "{walked_tools:#?}");
        let full = teardown(&repo_root(), &o, false).unwrap();
        assert!(full
            .checks
            .iter()
            .any(|c| c.name == "cmd" && c.detail.ends_with(clear)));
        assert!(!full.checks.iter().any(|c| c.detail.contains("mint the NetBird service identities this goatnet needs (creates only what is missing) (")), "not a blocking step");
    }

    /// `--to` bounds the observability legs as it bounds the phases: a run of the
    /// gates alone starts no leg, a run that ends before phase 9 starts no stack
    /// leg, and a leg is joined only by a run that reaches the phase needing it.
    #[test]
    fn a_run_that_stops_early_starts_no_observability_leg_past_its_end() {
        let mut s = test_site(false);
        s.obs = true;
        let legs = |to: u32| -> Vec<String> {
            let o = Options {
                ack: "",
                env: "e",
                site: "zagros",
                profile: None,
                from: 1,
                to,
                skip_obs: false,
                obs_only: false,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            plan(&repo_root(), &s, &o, "resume")
                .iter()
                .filter_map(|e| match e {
                    Event::LegStart { leg, .. } => Some(format!("start {leg}")),
                    Event::LegJoin { leg, .. } => Some(format!("join {leg}")),
                    _ => None,
                })
                .collect()
        };
        assert!(legs(1).is_empty(), "{:?}", legs(1));
        assert_eq!(legs(8), ["start host"]);
        assert_eq!(legs(11), ["start host", "start stack"]);
        assert_eq!(
            legs(14),
            ["start host", "start stack", "join host", "join stack"]
        );
    }

    #[test]
    fn dag_is_read_and_matches_labels_past_their_profile_tag() {
        let dag = load_dag(&repo_root());
        assert_eq!(dag.len(), 18);
        assert_eq!(
            dag_lookup(
                &dag,
                "declared NetBird ACL: groups, then policies, then enforce (one play run)"
            )
            .unwrap()
            .id,
            "acl"
        );
        assert_eq!(
            dag_lookup(&dag, "portal (registry, certificate minting, grant rows)")
                .unwrap()
                .id,
            "portal"
        );
        assert_eq!(
            dag_lookup(
                &dag,
                "[internet] mesh CoreDNS (only if this site has a mesh zone)"
            )
            .unwrap()
            .id,
            "mesh-dns"
        );
        assert!(dag_lookup(
            &dag,
            "mint the pubsub-state mirror bot on the obs host's Forgejo"
        )
        .is_none());
        assert_eq!(dag_lookup(&dag, "id-admin console (single-homed admin surface; opt-in via id_admin_console_enabled)").unwrap().id, "id-console");
        assert_eq!(
            dag_lookup(&dag, "isitup status page (opt-in via isitup_enabled)")
                .unwrap()
                .id,
            "isitup"
        );
    }

    #[test]
    fn waves_put_independent_steps_together_and_respect_needs() {
        let q = |id: &str, n: &[&str]| {
            (
                id.to_string(),
                n.iter().map(|x| x.to_string()).collect::<Vec<_>>(),
            )
        };
        let w = waves(&[
            q("acl", &[]),
            q("acl-gate", &["acl"]),
            q("si-mint", &["acl"]),
            q("si-gate", &["si-mint"]),
            q("account-baseline", &["acl"]),
            q("mesh-dns", &["account-baseline"]),
            q("portal", &["acl-gate", "si-gate"]),
            q("pubsub-mirror", &["portal"]),
            q("intake", &["portal"]),
            q("runner", &["portal"]),
            q("grant-keyd", &["portal"]),
            q("synth", &["portal"]),
        ]);
        assert_eq!(w, vec![1, 2, 2, 3, 2, 3, 4, 5, 5, 5, 5, 5]);
    }

    #[test]
    fn a_need_the_site_never_queued_is_met() {
        // a joiner queues no ACL steps: the portal then needs only the identities
        let q = vec![
            ("si-mint".to_string(), vec!["acl".to_string()]),
            ("si-gate".to_string(), vec!["si-mint".to_string()]),
            (
                "portal".to_string(),
                vec!["acl-gate".to_string(), "si-gate".to_string()],
            ),
        ];
        assert_eq!(waves(&q), vec![1, 2, 3]);
    }

    #[test]
    fn a_wave_runs_its_steps_together_and_stops_on_a_failure() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        // The phase runner reads the checkout's secrets posture; a learner's
        // goatlite.yaml at the root would turn it into a value store (ADR 1213 D4).
        crate::secrets::set_test_lite_config("/nonexistent/goatlite.yaml");
        let t = crate::testdir::path("gb-waves-");
        std::fs::create_dir_all(&t).unwrap();
        let site = Site {
            targets: no_files().0,
            obs_legs: no_files().1,
            repo: String::new(),
            site: "zagros".into(),
            group: "zagros_hosts".into(),
            upper: "ZAGROS".into(),
            obs_group: String::new(),
            state_dir: t.display().to_string(),
            ansible_pre: String::new(),
            inv: "",
            profile: "lan".into(),
            joiner: false,
            join_founder_site: String::new(),
            join_founder_group: String::new(),
            acl_site: "zagros".into(),
            mgmt_fqdn: String::new(),
            intra_pair: false,
            fenced: false,
            obs: false,
            obs_why: String::new(),
            group_vars_exists: true,
            lite: false,
            nb_token_available: false,
            phase11_mint: false,
            mesh_dns: None,
            mesh_dns_hub: None,
            site_dns_zone: String::new(),
            spock_peers: Vec::new(),
            acme_dns_provider: String::new(),
            owner_email: "$OWNER_EMAIL".to_string(),
        };
        let mk = |id: &str, needs: &[&str], cmd: &str| Queued {
            id: id.into(),
            needs: needs.iter().map(|x| x.to_string()).collect(),
            label: id.into(),
            cmd: cmd.into(),
        };
        // The repository root: a step runs through its ops/scripts/standup-phase-run.
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let mut q = vec![
            mk("a", &[], "sleep 2"),
            mk("b", &[], "sleep 2"),
            mk("c", &["a", "b"], "true"),
        ];
        let (mut checks, mut timings) = (Vec::new(), Vec::new());
        let t0 = std::time::Instant::now();
        let failed = flush_waves(
            &root,
            &site,
            &mut RunState::default(),
            &mut q,
            &mut checks,
            &mut timings,
        )
        .unwrap();
        assert!(failed.is_empty(), "{failed:?}");
        // Serial would take 4 s; each step also starts the shared runner, a few hundred ms on a loaded machine.
        assert!(
            t0.elapsed().as_millis() < 3600,
            "a and b ran together: {:?}",
            t0.elapsed()
        );
        assert_eq!(timings.len(), 3);
        let mut q = vec![
            mk("a", &[], "exit 3"),
            mk("b", &[], "true"),
            mk("c", &["a"], "true"),
        ];
        let failed = flush_waves(
            &root,
            &site,
            &mut RunState::default(),
            &mut q,
            &mut checks,
            &mut Vec::new(),
        )
        .unwrap();
        assert_eq!(failed, vec!["a (wave 1 of 2)".to_string()]);
        let _ = std::fs::remove_dir_all(&t);
    }

    /// A joining site's mesh DNS values, as read_site derives them for
    /// test_site(true): the founder alpha, the goatnet's zone in ops/dns/alpha.
    fn test_mesh_dns() -> crate::joinnode::MeshDns {
        crate::joinnode::MeshDns {
            zone: "zagros.example.org".into(),
            dir: "alpha".into(),
            first_name: "isitup.alpha.zagros.example.org".into(),
            group_name: "zagros-mesh-dns".into(),
            api: "https://zagros.example.org/api".into(),
            token: "ALPHA_NB_API_TOKEN".into(),
            peer_group: "alpha_hosts".into(),
        }
    }

    /// The types this build ships, and the obs legs of them.
    fn no_files() -> (Targets, [Vec<Play>; 3]) {
        let t = targets::load(Path::new("/nonexistent")).unwrap();
        let legs = ["baseline", "utility", "stack"].map(|l| t.obs_leg(l).unwrap().plays.clone());
        (t, legs)
    }

    fn test_site(joiner: bool) -> Site {
        Site {
            targets: no_files().0,
            obs_legs: no_files().1,
            repo: "/r".into(),
            site: "zagros".into(),
            group: "zagros_hosts".into(),
            upper: "ZAGROS".into(),
            obs_group: String::new(),
            state_dir: "/s".into(),
            ansible_pre: "PRE".into(),
            inv: "INV",
            profile: "lan".into(),
            joiner,
            join_founder_site: if joiner {
                "alpha".into()
            } else {
                String::new()
            },
            join_founder_group: if joiner {
                "alpha_hosts".into()
            } else {
                String::new()
            },
            acl_site: "zagros".into(),
            mgmt_fqdn: String::new(),
            intra_pair: false,
            fenced: false,
            obs: false,
            obs_why: String::new(),
            group_vars_exists: true,
            lite: false,
            nb_token_available: false,
            phase11_mint: false,
            mesh_dns: None,
            mesh_dns_hub: None,
            site_dns_zone: String::new(),
            spock_peers: Vec::new(),
            acme_dns_provider: String::new(),
            owner_email: "$OWNER_EMAIL".to_string(),
        }
    }

    /// A joiner's shared values come from its founder; a founder, and a joiner
    /// that names none, have no founder to read them from.
    #[test]
    fn a_joiner_names_the_founder_its_shared_values_come_from() {
        let j = test_site(true);
        assert_eq!(j.joiner_founder(), Some("alpha"));
        assert_eq!(
            j.founder_var("NB_API_TOKEN").as_deref(),
            Some("ALPHA_NB_API_TOKEN")
        );
        let f = test_site(false);
        assert_eq!(f.joiner_founder(), None);
        assert_eq!(f.founder_var("NB_API_TOKEN"), None);
        let mut unnamed = test_site(true);
        unnamed.join_founder_site.clear();
        assert_eq!(unnamed.joiner_founder(), None);
        let mut dashed = test_site(true);
        dashed.join_founder_site = "zagros-a".into();
        assert_eq!(
            dashed.founder_var("NB_ENCKEY").as_deref(),
            Some("ZAGROS_A_NB_ENCKEY")
        );
    }

    /// Phase 12 plans the portal, its public intake, onboard-runner and
    /// grant-keyd through the pins, as phase 14 plans a type's services: a
    /// component ops/pins/fleet-pins.yaml declares absent for the site's group
    /// is a SKIPPED line naming the deviation, and runs no play.
    #[test]
    fn phase_12_skips_the_admin_surfaces_the_pins_declare_absent() {
        let o = Options {
            ack: "",
            env: "zagros",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let tree = tempfile::tempdir().unwrap();
        let pins = tree.path().join("ops/pins");
        std::fs::create_dir_all(&pins).unwrap();
        let comp = |name: &str, var: &str| {
            format!("  {name}:\n    var: {var}\n    fleet: \"x@sha256:1\"\n    deviations:\n      zagros_hosts:\n        absent: true\n        reason: this site runs no admin surfaces\n")
        };
        std::fs::write(pins.join("fleet-pins.yaml"), format!("goatnets:\n  zagros:\n    members: [alpha_hosts, zagros_hosts]\ncomponents:\n{}{}{}", comp("portal", "portal_image"), comp("onboard-runner", "onboard_runner_image"), comp("grant-keyd", "grant_keyd_image"))).unwrap();
        let plays = [
            "portal-deploy.yml",
            "onboard-intake-deploy.yml",
            "onboard-runner-deploy.yml",
            "grant-keyd-deploy.yml",
        ];
        let ev = plan(tree.path(), &test_site(false), &o, "RESUME");
        let ran = |ev: &[Event], play: &str| {
            ev.iter()
                .any(|e| matches!(e, Event::Phase(p) if p.cmd.contains(play)))
        };
        for play in plays {
            assert!(
                !ran(&ev, play),
                "{play} is not planned at a site whose pins declare it absent"
            );
        }
        let skip = |label: &str| {
            ev.iter().find_map(|e| match e {
                Event::Skip {
                    n: 12,
                    label: l,
                    lines,
                    ..
                } if l.starts_with(label) => Some(lines.join(" ")),
                _ => None,
            })
        };
        assert_eq!(
            skip("portal (registry").as_deref(),
            Some("SKIPPED — ops/pins/fleet-pins.yaml declares portal absent on zagros_hosts")
        );
        assert_eq!(skip("onboarding intake").as_deref(), Some("SKIPPED — ops/pins/fleet-pins.yaml declares portal absent on zagros_hosts, and the intake forwards to that portal"));
        assert_eq!(
            skip("onboard-runner").as_deref(),
            Some(
                "SKIPPED — ops/pins/fleet-pins.yaml declares onboard-runner absent on zagros_hosts"
            )
        );
        assert_eq!(
            skip("grant-keyd").as_deref(),
            Some("SKIPPED — ops/pins/fleet-pins.yaml declares grant-keyd absent on zagros_hosts")
        );
        // A member of the same goatnet that declares nothing absent keeps every row.
        let mut other = test_site(false);
        other.group = "alpha_hosts".into();
        let oev = plan(tree.path(), &other, &o, "RESUME");
        for play in plays {
            assert!(ran(&oev, play), "{play} at a site that runs it");
        }
        // A goatlite's sidecar (ops/pins/lite-pins.yaml, rendered) marks a
        // component with no fleet value absent although its group_vars pin the
        // image and phase 12 deploys it: that is not a deviation the site
        // declared, so the row stays.
        std::fs::write(pins.join("lite-pins.yaml"), "goatnets:\n  meadow:\n    members: [meadow_hosts]\ncomponents:\n  grant-keyd:\n    deviations:\n      meadow:\n        absent: true\n").unwrap();
        let mut lite = test_site(false);
        lite.group = "meadow_hosts".into();
        assert!(
            ran(
                &plan(tree.path(), &lite, &o, "RESUME"),
                "grant-keyd-deploy.yml"
            ),
            "grant-keyd at a goatlite"
        );
    }

    fn phase_lines(s: &Site, o: &Options) -> Vec<(u32, String, String)> {
        plan(&repo_root(), s, o, "RESUME")
            .into_iter()
            .filter_map(|e| match e {
                Event::Phase(p) => Some((p.n, p.label, p.cmd)),
                _ => None,
            })
            .collect()
    }

    fn dry_run_options(from: u32, to: u32) -> Options<'static> {
        Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from,
            to,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        }
    }

    /// traefik_acme_dns_provider: azure: phase 7 passes no credential on the
    /// command line and first tests the client secret is set, so the runner
    /// names it; a joiner's group_vars name its own, so it gets no test. The
    /// default stays the Cloudflare row.
    #[test]
    fn an_azure_dns_site_asks_for_the_client_secret_not_a_cloudflare_token() {
        let o = dry_run_options(1, 14);
        for joiner in [false, true] {
            let mut s = test_site(joiner);
            s.profile = "internet".into();
            if joiner {
                s.mesh_dns = Some(test_mesh_dns());
            }
            s.acme_dns_provider = "azure".into();
            let lines = phase_lines(&s, &o);
            let tls = lines
                .iter()
                .find(|l| l.0 == 7 && l.1.contains("public TLS certificate"))
                .expect("phase 7 TLS row");
            assert!(
                !tls.2.contains("cf_api_token") && !tls.2.contains("CLOUDFLARE"),
                "{}",
                tls.2
            );
            assert!(
                tls.2.ends_with("traefik-acme.yml -e target=zagros_hosts"),
                "{}",
                tls.2
            );
            assert_eq!(
                tls.2
                    .contains("test -n \"$(printenv AZURE_DNS_CLIENT_SECRET_ZAGROS)\" && "),
                !joiner,
                "{}",
                tls.2
            );
        }
        let mut f = test_site(false);
        f.profile = "internet".into();
        let lines = phase_lines(&f, &o);
        let tls = lines
            .iter()
            .find(|l| l.0 == 7 && l.1.contains("public TLS certificate"))
            .expect("phase 7 TLS row");
        assert!(
            tls.2.contains("CLOUDFLARE_API_TOKEN_ZAGROS") && !tls.2.contains("AZURE"),
            "{}",
            tls.2
        );
    }

    /// A joining internet site shares its founder's relay fleet (ADR 1085): it
    /// connects to the founder's relays from the founder's relay inventory,
    /// takes its certificate on the token its own group_vars declare (the
    /// founder's zone token), and plans no relay tier, no relay renewal proof
    /// and no relay inventory of its own. A founder keeps all of them.
    #[test]
    fn a_joining_internet_site_uses_its_founders_relays_and_plans_none_of_its_own() {
        let o = dry_run_options(1, 14);
        let mut j = test_site(true);
        j.profile = "internet".into();
        j.mesh_dns = Some(test_mesh_dns());
        let lines = phase_lines(&j, &o);
        assert!(
            !lines
                .iter()
                .any(|l| l.2.contains("hosts-zagros.ini") || l.2.contains("terraform-zagros")),
            "a joiner's plan reads a relay inventory of its own"
        );
        assert!(
            !lines
                .iter()
                .any(|l| l.2.contains("CLOUDFLARE_API_TOKEN_ZAGROS")),
            "a joiner's plan reads a Cloudflare token of its own"
        );
        assert!(
            !lines.iter().any(|l| l.1.contains("relay tier")),
            "a joiner's plan deploys relays"
        );
        assert!(
            !plan(&repo_root(), &j, &o, "RESUME")
                .iter()
                .any(|e| matches!(e, Event::RenewalStart { .. } | Event::RenewalJoin { .. })),
            "a joiner proves a relay renewal it does not own"
        );
        let gen = lines
            .iter()
            .position(|l| {
                l.0 == 5
                    && l.2.ends_with(
                        "ops/ansible/inventory/generate-relays.sh' alpha terraform-alpha",
                    )
            })
            .expect("phase 5 generates the founder's relay inventory");
        let connect = lines
            .iter()
            .position(|l| l.0 == 5 && l.1.contains("relay-connect"))
            .expect("phase 5 relay-connect");
        assert!(
            gen < connect,
            "the founder's relay inventory comes before the relay connection"
        );
        assert!(
            lines[connect].2.contains(" -i inventory/hosts-alpha.ini ")
                && lines[connect]
                    .2
                    .contains("-e rathole_client_target=zagros_hosts"),
            "{}",
            lines[connect].2
        );
        let tls_row = lines
            .iter()
            .find(|l| l.0 == 7 && l.1.contains("public TLS certificate"))
            .expect("phase 7 TLS row");
        assert!(
            tls_row
                .2
                .ends_with("traefik-acme.yml -e target=zagros_hosts"),
            "the TLS row passes no token of the joiner's own"
        );
        assert!(
            lines
                .iter()
                .any(|l| l.0 == 7 && l.2.contains("relay-ingress-add-site.yml")),
            "the joiner is still wired into the founder's relay ingress"
        );
        // A founder keeps its own relays.
        let mut f = test_site(false);
        f.profile = "internet".into();
        let fl = phase_lines(&f, &o);
        assert!(fl
            .iter()
            .any(|l| l.0 == 5 && l.2.ends_with("generate-relays.sh' zagros terraform-zagros")));
        assert!(fl.iter().any(|l| l.0 == 5
            && l.1.contains("relay-connect")
            && l.2.contains("-i inventory/hosts-zagros.ini")));
        assert!(fl.iter().any(|l| l.0 == 7
            && l.1.contains("public TLS certificate")
            && l.2.contains("CLOUDFLARE_API_TOKEN_ZAGROS")));
        assert!(fl.iter().any(|l| l.0 == 7 && l.1.contains("relay tier")));
    }

    /// In island mode (inter_site_spock_topology: explicit) a joiner's own
    /// wiring asserts the reverse subscription of every peer it names, so each
    /// of those peers gets the mirror before it, not the founder alone.
    #[test]
    fn in_island_mode_every_peer_the_joiner_names_gets_the_mirror() {
        let o = dry_run_options(1, 14);
        let mut j = test_site(true);
        j.spock_peers = vec!["gamma-c".into()];
        let lines = phase_lines(&j, &o);
        let founder = lines
            .iter()
            .position(|l| l.0 == 6 && l.1.starts_with("[joiner] founder-side mirror"))
            .expect("the founder's mirror");
        let peer = lines
            .iter()
            .position(|l| l.0 == 6 && l.1.starts_with("[joiner] peer-side mirror"))
            .expect("the other peer's mirror");
        let again = lines
            .iter()
            .position(|l| l.1.starts_with("[joiner] the joiner's Spock wiring again"))
            .unwrap();
        assert!(
            founder < peer && peer < again,
            "both mirrors come before the joiner's wiring asserts them"
        );
        assert!(lines[founder].2.contains("spock-mesh-wire.yml --limit alpha_hosts -e '{\"inter_site_spock_peers\":[\"zagros\"]"), "{}", lines[founder].2);
        assert!(lines[peer].1.contains("gamma_c_hosts"), "{}", lines[peer].1);
        // A peer besides the founder that does not answer ends its mirror as
        // owed; the founder's mirror must run.
        assert!(lines[peer].2.contains("spock-mesh-wire.yml --limit gamma_c_hosts -e '{\"inter_site_spock_peers\":[\"zagros\"],\"ory_spock_reconcile_history\":false,\"spock_peer_owed_if_down\":true}'"), "{}", lines[peer].2);
        assert!(
            !lines[founder].2.contains("spock_peer_owed_if_down"),
            "{}",
            lines[founder].2
        );
        // Then drift-watch at the founder, the peer and the joiner, each with no
        // peer override, so each reads every peer site its own group_vars wire;
        // only the peer's may end as owed.
        let drift: Vec<&(u32, String, String)> = lines
            .iter()
            .filter(|l| l.2.contains("spock-drift-watch.yml"))
            .collect();
        assert_eq!(
            drift
                .iter()
                .map(|l| l.2.split("spock-drift-watch.yml ").nth(1).unwrap())
                .collect::<Vec<_>>(),
            vec![
                "--limit alpha_hosts",
                "--limit gamma_c_hosts -e spock_peer_owed_if_down=true",
                "--limit zagros_hosts"
            ]
        );
        assert!(drift
            .iter()
            .all(|l| l.0 == 6 && !l.2.contains("inter_site_spock_peers")));
        assert!(
            lines
                .iter()
                .position(|l| l.2.contains("spock-drift-watch.yml"))
                .unwrap()
                > again
        );
        // Each mirror is its own node of the graph.
        let dag = load_graph(&repo_root());
        assert_eq!(
            graph_node(&dag, 6, &lines[peer].1).map(|d| d.id.as_str()),
            Some("peer-mirror")
        );
        assert_eq!(
            graph_node(&dag, 6, &lines[founder].1).map(|d| d.id.as_str()),
            Some("founder-mirror")
        );
    }

    /// The peers owed a mirror, as read_site reads them from the joiner's
    /// group_vars: in island mode the sites it names other than itself and its
    /// founder (whose mirror is always planned); in any other topology none.
    #[test]
    fn the_peers_owed_a_mirror_are_the_ones_an_island_mode_joiner_names() {
        let t = crate::testdir::path("gb-spock-peers-");
        std::fs::create_dir_all(&t).unwrap();
        let gv = t.join("vars.yml");
        std::fs::write(&gv, "site_id: zagros\ninter_site_spock_topology: explicit\ninter_site_spock_peers:\n  - alpha\n  - gamma-c\n  - zagros\n  - delta\n").unwrap();
        assert_eq!(
            spock_mirror_peers(&gv, "zagros", "alpha"),
            vec!["gamma-c".to_string(), "delta".to_string()]
        );
        std::fs::write(
            &gv,
            "inter_site_spock_topology: explicit\ninter_site_spock_peers: [alpha]\n",
        )
        .unwrap();
        assert!(spock_mirror_peers(&gv, "zagros", "alpha").is_empty());
        std::fs::write(
            &gv,
            "inter_site_spock_topology: full_mesh\ninter_site_spock_peers: [alpha, gamma-c]\n",
        )
        .unwrap();
        assert!(spock_mirror_peers(&gv, "zagros", "alpha").is_empty());
        assert!(spock_mirror_peers(&t.join("absent.yml"), "zagros", "alpha").is_empty());
        let _ = std::fs::remove_dir_all(&t);
    }

    /// Phase 9's SPIRE row names the site it changes: this site's own server,
    /// called the founder's only on the founder. Both labels keep their graph
    /// node and their teardown declaration.
    #[test]
    fn the_spire_row_names_the_site_it_changes() {
        let o = dry_run_options(1, 14);
        let spire = |s: &Site| {
            phase_lines(s, &o)
                .into_iter()
                .find(|l| l.0 == 9 && l.2.contains("spire-deploy.yml"))
                .expect("the SPIRE row")
                .1
        };
        let (j, f) = (spire(&test_site(true)), spire(&test_site(false)));
        assert_eq!(j, "SPIRE server on this site (workload identity)");
        assert_eq!(
            f,
            "SPIRE server on this site, the founder (workload identity)"
        );
        let (dag, decls) = (
            load_graph(&repo_root()),
            load_teardown(&repo_root()).unwrap(),
        );
        for l in [&j, &f] {
            assert_eq!(
                graph_node(&dag, 9, l).map(|d| d.id.as_str()),
                Some("spire"),
                "{l}"
            );
            assert_eq!(
                serde_json::to_string(&teardown_decl(&decls, l).expect(l).services).unwrap(),
                r#"["spire-server","spire-agent"]"#
            );
        }
    }

    /// The founder's phase 11 step names the four names a sign-in resolves,
    /// under the site's zone, on one /etc/hosts line at the first host's mesh
    /// address: the dashboard, the management API, Hydra (the dashboard's
    /// AUTH_AUTHORITY) and Kratos.
    #[test]
    fn the_founders_phase_11_step_names_the_four_dashboard_hosts() {
        let o = dry_run_options(1, 14);
        let mut f = test_site(false);
        f.profile = "internet".into();
        f.site_dns_zone = "zagros.example.org".into();
        let step = phase_lines(&f, &o)
            .into_iter()
            .find(|l| l.0 == 11 && l.1.contains("first login"))
            .expect("the phase 11 step")
            .2;
        assert!(step.contains("'<mesh_ip_a> dashboard.zagros.zagros.example.org mgmt.zagros.zagros.example.org oauth2.zagros.zagros.example.org auth.zagros.zagros.example.org'"), "{step}");
        assert!(
            step.contains("mesh_ip_a in group_vars/zagros_hosts/vars.yml"),
            "{step}"
        );
        assert!(!step.contains("three dashboard hosts"), "{step}");
        // A site that declares no zone is told where it goes.
        f.site_dns_zone.clear();
        let step = phase_lines(&f, &o)
            .into_iter()
            .find(|l| l.0 == 11 && l.1.contains("first login"))
            .unwrap()
            .2;
        assert!(step.contains("dashboard.zagros.<site_dns_zone>"), "{step}");
    }

    /// The cross-goatnet row deploys the goatnet's own relay-health box, which
    /// is the founder's: a joining site skips it and says whose it is.
    #[test]
    fn a_joining_site_skips_the_goatnets_relay_health_box() {
        let o = dry_run_options(1, 14);
        let rows = |s: &Site| {
            plan(&repo_root(), s, &o, "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) if p.label.starts_with("join the cross-goatnet surfaces") => {
                        Some(format!("RUN {}", p.cmd))
                    }
                    Event::Skip { label, lines, .. }
                        if label.starts_with("join the cross-goatnet surfaces") =>
                    {
                        Some(lines.join(" | "))
                    }
                    _ => None,
                })
                .collect::<Vec<_>>()
        };
        let j = rows(&test_site(true));
        assert_eq!(j.len(), 1, "{j:?}");
        assert!(
            j[0].starts_with("SKIPPED — a joining site") && j[0].contains("founder alpha"),
            "{}",
            j[0]
        );
        let f = rows(&test_site(false));
        assert!(
            f.len() == 1
                && f[0].starts_with("RUN ")
                && f[0].ends_with("cross-env-apply.sh' --require zagros --only zagros"),
            "{f:?}"
        );
    }

    /// A joining internet site runs its own mesh DNS replica at phase 12, as
    /// its own nameserver group (ADR 1235): a gate on the founder's API token,
    /// then goat-coredns.yml on the site's group with the goatnet's zone, the
    /// founder's management and the founder's core group as the second
    /// replica. A founder site keeps its zone-only step. read_site derives
    /// the joiner's values from the checkout, and refuses a site with no zone
    /// to serve (GB-280).
    #[test]
    fn a_joining_internet_site_runs_its_mesh_dns_replica_at_phase_12() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(true);
        s.profile = "internet".into();
        s.mesh_dns = Some(test_mesh_dns());
        let lines = phase_lines(&s, &o);
        let gate = lines
            .iter()
            .position(|l| l.2.contains("require-secret.sh' GB-281 ALPHA_NB_API_TOKEN"))
            .expect("the token gate");
        assert_eq!(lines[gate].0, 12);
        let dns = &lines[gate + 1];
        assert_eq!(dns.0, 12);
        assert!(dns.2.ends_with("goat-coredns.yml --limit zagros_hosts -e mesh_dns_zone_dir_name=alpha -e mesh_coredns_smoke_test_name=isitup.alpha.zagros.example.org -e netbird_nameserver_group_name=zagros-mesh-dns -e netbird_api=https://zagros.example.org/api -e netbird_api_token_envvar=ALPHA_NB_API_TOKEN -e mesh_dns_peer_replica_group=alpha_hosts"), "{}", dns.2);
        assert!(!lines
            .iter()
            .any(|l| l.1.contains("joiners use the founder's DNS")));
        // A founder site keeps its zone-only step.
        let mut f = test_site(false);
        f.profile = "internet".into();
        let fl = phase_lines(&f, &o);
        assert!(fl.iter().any(|l| l.1
            == "[internet] mesh CoreDNS (only if this site has a mesh zone)"
            && l.2.contains("goat-coredns.yml --limit zagros_hosts;")));
        assert!(!fl.iter().any(|l| l.2.contains("require-secret.sh")));
    }

    /// Class 5 (GB-560): on a goatnet that names a hub, a joining internet
    /// site's run deploys its replica and writes no NetBird object; the site's
    /// nameserver group is written by goat-coredns.yml's NetBird part on the
    /// hub's group, through the hub's management, the site's first host's
    /// replica first and the founder's second, as join-node writes it.
    #[test]
    fn a_joining_internet_sites_mesh_dns_group_is_written_at_the_hub() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(true);
        s.profile = "internet".into();
        s.mesh_dns = Some(test_mesh_dns());
        s.mesh_dns_hub = Some((
            "alpha".into(),
            crate::joinnode::MeshDnsHub {
                site: "zagros".into(),
                group: "alpha_hosts".into(),
                api: "https://zagros.example.org/api".into(),
                token: "ALPHA_NB_API_TOKEN".into(),
                handset: "-e handset_dns_enabled=false".into(),
            },
        ));
        let lines = phase_lines(&s, &o);
        let dns: Vec<&(u32, String, String)> = lines
            .iter()
            .filter(|l| l.2.contains("goat-coredns.yml"))
            .collect();
        assert_eq!(dns.len(), 2, "{dns:#?}");
        assert!(dns.iter().all(|l| l.0 == 12));
        // No step runs the play on the site's own group with the group write on.
        // The play asserts its API token before any task, so the site's run
        // names the hub's token too, after the gate that resolves it.
        assert!(dns[0].2.ends_with("goat-coredns.yml --limit zagros_hosts -e mesh_dns_zone_dir_name=alpha -e mesh_coredns_smoke_test_name=isitup.alpha.zagros.example.org -e netbird_api_token_envvar=ALPHA_NB_API_TOKEN -e mesh_dns_register_group=false"), "{}", dns[0].2);
        let gate = lines
            .iter()
            .position(|l| l.2.contains("require-secret.sh' GB-281 ALPHA_NB_API_TOKEN"))
            .expect("the token gate");
        assert!(
            lines[gate + 1].2 == dns[0].2 && lines[gate + 2].2 == dns[1].2,
            "the gate, then the site's run, then the hub's"
        );
        for want in [
            " goat-coredns.yml -l alpha_hosts --tags netbird-nameserver ",
            "-e netbird_nameserver_group_name=zagros-mesh-dns ",
            "-e mesh_dns_group_site=zagros ",
            "-e netbird_nameserver_domain=zagros.example.org ",
            "-e netbird_api=https://zagros.example.org/api ",
            "-e netbird_api_token_envvar=ALPHA_NB_API_TOKEN ",
            "-e handset_dns_enabled=false ",
            r#"'{"mesh_dns_servers": [{"host": "{{ groups[\"zagros_hosts\"][0] }}", "mesh_ip": "{{ hostvars[groups[\"zagros_hosts\"][0]].mesh_ip_a }}"}, {"host": "{{ groups[\"alpha_hosts\"][0] }}", "mesh_ip": "{{ hostvars[groups[\"alpha_hosts\"][0]].mesh_ip_a }}"}]}'"#,
        ] {
            assert!(dns[1].2.contains(want), "{want:?} in {}", dns[1].2);
        }
        assert!(dns[1].1.contains("hub (alpha, alpha_hosts"), "{}", dns[1].1);
    }

    /// Six plays reach the founder alone through `-l "$FOUNDER_HOST"`, the
    /// declared naming rule (SPIRE, the LAN service surface, the LAN TLS
    /// routes, the dashboard, the portal, grant-keyd). An inventory whose
    /// founder is named otherwise, beside another host the pattern does match,
    /// let ansible print "skipping: no hosts matched" and exit 0 having done
    /// nothing. Each of those commands now runs its check first, in the same
    /// command: no host of the site's group in the two management inventories
    /// matches the limit, and the play is refused with GB-355, naming the
    /// pattern, the group and the inventories.
    #[test]
    fn a_founder_limit_that_selects_no_host_of_the_group_is_refused() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let t = crate::testdir::path("goatbuilder-founder-limit-");
        let root: &Path = t.as_ref();
        std::fs::create_dir_all(root.join("ops/scripts")).unwrap();
        std::fs::create_dir_all(root.join("ops/ansible/inventory")).unwrap();
        std::fs::copy(
            repo_root().join("ops/scripts/inventory-hosts.py"),
            root.join("ops/scripts/inventory-hosts.py"),
        )
        .unwrap();
        let limit = "-l \"$FOUNDER_HOST\"";
        let mut checks = Vec::new();
        for (profile, plays) in [("lan", 8), ("internet", 6)] {
            let mut s = test_site(false);
            s.profile = profile.into();
            s.repo = root.display().to_string();
            let lines = phase_lines(&s, &o);
            let limited: Vec<&(u32, String, String)> =
                lines.iter().filter(|l| l.2.contains(limit)).collect();
            assert_eq!(limited.len(), plays, "{profile}: {limited:#?}");
            for l in limited {
                let (check, play) = l.2.split_once(" && PRE ").unwrap_or_else(|| {
                    panic!("{profile} phase {}: no play after a check: {}", l.0, l.2)
                });
                assert!(
                    check.ends_with("--first-host zagros --require GB-355)\""),
                    "{profile} phase {} {}: the check must come first: {}",
                    l.0,
                    l.1,
                    l.2
                );
                assert!(play.contains(limit));
                // A row guarded on a site flag runs its check inside the guard
                // (`if grep ...; then <check> && PRE ...`): run the check alone.
                let (cd, rest) = check.split_once(" && ").unwrap();
                let fc = &rest[rest
                    .find("FOUNDER_HOST=")
                    .unwrap_or_else(|| panic!("no founder check in {check}"))..];
                checks.push(format!("{cd} && {fc}"));
            }
        }
        let run = |c: &str| Command::new("sh").arg("-c").arg(c).output().unwrap();
        // The founder named off the rule, and another host the pattern matches:
        // the case ansible passes having done nothing.
        std::fs::write(root.join("ops/ansible/inventory/mgmt-hosts.ini"), "[zagros_hosts]\ncore-1 ansible_host=192.0.2.10\n\n[zagros_obs_hosts]\nmgmt-zagros-01-obs ansible_host=192.0.2.11\n").unwrap();
        for c in &checks {
            let out = run(c);
            let err = String::from_utf8_lossy(&out.stderr);
            assert_eq!(out.status.code(), Some(1), "{c}\n{err}");
            assert!(err.starts_with("GB-355: "), "{err}");
            for word in [
                "'mgmt-zagros-01*'",
                "[zagros_hosts]",
                "inventory/mgmt-hosts.ini",
                "inventory/mgmt-hosts-mesh.ini",
            ] {
                assert!(err.contains(word), "{word} not in: {err}");
            }
        }
        // The founder named by the rule, in the mesh inventory a later file
        // adds: every check passes, prints nothing, and limits to that host.
        std::fs::write(
            root.join("ops/ansible/inventory/mgmt-hosts-mesh.ini"),
            "[zagros_hosts]\nmgmt-zagros-01 ansible_host=100.127.0.10\n",
        )
        .unwrap();
        for c in &checks {
            let out = run(c);
            assert_eq!(
                out.status.code(),
                Some(0),
                "{c}\n{}",
                String::from_utf8_lossy(&out.stderr)
            );
            assert!(out.stdout.is_empty() && out.stderr.is_empty());
            assert_eq!(
                String::from_utf8_lossy(
                    &run(&format!("{c} && printf %s \"$FOUNDER_HOST\"")).stdout
                ),
                "mgmt-zagros-01"
            );
        }
        // GBI-44: a founder whose core pair is named by ADR 1282 and declares
        // its router_role. The A side is the first host; the name rule above
        // would select none of them, and the play would be refused.
        std::fs::remove_file(root.join("ops/ansible/inventory/mgmt-hosts-mesh.ini")).unwrap();
        std::fs::write(root.join("ops/ansible/inventory/mgmt-hosts.ini"), "[zagros_hosts]\ncore-b-lab-zagros-pi ansible_host=192.0.2.11 router_role=B\ncore-a-lab-zagros-karbon ansible_host=192.0.2.10 router_role=A\n").unwrap();
        for c in &checks {
            let out = run(&format!("{c} && printf %s \"$FOUNDER_HOST\""));
            assert_eq!(
                out.status.code(),
                Some(0),
                "{c}\n{}",
                String::from_utf8_lossy(&out.stderr)
            );
            assert_eq!(
                String::from_utf8_lossy(&out.stdout),
                "core-a-lab-zagros-karbon",
                "{c}"
            );
        }
    }

    /// A rerun of phase 12 on a founder after join-node added a node to the
    /// site's own group failed in the account baseline: the play is `hosts:
    /// all`, it ran with `--limit <site>_hosts`, and the new node has no
    /// postgres-a. It reaches the founder alone (`--limit`, which
    /// ops/ci/check-standup-golden-path.py requires of a `hosts: all` play),
    /// its GB-355 check first, in both profiles; a joining site runs it nowhere.
    #[test]
    fn the_account_baseline_reaches_the_founder_alone() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for profile in ["lan", "internet"] {
            let mut s = test_site(false);
            s.profile = profile.into();
            let lines = phase_lines(&s, &o);
            let base: Vec<&(u32, String, String)> = lines
                .iter()
                .filter(|l| l.2.contains("goat-netbird-account-init.yml"))
                .collect();
            assert_eq!(base.len(), 1, "{profile}: {base:#?}");
            let (check, play) = base[0]
                .2
                .split_once(" && PRE ")
                .unwrap_or_else(|| panic!("{profile}: no check before the play: {}", base[0].2));
            assert!(
                check.ends_with("--first-host zagros --require GB-355)\""),
                "{profile}: {}",
                base[0].2
            );
            assert!(
                play.ends_with("goat-netbird-account-init.yml --limit \"$FOUNDER_HOST\""),
                "{profile}: {}",
                base[0].2
            );
        }
        let mut j = test_site(true);
        j.profile = "lan".into();
        assert!(!phase_lines(&j, &o)
            .iter()
            .any(|l| l.2.contains("goat-netbird-account-init.yml")));
    }

    /// Phase 5 no longer stops on purpose and phase 6 no longer re-runs the whole
    /// mgmt stack: 5 runs site-bootstrap's `stack` plays, 6 deploys Ory and then
    /// the `after-ory` plays, whose seed waits for the schema with Ory up.
    #[test]
    fn phase_5_runs_the_stack_and_phase_6_the_rest_after_ory() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        let sb: Vec<&(u32, String, String)> = lines
            .iter()
            .filter(|l| l.2.contains("site-bootstrap.yml"))
            .collect();
        assert_eq!(sb.len(), 2, "{sb:?}");
        assert_eq!(sb[0].0, 5);
        assert!(sb[0].2.ends_with("--skip-tags after-ory"), "{}", sb[0].2);
        assert!(
            !sb[0].2.contains("never had Ory") && !sb[0].2.contains("grep"),
            "no expected-stop wrapper: {}",
            sb[0].2
        );
        assert_eq!(sb[1].0, 6);
        assert!(sb[1].2.ends_with("--skip-tags stack"), "{}", sb[1].2);
        let ory = lines
            .iter()
            .position(|l| l.2.contains("ory-deploy.yml"))
            .unwrap();
        let rest = lines
            .iter()
            .position(|l| l.2.ends_with("--skip-tags stack"))
            .unwrap();
        assert!(ory < rest, "Ory deploys before the account seed");
        // A joiner's pass 3 runs the after-ory plays only: the stack plays read
        // nothing pass 3 changes, so they would repeat pass 1 to no effect.
        let j = phase_lines(&test_site(true), &o);
        let jsb: Vec<&(u32, String, String)> = j
            .iter()
            .filter(|l| l.2.contains(" site-bootstrap"))
            .collect();
        assert!(jsb[0].2.ends_with("--skip-tags after-ory"));
        assert!(
            jsb[1]
                .2
                .ends_with("-e ory_spock_wire_subscriptions=false --skip-tags stack"),
            "{}",
            jsb[1].2
        );
        // A joiner's site_id is a play variable: an extra one reaches every host.
        for l in &jsb {
            assert!(
                l.2.contains(" site-bootstrap-for.yml -e bootstrap_site=zagros "),
                "{}",
                l.2
            );
            assert!(!l.2.contains("-e site_id="), "{}", l.2);
        }
        // Ory is staged: joiner node + repset, founder subscription, joiner subscription + reconcile.
        let pass3 = j
            .iter()
            .position(|l| l.2.contains("-e ory_spock_wire_subscriptions=false"))
            .unwrap();
        let mirror = j
            .iter()
            .position(|l| l.1.contains("founder-side mirror"))
            .unwrap();
        let again = j
            .iter()
            .position(|l| l.2.ends_with("spock-mesh-wire.yml --limit zagros_hosts"))
            .unwrap();
        assert!(pass3 < mirror && mirror < again, "{pass3} {mirror} {again}");
        assert!(
            j[mirror]
                .2
                .contains("\"ory_spock_reconcile_history\":false"),
            "{}",
            j[mirror].2
        );
        // A founder keeps the plain form.
        assert!(
            sb.iter()
                .all(|l| l.2.contains(" site-bootstrap.yml -e site_id=zagros ")),
            "{sb:?}"
        );
    }

    /// A joiner's pass 2 runs the generic site-seed-from-peer.yml when the site
    /// keeps no <site>-seed-from-peer.yml of its own, and the site's own play
    /// when it does.
    /// A site's own copy of the seed play is checked against the generic play
    /// it was derived from, right before phase 6 runs it (GB-362,
    /// ops/scripts/check-site-play-current.py). A site that keeps no copy gets
    /// no such step, so its plan is unchanged.
    #[test]
    fn a_site_copy_of_the_seed_play_is_checked_before_it_runs() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let none = phase_lines(&test_site(true), &o);
        assert!(
            !none
                .iter()
                .any(|l| l.2.contains("check-site-play-current.py")),
            "no copy, no check"
        );
        let t = crate::testdir::path("gb-site-play-gate-");
        std::fs::create_dir_all(t.join("ops/ansible")).unwrap();
        std::fs::write(t.join("ops/ansible/zagros-seed-from-peer.yml"), "---\n").unwrap();
        let phases: Vec<Phase> = plan(&t, &test_site(true), &o, "RESUME")
            .into_iter()
            .filter_map(|e| match e {
                Event::Phase(p) => Some(p),
                _ => None,
            })
            .collect();
        let _ = std::fs::remove_dir_all(&t);
        let gate = phases
            .iter()
            .position(|p| p.cmd.contains("check-site-play-current.py"))
            .expect("a check of the site's copy");
        let seed = phases
            .iter()
            .position(|p| p.label.starts_with("[joiner] seed-from-peer"))
            .unwrap();
        assert_eq!(gate + 1, seed, "the check runs right before the seed");
        assert_eq!((phases[gate].n, phases[gate].kind), (6, "GATE"));
        assert!(
            phases[gate]
                .cmd
                .ends_with("check-site-play-current.py' --repo '/r' zagros seed-from-peer.yml"),
            "{}",
            phases[gate].cmd
        );
        assert!(
            phases[seed].cmd.contains(" zagros-seed-from-peer.yml "),
            "{}",
            phases[seed].cmd
        );
    }

    #[test]
    fn joiner_seed_falls_back_to_the_generic_play() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let j = phase_lines(&test_site(true), &o);
        let seed: Vec<&(u32, String, String)> = j
            .iter()
            .filter(|l| l.1.starts_with("[joiner] seed-from-peer"))
            .collect();
        assert_eq!(seed.len(), 1, "{seed:?}");
        assert_eq!(seed[0].0, 6);
        assert!(
            seed[0]
                .2
                .contains(" site-seed-from-peer.yml -e site_id=zagros"),
            "{}",
            seed[0].2
        );
        assert!(
            !seed[0].2.contains("missing "),
            "no refusal for an absent per-site play: {}",
            seed[0].2
        );
        let f = phase_lines(&test_site(false), &o);
        assert!(
            !f.iter().any(|l| l.2.contains("seed-from-peer")),
            "a founder never seeds"
        );
        let t = crate::testdir::path("gb-seed-play-");
        std::fs::create_dir_all(t.join("ops/ansible")).unwrap();
        assert_eq!(
            site_play(&t, "zagros", "seed-from-peer.yml"),
            "site-seed-from-peer.yml"
        );
        std::fs::write(t.join("ops/ansible/zagros-seed-from-peer.yml"), "---\n").unwrap();
        assert_eq!(
            site_play(&t, "zagros", "seed-from-peer.yml"),
            "zagros-seed-from-peer.yml"
        );
        assert_eq!(
            bootstrap_play(&t, "zagros"),
            "site-bootstrap-for.yml -e bootstrap_site=zagros"
        );
        std::fs::write(t.join("ops/ansible/zagros-bootstrap.yml"), "---\n").unwrap();
        assert_eq!(bootstrap_play(&t, "zagros"), "zagros-bootstrap.yml");
        let _ = std::fs::remove_dir_all(&t);
    }

    /// A fresh site reaches phase 9 with no slot fragment: the portal that
    /// writes it comes in phase 12. Phase 9 asks the router's play for its
    /// first-render check, founder and joiner alike, and asks nothing else of
    /// the role (no unconditional bootstrap).
    #[test]
    fn phase_9_asks_for_the_first_render_check_on_a_fresh_site() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for joiner in [false, true] {
            let lines = phase_lines(&test_site(joiner), &o);
            let router: Vec<_> = lines
                .iter()
                .filter(|l| l.2.contains("zenoh-deploy.yml"))
                .collect();
            assert_eq!(router.len(), 1, "{router:?}");
            assert_eq!(router[0].0, 9);
            assert!(router[0].2.ends_with("zenoh-deploy.yml -e target=zagros_hosts -e zenoh_slot_fragment_bootstrap_if_unassigned=true"), "{}", router[0].2);
            assert!(
                !lines
                    .iter()
                    .any(|l| l.2.contains("zenoh_slot_fragment_bootstrap=")),
                "never the role's switch itself"
            );
        }
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        assert!(sh.contains("zenoh-deploy.yml -e target=$GROUP -e zenoh_slot_fragment_bootstrap_if_unassigned=true\""), "the script runs the same row");
    }

    /// After the declared ACL, phase 12 puts the site's own hosts' peers in its
    /// INFRA group (join-node phase 10 mints a node's key with the founder
    /// peer's groups), enrolling a LAN site's hosts first, since a LAN site has
    /// no phase 8. Both wait on mesh_enrollment_url. A joiner runs neither.
    #[test]
    fn phase_12_puts_the_founders_own_peers_in_infra_after_the_acl() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let tree = tempfile::tempdir().unwrap();
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        let lines = |repo: &Path, s: &Site| -> Vec<(u32, String, String)> {
            plan(repo, s, &o, "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some((p.n, p.label, p.cmd)),
                    _ => None,
                })
                .collect()
        };
        let at = |l: &Vec<(u32, String, String)>, needle: &str| {
            l.iter().position(|x| x.2.contains(needle))
        };
        // Undeclared: neither step, as on a goatlite.
        let none = lines(tree.path(), &test_site(false));
        assert!(
            at(&none, "netbird-infra-peers.yml").is_none()
                && !none
                    .iter()
                    .any(|l| l.0 == 12 && l.2.contains("mesh-enroll-host.yml"))
        );
        let gv = tree.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(
            gv.join("enrol.yml"),
            "mesh_enrollment_url: \"https://netbird.zagros.example.org:443\"\n",
        )
        .unwrap();
        let lan = lines(tree.path(), &test_site(false));
        let (acl, enrol, infra) = (
            at(&lan, "netbird-acl-bootstrap.yml").unwrap(),
            at(&lan, "mesh-enroll-host.yml").unwrap(),
            at(&lan, "netbird-infra-peers.yml").unwrap(),
        );
        assert!(acl < enrol && enrol < infra, "ACL, then enrol, then INFRA");
        assert_eq!((lan[enrol].0, lan[infra].0), (12, 12));
        assert!(
            lan[enrol].1.starts_with("[lan] enrol the site's own hosts"),
            "{}",
            lan[enrol].1
        );
        assert!(lan[infra].2.contains("netbird-infra-peers.yml -e target_site=zagros -e site_group=zagros_hosts -e netbird_mgmt_url="), "{}", lan[infra].2);
        assert!(
            !lan[infra].2.contains("--connection local"),
            "each host is read over its own transport: {}",
            lan[infra].2
        );
        assert!(
            lan[infra]
                .2
                .contains("&& PRE -i localhost, INV netbird-infra-peers.yml"),
            "through the ansible prefix, as every host play: {}",
            lan[infra].2
        );
        let row = sh
            .lines()
            .find(|l| l.contains("netbird-infra-peers.yml -e"))
            .unwrap();
        assert!(
            !row.contains("--connection local") && row.contains("$ANSIBLE_PRE -i localhost,"),
            "{row}"
        );
        let mut inet = test_site(false);
        inet.profile = "internet".into();
        let net = lines(tree.path(), &inet);
        assert!(at(&net, "netbird-infra-peers.yml").is_some());
        assert!(
            !net.iter()
                .any(|l| l.0 == 12 && l.2.contains("mesh-enroll-host.yml")),
            "an internet site enrols in phase 8"
        );
        let joiner = lines(tree.path(), &test_site(true));
        assert!(
            at(&joiner, "netbird-infra-peers.yml").is_none()
                && !joiner
                    .iter()
                    .any(|l| l.0 == 12 && l.2.contains("mesh-enroll-host.yml"))
        );
        assert!(
            sh.contains("netbird-infra-peers.yml -e target_site=$SITE -e site_group=$GROUP"),
            "the script runs the same row"
        );
        let dag = load_dag(&repo_root());
        assert_eq!(dag_lookup(&dag, &lan[infra].1).unwrap().id, "infra-peers");
        assert_eq!(dag_lookup(&dag, &lan[enrol].1).unwrap().id, "founder-enrol");
    }

    /// A joiner's standup turns signal federation on as join-node phase 13
    /// does (signal-federation-pair.md): the same rows, built by the same
    /// function, in phase 9 before the data router, with the gate first and
    /// the delivery proof last. A founder runs none. A joiner that declares
    /// it off gets the gate and a SKIP line, and no transport step.
    #[test]
    fn a_joiners_standup_turns_signal_federation_on_before_its_router() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let s = test_site(true);
        let j = phase_lines(&s, &o);
        let fed: Vec<&(u32, String, String)> = j
            .iter()
            .filter(|l| l.1.starts_with("[signal federation]"))
            .collect();
        let gv = repo_root().join("ops/ansible/group_vars/zagros_hosts/vars.yml");
        let (want, on) = crate::joinnode::signal_federation_rows(
            &repo_root(),
            "/r",
            &gv,
            "zagros",
            "alpha",
            "PRE",
            "INV",
        );
        assert!(on);
        assert_eq!(
            fed.iter()
                .map(|l| (l.1.clone(), l.2.clone()))
                .collect::<Vec<_>>(),
            want.iter()
                .map(|(_, l, c)| (l.clone(), c.clone()))
                .collect::<Vec<_>>(),
            "the rows are join-node's, unchanged"
        );
        assert!(fed.iter().all(|l| l.0 == 9), "{fed:?}");
        assert!(
            fed[0].2.contains(
                "signal-federation-check.py' zagros --peer alpha --resolve --require-env"
            ),
            "{}",
            fed[0].2
        );
        assert!(fed.last().unwrap().2.contains("signal-federation-verify.yml -e federation_site=zagros -e federation_peer_site=alpha"), "{}", fed.last().unwrap().2);
        let at = |needle: &str| j.iter().position(|l| l.2.contains(needle)).unwrap();
        assert!(
            at("signal-federation-verify.yml") < at("zenoh-deploy.yml"),
            "before the data router"
        );
        assert!(
            at("spock-mesh-wire.yml --limit zagros_hosts") < at("signal-federation-check.py"),
            "after the joiner's second Spock wiring"
        );
        // A founder runs no federation step of a joiner's.
        assert!(!phase_lines(&test_site(false), &o)
            .iter()
            .any(|l| l.2.contains("signal-federation")));
        // Declared off: the gate, then a SKIP line, and nothing converges.
        let tree = tempfile::tempdir().unwrap();
        let gvd = tree.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvd).unwrap();
        std::fs::write(gvd.join("vars.yml"), "goatnet_founder: false\njoin_founder_site: alpha\nsignal_federation_absent_reason: one node holds every peer\n").unwrap();
        let off: Vec<(u32, &'static str, String)> = plan(tree.path(), &s, &o, "RESUME")
            .into_iter()
            .filter_map(|e| match e {
                Event::Phase(p) if p.label.starts_with("[signal federation]") => {
                    Some((p.n, p.kind, p.cmd))
                }
                _ => None,
            })
            .collect();
        assert_eq!(
            off.iter().map(|l| l.1).collect::<Vec<_>>(),
            vec!["GATE", "SKIP"],
            "{off:?}"
        );
        assert!(!off
            .iter()
            .any(|l| l.2.contains("signal-federation-transport.yml")));
    }

    /// goatcore deploys no Forgejo: an obs host on a goatnet that declares no
    /// pub/sub state forge gets the bot mint as a SKIPPED line, not a step that
    /// stops the run; a goatnet that declares one gets the mint, stop and all.
    #[test]
    fn the_forgejo_bot_mint_skips_when_no_forge_is_declared() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(false);
        s.obs = true;
        s.obs_group = "zagros_obs_hosts".into();
        let tree = tempfile::tempdir().unwrap();
        let mint = |ev: &[Event]| -> (bool, bool) {
            let skip = ev.iter().any(|e| matches!(e, Event::Skip { n: 12, label, .. } if label.starts_with("mint the pubsub-state mirror bot")));
            let step = ev.iter().any(|e| matches!(e, Event::Phase(p) if p.n == 12 && p.stop_after && p.label.starts_with("mint the pubsub-state mirror bot")));
            (skip, step)
        };
        assert_eq!(mint(&plan(tree.path(), &s, &o, "RESUME")), (true, false));
        let gv = tree.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(gv.join("pubsub-state.yml"), "---\n").unwrap();
        assert_eq!(mint(&plan(tree.path(), &s, &o, "RESUME")), (false, true));
    }

    /// The image pull starts after phase 2 and is joined before phase 5, and only
    /// when phase 5 is in the run's range.
    #[test]
    fn the_image_pull_runs_between_phase_2_and_phase_5() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let at = |ev: &[Event]| -> Vec<String> {
            ev.iter()
                .map(|e| match e {
                    Event::Phase(p) => format!("{}", p.n),
                    Event::PullStart { .. } => "pull".into(),
                    Event::PullJoin { at } => format!("join{at}"),
                    _ => "other".into(),
                })
                .collect()
        };
        let ev = plan(&repo_root(), &test_site(false), &o, "RESUME");
        let seq = at(&ev);
        let start = seq.iter().position(|x| x == "pull").unwrap();
        let join = seq.iter().position(|x| x == "join5").unwrap();
        assert_eq!(seq[start - 1], "2", "{seq:?}");
        assert_eq!(seq[join + 1], "5", "{seq:?}");
        assert!(
            seq[start + 1..join].iter().all(|x| x == "3" || x == "4"),
            "{seq:?}"
        );
        let Event::PullStart { cmd, log, .. } = &ev
            .iter()
            .find(|e| matches!(e, Event::PullStart { .. }))
            .unwrap()
        else {
            unreachable!()
        };
        assert!(
            cmd.ends_with("standup-image-pull.yml -e target=zagros_hosts"),
            "{cmd}"
        );
        assert_eq!(log, "/s/standup-zagros-images.log");
        for (from, to) in [(6, 14), (1, 4)] {
            let seq = at(&plan(
                &repo_root(),
                &test_site(false),
                &Options { from, to, ..o },
                "RESUME",
            ));
            assert!(
                !seq.iter().any(|x| x == "pull" || x == "join5"),
                "--from {from} --to {to}: {seq:?}"
            );
        }
    }

    /// The relay's unattended-renewal proof (`certbot renew --dry-run`, a full
    /// ACME round trip) runs beside phases 8 to 12 on an internet site: phase
    /// 7's relay tier is told to leave it, it starts right after that step
    /// (relay-renewal-proof.yml, the same inventory), and it is joined before
    /// phase 13, so its result still holds the run before acceptance. A run
    /// that does not reach phase 13 keeps the proof inside the relay tier.
    /// The script runs the same rows.
    #[test]
    fn the_relay_renewal_proof_runs_beside_phases_8_to_12_and_joins_before_13() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: true,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(false);
        s.profile = "internet".into();
        let tag = |e: &Event| -> String {
            let d = format!("{e:?}");
            match e {
                Event::Phase(p) if p.label.starts_with("[internet] relay tier") => "relay".into(),
                Event::Phase(p) => format!("{}", p.n),
                _ if d.contains("relay-renewal-proof.yml") => "renewal".into(),
                _ if d.starts_with("RenewalJoin") => "join".into(),
                _ => "other".into(),
            }
        };
        let ev = plan(&repo_root(), &s, &o, "RESUME");
        let seq: Vec<String> = ev.iter().map(tag).collect();
        let relay = seq
            .iter()
            .position(|x| x == "relay")
            .unwrap_or_else(|| panic!("{seq:?}"));
        let start = seq
            .iter()
            .position(|x| x == "renewal")
            .unwrap_or_else(|| panic!("no renewal proof beside the phases: {seq:?}"));
        let join = seq
            .iter()
            .position(|x| x == "join")
            .unwrap_or_else(|| panic!("the renewal proof is never joined: {seq:?}"));
        assert_eq!(start, relay + 1, "{seq:?}");
        assert_eq!(
            seq[join + 1..]
                .iter()
                .find(|x| x.parse::<u32>().is_ok())
                .map(String::as_str),
            Some("13"),
            "joined before phase 13: {seq:?}"
        );
        assert!(
            seq[start + 1..join]
                .iter()
                .all(|x| x.parse::<u32>().is_ok_and(|n| (7..=12).contains(&n)) || x == "other"),
            "{seq:?}"
        );
        let relay_cmd = match &ev[relay] {
            Event::Phase(p) => p.cmd.clone(),
            _ => unreachable!(),
        };
        assert!(
            relay_cmd.contains("goat-relay-colocated.yml")
                && relay_cmd.contains("-e relay_renewal_proof_later=true"),
            "{relay_cmd}"
        );
        let proof = format!("{:?}", ev[start]);
        assert!(proof.contains("-i inventory/hosts-zagros.ini relay-renewal-proof.yml -e goat_relay_le_http01=true"), "the proof covers an HTTP-01 relay too: {proof}");
        assert!(
            proof.contains("/s/standup-zagros-relay-renewal.log"),
            "{proof}"
        );

        // A run that stops before acceptance proves renewal inside the relay tier, as before.
        let short = plan(&repo_root(), &s, &Options { to: 12, ..o }, "RESUME");
        assert!(
            !short.iter().any(|e| {
                let t = tag(e);
                t == "renewal" || t == "join"
            }),
            "--to 12"
        );
        let relay_short = short
            .iter()
            .find_map(|e| match e {
                Event::Phase(p) if p.label.starts_with("[internet] relay tier") => {
                    Some(p.cmd.clone())
                }
                _ => None,
            })
            .unwrap();
        assert!(
            !relay_short.contains("relay_renewal_proof_later"),
            "{relay_short}"
        );
        // A resume past phase 7 that reaches acceptance proves renewal again, from
        // its first step: a run stopped in phases 8 to 12 took its proof with it.
        for from in [8, 9, 12] {
            let seq: Vec<String> = plan(&repo_root(), &s, &Options { from, ..o }, "RESUME")
                .iter()
                .map(tag)
                .collect();
            assert!(
                seq.contains(&"renewal".to_string()) && seq.contains(&"join".to_string()),
                "--from {from}: {seq:?}"
            );
        }
        let at13: Vec<String> = plan(&repo_root(), &s, &Options { from: 13, ..o }, "RESUME")
            .iter()
            .map(tag)
            .collect();
        assert!(
            !at13.iter().any(|x| x == "renewal" || x == "join"),
            "--from 13 runs acceptance alone: {at13:?}"
        );
        // A LAN site has no relay tier and no proof.
        let lan = plan(&repo_root(), &test_site(false), &o, "RESUME");
        assert!(!lan.iter().any(|e| tag(e) == "renewal"));

        // The plays: the relay tier skips the dry-run when told to; the proof play runs it.
        let relay_play =
            std::fs::read_to_string(repo_root().join("ops/ansible/goat-relay-deploy.yml")).unwrap();
        let task = relay_play
            .split("- name: LE — prove unattended renewal actually works (certbot --dry-run)")
            .nth(1)
            .unwrap()
            .split("- name:")
            .next()
            .unwrap();
        assert!(
            task.contains("not (relay_renewal_proof_later | default(false) | bool)"),
            "{task}"
        );
        assert!(
            task.contains("- goat_relay_le_mode | length > 0"),
            "the inline dry run covers HTTP-01 too: {task}"
        );
        let proof_play =
            std::fs::read_to_string(repo_root().join("ops/ansible/relay-renewal-proof.yml"))
                .unwrap();
        assert!(
            proof_play.contains("hosts: relay_servers")
                && proof_play
                    .contains("[certbot, renew, --dry-run, --non-interactive, --cert-name"),
            "{proof_play}"
        ); // oss-allow: shared relay inventory group name, as main relay-server.yml:31

        // The script avenue: the same start after the relay tier and the same join.
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        assert!(
            sh.contains("relay-renewal-proof.yml -e goat_relay_le_http01=true")
                && sh.contains("relay_renewal_proof_later=true")
                && sh.contains("renewal_join 13"),
            "the script runs the same rows"
        );
    }

    /// Phase 7 deploys the relay tier through goat-relay
    /// (goat-relay-colocated.yml), never the NetBird relay play
    /// relay-server.yml, which installs no certbot deploy hook: its relay kept
    /// serving the certificate it started with after certbot renewed the file,
    /// and every relay failed when that certificate expired. The hosts are the
    /// relay inventory's, named goat_relay_hosts by the site's alias, which
    /// the step before writes when the overlay has none, keeps when it has
    /// one, and refuses to write over a goat_relay_hosts group the inventory
    /// declares itself. The script avenue runs the same commands.
    #[test]
    fn phase_7_deploys_the_relay_through_goat_relay() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 7,
            to: 7,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(false);
        s.profile = "internet".into();
        let ev = plan(&repo_root(), &s, &o, "RESUME");
        let rows: Vec<&Phase> = ev
            .iter()
            .filter_map(|e| match e {
                Event::Phase(p) if p.n == 7 => Some(p),
                _ => None,
            })
            .collect();
        let i = rows
            .iter()
            .position(|p| p.label.starts_with("[internet] relay tier"))
            .unwrap_or_else(|| panic!("{rows:?}"));
        let relay = &rows[i].cmd;
        assert!(!relay.contains("relay-server.yml"), "{relay}");
        for want in [
            "-i inventory/hosts-zagros.ini -i inventory/zagros-goat-relay-alias.ini goat-relay-colocated.yml",
            "--skip-tags archive_load -e target=goat_relay_hosts -e deploy_coturn=true",
            // A relay with no DNS-01 declared takes its certificate by HTTP-01,
            // as relay-server.yml issued it, never the self-signed one clients reject.
            "-e goat_relay_le_http01=true",
            "-e 'relay_secret={{ lookup(\"env\", \"ZAGROS_RELAY_SECRET\") }}'",
            "-e 'cloudflare_api_token={{ lookup(\"env\", \"CLOUDFLARE_API_TOKEN_ZAGROS\") }}'",
        ] {
            assert!(relay.contains(want), "{want}: {relay}");
        }
        let alias = rows[i - 1];
        assert!(
            alias.kind == "T"
                && alias
                    .label
                    .contains("inventory/zagros-goat-relay-alias.ini"),
            "{alias:?}"
        );

        assert!(
            alias
                .cmd
                .ends_with("/ops/scripts/standup-relay-alias.sh' zagros"),
            "{}",
            alias.cmd
        );

        // The alias script, run in a scratch tree: written, kept, refused. The
        // relay inventory's group is the one relay-server.yml targets.
        let d = tempfile::tempdir().unwrap();
        let group =
            std::fs::read_to_string(repo_root().join("ops/ansible/relay-renewal-proof.yml"))
                .unwrap()
                .lines()
                .find_map(|l| {
                    l.trim()
                        .strip_prefix("hosts: ")
                        .map(|g| g.split_whitespace().next().unwrap().to_string())
                })
                .unwrap();
        std::fs::create_dir_all(d.path().join("ops/scripts")).unwrap();
        std::fs::create_dir_all(d.path().join("ops/ansible/inventory")).unwrap();
        std::fs::copy(
            repo_root().join("ops/scripts/standup-relay-alias.sh"),
            d.path().join("ops/scripts/standup-relay-alias.sh"),
        )
        .unwrap();
        let run = || {
            crate::runner::Cmd::new("bash")
                .args([
                    d.path()
                        .join("ops/scripts/standup-relay-alias.sh")
                        .to_str()
                        .unwrap(),
                    "zagros",
                ])
                .output()
                .unwrap()
        };
        let inv = d.path().join("ops/ansible/inventory");
        std::fs::write(
            inv.join("hosts-zagros.ini"),
            format!("[{group}]\nrelay-a ansible_host=192.0.2.7\n"),
        )
        .unwrap();
        let out = run();
        assert!(out.status.success(), "{out:?}");
        let written = inv.join("zagros-goat-relay-alias.ini");
        assert_eq!(
            std::fs::read_to_string(&written).unwrap(),
            format!("[goat_relay_hosts:children]\n{group}\n")
        );
        std::fs::write(&written, "[goat_relay_hosts:children]\n# kept\n").unwrap();
        assert!(run().status.success());
        assert!(
            std::fs::read_to_string(&written)
                .unwrap()
                .ends_with("# kept\n"),
            "an overlay's own alias is kept"
        );
        std::fs::remove_file(&written).unwrap();
        std::fs::write(
            inv.join("hosts-zagros.ini"),
            format!("[{group}]\nrelay-a\n[goat_relay_hosts]\ngoat-relay-a\n"),
        )
        .unwrap();
        let out = run();
        assert!(!out.status.success() && !written.exists(), "{out:?}");
        assert!(
            String::from_utf8_lossy(&out.stderr)
                .contains("declares its own [goat_relay_hosts] group"),
            "{out:?}"
        );

        // The script avenue: the same two commands, the legacy play gone.
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        assert!(sh.contains("goat-relay-colocated.yml --skip-tags archive_load -e target=goat_relay_hosts -e deploy_coturn=true -e goat_relay_le_http01=true"), "the script runs goat-relay");
        assert!(
            sh.contains("/ops/scripts/standup-relay-alias.sh' $SITE"),
            "the script writes the alias with the same script"
        );
        assert!(
            !sh.lines()
                .any(|l| !l.trim_start().starts_with('#') && l.contains("relay-server.yml")),
            "the script runs no relay-server.yml"
        );
    }

    fn alive(pid: &str) -> bool {
        crate::runner::Cmd::new("kill")
            .args(["-0", pid])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|st| st.success())
            .unwrap_or(false)
    }

    /// Waits up to `secs` for `pid` to be gone.
    fn gone_within(pid: &str, secs: u64) -> bool {
        let until = std::time::Instant::now() + std::time::Duration::from_secs(secs);
        while std::time::Instant::now() < until {
            if !alive(pid) {
                return true;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        !alive(pid)
    }

    fn pid_in(f: &Path) -> String {
        let until = std::time::Instant::now() + std::time::Duration::from_secs(10);
        loop {
            let v = std::fs::read_to_string(f)
                .unwrap_or_default()
                .trim()
                .to_string();
            if !v.is_empty() || std::time::Instant::now() > until {
                return v;
            }
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
    }

    /// A run that stops before the renewal proof's join (a failed phase in 8
    /// to 12, the person's step) takes the whole proof with it: everything the
    /// proof started is in its own process group, and leaving the run kills
    /// that group. The script, by its own functions.
    #[test]
    fn the_script_kills_the_renewal_proof_when_it_exits_before_the_join() {
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        let start = sh.find("RENEWAL_LOG=").expect("the script's renewal block");
        let end = start + sh[start..].find("run_obs_leg_fg() {").unwrap();
        let t = tempfile::tempdir().unwrap();
        let d = t.path();
        std::fs::create_dir_all(d.join("ops/scripts")).unwrap();
        let runner = d.join("ops/scripts/standup-phase-run");
        std::fs::write(&runner, "#!/usr/bin/env bash\nexec bash -c \"$1\"\n").unwrap();
        crate::runner::Cmd::new("chmod")
            .args(["755", &runner.display().to_string()])
            .status()
            .unwrap();
        let pidf = d.join("grandchild.pid");
        let harness = format!("set -euo pipefail\nREPO='{r}'; STATE_DIR='{r}'; SITE=zagros; FROM=8; TO=14; PLAN=0; PARALLEL=1; PROFILE=internet\n{fns}\nrenewal_start proof \"sleep 300 & echo \\$! > '{p}'; wait\"\nwhile [ ! -s '{p}' ]; do sleep 0.1; done\nexit 4\n",
            r = d.display(), fns = &sh[start..end], p = pidf.display());
        let st = crate::runner::Cmd::new("bash")
            .args(["-c", &harness])
            .stdin(Stdio::null())
            .status()
            .unwrap();
        assert_eq!(st.code(), Some(4), "the run's own exit code is kept");
        let pid = pid_in(&pidf);
        assert!(!pid.is_empty());
        assert!(
            gone_within(&pid, 5),
            "the proof's sleep {pid} outlived the script"
        );
    }

    /// The binary: a background step dropped before its join kills its group;
    /// and its watcher kills the group when goatbuilder itself is gone (a
    /// signal, a closed terminal), which no destructor sees.
    #[test]
    fn the_binary_kills_the_renewal_proof_when_the_run_stops_before_the_join() {
        let t = tempfile::tempdir().unwrap();
        let pidf = t.path().join("a.pid");
        let mut c = crate::runner::Cmd::new("bash");
        c.args([
            "-c",
            &format!("sleep 300 & echo $! > '{}'; wait", pidf.display()),
        ])
        .stdin(Stdio::null());
        let bg = Background::spawn(c, std::process::id()).unwrap();
        let pid = pid_in(&pidf);
        assert!(alive(&pid));
        drop(bg);
        assert!(
            gone_within(&pid, 5),
            "the step's sleep {pid} outlived its guard"
        );

        // The watcher: the "run" here is a short sleep; once it is gone, so is the group.
        let mut run = crate::runner::Cmd::new("sleep").arg("1").spawn().unwrap();
        let pidf = t.path().join("b.pid");
        let mut c = crate::runner::Cmd::new("bash");
        c.args([
            "-c",
            &format!("sleep 300 & echo $! > '{}'; wait", pidf.display()),
        ])
        .stdin(Stdio::null());
        let mut bg = Background::spawn(c, run.id()).unwrap();
        let pid = pid_in(&pidf);
        assert!(alive(&pid));
        run.wait().unwrap();
        assert!(
            gone_within(&pid, 8),
            "the step's sleep {pid} outlived the run"
        );
        let _ = bg.take().map(|mut ch| ch.wait());
    }

    /// Phase 12's ACL is one ansible-playbook run: the groups play, then the
    /// cutover in enforce mode (which creates the declared policies before it
    /// applies the Default-policy action). A joiner applies none.
    #[test]
    fn the_declared_acl_is_one_play_run_groups_then_enforce() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        let acl: Vec<&(u32, String, String)> = lines
            .iter()
            .filter(|l| l.2.contains("netbird-acl-"))
            .collect();
        assert_eq!(acl.len(), 1, "{acl:?}");
        let cmd = &acl[0].2;
        assert_eq!(acl[0].0, 12);
        assert_eq!(cmd.matches("ansible-playbook").count(), 1, "{cmd}");
        let (b, c) = (
            cmd.find("netbird-acl-bootstrap.yml").unwrap(),
            cmd.find("netbird-acl-cutover.yml").unwrap(),
        );
        assert!(b < c, "groups before the cutover: {cmd}");
        assert!(
            cmd.contains("-e mode=enforce -e confirm_cutover=YES"),
            "{cmd}"
        );
        let gate = lines
            .iter()
            .position(|l| {
                l.1.starts_with("the live NetBird account holds only the declared ACL")
            })
            .unwrap();
        assert!(
            lines.iter().position(|l| l.2 == *cmd).unwrap() < gate,
            "the posture gate still follows"
        );
        assert!(
            !phase_lines(&test_site(true), &o)
                .iter()
                .any(|l| l.2.contains("netbird-acl-")),
            "a joiner applies no ACL"
        );
    }

    /// The two parts phases 5 and 6 select: every play but the untagged pre-flight
    /// gate is `stack` or `after-ory`, the stack plays come first, and the account
    /// seed (the one play that needs Ory) opens the after-ory part.
    #[test]
    fn site_bootstrap_plays_are_tagged_stack_then_after_ory() {
        let text =
            std::fs::read_to_string(repo_root().join("ops/ansible/site-bootstrap.yml")).unwrap();
        let plays: Vec<serde_yaml::Value> = serde_yaml::from_str(&text).unwrap();
        let tags: Vec<(String, Vec<String>)> = plays
            .iter()
            .map(|p| {
                (
                    p.get("name")
                        .and_then(|n| n.as_str())
                        .unwrap_or_default()
                        .to_string(),
                    p.get("tags")
                        .and_then(|t| t.as_sequence())
                        .map(|s| {
                            s.iter()
                                .filter_map(|x| x.as_str().map(String::from))
                                .collect()
                        })
                        .unwrap_or_default(),
                )
            })
            .collect();
        assert!(
            tags[0].1.is_empty(),
            "the pre-flight gate runs in both phases"
        );
        // The first tag is the phase (stack or after-ory); a play may carry
        // more tags after it, so it can be run alone (hub-directives).
        let part: Vec<&str> = tags[1..]
            .iter()
            .map(|(n, t)| {
                assert!(!t.is_empty(), "{n}: no phase tag");
                t[0].as_str()
            })
            .collect();
        let first_after = part.iter().position(|t| *t == "after-ory").unwrap();
        assert!(
            part[..first_after].iter().all(|t| *t == "stack")
                && part[first_after..].iter().all(|t| *t == "after-ory"),
            "{part:?}"
        );
        assert!(
            tags[1 + first_after].0.contains("seed account"),
            "{}",
            tags[1 + first_after].0
        );
        assert!(
            text.contains("netbird_schema_wait_seconds"),
            "the schema wait is bounded by a named variable"
        );
    }

    /// A joiner's pass 3 skips the `stack` plays on the strength of this: no
    /// `stack` play reads a variable that differs between pass 1 and pass 3, so
    /// running them again in pass 3 would only repeat pass 1. A `stack` play that
    /// starts reading one must make pass 3 run it again.
    #[test]
    fn no_stack_play_reads_what_a_joiners_pass_3_changes() {
        let text =
            std::fs::read_to_string(repo_root().join("ops/ansible/site-bootstrap.yml")).unwrap();
        let plays: Vec<serde_yaml::Value> = serde_yaml::from_str(&text).unwrap();
        let stack: Vec<&serde_yaml::Value> = plays
            .iter()
            .filter(|p| {
                p.get("tags")
                    .and_then(|t| t.as_sequence())
                    .is_some_and(|t| t.iter().any(|x| x.as_str() == Some("stack")))
            })
            .collect();
        assert!(stack.len() > 5, "{}", stack.len());
        // What the stack plays bring in: their imported play, the task files
        // and the roles they or it import, read as text.
        let mut bodies: Vec<(String, String)> = stack
            .iter()
            .map(|p| {
                (
                    p.get("name")
                        .and_then(|n| n.as_str())
                        .unwrap_or_default()
                        .to_string(),
                    serde_yaml::to_string(p).unwrap(),
                )
            })
            .collect();
        bodies.push((
            "mgmt-host.yml".into(),
            std::fs::read_to_string(repo_root().join("ops/ansible/mgmt-host.yml")).unwrap(),
        ));
        let (mut files, mut roles) = (Vec::new(), Vec::new());
        for (_, b) in &bodies {
            let lines: Vec<&str> = b.lines().map(str::trim).collect();
            for (i, l) in lines.iter().enumerate() {
                if let Some(f) = l
                    .split_whitespace()
                    .find(|w| w.starts_with("tasks/") && w.ends_with(".yml"))
                {
                    files.push(f.to_string());
                }
                let role = l
                    .strip_prefix("- role: ")
                    .or_else(|| l.strip_prefix("role: "))
                    .or_else(|| {
                        l.strip_prefix("name: ")
                            .filter(|_| i > 0 && lines[i - 1].ends_with("_role:"))
                    });
                if let Some(r) = role {
                    roles.push(r.trim_matches('"').to_string());
                }
            }
        }
        assert!(
            roles.iter().any(|r| r == "traefik")
                && files
                    .iter()
                    .any(|f| f == "tasks/pgbackrest-config-preflight.yml"),
            "{roles:?} {files:?}"
        );
        for f in &files {
            bodies.push((
                f.clone(),
                std::fs::read_to_string(repo_root().join("ops/ansible").join(f)).unwrap(),
            ));
        }
        let mut dirs: Vec<std::path::PathBuf> = roles
            .iter()
            .map(|r| repo_root().join("ops/ansible/roles").join(r))
            .collect();
        while let Some(d) = dirs.pop() {
            for e in std::fs::read_dir(&d).unwrap().flatten() {
                let path = e.path();
                if path.is_dir() {
                    dirs.push(path);
                } else if path.extension().is_some_and(|x| x == "yml" || x == "j2") {
                    bodies.push((
                        path.display().to_string(),
                        std::fs::read_to_string(&path).unwrap(),
                    ));
                }
            }
        }
        for var in [
            "participates_in_spock",
            "has_durable_independent_state",
            "ory_spock_wire_subscriptions",
        ] {
            for (n, b) in &bodies {
                assert!(
                    !b.contains(var),
                    "{n} reads {var}: a joiner's pass 3 must run the stack plays again"
                );
            }
        }
    }

    /// A burn-down on the fixture: reverse phase order, every converged record
    /// gains a teardown row, nothing earlier is removed, and a second run
    /// changes nothing (C5).
    #[test]
    fn mock_teardown_appends_in_reverse_and_keeps_history() {
        let mut f = fixture("teardown");
        let up = mock(&mut f, "dev", "alpha", "A Person", MockRun::ALL).unwrap();
        assert_eq!(up.exit, EXIT_OK);
        let before =
            std::fs::read_to_string(f.root.join("records/dev/alpha-core-1.jsonl")).unwrap();
        let down = teardown_mock(&mut f, "dev", "alpha", MockRun::ALL).unwrap();
        assert_eq!(
            down.exit,
            EXIT_OK,
            "{:?}",
            down.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.detail)
                .collect::<Vec<_>>()
        );
        let phases: Vec<&str> = down
            .checks
            .iter()
            .filter(|c| c.name == "phase")
            .map(|c| c.detail.as_str())
            .collect();
        assert!(phases.first().unwrap().contains("phase 14"), "{phases:?}");
        assert!(phases.last().unwrap().contains("phase 5"), "{phases:?}");
        let after = std::fs::read_to_string(f.root.join("records/dev/alpha-core-1.jsonl")).unwrap();
        assert!(after.starts_with(&before), "history must be kept");
        assert!(after
            .lines()
            .last()
            .unwrap()
            .contains("\"action\":\"teardown\""));
        let again = teardown_mock(&mut f, "dev", "alpha", MockRun::ALL).unwrap();
        assert!(
            again
                .checks
                .iter()
                .any(|c| c.detail.contains("0 records appended")),
            "a second teardown changes nothing"
        );
    }

    #[test]
    fn timing_summary_names_the_slowest_phases_first() {
        let t = vec![
            (2, "baseline".to_string(), 600),
            (6, "ory".to_string(), 120),
            (12, "portal".to_string(), 900),
        ];
        let s = timing_summary(&t, 1620);
        assert!(
            s.starts_with(
                "total 1620s (27 min) over 3 phases; slowest: 12 portal 900s; 2 baseline 600s"
            ),
            "{s}"
        );
    }

    fn repo() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    fn copy_dir(from: &Path, to: &Path) {
        std::fs::create_dir_all(to).unwrap();
        for e in std::fs::read_dir(from).unwrap() {
            let e = e.unwrap();
            let dst = to.join(e.file_name());
            if e.file_type().unwrap().is_dir() {
                copy_dir(&e.path(), &dst);
            } else {
                std::fs::copy(e.path(), dst).unwrap();
            }
        }
    }

    fn fixture(tag: &str) -> crate::testdir::Held<Fixture> {
        let src = repo().join("ops/goatbuilder/fixtures/standup");
        let dst = crate::testdir::path(&format!("goatbuilder-standup-{tag}-"));
        copy_dir(&src, &dst);
        let f = Fixture::open(&dst).unwrap();
        crate::testdir::Held::with(dst, f)
    }

    /// The rehearsal: every class in phase order, every record verified, exit 0,
    /// and the declared → verified time reported.
    #[test]
    fn mock_standup_converges_every_class_in_phase_order() {
        let mut f = fixture("order");
        let r = mock(&mut f, "dev", "alpha", "A Person", MockRun::ALL).unwrap();
        assert_eq!(
            r.exit,
            EXIT_OK,
            "{:?}",
            r.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.detail)
                .collect::<Vec<_>>()
        );
        let phases: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "phase")
            .map(|c| c.detail.as_str())
            .collect();
        assert_eq!(phases.len(), 5);
        assert!(phases[0].starts_with("=== Phase 5 [core]"), "{}", phases[0]);
        assert!(
            phases[4].starts_with("=== Phase 14 [breakglass]"),
            "{}",
            phases[4]
        );
        // Publications carry the phase order as their serials.
        let pubs = std::fs::read_to_string(f.root.join("declared/publications.jsonl")).unwrap();
        let comps: Vec<String> = pubs
            .lines()
            .map(|l| {
                serde_json::from_str::<serde_json::Value>(l).unwrap()["component"]
                    .as_str()
                    .unwrap()
                    .to_string()
            })
            .collect();
        assert_eq!(
            comps,
            [
                "netbird-mgmt",
                "zenoh-router",
                "obs-stack",
                "portal",
                "breakglass-node"
            ]
        );
        // The after:2 core machine converged inside the run, on its second observation.
        let core2 = r
            .checks
            .iter()
            .find(|c| c.name == "dev/alpha/core/alpha-core-2/netbird-mgmt")
            .unwrap();
        assert!(
            core2.ok && core2.detail.contains("after 2 observations"),
            "{}",
            core2.detail
        );
        // Records exist only for the class each component belongs to.
        assert!(
            !f.root.join("records/dev/alpha-obs-1.jsonl").exists()
                || !std::fs::read_to_string(f.root.join("records/dev/alpha-obs-1.jsonl"))
                    .unwrap()
                    .contains("netbird-mgmt")
        );
        assert!(r
            .checks
            .last()
            .unwrap()
            .detail
            .starts_with("declared → verified: 5 components on 4 machines in "));
        // status afterwards: every machine converged for every component its class carries, exit 0.
        let s = crate::verbs::status(&f, "dev", None).unwrap();
        assert_eq!(
            s.exit,
            EXIT_OK,
            "{:?}",
            s.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.name)
                .collect::<Vec<_>>()
        );
        assert_eq!(
            s.checks.len(),
            2 + 2 + 1 + 2 + 1,
            "one row per machine per component of its class"
        );
    }

    /// C5: a second rehearsal over a converged site writes no new record.
    #[test]
    fn mock_standup_is_idempotent() {
        let mut f = fixture("idem");
        mock(&mut f, "dev", "alpha", "A Person", MockRun::ALL).unwrap();
        let before =
            std::fs::read_to_string(f.root.join("records/dev/alpha-core-1.jsonl")).unwrap();
        let r = mock(&mut f, "dev", "alpha", "A Person", MockRun::ALL).unwrap();
        assert_eq!(r.exit, EXIT_OK);
        assert_eq!(
            before,
            std::fs::read_to_string(f.root.join("records/dev/alpha-core-1.jsonl")).unwrap()
        );
    }

    /// C4: a standup declares every component; without an actor it is
    /// refused before anything is published.
    #[test]
    fn mock_standup_without_an_actor_is_refused() {
        let mut f = fixture("c4");
        let e = mock(&mut f, "dev", "alpha", "", MockRun::ALL).unwrap_err();
        assert!(e.to_string().contains("--ack"), "{e}");
        assert!(!f.root.join("declared/publications.jsonl").exists());
    }

    #[test]
    fn mock_standup_refuses_a_site_the_fixture_does_not_rehearse() {
        let mut f = fixture("site");
        assert!(mock(&mut f, "dev", "bravo", "A Person", MockRun::ALL).is_err());
        assert!(mock(&mut f, "preprod", "alpha", "A Person", MockRun::ALL).is_err());
    }

    /// The real plan for a declared site: the phase-1 gates first, the acceptance
    /// gate at 14, the cross-goatnet join last; nothing executed.
    #[test]
    fn dry_run_plans_the_scripts_phases_in_order() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let o = Options {
            ack: "",
            env: "zagros_prod",
            site: "zagros-prod",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let r = standup(&repo(), &o).unwrap();
        assert_eq!(r.exit, EXIT_OK);
        let phases: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "phase")
            .map(|c| c.detail.as_str())
            .collect();
        assert!(
            phases[0].starts_with("=== Phase 1 [GATE] config preflight"),
            "{}",
            phases[0]
        );
        assert!(phases
            .iter()
            .any(|p| p.starts_with("=== Phase 13 [GATE] acceptance suite")));
        assert!(phases
            .last()
            .unwrap()
            .starts_with("=== Phase 14 [A] join the cross-goatnet surfaces"));
        assert!(
            phases.iter().any(|p| p.contains("[internet] mesh-enroll")),
            "zagros-prod is an internet site"
        );
        let ns: Vec<u32> = phases
            .iter()
            .filter_map(|p| p.split_whitespace().nth(2))
            .filter_map(|n| n.parse().ok())
            .collect();
        assert!(
            ns.windows(2).all(|w| w[0] <= w[1]),
            "phases are in order: {ns:?}"
        );
        // Contiguous 1..=14: every number appears, none is skipped, none is lettered.
        let mut seen: Vec<u32> = ns.clone();
        seen.dedup();
        assert_eq!(
            seen,
            (1..=LAST_PHASE).collect::<Vec<_>>(),
            "an internet site walks every phase 1..14: {seen:?}"
        );
    }

    /// An obs leg whose play is absent is named before anything runs.
    #[test]
    fn a_missing_obs_play_is_named() {
        let dir = crate::testdir::path("goatbuilder-obs-play-");
        std::fs::create_dir_all(dir.join("ops/ansible")).unwrap();
        let why = obs_play_missing(&dir).expect("an absent play is reported");
        assert!(why.contains("utility-host-bootstrap.yml"), "{why}");
        std::fs::write(dir.join("ops/ansible/utility-host-bootstrap.yml"), "---\n").unwrap();
        assert_eq!(obs_play_missing(&dir), None);
        std::fs::remove_dir_all(&dir).ok();
    }

    /// The synth guard reads YAML, so it has to agree with what YAML means:
    /// every truthy spelling enables the step, and a comment does not.
    #[test]
    fn the_synth_guard_agrees_with_yaml() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        let line = lines
            .iter()
            .find(|l| l.2.contains("synth-vendors-slot-pool-deploy.yml"))
            .expect("the synth step is planned");
        assert!(
            line.2.contains("'^[[:space:]]*synth_vendors_enabled:"),
            "anchored past comments: {}",
            line.2
        );
        assert!(
            line.2.contains("(true|True|TRUE|yes|Yes|YES|on|On|ON|1)"),
            "{}",
            line.2
        );
        assert!(
            line.2.contains("cannot read group_vars/"),
            "an unreadable file fails: {}",
            line.2
        );
    }

    /// A play that fails must fail its step, so these two steps may not end in
    /// the `|| echo` that used to report a failed play as "not configured".
    #[test]
    fn optional_plays_do_not_mask_their_own_failure() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        for play in [
            "pubsub-state-mirror-deploy.yml",
            "zenoh-synth-vendors-slot-pool-deploy.yml",
        ] {
            let line = lines
                .iter()
                .find(|l| l.2.contains(play))
                .unwrap_or_else(|| panic!("{play} is in the plan"));
            assert!(
                line.2.contains("; then ") && line.2.ends_with("; fi"),
                "{}",
                line.2
            );
            assert!(!line.2.contains("|| echo"), "{}", line.2);
        }
    }

    /// The slot-pool synth play onboards each peer into a portal's slot pool and
    /// refuses any other portal model, so the step runs it only where the site's
    /// group_vars set `portal_identity_model: per-uuid-slot-pool`; on a
    /// per-vendor goatnet with synth on it says so in one line and skips, and the
    /// step succeeds. The planned command runs for real here, the play replaced
    /// by a stand-in that records its run.
    #[test]
    fn the_synth_step_runs_the_slot_pool_play_only_on_a_slot_pool_portal() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let lines = phase_lines(&test_site(false), &o);
        let cmd = lines
            .iter()
            .find(|l| l.2.contains("synth-vendors-slot-pool-deploy.yml"))
            .expect("the synth step is planned")
            .2
            .clone();
        let body = cmd
            .split_once(" && ")
            .expect("the step starts with its cd")
            .1
            .to_string();
        for (model, runs) in [
            ("per-uuid-slot-pool", true),
            ("per-vendor", false),
            ("", false),
        ] {
            let dir = tempfile::tempdir().unwrap();
            let gv = dir.path().join("group_vars/zagros_hosts");
            std::fs::create_dir_all(&gv).unwrap();
            std::fs::write(
                gv.join("synth-vendors.yml"),
                "synth_vendors_enabled: true\n",
            )
            .unwrap();
            let vars = if model.is_empty() {
                "site_id: zagros\n".to_string()
            } else {
                format!("site_id: zagros\nportal_identity_model: {model}\n")
            };
            std::fs::write(gv.join("vars.yml"), vars).unwrap();
            let ran = dir.path().join("ran");
            let script = body.replacen(
                "PRE INV",
                &format!("echo played >> '{}'; true", ran.display()),
                1,
            );
            let out = std::process::Command::new("bash")
                .args(["-euo", "pipefail", "-c", &script])
                .current_dir(dir.path())
                .output()
                .unwrap();
            let stdout = String::from_utf8_lossy(&out.stdout).to_string();
            assert!(
                out.status.success(),
                "{model:?}: the step succeeds: {stdout}{}",
                String::from_utf8_lossy(&out.stderr)
            );
            assert_eq!(
                ran.exists(),
                runs,
                "{model:?}: the slot-pool play runs only on a slot-pool portal: {stdout}"
            );
            assert_eq!(
                stdout.contains("or its portal_identity_model is not per-uuid-slot-pool"),
                !runs,
                "{model:?}: {stdout}"
            );
        }
    }

    #[test]
    fn undeclared_environment_is_refused() {
        let o = Options {
            ack: "",
            env: "nowhere",
            site: "zagros-prod",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        assert!(standup(&repo(), &o).is_err());
    }

    fn goatnet_from_scratch(step: &str, tag: &str) -> crate::testdir::Held<Fixture> {
        let src = repo()
            .join("ops/goatbuilder/fixtures/goatnet-from-scratch")
            .join(step);
        let dst = crate::testdir::path(&format!("goatbuilder-hello-galaxy-{tag}-"));
        copy_dir(&src, &dst);
        let f = Fixture::open(&dst).unwrap();
        crate::testdir::Held::with(dst, f)
    }

    /// A site as read_site would build it for a LAN run, lite or not, with no
    /// group_vars on disk — the plan is pure in the Site.
    fn lan_site(lite: bool, nb_token_available: bool) -> Site {
        Site {
            targets: no_files().0,
            obs_legs: no_files().1,
            repo: "/r".into(),
            site: "pasture".into(),
            group: "pasture_hosts".into(),
            upper: "PASTURE".into(),
            obs_group: "pasture_obs_hosts".into(),
            state_dir: "/h/.goat/state".into(),
            ansible_pre: "PRE".into(),
            inv: INV,
            profile: "lan".into(),
            joiner: false,
            join_founder_site: String::new(),
            join_founder_group: String::new(),
            acl_site: "pasture".into(),
            mgmt_fqdn: "mgmt.pasture.lan".into(),
            intra_pair: false,
            fenced: false,
            obs: false,
            obs_why: String::new(),
            group_vars_exists: false,
            lite,
            nb_token_available,
            phase11_mint: false,
            mesh_dns: None,
            mesh_dns_hub: None,
            site_dns_zone: String::new(),
            spock_peers: Vec::new(),
            acme_dns_provider: String::new(),
            owner_email: if lite {
                "a.learner@example.org".to_string()
            } else {
                "$OWNER_EMAIL".to_string()
            },
        }
    }

    /// The site shapes the plan branches on: a LAN and an internet founder, each
    /// with an obs host; a LAN and an internet joiner; a goatlite; and an
    /// obs-only run.
    /// ADR 1274: phase 11 is the run's own step only on a site that declares
    /// goatnet_founder: true, under a posture that keeps a store copy; there it
    /// mints, checks the token, and installs the admin reconcile, with no
    /// MANUAL step. Everywhere else the person's step stays.
    #[test]
    fn phase_11_mints_only_on_a_declared_founder_with_a_store_copy() {
        let t = tempfile::tempdir().unwrap();
        let gv = t.path().join("vars.yml");
        for (text, store, want) in [
            ("goatnet_founder: true\n", "env-file", true),
            ("goatnet_founder: true\n", "sops", true),
            ("goatnet_founder: true\n", "git-crypt", true),
            ("goatnet_founder: true\n", "1password", true),
            ("goatnet_founder: true\n", "openbao", false),
            ("goatnet_founder: true\n", "vaultwarden", false),
            ("goatnet_founder: true\n", "custom", false),
            ("goatnet_founder: true\n", "env", false),
            ("site_id: zagros\n", "env-file", false),
            ("goatnet_founder: false\n", "env-file", false),
        ] {
            std::fs::write(&gv, text).unwrap();
            assert_eq!(
                phase11_mints(declares_founder(&gv, false), store),
                want,
                "{text:?} under {store}"
            );
            // A goatlite whose group_vars exist reads them like any site.
            assert_eq!(
                phase11_mints(declares_founder(&gv, true), store),
                want,
                "lite: {text:?} under {store}"
            );
        }
        // A goatlite before phase 1 renders its group_vars: the render declares it
        // the founder, so the plan made before phase 1 mints under a store copy.
        let unrendered = t.path().join("absent/vars.yml");
        assert!(
            declares_founder(&unrendered, true),
            "a goatlite's render writes goatnet_founder: true"
        );
        assert!(
            !declares_founder(&unrendered, false),
            "a site that is not lite has no founder declaration until one is written"
        );
        assert!(phase11_mints(
            declares_founder(&unrendered, true),
            "env-file"
        ));
        assert!(!phase11_mints(
            declares_founder(&unrendered, true),
            "openbao"
        ));
        let o = Options {
            ack: "",
            env: "dev",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for profile in ["lan", "internet"] {
            let mut s = test_site(false);
            s.profile = profile.into();
            s.phase11_mint = true;
            let ph: Vec<Phase> = plan(&repo_root(), &s, &o, "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p),
                    _ => None,
                })
                .collect();
            let p11: Vec<&Phase> = ph.iter().filter(|p| p.n == 11).collect();
            assert_eq!(
                p11.iter().map(|p| p.kind).collect::<Vec<_>>(),
                ["T", "GATE"],
                "{profile}"
            );
            assert!(p11[0].cmd.contains(&format!("ops/scripts/standup-bootstrap-token.py' zagros --group zagros_hosts --profile {profile} --resume 'RESUME --from 12' --owner ")), "{}", p11[0].cmd);
            assert!(p11[1].cmd.contains("netbird-service-identities.py' zagros --group zagros_hosts --live --only netbird-infra"), "{}", p11[1].cmd);
            assert!(
                ph.iter().any(|p| p.n == 12
                    && p.kind == "A"
                    && p.cmd
                        .contains("netbird-admin-reconcile.yml -e target=zagros_hosts")),
                "{profile}"
            );
            s.phase11_mint = false;
            let ph: Vec<Phase> = plan(&repo_root(), &s, &o, "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p),
                    _ => None,
                })
                .collect();
            assert!(
                ph.iter().any(|p| p.n == 11 && p.kind == "MANUAL"),
                "{profile}: the person's step stays"
            );
            assert!(
                !ph.iter()
                    .any(|p| p.cmd.contains("standup-bootstrap-token.py")
                        || p.cmd.contains("netbird-admin-reconcile.yml")),
                "{profile}"
            );
        }
    }

    fn catalog_shapes() -> Vec<(&'static str, Site, bool)> {
        let obs = |mut s: Site| {
            s.obs = true;
            s.obs_group = "zagros_obs_hosts".into();
            s
        };
        // A joining internet site always has mesh DNS values: read_site
        // derives them, or refuses the site (GB-280).
        // A declared founder under a posture that keeps a store copy
        // (ADR 1274): phase 11 is the run's own step.
        let minted = |mut s: Site| {
            s.phase11_mint = true;
            s
        };
        let internet = |mut s: Site| {
            s.profile = "internet".into();
            if s.joiner {
                s.mesh_dns = Some(test_mesh_dns());
            }
            s
        };
        vec![
            ("lan founder", obs(test_site(false)), false),
            ("internet founder", obs(internet(test_site(false))), false),
            ("lan joiner", test_site(true), false),
            ("internet joiner", internet(test_site(true)), false),
            ("goatlite", lan_site(true, false), false),
            ("obs only", obs(test_site(false)), true),
            (
                "lan founder, phase 11 minted",
                minted(test_site(false)),
                false,
            ),
            (
                "internet founder, phase 11 minted",
                minted(internet(test_site(false))),
                false,
            ),
            (
                "goatlite, phase 11 minted",
                minted(lan_site(true, false)),
                false,
            ),
        ]
    }

    /// The tokens a run's own mint step made reach every phase after it through
    /// the phase child's environment, and nothing else: the emitter's records are
    /// parsed strictly, and a phase before the mint has none.
    #[test]
    fn the_tokens_the_mint_made_reach_the_phases_after_it() {
        assert!(is_identity_mint("python3 '/r/ops/scripts/netbird-service-identities.py' zagros --group zagros_hosts --mint"));
        assert!(!is_identity_mint("python3 '/r/ops/scripts/netbird-service-identities.py' zagros --group zagros_hosts --live"));
        let got = parse_emitted(b"ZAGROS_PORTAL_NB_SVC_TOKEN=nbp_a=b\0bad name=x\0EMPTY=\0ZAGROS_WARRANT_NB_API_TOKEN=nbp_c\0");
        assert_eq!(
            got,
            vec![
                (
                    "ZAGROS_PORTAL_NB_SVC_TOKEN".to_string(),
                    "nbp_a=b".to_string()
                ),
                (
                    "ZAGROS_WARRANT_NB_API_TOKEN".to_string(),
                    "nbp_c".to_string()
                )
            ]
        );
        let out = crate::testdir::path("goatbuilder-minted-");
        let repo = repo_root();
        let site = test_site(false);
        let seen = |rs: &RunState| {
            let file = out.join("seen");
            let probe = format!(
                "printf '%s' \"${{ZAGROS_PORTAL_NB_SVC_TOKEN:-}}\" > '{}'",
                file.display()
            );
            let mut run = site_phase_command(&repo, &site, &probe, rs);
            run.current_dir(&repo).env("GOAT_SECRET_STORE", "env");
            assert!(run.status().unwrap().success(), "the runner ran the probe");
            std::fs::read_to_string(&file).unwrap()
        };
        assert_eq!(seen(&RunState::default()), "");
        assert_eq!(
            seen(&RunState {
                minted: got,
                ..RunState::default()
            }),
            "nbp_a=b"
        );
    }

    /// Standup passes secrets through the environment, not the command line:
    /// for every site shape the plan branches on (a goatlite included), no
    /// planned line expands a secret-class variable's value into a command's
    /// arguments (crate::argv_secrets), and the plays read the Postgres password
    /// themselves.
    #[test]
    fn no_site_shape_puts_a_secret_value_on_a_command_line() {
        let spec = crate::argv_secrets::spec_suffixes(
            &std::fs::read_to_string(repo_root().join("ops/scripts/newsite-secrets.sh")).unwrap(),
        );
        for (shape, s, obs_only) in catalog_shapes() {
            let o = Options {
                ack: "",
                env: "dev",
                site: "zagros",
                profile: None,
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            let ev = plan(&repo_root(), &s, &o, "RESUME");
            let mut lines: Vec<&str> = Vec::new();
            for e in &ev {
                match e {
                    Event::Phase(p) => lines.push(&p.cmd),
                    Event::LegStart { cmd, .. } | Event::PullStart { cmd, .. } => lines.push(cmd),
                    _ => {}
                }
            }
            for l in &lines {
                let on = crate::argv_secrets::secret_values_on_argv(l, &spec);
                assert!(on.is_empty(), "{shape}: {on:?} on the command line of: {l}");
            }
            if !obs_only {
                let pg = format!("lookup(\"env\", \"{}_PG_PASS\")", s.upper);
                assert!(
                    lines.iter().any(|l| l.contains(&pg)),
                    "{shape}: a play reads {pg}"
                );
            }
        }
    }

    /// A planned step's catalog key, as its dry-run banner names it: a phase by
    /// its number, every other step by the words of its banner
    /// (tests/legibility.rs, `step_id`, reads the printed banners the same way).
    fn catalog_key(e: &Event) -> Option<String> {
        Some(match e {
            Event::Phase(p) => p.n.to_string(),
            Event::Skip { n, .. } => n.to_string(),
            Event::LegStart { leg, .. } => format!("observability-leg-{leg}"),
            Event::LegJoin { leg, at } => format!("join-observability-leg-{leg}-before-phase-{at}"),
            Event::PullStart { .. } => "image-pull".to_string(),
            Event::PullJoin { at } => format!("join-the-image-pull-before-phase-{at}"),
            Event::RenewalStart { .. } => "relay-renewal-proof".to_string(),
            Event::RenewalJoin { at } => format!("join-the-relay-renewal-proof-before-phase-{at}"),
        })
    }

    /// The scripts and plays an entry's `runs` names: each comma-separated part's
    /// first word, by its file name.
    fn runs_names(runs: &str) -> Vec<String> {
        runs.split(", ")
            .filter_map(|part| part.split_whitespace().next())
            .filter(|w| {
                w.contains('/') || w.ends_with(".yml") || w.ends_with(".py") || w.ends_with(".sh")
            })
            .map(|w| w.rsplit('/').next().unwrap_or(w).to_string())
            .collect()
    }

    /// The scripts and plays a planned command runs: every `*.yml`, `*.py` and
    /// `*.sh` word it names, by file name, except the group_vars files a step
    /// only reads (`group_vars/<g>/pubsub-state.yml`).
    fn command_runs(cmd: &str) -> std::collections::BTreeSet<String> {
        let re = regex::Regex::new(r"[A-Za-z0-9_./-]+\.(?:yml|py|sh)\b").unwrap();
        re.find_iter(cmd)
            .map(|m| m.as_str())
            .filter(|w| !w.contains("group_vars/"))
            .map(|w| w.rsplit('/').next().unwrap_or(w).to_string())
            .collect()
    }

    /// The phase catalog (ops/phases/catalog.yaml) describes standup as its plan
    /// is: every step any site shape plans has an entry, and every entry is a step
    /// some shape plans; a phase's `kind` is the kinds of its steps; and its
    /// `runs` names exactly the scripts and plays its steps run (each one in a
    /// planned command, or, for a step only a declared node plans, named by this
    /// file).
    #[test]
    /// The phase catalog describes teardown's steps (gate row F4): teardown
    /// walks the standup's applied phases in reverse, a phase for each [A]
    /// step and an observability leg as the phase it starts with (host 2,
    /// stack 9), as `teardown` selects them. For every site shape, the
    /// catalog's teardown entries are exactly those phase numbers, and each
    /// entry's `runs` names only plays teardown starts.
    fn the_phase_catalog_describes_teardowns_steps() {
        let mut walked: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
        for (_, s, obs_only) in catalog_shapes() {
            let o = Options {
                ack: "",
                env: "dev",
                site: "zagros",
                profile: None,
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            for e in plan(&repo_root(), &s, &o, "RESUME") {
                match e {
                    Event::Phase(p) if p.kind == "A" => {
                        walked.insert(p.n.to_string());
                    }
                    Event::LegStart { leg, .. } => {
                        walked.insert(if leg == "stack" { "9" } else { "2" }.to_string());
                    }
                    _ => {}
                }
            }
        }
        let entries = goat_errors::phases::phases().of("teardown");
        let keys: std::collections::BTreeSet<String> =
            entries.iter().map(|e| e.phase.to_string()).collect();
        assert_eq!(
            keys, walked,
            "the catalog's teardown entries are the phases teardown walks"
        );
        let decls =
            std::fs::read_to_string(repo_root().join("ops/goatbuilder/teardown.yaml")).unwrap();
        let code = [include_str!("standup.rs"), decls.as_str()].concat();
        for e in &entries {
            for w in e.runs.split([',', ';', ' ']).filter(|w| w.contains('/')) {
                let name = w.trim_matches(|c: char| {
                    !c.is_ascii_alphanumeric() && c != '.' && c != '-' && c != '_' && c != '/'
                });
                let name = name.rsplit('/').next().unwrap_or(name);
                assert!(
                    code.contains(name),
                    "teardown phase {}: `runs` names {w}, which teardown does not start",
                    e.phase
                );
            }
        }
    }

    #[test]
    fn the_phase_catalog_describes_standups_plan() {
        let cat = goat_errors::phases::phases();
        let entries = cat.of("standup");
        let mut planned: BTreeMap<String, (std::collections::BTreeSet<String>, Vec<String>)> =
            BTreeMap::new();
        for (_, s, obs_only) in catalog_shapes() {
            let o = Options {
                ack: "",
                env: "dev",
                site: "zagros",
                profile: None,
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            for e in plan(&repo_root(), &s, &o, "RESUME") {
                let key = catalog_key(&e).unwrap();
                let slot = planned.entry(key).or_default();
                match &e {
                    Event::Phase(p) => {
                        slot.0.insert(p.kind.to_string());
                        if p.kind != "MANUAL" {
                            slot.1.push(p.cmd.clone());
                        }
                    }
                    Event::Skip { kind, .. } => {
                        slot.0.insert(kind.to_string());
                    }
                    Event::LegStart { cmd, .. }
                    | Event::PullStart { cmd, .. }
                    | Event::RenewalStart { cmd, .. } => slot.1.push(cmd.clone()),
                    Event::LegJoin { .. } | Event::PullJoin { .. } | Event::RenewalJoin { .. } => {}
                }
            }
        }
        let keys: std::collections::BTreeSet<String> =
            entries.iter().map(|e| e.phase.to_string()).collect();
        let want: std::collections::BTreeSet<String> = planned.keys().cloned().collect();
        assert_eq!(
            keys, want,
            "the catalog's standup entries are the steps the plan can hold"
        );
        // A play is named here, or by a type phase 14 builds.
        let types = no_files().0;
        let typed: String = types
            .phase_14()
            .flat_map(|(t, _)| &t.phases)
            .flat_map(|e| &e.plays)
            .map(|p| format!("{} ", p.play))
            .collect();
        let source = format!("{}{typed}", include_str!("standup.rs"));
        let mut wrong = Vec::new();
        for e in &entries {
            let key = e.phase.to_string();
            let (kinds, cmds) = &planned[&key];
            if e.phase.to_string().parse::<u32>().is_ok() {
                let said: std::collections::BTreeSet<String> =
                    e.kind.split(" + ").map(str::to_string).collect();
                if &said != kinds {
                    wrong.push(format!(
                        "phase {key}: kind `{}`, the plan's steps are {kinds:?}",
                        e.kind
                    ));
                }
            }
            let names = runs_names(&e.runs);
            for c in cmds {
                for n in command_runs(c) {
                    if !names.contains(&n) {
                        wrong.push(format!(
                            "phase {key}: a planned step runs {n}, which its `runs` does not name"
                        ));
                    }
                }
            }
            for n in &names {
                if !cmds.iter().any(|c| c.contains(n.as_str())) && !source.contains(n.as_str()) {
                    wrong.push(format!(
                        "phase {key}: `runs` names {n}, which no planned step runs"
                    ));
                }
            }
        }
        assert!(
            wrong.is_empty(),
            "the catalog does not match standup's plan:\n  {}",
            wrong.join("\n  ")
        );
    }

    /// `explain standup <phase>` answers from the catalog, by number or id.
    #[test]
    fn explain_answers_for_a_standup_phase() {
        let by_number =
            goat_errors::phases::explain_phase("standup", "12").expect("standup phase 12");
        let by_id = goat_errors::phases::explain_phase("standup", &by_number.id).unwrap();
        assert_eq!(by_number, by_id);
        assert!(goat_errors::phases::render_text(by_number)
            .contains("goatbuilder standup <env> --site <site> --from 12 --to 12 --dry-run"));
        assert!(goat_errors::phases::explain_phase("standup", "image-pull").is_some());
        assert!(goat_errors::phases::explain_phase("standup", "15").is_none());
    }

    fn phases_of(ev: &[Event]) -> Vec<&Phase> {
        ev.iter()
            .filter_map(|e| {
                if let Event::Phase(p) = e {
                    Some(p)
                } else {
                    None
                }
            })
            .collect()
    }

    /// A goatlite joiner's phase 4 mints its leaves with its founder's CA and
    /// never asks for a CA of its own (GB-588): the flag that mints one when the
    /// root is missing is a founder's only.
    #[test]
    fn a_goatlite_joiners_phase_4_never_mints_a_ca() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let s = Site {
            joiner: true,
            join_founder_site: "meadow".into(),
            join_founder_group: "meadow_hosts".into(),
            acl_site: "meadow".into(),
            ..lan_site(true, false)
        };
        let ev = plan(
            Path::new("/r"),
            &s,
            &o,
            "goatbuilder standup pasture --site pasture",
        );
        let mint = phases_of(&ev)
            .into_iter()
            .find(|p| p.label == "mint leaf certs")
            .unwrap();
        assert_eq!(
            (mint.n, mint.cmd.as_str()),
            (4, "'/r/ops/scripts/mint-site-certs.sh' pasture")
        );
    }

    /// goatlite (ADR 1213): the plan renders the config surface as the FIRST
    /// phase-1 gate, mints the CA when missing in phase 4, and pauses a LAN site
    /// at phase 11 for the bootstrap token — with these exact words, which the
    /// parity gate diffs against goat-standup.sh.
    #[test]
    fn a_goatlite_plan_renders_first_mints_the_ca_and_pauses_for_the_lan_token() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let ev = plan(
            Path::new("/r"),
            &lan_site(true, false),
            &o,
            "goatbuilder standup pasture --site pasture",
        );
        let ph = phases_of(&ev);
        assert_eq!((ph[0].n, ph[0].kind, ph[0].label.as_str()), (1, "GATE", "goatlite: render the config surface from goatlite.yaml (idempotent; an edited file is reported, never overwritten)"));
        assert_eq!(
            ph[0].cmd,
            "python3 '/r/ops/scripts/goatlite-render.py' --site pasture"
        );
        // LP-007: the env-file store is created by the run itself, after the render (it
        // needs the rendered groups) and before the first gate that loads it.
        assert_eq!(
            ph[1].cmd,
            "python3 '/r/ops/secrets/posture.py' init --if-env-file --env pasture"
        );
        assert_eq!(
            ph[2].label, "config preflight (fail-closed)",
            "the render and the store come before every other gate"
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("goatnet-lock.py")),
            "a goatlite is one box and one operator: no lock gate"
        );
        let mint = ph.iter().find(|p| p.label == "mint leaf certs").unwrap();
        assert_eq!(
            (mint.n, mint.cmd.as_str()),
            (
                4,
                "'/r/ops/scripts/mint-site-certs.sh' pasture --mint-ca-if-missing"
            )
        );
        let login = ph
            .iter()
            .find(|p| p.n == 11)
            .expect("a LAN site without the token pauses at phase 11");
        assert_eq!(
            (login.kind, login.label.as_str()),
            (
                "MANUAL",
                "[lan] first login, admin-promote, the bootstrap NetBird token"
            )
        );
        assert_eq!(login.cmd, "handbook §'Phase 11' has the exact block; on a LAN site the dashboard is the dashboard.* name under this site's zone (site_dns_zone in group_vars/pasture_hosts/vars.yml), resolved by the host's LAN CoreDNS: point the laptop's DNS at the host or pin the names in /etc/hosts. Read the one-time password from /opt/mgmt-host/.bootstrap-passwords/a.learner@example.org.txt on the host, log in; re-run the phase-10 LAN service line ONCE (promotes you to admin — the UI 403s until then); create service user svc-pasture-netbird-infra (Team > Service Users, role admin), create its token, and store it as PASTURE_NB_API_TOKEN under the declared secrets posture (goatbuilder secrets hint PASTURE_NB_API_TOKEN says where). THEN resume: goatbuilder standup pasture --site pasture --from 12");
        // It sits where the internet branch pauses: after the phase-10 LAN surface, before phase 12.
        let i_surface = ph
            .iter()
            .position(|p| p.label.starts_with("[lan] LAN service surface"))
            .unwrap();
        let i_routes = ph
            .iter()
            .position(|p| p.label.starts_with("[lan] TLS routes"))
            .unwrap();
        let i10 = ph
            .iter()
            .position(|p| p.label == "[lan] dashboard")
            .unwrap();
        assert!(
            i_surface < i_routes && i_routes < i10,
            "the dashboard comes after DNS and its routes"
        );
        let i11 = ph.iter().position(|p| p.n == 11).unwrap();
        assert!(
            i11 == i10 + 1 && ph[i11 + 1].n == 12,
            "{:?}",
            ph.iter()
                .map(|p| (p.n, p.label.as_str()))
                .collect::<Vec<_>>()
        );
        let ns: Vec<u32> = ph.iter().map(|p| p.n).collect();
        assert!(
            ns.windows(2).all(|w| w[0] <= w[1]),
            "phases stay in order: {ns:?}"
        );
        assert!(
            !ph.iter().any(|p| p.label.starts_with("[internet]")),
            "a lite site is a LAN site"
        );
    }

    /// A joining site takes the founder's bootstrap NetBird token (ADR 1274: NetBird's
    /// users and tokens replicate from the founder, so a joiner never logs in first and
    /// never mints one). Its phase 11 asks for the founder's token only while that is
    /// not available, on either profile; a founder keeps its own phase 11.
    #[test]
    fn a_joining_site_takes_the_founders_netbird_token_and_never_logs_in_first() {
        let o = Options {
            ack: "",
            env: "zagros",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for profile in ["lan", "internet"] {
            let mut s = test_site(true);
            s.profile = profile.into();
            let ev = plan(Path::new("/r"), &s, &o, "RESUME");
            let p11: Vec<&Phase> = phases_of(&ev).into_iter().filter(|p| p.n == 11).collect();
            assert_eq!(p11.len(), 1, "{profile}: {p11:?}");
            assert_eq!(
                (p11[0].kind, p11[0].label.as_str()),
                ("MANUAL", "[joiner] the founder's bootstrap NetBird token"),
                "{profile}"
            );
            let cmd = &p11[0].cmd;
            assert!(
                cmd.contains("Store ALPHA_NB_API_TOKEN")
                    && cmd.ends_with("THEN resume: RESUME --from 12"),
                "{profile}: {cmd}"
            );
            assert!(
                !cmd.contains("first login")
                    && !cmd.contains("svc-")
                    && !cmd.contains("Store ZAGROS_NB_API_TOKEN"),
                "{profile}: never the founder's own steps: {cmd}"
            );
            s.nb_token_available = true;
            let ev = plan(Path::new("/r"), &s, &o, "RESUME");
            assert!(
                !phases_of(&ev).iter().any(|p| p.n == 11),
                "{profile}: the founder's token is available, so phase 11 has nothing to do"
            );
        }
        let ev = plan(Path::new("/r"), &test_site(false), &o, "RESUME");
        let founder: Vec<&Phase> = phases_of(&ev).into_iter().filter(|p| p.n == 11).collect();
        assert_eq!(founder.len(), 1);
        assert_eq!(
            founder[0].label,
            "[lan] first login, admin-promote, the bootstrap NetBird token"
        );
    }

    /// A joining site's phases are told which variable carries its NetBird token and
    /// which founder's variable fills it (standup-phase-run hands the value over, in the
    /// phase's environment only). Names only: no value passes through the plan.
    #[test]
    fn a_joining_sites_phases_are_told_where_its_netbird_token_comes_from() {
        let env = phase_env(&test_site(true));
        assert!(
            env.contains(&("GOAT_JOINER_NB_TOKEN_AS", "ZAGROS_NB_API_TOKEN".to_string())),
            "{env:?}"
        );
        assert!(
            env.contains(&(
                "GOAT_JOINER_NB_TOKEN_FROM",
                "ALPHA_NB_API_TOKEN".to_string()
            )),
            "{env:?}"
        );
        assert!(
            !phase_env(&test_site(false))
                .iter()
                .any(|(k, _)| k.starts_with("GOAT_JOINER_")),
            "a founder hands nothing over"
        );
    }

    /// Declared values a phase's command line carries (the state directory, the
    /// CA audit log beside it, the AWS profile) reach the phase's shell as one word
    /// each, passed on as declared: `~/` still means the home directory, and
    /// nothing else in the value is interpreted.
    #[test]
    fn declared_paths_and_profiles_reach_the_phases_without_shell_interpolation() {
        let state = "~/a b$(x)'q`y`\"z/state";
        let profile = "p$(x) 'q\"r";
        let dir = crate::testdir::path("gb-declared-words-");
        std::fs::create_dir_all(dir.join("ops/goatbuilder")).unwrap();
        let cfg = format!(
            "schema: goatbuilder/v1\nrepo: {{source: example-org/x, image_namespace: ghcr.io/example-org}}\ncomponents: {{svc: {{declared_in: ops/pins/fleet-pins.yaml}}}}\n\
             environments: [{{name: dev, converger: push-ansible, sites: [{{name: alpha, role: founder, classes: {{core: {{}}}}}}]}}]\n\
             promotion: {{path: [{{name: dev, kind: rung, environment: dev}}]}}\ndeploy: {{state_dir: {}, aws_profile: {}}}\n",
            serde_json::to_string(state).unwrap(),
            serde_json::to_string(profile).unwrap()
        );
        std::fs::write(dir.join("ops/goatbuilder/goatbuilder.yaml"), cfg).unwrap();
        // Fixed here, not read from the process: other tests change its environment.
        let home = "/home/a-test-user".to_string();
        let env = SiteEnv {
            aws_profile: None,
            home: home.clone(),
        };
        let abs = |p: &str| {
            p.strip_prefix("~/")
                .map(|r| format!("{home}/{r}"))
                .unwrap_or_else(|| p.to_string())
        };
        let eval = |w: &str| {
            let out = Command::new("bash")
                .args(["-euo", "pipefail", "-c", &format!("printf '%s' {w}")])
                .env("HOME", &home)
                .output()
                .unwrap();
            assert!(out.status.success(), "the shell takes {w} as one word");
            String::from_utf8(out.stdout).unwrap()
        };
        let between = |cmd: &str, a: &str, b: &str| -> Option<String> {
            Some(cmd.split_once(a)?.1.split_once(b)?.0.to_string())
        };
        let mut seen = 0;
        for profile_name in ["lan", "internet"] {
            let o = Options {
                ack: "",
                env: "dev",
                site: "alpha",
                profile: Some(profile_name),
                from: 1,
                to: 14,
                skip_obs: true,
                obs_only: false,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            let site = read_site_in(&dir, &o, &env).unwrap();
            for ph in phases_of(&plan(&dir, &site, &o, "R")) {
                let c = &ph.cmd;
                if let Some(w) = between(c, "../scripts/with-aws ", " -- ") {
                    assert_eq!(eval(&w), profile, "{}", ph.label);
                    seen |= 1;
                }
                if let Some(w) = between(c, "--root-key ", " --age-identity") {
                    assert_eq!(eval(&w), abs(&format!("{state}/alpha-ca/ca.key.age")));
                    seen |= 2;
                }
                if let Some(w) = between(c, "--audit-log ", " )") {
                    assert_eq!(eval(&w), abs("~/a b$(x)'q`y`\"z/ca-audit.jsonl"));
                    seen |= 4;
                }
                if let Some((_, w)) = c.split_once("mesh_ips_out=") {
                    // The relay-health box's enrolment carries its own file, inside a conditional.
                    match w.split_once(" ; else ") {
                        Some((w, _)) => assert_eq!(
                            eval(w),
                            abs(&format!("{state}/standup-alpha-relay-health-mesh-ips.json"))
                        ),
                        None => assert_eq!(
                            eval(w),
                            abs(&format!("{state}/standup-alpha-mesh-ips.json"))
                        ),
                    }
                    seen |= 8;
                }
                if let Some(w) = between(c, "model alpha > ", " && ") {
                    assert_eq!(eval(&w), abs(&format!("{state}/endstate-alpha.json")));
                    seen |= 16;
                }
            }
        }
        assert_eq!(seen, 31, "every declared word was found in the plan");
    }

    /// The administrator's address reaches the bootstrap phases as data: each
    /// planned bootstrap command, run through the shared phase runner with the
    /// site's phase environment, hands Ansible the address exactly as declared,
    /// whatever it contains. An undeclared owner is still `"$OWNER_EMAIL"`.
    /// A phase that calls goatbuilder (a type's source check, a service's
    /// deploy) calls this one, whatever goatbuilder is on PATH, as join-node's do.
    #[test]
    fn a_phase_is_given_this_goatbuilder() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../..")
            .canonicalize()
            .unwrap();
        let out = crate::testdir::path("gb-phase-bin-");
        let file = out.join("bin");
        let probe = format!("printf '%s' \"$GOATBUILDER_BIN\" > '{}'", file.display());
        let mut run =
            site_phase_command(&repo, &lan_site(false, false), &probe, &RunState::default());
        let o = run
            .current_dir(&repo)
            .env("GOAT_SECRET_STORE", "env")
            .output()
            .unwrap();
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
        let named = std::fs::read_to_string(&file).unwrap();
        assert!(
            !named.is_empty() && Path::new(&named).is_file(),
            "the phase names a goatbuilder: {named:?}"
        );
        // With none set, it is this process's own; one the person set is kept.
        assert_eq!(phase_goatbuilder(None), std::env::current_exe().ok());
        assert_eq!(phase_goatbuilder(Some("/opt/gb".into())), None);
    }

    #[test]
    fn the_admin_address_reaches_the_phases_without_shell_interpolation() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../..")
            .canonicalize()
            .unwrap();
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let owner_word = |cmd: &str| {
            let rest = cmd
                .split_once("-e bootstrap_owner_email=")
                .expect("the bootstrap phase passes the owner")
                .1;
            rest.split_once(" -e 'postgres_superuser_password=")
                .expect("the next argument")
                .0
                .to_string()
        };
        let out = crate::testdir::path("gb-owner-word-");
        for raw in [
            "a.learner@example.org",
            "me@pasture",
            "o'brien@example.org",
            "a$b@example.org",
            "a$(x)@example.org",
            "a`b`c@example.org",
            "a\"b@example.org",
            "a\\b@example.org",
        ] {
            let mut site = lan_site(true, false);
            site.owner_email = raw.to_string();
            let cmds: Vec<String> = phases_of(&plan(Path::new("/r"), &site, &o, "R"))
                .iter()
                .filter(|p| p.cmd.contains("bootstrap_owner_email"))
                .map(|p| p.cmd.clone())
                .collect();
            assert!(!cmds.is_empty());
            for c in &cmds {
                let file = out.join("owner");
                let probe = format!("printf '%s' {} > '{}'", owner_word(c), file.display());
                let mut run = site_phase_command(&repo, &site, &probe, &RunState::default());
                run.current_dir(&repo)
                    .env_remove("OWNER_EMAIL")
                    .env("GOAT_SECRET_STORE", "env");
                let st = run.status().unwrap();
                assert!(st.success(), "the runner ran the probe for {raw:?}");
                assert_eq!(
                    std::fs::read_to_string(&file).unwrap(),
                    raw,
                    "the phase receives the address as declared"
                );
            }
        }
        let cmds: Vec<String> = phases_of(&plan(Path::new("/r"), &lan_site(false, false), &o, "R"))
            .iter()
            .filter(|p| p.cmd.contains("bootstrap_owner_email"))
            .map(|p| p.cmd.clone())
            .collect();
        assert!(
            !cmds.is_empty() && cmds.iter().all(|c| owner_word(c) == "\"$OWNER_EMAIL\""),
            "an undeclared owner is unchanged"
        );
        // Phase 11's step (ADR 1274) takes the address the same way: handed
        // over unchanged, and nothing in it runs.
        let marker = out.join("touched");
        for raw in [
            "o'brien@example.org".to_string(),
            format!("a'$(touch {})'@example.org", marker.display()),
        ] {
            let mut site = lan_site(true, false);
            site.owner_email = raw.clone();
            site.phase11_mint = true;
            let c = phases_of(&plan(Path::new("/r"), &site, &o, "R"))
                .into_iter()
                .find(|p| p.cmd.contains("standup-bootstrap-token.py"))
                .expect("phase 11 mints")
                .cmd
                .clone();
            let word = c.rsplit_once("--owner ").unwrap().1.to_string();
            assert_eq!(word, format!("\"$(printenv {OWNER_VAR})\""), "{c}");
            let file = out.join("owner11");
            let mut run = site_phase_command(
                &repo,
                &site,
                &format!("printf '%s' {word} > '{}'", file.display()),
                &RunState::default(),
            );
            run.current_dir(&repo).env("GOAT_SECRET_STORE", "env");
            assert!(run.status().unwrap().success());
            assert_eq!(std::fs::read_to_string(&file).unwrap(), raw);
            assert!(!marker.exists(), "nothing in the address ran");
        }
        // An undeclared owner: the placeholder itself, quoted, which the phase
        // runner does not expand, so phase 11 needs no OWNER_EMAIL in its shell.
        let mut site = lan_site(false, false);
        site.phase11_mint = true;
        let c = phases_of(&plan(Path::new("/r"), &site, &o, "R"))
            .into_iter()
            .find(|p| p.cmd.contains("standup-bootstrap-token.py"))
            .expect("phase 11 mints")
            .cmd
            .clone();
        let word = c.rsplit_once("--owner ").unwrap().1.to_string();
        assert_eq!(word, "'$OWNER_EMAIL'", "{c}");
        let res = phase_command(&repo, &format!("printf '%s' {word}"))
            .current_dir(&repo)
            .env_remove("OWNER_EMAIL")
            .env("GOAT_SECRET_STORE", "env")
            .output()
            .unwrap();
        assert!(
            res.status.success(),
            "{}",
            String::from_utf8_lossy(&res.stderr)
        );
        assert_eq!(String::from_utf8_lossy(&res.stdout), "$OWNER_EMAIL");
        assert!(
            phase_env(&lan_site(false, false)).is_empty(),
            "and adds nothing to the environment"
        );
    }

    /// The run's state reaches its phase children as their own environment: the
    /// pinned trunk every phase, and the mirror bot's token only a phase that
    /// reads it (the mint step and the mirror play). Every other phase child is
    /// started without the token, even when the operator's environment holds it.
    /// Least privilege for child processes; the process environment is not
    /// written.
    #[test]
    fn the_pubsub_token_reaches_only_the_phases_that_read_it() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../..")
            .canonicalize()
            .unwrap();
        let site = lan_site(false, false);
        let out = crate::testdir::path("gb-run-state-");
        let rs = RunState {
            trunk: Some("0123abcd".into()),
            pubsub_token: Some("t0ken".into()),
            minted: Vec::new(),
        };
        let seen = |cmd_prefix: &str, rs: &RunState| {
            let file = out.join("seen");
            let probe = format!(
                "{cmd_prefix}printf '%s|%s' \"${{{PUBSUB_TOKEN}:-}}\" \"${{{}:-}}\" > '{}'",
                crate::fresh::TRUNK_ENV,
                file.display()
            );
            let mut run = site_phase_command(&repo, &site, &probe, rs);
            // The caller's own environment is not part of this test. Where the
            // runner leaves a variable as it found it (nothing known yet), the
            // child starts without it, as it does in CI.
            if rs.pubsub_token.is_none() {
                run.env_remove(PUBSUB_TOKEN);
            }
            if rs.trunk.is_none() {
                run.env_remove(crate::fresh::TRUNK_ENV);
            }
            run.current_dir(&repo).env("GOAT_SECRET_STORE", "env");
            assert!(run.status().unwrap().success(), "the runner ran the probe");
            std::fs::read_to_string(&file).unwrap()
        };
        let check = |got: String, want: &str, what: &str| {
            if let Some(m) = probe_mismatch(&got, want, what) {
                panic!("{m}");
            }
        };
        // A phase that is not a reader: the trunk, no token.
        check(seen("", &rs), "|0123abcd", "a phase that is not a reader");
        // The readers: the token and the trunk.
        for reader in PUBSUB_TOKEN_READERS {
            check(
                seen(&format!(": {reader}; "), &rs),
                "t0ken|0123abcd",
                reader,
            );
        }
        // Before the token is known, a reader gets none; nothing is written to the process.
        check(
            seen(": pubsub-state-mirror-deploy.yml; ", &RunState::default()),
            "|",
            "a reader before the token is known",
        );
        assert_ne!(std::env::var(PUBSUB_TOKEN).ok().as_deref(), Some("t0ken"));
        assert_ne!(
            std::env::var(crate::fresh::TRUNK_ENV).ok().as_deref(),
            Some("0123abcd")
        );
    }

    /// What the probe saw against what it should have seen, as a message that
    /// carries no value: the probe reads environment variables, so a failure must
    /// say how they differ without printing what was there.
    fn probe_mismatch(got: &str, want: &str, what: &str) -> Option<String> {
        (got != want).then(|| {
            format!(
                "{what}: the probe saw {} byte(s) where {} were expected (values not shown)",
                got.len(),
                want.len()
            )
        })
    }

    #[test]
    fn a_probe_mismatch_never_prints_what_the_probe_saw() {
        assert_eq!(probe_mismatch("|x", "|x", "same"), None);
        let seen = "a-value-from-the-environment|0123abcd";
        let m = probe_mismatch(seen, "|0123abcd", "reader").unwrap();
        assert!(!m.contains("a-value-from-the-environment"), "{}", m.len());
        assert!(!m.contains("0123abcd"), "{}", m.len());
        let head = format!(
            "reader: the probe saw {} byte(s) where {} were expected",
            seen.len(),
            "|0123abcd".len()
        );
        assert!(m.starts_with(&head), "{}", m.len());
    }

    /// Of the planned phases, exactly the mint step and the mirror play read the
    /// token: the plays that never use it are not on the list.
    #[test]
    fn only_the_mint_step_and_the_mirror_play_are_token_readers() {
        assert!(reads_pubsub_token(
            "'/r/ops/scripts/forgejo-mint-pubsub-bot.sh' obs-1"
        ));
        assert!(reads_pubsub_token(
            "cd /r/ops/ansible && x pubsub-state-mirror-deploy.yml -e target=g"
        ));
        for other in [
            "cd /r/ops/ansible && x onboard-intake-deploy.yml -e target=g",
            "cd /r/ops/ansible && x grant-keyd-deploy.yml",
            "python3 /r/ops/scripts/standup-required-inputs.py zagros",
        ] {
            assert!(!reads_pubsub_token(other), "{other}");
        }
    }

    /// A bootstrap command run without the owner variable (copied by hand from a
    /// dry run) is refused by the runner, naming the variable, before it runs.
    #[test]
    fn a_bootstrap_command_without_the_owner_variable_is_refused_by_name() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../..")
            .canonicalize()
            .unwrap();
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let site = lan_site(true, false);
        let cmd = phases_of(&plan(Path::new("/r"), &site, &o, "R"))
            .iter()
            .find(|p| p.cmd.contains("bootstrap_owner_email"))
            .map(|p| p.cmd.clone())
            .unwrap();
        let word = cmd
            .split_once("-e bootstrap_owner_email=")
            .unwrap()
            .1
            .split_once(" -e 'postgres_superuser_password=")
            .unwrap()
            .0
            .to_string();
        assert_eq!(word, "\"$(printenv GOAT_BOOTSTRAP_OWNER_EMAIL)\"");
        let out = phase_command(&repo, &format!("printf '%s' {word}"))
            .current_dir(&repo)
            .env_remove(OWNER_VAR)
            .env("GOAT_SECRET_STORE", "env")
            .output()
            .unwrap();
        assert_eq!(
            out.status.code(),
            Some(3),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(
            String::from_utf8_lossy(&out.stderr).contains(OWNER_VAR),
            "the refusal names the variable"
        );
    }

    /// Values a site's group_vars and inventory declare (the founder a joiner
    /// joins and its group, the ACL site, the public management name, the obs
    /// host's SSH target) reach the phases' shell as one word each, as declared.
    #[test]
    fn group_vars_values_reach_the_phases_without_shell_interpolation() {
        let bad = "a$(x)`y`;z";
        let eval = |w: &str| {
            let out = Command::new("bash")
                .args(["-euo", "pipefail", "-c", &format!("printf '%s' {w}")])
                .output()
                .unwrap();
            assert!(out.status.success(), "the shell takes {w} as one word");
            String::from_utf8(out.stdout).unwrap()
        };
        let between = |c: &str, a: &str, b: &str| -> Option<String> {
            Some(c.split_once(a)?.1.split_once(b)?.0.to_string())
        };
        // A checkout with an obs host whose inventory entry carries the value too.
        let repo = crate::testdir::path("gb-gv-words-");
        for d in [
            "ops/scripts",
            "ops/ansible/inventory",
            "ops/ansible/group_vars/pasture_hosts",
        ] {
            std::fs::create_dir_all(repo.join(d)).unwrap();
        }
        let real =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/inventory-hosts.py");
        std::fs::copy(real, repo.join("ops/scripts/inventory-hosts.py")).unwrap();
        std::fs::write(
            repo.join("ops/ansible/inventory/mgmt-hosts.ini"),
            format!("[pasture_obs_hosts]\nobs-1 ansible_host=192.0.2.9 ansible_user={bad}\n"),
        )
        .unwrap();
        std::fs::write(repo.join("ops/ansible/inventory/mgmt-hosts-mesh.ini"), "").unwrap();
        std::fs::write(
            repo.join("ops/ansible/group_vars/pasture_hosts/pubsub-state.yml"),
            "pubsub_state_repo: x\n",
        )
        .unwrap();

        let mut seen = std::collections::BTreeSet::new();
        for (joiner, profile) in [(true, "internet"), (true, "lan"), (false, "lan")] {
            let mut site = lan_site(false, false);
            site.profile = profile.into();
            site.joiner = joiner;
            site.obs = true;
            site.mgmt_fqdn = bad.into();
            site.acl_site = bad.into();
            if joiner {
                site.join_founder_site = bad.into();
                site.join_founder_group = format!("{bad}_hosts");
            }
            let o = Options {
                ack: "",
                env: "pasture",
                site: "pasture",
                profile: Some(profile),
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only: false,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            for ph in phases_of(&plan(&repo, &site, &o, "R")) {
                let c = ph.cmd.as_str();
                let mut check = |name: &str, w: Option<String>, want: String| {
                    if let Some(w) = w {
                        assert_eq!(eval(&w), want, "{name} in {}", ph.label);
                        seen.insert(name.to_string());
                    }
                };
                check(
                    "acl --declared",
                    between(c, "netbird-policy-posture.py' ", " --declared"),
                    bad.into(),
                );
                check(
                    "acl --url",
                    between(c, "netbird-policy-posture.py' ", " --url"),
                    bad.into(),
                );
                check(
                    "--url",
                    between(c, " --url ", " --token-env"),
                    format!("https://{bad}"),
                );
                check(
                    "netbird_mgmt_url",
                    c.split_once("-e netbird_mgmt_url=")
                        .map(|x| x.1.to_string()),
                    format!("https://{bad}"),
                );
                check(
                    "--token-env",
                    c.split_once(" --token-env ").map(|x| x.1.to_string()),
                    format!("{}_NB_API_TOKEN", bad.replace('-', "_").to_uppercase()),
                );
                if joiner {
                    check(
                        "[ -n founder ]",
                        between(c, "{ [ -n ", " ] ||"),
                        if ph.label.contains("spock-mesh-wire") {
                            format!("{bad}_hosts")
                        } else {
                            bad.into()
                        },
                    );
                    check(
                        "--limit",
                        between(c, "spock-mesh-wire.yml --limit ", " -e "),
                        format!("{bad}_hosts"),
                    );
                    check(
                        "ls hosts",
                        between(c, "{ ls ", " >/dev/null"),
                        format!("inventory/hosts-{bad}.ini"),
                    );
                    // The two relay inventories are the two words before the site inventories.
                    let relay_words = c.contains("relay-ingress-add-site").then(|| {
                        c.split_once(" -i inventory/mgmt-hosts.ini")
                            .unwrap()
                            .0
                            .rsplitn(3, " -i ")
                            .map(String::from)
                            .collect::<Vec<_>>()
                    });
                    check(
                        "-i hosts",
                        relay_words.as_ref().map(|w| w[1].clone()),
                        format!("inventory/hosts-{bad}.ini"),
                    );
                    check(
                        "-i alias",
                        relay_words.as_ref().map(|w| w[0].clone()),
                        format!("inventory/{bad}-goat-relay-alias.ini"),
                    );
                    check(
                        "founder_site",
                        between(c, "-e target=goat_relay_hosts -e ", " -e join_site")
                            .filter(|_| c.contains("relay-ingress-add-site")),
                        format!("founder_site={bad}"),
                    );
                    check("relay echo", between(c, "2>&1 || { echo ", "; exit 1; }; } && ").filter(|w| w.contains("founder relay inventory")), format!("founder relay inventory inventory/hosts-{bad}.ini missing — generate it first: inventory/generate-relays.sh {bad} terraform-{bad}"));
                }
                check(
                    "obs ssh",
                    between(c, "forgejo-mint-pubsub-bot.sh' ", "      &&"),
                    format!("{bad}@192.0.2.9"),
                );
            }
        }
        let want = [
            "acl --declared",
            "acl --url",
            "--url",
            "--token-env",
            "netbird_mgmt_url",
            "[ -n founder ]",
            "--limit",
            "ls hosts",
            "-i hosts",
            "-i alias",
            "founder_site",
            "relay echo",
            "obs ssh",
        ];
        assert_eq!(
            seen,
            want.iter().map(|s| s.to_string()).collect(),
            "every value was found in a plan"
        );
    }

    /// The ACL site names an environment variable (`<SITE>_NB_API_TOKEN`), so a
    /// joiner whose join_founder_site cannot make a variable name is refused by
    /// name before anything is planned; an ordinary one is read as before.
    #[test]
    fn a_join_founder_site_that_cannot_name_a_variable_is_refused() {
        for (jfs, ok) in [
            ("alpha", true),
            ("alpha-b", true),
            ("a$(x)", false),
            ("a;b", false),
            ("a`b`", false),
        ] {
            let repo = crate::testdir::path("gb-acl-site-");
            std::fs::create_dir_all(repo.join("ops/ansible/group_vars/pasture_hosts")).unwrap();
            std::fs::write(
                repo.join("ops/ansible/group_vars/pasture_hosts/vars.yml"),
                format!("goatnet_founder: false\njoin_founder_site: {jfs}\n"),
            )
            .unwrap();
            let o = Options {
                ack: "",
                env: "pasture",
                site: "pasture",
                profile: Some("lan"),
                from: 1,
                to: 14,
                skip_obs: true,
                obs_only: false,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            match (read_site(&repo, &o), ok) {
                (Ok(s), true) => assert_eq!(s.acl_site, jfs),
                (Err(e), false) => {
                    assert!(
                        e.to_string().contains("join_founder_site") && e.to_string().contains(jfs),
                        "{e}"
                    );
                    assert_eq!(
                        e.downcast_ref::<goat_errors::Coded>()
                            .map(|c| c.code.as_str()),
                        Some("GB-263"),
                        "{jfs}: {e}"
                    );
                }
                (r, _) => panic!("{jfs}: {:?}", r.map(|s| s.acl_site)),
            }
        }
    }

    /// A joining site's first machine is join-node's (phases 1 to 15), so standup
    /// refuses a site that declares goatnet_founder: false before phase 1 and
    /// names the join-node command; a founder, and a site with no group_vars yet,
    /// go on to the plan.
    #[test]
    fn standup_refuses_a_joining_site_and_names_join_node() {
        let repo = crate::testdir::path("gb-joiner-refused-");
        let gv = repo.join("ops/ansible/group_vars/pasture_b_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        assert!(
            refuse_a_joiner(&repo, "pasture", "pasture-b").is_ok(),
            "no group_vars yet"
        );
        std::fs::write(gv.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        assert!(
            refuse_a_joiner(&repo, "pasture", "pasture-b").is_ok(),
            "a founder"
        );
        std::fs::write(
            gv.join("vars.yml"),
            "goatnet_founder: false\njoin_founder_site: pasture\n",
        )
        .unwrap();
        let e = refuse_a_joiner(&repo, "pasture", "pasture-b").expect_err("a joiner is refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-611"),
            "{e}"
        );
        assert!(
            e.to_string().contains(
                "goatbuilder join-node pasture --site pasture-b --node <first core> --class core"
            ),
            "{e}"
        );
        std::fs::remove_dir_all(&repo).ok();
    }

    /// A joiner that names no founder has no one to take the shared values
    /// from, so it is refused before anything is planned, with join-node's code.
    #[test]
    fn a_joiner_that_names_no_founder_is_refused_with_gb_250() {
        let repo = crate::testdir::path("gb-no-founder-");
        std::fs::create_dir_all(repo.join("ops/ansible/group_vars/pasture_hosts")).unwrap();
        std::fs::write(
            repo.join("ops/ansible/group_vars/pasture_hosts/vars.yml"),
            "goatnet_founder: false\n",
        )
        .unwrap();
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let e = read_site(&repo, &o).err().expect("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-250"),
            "{e}"
        );
        assert!(e.to_string().contains("join_founder_site"), "{e}");
    }

    /// Phase 3 on a joiner takes the values every site shares from its founder,
    /// with join-node's step (join-site-secrets.py), and mints none of them; a
    /// founder's phase 3 is newsite-secrets.sh, as before.
    #[test]
    fn a_joiners_phase_3_takes_the_shared_secrets_from_its_founder() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let tree = tempfile::tempdir().unwrap();
        let three = |s: &Site| -> Vec<(String, String)> {
            phases_of(&plan(tree.path(), s, &o, "R"))
                .into_iter()
                .filter(|p| p.n == 3)
                .map(|p| (p.label.clone(), p.cmd.clone()))
                .collect()
        };
        let j = three(&test_site(true));
        assert_eq!(j.len(), 1, "{j:?}");
        assert_eq!(
            j[0],
            crate::joinnode::joiner_site_secrets_step("/r", "zagros", "alpha"),
            "join-node's step, unchanged"
        );
        assert!(
            j[0].1
                .contains("ops/scripts/join-site-secrets.py' zagros --founder alpha"),
            "{}",
            j[0].1
        );
        assert!(
            !j[0].1.contains("newsite-secrets.sh'"),
            "a joiner mints no shared value: {}",
            j[0].1
        );
        let f = three(&test_site(false));
        assert_eq!(
            f,
            vec![(
                "generate per-instance secrets".to_string(),
                "'/r/ops/scripts/newsite-secrets.sh' zagros".to_string()
            )]
        );
    }

    /// For a founder the ACL site is the site itself, so a site name that cannot
    /// make a variable name is refused naming the site, not join_founder_site.
    #[test]
    fn a_founder_site_that_cannot_name_a_variable_is_refused_naming_the_site() {
        for (site, ok) in [
            ("pasture", true),
            ("pasture-b", true),
            ("a;b", false),
            ("a$(x)", false),
        ] {
            let repo = crate::testdir::path("gb-acl-founder-");
            let o = Options {
                ack: "",
                env: "pasture",
                site,
                profile: Some("lan"),
                from: 1,
                to: 14,
                skip_obs: true,
                obs_only: false,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            match (read_site(&repo, &o), ok) {
                (Ok(s), true) => assert_eq!(s.acl_site, site),
                (Err(e), false) => {
                    assert_eq!(
                        e.downcast_ref::<goat_errors::Coded>()
                            .map(|c| c.code.as_str()),
                        Some("GB-263"),
                        "{site}: {e}"
                    );
                    let e = e.to_string();
                    assert!(
                        e.contains(&format!("the site {site:?}"))
                            && !e.contains("join_founder_site"),
                        "{e}"
                    );
                }
                (r, _) => panic!("{site}: {:?}", r.map(|s| s.acl_site)),
            }
        }
    }

    /// Not lite: no render gate, phase 4 as before; a LAN site pauses at 11 only
    /// while the token is missing, and never when it is available.
    #[test]
    fn a_lan_site_that_is_not_lite_keeps_its_plan_and_pauses_only_without_the_token() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let ev = plan(Path::new("/r"), &lan_site(false, false), &o, "RESUME");
        let ph = phases_of(&ev);
        assert_eq!(
            ph[0].label, "the goatnet's mutation lock is free or yours (ADR 1294)",
            "the lock is checked before anything else"
        );
        assert_eq!(ph[1].label, "config preflight (fail-closed)");
        assert!(!ph.iter().any(|p| p.label.starts_with("goatlite:")));
        assert_eq!(
            ph.iter()
                .find(|p| p.label == "mint leaf certs")
                .unwrap()
                .cmd,
            "'/r/ops/scripts/mint-site-certs.sh' pasture"
        );
        assert!(ph
            .iter()
            .any(|p| p.n == 11 && p.kind == "MANUAL" && p.label.starts_with("[lan] first login")));
        let ev = plan(Path::new("/r"), &lan_site(false, true), &o, "RESUME");
        assert!(
            !phases_of(&ev).iter().any(|p| p.n == 11),
            "the token is available: no pause"
        );
        let ev = plan(Path::new("/r"), &lan_site(true, true), &o, "RESUME");
        assert!(
            !phases_of(&ev).iter().any(|p| p.n == 11),
            "lite with the token available: no pause either"
        );
    }

    /// On a goatlite the acceptance phase is off by default and says how to run
    /// it; `--check` puts it back; every other goatnet runs it always.
    #[test]
    fn a_goatlite_runs_acceptance_only_with_check() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let gate = |ev: &[Event]| {
            phases_of(ev)
                .iter()
                .any(|p| p.n == 13 && p.cmd.contains("run-acceptance.py"))
        };
        let skip = |ev: &[Event]| {
            ev.iter().find_map(|e| match e {
                Event::Skip {
                    n: 13,
                    kind,
                    label,
                    lines,
                } => Some((*kind, label.clone(), lines.clone())),
                _ => None,
            })
        };
        let lite = plan(Path::new("/r"), &lan_site(true, true), &o, "RESUME");
        assert!(!gate(&lite), "off by default on a goatlite");
        let (kind, label, lines) = skip(&lite).expect("the skip is printed");
        assert_eq!(
            (kind, label.as_str()),
            (
                "GATE",
                "acceptance suite (values derived from config; all applicable rows green)"
            )
        );
        assert!(
            lines[0].contains("--check runs it")
                && lines[1] == "run it on its own at any time: goatbuilder assay pasture",
            "{lines:?}"
        );
        assert!(
            skip(&plan(
                Path::new("/r"),
                &lan_site(true, true),
                &Options {
                    from: 12,
                    to: 12,
                    ..o
                },
                "RESUME"
            ))
            .is_none(),
            "outside the range: nothing printed"
        );
        let checked = plan(
            Path::new("/r"),
            &lan_site(true, true),
            &Options { check: true, ..o },
            "RESUME",
        );
        assert!(
            gate(&checked) && skip(&checked).is_none(),
            "--check runs it"
        );
        let full = plan(Path::new("/r"), &lan_site(false, true), &o, "RESUME");
        assert!(
            gate(&full) && skip(&full).is_none(),
            "a goatnet that is not lite keeps phase 13"
        );
    }

    /// Tutorial 1's rehearsal: a new goatnet's founder site converges and
    /// `status` agrees afterwards.
    #[test]
    fn goatnet_from_scratch_tutorial_1_founder_converges() {
        let mut f = goatnet_from_scratch("01-founder", "t1");
        let r = mock(&mut f, "zagros", "alpha", "A Platform Admin", MockRun::ALL).unwrap();
        assert_eq!(
            r.exit,
            EXIT_OK,
            "{:?}",
            r.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.detail)
                .collect::<Vec<_>>()
        );
        let s = crate::verbs::status(&f, "zagros", None).unwrap();
        assert_eq!(
            s.exit,
            EXIT_OK,
            "{:?}",
            s.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.detail)
                .collect::<Vec<_>>()
        );
    }

    /// goatlite's rehearsal (ADR 1213, goatlite.md §10 phase A): the four-line
    /// config derives environment `pasture`, site `pasture`, class `core`; every
    /// tier-1 component converges on the one machine and `status` agrees.
    #[test]
    fn goatnet_from_scratch_00_goatlite_mock_converges() {
        let mut f = goatnet_from_scratch("00-goatlite", "t0");
        assert!(
            f.config.lite.is_some() && f.config.environments.len() == 1,
            "the environment is derived, not declared"
        );
        let r = mock(&mut f, "pasture", "pasture", "A Learner", MockRun::ALL).unwrap();
        assert_eq!(
            r.exit,
            EXIT_OK,
            "{:?}",
            r.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.detail)
                .collect::<Vec<_>>()
        );
        for c in [
            "netbird-mgmt",
            "ory",
            "zenoh-router",
            "spire",
            "portal",
            "grant-keyd",
        ] {
            let row = r
                .checks
                .iter()
                .find(|x| x.name == format!("pasture/pasture/core/pasture-core-1/{c}"))
                .unwrap_or_else(|| panic!("no row for {c}"));
            assert!(
                row.ok && row.detail.starts_with("converged on"),
                "{c}: {}",
                row.detail
            );
        }
        assert!(
            r.checks
                .last()
                .unwrap()
                .detail
                .starts_with("declared → verified: 6 components on 1 machine in "),
            "{}",
            r.checks.last().unwrap().detail
        );
        let s = crate::verbs::status(&f, "pasture", None).unwrap();
        assert_eq!(
            s.exit,
            EXIT_OK,
            "{:?}",
            s.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.detail)
                .collect::<Vec<_>>()
        );
        assert_eq!(
            s.checks.len(),
            6,
            "one row per component on the one machine"
        );
    }

    /// Tutorial 2's rehearsal starts from tutorial 1's end state: the joiner
    /// converges, the founder-side mirror is recorded on the FOUNDER's machines,
    /// publication serials continue tutorial 1's, and `status` expects the
    /// carried founder records as well as the joiner's.
    #[test]
    fn goatnet_from_scratch_tutorial_2_joiner_converges_and_records_the_mirror_on_the_founder() {
        let mut f = goatnet_from_scratch("02-first-federated-node", "t2");
        let r = mock(&mut f, "zagros", "beta", "A Platform Admin", MockRun::ALL).unwrap();
        assert_eq!(
            r.exit,
            EXIT_OK,
            "{:?}",
            r.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.detail)
                .collect::<Vec<_>>()
        );
        assert!(r
            .checks
            .iter()
            .any(|c| c.name == "zagros/beta/alpha/core/alpha-core-1/spock-mesh-wire" && c.ok));
        assert!(
            r.checks.iter().any(|c| c.detail.starts_with("serial 6:")),
            "serials must continue tutorial 1's"
        );
        let s = crate::verbs::status(&f, "zagros", None).unwrap();
        assert_eq!(
            s.exit,
            EXIT_OK,
            "{:?}",
            s.checks
                .iter()
                .filter(|c| !c.ok)
                .map(|c| &c.detail)
                .collect::<Vec<_>>()
        );
        assert!(
            s.checks
                .iter()
                .any(|c| c.name == "zagros/alpha-obs-1/obs-stack"),
            "the carried founder records stay in scope"
        );
    }

    /// A standup touches only the founder it attaches to: naming any other
    /// site's class is refused before anything is published.
    #[test]
    fn a_phase_naming_a_site_this_one_does_not_join_is_refused() {
        let mut f = goatnet_from_scratch("02-first-federated-node", "refuse");
        let p = f.root.join("converger.yaml");
        let text = std::fs::read_to_string(&p)
            .unwrap()
            .replace("alpha/core", "gamma/core");
        std::fs::write(&p, text).unwrap();
        let e = mock(&mut f, "zagros", "beta", "A Platform Admin", MockRun::ALL)
            .unwrap_err()
            .to_string();
        assert!(
            e.contains("names site 'gamma'") && e.contains("joins 'alpha'"),
            "{e}"
        );
        assert!(
            !f.root.join("declared/publications.jsonl").exists()
                || std::fs::read_to_string(f.root.join("declared/publications.jsonl"))
                    .unwrap()
                    .lines()
                    .count()
                    == 5,
            "nothing published"
        );
    }
}
