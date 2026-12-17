//! `federate`: a sovereign peering declared, converged and verified — the verb
//! that replaces ops/scripts/peering-standup.sh behind the parity gate. The
//! script's phases, in its order, with its words:
//!
//!   1  GATE   preflight, fail-closed (ops/federation/standup/preflight.py)
//!   2  A      prepare what the package measures: the federation interface and
//!             the SPIRE bundle to exchange
//!   3  T      init — our half, read from the running system
//!   4  T      lint our package against the spec
//!   5  MANUAL exchange through the directory; read the key and CA fingerprint aloud
//!   6  T      compose — one agreement, one digest, no perspective
//!   7  T      verify the agreement from our side
//!   8  T      mint the peering leaf certificates from the agreement
//!   9  T      apply — render the access rules and configuration (the only writer)
//!  10  MANUAL review what apply rendered; admit the edge on our core
//!  11  A/GATE open the transport the AGREEMENT chose — or refuse when no play
//!             stands that transport up
//!  12  A      deploy the sovereign edge router and the outbound republisher
//!             (the republisher on our core host, inventory group <peering>_core)
//!  13  A      federate the SPIRE trust domains (ADR 1157 step 2)
//!  14  GATE   acceptance — carries, refuses, and round-trips
//!
//! `--dry-run` is the script's `--plan`: every phase and command, nothing run.
//! `--mock <fixture>` never executes either, with or without `--dry-run`: the
//! phases are planned and recorded against the fixture, because a worked example
//! has no hosts and a mock that ran real commands would run them on the
//! learner's machine.
//!
//! The peering must be declared in goatbuilder.yaml `peerings:` (C1: declared
//! first). An empty list declares nothing, so it refuses every name.
//!
//! Phases 3, 4, 6, 7 and 9 are the federation verbs. By default they run in
//! process, through the library `goat federate` also runs (`verbs.rs`), and the
//! plan prints them as `goatbuilder federate <verb> ...`, the words that are
//! parsed and run; the script calls `goatbuilder federate <verb>` too.
//! `FED_VERBS=goat` runs them as `goat federate <verb>` in a shell instead,
//! as before, on both avenues.

pub mod runenv;
/// `goatbuilder federate init|lint|compose|diff|verify|apply` (the six verbs).
pub mod verbs;

use std::path::Path;

pub mod backout;
pub mod ca_rotation;
pub mod ca_stages;
pub mod rotation;

use anyhow::Result;

use crate::config;

// Phase 3 measured over SSH: `goatbuilder federate init --over-ssh`, and the
// driver's phase 3 unless FED_MEASURE=here.
pub mod measure;
use crate::{Check, Report, EXIT_OK, EXIT_REFUSED};

pub mod acceptance;
mod acl_entries;
mod admit;
mod admit_leaf;
mod admit_role;
pub mod alloc;
mod confirm;
pub mod declaration;
pub mod declared;
pub mod deploy;
pub mod directory;
pub mod edge_delivery;
pub mod federation_toml;
pub mod forwarder;
pub mod handoff;
pub mod hostalloc;
pub mod hostfw;
pub mod lock;
pub mod peering_files;
pub mod probe_env;
pub mod prompt;
mod run;
pub mod site_hosts;
pub mod site_values;
pub mod state;
pub mod status;
pub mod switches;
use crate::shared::ok as row;
pub use admit::Admission;
pub use confirm::Values;
pub use run::Surface;
pub mod plan;
pub mod preflight;

#[derive(Clone, Copy)]
pub struct Options<'a> {
    pub with: &'a str,
    pub env: Option<&'a str>,
    pub r#as: Option<&'a str>,
    pub edge_group: Option<&'a str>,
    /// The working directory; default `$FED_WORK`, else /var/lib/goat-federation/<peering>.
    pub work: Option<&'a str>,
    /// A fixture directory whose flat `goatbuilder.yaml` supplies the config
    /// (its `peerings:` and environments), instead of `<repo>/ops/goatbuilder/`.
    /// The same `--mock` every other verb honors, so a worked-example peering is
    /// planned self-contained; the plan's commands still name the repository's
    /// own scripts, because a real run executes those, not the fixture's.
    pub mock: Option<&'a Path>,
    pub from: u32,
    pub to: u32,
    pub dry_run: bool,
    /// Output is the human table: a dry run then prints the plan as a plan
    /// (header, phase table, commands) instead of one row per line.
    pub table: bool,
}

struct Phase {
    n: u32,
    kind: &'static str,
    label: String,
    /// What the plan prints; a shell command, run with `bash -c` unless `verb` is set.
    cmd: String,
    /// A federation verb run in process. `cmd` is these words, printed.
    verb: Option<VerbCall>,
}

/// A federation verb run in process: the environment it runs with, and its
/// words after `goatbuilder federate`.
type VerbCall = (Vec<(String, String)>, Vec<String>);

/// Whether phases 3, 4, 6, 7 and 9 run in process (unset or `goatbuilder`, the
/// default) or spawn `goat federate` (`FED_VERBS=goat`).
fn verbs_in_process() -> bool {
    in_process_by(&env_or("FED_VERBS", String::new()))
}

/// The choice `verbs_in_process` makes, from the value of `FED_VERBS`.
fn in_process_by(fed_verbs: &str) -> bool {
    fed_verbs != "goat"
}

