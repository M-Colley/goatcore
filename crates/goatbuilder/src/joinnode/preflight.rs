//! The refusals and warnings join-node checks before its first phase.

use super::*;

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
pub(super) struct PostureProbe<'a> {
    /// The declared store, or `None` when the posture could not answer.
    pub(super) store: &'a dyn Fn() -> Option<String>,
    /// goatbuilder already runs under ops/scripts/with-secrets.
    pub(super) resolved: bool,
    /// Which of the names have a value or a reference under the posture.
    pub(super) available: &'a dyn Fn(&[String]) -> std::collections::HashSet<String>,
    /// How to supply the names under the posture, in its own words.
    pub(super) hint: &'a dyn Fn(&[String]) -> String,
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
pub(super) fn secret_lookup_refusal(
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
pub(super) fn unset_variable_refusal(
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
pub(super) fn yaml_probe() -> Cmd {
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
pub(super) fn python_refusal(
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
pub(super) const NO_ADDRESS: &str = "<the node's LAN address>";

/// GB-242 for a run without `--address`: only when a phase in range reaches
/// the node at its LAN address (phases before 12, and phase 14 through the
/// env door). A resume from phase 12 on reaches it at its mesh address.
pub(super) fn address_refusal(phases: &[Phase], from: u32, to: u32) -> Option<anyhow::Error> {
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

/// The plays that seed the roster and refuse an empty one: the host baseline,
/// and the break-glass play (a break-glass node runs no host baseline).
const ROSTER_PLAYS: [&str; 2] = ["mgmt-host-baseline.yml", "breakglass-nodes.yml"];

/// GB-477 when a phase in `from..=to` runs a play that seeds the roster
/// (ROSTER_PLAYS) and the
/// platform-admin roster has no key: ADMIN_ROSTER has no value or reference
/// (`have`) and no group_vars or host_vars file sets admin_authorized_keys.
/// The baseline asserts the roster only after its upgrades, about a hundred
/// tasks into the node; this refuses before phase 1 changes anything.
pub(super) fn admin_roster_refusal(
    repo: &Path,
    phases: &[Phase],
    from: u32,
    to: u32,
    have: &dyn Fn(&str) -> Option<String>,
) -> Option<anyhow::Error> {
    let ph = phases.iter().find(|p| {
        p.n >= from
            && p.n <= to
            && p.kind != "MANUAL"
            && ROSTER_PLAYS.iter().any(|play| p.cmd.contains(play))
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

/// Exits 0 only when every `fatal:` in an ansible log falls under the
/// wireguard-kmod task that verifies wt0 (the check that cannot pass before the
/// node is enrolled, roles/wireguard-kmod/tasks/main.yml), and there is one.
pub(super) const WT0_ABSENT_ONLY: &str = "awk '/^TASK \\[/{t=$0} /^fatal:/{n++; if (t !~ /verify wt0 is kernelspace wireguard/) bad=1} END{exit !(n>0 && !bad)}'";

/// The admin stores' database (`admin_stores_database`, goat_admin unless the
/// site's vars.yml names another) when the site's vars.yml replicates it: an
/// entry of `spock_mesh_databases` names it (ADR 1296; a goatnet born on
/// goat_admin). Its tables exist only once the id console and the portal's
/// store are deployed, so join-node leaves it out of seed-and-replicate's
/// wiring (`spock_mesh_skip_databases`) and seeds and wires it among the admin
/// surfaces. A name that is not a plain database name is not read.
pub(super) fn admin_database_replicated(gv: &Path) -> Option<String> {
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
pub(super) fn founder_infra_reach_missing(repo: &Path, founder: &str) -> Option<String> {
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
pub(super) fn preflight_ca(repo: &Path, gv: &Path, ca_site: &str) -> String {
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

pub(super) fn declares_joiner(file: &Path) -> bool {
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

/// Phase 12's pattern for a value left undecided in the node's group_vars: a
/// `TBD_` before any `#` on its line. A comment that names TBD_ (the scaffold's
/// header, standup-config-preflight.py) is prose, not a value, and every
/// tutorial joiner copies it from the founder's files.
pub(super) const TBD_VALUE: &str = "'^[^#]*TBD_'";

/// The address a LAN founder's zone gives its enrolment name: the founder's
/// `lan_dns_zone` and the line for `enrol_dns` in ops/dns/<founder>/<zone>.hosts,
/// the file its render wrote and its LAN name server serves. A joiner's machine
/// is not yet a client of that name server, so phase 9 writes the name into the
/// machine's hosts file before the preflight reaches it. None for a founder
/// with no LAN zone (an internet founder's name is in public DNS).
pub(super) fn founder_enrol_address(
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
pub(super) fn refuse_off_the_goatnet(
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

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;

    /// A break-glass node runs breakglass-nodes.yml and no host baseline; that
    /// play seeds the roster and refuses an empty one, so a run that reaches it
    /// with no roster is refused before phase 1 (GB-477), as a baseline run is.
    #[test]
    fn an_empty_admin_roster_is_refused_before_the_breakglass_play() {
        let t = tempfile::tempdir().unwrap();
        let phase = |cmd: &str| Phase {
            n: 3,
            kind: "PLAY",
            label: "break-glass node".into(),
            cmd: cmd.into(),
            writes: vec![],
        };
        let none = |_: &str| None;
        let bg = [phase(
            "ansible-playbook breakglass-nodes.yml -e target=zagros_breakglass_hosts",
        )];
        let e = admin_roster_refusal(t.path(), &bg, 0, 99, &none).expect("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-477"),
            "{e}"
        );
        let key = |n: &str| {
            (n == ADMIN_ROSTER).then(|| "ssh-ed25519 AAAAC3Nza admin@example.org\n".to_string())
        };
        assert!(admin_roster_refusal(t.path(), &bg, 0, 99, &key).is_none());
        let other = [phase("ansible-playbook mesh-enroll-host.yml")];
        assert!(admin_roster_refusal(t.path(), &other, 0, 99, &none).is_none());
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
}