/// A verb's words as a shell line: the verb and each flag bare, every value
/// single-quoted, the way the script prints them.
fn shell_words(words: &[String]) -> String {
    words
        .iter()
        .enumerate()
        .map(|(i, w)| {
            if i == 0 || w.starts_with("--") {
                w.clone()
            } else {
                format!("'{w}'")
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

pub(crate) fn env_or(name: &str, default: String) -> String {
    runenv::var(name)
        .ok()
        .filter(|v| !v.is_empty())
        .unwrap_or(default)
}

/// `$(command -v goat || echo goat)`.
fn goat_bin() -> String {
    env_or("GOAT_BIN", {
        let path = runenv::var("PATH").unwrap_or_default();
        path.split(':')
            .map(|d| Path::new(d).join("goat"))
            .find(|p| p.is_file())
            .map(|p| p.display().to_string())
            .unwrap_or_else(|| "goat".to_string())
    })
}

/// Whether a value read from a file may go into a shell command as it is:
/// these commands run through `bash -c`, so anything else (a quote, `$(...)`)
/// could run as code (docs/design/goatbuilder-output.md, rule 6). A transport
/// kind or a `sovereign=key` line never needs more than this.
fn shell_safe(s: &str) -> bool {
    !s.is_empty()
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || "._:+/=-".contains(c))
}

/// The directory step (ops/federation/standup/directory.py), run inside
/// phase 5 before it stops. `None` when FED_DIRECTORY_URL is unset, or when it,
/// FED_PACKAGE_URL, FED_COUNTERPARTY_ID, FED_CA_CERT or FED_NEXT_CA_CERT holds anything but plain URL
/// characters: the values are printed into the plan and passed to the helper.
fn directory_step() -> Option<(String, Option<String>, Option<String>)> {
    let url = env_or("FED_DIRECTORY_URL", String::new());
    if url.is_empty() {
        return None;
    }
    let pkg = env_or("FED_PACKAGE_URL", String::new());
    let id = env_or("FED_COUNTERPARTY_ID", String::new());
    let ca = env_or("FED_CA_CERT", String::new());
    let next = env_or("FED_NEXT_CA_CERT", String::new());
    let plain = |s: &str| {
        s.chars()
            .all(|c| c.is_ascii_alphanumeric() || "._:/?=&%~+@-".contains(c))
    };
    if !(plain(&url) && plain(&pkg) && plain(&id) && plain(&ca) && plain(&next)) {
        return None;
    }
    Some((
        url,
        Some(pkg).filter(|v| !v.is_empty()),
        Some(id).filter(|v| !v.is_empty()),
    ))
}

/// Whether phase 5 asks the directory step for one package per counterparty
/// (`--per-counterparty`; gate row B6, ADR 1225 decision 6). On unless the
/// operator sets FED_DIRECTORY_PER_COUNTERPARTY: then the command adds no flag
/// and directory.py reads the variable itself (1, true or yes on; 0, false,
/// no or empty off; any other word refused, the step doing nothing). Off is
/// the single slot and pointer, for a directory or partner that has no
/// per-counterparty slots.
fn per_counterparty(switch: Option<std::ffi::OsString>) -> bool {
    switch.is_none()
}

fn per_counterparty_by_default() -> bool {
    per_counterparty(std::env::var_os("FED_DIRECTORY_PER_COUNTERPARTY"))
}

/// Phase 5's label and body: the script's words, and the switch the script
/// leaves off.
fn exchange(
    r: &str,
    ours: &str,
    work: &str,
    counterparty: &str,
    keyring: &str,
) -> (&'static str, String) {
    let directory_label = "exchange through the directory; read the key and CA fingerprint aloud";
    let (label, head) = if env_or("FED_NO_DIRECTORY", String::new()) == "1" {
        (
            "exchange packages by hand (FED_NO_DIRECTORY=1); read the key and CA fingerprint aloud",
            format!("No directory: FED_NO_DIRECTORY=1 is for a counterparty that can reach none.\n     Send {ours} and our CA certificate to the counterparty, with {work}/ours.spiffe-bundle if phase 2 wrote one.\n     Obtain theirs and place them at: {counterparty}\n       {work}/theirs-ca.pem\n       {work}/theirs.spiffe-bundle"),
        )
    } else {
        match directory_step() {
            Some((url, pkg, id)) => (
                directory_label,
                format!(
                    "Directory step, run before this stop (it grants nothing):\n       python3 '{r}/ops/federation/standup/directory.py' --url '{url}' --ours '{ours}'{} --their-id '{}'{}\n     It uploads our package (unless FED_PACKAGE_URL names our own host), CA and\n     SPIFFE bundle (when phase 2 wrote one), publishes our pointer, fetches\n     theirs to {counterparty}, {work}/theirs-ca.pem and\n     {work}/theirs.spiffe-bundle, checks digest, signatures and CA\n     fingerprint, and prints both verifying keys and CA fingerprints in groups\n     of four and a compatibility report. Their entry not there yet: run phase 5\n     again after they run theirs.{}",
                    pkg.map(|p| format!(" --package-url '{p}'")).unwrap_or_default(),
                    id.unwrap_or_else(|| "<unset>".to_string()),
                    if per_counterparty_by_default() { " --per-counterparty" } else { "" },
                    if per_counterparty_by_default() {
                        "\n     One package per counterparty: ours also goes to our slot for them, and\n     theirs is looked up first in their slot for us, so each of our peerings\n     keeps its own package. Until their key is in the keyring, their CA and\n     SPIFFE bundle wait beside it as <file>.unconfirmed: once both keys are\n     recorded, run phase 5 again to place them. A package that reached us only\n     through their pointer is held until it is confirmed on the call.\n     FED_DIRECTORY_PER_COUNTERPARTY=0 is the single slot and pointer alone."
                    } else {
                        ""
                    }
                ),
            ),
            None if !env_or("FED_DIRECTORY_URL", String::new()).is_empty() => (
                directory_label,
                "FED_DIRECTORY_URL, FED_PACKAGE_URL, FED_COUNTERPARTY_ID, FED_CA_CERT or\n     FED_NEXT_CA_CERT holds characters outside a plain URL; phase 1 refuses this run.".to_string(),
            ),
            None => (
                directory_label,
                "Set FED_DIRECTORY_URL, FED_COUNTERPARTY_ID and FED_SIGNING_KEY; phase 1 refuses\n     without them. The directory step then uploads our package and CA, fetches\n     theirs, and prints both keys and CA fingerprints and a compatibility report.\n     FED_NO_DIRECTORY=1 is for a counterparty that can reach no directory.".to_string(),
            ),
        }
    };
    (
        label,
        format!("{head}\n     On one call, each side reads its verifying key and CA fingerprint aloud and\n     the other reads them back: a key taken from the package it verifies proves\n     nothing. Then record BOTH parties' keys, one per line, at:\n       {keyring}\n     as   <sovereign_id>=<44 base64 characters>\n     Phase 6 passes each line to compose as --key; compose refuses (exit 20)\n     for any party whose key is not bound. After compose, read the agreement\n     digest to each other the same way."),
    )
}

/// The directory step's arguments, for a real run of phase 5. No shell: each
/// value is one argument. `confirmed` is the partner's CA set phase 5
/// confirmed (`confirm::confirmed_ca_set`), passed as `--confirmed-ca` once
/// for each, so the step places that set and no other (ADR 1242).
fn directory_args(repo: &Path, work: &str, confirmed: &[String]) -> Option<Vec<String>> {
    let (url, pkg, id) = directory_step()?;
    let mut a = vec![
        repo.join("ops/federation/standup/directory.py")
            .display()
            .to_string(),
        "--url".into(),
        url,
        "--ours".into(),
        format!("{work}/ours.canonical.json"),
    ];
    if let Some(p) = pkg {
        a.extend(["--package-url".into(), p]);
    }
    let key = env_or("FED_SIGNING_KEY", String::new());
    if !key.is_empty() {
        a.extend(["--key".into(), key]);
    }
    let ca = env_or("FED_CA_CERT", String::new());
    if !ca.is_empty() {
        a.extend(["--ca".into(), ca]);
    }
    // Our next CA's certificate, when our package announces one (ADR 1242).
    let next = env_or("FED_NEXT_CA_CERT", String::new());
    if !next.is_empty() {
        a.extend(["--next-ca".into(), next]);
    }
    a.extend([
        "--theirs".into(),
        env_or("FED_COUNTERPARTY", format!("{work}/theirs.canonical.json")),
    ]);
    if let Some(i) = id {
        a.extend(["--their-id".into(), i]);
    }
    a.extend([
        "--keyring".into(),
        env_or("FED_KEYRING", format!("{work}/keys.txt")),
        "--work".into(),
        work.to_string(),
    ]);
    if per_counterparty_by_default() {
        a.push("--per-counterparty".into());
    }
    for fp in confirmed {
        a.extend(["--confirmed-ca".into(), fp.clone()]);
    }
    Some(a)
}

fn plan(repo: &Path, o: &Options, work: &str, edge_group: &str, resume: &str) -> Vec<Phase> {
    plan_with(
        repo,
        o,
        work,
        edge_group,
        resume,
        verbs_in_process(),
        measure::driver_measures_over_ssh(),
    )
}

/// `plan`, with the choice of who runs the federation verbs made by the caller.
#[cfg(test)]
fn plan_verbs(
    repo: &Path,
    o: &Options,
    work: &str,
    edge_group: &str,
    resume: &str,
    in_process: bool,
) -> Vec<Phase> {
    plan_with(repo, o, work, edge_group, resume, in_process, false)
}

/// `plan_verbs`, and whether phase 3 measures over SSH (FED_MEASURE=ssh): then
/// phase 3 runs `goatbuilder federate init --over-ssh` in process, whoever runs
/// the other verbs, and no DOCKER_HOST is handed to it.
/// One peering play on `limit`, the command line every phase that runs a play
/// uses: the deployment's inventory and this peering's own, the run's working
/// folder, edge group and counterparty, and `extra` (`-e` words) before the play.
pub(super) fn peering_play(
    repo: &Path,
    work: &str,
    edge_group: &str,
    limit: &str,
    extra: &str,
    name: &str,
) -> String {
    let r = repo.display().to_string();
    let aws = crate::settings::aws_profile(repo);
    let counterparty = env_or("FED_COUNTERPARTY", format!("{work}/theirs.canonical.json"));
    // This peering's own inventory file (`goatbuilder federate allocate`, when
    // not every peering declares hosts:), read beside the hand-written one.
    let own_inv = format!("inventory/peering-{edge_group}.ini");
    let more_inv = if repo.join("ops/ansible").join(&own_inv).is_file() {
        format!(" -i {own_inv}")
    } else {
        String::new()
    };
    format!("cd '{r}/ops/ansible' && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws {aws} -- ../scripts/ansible-preflight.sh -i inventory/peering-edges.ini{more_inv} --limit '{limit}' -e fed_edge_group='{edge_group}' -e fed_work='{work}' -e fed_counterparty='{counterparty}'{extra} {name}")
}

fn plan_with(
    repo: &Path,
    o: &Options,
    work: &str,
    edge_group: &str,
    resume: &str,
    in_process: bool,
    measure_ssh: bool,
) -> Vec<Phase> {
    let r = repo.display().to_string();
    let goat = goat_bin();
    let signing = env_or("FED_SIGNING_KEY", String::new());
    let counterparty = env_or("FED_COUNTERPARTY", format!("{work}/theirs.canonical.json"));
    let keyring = env_or("FED_KEYRING", format!("{work}/keys.txt"));
    let ours = format!("{work}/ours.canonical.json");
    let agreement = format!("{work}/agreement.json");
    let applied = format!("{work}/applied");
    let pki = format!("{work}/pki");
    let as_arg = o.r#as.map(|a| format!(" --as '{a}'")).unwrap_or_default();
    let p = |n: u32, kind: &'static str, label: &str, cmd: String| Phase {
        n,
        kind,
        label: label.to_string(),
        cmd,
        verb: None,
    };
    // A federation verb: `goat federate <words>` in a shell, or the same words
    // run in process and printed as `goatbuilder federate <words>`.
    let t = |n: u32, label: &str, env: Vec<(String, String)>, words: Vec<String>| {
        let prefix: String = env.iter().map(|(k, v)| format!("{k}='{v}' ")).collect();
        if in_process {
            Phase {
                n,
                kind: "T",
                label: label.to_string(),
                cmd: format!("{prefix}goatbuilder federate {}", shell_words(&words)),
                verb: Some((env, words)),
            }
        } else {
            Phase {
                n,
                kind: "T",
                label: label.to_string(),
                cmd: format!("{prefix}{goat} federate {}", shell_words(&words)),
                verb: None,
            }
        }
    };
    let w = |items: &[&str]| items.iter().map(|s| s.to_string()).collect::<Vec<String>>();
    let as_words: Vec<String> = o
        .r#as
        .map(|a| vec!["--as".to_string(), a.to_string()])
        .unwrap_or_default();

    let router_host = env_or("FED_ROUTER_DOCKER_HOST", String::new());
    let init_env: Vec<(String, String)> = if router_host.is_empty() {
        Vec::new()
    } else {
        vec![("DOCKER_HOST".into(), router_host.clone())]
    };
    let mut init_words = w(&["init", "--with-transport", "--with-data"]);
    // The package version the peering selects (FED_PACKAGE_VERSION, from
    // goatbuilder.yaml `peerings: package`). v1 adds nothing, so a v1 peering's
    // command lines are the ones they were.
    let v2 = env_or("FED_PACKAGE_VERSION", String::new()) == "v2";
    if v2 {
        init_words.extend(w(&["--package-version", "v2"]));
        // While our CA's rotation is announced (ADR 1242): our next CA, which
        // goatbuilder derives from the CA rotation record.
        let next = env_or("FED_NEXT_CA_FINGERPRINT", String::new());
        if !next.is_empty() {
            init_words.extend(w(&["--next-ca-fingerprint", &next]));
        }
    }
    if !signing.is_empty() {
        init_words.extend(w(&["--signing-key", &signing]));
    }
    // The peering's generated federation.toml (FED_DECLARATION, federate/preflight.rs).
    let declaration = env_or("FED_DECLARATION", String::new());
    if !declaration.is_empty() {
        init_words.extend(w(&["--declaration", &declaration]));
    }
    init_words.extend(w(&["--out", &ours]));
    let play_on = |limit: &str, name: &str| peering_play(repo, work, edge_group, limit, "", name);
    let play = |name: &str| play_on(edge_group, name);
    // The core host the edge dials: the outbound republisher runs there, beside
    // our core router, and both of its sessions dial that router (phase 12).
    let core_group = format!("{}_core", o.with);

    let mut ev = vec![
        p(1, "GATE", "peering preflight (fail-closed)", format!("python3 '{r}/ops/federation/standup/preflight.py' '{}' --work '{work}' --edge-group '{edge_group}'{}", o.with, clock_only(work))),
        p(2, "A", "prepare what the package measures: the federation interface and the SPIRE bundle", play("peering-prepare.yml")),
        if measure_ssh {
            let words = measure::phase3_words(init_words, o.with, edge_group, runenv::var("FED_ROUTER_CONTAINER").ok().as_deref(), repo);
            Phase { n: 3, kind: "T", label: "init — our half, read from the running system".into(), cmd: format!("goatbuilder federate {}", shell_words(&words)), verb: Some((Vec::new(), words)) }
        } else {
            t(3, "init — our half, read from the running system", init_env, init_words)
        },
        t(4, "lint our package against the spec", Vec::new(), w(&["lint", &ours])),
        { let (label, body) = exchange(&r, &ours, work, &counterparty, &keyring); p(5, "MANUAL", label, body) },
    ];
    // The agreement is between us and the peering's declared partner
    // (FED_COUNTERPARTY_ID, which preflight derives from goatbuilder.yaml's
    // `with`), named to compose as --party: a package of any other party is
    // refused, even when a keyring shared by several peerings binds its key.
    // Of the keyring, the lines of those two parties become --key arguments;
    // with our id not known yet, every line does, and --party still holds
    // the agreement to the partner. A missing keyring is left for compose's
    // own refusal to name.
    let partner = runenv::var("FED_COUNTERPARTY_ID")
        .ok()
        .filter(|v| !v.is_empty())
        .unwrap_or_else(|| o.with.to_string());
    let us = o.r#as.map(String::from).or_else(|| our_id(work));
    let mut compose_words = w(&["compose", &ours, &counterparty]);
    if let Ok(text) = std::fs::read_to_string(&keyring) {
        for line in text.lines() {
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let clean: String = line.chars().filter(|c| !c.is_whitespace()).collect();
            let id = clean.split('=').next().unwrap_or_default();
            if let Some(us) = &us {
                if id != us && id != partner {
                    continue;
                }
            }
            // An unsafe line is left out: compose then refuses, naming the
            // party whose key is not bound (fail closed).
            if shell_safe(&clean) {
                compose_words.extend(w(&["--key", &clean]));
            }
        }
    }
    for party in us.iter().chain(std::iter::once(&partner)) {
        if shell_safe(party) {
            compose_words.extend(w(&["--party", party]));
        }
    }
    if v2 {
        compose_words.extend(w(&["--package-version", "v2"]));
    }
    compose_words.extend(w(&["--out", &agreement]));
    ev.push(t(
        6,
        "compose — one agreement, one digest, no perspective",
        Vec::new(),
        compose_words,
    ));
    ev.push(t(
        7,
        "verify the agreement from our side",
        Vec::new(),
        [w(&["verify", &agreement]), as_words.clone()].concat(),
    ));
    ev.push(p(
        8,
        "T",
        "mint the peering leaf certificates from the agreement",
        format!(
            "'{r}/ops/federation/standup/mint-peering-leaves.sh' '{agreement}' '{pki}'{as_arg}"
        ),
    ));
    ev.push(t(
        9,
        "apply — render the access rules and configuration",
        Vec::new(),
        [
            w(&["apply", &agreement]),
            as_words.clone(),
            w(&["--edge-group", edge_group, "--out", &applied, "--confirm"]),
        ]
        .concat(),
    ));
    ev.push(p(10, "MANUAL", "review what apply rendered, and admit the edge on our core", format!(
            "Review {applied} against the agreement. The review is the control.\n     Check {work}/theirs-ca.pem against the fingerprint `apply` printed for the\n     counterparty, then place it where goat_zenoh_edge_partner_ca_path says.\n     Splice {applied}/ops/federation/acl/<them>-fragment.json5 into our core's\n     access control with roles/goat-zenoh/files/acl-assemble.py, and give the core\n     {pki}/core.pem and its key. The core has to admit the edge before phase 12's\n     inward-link check can pass, and only this party can change this party's core.")));
    // The transport the agreement chose, read from the agreement itself.
    let transport = std::fs::read_to_string(&agreement)
        .ok()
        .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
        .and_then(|v| {
            v.get("transport")
                .and_then(|t| t.get("kind"))
                .and_then(|k| k.as_str())
                .map(String::from)
        })
        .filter(|k| shell_safe(k))
        .unwrap_or_default();
    let transport_play = match transport.as_str() {
        "wireguard" => Some("peering-wg.yml"),
        "ipsec-fips" => Some("peering-edge.yml"),
        _ => None,
    };
    match transport_play {
        Some(name) => ev.push(p(
            11,
            "A",
            &format!("open the {transport} transport"),
            play(name),
        )),
        None => {
            let shown = if transport.is_empty() {
                "unknown".to_string()
            } else {
                transport.clone()
            };
            let unreadable = if transport.is_empty() {
                "<unreadable>".to_string()
            } else {
                transport.clone()
            };
            ev.push(p(11, "GATE", &format!("open the transport — REFUSED, no play for '{shown}' (GB-553)"), format!(
                "echo \"    The agreement selected transport '{unreadable}' and this repository\";\n     echo \"    has no play that stands one up: wireguard is peering-wg.yml, ipsec-fips is peering-edge.yml.\";\n     echo \"\";\n     echo \"    Do NOT substitute the other transport: a tunnel the two parties did not\";\n     echo \"    agree is exactly the drift between what was agreed and what got deployed\";\n     echo \"    that this flow exists to prevent.\";\n     false")));
        }
    }
    // The partner CAs this peering distrusted, from the CA rotation record
    // (preflight's FED_DISTRUSTED_PARTNER_CAS): the edge leaves them out.
    let distrusted: Vec<String> = env_or("FED_DISTRUSTED_PARTNER_CAS", String::new())
        .split(',')
        .map(|f| f.trim().to_ascii_lowercase())
        .filter(|f| {
            f.len() == 71
                && f.starts_with("sha256:")
                && f[7..].chars().all(|c| c.is_ascii_hexdigit())
        })
        .collect();
    // The edge router and the republisher each owe their restart instead of
    // restarting in their own play (goat_peering_restart_together), and the
    // republisher's run, limited to the edge and our core, restarts both in
    // one task at its end: a CA stage stops the flow once, not twice. Two
    // drivers split these plays (handoff::phase_12_half), each restarting its own.
    const TOGETHER: &str = " -e goat_peering_restart_together=true";
    let distrusted_cas = if distrusted.is_empty() {
        String::new()
    } else {
        let list = distrusted
            .iter()
            .map(|f| format!("\"{f}\""))
            .collect::<Vec<_>>()
            .join(", ");
        format!(" -e '{{\"goat_zenoh_edge_distrusted_cas\": [{list}]}}'")
    };
    let edge_play = peering_play(
        repo,
        work,
        edge_group,
        edge_group,
        &format!("{distrusted_cas}{TOGETHER}"),
        "peering-zenoh-edge.yml",
    );
    let core_play = peering_play(
        repo,
        work,
        edge_group,
        &format!("{edge_group}:{core_group}"),
        TOGETHER,
        "peering-republisher.yml",
    );
    ev.push(p(
        12,
        "A",
        "deploy the sovereign edge router and the outbound republisher",
        format!("{edge_play} && {core_play}"),
    ));
    ev.push(p(
        13,
        "A",
        "federate the SPIRE trust domains (ADR 1157 step 2)",
        play("peering-spire.yml"),
    ));
    ev.push(p(
        14,
        "GATE",
        "acceptance — carries, refuses, and round-trips",
        format!(
            "{}'{r}/ops/federation/standup/acceptance.sh' '{agreement}'{as_arg}",
            bilateral_env(work)
        ),
    ));
    let _ = resume;
    ev
}

/// Phase 1 right before a derived session's phase 14 (`federate test
/// --bilateral`): the clock check alone (GB-268), because the session rests on
/// the two sides' clocks agreeing within FED_SESSION_WAIT
/// (docs/design/federation-acceptance.md §6.3). Its result goes to its own file,
/// so phase 1's full result stays as it was. Nothing when the run did not ask
/// for a derived session.
fn clock_only(work: &str) -> String {
    if runenv::var("FED_ACCEPTANCE_ATTEMPT")
        .ok()
        .filter(|v| !v.is_empty())
        .is_none()
    {
        return String::new();
    }
    format!(" --only clock --result '{work}/preflight/clock-before-acceptance.json'")
}

/// The variables phase 14 is given on a session both sides derive
/// (`federate test --bilateral`, docs/design/federation-acceptance.md §6.3):
/// the attempt, this binary as signer and verifier, and the peering's keyring,
/// the keys phase 5 bound. Nothing when the run did not ask for it.
fn bilateral_env(work: &str) -> String {
    let Some(attempt) = runenv::var("FED_ACCEPTANCE_ATTEMPT")
        .ok()
        .filter(|v| !v.is_empty())
    else {
        return String::new();
    };
    let sq = |s: &str| format!("'{}'", s.replace('\'', "'\\''"));
    let exe = std::env::current_exe()
        .map(|p| p.display().to_string())
        .unwrap_or_else(|_| "goatbuilder".into());
    let keyring = run::Paths::new(work).keyring.display().to_string();
    format!(
        "FED_ACCEPTANCE_ATTEMPT={} FED_ACCEPTANCE_SIGNER={} FED_ACCEPTANCE_VERIFIER={} FED_KEYRING={} ",
        sq(&attempt),
        sq(&format!("{exe} acceptance-result sign")),
        sq(&format!("{exe} acceptance-result verify")),
        sq(&keyring)
    )
}

/// Our sovereign id when `--as` is absent, by the same rule on both avenues
/// (ops/scripts/peering-standup.sh): `sovereign_id` of the declaration in the
/// goat context the verbs read (`federation.toml`, found as `verbs::resolve_site`
/// finds it), else `sovereign_id` of our half, `<work>/ours.canonical.json`.
/// None when neither names a well-formed id.
pub(crate) fn our_id(work: &str) -> Option<String> {
    let well_formed = |s: &String| {
        (2..=32).contains(&s.len())
            && s.starts_with(|c: char| c.is_ascii_lowercase() || c.is_ascii_digit())
            && s.chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
    };
    let declared = verbs::resolve_site(&verbs::SiteArgs::default())
        .ok()
        .and_then(|site| std::fs::read_to_string(site.declaration_path()).ok())
        .and_then(|t| toml::from_str::<toml::Value>(&t).ok())
        .and_then(|v| {
            v.get("sovereign_id")
                .and_then(|x| x.as_str())
                .map(String::from)
        })
        .filter(well_formed);
    declared.or_else(|| {
        std::fs::read_to_string(format!("{work}/ours.canonical.json"))
            .ok()
            .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
            .and_then(|v| {
                v.get("sovereign_id")
                    .and_then(|x| x.as_str())
                    .map(String::from)
            })
            .filter(well_formed)
    })
}

/// What federate's phase `n` is for, in a person's words: the plan page's step
/// column and the runner's frame read it.
fn purpose(n: u32) -> &'static str {
    match n {
        1 => "Check this site is ready to peer",
        2 => "Make the link interface and export our trust bundle",
        3 => "Build our half of the agreement from the running system",
        4 => "Check our half is valid",
        5 => "Swap halves through the directory, and read their key back",
        6 => "Combine both halves into one agreement",
        7 => "Check the agreement from our side",
        8 => "Create the certificates for this peering",
        9 => "Write the access rules and settings",
        10 => "Review what was written, and let the router onto our core",
        11 => "Open the connection the agreement chooses",
        12 => "Deploy the edge router, and the republisher on our core",
        13 => "Trust the other party's identity service",
        14 => "Test that allowed traffic passes and the rest is refused",
        _ => "",
    }
}

/// Phase 10, admitting the edge on our core. It stays a person's step in the
/// plan's rows (the script avenue has no admission command, and the parity gate
/// compares the rows), but goatbuilder runs it: `plan`, then `deploy
/// --approve-plan --approve-admission`. The page and the stop say that first.
const ADMIT_PHASE: u32 = 10;

/// How a dry run reads to a person, the way kubeadm prints its phases: a
/// header, one aligned table of phases with this checkout's path and the home
/// folder shortened, then each phase's command verbatim and unwrapped, so a
/// line pastes as the command it runs.
#[cfg(test)]
fn plan_view(
    repo: &Path,
    o: &Options,
    work: &str,
    edge_group: &str,
    phases: &[Phase],
    listed: &[crate::inputs::Input],
) -> String {
    plan_view_of(repo, o, work, edge_group, phases, listed, |n| {
        n >= o.from && n <= o.to
    })
}

/// [`plan_view`] of the phases `runs` names: a stage's own phases
/// (`federate test --bilateral` runs phase 1 and phase 14), else `--from` to `--to`.
fn plan_view_of(
    repo: &Path,
    o: &Options,
    work: &str,
    edge_group: &str,
    phases: &[Phase],
    listed: &[crate::inputs::Input],
    runs: impl Fn(u32) -> bool,
) -> String {
    let home = runenv::var("HOME").unwrap_or_default();
    // The resolved path: with `-C ../..` the literal "../../" must not be
    // stripped from paths that merely contain it.
    let repo_s = std::fs::canonicalize(repo)
        .unwrap_or_else(|_| repo.to_path_buf())
        .display()
        .to_string();
    let quoted = regex::Regex::new(r"'([A-Za-z0-9_./:@=+,~-]+)'").expect("regex");
    // A real folder name (never `.` or `..`) followed by `/../`.
    let updir = regex::Regex::new(r"(?:^|/|\s)[A-Za-z0-9_][A-Za-z0-9_.-]*/\.\./").expect("regex");
    let short = |s: &str| {
        let mut s = quoted.replace_all(s, "$1").to_string();
        s = s.replace(&format!("{repo_s}/"), "").replace(" — ", ": ");
        // a/b/../../c reads as c: fold each `dir/../` until none is left.
        while let Some(m) = updir.find(&s) {
            // keep the separator the match began with
            let keep = s[m.start()..]
                .chars()
                .next()
                .filter(|c| *c == '/' || c.is_whitespace())
                .map(String::from)
                .unwrap_or_default();
            s.replace_range(m.range(), &keep);
        }
        if home.is_empty() {
            s
        } else {
            s.replace(&home, "~")
        }
    };
    fn kind(k: &'static str) -> &'static str {
        match k {
            "T" => "tool",
            "A" => "ansible",
            "GATE" => "gate",
            "MANUAL" => "manual",
            other => other,
        }
    }
    let agreement_known = Path::new(&format!("{work}/agreement.json")).is_file();
    // The steps in plain words, for a person. The rows and -o json keep the
    // labels the parity gate compares with the script.
    let step = |ph: &Phase| {
        if ph.n == 11 && agreement_known && ph.label.contains("REFUSED, no play for '") {
            let chose = ph
                .label
                .split("no play for '")
                .nth(1)
                .and_then(|r| r.split('\'').next())
                .unwrap_or("?");
            return format!("Open the connection: refused, the agreement chose '{chose}'");
        }
        let plain = purpose(ph.n);
        if !plain.is_empty() {
            return plain.to_string();
        }
        let l = ph.label.replace(" \u{2014} ", ": ");
        let mut c = l.chars();
        c.next()
            .map(|f| f.to_uppercase().collect::<String>() + c.as_str())
            .unwrap_or_default()
    };
    let shown: Vec<&Phase> = phases.iter().filter(|p| runs(p.n)).collect();
    // The first person's step on the page, other than phase 10, which has its
    // own section below: goatbuilder runs it.
    let admit = |ph: &Phase| ph.n == ADMIT_PHASE && ph.kind == "MANUAL";
    let hand_step = shown
        .iter()
        .copied()
        .find(|p| p.kind == "MANUAL" && !admit(p));
    let color = std::io::IsTerminal::is_terminal(&std::io::stdout());
    let bold = |t: &str| {
        if color {
            format!("\x1b[1m{t}\x1b[0m")
        } else {
            t.to_string()
        }
    };
    let mut s = format!("{} federate {}\n", bold("Plan:"), o.with);
    s.push_str("Nothing has run. This only shows the steps, so there is nothing to do now.\n\n");
    s.push_str(&format!(
        "  Working folder:  {}\n  Router group:    {edge_group}\n\n",
        short(work)
    ));
    s.push_str("PHASE  TYPE     STEP\n");
    for ph in &shown {
        s.push_str(&format!("{:<6} {:<8} {}\n", ph.n, kind(ph.kind), step(ph)));
    }
    // Each phase's command as the run executes it, verbatim and unwrapped, so a
    // line can be pasted to run that phase by hand (docs/design/goatbuilder-legibility.md,
    // step 3). A manual phase is spelled out below instead.
    let runs: Vec<&&Phase> = shown.iter().filter(|p| p.kind != "MANUAL").collect();
    if !runs.is_empty() {
        s.push_str(&format!("\n{}\n", bold("What each phase runs:")));
        for ph in runs {
            s.push_str(&format!("\n{}  {}\n    {}\n", ph.n, step(ph), ph.cmd));
        }
    }
    if let Some(ph) = hand_step {
        let found = |re: &str| {
            regex::Regex::new(re)
                .ok()
                .and_then(|r| r.captures(&ph.cmd).map(|m| short(&m[1])))
        };
        let (ours, theirs, keys) = (
            found(r"Send (\S+) (?:and|to)"),
            found(r"place (?:it|them) at:\s+(\S+)"),
            found(r"line, at:\s+(\S+)"),
        );
        s.push_str(&format!(
            "\n{}\n",
            bold(&format!(
                "What a real run would leave to you, at phase {}:",
                ph.n
            ))
        ));
        match (ours, theirs, keys) {
            (Some(ours), Some(theirs), Some(keys)) => {
                let steps: [(&str, Option<&str>, &str); 4] = [
                    ("No directory: send your half and your CA certificate to the other party", Some(&ours), ""),
                    ("Get their half, CA certificate and trust bundle, and save them here", Some(&theirs), ""),
                    ("Read your key and CA fingerprint aloud on one call", None, "Each side reads the other's back. A key that arrives inside their package proves nothing."),
                    ("Save both keys here, one per line, as sovereign_id=key", Some(&keys), ""),
                ];
                for (i, (title, file, note)) in steps.iter().enumerate() {
                    s.push('\n');
                    s.push_str(&crate::output::hand_step(i + 1, title, *file, note, color));
                }
            }
            (None, None, Some(keys)) => {
                let steps: [(&str, Option<&str>, &str); 3] = [
                    ("Phase 5 exchanges your half and CA certificate with theirs through the peering directory (saltlick)", None, "It uploads yours, fetches theirs, checks both, and prints both keys and CA fingerprints and a compatibility report. It grants no access. If their entry is not there yet, run phase 5 again after they run theirs."),
                    ("Read your key and CA fingerprint aloud on one call", None, "Each side reads the other's back. A key that arrives inside their package proves nothing."),
                    ("Save both keys here, one per line, as sovereign_id=key", Some(&keys), ""),
                ];
                for (i, (title, file, note)) in steps.iter().enumerate() {
                    s.push('\n');
                    s.push_str(&crate::output::hand_step(i + 1, title, *file, note, color));
                }
            }
            // The script's words changed: show them rather than guess.
            _ => {
                for line in ph.cmd.lines() {
                    s.push_str(&crate::tutor::fill(&short(line.trim()), "  ", "    "));
                }
            }
        }
    }
    if shown.iter().any(|p| admit(p)) {
        s.push_str(&format!(
            "\n{}\n",
            bold("At phase 10, goatbuilder runs this for you:")
        ));
        s.push_str(&format!(
            "  goatbuilder federate plan {w}\n  goatbuilder federate deploy {w}\n  goatbuilder federate test {w}\n\n",
            w = o.with
        ));
        s.push_str(&crate::tutor::fill(
            "deploy asks you to approve the plan, then what our core admits, and runs phases 10 to 13. Without a terminal, add --yes and pass the plan hash with --approve-plan: deploy shows what our core admits and its digest, and stops (GB-630); run it again with --approve-admission <digest>.",
            "  ",
            "  ",
        ));
        s.push_str(&crate::tutor::fill(
            "By hand instead, the fallback: review what apply rendered, admit the edge on our core yourself (goatbuilder explain federate 10 lists the steps), then carry on with --from 11.",
            "  ",
            "  ",
        ));
    }
    if shown.iter().any(|p| p.n == 1) {
        s.push_str(&format!(
            "\n{}\n",
            bold("Phase 1 checks these before anything changes:")
        ));
        for (id, what, _) in preflight::CHECKS {
            s.push_str(&format!("  {id:<15} {what}\n"));
        }
    }
    s.push_str(&format!("\n{} -o json lists every row of the plan, and\ndocs/operations/sovereign-federation-runbook.md says what each phase proves.\n", bold("To see more:")));
    match shown.iter().find(|p| p.n == 11) {
        Some(_) if !agreement_known => {
            s.push_str("Phase 11 depends on what phase 6 agrees: wireguard and ipsec-fips each have\na play. Any other choice stops the run there.\n");
        }
        Some(ph11) if ph11.label.contains("REFUSED") => {
            s.push_str(&format!("{} the agreement chose a transport with no play. Only wireguard and\nipsec-fips have one, so a real run stops at phase 11.\n", bold("Refused:")));
        }
        _ => {}
    }
    // The same run again: everything this plan was aimed with, or a resume aims
    // the later phases at the defaults.
    let again = |from: u32| {
        let mut c = format!("goatbuilder federate {} --from {from}", o.with);
        for (flag, value) in [
            ("--env", o.env),
            ("--as", o.r#as),
            ("--edge-group", o.edge_group),
            ("--work", o.work),
        ] {
            if let Some(v) = value {
                c.push_str(&format!(" {flag} {v}"));
            }
        }
        c
    };
    // A long path takes its own line, so the command still runs as printed.
    let laid = |c: String| {
        let w = crate::tutor::shell_wrap(&c, "    ");
        match o.work.filter(|v| v.len() > 40) {
            Some(v) => w.replace(&format!("--work {v}"), &format!("--work \\\n        {v}")),
            None => w,
        }
    };
    let lines: Vec<String> = listed.iter().map(|i| short(&i.line())).collect();
    s.push_str(&crate::inputs::section(&lines, &bold));
    let manual = hand_step.map(|p| p.n);
    match manual {
        None if shown.iter().any(|p| admit(p)) => s.push_str(&format!("\n{} remove --dry-run. At phase 10, at a terminal, the run hands over to\nplan and deploy, which ask you to approve the plan and what our core admits:\n\n{}\n", bold("To run it for real:"), bold(laid(again(o.from)).trim_end()))),
        Some(n) => s.push_str(&format!("\n{} remove --dry-run. The run stops at phase {n} for you. When you\nfinish those steps, carry on with:\n\n{}\n", bold("To run it for real:"), bold(laid(again(n + 1)).trim_end()))),
        None => s.push_str(&format!("\n{}\n\n{}\n", bold("To run it for real:"), bold(laid(again(o.from)).trim_end()))),
    }
    s
}

/// A run as it has always been: recorded in the journal, nothing skipped.
#[cfg(test)]
pub fn federate(repo: &Path, o: &Options) -> Result<Report> {
    federate_with(repo, o, &mut Surface::default())
}

/// The configuration file a run reads: `--mock <dir>`'s flat
/// `<dir>/goatbuilder.yaml`, else the repository's own.
/// The refusal of a rotation of a two-driver peering's key (GB-267).
pub(super) fn rotation_not_built(with: &str) -> anyhow::Error {
    goat_errors::coded(handoff::NOT_BUILT, format!("rotating a key of a two-driver peering (drivers: two) is not built: its run reaches the edge after phase 11, where a leaf the edge made needs a new request from the edge driver, or it carries the rotation into phase 11's play on the edge, which the hand-off's command does not (docs/design/federation-two-drivers.md). Refused before this run acted: nothing ran and no rotation was recorded. Run the rotation with one driver for now: remove drivers: two from {with}'s peerings: entry, from a machine that reaches both the edge host and the core host")).into()
}

/// Whether `o.with`'s declared peering has two drivers, read from the config
/// the run reads; false when the config or the peering cannot be read (the run
/// refuses those itself).
pub(super) fn declares_two_drivers(repo: &Path, o: &Options) -> bool {
    config::load(&config_path(repo, o)).is_ok_and(|cfg| {
        cfg.peerings
            .iter()
            .find(|p| p.with == o.with && o.env.map(|e| p.environment == e).unwrap_or(true))
            .is_some_and(|p| handoff::two(p.drivers.as_deref()))
    })
}

pub(super) fn config_path(repo: &Path, o: &Options) -> std::path::PathBuf {
    match o.mock {
        Some(m) => m.join("goatbuilder.yaml"),
        None => repo.join("ops/goatbuilder/goatbuilder.yaml"),
    }
}

/// GB-267 for a two-driver peering whose run (`runs(n)`) would reach a phase
/// after 3 that needs the edge (federate/handoff.rs), or would run phase 3
/// measured on this machine (FED_MEASURE=here), which has no halves. A
/// peering that is not declared is left to C1.
fn refuse_two_drivers(cfg: &config::Config, o: &Options, runs: impl Fn(u32) -> bool) -> Result<()> {
    let two = cfg
        .peerings
        .iter()
        .find(|p| p.with == o.with && o.env.map(|e| p.environment == e).unwrap_or(true))
        .is_some_and(|p| handoff::two(p.drivers.as_deref()));
    if !two {
        return Ok(());
    }
    // A run whose first phase that needs the edge is 3; a run from 1 or 2
    // stops at that phase's hand-off before it reaches 3.
    if handoff::first_edge_phase(&runs) == Some(3) && !measure::driver_measures_over_ssh() {
        return Err(goat_errors::coded(
            handoff::NOT_BUILT,
            format!("{}. Refused before this run acted: nothing of phase 3 ran, and no phase before it in this run. {}", handoff::MEASURED_HERE, handoff::MEASURED_HERE_FIX),
        )
        .into());
    }
    match handoff::refused_before_running(runs) {
        Some(e) => Err(e),
        None => Ok(()),
    }
}

/// The same refusal for a stage that acts before its run starts (deploy
/// approves its plan first), over the phases it will run.
pub(crate) fn refuse_two_drivers_before(
    repo: &Path,
    o: &Options,
    runs: impl Fn(u32) -> bool,
) -> Result<()> {
    refuse_two_drivers(&config::load(&config_path(repo, o))?, o, runs)
}

/// The edge group a run deploys the peering's edge half to: `--edge-group`,
/// else `<partner>_edge`. One place, so a check made before the run (the
/// carrier rotation's forwarder switch) reads the group the run deploys to.
pub(super) fn run_edge_group(o: &Options) -> String {
    o.edge_group
        .map(String::from)
        .unwrap_or_else(|| format!("{}_edge", o.with))
}

/// A run with what the caller asked for beyond the phases (run.rs). A real
/// run holds the peering's lock and is recorded in `<work>/state.json`.
pub fn federate_with(repo: &Path, o: &Options, s: &mut Surface) -> Result<Report> {
    // `goatbuilder federate allocate`: the per-peering values and files (a reserved word, never a partner).
    if o.with == "allocate" {
        return peering_files::run(repo, o);
    }
    // An unknown FED_VERBS is refused, as the script refuses it, so a typo
    // cannot pick a different path on each avenue.
    let fed_verbs = env_or("FED_VERBS", String::new());
    if !matches!(fed_verbs.as_str(), "" | "goat" | "goatbuilder") {
        return Err(goat_errors::coded(
            "GB-240",
            format!("FED_VERBS is goat or goatbuilder, not '{fed_verbs}'"),
        )
        .into());
    }
    // `--mock <dir>` reads the flat `<dir>/goatbuilder.yaml`, the same fixture
    // shape standup opens; without it, the repository's own config.
    let cfg_path = config_path(repo, o);
    let cfg = config::load(&cfg_path)?;
    measure::check_driver_measure()?;
    if let Some(env) = o.env {
        if !cfg.environments.iter().any(|e| e.name == env) {
            return Err(goat_errors::coded(
                "GB-241",
                format!(
                    "unknown environment \"{env}\"; declared: {:?}",
                    cfg.environments
                        .iter()
                        .map(|e| e.name.as_str())
                        .collect::<Vec<_>>()
                ),
            )
            .into());
        }
    }
    // C1: an empty list declares nothing, so it refuses every name. It used to pass
    // every name, which made the check vacuous on the one config that declares no
    // peering: the repository's own.
    if !cfg
        .peerings
        .iter()
        .any(|p| p.with == o.with && o.env.map(|e| p.environment == e).unwrap_or(true))
    {
        let declared = cfg
            .peerings
            .iter()
            .map(|p| format!("{} on {}", p.with, p.environment))
            .collect::<Vec<_>>()
            .join(", ");
        return Err(goat_errors::coded("GB-149", format!("peering '{}' is not declared in {} peerings: (declared: {}) — declare it first (C1)", o.with, cfg_path.display(), if declared.is_empty() { "none" } else { &declared })).into());
    }
    // Two drivers: a run that would reach a phase after 2 needing the edge is
    // refused here, before a deploy's lock, live recheck or admission acts.
    refuse_two_drivers(&cfg, o, |n| s.runs(n, o.from, o.to))?;
    // A rotation of a two-driver peering: its runs reach the edge after phase
    // 11 (the leaves, made on the edge, need new requests from it), or carry
    // the rotation into phase 11's play on the edge (ipsec-leaf, ipsec-ca),
    // which the hand-off's command does not: not built. Refused before it acts.
    if s.rotate_leaves
        || s.rotate_carrier.is_some()
        || s.rotate_transport.is_some()
        || s.rotate_ipsec.is_some()
    {
        let two = cfg
            .peerings
            .iter()
            .find(|p| p.with == o.with && o.env.map(|e| p.environment == e).unwrap_or(true))
            .is_some_and(|p| handoff::two(p.drivers.as_deref()));
        if two {
            return Err(rotation_not_built(o.with));
        }
    }
    // THE PROFILE DIRECTORY, resolved once for this run, so preflight and every
    // `goat` call below agree (a run under sudo reads the invoking user's HOME).
    // Kept in the run's environment (runenv), never the process's.
    if runenv::var("GOAT_PROFILE_DIR")
        .map(|v| v.is_empty())
        .unwrap_or(true)
    {
        let home = runenv::var("HOME").unwrap_or_default();
        let dir = if is_root() {
            "/root/.goat".to_string()
        } else {
            format!("{home}/.goat")
        };
        runenv::set("GOAT_PROFILE_DIR", dir);
    }
    // A peering's offer: may narrow federation.toml's release sets, never widen them.
    if o.mock.is_none() {
        declaration::driver_check(&cfg, o.with, o.env, repo)?;
    }
    let work = work_dir(o);
    // Phases 7, 8, 9 and 14 always name our party: without --as, our
    // sovereign id from the declaration, as the help says, else from our
    // half. Mint and acceptance otherwise take the agreement's first party,
    // which is us only when we sort first. A mock plans the same commands
    // the script avenue prints, so it reads them too.
    let our = if o.r#as.is_none() {
        our_id(&work)
    } else {
        None
    };
    let with_us;
    let o = if our.is_some() {
        with_us = Options {
            r#as: our.as_deref(),
            ..*o
        };
        &with_us
    } else {
        o
    };
    let edge_group = run_edge_group(o);
    let resume = format!(
        "goatbuilder federate {}{}",
        o.with,
        o.env.map(|e| format!(" --env {e}")).unwrap_or_default()
    );
    // Once `goatbuilder federate allocate` has recorded this peering, the run must use its values.
    peering_files::driver_agrees(
        &cfg,
        cfg_path.parent().unwrap_or(repo),
        o,
        &work,
        &edge_group,
    )?;
    let executes = !o.dry_run && o.mock.is_none();
    // A deploy takes the peering's lock and runs the planner's live recheck
    // first, before the phase-1 inputs are exported below.
    let mut prelude = None;
    if executes {
        if let Some(plan) = &s.plan {
            prelude = Some(run::Prelude::deploy(o.with, &work, plan, o.from, o.to)?);
        }
    }
    // Phase 1's inputs, derived from the deployment (federate/preflight.rs). A
    // real run exports each one the operator has not set, before the plan reads
    // them; a dry run lists them and changes no command (the parity gate).
    let peering = cfg
        .peerings
        .iter()
        .find(|p| p.with == o.with && o.env.map(|e| p.environment == e).unwrap_or(true))
        .expect("C1 found it");
    // With what goatbuilder.yaml itself declares for the run merged in (federate/declared.rs).
    let inputs = preflight::derive_inputs(repo, &cfg, peering, &work, &edge_group, None);
    // Every value the run uses, with its source (gate row F2), read before the
    // phase-1 exports below change the environment: the run record carries it,
    // and a dry run prints it. A secret by its source only.
    let listed = crate::inputs::federate::inputs(repo, o, &|k: &str| runenv::var(k).ok());
    if let Ok(l) = &listed {
        crate::inputs::record(l);
    }
    // `drivers: two`: an edge driver and a controller (federate/handoff.rs).
    let two_drivers = handoff::two(peering.drivers.as_deref());
    if s.edge.is_some() && !two_drivers {
        return Err(goat_errors::coded("GB-189", format!("--side edge is the edge driver's run of a peering declared with two drivers (drivers: two); peering {} declares one, so run it without --side edge", o.with)).into());
    }
    let mut handed: Option<serde_json::Value> = None;
    if executes {
        preflight::export(&inputs);
        // Phase 14 reads our core and edge declarations by group
        // (acceptance_surfaces.py): the edge group this run uses, whatever the
        // environment held, so --edge-group is never typed a second time.
        runenv::set("FED_EDGE_GROUP", &edge_group);
        // The checkout is judged once, as standup judges it, and every play is
        // judged against that commit: a checkout at this goatbuilder's release
        // tag is current with its release, not behind main (contract C3).
        if let Some(trunk) = crate::fresh::trunk_for_plays(repo) {
            runenv::set(crate::fresh::TRUNK_ENV, trunk);
        }
    }
    let mut phases = plan(repo, o, &work, &edge_group, &resume);
    // A peering a forwarder relays: the forwarder runs inside phase 2 (federate/forwarder.rs).
    forwarder::splice(
        &mut phases,
        &cfg,
        cfg_path.parent().unwrap_or(repo),
        o,
        &edge_group,
    )?;
    if s.rotate_leaves {
        rotation::leaves(&mut phases);
    }
    if let Some(c) = &s.rotate_carrier {
        rotation::carrier(&mut phases, c, o.with);
    }
    if let Some(t) = &s.rotate_transport {
        rotation::transport(&mut phases, t)?;
    }
    if let Some(i) = &s.rotate_ipsec {
        rotation::ipsec(&mut phases, i)?;
    }
    let banner_mode = if o.dry_run {
        "(DRY RUN — nothing executes)"
    } else if o.mock.is_some() {
        "(MOCK — nothing executes)"
    } else {
        ""
    };
    let mut checks = vec![row(
        "banner",
        format!(
            "federate: peering={}  work={work}  edge-group={edge_group}  {banner_mode}",
            o.with
        ),
    )];
    // A plan or a mock runs nothing, and that includes making its working
    // directory -- on a real operator's machine this is /var/lib/goat-federation.
    if executes {
        let _ = std::fs::create_dir_all(format!("{work}/pki"));
    }
    let mut run = None;
    if executes {
        let (r, rows) = run::Run::begin(o.with, &work, &phases, o.from, o.to, s, prelude.take())?;
        checks.extend(rows);
        run = Some(r);
    }
    let mut exit = EXIT_OK;
    let mut stopped = false;
    // A peering confirmed by a build that did not record the partner's package:
    // the package held now is recorded as the confirmed one, as a migration
    // (ADR 1229), before any phase, so the checks below hold for it too. A held
    // package that cannot be read stops the run (GB-310).
    let mut migration_stopped = false;
    if let Some(r) = run.as_mut() {
        let id = r.id.clone();
        if let Some(step) = confirm::migrate(&r.paths, &mut r.state, &id) {
            checks.extend(step.rows);
            match step.verdict {
                confirm::Verdict::Continue => {
                    let _ = r.state.save(Path::new(&work));
                }
                confirm::Verdict::Stop(_) | confirm::Verdict::Fail(_) => {
                    exit = EXIT_REFUSED;
                    migration_stopped = true;
                }
            }
        }
    }
    // `rotate <partner> transport`: our package changes (the new WireGuard key),
    // so phases 5 and 6 run again with nothing on our side to decide when the
    // keys and the agreement are as confirmed (see phase 5 and 6 below).
    let transport_rotation = s.rotate_transport.is_some();
    // Phase 5 confirmed in this run writes the keyring phase 6 reads: the
    // phases after it are planned again from what is there now.
    let mut replanned: Option<Vec<Phase>> = None;
    let mut incoming_named = false;
    let mut at_end: Option<Check> = None;
    for planned in &phases {
        if migration_stopped {
            break;
        }
        let ph = replanned
            .as_ref()
            .and_then(|v| v.iter().find(|p| p.n == planned.n))
            .unwrap_or(planned);
        if !s.runs(ph.n, o.from, o.to) {
            continue;
        }
        // Before each phase after 5 this run reaches, run or skipped: the
        // partner's package on disk is the one the last confirmation names. A
        // phase in between (compose, a play) could have replaced it.
        // A package of the partner's waiting unconfirmed is named once, by the
        // first phase from 5 this run reaches, when nothing in the run asks
        // about it (phase 5 with values asks, confirm::incoming).
        if ph.n >= 5 && !incoming_named && !s.values.active() {
            if let Some(d) = run
                .as_ref()
                .and_then(|r| confirm::incoming_waiting(&r.paths, &r.state))
            {
                checks.push(Check {
                    name: "warn".into(),
                    ok: true,
                    detail: format!("WARN: {d}"),
                    fix: None,
                });
            }
            incoming_named = true;
        }
        if ph.n > 5 {
            if let Some(r) = run.as_mut() {
                if let Some(step) = confirm::compose_guard(&r.paths, &r.state, ph.n) {
                    checks.extend(step.rows);
                    if let confirm::Verdict::Fail(d) | confirm::Verdict::Stop(d) = step.verdict {
                        r.end(ph, state::Outcome::Failed, &d);
                    }
                    exit = EXIT_REFUSED;
                    break;
                }
            }
        }
        if let Some(r) = run.as_mut().filter(|r| r.skips(ph)) {
            let skipped = r.skipped(ph);
            crate::runner::phase(&ph.n.to_string(), &ph.label, purpose(ph.n));
            crate::runner::skipped(&skipped.detail);
            checks.push(skipped);
            continue;
        }
        checks.push(row(
            "phase",
            format!("=== Phase {} [{}] {} ===", ph.n, ph.kind, ph.label),
        ));
        // The row goes to -o json and the tutor's log: phase 3's DOCKER_HOST
        // (FED_ROUTER_DOCKER_HOST) is shown without its userinfo there.
        checks.push(row("cmd", crate::inputs::redact_userinfo(&ph.cmd)));
        if o.dry_run {
            continue;
        }
        // The commands that follow are this phase's: the runner frames and
        // records them under it (crates/goatbuilder/src/runner.rs).
        crate::runner::phase(&ph.n.to_string(), &ph.label, purpose(ph.n));
        // A mock has no hosts. Recording the phase is the whole of what it does.
        if !executes {
            checks.push(row(
                "mock",
                format!("phase {} recorded against the fixture; not executed", ph.n),
            ));
            continue;
        }
        if let Some(r) = run.as_mut() {
            r.start(ph);
            if let Some(c) = r.guard(ph) {
                let d = c.detail.clone();
                checks.push(c);
                r.end(ph, state::Outcome::Failed, &d);
                exit = EXIT_REFUSED;
                break;
            }
        }
        // Phase 12 from a driver that is not the edge host: the files phase 8
        // wrote in <work>/pki here reach the edge only through the role's install
        // (federate/edge_delivery.rs, GB-275); with the install on, the generated
        // files must not still name <work>/pki (GB-628).
        if ph.n == 12 && executes {
            if let Some(d) = edge_delivery::check(repo, &edge_group, &work) {
                let fix = if d.starts_with("GB-628") {
                    format!("run goatbuilder federate allocate again, then goatbuilder federate plan, then resume: {resume} --from 12")
                } else {
                    format!("set goat_zenoh_edge_install_certs: true in ops/ansible/group_vars/{edge_group}/certs.yml (or under group_vars/peering_edges/ or group_vars/all/), run goatbuilder federate allocate when the deployment is rendered, then resume: {resume} --from 12")
                };
                checks.push(Check {
                    name: "failed".into(),
                    ok: false,
                    detail: d.clone(),
                    fix: Some(fix),
                });
                if let Some(r) = run.as_mut() {
                    r.end(ph, state::Outcome::Failed, &d);
                }
                exit = EXIT_REFUSED;
                break;
            }
        }
        // Phase 14 in a bilateral session: our own probe launcher and the values
        // it reads, from what phases 6 to 12 wrote, or GB-623 before
        // acceptance.sh starts (federate/probe_env.rs). Two drivers split phase
        // 14 for a drill's probes, which acceptance.sh keeps apart from these.
        if ph.n == 14 && executes && !two_drivers {
            if let Some(d) = probe_env::before_phase_14(repo, peering, &work, &edge_group, o.r#as) {
                checks.push(Check {
                    name: "failed".into(),
                    ok: false,
                    detail: d.clone(),
                    fix: Some(format!(
                        "set each value named, then resume: {resume} --from 14"
                    )),
                });
                if let Some(r) = run.as_mut() {
                    r.end(ph, state::Outcome::Failed, &d);
                }
                exit = EXIT_REFUSED;
                break;
            }
        }
        // Two drivers: a phase whose edge result was imported runs its core
        // half here, against that result (federate/handoff.rs).
        let mut core_cmd: Option<String> = None;
        // Phase 12's core half checks our core again first ([`handoff::phase_12_core_again`]).
        let mut core_again_12 = false;
        // The edge key record a two-driver phase 8 signs into; journaled once it passes.
        let mut signed_record: Option<(std::path::PathBuf, std::path::PathBuf)> = None;
        let mut edge_result: Option<serde_json::Value> = None;
        // Phase 3's halves run in process with their own words (`init
        // --over-ssh ... --side core|edge`), their report on stderr.
        let mut half: Option<HalfWords> = None;
        if two_drivers && s.edge.is_none() && handoff::core_half_built(ph.n) {
            let mut imported = run.as_ref().and_then(|r| handoff::imported(&r.state, ph.n));
            // Phases 12's, 13's and 14's imports are used only for the stop
            // they were imported for; otherwise a new hand-off is made below,
            // bound to what is here now.
            if let (12..=14, Some((file, bound)), Some(r)) = (ph.n, imported.as_ref(), run.as_ref())
            {
                let why = match handoff::check_imported(Path::new(&work), ph.n, file, bound) {
                    Ok(doc) if ph.n == 12 => handoff::phase_12_current(
                        &doc,
                        &r.state,
                        Path::new(&work),
                        repo,
                        &edge_group,
                    )
                    .err(),
                    Ok(doc) if ph.n == 13 => handoff::phase_13_current(
                        &doc,
                        &r.state,
                        Path::new(&work),
                        repo,
                        &edge_group,
                    )
                    .err(),
                    Ok(_) => {
                        handoff::phase_14_current(file, bound, &r.state, Path::new(&work), repo)
                            .err()
                    }
                    Err(c) => Some(c.detail),
                };
                if let Some(why) = why {
                    checks.push(row("handoff", format!("phase {}'s edge result imported at {bound} is not used: {why}; a new hand-off is made", ph.n)));
                    imported = None;
                }
            }
            if let Some((file, bound)) = imported {
                match handoff::check_imported(Path::new(&work), ph.n, &file, &bound) {
                    // Measured here, phase 3 has no core half: refused below.
                    Ok(_) if ph.n == 3 && ph.verb.is_none() => {}
                    Ok(_) if ph.n == 3 => {
                        let Some((env, words)) = &ph.verb else {
                            unreachable!("checked above")
                        };
                        let mut words = words.clone();
                        words.extend([
                            "--side".to_string(),
                            "core".into(),
                            "--edge-half".into(),
                            Path::new(&work).join(&file).display().to_string(),
                            "--edge-half-sha256".into(),
                            bound.trim_start_matches("sha256:").to_string(),
                        ]);
                        checks.push(row(
                            "handoff",
                            format!(
                                "phase 3's edge half, imported at {bound}: its core half runs here"
                            ),
                        ));
                        half = Some((env.clone(), words));
                    }
                    // Phase 12's core half: our core checked again against the
                    // record the stop carried, then the republisher on our core
                    // alone, after the edge router was read to run what is
                    // carried from here (phase_12_current, above).
                    Ok(_) if ph.n == 12 => match handoff::phase_12_core_again(
                        &ph.cmd,
                        &std::path::absolute(&work)
                            .unwrap_or_else(|_| Path::new(&work).to_path_buf()),
                    ) {
                        Some(c) => {
                            checks.push(row("handoff", format!("phase 12's edge router, imported at {bound}: every edge host runs it with the certificates carried from here; its core half runs here: the checks against our core again, compared with the record the stop carried, then the republisher on our core")));
                            core_cmd = Some(c);
                            core_again_12 = true;
                        }
                        None => {
                            let refusal = handoff::phase_12_not_built();
                            let d = refusal.detail.clone();
                            checks.push(refusal);
                            if let Some(r) = run.as_mut() {
                                r.end(ph, state::Outcome::Failed, &d);
                            }
                            exit = EXIT_REFUSED;
                            break;
                        }
                    },
                    // Phase 13's core half: the tasks on our SPIRE server
                    // host alone, told where the edge listens for our server.
                    Ok(edge) if ph.n == 13 => {
                        let refusal = match handoff::phase_13_edge_result(&edge, o.with) {
                            Err(why) => Some(Check { name: "handoff".into(), ok: false, detail: format!("{}: phase 13's imported edge result, imported at {bound}, does not hold: {why}; phase 13's core half did not run", handoff::WAITING), fix: Some(format!("run the edge driver's phase 13 again: goatbuilder federate {} --from 13", o.with)) }),
                            Ok(listen) => match handoff::phase_13_half(&ph.cmd, handoff::Half13::Core(listen)) {
                                Some(c) => {
                                    let at = listen.map(|l| format!("the edge's forwards listen for our SPIRE server on {l}")).unwrap_or_else(|| "SPIRE is off on the edge".into());
                                    checks.push(row("handoff", format!("phase 13's edge half, imported at {bound}: {at}; its core half (the tasks on our SPIRE server host) runs here")));
                                    core_cmd = Some(c);
                                    None
                                }
                                None => Some(handoff::phase_13_not_built()),
                            },
                        };
                        if let Some(refusal) = refusal {
                            let d = refusal.detail.clone();
                            checks.push(refusal);
                            if let Some(r) = run.as_mut() {
                                r.end(ph, state::Outcome::Failed, &d);
                            }
                            exit = EXIT_REFUSED;
                            break;
                        }
                    }
                    // Phase 14 after the hand-off: decided from the edge's
                    // lines for the ids this machine fired; nothing fires again.
                    Ok(_) if ph.n == 14 => {
                        checks.push(row("handoff", format!("phase 14's edge lines, imported at {bound}: the checks that read our edge's trace are decided here from them; no probe fires again")));
                        core_cmd = Some(handoff::phase_14_core(
                            &ph.cmd,
                            Some(&Path::new(&work).join(&file)),
                        ));
                    }
                    // Phase 2's core half: its play with the core half named,
                    // the SPIRE bundle export, which never reaches the edge.
                    Ok(_) if ph.n == 2 => {
                        match handoff::phase_2_half(&ph.cmd, o.with, "core", None) {
                            Ok(c) => {
                                checks.push(row("handoff", format!("phase 2's edge half, imported at {bound}: its core half (the SPIRE bundle export) runs here")));
                                core_cmd = Some(c);
                            }
                            Err(why) => {
                                let refusal = handoff::phase_2_no_halves(why, &ph.cmd);
                                let d = refusal.detail.clone();
                                checks.push(refusal);
                                if let Some(r) = run.as_mut() {
                                    r.end(ph, state::Outcome::Failed, &d);
                                }
                                exit = EXIT_REFUSED;
                                break;
                            }
                        }
                    }
                    Ok(edge) => {
                        let problems = handoff::phase_1_edge_problems(&edge);
                        if !problems.is_empty() {
                            let d = format!("phase 1's edge checks, imported from the edge driver, are not ready: {}; phase 1's core half did not run", problems.join("; "));
                            checks.push(Check { name: "failed".into(), ok: false, detail: d.clone(), fix: Some(format!("fix what the edge checks name, run the edge driver's phase 1 again, import its new result, then goatbuilder federate {} --from 1", o.with)) });
                            if let Some(r) = run.as_mut() {
                                r.end(ph, state::Outcome::Failed, &d);
                            }
                            exit = EXIT_REFUSED;
                            break;
                        }
                        checks.push(row("handoff", format!("phase {}'s edge result, imported at {bound}: its core half runs here", ph.n)));
                        core_cmd = Some(format!("{} --side core", ph.cmd));
                        edge_result = Some(edge);
                    }
                    Err(stop) => {
                        let d = stop.detail.clone();
                        checks.push(stop);
                        if let Some(r) = run.as_mut() {
                            r.end(ph, state::Outcome::Stopped, &d);
                        }
                        stopped = true;
                        break;
                    }
                }
            }
        }
        // Two drivers: a phase that needs the edge stops here, before acting,
        // and hands it to the edge driver (docs/design/federation-two-drivers.md).
        // The edge driver's run: its phase's edge half, writing the result
        // the way back names (federate/handoff.rs).
        // Phase 8 of a two-driver peering signs the edge's two certificate
        // requests, imported in phase 2; their keys stay on the edge. The record
        // of every edge key signed for the peering is kept beside our CA's state,
        // outside <work>, so a reused key is refused even after <work> is gone;
        // a peering's edge_key_record: moves it, never into <work>. Once phase 8
        // has signed, the journal names the record, and a missing one is refused
        // rather than started fresh.
        if two_drivers && s.edge.is_none() && ph.n == 8 {
            if let Some(r) = run.as_ref() {
                let default = Path::new(&crate::settings::state_dir_abs(repo)).join(format!(
                    "{}-ca/{}-edge-leaf-keys.json",
                    peering.site, o.with
                ));
                let marker = handoff::key_record_marker(&default);
                let record = handoff::marked_record(&marker).and_then(|marked| {
                    let record = handoff::key_record(
                        peering.edge_key_record.as_deref(),
                        default.clone(),
                        Path::new(&work),
                    )?;
                    handoff::key_record_expected(
                        (!r.state.edge_key_record.is_empty())
                            .then(|| handoff::Marked {
                                record: r.state.edge_key_record.clone(),
                                len: r.state.edge_key_record_len,
                                sha256: (!r.state.edge_key_record_sha256.is_empty())
                                    .then(|| r.state.edge_key_record_sha256.clone()),
                            })
                            .as_ref(),
                        marked.as_ref(),
                        &record,
                    )
                    .map(|()| record)
                });
                match record.and_then(|record| {
                    handoff::phase_8_requests(Path::new(&work), &r.state, &record)
                        .map(|flags| (flags, record))
                }) {
                    Ok((flags, record)) => {
                        signed_record = Some((record, marker));
                        checks.push(row("handoff", "phase 8 signs the edge's two certificate requests, imported in phase 2; their keys stay on the edge".into()));
                        core_cmd = Some(format!("{}{flags}", ph.cmd));
                    }
                    Err(refusal) => {
                        let d = refusal.detail.clone();
                        checks.push(refusal);
                        if let Some(r) = run.as_mut() {
                            r.end(ph, state::Outcome::Failed, &d);
                        }
                        exit = EXIT_REFUSED;
                        break;
                    }
                }
            }
        }
        // The edge's two leaf names, as phase 8 derives them from the agreement:
        // us from --as, them as the plan names the partner.
        let them = runenv::var("FED_COUNTERPARTY_ID")
            .ok()
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| o.with.to_string());
        let edge_cns = handoff::edge_leaf_cns(o.r#as.unwrap_or_default(), &them);
        let mut edge_cmd: Option<String> = None;
        if let Some(e) = &s.edge {
            if let Some(dir) = e.result.parent() {
                std::fs::create_dir_all(dir).map_err(|e| {
                    goat_errors::coded(
                        "GB-184",
                        format!(
                            "cannot create the working folder {} for the edge result: {e}",
                            dir.display()
                        ),
                    )
                })?;
            }
            // A play that writes nothing must not leave an earlier run's
            // result to be confirmed: the old one goes first, or nothing runs.
            match std::fs::remove_file(&e.result) {
                Err(err) if err.kind() != std::io::ErrorKind::NotFound => {
                    return Err(goat_errors::coded("GB-184", format!("cannot remove the earlier edge result {} before phase {} runs ({err}); nothing ran on the edge: remove it, then run the same command again", e.result.display(), ph.n)).into());
                }
                _ => {}
            }
            match &ph.verb {
                Some((env, words)) if ph.n == 3 => {
                    let mut env = env.clone();
                    env.push((measure::PHASE3_IN_RUN.to_string(), "1".to_string()));
                    let mut words = words.clone();
                    words.extend([
                        "--side".to_string(),
                        "edge".into(),
                        "--half-out".into(),
                        e.result.display().to_string(),
                    ]);
                    half = Some((env, words));
                }
                _ if ph.n == 2 && o.r#as.is_none() => {
                    return Err(goat_errors::coded("GB-189", format!("--side edge --from 2: the edge's key requests are named with our sovereign id, and this run has none: give --as <our sovereign id>, as the controller's hand-off names it (goatbuilder federate {} --as <us> --side edge --from 2 --to 2 ...). Nothing ran on the edge", o.with)).into());
                }
                _ if ph.n == 2 => match handoff::phase_2_half(
                    &ph.cmd,
                    o.with,
                    "edge",
                    Some((&e.result, &edge_cns.0, &edge_cns.1)),
                ) {
                    Ok(c) => edge_cmd = Some(c),
                    Err(why) => {
                        let refusal = handoff::phase_2_no_halves(why, &ph.cmd);
                        let d = refusal.detail.clone();
                        checks.push(refusal);
                        if let Some(r) = run.as_mut() {
                            r.end(ph, state::Outcome::Failed, &d);
                        }
                        exit = EXIT_REFUSED;
                        break;
                    }
                },
                // Phase 11: the transport play, writing what the interface
                // holds; the partner's package is the one carried here.
                _ if ph.n == 11 => match handoff::phase_11_half(
                    &ph.cmd,
                    o.with,
                    Some((&e.result, &Path::new(&work).join("theirs.canonical.json"))),
                ) {
                    Some(c) => edge_cmd = Some(c),
                    None => {
                        let refusal = handoff::phase_11_not_built(&ph.cmd);
                        let d = refusal.detail.clone();
                        checks.push(refusal);
                        if let Some(r) = run.as_mut() {
                            r.end(ph, state::Outcome::Failed, &d);
                        }
                        exit = EXIT_REFUSED;
                        break;
                    }
                },
                // Phase 12: the edge router play alone, told the edge holds its
                // own keys, writing what each edge host's router runs with.
                _ if ph.n == 12 => match handoff::phase_12_core_checked(
                    &std::path::absolute(&work).unwrap_or_else(|_| Path::new(&work).to_path_buf()),
                )
                .map(|checked| {
                    handoff::phase_12_half(
                        &ph.cmd,
                        handoff::Half12::Edge(&e.result, o.with, &checked),
                    )
                }) {
                    Ok(Some(c)) => edge_cmd = Some(c),
                    Err(why) => {
                        let refusal = Check { name: "handoff".into(), ok: false, detail: format!("{}: phase 12's edge run reads the grant the controller's core checks checked from the record carried, and {why}; nothing of phase 12 ran", handoff::NOT_THE_CONTROLLERS), fix: Some(format!("copy the hand-off's carried files from the controller as printed, then run its command again: goatbuilder federate {} --side edge --from 12 ...", o.with)) };
                        let d = refusal.detail.clone();
                        checks.push(refusal);
                        if let Some(r) = run.as_mut() {
                            r.end(ph, state::Outcome::Failed, &d);
                        }
                        exit = EXIT_REFUSED;
                        break;
                    }
                    Ok(None) => {
                        let refusal = handoff::phase_12_not_built();
                        let d = refusal.detail.clone();
                        checks.push(refusal);
                        if let Some(r) = run.as_mut() {
                            r.end(ph, state::Outcome::Failed, &d);
                        }
                        exit = EXIT_REFUSED;
                        break;
                    }
                },
                // Phase 13: the SPIRE play's edge half alone, the forwards on
                // the edge, writing what they hold.
                _ if ph.n == 13 => {
                    match handoff::phase_13_half(&ph.cmd, handoff::Half13::Edge(&e.result, o.with))
                    {
                        Some(c) => edge_cmd = Some(c),
                        None => {
                            let refusal = handoff::phase_13_not_built();
                            let d = refusal.detail.clone();
                            checks.push(refusal);
                            if let Some(r) = run.as_mut() {
                                r.end(ph, state::Outcome::Failed, &d);
                            }
                            exit = EXIT_REFUSED;
                            break;
                        }
                    }
                }
                // Phase 14: our edge router's lines for the ids carried here.
                _ if ph.n == 14 => {
                    edge_cmd = Some(handoff::phase_14_half(
                        repo,
                        o.with,
                        &edge_group,
                        Path::new(&work),
                        &e.result,
                    ))
                }
                _ => {
                    edge_cmd = Some(format!(
                        "{} --side edge --result '{}'",
                        ph.cmd,
                        e.result.display()
                    ))
                }
            }
        }
        if two_drivers && ph.n == 3 && ph.verb.is_none() {
            let refusal = handoff::measured_here();
            let d = refusal.detail.clone();
            checks.push(refusal);
            if let Some(r) = run.as_mut() {
                r.end(ph, state::Outcome::Failed, &d);
            }
            exit = EXIT_REFUSED;
            break;
        }
        // Phase 14 binds by id: the controller's half fires first, deferred,
        // and the stop after it carries the ids it fired. The checkout is
        // checked before anything fires, as at every hand-off.
        let mut deferred_14: Option<String> = None;
        if core_cmd.is_none() && s.edge.is_none() && two_drivers && ph.n == 14 {
            // An ids file left by an earlier run is removed before this one fires, so
            // only the ids this run writes are ever carried.
            match handoff::clean_commit(repo)
                .and_then(|c| handoff::clear_phase_14_ids(Path::new(&work)).map(|()| c))
            {
                Ok(commit) => {
                    core_cmd = Some(handoff::phase_14_core(&ph.cmd, None));
                    deferred_14 = Some(commit);
                }
                Err(refusal) => {
                    let d = refusal.detail.clone();
                    checks.push(refusal);
                    if let Some(r) = run.as_mut() {
                        r.end(ph, state::Outcome::Failed, &d);
                    }
                    exit = EXIT_REFUSED;
                    break;
                }
            }
        }
        if core_cmd.is_none()
            && edge_cmd.is_none()
            && half.is_none()
            && two_drivers
            && matches!(
                handoff::side_of(ph.n),
                handoff::Side::Edge | handoff::Side::Both
            )
        {
            if !handoff::hands_off(ph.n) {
                let refusal = handoff::later_phase_not_built(ph.n);
                let d = refusal.detail.clone();
                checks.push(refusal);
                if let Some(r) = run.as_mut() {
                    r.end(ph, state::Outcome::Failed, &d);
                }
                exit = EXIT_REFUSED;
                break;
            }
            // Phase 11 carries what its transport play reads from <work>, and is
            // built for each transport's one play. Phase 13 carries what the SPIRE
            // play's edge half reads, and is built for that one play.
            let mut carry = Vec::new();
            // Phase 12 carries the edge router's certificates, and is built for
            // its two plays; a running edge is never handed other ones.
            if ph.n == 12 {
                let refusal = if handoff::phase_12_half(&ph.cmd, handoff::Half12::Core).is_none() {
                    Some(handoff::phase_12_not_built())
                } else if let Some(refusal) = run.as_ref().and_then(|r| {
                    handoff::phase_12_changed_on_a_running_edge(&r.state, Path::new(&work))
                }) {
                    Some(refusal)
                } else if let Err(refusal) = handoff::phase_12_carry(Path::new(&work), &edge_group)
                {
                    Some(refusal)
                } else if let Err(refusal) = handoff::clear_phase_12_core_checks(
                    &std::path::absolute(&work).unwrap_or_else(|_| Path::new(&work).to_path_buf()),
                ) {
                    Some(refusal)
                } else {
                    // The checks against our core run here, which reaches it,
                    // before the stop: the edge driver does not.
                    let cmd = handoff::phase_12_core_checks(
                        &ph.cmd,
                        &std::path::absolute(&work)
                            .unwrap_or_else(|_| Path::new(&work).to_path_buf()),
                        handoff::PHASE_12_CORE_CHECKS,
                    )
                    .unwrap_or_default();
                    checks.push(row("handoff", format!("phase 12's checks against our core run here first (peering-zenoh-core-checks.yml on {}_core); the stop carries their record", o.with)));
                    match runenv::command("bash")
                        .args(["-euo", "pipefail", "-c", &cmd])
                        .current_dir(repo)
                        .status()
                    {
                        Ok(st) if st.success() => {
                            match handoff::phase_12_carry_checked(Path::new(&work), &edge_group) {
                                Ok(c) => {
                                    carry = c;
                                    None
                                }
                                Err(refusal) => Some(handoff::phase_12_core_checks_failed(
                                    format!("wrote no record that holds: {}", refusal.detail),
                                    o.with,
                                )),
                            }
                        }
                        Ok(st) => Some(handoff::phase_12_core_checks_failed(
                            format!("failed with exit {}", st.code().unwrap_or(1)),
                            o.with,
                        )),
                        Err(e) => Some(handoff::phase_12_core_checks_failed(
                            format!("could not start ({e})"),
                            o.with,
                        )),
                    }
                };
                if let Some(refusal) = refusal {
                    let d = refusal.detail.clone();
                    checks.push(refusal);
                    if let Some(r) = run.as_mut() {
                        r.end(ph, state::Outcome::Failed, &d);
                    }
                    exit = EXIT_REFUSED;
                    break;
                }
            }
            if ph.n == 13 {
                let refusal =
                    if handoff::phase_13_half(&ph.cmd, handoff::Half13::Core(None)).is_none() {
                        Some(handoff::phase_13_not_built())
                    } else {
                        match handoff::phase_13_carry(Path::new(&work), &edge_group) {
                            Ok(c) => {
                                carry = c;
                                None
                            }
                            Err(refusal) => Some(refusal),
                        }
                    };
                if let Some(refusal) = refusal {
                    let d = refusal.detail.clone();
                    checks.push(refusal);
                    if let Some(r) = run.as_mut() {
                        r.end(ph, state::Outcome::Failed, &d);
                    }
                    exit = EXIT_REFUSED;
                    break;
                }
            }
            if ph.n == 11 {
                let refusal = if handoff::phase_11_half(&ph.cmd, o.with, None).is_none() {
                    Some(handoff::phase_11_not_built(&ph.cmd))
                } else {
                    match handoff::phase_11_carry(
                        Path::new(&work),
                        &edge_group,
                        &handoff::counterparty(Path::new(&work)),
                    ) {
                        Ok(c) => {
                            carry = c;
                            None
                        }
                        Err(refusal) => Some(refusal),
                    }
                };
                if let Some(refusal) = refusal {
                    let d = refusal.detail.clone();
                    checks.push(refusal);
                    if let Some(r) = run.as_mut() {
                        r.end(ph, state::Outcome::Failed, &d);
                    }
                    exit = EXIT_REFUSED;
                    break;
                }
            }
            match handoff::clean_commit(repo) {
                Ok(commit) => {
                    // Phase 13: this controller's own answer to what the edge
                    // half will read, at this commit, which the import holds
                    // the edge's result to.
                    let mut values = None;
                    if ph.n == 13 {
                        match handoff::phase_13_values(repo, Path::new(&work), &ph.cmd, &commit) {
                            Ok(d) => values = Some(d),
                            Err(refusal) => {
                                let d = refusal.detail.clone();
                                checks.push(refusal);
                                if let Some(r) = run.as_mut() {
                                    r.end(ph, state::Outcome::Failed, &d);
                                }
                                exit = EXIT_REFUSED;
                                break;
                            }
                        }
                    }
                    let us = o.r#as.map(String::from).or_else(|| our_id(&work));
                    let mut scope = vec!["--edge-group".to_string(), edge_group.to_string()];
                    if let Some(env) = o.env {
                        scope.extend(["--env".to_string(), env.to_string()]);
                    }
                    // Phases 11 to 13: the stop's own value, which the edge's result must carry.
                    let own = if matches!(ph.n, 11..=13) {
                        match handoff::new_stop_value() {
                            Ok(v) => Some(v),
                            Err(refusal) => {
                                let d = refusal.detail.clone();
                                checks.push(refusal);
                                if let Some(r) = run.as_mut() {
                                    r.end(ph, state::Outcome::Failed, &d);
                                }
                                exit = EXIT_REFUSED;
                                break;
                            }
                        }
                    } else {
                        None
                    };
                    let stop = handoff::stop(
                        o.with,
                        ph.n,
                        &commit,
                        us.as_deref(),
                        own.as_deref(),
                        &carry,
                        &scope,
                    );
                    checks.extend(stop.rows);
                    if let Some(r) = run.as_mut() {
                        r.end(
                            ph,
                            state::Outcome::Stopped,
                            &format!("{}: waiting on the edge driver", handoff::WAITING),
                        );
                        if matches!(ph.n, 11..=13) {
                            let pairs: Vec<(String, String)> = carry
                                .iter()
                                .map(|c| (c.file.clone(), c.sha256.clone()))
                                .collect();
                            r.bind_handoff(ph.n, &commit, &handoff::carried_digest(&pairs));
                        }
                        // Phase 12: the certificates the first stop hands out,
                        // so a later stop is held to them before any import.
                        if ph.n == 12 {
                            if let Ok(handed) = handoff::phase_12_handed(Path::new(&work)) {
                                r.bind_edge_handed(handed);
                            }
                        }
                        if let Some(v) = &stop.stop {
                            r.bind_stop(ph.n, v);
                        }
                        if let Some(d) = &values {
                            r.bind_values(ph.n, d);
                        }
                        r.hand_off(ph.n, &stop.object);
                    }
                    handed = Some(stop.object);
                    stopped = true;
                }
                Err(refusal) => {
                    let d = refusal.detail.clone();
                    checks.push(refusal);
                    if let Some(r) = run.as_mut() {
                        r.end(ph, state::Outcome::Failed, &d);
                    }
                    exit = EXIT_REFUSED;
                }
            }
            break;
        }
        if ph.kind == "MANUAL" {
            // The directory step, inside phase 5 before the stop. It is
            // advisory: its exit status is never read.
            let phase_started = std::time::SystemTime::now();
            if ph.n == 5 {
                let ca_set = confirm::confirmed_ca_set(&s.values, run.as_ref().map(|r| &r.state));
                let directory_ran = if let Some(args) = directory_args(repo, &work, &ca_set) {
                    let _ = runenv::command("python3")
                        .args(&args)
                        .envs(
                            s.previous_signing_key
                                .iter()
                                .map(|p| ("FED_PREVIOUS_SIGNING_KEY", p)),
                        )
                        .current_dir(repo)
                        .status();
                    checks.push(row(
                        "directory",
                        "the directory step ran; it is advisory and its result changes no phase"
                            .into(),
                    ));
                    true
                } else {
                    false
                };
                // A transport rotation of ours: only our package changed. With the
                // keys confirmed before unchanged on both sides, and no new package of
                // the partner's waiting, phase 5 has nothing to ask; the partner
                // confirms our new package on their side. The agreement on disk must
                // be the one whose digest was confirmed, and phase 6 checks the digest
                // again after compose. Any change stops here as before.
                if transport_rotation && !s.values.active() {
                    if let Some(r) = run.as_mut() {
                        if !r.paths.work.join(confirm::INCOMING).exists()
                            && confirm::keys_unchanged(&r.paths, &r.state)
                            && confirm::agreement_unchanged(&r.paths, &r.state)
                        {
                            // With no directory step (the hand exchange) nobody has
                            // sent our new package yet.
                            let send = if directory_ran {
                                "the partner confirms our new package on their side".to_string()
                            } else {
                                format!("send our new package, {}, to them now; they confirm it on their side", r.paths.ours.display())
                            };
                            checks.push(row("confirm", format!("a transport rotation of ours: our package changed (the new WireGuard key), the keys confirmed before are unchanged on both sides, and the agreement is the one whose digest was confirmed, so phase 5 has nothing to ask; {send}, and the agreement digest is checked again after compose")));
                            r.end(ph, state::Outcome::Passed, "a transport rotation: our package changed; the keys and the agreement confirmed before are unchanged");
                            replanned = Some(plan(repo, o, &work, &edge_group, &resume));
                            continue;
                        }
                    }
                }
            }
            // Confirmation 1, when asked for: a package the directory held
            // back is placed only once a person confirms it is ours.
            if let (5, Some(r), true) = (ph.n, run.as_mut(), s.values.active()) {
                // The directory step again, its report on stderr (stdout
                // carries -o json); success is judged by what it placed.
                let ca_set = confirm::confirmed_ca_set(&s.values, Some(&r.state));
                let rerun = || {
                    directory_args(repo, &work, &ca_set)
                        .map(|a| {
                            runenv::command("python3")
                                .args(&a)
                                .env("FED_DIRECTORY_PLACE_POINTER_PACKAGE", "1")
                                .current_dir(repo)
                                .stdout(std::process::Stdio::from(std::io::stderr()))
                                .status()
                                .is_ok()
                        })
                        .unwrap_or(false)
                };
                if let Some(step) = confirm::pointer(
                    &r.paths,
                    s,
                    &mut r.state,
                    &r.id.clone(),
                    Some(phase_started),
                    &rerun,
                ) {
                    checks.extend(step.rows);
                    match step.verdict {
                        confirm::Verdict::Continue => {}
                        confirm::Verdict::Stop(d) => {
                            r.end(ph, state::Outcome::Stopped, &d);
                            stopped = true;
                            break;
                        }
                        confirm::Verdict::Fail(d) => {
                            r.end(ph, state::Outcome::Failed, &d);
                            exit = EXIT_REFUSED;
                            break;
                        }
                    }
                }
            }
            // Confirmation 1, when asked for: a new package from the
            // partner under the key already bound is placed only once a
            // person confirms its digest (ADR 1229).
            if let (5, Some(r), true) = (ph.n, run.as_mut(), s.values.active()) {
                if let Some(step) = confirm::incoming(&r.paths, s, &mut r.state, &r.id.clone()) {
                    checks.extend(step.rows);
                    match step.verdict {
                        // The new package is confirmed and placed. When the keys
                        // confirmed before are unchanged (a transport rotation),
                        // confirmation 1 is not asked again: phase 5 is done, and
                        // the phases after it are planned again from the new package.
                        // A re-binding of their signing key this run (ADR 1289) took
                        // --partner-key as the new key, and the keyring now holds it.
                        confirm::Verdict::Continue
                            if (s.values.partner_key.is_none()
                                || confirm::rebound_in(&r.state, &r.id))
                                && s.values.partner_ca_fingerprint.is_empty()
                                && confirm::keys_unchanged(&r.paths, &r.state) =>
                        {
                            checks.push(row("confirm", "the keys confirmed before are unchanged for the new package: confirmation 1 is not asked again".into()));
                            r.end(ph, state::Outcome::Passed, "the partner's new package confirmed; the keys confirmed before are unchanged");
                            replanned = Some(plan(repo, o, &work, &edge_group, &resume));
                            if s.rotate_leaves {
                                if let Some(p) = replanned.as_mut() {
                                    rotation::leaves(p);
                                }
                            }
                            continue;
                        }
                        confirm::Verdict::Continue => {}
                        confirm::Verdict::Stop(d) => {
                            r.end(ph, state::Outcome::Stopped, &d);
                            stopped = true;
                            break;
                        }
                        confirm::Verdict::Fail(d) => {
                            r.end(ph, state::Outcome::Failed, &d);
                            exit = EXIT_REFUSED;
                            break;
                        }
                    }
                }
            }
            // Confirmation 1, when asked for: the command binds the keys
            // and carries on instead of stopping.
            if let (5, Some(r), true) = (ph.n, run.as_mut(), s.values.active()) {
                let ca_set = confirm::confirmed_ca_set(&s.values, Some(&r.state));
                let rerun = || {
                    directory_args(repo, &work, &ca_set)
                        .map(|a| {
                            runenv::command("python3")
                                .args(&a)
                                .current_dir(repo)
                                .stdout(std::process::Stdio::from(std::io::stderr()))
                                .status()
                                .is_ok()
                        })
                        .unwrap_or(false)
                };
                let step = confirm::exchange(&r.paths, s, &mut r.state, &r.id.clone(), &rerun);
                checks.extend(step.rows);
                match step.verdict {
                    confirm::Verdict::Continue => {
                        r.end(ph, state::Outcome::Passed, "keys confirmed");
                        replanned = Some(plan(repo, o, &work, &edge_group, &resume));
                        if s.rotate_leaves {
                            if let Some(p) = replanned.as_mut() {
                                rotation::leaves(p);
                            }
                        }
                        continue;
                    }
                    confirm::Verdict::Stop(d) => {
                        r.end(ph, state::Outcome::Stopped, &d);
                        stopped = true;
                        break;
                    }
                    confirm::Verdict::Fail(d) => {
                        r.end(ph, state::Outcome::Failed, &d);
                        exit = EXIT_REFUSED;
                        break;
                    }
                }
            }
            // Confirmation 2, when asked for: the command admits the edge on
            // our core after the person approves what it admits.
            if let (10, Some(r), true) = (ph.n, run.as_mut(), admit::active(s)) {
                // This run goes on through phase 12 as one driver, whose last play
                // restarts what is owed together: admission owes the core's restart.
                s.owe_core_restart = !two_drivers
                    && s.edge.is_none()
                    && s.runs(12, o.from, o.to)
                    && phases.iter().any(|p| {
                        p.n == 12 && p.cmd.contains(" -e goat_peering_restart_together=true")
                    });
                let env_name = o
                    .env
                    .map(String::from)
                    .or_else(|| {
                        cfg.peerings
                            .iter()
                            .find(|p| p.with == o.with)
                            .map(|p| p.environment.clone())
                    })
                    .unwrap_or_default();
                let step = admit::admit(
                    repo,
                    &r.paths,
                    o.with,
                    &env_name,
                    &edge_group,
                    s,
                    &mut r.state,
                    &r.id.clone(),
                );
                checks.extend(step.rows);
                match step.verdict {
                    confirm::Verdict::Continue => {
                        r.end(ph, state::Outcome::Passed, "admitted by the command");
                        continue;
                    }
                    confirm::Verdict::Stop(d) => {
                        r.end(ph, state::Outcome::Stopped, &d);
                        stopped = true;
                        break;
                    }
                    confirm::Verdict::Fail(d) => {
                        r.end(ph, state::Outcome::Failed, &d);
                        exit = EXIT_REFUSED;
                        break;
                    }
                }
            }
            // Phase 10 of a plain run: admitted by the command through an
            // approved plan. With a person at the terminal the run hands over
            // to plan, deploy (which asks to approve the plan, then what our
            // core admits) and test; without one, the stop names them.
            let named_the_command = ph.n == ADMIT_PHASE && s.plan.is_none() && s.only.is_none();
            if named_the_command {
                if s.hand_off_at_10 {
                    checks.push(row("note", format!("phase 10 by the command: making the plan for {}, then deploy asks to approve it and what our core admits, and runs 10 to 13; then acceptance", o.with)));
                    if let Some(r) = run.as_mut() {
                        r.end(
                            ph,
                            state::Outcome::Stopped,
                            "handed to plan, deploy and test",
                        );
                    }
                    s.handed_off = true;
                    stopped = true;
                    break;
                }
                checks.push(row("note", format!("goatbuilder runs phase 10 for you: goatbuilder federate plan {w}, then goatbuilder federate deploy {w} --approve-plan <plan hash> --approve-admission <digest> (at a terminal it asks for both; without one, deploy without --approve-admission shows the digest and stops), then goatbuilder federate test {w}", w = o.with)));
            }
            if named_the_command {
                checks.push(row("note", format!("^ OPERATOR STEP — or by hand instead, the fallback: do the above, then re-run with --from {}", ph.n + 1)));
            } else {
                checks.push(row(
                    "note",
                    format!(
                        "^ OPERATOR STEP — do the above, then re-run with --from {}",
                        ph.n + 1
                    ),
                ));
            }
            if let Some(again) = &s.again {
                // Without a terminal the next run needs --yes as well (GB-008).
                let yes = if prompt::Terminal::present() || again.contains(" --yes") {
                    ""
                } else {
                    " --yes"
                };
                checks.push(row(
                    "note",
                    format!(
                        "the command that carries on: {again} --from {}{yes}",
                        ph.n + 1
                    ),
                ));
            }
            if let Some(r) = run.as_mut() {
                r.end(ph, state::Outcome::Stopped, "waiting for the operator step");
            }
            crate::runner::stopped(
                &ph.n.to_string(),
                &ph.label,
                &format!(
                    "an operator step: do it as the run's table shows, then re-run with --from {}",
                    ph.n + 1
                ),
            );
            stopped = true;
            break;
        }
        let rc = match (&half, &ph.verb) {
            // One of phase 3's halves, in process, its report on stderr.
            (Some((env, words)), _) => run_half_in_process(repo, env, words),
            // A federation verb, in process: the same words the plan printed.
            (None, Some((env, words))) => run_verb_in_process(repo, env, words),
            (None, None) => {
                // -e, like standup and join-node: a phase that is several statements
                // stops at the first failure instead of running on past it.
                let cmd = core_cmd
                    .as_deref()
                    .or(edge_cmd.as_deref())
                    .unwrap_or(&ph.cmd);
                let status = runenv::command("bash")
                    .args(["-euo", "pipefail", "-c", cmd])
                    .current_dir(repo)
                    .status()
                    .map_err(|e| {
                        goat_errors::coded("GB-320", format!("could not start bash: {e}"))
                    })?;
                if status.success() {
                    0
                } else {
                    status.code().unwrap_or(1)
                }
            }
        };
        if let Some(commit) = deferred_14.filter(|_| rc == handoff::PHASE_14_PENDING) {
            match handoff::phase_14_carry(Path::new(&work)) {
                Ok(carry) => {
                    checks.push(row("handoff", "phase 14's half here fired every probe; the checks that read our edge's trace wait on the edge driver's lines for the ids it fired".into()));
                    let us = o.r#as.map(String::from).or_else(|| our_id(&work));
                    let mut scope = vec!["--edge-group".to_string(), edge_group.to_string()];
                    if let Some(env) = o.env {
                        scope.extend(["--env".to_string(), env.to_string()]);
                    }
                    let stop =
                        handoff::stop(o.with, ph.n, &commit, us.as_deref(), None, &carry, &scope);
                    checks.extend(stop.rows);
                    if let Some(r) = run.as_mut() {
                        r.end(
                            ph,
                            state::Outcome::Stopped,
                            &format!("{}: waiting on the edge driver", handoff::WAITING),
                        );
                        let pairs: Vec<(String, String)> = carry
                            .iter()
                            .map(|c| (c.file.clone(), c.sha256.clone()))
                            .collect();
                        r.bind_handoff(ph.n, &commit, &handoff::carried_digest(&pairs));
                        r.hand_off(ph.n, &stop.object);
                    }
                    handed = Some(stop.object);
                    stopped = true;
                }
                Err(refusal) => {
                    let d = refusal.detail.clone();
                    checks.push(refusal);
                    if let Some(r) = run.as_mut() {
                        r.end(ph, state::Outcome::Failed, &d);
                    }
                    exit = EXIT_REFUSED;
                }
            }
            break;
        }
        if core_again_12 && rc == handoff::PHASE_12_CORE_CHANGED {
            checks.push(Check { name: "handoff".into(), ok: false, detail: format!("phase 12's checks against our core, run again here, recorded another grant or core configuration than its stop carried ({} and {} differ), so the republisher did not run and the imported edge result is set aside", handoff::PHASE_12_CORE_CHECKS, handoff::PHASE_12_CORE_CHECKS_AGAIN), fix: Some(format!("goatbuilder federate {} --from 12 makes a new hand-off, carrying a record of our core as it is now", o.with)) });
        }
        if rc != 0 {
            checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Phase {} (\"{}\") FAILED — exit {rc} (GB-183). No later phase has run; the peering is left partway through phase {}. `goat federate` exit codes are specific: 20 composition refused, 21 lint refused, 22 diff refused, 23 a value could not be derived. Phase 14 (acceptance) exits 3 when a required check was BLOCKED or skipped: nothing was proven by it (X-ACCEPT-001); exit 2 when the agreement or the evidence bundle could not be read or written. docs/operations/sovereign-federation-runbook.md names this phase's \"worked when\"; Steps 7 and 8 are the acceptance criteria.", ph.n, ph.label, ph.n), fix: Some(match &s.again {
                Some(again) => format!("fix the cause, then run the stage again (its checks and plays all run again): {again}"),
                None => format!("fix the cause, then resume — every phase is idempotent: {resume} --from {}", ph.n),
            }) });
            // F5: the failed phase's output, matched against the error catalog
            // (explain_phase::failed_phase); the runner kept it in a log.
            let phase_id = ph.n.to_string();
            let log = crate::runner::commands()
                .into_iter()
                .rev()
                .find(|c| c.phase.as_deref() == Some(phase_id.as_str()) && c.log.is_some())
                .and_then(|c| c.log);
            let output = log
                .as_deref()
                .and_then(|l| std::fs::read_to_string(l).ok())
                .unwrap_or_default();
            if let Some(f) =
                crate::explain_phase::failed_phase("federate", &phase_id, &output, log.as_deref())
            {
                checks.push(Check {
                    name: "interpreted".into(),
                    ok: false,
                    detail: f.detail(),
                    fix: Some(f.fix.clone()),
                });
            }
            if let Some(r) = run.as_mut() {
                r.end(
                    ph,
                    state::Outcome::Failed,
                    &format!("GB-183: phase {} failed with exit {rc}", ph.n),
                );
            }
            exit = EXIT_REFUSED;
            break;
        }
        // The edge driver's way back: the run waits on the controller's import.
        if let Some(e) = &s.edge {
            let back = handoff::way_back(o.with, ph.n, e)?;
            checks.extend(back.rows);
            handed = Some(back.object);
            if let Some(r) = run.as_mut() {
                r.end(
                    ph,
                    state::Outcome::Stopped,
                    &format!("{}: waiting on the controller's import", handoff::WAITING),
                );
            }
            stopped = true;
            break;
        }
        // Phase 1's two sides, joined into the one result the later phases read.
        if let Some(edge) = &edge_result {
            match handoff::join_phase_1(Path::new(&work), edge) {
                Ok(true) => checks.push(row("handoff", "phase 1's edge and core results are joined in preflight/result.json; both sides are ready".into())),
                Ok(false) | Err(_) => {
                    let d = "phase 1's edge and core results could not be joined as ready (preflight/result.json)".to_string();
                    checks.push(Check { name: "failed".into(), ok: false, detail: d.clone(), fix: Some(format!("goatbuilder federate {} --from 1", o.with)) });
                    if let Some(r) = run.as_mut() {
                        r.end(ph, state::Outcome::Failed, &d);
                    }
                    exit = EXIT_REFUSED;
                    break;
                }
            }
        }
        if let Some(r) = run.as_mut() {
            // The package the agreement was composed from, kept beside it.
            if ph.n == 6 {
                if let Err(e) = run::keep_composed(&r.paths) {
                    // The working folder cannot be written (GB-184), as for its lock and journal.
                    let d = format!(
                        "phase 6 could not keep {} as {}/ours.composed.json: {e} (GB-184)",
                        r.paths.ours.display(),
                        r.paths.work.display()
                    );
                    checks.push(Check {
                        name: "failed".into(),
                        ok: false,
                        detail: d.clone(),
                        fix: Some(format!("goatbuilder federate {} --from 6", o.with)),
                    });
                    r.end(ph, state::Outcome::Failed, &d);
                    exit = EXIT_REFUSED;
                    break;
                }
            }
            // Confirmation 1, second half: the agreement digest after compose.
            // A transport rotation of ours checks the digest too: unchanged, it goes
            // on (it was compared before); changed, it stops for the comparison.
            if ph.n == 6 && (s.values.active() || transport_rotation) {
                let step = confirm::agreement(&r.paths, s, &mut r.state, &r.id.clone());
                checks.extend(step.rows);
                match step.verdict {
                    confirm::Verdict::Continue => {}
                    confirm::Verdict::Stop(d) => {
                        r.end(ph, state::Outcome::Stopped, &d);
                        stopped = true;
                        break;
                    }
                    confirm::Verdict::Fail(d) => {
                        r.end(ph, state::Outcome::Failed, &d);
                        exit = EXIT_REFUSED;
                        break;
                    }
                }
            } else if ph.n == 6 {
                // Not asked in this run (no terminal, no confirmation flag): the
                // digest is named here, since phase 10 admits only an agreement
                // whose digest was compared with the partner (GB-194).
                if let Some(d) = confirm::agreement_unconfirmed(&r.paths, &r.state) {
                    let cmd = confirm::agreement_command(
                        o.with,
                        o.env,
                        &edge_group,
                        &r.paths.work,
                        &d,
                        !prompt::Terminal::present(),
                    );
                    checks.push(row("note", format!("the agreement digest {d} is not compared with the partner yet, and phase 10 admits only after it is: read it to the partner, compare it with theirs, then run: {cmd}")));
                }
            }
            if let Some((record, marker)) = &signed_record {
                // The journal and the marker beside our CA's state both say a
                // record now exists; the marker outlives <work>.
                r.state.edge_key_record = record.display().to_string();
                // The journal holds the record to its length and digest too, so the
                // check stands with the marker gone.
                let marked = handoff::record_digest(record).and_then(|(len, sum)| {
                    r.state.edge_key_record_len = Some(len);
                    r.state.edge_key_record_sha256 = sum;
                    handoff::mark_record(marker, o.with, record)
                });
                if let Err(e) = marked {
                    let d = format!("{}: phase 8 signed the edge's keys into {}, but the marker that says so beside our CA's state was not written: {e}", handoff::KEY_RECORD, record.display());
                    checks.push(Check { name: "handoff".into(), ok: false, detail: d.clone(), fix: Some(format!("make {} writable, then run phase 8 again; the journal names the record, so it is used again", marker.parent().map(|p| p.display().to_string()).unwrap_or_default())) });
                    r.end(ph, state::Outcome::Failed, &d);
                    exit = EXIT_REFUSED;
                    break;
                }
            }
            // Phase 12 restarted the core router admission owed: it runs now.
            if ph.n == 12 {
                if let Some(owed) = admit::owed_core_from_journal(&r.state) {
                    let c = admit::owed_core_check(repo, &owed);
                    let failed = (!c.ok).then(|| c.detail.clone());
                    checks.push(c);
                    if let Some(d) = failed {
                        r.end(ph, state::Outcome::Failed, &d);
                        exit = EXIT_REFUSED;
                        break;
                    }
                    let id = r.id.clone();
                    admit::owed_core_done(&mut r.state, &id, &owed);
                }
            }
            // Phase 14's summary names a package still waiting unconfirmed, in
            // its journaled detail and as the run's last row (below), so a run
            // that reaches the end does not leave it in a row before the phase.
            let waiting = (ph.n == 14)
                .then(|| confirm::incoming_waiting(&r.paths, &r.state))
                .flatten();
            r.end(
                ph,
                state::Outcome::Passed,
                &waiting
                    .as_ref()
                    .map(|d| format!("WARN: {d}"))
                    .unwrap_or_default(),
            );
            if let Some(d) = waiting {
                at_end = Some(Check {
                    name: "warn".into(),
                    ok: true,
                    detail: format!("WARN at phase 14: {d}"),
                    fix: None,
                });
            }
            for w in rotation::after_phase(s, ph.n, Path::new(&work)) {
                checks.push(row("warning", w));
            }
            if ph.n == 14 {
                for w in ca_stages::after_phase_14(&r.paths) {
                    checks.push(row("warning", w));
                }
            }
        }
    }
    checks.extend(at_end);
    if let Some(r) = run.as_mut() {
        checks.extend(r.finish(if exit != EXIT_OK {
            "failed"
        } else if stopped {
            "stopped"
        } else {
            "passed"
        }));
    }
    let printed = o.dry_run && o.table;
    // The plan stands for every row but one: when the values this run uses
    // could not be listed, the plan shows none, and that row is printed after
    // it (output::after_view).
    let mut view_rows = None;
    if printed {
        // The plan is the human answer; the rows still go to -o json and the
        // tutor's log, but are not printed again as a table.
        print!(
            "{}",
            plan_view_of(
                repo,
                o,
                &work,
                &edge_group,
                &phases,
                listed.as_deref().unwrap_or_default(),
                |n| s.runs(n, o.from, o.to)
            )
        );
    }
    if o.dry_run {
        checks.extend(preflight::plan_rows(&inputs));
        match &listed {
            Ok(l) => checks.extend(crate::inputs::rows(l)),
            Err(e) => {
                view_rows = Some(checks.len());
                checks.push(Check {
                    name: "input".into(),
                    ok: false,
                    detail: format!("the values this run uses could not be listed: {e:#}"),
                    fix: None,
                });
            }
        }
        checks.push(row("footer", "PLAN ONLY — nothing above executed. Phases 5 and 10 are MANUAL and stop the run. Phase 5 stops until the partner's verifying key and CA fingerprint are confirmed: once their package is in place (by hand or from the directory), run the same command again, at a terminal or with --partner-key and --partner-ca-fingerprint, and it carries on from phase 5. Phase 10 resumes with --from 11. Acceptance criteria for every phase: docs/operations/sovereign-federation-runbook.md. The shape and why: https://github.com/usareur-af/goatdocs/blob/main/docs/design/staged-delivery-pattern.md".into()));
    }
    let mut r = Report::new("federate", checks, EXIT_REFUSED);
    r.exit = exit;
    r.ok = exit == EXIT_OK;
    r.printed = printed;
    r.view_rows = view_rows;
    r.handoff = handed;
    Ok(r)
}

/// One federation verb in process, run in `dir` (the repository, where the
/// shell phases run, so a relative path means the same thing either way) with
/// `env` recorded for its duration (phase 3's DOCKER_HOST). Returns its exit code:
/// 0, a verb's own 20 to 24, 2 for a refused command line, a coded refusal's
/// catalog code (GB-100: 2), 101 for a panic, or 1 for any other fault, which
/// is printed. The verb's report goes to stderr, as phase 3's halves' do:
/// stdout carries the run's own report, one JSON document under `-o json`.
fn run_verb_in_process(dir: &Path, env: &[(String, String)], words: &[String]) -> i32 {
    // The verb runs in this process. goatbuilder's verbs read their values
    // through runenv, which is this thread's, so the verb's own values go there
    // for its duration and are put back after. The library's `init` reads the
    // core router's DOCKER_HOST and FED_ROUTER_CONTAINER from runenv too: they
    // reach it as values (verbs::router_env, measure_here_with), and the
    // process environment is never written. set_current_dir is still
    // process-global, so this stays one verb at a time; a driver that runs
    // verbs concurrently must pass the directory to the verb instead.
    let saved_run: Vec<(String, Option<String>)> = env
        .iter()
        .map(|(k, _)| (k.clone(), runenv::recorded(k)))
        .collect();
    for (k, v) in env {
        runenv::set(k, v.clone());
    }
    let here = std::env::current_dir().ok();
    let rc = guarded(|| {
        std::env::set_current_dir(dir)
            .map_err(anyhow::Error::from)
            .and_then(|_| verbs::run_argv_to(words, &mut std::io::stderr()))
    });
    if let Some(h) = here {
        let _ = std::env::set_current_dir(h);
    }
    for (k, v) in saved_run {
        match v {
            Some(v) => runenv::set(&k, v),
            None => runenv::unset(&k),
        }
    }
    rc
}

/// One of phase 3's halves to run in process: the run's values for it, and
/// the words after `goatbuilder federate`.
type HalfWords = (Vec<(String, String)>, Vec<String>);

/// One of phase 3's halves for a two-driver peering (`init --over-ssh ...
/// --side edge|core`), in process as [`run_verb_in_process`] runs a verb,
/// with its report on stderr: stdout carries the run's own report.
fn run_half_in_process(dir: &Path, env: &[(String, String)], words: &[String]) -> i32 {
    let saved_run: Vec<(String, Option<String>)> = env
        .iter()
        .map(|(k, _)| (k.clone(), runenv::recorded(k)))
        .collect();
    for (k, v) in env {
        runenv::set(k, v.clone());
    }
    let here = std::env::current_dir().ok();
    let rc = guarded(|| {
        std::env::set_current_dir(dir)
            .map_err(anyhow::Error::from)
            .and_then(|_| verbs::run_argv_to(words, &mut std::io::stderr()))
    });
    if let Some(h) = here {
        let _ = std::env::set_current_dir(h);
    }
    for (k, v) in saved_run {
        match v {
            Some(v) => runenv::set(&k, v),
            None => runenv::unset(&k),
        }
    }
    rc
}

/// Run an in-process verb so that whatever goes wrong becomes an exit code,
/// and the caller's failure row, resume hint, working directory and
/// environment are kept: a fault is printed as `goatbuilder federate <verb>`
/// prints it (a refused command line 2, GB-100 its catalog code, else 1), and
/// a panic exits 101, as a panicking `goat` process would.
fn guarded(f: impl FnOnce() -> Result<i32>) -> i32 {
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(f)) {
        Ok(Ok(code)) => code,
        Ok(Err(e)) => verbs::fault_exit(&e),
        Err(_) => {
            eprintln!("goatbuilder federate: the verb panicked (above); nothing after it ran");
            101
        }
    }
}

/// The working directory: `--work`, else `$FED_WORK`, else
/// /var/lib/goat-federation/<peering>. Resolve it before a phase changes directory.
pub fn work_dir(o: &Options) -> String {
    let work = o
        .work
        .map(String::from)
        .unwrap_or_else(|| env_or("FED_WORK", format!("/var/lib/goat-federation/{}", o.with)));
    crate::source::absolute(Path::new(&work))
        .display()
        .to_string()
}

fn is_root() -> bool {
    runenv::command("id")
        .arg("-u")
        .output()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim() == "0")
        .unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn one_package_per_counterparty_is_the_default_and_a_set_variable_is_the_directory_steps() {
        assert!(per_counterparty(None));
        for v in ["0", "", "no", "1", "yes", "on"] {
            assert!(!per_counterparty(Some(v.into())), "{v:?}");
        }
    }

    fn repo() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    #[test]
    fn relative_work_paths_reach_both_phases_as_the_same_absolute_path() {
        runenv::set("FED_WORK", "federation-env");
        runenv::set("FED_DIRECTORY_URL", "https://example.org");
        for key in [
            "FED_PACKAGE_URL",
            "FED_CA_CERT",
            "FED_NEXT_CA_CERT",
            "FED_COUNTERPARTY_ID",
        ] {
            runenv::set(key, "");
        }
        for (explicit, relative) in [
            (Some("federation-cli"), "federation-cli"),
            (None, "federation-env"),
        ] {
            let o = Options {
                with: "xab",
                env: None,
                r#as: None,
                edge_group: None,
                work: explicit,
                mock: None,
                from: 2,
                to: 5,
                dry_run: true,
                table: false,
            };
            let work = work_dir(&o);
            let resolved = Path::new(&work);
            assert!(
                resolved.is_absolute() && resolved.ends_with(relative),
                "{work}"
            );

            let phases = plan(&repo(), &o, &work, "xab_edge", "resume");
            let prepare = phases.iter().find(|p| p.n == 2).unwrap();
            assert!(prepare.cmd.contains(&format!("-e fed_work='{work}'")));
            let args = directory_args(&repo(), &work, &[]).unwrap();
            let ours = resolved.join("ours.canonical.json");
            assert!(args
                .windows(2)
                .any(|pair| pair[0] == "--ours" && Path::new(&pair[1]) == ours));
        }
    }

    /// A peering whose inventory `allocate` rendered into its own file (not
    /// every peering declares hosts:) has every play read that file beside the
    /// hand-written one; without the file the commands are as before.
    #[test]
    fn the_plays_read_the_peerings_own_inventory_file_when_there_is_one() {
        let r = tempfile::tempdir().unwrap();
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "xab",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let before = plan(r.path(), &o, &work_s, "xab_edge", "resume");
        assert!(before
            .iter()
            .all(|p| !p.cmd.contains("peering-xab_edge.ini")));
        let inv = r.path().join("ops/ansible/inventory");
        std::fs::create_dir_all(&inv).unwrap();
        std::fs::write(inv.join("peering-xab_edge.ini"), "[xab_edge]\n").unwrap();
        let after = plan(r.path(), &o, &work_s, "xab_edge", "resume");
        let plays: Vec<&Phase> = after
            .iter()
            .filter(|p| p.cmd.contains("ansible-preflight.sh"))
            .collect();
        assert!(!plays.is_empty());
        for p in plays {
            assert!(
                p.cmd
                    .contains("-i inventory/peering-edges.ini -i inventory/peering-xab_edge.ini "),
                "{}",
                p.cmd
            );
        }
    }

    /// A value from the agreement or the keyring never runs as shell code: the
    /// phases run through `bash -c`, and keys.txt holds a counterparty's value.
    /// An unsafe transport reads as unknown; an unsafe key line is left out, so
    /// compose refuses for the unbound party (rule 6).
    #[test]
    fn an_agreement_value_never_reaches_the_shell() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        std::fs::write(
            work.path().join("agreement.json"),
            r#"{"transport":{"kind":"$(touch /tmp/gb-pwned)"}}"#,
        )
        .unwrap();
        std::fs::write(
            work.path().join("keys.txt"),
            "alpha=QUJD\nbeta='; touch /tmp/gb-pwned; '\n",
        )
        .unwrap();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let phases = plan(&repo(), &o, &work_s, "velmara_edge", "resume");
        let by = |n: u32| phases.iter().find(|p| p.n == n).unwrap();
        assert!(
            !by(11).cmd.contains("$(") && !by(11).cmd.contains("gb-pwned"),
            "{}",
            by(11).cmd
        );
        assert!(by(11).label.contains("'unknown'"), "{}", by(11).label);
        assert!(
            by(6).cmd.contains("--key 'alpha=QUJD'"),
            "a good key still passes: {}",
            by(6).cmd
        );
        assert!(!by(6).cmd.contains("gb-pwned"), "{}", by(6).cmd);
        assert!(
            shell_safe("ipsec-fips") && shell_safe("wireguard") && shell_safe("alpha=QUJD+/==")
        );
        assert!(
            !shell_safe("")
                && !shell_safe("a b")
                && !shell_safe("a'b")
                && !shell_safe("$(x)")
                && !shell_safe("`x`")
        );
    }

    /// Phase 6 composes only between us and the peering's declared partner:
    /// compose is given both as --party, and of the keyring only their two
    /// lines, so a keyring shared by several peerings binds no other party.
    #[test]
    fn phase_6_names_the_two_parties_and_passes_only_their_keys() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        std::fs::write(
            work.path().join("keys.txt"),
            "xaa=QUJD\nvelmara=QUJE\nxac=QUJF\n",
        )
        .unwrap();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: Some("xaa"),
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let phases = plan(&repo(), &o, &work_s, "velmara_edge", "resume");
        let six = &phases.iter().find(|p| p.n == 6).unwrap().cmd;
        assert!(
            six.contains("--party 'xaa'") && six.contains("--party 'velmara'"),
            "{six}"
        );
        assert!(
            six.contains("--key 'xaa=QUJD'") && six.contains("--key 'velmara=QUJE'"),
            "{six}"
        );
        assert!(
            !six.contains("xac"),
            "a third party's key reached compose: {six}"
        );
    }

    /// With our id not known (no --as, no declaration, no package of ours
    /// yet), phase 6 passes every keyring line and names the partner alone:
    /// --party <partner> still holds the agreement to the declared partner,
    /// and compose refuses another party's package with only that party named
    /// (goat-federation `compose_takes_only_the_parties_it_is_given`).
    #[test]
    fn phase_6_with_our_id_unknown_names_the_partner_alone() {
        let work = tempfile::tempdir().unwrap();
        let ctx = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        std::fs::write(
            work.path().join("keys.txt"),
            "xaa=QUJD\nvelmara=QUJE\nxac=QUJF\n",
        )
        .unwrap();
        runenv::set("GOAT_CONTEXT_DIR", ctx.path().display().to_string());
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let phases = plan(&repo(), &o, &work_s, "velmara_edge", "resume");
        runenv::unset("GOAT_CONTEXT_DIR");
        let six = &phases.iter().find(|p| p.n == 6).unwrap().cmd;
        assert_eq!(six.matches("--party").count(), 1, "{six}");
        assert!(six.contains("--party 'velmara'"), "{six}");
        for k in ["xaa=QUJD", "velmara=QUJE", "xac=QUJF"] {
            assert!(six.contains(&format!("--key '{k}'")), "{k}: {six}");
        }
    }

    /// `rotate <partner> leaves` (docs/design/federation-key-rotation.md §5,
    /// K3): phase 8 replaces every leaf with --rotate, and only phase 8's
    /// command changes; the run is 8 to 14.
    #[test]
    fn rotating_the_leaves_asks_phase_8_to_replace_them_and_nothing_else() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let before = plan(&repo(), &o, &work_s, "velmara_edge", "resume");
        let mut after = plan(&repo(), &o, &work_s, "velmara_edge", "resume");
        rotation::leaves(&mut after);
        for (a, b) in before.iter().zip(after.iter()) {
            if a.n == 8 {
                assert_eq!(b.cmd, format!("{} --rotate", a.cmd));
            } else {
                assert_eq!(a.cmd, b.cmd, "phase {}", a.n);
            }
        }
        let (o2, s) = rotation::leaves_run(&o);
        assert_eq!((o2.from, o2.to), (8, 14));
        assert!(s.rotate_leaves && !s.resume);
        assert_eq!(s.stage, "rotate");
        assert_eq!(
            s.again.as_deref(),
            Some("goatbuilder federate rotate velmara leaves")
        );
        // The carry-on after the phase-10 stop names --from 11: that start
        // reaches the run, and the leaves are not minted again.
        let (o3, s3) = rotation::leaves_run(&Options { from: 11, ..o });
        assert_eq!((o3.from, o3.to), (11, 14));
        assert!(
            !s3.rotate_leaves,
            "phase 8 is not in the run, so nothing is re-minted"
        );
        assert!(
            s3.again.is_none(),
            "its stop and failure hints offer the plain resume, never rotate again"
        );
        // Once phase 8 has passed, the command that carries on is the plain
        // resume, so following a stop or a failure never mints another set.
        let mut s4 = rotation::leaves_run(&o).1;
        rotation::after_phase(&mut s4, 7, Path::new("/nonexistent/w"));
        assert!(s4.again.is_some());
        rotation::after_phase(&mut s4, 8, Path::new("/nonexistent/w"));
        assert!(s4.again.is_none() && !s4.rotate_leaves);
    }

    /// `rotate <partner> transport` (docs/design/federation-key-rotation.md
    /// §5, K4): on the plan the command runs, only phase 2's command changes,
    /// and it carries the rotation's id to goat-peering-wg.
    #[test]
    fn rotating_the_peering_key_changes_phase_2_of_the_real_plan_and_nothing_else() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let before = plan(&repo(), &o, &work_s, "velmara_edge", "resume");
        let mut after = plan(&repo(), &o, &work_s, "velmara_edge", "resume");
        let t = rotation::Pending {
            id: "transport-1".into(),
            file: work.path().join(rotation::TRANSPORT_FILE),
        };
        rotation::transport(&mut after, &t).unwrap();
        for (a, b) in before.iter().zip(after.iter()) {
            if a.n == 2 {
                assert_eq!(
                    b.cmd,
                    a.cmd.replace(
                        " -e fed_work='",
                        " -e peering_wg_transport_rotation='transport-1' -e fed_work='"
                    )
                );
                assert!(
                    b.cmd
                        .contains("peering_wg_transport_rotation='transport-1'"),
                    "{}",
                    b.cmd
                );
            } else {
                assert_eq!(a.cmd, b.cmd, "phase {}", a.n);
            }
        }
    }

    /// Conformance check (d), for federate: every phase the plan can hold, for
    /// each transport an agreement may select (or none), has its entry in the
    /// phase catalog (ops/phases/catalog.yaml), with every field `explain`
    /// answers from.
    #[test]
    fn every_federate_phase_has_a_phase_catalog_entry() {
        for transport in [None, Some("wireguard"), Some("ipsec-fips"), Some("quic")] {
            let work = tempfile::tempdir().unwrap();
            if let Some(t) = transport {
                std::fs::write(
                    work.path().join("agreement.json"),
                    format!(r#"{{"transport":{{"kind":"{t}"}}}}"#),
                )
                .unwrap();
            }
            let work_s = work.path().display().to_string();
            let o = Options {
                with: "velmara",
                env: None,
                r#as: None,
                edge_group: None,
                work: Some(&work_s),
                mock: None,
                from: 1,
                to: 99,
                dry_run: true,
                table: false,
            };
            let phases = plan(&repo(), &o, &work_s, "velmara_edge", "resume");
            assert_eq!(phases.len(), 14, "{transport:?}");
            for ph in &phases {
                let e = goat_errors::phases::explain_phase("federate", &ph.n.to_string())
                    .unwrap_or_else(|| {
                        panic!(
                            "federate phase {} ({}) has no phase-catalog entry",
                            ph.n, ph.label
                        )
                    });
                assert!(
                    !e.what.is_empty() && !e.why.is_empty() && !e.by_hand.is_empty(),
                    "federate phase {}",
                    ph.n
                );
            }
        }
    }

    /// The catalog's `by_hand` is the command the plan runs: for every phase
    /// the plan runs a command for (not the MANUAL stops, whose `by_hand` is
    /// what the person does), the entry's `by_hand` with its placeholders
    /// filled from the plan's own values, `[...]` an optional part, equals the
    /// phase's command once the repository prefix and the quoting are taken
    /// out. Someone who copies it reaches the hosts and credentials the tool
    /// would.
    #[test]
    fn the_catalog_by_hand_is_the_command_the_plan_runs() {
        let work = tempfile::tempdir().unwrap();
        std::fs::write(
            work.path().join("agreement.json"),
            r#"{"transport":{"kind":"wireguard"}}"#,
        )
        .unwrap();
        std::fs::write(work.path().join("keys.txt"), "xaa=QUJD\nvelmara=QUJE\n").unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: Some("xaa"),
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        // The checkout as it is, and one whose peering has its own inventory
        // file (allocate renders inventory/peering-<edge-group>.ini), which the
        // plays then read beside the hand-written one.
        let own = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(own.path().join("ops/ansible/inventory")).unwrap();
        std::fs::write(
            own.path()
                .join("ops/ansible/inventory/peering-velmara_edge.ini"),
            "",
        )
        .unwrap();
        for r in [repo(), own.path().to_path_buf()] {
            let phases = plan(&r, &o, &work_s, "velmara_edge", "resume");
            let root = format!("{}/", r.display());
            let norm = |s: &str| -> String {
                s.replace(&root, "")
                    .replace('\'', "")
                    .split_whitespace()
                    .collect::<Vec<_>>()
                    .join(" ")
            };
            let fill = |s: &str| -> String {
                s.replace("<work>", &work_s)
                    .replace("<peering>", "velmara")
                    .replace("<edge-group>", "velmara_edge")
                    .replace("<core-group>", "velmara_core")
                    .replace(
                        "<counterparty-file>",
                        &format!("{work_s}/theirs.canonical.json"),
                    )
                    .replace("<us>", "xaa")
                    .replace("<profile>", &crate::settings::aws_profile(&r))
                    .replace("<repository>", &r.display().to_string())
                    .replace("<keys>", "--key xaa=QUJD --key velmara=QUJE")
                    .replace("<declaration>", "")
                    .replace("<router>", "")
            };
            // `[...]` is optional: every combination of each part kept or left out.
            fn readings(s: &str) -> Vec<String> {
                let Some(i) = s.find('[') else {
                    return vec![s.to_string()];
                };
                let Some(j) = s[i..].find(']').map(|j| i + j) else {
                    return vec![s.to_string()];
                };
                let (head, part, tail) = (&s[..i], &s[i + 1..j], &s[j + 1..]);
                readings(tail)
                    .into_iter()
                    .flat_map(|t| [format!("{head}{part}{t}"), format!("{head}{t}")])
                    .collect()
            }
            let mut wrong = Vec::new();
            for ph in phases.iter().filter(|p| p.kind != "MANUAL") {
                let e = goat_errors::phases::explain_phase("federate", &ph.n.to_string()).unwrap();
                let want = norm(&ph.cmd);
                if !readings(&fill(&e.by_hand)).iter().any(|b| norm(b) == want) {
                    wrong.push(format!(
                        "phase {}:\n    by_hand: {}\n    the plan: {want}",
                        ph.n,
                        norm(&fill(&e.by_hand))
                    ));
                }
            }
            assert!(
                wrong.is_empty(),
                "by_hand is not the command the plan runs ({}):\n  {}",
                r.display(),
                wrong.join("\n  ")
            );
        }
    }

    /// A dry run reads as a plan: one aligned phase table, then the commands;
    /// no `=== Phase ===` banners, no em dashes, no `a/b/../../c` paths, and
    /// phase 11 says it waits on the agreement rather than "REFUSED".
    /// A federate run on one thread changes nothing another thread reads:
    /// the profile directory, the edge group and every derived input reach the
    /// run's own reads and its children through runenv, never the process
    /// environment. Tests run in parallel; the plan tests read FED_* and
    /// GOAT_* while other tests run federate.
    #[test]
    fn a_run_on_another_thread_leaves_this_threads_environment_alone() {
        let names = ["GOAT_PROFILE_DIR", "FED_EDGE_GROUP", "FED_GB_ENV_PROBE"];
        let before: Vec<_> = names.iter().map(|n| runenv::var_os(n)).collect();
        let seen = std::thread::spawn(|| {
            let work = tempfile::tempdir().unwrap();
            let work_s = work.path().display().to_string();
            let fx = fixture();
            let o = Options {
                with: "hello-ally",
                env: None,
                r#as: Some("zagros"),
                edge_group: None,
                work: Some(&work_s),
                mock: Some(&fx),
                from: 1,
                to: 1,
                dry_run: true,
                table: false,
            };
            let _ = federate(&repo(), &o);
            preflight::export(&[preflight::Input {
                name: "FED_GB_ENV_PROBE",
                value: Some("x".into()),
                source: "test".into(),
            }]);
            // The run that exported it reads it.
            runenv::var("FED_GB_ENV_PROBE").ok()
        })
        .join()
        .unwrap();
        assert_eq!(
            seen.as_deref(),
            Some("x"),
            "the exporting run reads its own value"
        );
        let after: Vec<_> = names.iter().map(|n| runenv::var_os(n)).collect();
        assert_eq!(before, after, "the process environment is unchanged");
        assert!(
            runenv::var("FED_GB_ENV_PROBE").is_err(),
            "and this thread does not see the other run's value"
        );
    }

    /// `federate test --bilateral` runs phase 1 (its clock check alone) and
    /// phase 14: its plan table lists those two, not the phases between.
    #[test]
    fn a_stage_plan_table_lists_only_the_stage_phases() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 14,
            to: 14,
            dry_run: true,
            table: true,
        };
        let phases = plan(
            &repo(),
            &o,
            &work_s,
            "velmara_edge",
            "goatbuilder federate velmara",
        );
        let view = plan_view_of(&repo(), &o, &work_s, "velmara_edge", &phases, &[], |n| {
            n == 1 || n == 14
        });
        let rows: Vec<&str> = view
            .lines()
            .skip_while(|l| !l.starts_with("PHASE"))
            .skip(1)
            .take_while(|l| !l.is_empty())
            .collect();
        let numbers: Vec<&str> = rows
            .iter()
            .filter_map(|l| l.split_whitespace().next())
            .collect();
        assert_eq!(numbers, ["1", "14"], "{view}");
    }

    #[test]
    fn a_dry_run_prints_a_plan_table() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: true,
        };
        let phases = plan(
            &repo(),
            &o,
            &work_s,
            "velmara_edge",
            "goatbuilder federate velmara",
        );
        let full = plan_view(&repo(), &o, &work_s, "velmara_edge", &phases, &[]);
        // The commands, verbatim: each phase that runs one, by its number.
        let (head, rest) = full
            .split_once("What each phase runs:\n")
            .expect("the commands section");
        let (cmds, tail) = rest
            .split_once("\nWhat a real run would leave")
            .map(|(c, t)| (c, format!("\nWhat a real run would leave{t}")))
            .unwrap_or((rest, String::new()));
        for ph in phases.iter().filter(|p| p.kind != "MANUAL") {
            assert!(
                cmds.contains(&format!("\n    {}\n", ph.cmd)),
                "phase {}'s command, verbatim:\n{cmds}",
                ph.n
            );
        }
        // The prose around them reads as before.
        let view = format!("{head}{tail}");
        assert!(view.contains("PHASE  TYPE     STEP"), "{view}");
        assert!(!view.contains("==="), "{view}");
        assert!(!view.contains('\u{2014}'), "{view}");
        assert!(
            view.contains("peering directory (saltlick)") && !view.contains("/../"),
            "{view}"
        );
        assert!(
            view.contains("depends on what phase 6 agrees") && !view.contains("REFUSED"),
            "{view}"
        );
        assert!(
            view.contains("Nothing has run. This only shows the steps"),
            "{view}"
        );
        for gone in [
            "counterparty",
            "out of band",
            "no perspective",
            "Mint",
            "fail-closed",
            "sovereign edge",
            "ansible-preflight",
            "Only ipsec-fips",
        ] {
            assert!(!view.contains(gone), "{gone}: {view}");
        }
        assert!(
            view.contains("1. Phase 5 exchanges your half")
                && view.contains("Read your key and CA fingerprint aloud on one call"),
            "{view}"
        );
        assert!(
            !view.contains('\u{2717}'),
            "a plan owes nothing, so it marks nothing: {view}"
        );
        // Every line fits 80 columns, but a line that names the working folder:
        // that is the test's temporary path, as long as the machine's TMPDIR.
        assert!(
            view.lines()
                .filter(|l| !l.trim_start().starts_with("Working folder:"))
                .all(|l| l.chars().count() <= 80 || !l.trim().contains(' ')),
            "{view}"
        );
        let is_row = |l: &&str| {
            l.split_whitespace()
                .next()
                .is_some_and(|w| w.parse::<u32>().is_ok())
        };
        assert_eq!(
            view.lines().filter(is_row).count(),
            14,
            "one table row per phase:\n{view}"
        );
    }

    /// Phase 10 stays a person's step in the plan's rows and the catalog (the
    /// script avenue has no admission command, and the parity gate compares
    /// the rows), but goatbuilder runs it: `plan`, then `deploy --approve-plan
    /// --approve-admission`. The page's phase-10 section and the catalog's
    /// `runs` name that command path before the steps by hand.
    #[test]
    fn phase_10_names_the_command_path_before_the_hand_step() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        for from in [1, 6] {
            let o = Options {
                with: "velmara",
                env: None,
                r#as: None,
                edge_group: None,
                work: Some(&work_s),
                mock: None,
                from,
                to: 14,
                dry_run: true,
                table: false,
            };
            let phases = plan(
                &repo(),
                &o,
                &work_s,
                "velmara_edge",
                "goatbuilder federate velmara",
            );
            // The rows both avenues print, unchanged.
            let p10 = phases.iter().find(|p| p.n == 10).unwrap();
            assert_eq!(p10.kind, "MANUAL");
            assert!(
                p10.label.starts_with("review what apply rendered"),
                "{}",
                p10.label
            );
            assert!(p10.cmd.starts_with("Review "), "{}", p10.cmd);
            let view = plan_view(&repo(), &o, &work_s, "velmara_edge", &phases, &[]);
            let row10 = view
                .lines()
                .find(|l| l.split_whitespace().next() == Some("10"))
                .unwrap_or_default();
            assert_eq!(row10.split_whitespace().nth(1), Some("manual"), "{view}");
            let runs = view
                .find("At phase 10, goatbuilder runs this for you:")
                .unwrap_or_else(|| panic!("from {from}: {view}"));
            let plan_at = view[runs..]
                .find("goatbuilder federate plan velmara")
                .map(|i| i + runs);
            let deploy_at = view[runs..]
                .find("goatbuilder federate deploy velmara")
                .map(|i| i + runs);
            let hand = view[runs..].find("By hand instead").map(|i| i + runs);
            assert!(
                plan_at.is_some() && deploy_at.is_some() && hand.is_some(),
                "from {from}: {view}"
            );
            assert!(plan_at < hand && deploy_at < hand, "from {from}: {view}");
            assert!(
                !view.contains("The run stops at phase 10 for you"),
                "from {from}: {view}"
            );
        }
        let e = goat_errors::phases::explain_phase("federate", "10").expect("phase 10's entry");
        assert_eq!(e.kind, "MANUAL");
        assert!(e.runs.starts_with("goatbuilder runs it for you: goatbuilder federate plan <peering>, then goatbuilder federate deploy <peering> --approve-plan"), "{}", e.runs);
        assert!(
            e.runs.contains("--approve-admission <digest>") && e.runs.contains("--from 11"),
            "{}",
            e.runs
        );
        assert!(
            e.by_hand.contains("acl-assemble.py"),
            "the hand splice stays the fallback: {}",
            e.by_hand
        );
    }

    /// An agreement that chose a transport with no play: the page says refused,
    /// and names the two transports that have one.
    #[test]
    fn a_plan_with_a_refused_transport_says_so_on_the_page() {
        let work = tempfile::tempdir().unwrap();
        std::fs::write(
            work.path().join("agreement.json"),
            r#"{"transport":{"kind":"quic"}}"#,
        )
        .unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let phases = plan(
            &repo(),
            &o,
            &work_s,
            "velmara_edge",
            "goatbuilder federate velmara",
        );
        let view = plan_view(&repo(), &o, &work_s, "velmara_edge", &phases, &[]);
        assert!(
            view.contains("refused, the agreement chose 'quic'"),
            "{view}"
        );
        assert!(view.contains("a real run stops at phase 11"), "{view}");
        assert!(
            !view.contains("Open the connection the agreement chooses"),
            "{view}"
        );
    }

    /// A wireguard agreement is not refused on the page.
    #[test]
    fn a_plan_with_a_wireguard_agreement_opens_it_on_the_page() {
        let work = tempfile::tempdir().unwrap();
        std::fs::write(
            work.path().join("agreement.json"),
            r#"{"transport":{"kind":"wireguard"}}"#,
        )
        .unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let phases = plan(
            &repo(),
            &o,
            &work_s,
            "velmara_edge",
            "goatbuilder federate velmara",
        );
        let view = plan_view(&repo(), &o, &work_s, "velmara_edge", &phases, &[]);
        assert!(
            view.contains("Open the connection the agreement chooses") && !view.contains("Refused"),
            "{view}"
        );
    }

    /// A peering that selects package v2 (FED_PACKAGE_VERSION, from
    /// goatbuilder.yaml `peerings: package`) has phase 3 emit v2 and phase 6
    /// compose it: both verb lines carry `--package-version v2`, and they parse
    /// as the verb line. A v1 peering's plan is the plan it was.
    #[test]
    fn a_v2_peering_emits_and_composes_v2_and_a_v1_plan_is_unchanged() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        runenv::unset("FED_PACKAGE_VERSION");
        let before = plan_with(&repo(), &o, &work_s, "edge-x", "resume", true, false);
        runenv::set("FED_PACKAGE_VERSION", "v1");
        let v1 = plan_with(&repo(), &o, &work_s, "edge-x", "resume", true, false);
        runenv::set("FED_PACKAGE_VERSION", "v2");
        let v2 = plan_with(&repo(), &o, &work_s, "edge-x", "resume", true, false);
        runenv::unset("FED_PACKAGE_VERSION");
        let cmds = |ps: &[Phase]| ps.iter().map(|p| (p.n, p.cmd.clone())).collect::<Vec<_>>();
        assert_eq!(cmds(&before), cmds(&v1), "v1 changes nothing");
        for n in [3, 6] {
            let (_, words) = v2
                .iter()
                .find(|p| p.n == n)
                .unwrap()
                .verb
                .clone()
                .expect("in process");
            let joined = words.join(" ");
            assert!(
                joined.contains("--package-version v2"),
                "phase {n}: {joined}"
            );
            assert!(verbs::parses(&words), "phase {n}'s words parse: {joined}");
        }
        for (a, b) in before
            .iter()
            .zip(v2.iter())
            .filter(|(a, _)| a.n != 3 && a.n != 6)
        {
            assert_eq!((a.n, &a.cmd), (b.n, &b.cmd));
        }
    }

    /// While our CA's rotation is announced (ADR 1242), phase 3 of a v2
    /// peering emits our next CA: FED_NEXT_CA_FINGERPRINT, which goatbuilder
    /// derives from the CA rotation record, becomes `--next-ca-fingerprint`.
    /// Without it, or on a v1 peering, phase 3 is the line it was.
    #[test]
    fn phase_3_announces_our_next_ca_on_a_v2_peering_when_one_is_set() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let next = format!("sha256:{}", "2".repeat(64));
        let words = |v: &str, n: Option<&str>| {
            runenv::set("FED_PACKAGE_VERSION", v);
            match n {
                Some(n) => runenv::set("FED_NEXT_CA_FINGERPRINT", n),
                None => runenv::unset("FED_NEXT_CA_FINGERPRINT"),
            }
            let ps = plan_with(&repo(), &o, &work_s, "edge-x", "resume", true, false);
            ps.iter()
                .find(|p| p.n == 3)
                .unwrap()
                .verb
                .clone()
                .expect("in process")
                .1
        };
        let with = words("v2", Some(&next));
        assert!(
            with.join(" ")
                .contains(&format!("--next-ca-fingerprint {next}")),
            "{with:?}"
        );
        assert!(verbs::parses(&with), "{with:?}");
        assert!(!words("v2", None)
            .join(" ")
            .contains("--next-ca-fingerprint"));
        assert!(!words("v1", Some(&next))
            .join(" ")
            .contains("--next-ca-fingerprint"));
        runenv::unset("FED_PACKAGE_VERSION");
        runenv::unset("FED_NEXT_CA_FINGERPRINT");
    }

    /// FED_MEASURE=ssh: phase 3 runs `goatbuilder federate init --over-ssh` in
    /// process with no DOCKER_HOST, whoever runs the other verbs; its words
    /// parse as the verb line, so the plan runs what it prints. Every other
    /// phase is the plan it was.
    #[test]
    fn phase_3_measures_over_ssh_when_chosen_and_nothing_else_moves() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        for in_process in [false, true] {
            let here = plan_with(&repo(), &o, &work_s, "edge-x", "resume", in_process, false);
            let ssh = plan_with(&repo(), &o, &work_s, "edge-x", "resume", in_process, true);
            let p3 = ssh.iter().find(|p| p.n == 3).unwrap();
            let (env, words) = p3.verb.as_ref().expect("phase 3 runs in process");
            assert!(env.is_empty(), "no DOCKER_HOST over SSH: {env:?}");
            assert_eq!(
                p3.cmd,
                format!("goatbuilder federate {}", shell_words(words))
            );
            let joined = words.join(" ");
            assert!(
                joined.starts_with("init --with-transport --with-data"),
                "{joined}"
            );
            assert!(
                joined.contains("--over-ssh velmara --ssh-edge-group edge-x"),
                "{joined}"
            );
            assert!(
                joined.ends_with(&format!("--repo {}", repo().display())),
                "{joined}"
            );
            for (a, b) in here.iter().zip(ssh.iter()).filter(|(a, _)| a.n != 3) {
                assert_eq!((a.n, &a.cmd), (b.n, &b.cmd));
            }
        }
    }

    /// FED_VERBS=goatbuilder: phases 3, 4, 6, 7 and 9 run in process, and the
    /// plan prints exactly the words that are parsed and run. The default
    /// spawns goat, as the script does.
    #[test]
    fn the_verb_phases_run_in_process_when_chosen_and_print_what_runs() {
        let work = tempfile::tempdir().unwrap();
        let work_s = work.path().display().to_string();
        std::fs::write(work.path().join("keys.txt"), "xaa=QUJD\n").unwrap();
        let o = Options {
            with: "velmara",
            env: None,
            r#as: Some("xaa"),
            edge_group: None,
            work: Some(&work_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let verbs = [3, 4, 6, 7, 9];
        let inproc = plan_verbs(&repo(), &o, &work_s, "velmara_edge", "resume", true);
        for ph in &inproc {
            if verbs.contains(&ph.n) {
                let (env, words) = ph
                    .verb
                    .as_ref()
                    .unwrap_or_else(|| panic!("phase {} runs in process", ph.n));
                let prefix: String = env.iter().map(|(k, v)| format!("{k}='{v}' ")).collect();
                assert_eq!(
                    ph.cmd,
                    format!("{prefix}goatbuilder federate {}", shell_words(words)),
                    "phase {}",
                    ph.n
                );
            } else {
                assert!(ph.verb.is_none(), "phase {} is not a verb", ph.n);
            }
        }
        let by = |n: u32| inproc.iter().find(|p| p.n == n).unwrap();
        assert_eq!(
            by(4).verb.as_ref().unwrap().1,
            vec!["lint".to_string(), format!("{work_s}/ours.canonical.json")]
        );
        assert!(by(6).cmd.contains("--key 'xaa=QUJD'"), "{}", by(6).cmd);
        assert!(
            by(9).cmd.ends_with(&format!(
                "--as 'xaa' --edge-group 'velmara_edge' --out '{work_s}/applied' --confirm"
            )),
            "{}",
            by(9).cmd
        );
        let spawned = plan_verbs(&repo(), &o, &work_s, "velmara_edge", "resume", false);
        assert!(
            spawned.iter().all(|p| p.verb.is_none()),
            "the default runs every phase in a shell"
        );
        assert!(
            spawned
                .iter()
                .find(|p| p.n == 4)
                .unwrap()
                .cmd
                .contains(" federate lint '"),
            "goat federate lint"
        );
        assert!(!spawned
            .iter()
            .any(|p| p.cmd.contains("goatbuilder federate")));
    }

    /// The default runs the verbs in process; only FED_VERBS=goat spawns goat.
    #[test]
    fn the_verbs_run_in_process_unless_goat_is_chosen() {
        assert!(in_process_by(""), "unset is the default: in process");
        assert!(in_process_by("goatbuilder"));
        assert!(
            !in_process_by("goat"),
            "FED_VERBS=goat keeps the previous path"
        );
    }

    /// A panic in an in-process verb exits 101 and a refused command line 2,
    /// so the driver writes its normal failure row instead of unwinding.
    #[test]
    fn an_in_process_panic_or_parse_error_becomes_an_exit_code() {
        assert_eq!(guarded(|| panic!("a verb panicked")), 101);
        assert_eq!(guarded(|| Ok(23)), 23);
        assert_eq!(
            guarded(|| verbs::run_argv_to(
                &["lint".into(), "--no-such-flag".into()],
                &mut std::io::sink()
            )),
            2
        );
        assert_eq!(guarded(|| Err(anyhow::anyhow!("a fault"))), 1);
    }

    /// Each of federate's fourteen phases has a purpose, for the runner's frame.
    #[test]
    fn every_phase_has_a_purpose_for_the_frame() {
        for n in 1..=14 {
            assert!(!purpose(n).is_empty(), "phase {n}");
        }
        assert!(purpose(15).is_empty());
    }

    /// An in-process verb returns the verb's own exit code (21 for a malformed
    /// package), and the environment it set is put back afterwards.
    #[test]
    fn an_in_process_verb_exits_like_goat_and_restores_its_environment() {
        // Run in the directory the tests already run in: the process has one
        // working directory, and other tests read it concurrently.
        let here = std::env::current_dir().unwrap();
        let v = repo().join("ops/federation/vectors");
        let good = v
            .join("compose-full/package-xaa.canonical.json")
            .display()
            .to_string();
        let bad = v.join("malformed/no-signature.json").display().to_string();
        assert_eq!(run_verb_in_process(&here, &[], &["lint".into(), good]), 0);
        // The verb's own value is the run's, for the verb's duration: never the
        // process environment's, and gone afterwards.
        let key = "GOATBUILDER_TEST_VERB_ENV";
        assert_eq!(
            run_verb_in_process(&here, &[(key.into(), "x".into())], &["lint".into(), bad]),
            21
        );
        assert!(
            runenv::var_os(key).is_none(),
            "the verb's environment leaked"
        );
        assert!(
            std::env::var_os(key).is_none(),
            "the verb's environment reached the process"
        );
        assert_eq!(
            run_verb_in_process(&here, &[], &["lint".into(), "/no/such/package".into()]),
            1,
            "a fault exits 1, as in goat"
        );
        // A relative path is relative to the directory the verb runs in (the
        // repository, in the driver), as it is for a shell phase.
        assert_eq!(
            run_verb_in_process(
                &here,
                &[],
                &[
                    "lint".into(),
                    "../../ops/federation/vectors/compose-full/package-xaa.canonical.json".into()
                ]
            ),
            0
        );
    }

    fn fixture() -> std::path::PathBuf {
        repo().join("ops/goatbuilder/fixtures/goatnet-from-scratch/03-boundary-node")
    }

    /// The plan is the script's fourteen phases in order, with phase 11 refusing
    /// when no agreement names a transport, and nothing executed.
    #[test]
    fn dry_run_plans_the_scripts_phases_and_refuses_an_unknown_transport() {
        let held = crate::testdir::path("goatbuilder-federate-");
        let work = held.join("work");
        let work_s = work.display().to_string();
        let fx = fixture();
        let o = Options {
            with: "hello-ally",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&work_s),
            mock: Some(&fx),
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let r = federate(&repo(), &o).unwrap();
        assert_eq!(r.exit, EXIT_OK);
        let phases: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "phase")
            .map(|c| c.detail.as_str())
            .collect();
        assert_eq!(phases.len(), 14, "{phases:?}");
        assert!(phases[0].starts_with("=== Phase 1 [GATE] peering preflight"));
        assert!(phases[1].starts_with("=== Phase 2 [A] prepare what the package measures"));
        assert!(phases[4].starts_with("=== Phase 5 [MANUAL] exchange through the directory"));
        assert!(phases[9].starts_with("=== Phase 10 [MANUAL] review what apply rendered"));
        assert!(
            phases[10].starts_with(
                "=== Phase 11 [GATE] open the transport — REFUSED, no play for 'unknown' (GB-553)"
            ),
            "{}",
            phases[10]
        );
        assert!(phases[12].starts_with("=== Phase 13 [A] federate the SPIRE trust domains"));
        assert!(phases[13].starts_with("=== Phase 14 [GATE] acceptance"));
        let cmds: Vec<&str> = r
            .checks
            .iter()
            .filter(|c| c.name == "cmd")
            .map(|c| c.detail.as_str())
            .collect();
        assert!(
            cmds[8].contains("--edge-group 'hello-ally_edge'"),
            "{}",
            cmds[8]
        );
        assert!(cmds[11].contains("peering-zenoh-edge.yml"));
        // One driver: both plays owe their restarts, and the republisher's run,
        // limited to the edge and our core, restarts them together at its end.
        let (edge, core) = cmds[11].split_once(" peering-zenoh-edge.yml && ").unwrap();
        assert!(
            edge.ends_with(" -e goat_peering_restart_together=true"),
            "{edge}"
        );
        assert!(
            core.contains("--limit 'hello-ally_edge:hello-ally_core'")
                && core.ends_with(" -e goat_peering_restart_together=true peering-republisher.yml"),
            "{core}"
        );
        assert!(!work.exists(), "a plan creates nothing");
    }

    fn phase_11(kind: &str) -> (Vec<String>, String) {
        let work = crate::testdir::path(&format!("goatbuilder-federate-{kind}-"));
        std::fs::create_dir_all(&work).unwrap();
        std::fs::write(
            work.join("agreement.json"),
            format!(r#"{{"transport":{{"kind":"{kind}"}}}}"#),
        )
        .unwrap();
        let work_s = work.display().to_string();
        let fx = fixture();
        let o = Options {
            with: "hello-ally",
            env: None,
            r#as: Some("zagros"),
            edge_group: Some("edge-x"),
            work: Some(&work_s),
            mock: Some(&fx),
            from: 11,
            to: 11,
            dry_run: true,
            table: false,
        };
        let r = federate(&repo(), &o).unwrap();
        let phases = r
            .checks
            .iter()
            .filter(|c| c.name == "phase")
            .map(|c| c.detail.clone())
            .collect();
        let cmd = r
            .checks
            .iter()
            .find(|c| c.name == "cmd")
            .unwrap()
            .detail
            .clone();
        let _ = std::fs::remove_dir_all(&work);
        (phases, cmd)
    }

    #[test]
    fn an_ipsec_agreement_opens_the_ipsec_transport() {
        let (phases, cmd) = phase_11("ipsec-fips");
        assert_eq!(
            phases,
            ["=== Phase 11 [A] open the ipsec-fips transport ==="]
        );
        assert!(cmd.contains("--limit 'edge-x'"), "{cmd}");
        assert!(cmd.ends_with(" peering-edge.yml"), "{cmd}");
    }

    #[test]
    fn a_wireguard_agreement_opens_the_wireguard_transport() {
        let (phases, cmd) = phase_11("wireguard");
        assert_eq!(
            phases,
            ["=== Phase 11 [A] open the wireguard transport ==="]
        );
        assert!(cmd.ends_with(" peering-wg.yml"), "{cmd}");
    }

    /// F-495: a transport with no play refuses and never substitutes one that has.
    /// Its label carries GB-553, so the failed row the run prints is coded.
    #[test]
    fn an_unknown_transport_refuses_and_substitutes_nothing() {
        let (phases, cmd) = phase_11("quic");
        assert_eq!(
            phases,
            ["=== Phase 11 [GATE] open the transport — REFUSED, no play for 'quic' (GB-553) ==="]
        );
        assert!(cmd.trim_end().ends_with("false"), "{cmd}");
    }

    #[test]
    fn an_undeclared_environment_is_refused() {
        let o = Options {
            with: "hello-ally",
            env: Some("nowhere"),
            r#as: None,
            edge_group: None,
            work: None,
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        assert!(federate(&repo(), &o).is_err());
    }

    /// C1 with an empty list: the repository's own config declares no peering, and
    /// an empty list refuses every name rather than passing it.
    #[test]
    fn an_empty_peerings_list_refuses_every_name() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        let o = Options {
            with: "no-such-peer",
            env: None,
            r#as: None,
            edge_group: None,
            work: None,
            mock: None,
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let Err(e) = federate(&repo(), &o) else {
            panic!("an undeclared peering must be refused")
        };
        assert!(e.to_string().contains("declare it first (C1)"), "{e}");
    }

    /// `--mock <fixture>` reads the fixture's flat goatbuilder.yaml: the peering
    /// it declares plans (C1 is satisfied by the fixture), and one it does not
    /// declare is refused. The worked example is the tutorial-3 fixture, so this
    /// also holds the fixture and the verb to the same declaration.
    #[test]
    fn a_mock_fixture_supplies_the_declared_peering() {
        let fx = fixture();
        let held = crate::testdir::path("goatbuilder-federate-mock-");
        let work = held.join("work");
        let work_s = work.display().to_string();
        let declared = Options {
            with: "hello-ally",
            env: None,
            r#as: Some("zagros"),
            edge_group: None,
            work: Some(&work_s),
            mock: Some(&fx),
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let r = federate(&repo(), &declared).unwrap();
        assert_eq!(r.exit, EXIT_OK);
        assert_eq!(r.checks.iter().filter(|c| c.name == "phase").count(), 14);
        let undeclared = Options {
            with: "no-such-peer",
            mock: Some(&fx),
            ..declared
        };
        assert!(
            federate(&repo(), &undeclared).is_err(),
            "an undeclared peering must be refused (C1)"
        );
        let _ = std::fs::remove_dir_all(&work);
    }

    /// A mock executes nothing real, without `--dry-run` as well as with it. The
    /// goat binary below records that it ran; a mock run must leave no such record,
    /// and must not create its working directory.
    #[test]
    fn a_mock_without_dry_run_executes_nothing_and_records_every_phase() {
        let root = crate::testdir::path("goatbuilder-federate-mock-exec-");
        std::fs::create_dir_all(&root).unwrap();
        let sentinel = root.join("ran");
        let stub = root.join("goat-stub");
        crate::test_support::executable(
            &stub,
            &format!("#!/bin/sh\ntouch '{}'\n", sentinel.display()),
        );
        runenv::set("GOAT_BIN", stub.display().to_string());
        let work = root.join("work");
        let work_s = work.display().to_string();
        let fx = fixture();
        let o = Options {
            with: "hello-ally",
            env: None,
            r#as: Some("zagros"),
            edge_group: None,
            work: Some(&work_s),
            mock: Some(&fx),
            from: 1,
            to: 99,
            dry_run: false,
            table: false,
        };
        let r = federate(&repo(), &o).unwrap();
        runenv::unset("GOAT_BIN");
        assert_eq!(r.exit, EXIT_OK);
        assert_eq!(
            r.checks.iter().filter(|c| c.name == "mock").count(),
            14,
            "every phase is recorded, past the MANUAL ones"
        );
        assert!(!sentinel.exists(), "a mock ran a real command");
        assert!(!work.exists(), "a mock created its working directory");
        let _ = std::fs::remove_dir_all(&root);
    }
}
