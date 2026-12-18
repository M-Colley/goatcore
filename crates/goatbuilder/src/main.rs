//! goatbuilder — the build/release command-line for a goat environment.
//!
//! Design of record: docs/design/goatbuilder.md (ADR 1198). The model is
//! declare → converge → verify; this binary only ever declares and verifies,
//! and it enforces the deploy contract C1–C10 in one place. The config it reads
//! is the versioned schema in ops/goatbuilder/schema/, embedded at build time so
//! the contract travels with the tool.
//!
//! This is the first buildable increment: `validate` and `doctor`, the output
//! formats and typed exit codes every later verb shares (contract C10). Each
//! later verb lands in this binary and deletes the script it replaces, behind
//! the parity gate (docs/design/goatbuilder-conformance.md).

mod admin_stores;
mod admit_site;
mod ansible_yaml;
#[cfg(test)]
mod argv_secrets;
mod assay;
mod authorized_keys;
mod awake;
mod billie_machine;
mod bundle;
mod bundle_coverage;
mod complete;
mod config;
mod controller;
mod converger;
mod deprecation;
mod docs;
mod doctor;
mod drift;
mod endstate;
mod envrefs;
mod explain_phase;
mod extract;
mod fastlane;
mod federate;
mod first_bite_machine;
mod forge;
mod fresh;
mod fun;
mod genconfig;
mod goatrope_roles;
mod grow;
mod i18n;
mod image;
mod image_cache;
mod import;
mod inputs;
mod inspect;
mod joinmany;
mod joinnode;
mod labels;
mod ladder;
mod lock;
mod mitigate;
mod obs_targets;
mod output;
mod pins;
mod play_rollback;
mod preflight;
mod progress;
mod promote;
// The pull converger's stage 1 (docs/design/goatbuilder-pull-converger-stages.md):
// tested, and chosen by no verb until stage 4 selects it from `converger:`.
mod endpoint_evidence;
#[cfg_attr(not(test), allow(dead_code))]
mod pull;
mod push;
mod rebuild_check;
mod rebuild_record;
mod redact;
mod registry_token;
mod release;
mod release_deploy;
mod release_file;
mod release_play;
mod reseed;
mod restore_check;
mod rollback;
mod rungraph;
mod runner;
mod runs;
mod scapegoat_machine;
mod scratch;
mod secrets;
mod sensors;
mod services;
mod settings;
mod shared;
mod simple_bn_machine;
mod small_computer;
mod source;
mod standby;
mod standup;
mod survey;
mod tap;
mod tap_machine;
mod targets;
#[cfg(test)]
mod test_support;
#[cfg(test)]
mod testdir;
mod trace;
mod tutor;
mod update;
mod updates_machine;
mod vendor_bridges_machine;
mod verbs;
mod zenoh_stack;

use std::path::PathBuf;

use clap::{CommandFactory, FromArgMatches, Parser, Subcommand, ValueEnum};
use serde::Serialize;

/// Exit codes are the machine contract (C10): a pipeline branches on them.
pub const EXIT_OK: i32 = 0;
/// Refused with a named reason and, where one exists, a recovery command.
pub const EXIT_REFUSED: i32 = 1;
/// Usage, a missing dependency, or an unreadable input.
pub const EXIT_USAGE: i32 = 2;

/// `--ack` names the person on the record (C4). A value that is still a
/// placeholder (`<your name>`, `<name>`) would put that placeholder on the
/// record, so it is refused before anything runs.
fn parse_ack(s: &str) -> Result<String, String> {
    if s.contains('<') && s.contains('>') {
        return Err(format!("`{s}` is still a placeholder: put your own name, for example --ack \"$(git config user.name)\""));
    }
    Ok(s.to_string())
}
/// The verb ran, but some machine is still pending or unknown (C7).
pub const EXIT_NOT_CONVERGED: i32 = 3;

#[derive(Parser, Debug)]
#[command(
    name = "goatbuilder",
    version,
    about = "Build and ship a goat environment: declare, converge, verify — under one deploy contract",
    long_about = None
)]
pub struct Cli {
    /// Output format: a table for a person; JSON or YAML for a program.
    #[arg(short = 'o', long, global = true, value_enum, default_value_t = OutputFormat::Table)]
    pub output: OutputFormat,

    /// The repository root. Defaults to the checkout this binary is run in.
    #[arg(short = 'C', long, global = true, value_name = "DIR")]
    pub repo: Option<PathBuf>,

    /// Confirm a declarative verb without prompting (for automation).
    #[arg(long, global = true)]
    pub yes: bool,

    /// Refuse any run that would need to fast-forward the checkout (strict C3).
    #[arg(long, global = true)]
    pub frozen: bool,

    /// An islanded site: do not fetch the trunk; judge the checkout against the
    /// cached one, and record the run as offline (C3; ops/scripts/fresh-source.sh).
    #[arg(long, global = true)]
    pub offline: bool,

    /// Run against a fixture directory instead of hosts: no registry, no
    /// transport, deterministic (goatbuilder-conformance.md §"The fixture").
    #[arg(long, global = true, value_name = "DIR")]
    pub mock: Option<PathBuf>,

    /// Language for help and error explanations (a tag such as fr, uk, de);
    /// output a pipeline reads stays English. Default: the OS locale.
    #[arg(long, global = true, env = "GOAT_LANG", value_name = "TAG")]
    pub lang: Option<String>,

    /// Color the table's ok/FAIL glyph and verdict (auto|always|never). `auto`
    /// colors only a terminal; NO_COLOR and CLICOLOR_FORCE override. JSON and
    /// YAML are never colored.
    #[arg(long, global = true, value_enum, default_value_t = output::ColorChoice::Auto)]
    pub color: output::ColorChoice,

    /// Show more while a command runs, on stderr: -v adds the full output of
    /// the tools underneath (ansible, the scripts), -vv also every command run
    /// and the name and source of each setting and input it reads, never a
    /// value. The default shows one line per step. The whole
    /// output always goes to the run's log, output.log, whose path prints at
    /// the start of a run with steps and on any failure. -o json|yaml stays a
    /// clean document at every level. RUST_LOG still sets the trace filter.
    #[arg(long, short = 'v', global = true, action = clap::ArgAction::Count, conflicts_with = "quiet")]
    pub verbose: u8,

    /// Show only failures on stderr, and only the verdict and the problems in
    /// the table. Each failure prints in full, as at every level.
    #[arg(long, short = 'q', global = true)]
    pub quiet: bool,

    /// How progress reaches stderr: text for a person, or json, one event per
    /// line (goatbuilder.progress/v1: run-start, graph, step-start,
    /// step-running, step-finish, run-finish) for a program, with the tools' output in the
    /// run's log only. Results stay on stdout either way.
    #[arg(long, global = true, value_enum, default_value_t = ProgressFormat::Text)]
    pub progress: ProgressFormat,

    /// Seconds to bound the connect/reach phase before failing fast — the one
    /// phase that can block on an unreachable host (`update`'s fetch of the
    /// served version). Does NOT cap a play's own run or the binary download
    /// (stall-bounded). Also reads GOATBUILDER_TIMEOUT.
    #[arg(long, global = true, env = "GOATBUILDER_TIMEOUT", value_name = "SECS")]
    pub timeout: Option<u64>,

    #[command(subcommand)]
    pub cmd: Cmd,
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, ValueEnum)]
pub enum ProgressFormat {
    Text,
    Json,
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, ValueEnum)]
pub enum OutputFormat {
    Table,
    Json,
    Yaml,
}

#[derive(Subcommand, Debug)]
// `federate` carries the flags of its stages and confirmations; parsed once
// per run, its size does not matter.
#[allow(clippy::large_enum_variant)]
pub enum Cmd {
    /// Check a config against the versioned schema and the cross-field rules, offline.
    Validate {
        /// The config file. Defaults to ops/goatbuilder/goatbuilder.yaml under the repo,
        /// or goatlite.yaml at its root when the checkout has no config of its own.
        config: Option<PathBuf>,
    },
    /// Probe what a run needs before anything is cut: deps, checkout freshness,
    /// each environment's transport, and that every component's playbook
    /// resolves to a definite target mode.
    Doctor {
        /// Limit the environment checks to one environment.
        #[arg(long)]
        env: Option<String>,
        /// Also scan every input a standup of this site will reach (role asserts,
        /// `| mandatory`, the secrets its plays template) and list each one that is
        /// missing, all at once, before any host is touched.
        #[arg(long)]
        site: Option<String>,
        /// Print every check, not only the problems. `-o json` always has them all.
        #[arg(long)]
        all: bool,
        /// Check the stored credentials as well: the AWS profile, and whether a
        /// 1Password session is open. Either can prompt you (a Keychain or
        /// biometric prompt, or a wait on a passphrase), so a plain run reads
        /// only what is declared on this machine and prompts for nothing.
        #[arg(long)]
        credentials: bool,
        /// Require the browser tests' toolchain (the console's Playwright suite
        /// the release's live rows run). Without this flag a missing toolchain
        /// is a note, not a failure.
        #[arg(long)]
        browser_tests: bool,
        /// Check the site's machines of one target type (ops/goatbuilder/targets/)
        /// instead: the platform family each declares, and that the type's plays
        /// are in this tree. Reads only; reaches no host. Needs --site
        #[arg(long, requires = "site")]
        target: Option<String>,
        /// With --target: check this machine alone, by its inventory name
        #[arg(long, requires = "target")]
        node: Option<String>,
        /// With --target: also read each machine over Ansible and check the end
        /// state its type declares (a network tap's), and, as root, that of each
        /// machine of the small-computer family against what its model delivers.
        /// It changes nothing
        #[arg(long, requires = "target")]
        live: bool,
    },
    /// Build a model's golden path one proven step at a time (rpi5: ops/rpi-base-image)
    ///
    /// The model's own builder runs each step, or its directions are printed
    /// where a person is needed; each step runs only once the step before it
    /// is proven, and its own result is read after. A step whose result holds
    /// already runs nothing. With no --step, every proof that can be read is
    /// read and the next step is named; nothing is changed, and it exits 3
    /// until the last step's proof holds. A step that is refused or fails
    /// exits 1.
    Image {
        /// The model: a platform of ops/bootstrap/hardware-classes.yaml whose
        /// builder goatbuilder wraps (rpi5)
        model: String,
        /// Run this step (after its prerequisite step's proof is read), then read its proof
        #[arg(long)]
        step: Option<String>,
        /// With --step: read the step's proof only, and run nothing
        #[arg(long, requires = "step")]
        check: bool,
        /// The machine, as ssh reaches it (user@address)
        #[arg(long)]
        host: Option<String>,
        /// The card to flash or read back: a whole disk (/dev/sdX, /dev/mmcblkN, /dev/diskN)
        #[arg(long)]
        device: Option<String>,
        /// The golden image file, if it is not in $IMAGES_DIR or ~/Downloads
        #[arg(long)]
        image: Option<PathBuf>,
        /// How the root unlocks at boot
        #[arg(long, value_enum, default_value = "yubikey")]
        unlock: image::Unlock,
        /// Encrypt over SSH into the initramfs (03b), not at the console
        #[arg(long)]
        headless: bool,
        /// Print the steps, what each runs and what proves it; run and read nothing
        #[arg(long)]
        dry_run: bool,
        /// The Ubuntu release to build (24.04); needed when the model's builder builds more than one
        #[arg(long)]
        ubuntu: Option<String>,
        // Its own function, so the command tree's one large function grows by a call, not an argument.
        #[command(flatten)]
        keys: image::KeyArgs,
    },
    /// Declared against recorded, per machine: converged, pending or unknown
    /// (C7, C8). Reads only. Exit 3 while any machine is not converged.
    Status {
        /// The environment to read.
        #[arg(long)]
        env: String,
        /// One component; default every component declared for the environment.
        #[arg(long)]
        component: Option<String>,
    },
    /// Put the pin main declares onto one environment and prove it: resolve
    /// the component and the environment's groups from the pins, the play and
    /// its target mode, every secret the play templates, the transport; run the
    /// play through ansible-preflight; read the deploy ledger back from every
    /// host and call it done only when the newest row names the declared
    /// digest with action=deploy (C7). On a fixture (`--mock`) the scripted
    /// converger stands in for the hosts.
    Deploy {
        /// The environment (the pins' goatnet key) to converge.
        #[arg(long)]
        env: String,
        /// One component. Required on real hosts; on a fixture, default every component declared for the environment.
        #[arg(long)]
        component: Option<String>,
        /// Who is declaring (C4: every declaration and record carries the actor);
        /// with --skip-rung, the operator the skip is attributed to.
        #[arg(long, value_name = "NAME", default_value = "", value_parser = parse_ack)]
        ack: String,
        /// One member group of the environment instead of every member.
        #[arg(long)]
        group: Option<String>,
        /// One machine of --group, by its inventory name: the play and the
        /// reading back touch no other. Real hosts only
        #[arg(long, requires = "group")]
        node: Option<String>,
        /// Decide everything and print it; touch no host.
        #[arg(long)]
        dry_run: bool,
        /// Skip the play; only read the ledgers back.
        #[arg(long)]
        verify_only: bool,
        /// Deploy above a rung of the release ladder (ADR 1120, GB-373) whose
        /// rung below has not run this digest. Needs --reason and --ack; both
        /// are written into the deploy ledger row (ladder_skip).
        #[arg(long)]
        skip_rung: bool,
        /// With --skip-rung: why the rung below is skipped.
        #[arg(long, value_name = "WHY", default_value = "")]
        reason: String,
    },
    /// Before a rollout, the readiness and reversibility readout (ADR 1211):
    /// three facts — State (stateless | stateful), Rollback (pin-revert |
    /// restore-required | none) and Scope (single | coupled) — declared per
    /// component and FAIL-CLOSED when undeclared, with the readiness half the
    /// other verbs prove (ref pullable, pins --check, the secrets gate, fresh
    /// source, the declared end state) and a validation of the rollback fact
    /// (rollback --dry-run for pin-revert, the retention window for
    /// restore-required). `deploy` runs it first; honesty-graded, never a false
    /// green. Reads only; exit 3 when not clean.
    Preflight {
        /// The component (a fleet-pins key).
        component: String,
        /// The environment (the pins' goatnet key).
        #[arg(long)]
        env: String,
        /// On real hosts: the `site:` whose ledger the rollback validation reads
        /// (as `ops/ansible/group_vars` names it), so one goatnet's reversibility is checked and no other.
        #[arg(long, value_name = "SITE")]
        site: Option<String>,
    },
    /// Take a release candidate from a tag on main through the dev goatnet's
    /// live validation to the preprod rung (ADR 1173); after the soak, with
    /// `--from prod`, graduate it, fold it into fleet:, deploy prod and
    /// re-verify every rung. Replaces ops/scripts/rc.sh step for step.
    Release {
        /// The component (a fleet-pins key).
        component: String,
        /// X.Y.Z — the version to cut (or pass --tag to validate an existing tag).
        #[arg(long)]
        version: Option<String>,
        /// The rc number; default the next free one on origin.
        #[arg(long)]
        rc: Option<u32>,
        /// Who nominates (required: a candidate reaches preprod and is attributed).
        #[arg(long, value_name = "NAME", default_value = "", value_parser = parse_ack)]
        ack: String,
        /// Resume at a step: tag | dev | rows | preprod | preprod-rows | prod
        /// (preprod-rows: preprod already runs the tag; redo only its deploy
        /// check, live rows and evidence, without reopening the record or re-pinning).
        #[arg(long, default_value = "tag")]
        from: String,
        /// An existing tag to validate as-is instead of cutting one.
        #[arg(long)]
        tag: Option<String>,
        /// Print every command; mutate nothing.
        #[arg(long)]
        dry_run: bool,
    },
    /// Roll a deployed component back to its N-th most recent ref, by artifact
    /// type, reading the on-host ledger as the source of truth (ADR 1060).
    /// Replaces ops/scripts/rollback.sh: exit 3 refused unsafe (data, cert,
    /// forward-only, reversible:false), 4 guided (config, acl).
    Rollback {
        /// The component (an Ansible role with a deploy-history.yml, or a release
        /// component of the pins).
        component: String,
        /// Steps back (1..7; a release component: 1).
        #[arg(default_value_t = 1)]
        n: u32,
        /// Show the deploy history, newest first (host ledger if reachable, else in-repo).
        #[arg(long)]
        list: bool,
        /// Show the running ref and the artifact type per host.
        #[arg(long)]
        status: bool,
        /// Print the remote shell each host would run; touch nothing.
        #[arg(long)]
        dry_run: bool,
        /// The environment, on a fixture (`--mock`): the rollback declares the
        /// earlier ref there and converges it (C9). Real hosts read it from the ledger.
        #[arg(long)]
        env: Option<String>,
        /// On real hosts: only the `hosts:` entries of deploy-history.yml with this
        /// `site:`, so one goatnet is rolled back and no other.
        #[arg(long, value_name = "SITE")]
        site: Option<String>,
        /// Who is declaring, on a fixture (C4: the declaration and every record carry the actor).
        #[arg(long, value_name = "NAME", default_value = "", value_parser = parse_ack)]
        ack: String,
    },
    /// One command from a merged commit to every goatnet (ADR 1127): the
    /// deliberate exception to the ladder. Replaces ops/scripts/fastlane.sh
    /// step for step; refuses an unpinned digest or an open graduation set,
    /// and runs the deploys through this binary.
    Fastlane {
        /// The component (a fleet-pins key).
        component: String,
        /// The sha-tag or full ref CI built from a merged commit.
        #[arg(long, value_name = "REF", default_value = "")]
        r#ref: String,
        /// Why this cannot wait for the ladder (recorded).
        #[arg(long, default_value = "")]
        reason: String,
        /// Who ships it (required: a fastlane reaches production).
        #[arg(long, value_name = "NAME", default_value = "", value_parser = parse_ack)]
        ack: String,
        /// Resolve and report; stop before any mutation.
        #[arg(long)]
        dry_run: bool,
        /// Land the pin only; deploy per goatnet afterwards.
        #[arg(long)]
        no_deploy: bool,
    },
    /// The switch that takes one component off the network while its fix is
    /// built (ADR 1340 decision 2). `--list`: every component's mitigation
    /// stanza from fleet-pins.yaml, its exposure, its switch and what the switch
    /// breaks. Reads only. Throwing and lifting a switch are designed, not built
    Mitigate {
        /// Every component's exposure, switch and degrades sentence.
        #[arg(long, required = true)]
        list: bool,
    },
    /// A site from nothing to verified: the standup's phases in the doctrine's
    /// order with a fail-closed gate at each end, the observability host as a
    /// parallel leg, the rescue classes and the cross-goatnet surfaces last
    /// (ADR 1183). Replaces ops/scripts/goat-standup.sh step for step. On a
    /// fixture (`--mock`) every component of every class is converged by the
    /// scripted converger and the declared → verified time is the one-hour
    /// goatnet's measure.
    Standup {
        /// The environment (goatnet) the site belongs to.
        env: String,
        /// The site id (the `site_id` in the site's group_vars).
        #[arg(long)]
        site: Option<String>,
        /// Topology profile, lan|internet; default read from the site's config.
        #[arg(long)]
        profile: Option<String>,
        /// Who is declaring (C4). Phase 14 passes it to the deploy of a
        /// listed service whose rollout is not cleanly reversible (ADR 1211),
        /// which a run needs it for and records in the ledger row.
        #[arg(long, value_name = "NAME", default_value = "", value_parser = parse_ack)]
        ack: String,
        /// Resume from this phase, 1..14 (every phase is idempotent).
        #[arg(long, default_value_t = 1, value_parser = standup::phase_arg)]
        from: u32,
        /// Stop after this phase, 1..14.
        #[arg(long, default_value_t = 14, value_parser = standup::phase_arg)]
        to: u32,
        /// Build no observability host even when the site declares one.
        #[arg(long)]
        skip_obs: bool,
        /// Run only the observability legs, in the foreground.
        #[arg(long)]
        obs_only: bool,
        /// Print every phase and command; run nothing.
        #[arg(long)]
        dry_run: bool,
        /// How the steps run: max-speed (the default), everything the graph
        /// allows side by side: the observability legs and the image pull
        /// beside the phases, phase 12 in waves (ops/goatbuilder/standup-dag.yaml);
        /// or sequential, one step at a time.
        #[arg(long, value_enum)]
        mode: Option<standup::RunMode>,
        /// Kept for one release: --mode max-speed.
        #[arg(long, conflicts_with = "mode")]
        parallel: bool,
        /// The view of the run's graph drawn before its first step: main (one
        /// node per phase, the legs and their joins; a run's default) or
        /// detailed (every step, and which run together; --dry-run's default).
        #[arg(long, value_enum)]
        graph: Option<standup::GraphView>,
        /// The characters the graph is drawn in: auto (box drawing on a UTF-8
        /// terminal; ASCII when the locale is not UTF-8, NO_COLOR is set or
        /// TERM is dumb), unicode or ascii.
        #[arg(long, value_enum, default_value_t = rungraph::Charset::Auto)]
        graph_charset: rungraph::Charset,
        /// A site bundle (goatbuilder bundle): its images are loaded on the
        /// hosts before the pre-pull, which then fetches only what the bundle
        /// lacked and names each one. Refused before phase 1 when it is not this
        /// run's (GB-458).
        #[arg(long, value_name = "DIR")]
        bundle: Option<PathBuf>,
        /// Run the acceptance phase (13) on a goatlite, where it is off by
        /// default; `goatbuilder assay <site>` runs it on its own. Every other
        /// goatnet runs it always.
        #[arg(long)]
        check: bool,
        /// Show the single-use setup key phase 6 makes, once, at the end of
        /// the run, to this terminal only. Without it the key is never shown;
        /// no log ever holds it. Refused when stderr is not a terminal (GB-434).
        #[arg(long)]
        show_setup_key: bool,
    },
    /// A site from verified to nothing — standup's mirror, records kept (a
    /// burn-down appends teardown rows, never erases). On a fixture (`--mock`)
    /// it rehearses the burn-down in reverse phase order; on real hosts it
    /// prints the order and refuses to execute until each phase declares its
    /// teardown play (docs/design/goatbuilder-speed.md).
    Teardown {
        /// The environment (goatnet) the site belongs to.
        env: String,
        /// The site id.
        #[arg(long)]
        site: String,
        /// Topology profile, lan|internet; default read from the site's config.
        #[arg(long)]
        profile: Option<String>,
        /// Print the burn-down order; run nothing.
        #[arg(long)]
        dry_run: bool,
        /// Stop the services only (compose-down steps, volumes kept) and leave
        /// every step that holds data, or is not built, in place.
        #[arg(long)]
        services: bool,
        /// First standup phase to take down, 1..14.
        #[arg(long, default_value_t = 1, value_parser = standup::phase_arg)]
        from: u32,
        /// Last standup phase to take down, 1..14.
        #[arg(long, default_value_t = 14, value_parser = standup::phase_arg)]
        to: u32,
        /// How the stops run, on the stand-up's graph with every edge reversed:
        /// sequential (the default), one stop at a time in the reverse of the
        /// stand-up's order; or max-speed, every stop nothing still needs side
        /// by side, layer by layer.
        #[arg(long, value_enum)]
        mode: Option<standup::RunMode>,
        /// The view of the teardown's graph drawn before its first stop: main (a
        /// run's default) or detailed (every stop; --dry-run's default).
        #[arg(long, value_enum)]
        graph: Option<standup::GraphView>,
        /// The characters the graph is drawn in: auto (box drawing on a UTF-8
        /// terminal; ASCII when the locale is not UTF-8, NO_COLOR is set or
        /// TERM is dumb), unicode or ascii.
        #[arg(long, value_enum, default_value_t = rungraph::Charset::Auto)]
        graph_charset: rungraph::Charset,
    },
    /// One more machine of a class at a live site, declared → converged →
    /// verified: the node-addition sequence of
    /// docs/tutorials/02-first-federated-node.md as numbered phases with its
    /// gates (reach, key, repo work first, baseline, kernel WireGuard before and
    /// after enrolment, the kernel ACL plane as the enrolment gate, the class's
    /// converge, acceptance).
    JoinNode {
        /// The environment (goatnet).
        env: String,
        /// The site the node joins.
        #[arg(long)]
        site: String,
        /// The node's inventory name.
        #[arg(long)]
        node: String,
        // The machine class: its help names the type files this build carries.
        #[arg(long, help = targets::class_help())]
        class: String,
        /// The node's LAN address (required to run; phase 1 says how to find it).
        /// Not taken with `--via usb`.
        #[arg(long)]
        address: Option<String>,
        /// Another machine of the same site and class, joined in the same run:
        /// <node>=<address>. Repeat for each. --mode sequential joins them one
        /// after another; --mode max-speed joins them side by side, each its own
        /// leg and log, the phases that write the mesh account (10) and a core
        /// machine's replication set (13) one machine at a time.
        #[arg(long = "and", value_name = "NODE=ADDRESS", conflicts_with_all = ["reseed", "slots"])]
        and: Vec<String>,
        /// A site bundle (goatbuilder bundle): its images are loaded on the
        /// node first in phase 13, whose plays then pull only what the bundle
        /// lacked. Refused before phase 1 when it is not this run's (GB-458).
        #[arg(long, value_name = "DIR")]
        bundle: Option<PathBuf>,
        /// The env var holding the node's first-login password (default <SITE>_NODE_PASS).
        #[arg(long)]
        pass_var: Option<String>,
        /// How this machine reaches the goatnet's hosts: `mesh` (this machine is on
        /// its mesh) or `door` (through its env door; the plan opens it first).
        /// `usb`, with `--class phone`: the node over the Android debug bridge
        /// until it is enrolled, the goatnet's other hosts over the mesh.
        #[arg(long, default_value = "mesh", value_parser = ["mesh", "door", "usb"])]
        via: String,
        /// Resume from this phase. Phase 0, the read-only goatnet readiness check, runs first unless --from is 1 or later.
        #[arg(long, default_value_t = 0)]
        from: u32,
        /// Stop after this phase.
        #[arg(long, default_value_t = 99)]
        to: u32,
        /// Print every phase and command; run nothing.
        #[arg(long)]
        dry_run: bool,
        /// How the steps run: sequential or max-speed. join-node's graph is a
        /// chain of its phases until its edges are proved, so both run today's
        /// order; the graph drawn before the first step says so.
        #[arg(long, value_enum)]
        mode: Option<standup::RunMode>,
        /// The view of the run's graph drawn before its first step: main (a
        /// run's default) or detailed (every step; --dry-run's default).
        #[arg(long, value_enum)]
        graph: Option<standup::GraphView>,
        /// The characters the graph is drawn in: auto (box drawing on a UTF-8
        /// terminal; ASCII when the locale is not UTF-8, NO_COLOR is set or
        /// TERM is dumb), unicode or ascii.
        #[arg(long, value_enum, default_value_t = rungraph::Charset::Auto)]
        graph_charset: rungraph::Charset,
        /// Rebuild the node from its founder after a slot it needs was lost (a
        /// joiner site or a phone cut off past its slot cap): eight steps,
        /// journaled, resumed where one refused. Rows only the node holds are
        /// exported first and replayed after the copy, never dropped silently.
        /// `--from`/`--to` count those steps. Takes the node's mesh address
        /// from the mesh inventory.
        #[arg(long)]
        reseed: bool,
        /// List every Spock subscription and slot of the node, each slot's
        /// wal_status read where it lives (the node, its founder, each --peer),
        /// and name the ones that cannot recover (refused GB-387 when one is
        /// lost). Reads only; needs no --yes.
        #[arg(long, conflicts_with = "reseed")]
        slots: bool,
        /// Another site the node replicates with, whose side of the slots
        /// `--slots` and `--reseed` also read (at its first host in the mesh
        /// inventory). Repeat for each.
        #[arg(long)]
        peer: Vec<String>,
        /// With `--reseed`: the digest the export step (or the replay step)
        /// printed, after reading the file it names. Those steps refuse until
        /// the rows only the node holds, or the rows not written back, are
        /// accepted.
        #[arg(long)]
        accept: Option<String>,
        /// Who accepts the risk of a service the type lists whose rollout is
        /// not cleanly reversible (ADR 1211): phase 13 passes it to that
        /// service's deploy, which records it in the ledger row. A run needs it
        /// for such a service and refuses before its first phase without it.
        #[arg(long, value_name = "NAME", default_value = "", value_parser = parse_ack)]
        ack: String,
    },
    /// At the goatnet's hub, admit a site to join (ADR 1205 D9, ADR 1309):
    /// writes an admit_site directive into the hub's ledger, which every
    /// site's spock-hub-directives timer applies. join-node (phase 0) and the
    /// Spock wiring refuse a site the hub has not admitted (GB-646). The hub is
    /// the one the site's group_vars name (goatnet_hub_site); `--dry-run`
    /// prints the play it would run and writes nothing.
    AdmitSite {
        /// The environment (goatnet).
        env: String,
        /// The site to admit, by its site id (as join-node's --site).
        #[arg(long)]
        site: String,
        /// Why the site is admitted; recorded with the directive.
        #[arg(long, value_name = "WHY")]
        reason: String,
        /// Until when: an RFC 3339 time with its offset, ahead of now
        /// (e.g. 2026-12-15T00:00:00+00:00). After it the site can no longer
        /// enter; a site already joined keeps replicating.
        #[arg(long, value_name = "TIME")]
        expires: String,
        /// Who issues the directive, recorded as its actor (C4).
        #[arg(long, value_name = "NAME", value_parser = parse_ack)]
        ack: String,
        /// How this machine reaches the hub: mesh, or door (its env door).
        #[arg(long, default_value = "mesh", value_parser = ["mesh", "door"])]
        via: String,
        /// Decide and print the play; write nothing.
        #[arg(long)]
        dry_run: bool,
    },
    /// The data-only check on a restore in an eviction rebuild (ADR 1319
    /// decision 9): walks a restored directory, or one file, and refuses
    /// executables and scripts, private keys and certificates, SSH keys and
    /// authorized_keys, container images and archives it cannot look inside,
    /// systemd units, cron entries, links and setuid files, naming each path
    /// (GB-674). gzip is read through. With --kind postgres, a pg_dump archive
    /// holding anything but tables and their rows, or rows of an identity
    /// table, is refused. Reads only
    #[command(name = "restore-check")]
    RestoreCheck {
        /// The restored directory, staged before it is loaded, or one file.
        path: PathBuf,
        /// What the restore is: files (an object or file store), or postgres
        /// (a pg_dump custom or directory archive, listed with pg_restore).
        #[arg(long, value_parser = ["files", "postgres"])]
        kind: String,
        /// Print one canonical goat-restore-check/v1 JSON object (RFC 8785)
        /// for the validation record.
        #[arg(long)]
        json: bool,
    },
    /// One site's people, machines and processes as a signed extract, the only
    /// thing a rebuilt site carries over (ADR 1237 D1/D2): read at the hub in one
    /// read-only transaction per store, written as <site>-<UTC time>.extract.json
    /// (goat-site-extract/v1) and signed with the signer's hardware key, who must
    /// be on goatnet_rebuild_approvers (GB-652). Refused while any live mesh peer
    /// has no provenance row naming its site (GB-651). Beside it,
    /// <site>-<UTC time>.drift.json (goat-site-drift/v1), signed the same way,
    /// lists every NetBird setting the configuration does not declare; nothing
    /// applies it (ADR 1319 decision 5).
    Extract {
        /// The environment (goatnet).
        env: String,
        /// The site to extract, by its site id.
        #[arg(long)]
        site: String,
        /// Who signs: a handle on goatnet_rebuild_approvers.
        #[arg(long, value_name = "HANDLE")]
        signer: String,
        /// The signer's FIDO2 SSH key (its private key handle or its .pub with
        /// the key in the agent), the one goatnet_rebuild_approvers lists.
        #[arg(long, value_name = "PATH")]
        key: PathBuf,
        /// The directory to write the extract and its signature in.
        #[arg(long, value_name = "DIR")]
        out: Option<PathBuf>,
        /// Read the site's own stores instead of the hub's: the file says
        /// "source": "site", evidence only for the import (ADR 1237 D2).
        #[arg(long)]
        at_site: bool,
        /// How this machine reaches the hosts: mesh, or door (its env door).
        #[arg(long, default_value = "mesh", value_parser = ["mesh", "door"])]
        via: String,
        /// Decide and print the play; read nothing.
        #[arg(long)]
        dry_run: bool,
        /// The rebuild's mode, signed into the file (ADR 1319 decision 1):
        /// hygiene (routine upkeep) or eviction (a presumed compromise).
        #[arg(long, value_name = "hygiene|eviction")]
        mode: String,
        /// For an eviction: the sites presumed compromised, comma-separated; it
        /// names the site being rebuilt.
        #[arg(long, value_name = "SITE,...", value_delimiter = ',')]
        scope: Vec<String>,
        /// For an eviction: the earliest time the compromise is presumed to have
        /// begun, RFC 3339.
        #[arg(long, value_name = "TIME")]
        compromised_since: Option<String>,
    },
    /// The evidence a machine needs before it re-enrols in an eviction rebuild
    /// (ADR 1319 decision 6): `verify` gives each signed
    /// goat-endpoint-evidence/v1 record its verdict, accepted or held (GB-676).
    /// Reads only
    #[command(name = "endpoint-evidence")]
    EndpointEvidence {
        #[command(subcommand)]
        what: EndpointEvidenceCmd,
    },
    /// The root-of-trust check an eviction rebuild passes before the first site
    /// is burnt down (ADR 1319 decision 8): the release, images, configuration
    /// commits, approvers' keys, offline CA and administrative workstation, each
    /// PASS, FAIL or NOT BUILT. Exit 0 only when every row passes; otherwise
    /// refused, naming each row (GB-673). A hygiene rebuild needs no such check.
    /// Reads only
    #[command(name = "rebuild-check")]
    RebuildCheck {
        /// The environment (goatnet).
        env: String,
        /// The rebuild's mode: eviction, or hygiene (which needs no check).
        #[arg(long, value_parser = ["eviction", "hygiene"])]
        mode: String,
        /// The downloaded release the rebuild runs: its files and `.sha256`s.
        #[arg(long, value_name = "DIR", required_if_eq("mode", "eviction"))]
        release_dir: Option<PathBuf>,
        /// The release's version: its tag is `goatbuilder/v<version>`, or
        /// `goat-cli-v<version>` for goat.
        #[arg(long, required_if_eq("mode", "eviction"))]
        version: Option<String>,
        /// The release's offline verification bundle (ADR 1317).
        #[arg(long, value_name = "BUNDLE", required_if_eq("mode", "eviction"))]
        bundle: Option<PathBuf>,
        /// When the intruder may first have been in (RFC 3339, e.g.
        /// 2026-01-31T00:00:00Z): every signed record must be made after it.
        #[arg(long, value_name = "TIME", required_if_eq("mode", "eviction"))]
        compromised_since: Option<String>,
        /// The sites presumed compromised, comma-separated, as extract
        /// --mode eviction takes them: every signed record must name the same.
        #[arg(
            long,
            value_name = "SITE,...",
            value_delimiter = ',',
            required_if_eq("mode", "eviction")
        )]
        scope: Vec<String>,
        /// The administrative workstation's goat-rebuild-workstation/v1
        /// record, signed by its operator beside it (<FILE>.sig).
        #[arg(long, value_name = "FILE")]
        workstation: Option<PathBuf>,
        /// The offline CA's goat-rebuild-custody/v1 record, signed by its
        /// custodian beside it (<FILE>.sig).
        #[arg(long, value_name = "FILE")]
        ca_custody: Option<PathBuf>,
        /// One approver's goat-rebuild-token/v1 statement, signed beside it
        /// (<FILE>.sig); once per approver.
        #[arg(long, value_name = "FILE")]
        token_statement: Vec<PathBuf>,
        /// Print one canonical goat-root-of-trust/v1 JSON object (RFC 8785)
        /// for the validation record and the review page.
        #[arg(long)]
        json: bool,
    },
    /// Comb a rebuilt site's extract (ADR 1237 D3/D4): verify its signature and
    /// that it is this goatnet's, this site's and the hub's (GB-675), sort each
    /// person, machine and process into a tier, run the machine checks the
    /// extract can answer and list its indicators of concern, then write the
    /// signed validation record <site>-<UTC time>.validation.json
    /// (goat-rebuild-validation/v1). The hub's copy of each element is read
    /// (still enrolled, not revoked) unless --offline. Report-only: nothing is
    /// held or released.
    Import {
        /// The environment (goatnet).
        env: String,
        /// The site whose extract this is, by its site id.
        #[arg(long)]
        site: String,
        /// The extract, <site>-<UTC time>.extract.json, its .sig beside it.
        #[arg(long, value_name = "FILE")]
        extract: PathBuf,
        /// Who runs the import and signs its record: a handle on
        /// goatnet_rebuild_approvers.
        #[arg(long, value_name = "HANDLE")]
        signer: String,
        /// The signer's FIDO2 SSH key, the one goatnet_rebuild_approvers lists.
        #[arg(long, value_name = "PATH")]
        key: PathBuf,
        /// The directory to write the validation record and its signature in.
        #[arg(long, value_name = "DIR")]
        out: Option<PathBuf>,
        /// A credential, key or group changed within this many days before the
        /// extract is an indicator of concern.
        #[arg(long, default_value_t = 7, value_name = "DAYS")]
        recent_change_days: i64,
        /// A machine unseen for longer than this many days is dormant.
        #[arg(long, default_value_t = 14, value_name = "DAYS")]
        dormancy_days: i64,
        /// Verify and comb; write nothing.
        #[arg(long)]
        dry_run: bool,
        /// Read nothing at the hub, for the everything-down case
        /// (phoenix-import.md §9): the checks that need it are recorded not run.
        #[arg(long)]
        offline: bool,
        /// How this machine reaches the hub: mesh, or door (its env door).
        #[arg(long, default_value = "mesh", value_parser = ["mesh", "door"])]
        via: String,
        /// Approve this review page (<site>-<UTC time>.review.json) as --signer:
        /// writes and signs <page>.approval.json (ADR 1319 decision 10). The
        /// approver is on goatnet_rebuild_approvers, did not sign the extract and
        /// is not on the page (GB-681).
        #[arg(long, value_name = "REVIEW")]
        approve: Option<PathBuf>,
        /// With --approve: privileged element ids to strike, comma-separated; they
        /// stay held.
        #[arg(
            long,
            value_name = "ID,...",
            value_delimiter = ',',
            requires = "approve"
        )]
        strike: Vec<String>,
    },
    /// Build a site's bundle (ADR 1277, docs/design/site-bundle.md): every image
    /// the site's pins name, copied by digest with crane into one OCI layout, and
    /// a manifest of every item, for a stand-up that downloads nothing. With
    /// --ubuntu, a partial mirror of that release's archive holding the site's
    /// packages and their dependencies. Each file the roles download with a
    /// declared digest, fetched into bin/<sha256> and checked.
    Bundle(BundleArgs),
    /// Hand a goatlite over to the full preset (gate row G1): goatlite.yaml grown
    /// into ops/goatbuilder/goatbuilder.yaml with the same values, the generated
    /// headers taken off the files its render wrote, and goatlite.yaml removed.
    /// Shows the difference first; --dry-run stops there.
    Grow {
        /// Show the full configuration's difference from goatlite.yaml and what
        /// would change; write nothing.
        #[arg(long)]
        dry_run: bool,
    },
    /// A site's obs_scrape_targets written from the LAN addresses the
    /// inventory declares for its core machines (ADR 1326 decision 8):
    /// group_vars/<obs group>/scrape-targets.yml, the one file of the obs group
    /// that sets the list. `--check` compares and exits 1 on a difference.
    ObsTargets {
        /// The site whose core machines are scraped.
        #[arg(long)]
        site: String,
        /// Render and compare with the written file; write nothing.
        #[arg(long, conflicts_with = "dry_run")]
        check: bool,
        /// Show the file it would write; write nothing.
        #[arg(long)]
        dry_run: bool,
    },
    /// A sovereign peering declared, converged and verified (ADR 1157): our
    /// half measured, the packages exchanged through the peering directory, one agreement
    /// composed and verified, the leaves minted from it, the rules rendered by
    /// the one writer, the edge deployed, the transport the agreement chose
    /// opened, acceptance in all four tiers. Replaces
    /// ops/scripts/peering-standup.sh step for step.
    ///
    /// At a terminal, `goatbuilder federate <partner>` is the whole procedure:
    /// it asks for the partner's key and CA fingerprint and the agreement
    /// digest, makes the plan and asks to approve it, shows what our core will
    /// admit and asks again, then carries on through acceptance. A run that
    /// stops resumes where it stopped. Values come from the deployment's
    /// declarations; a FED_* variable set in the environment overrides one.
    ///
    /// Each stage also runs alone: `plan <partner>`, `deploy <partner>`,
    /// `test <partner>`, `status [<partner>]`. `allocate [<peering>]` writes a
    /// peering's values and files for review; `backout <partner>` backs one
    /// peering out and leaves the others as they were; `rotate <partner>
    /// <key>` replaces one key of a running peering.
    /// `goatbuilder federate init|lint|compose|diff|verify|apply` runs one of
    /// the six federation verbs in process, with the flags and exit codes of
    /// `goat federate <verb>`.
    #[command(args_conflicts_with_subcommands = true, subcommand_negates_reqs = true)]
    Federate {
        /// One federation verb, one stage of the one command (`plan`),
        /// `backout <partner>` or `rotate <partner> <key>`, instead of the
        /// whole peering.
        #[command(subcommand)]
        verb: Option<federate::plan::Stage>,
        #[command(flatten)]
        site: Box<federate::verbs::SiteArgs>,
        #[command(flatten)]
        measure: Box<federate::measure::MeasureArgs>,
        #[command(flatten)]
        edge_run: Box<federate::handoff::EdgeRunArgs>,
        /// The peering name (the counterparty, as declared), or a stage run
        /// alone: `status [<partner>]`, `deploy <partner>`, `test <partner>`,
        /// `allocate [<peering>]`.
        #[arg(required = true)]
        with: Option<String>,
        /// The partner, after a stage word; after `allocate`, the one peering to
        /// allocate and render, beside peerings that are still hand-written.
        partner: Option<String>,
        /// deploy: the plan to execute (default <work>/plan.json).
        #[arg(long, value_name = "FILE")]
        plan: Option<std::path::PathBuf>,
        /// deploy: approve exactly this plan hash, after reading the plan.
        /// --yes never approves a plan.
        #[arg(long, value_name = "SHA256")]
        approve_plan: Option<String>,
        /// Phases 5, 6 and 10: confirm the keys, the agreement digest and the
        /// admission here, at this terminal, instead of stopping for them by
        /// hand. The default when both stdin and stderr are a terminal.
        #[arg(long, conflicts_with = "no_confirm")]
        confirm: bool,
        /// Stop at phases 5 and 10 for the steps by hand even at a terminal,
        /// as before confirming at the terminal was the default.
        #[arg(long)]
        no_confirm: bool,
        /// Phase 5: the partner's verifying key, as read aloud on the call.
        #[arg(long, value_name = "BASE64")]
        partner_key: Option<String>,
        /// Phase 5: the partner's CA fingerprint, as read aloud on the call. Give it once
        /// per CA their package names: its current CA and, on package v2 during a planned
        /// rotation, the next CA it announces (ADR 1242).
        #[arg(long, value_name = "SHA256")]
        partner_ca_fingerprint: Vec<String>,
        /// Phase 6: the agreement digest, as compared with the partner.
        #[arg(long, value_name = "SHA256")]
        agreement_digest: Option<String>,
        /// Phase 5: place the package the partner's single pointer named and
        /// the directory held back, after confirming on the call that it is
        /// the package for this peering (its digest, as the stop shows it).
        #[arg(long, value_name = "SHA256")]
        place_pointer_package: Option<String>,
        /// Phase 5: use the partner's new package, signed by the key already
        /// bound (after it rotated its WireGuard key, for example), after
        /// comparing its digest on the call (as the stop shows it). --yes
        /// never confirms it.
        #[arg(long, value_name = "SHA256")]
        accept_partner_package: Option<String>,
        /// Phase 10: approve exactly this admission digest, after reading
        /// what our core will admit. --yes never approves it.
        #[arg(long, value_name = "SHA256")]
        approve_admission: Option<String>,
        /// Phase 10: write what our core would admit for review in a pull
        /// request, and stop.
        #[arg(long)]
        review_in_pr: bool,
        /// The environment the peering is declared on (checked against goatbuilder.yaml peerings:).
        #[arg(long)]
        env: Option<String>,
        /// Which party we are (default: read from the declaration).
        #[arg(long = "as", value_name = "SOVEREIGN")]
        as_party: Option<String>,
        /// The ansible group the edge runs in (default <peering>_edge).
        #[arg(long)]
        edge_group: Option<String>,
        /// The working directory (default $FED_WORK, else /var/lib/goat-federation/<peering>).
        #[arg(long)]
        work: Option<String>,
        /// Resume from this phase.
        #[arg(long, default_value_t = 1)]
        from: u32,
        /// Stop after this phase.
        #[arg(long, default_value_t = 99)]
        to: u32,
        /// Print every phase and command; run nothing.
        #[arg(long)]
        dry_run: bool,
        /// Skip the phases the run journal (<work>/state.json) shows passed,
        /// whose inputs and local outputs are unchanged now; checks and plays
        /// always run again. This is the default; the flag is kept so
        /// scripts that pass it keep working.
        #[arg(long, conflicts_with = "no_resume")]
        resume: bool,
        /// Run every phase in range, even ones the run journal shows passed
        /// with unchanged inputs (the behavior before resuming was the default).
        #[arg(long)]
        no_resume: bool,
        /// `federate test` only: run phase 14 on a session both sides derive from
        /// the agreement, each side's result signed and the partner's verified
        /// under the key bound at phase 5 (default attempt 1). Both sides start
        /// phase 14 within FED_SESSION_WAIT of each other, normally on the same
        /// call, and phase 1's clock check (GB-268) runs first, alone. Without it,
        /// phase 14 is unchanged.
        #[arg(long, value_name = "ATTEMPT", num_args = 0..=1, default_missing_value = "1")]
        bilateral: Option<u32>,
    },
    /// ONE resolution pass with TWO renderings: every listed member's
    /// group_vars pins.yml and every listed goatnet's IntentV1 artifact, from
    /// ops/pins/fleet-pins.yaml. Replaces ops/pins/generate-pins.py byte for
    /// byte. `--check` validates, regenerates and refuses drift, an unsigned or
    /// tampered intent, and a governed pin defined outside pins.yml (exit 1).
    Pins {
        /// Validate + diff instead of writing; exit 1 on drift.
        #[arg(long)]
        check: bool,
    },
    /// Guide and observe release graduation across the goatnet ladder (ADR
    /// 1120, 1125): status, open a candidate, graduate, graduate a set, the
    /// hotfix path, review, readiness, abandon, check. Replaces
    /// ops/release/graduate.py step for step. Nothing here graduates by itself:
    /// a mutation runs only when invoked, prints what it did, and asks for
    /// --yes without a terminal (C10, ADR 1177).
    Promote {
        #[command(subcommand)]
        cmd: promote::Sub,
    },
    /// One holder changes a goatnet at a time (ADR 1294). `lock take <env>
    /// --purpose TEXT --for 4h`, `lock release <env>`, `lock status [<env>]`,
    /// `lock break <env> --reason TEXT`, `lock check <env>`. The record is on the
    /// overlay's `goatnet-locks` branch; join-node, standup, deploy and
    /// ansible-preflight refuse a goatnet another holder has locked (GB-510), and
    /// refuse when the lock cannot be read (GB-517).
    Lock(LockArgs),
    /// A goatnet's state moved to a new shape, site by site, in one command.
    /// `migrate admin-stores <env>`: the admin stores into the one database
    /// `goat_admin` (ADR 1296) through drive.sh, the services' deploys and
    /// their health; stops at the first site that fails and prints its
    /// rollback; a re-run skips finished sites; prints each site's portal and
    /// console downtime, and `--drill` writes it into the drill record.
    Migrate {
        #[command(subcommand)]
        what: MigrateCmd,
    },
    /// Interpret an error: a code (`GB-007`, `X-SSH-001`, `E_OFF_MESH`), or any
    /// error text — this binary's own, or a tool's words it carried (ansible,
    /// ssh, op, aws, git, gh, cosign, docker, netbird). Prints what happened,
    /// why, what to do and where to read more; `-` reads the text from stdin.
    Explain {
        /// A code, or words of the error. `-` reads stdin. A flag (`-o`,
        /// `--lang`) parses wherever it appears; to read text that itself
        /// starts with a hyphen, put `--` before it.
        #[arg(value_name = "CODE|TEXT", num_args = 0..)]
        input: Vec<String>,
        /// Also write the text and its interpretation to ~/.goat/error-reports/
        /// (a file to share when the catalog does not know the error).
        #[arg(long)]
        report: bool,
        /// List every code the catalog knows.
        #[arg(long)]
        list: bool,
    },
    /// Lessons, vimtutor-style: each names the exact command to run against a
    /// throwaway copy of a fixture (or, read-only, against this checkout), then
    /// checks what that command actually did — its exit and its rows — before
    /// the next unlocks. `tutor` shows the lesson you are on and marks it done
    /// when your runs satisfy it; `tutor <n>`, `--list`, `--reset`.
    Tutor {
        /// The lesson to open (1..); default the first not yet done. A finished
        /// lesson opens to read again and changes nothing.
        lesson: Option<u32>,
        /// The same as the number on its own: `tutor --lesson 2`.
        #[arg(long = "lesson", value_name = "N", conflicts_with = "lesson")]
        lesson_flag: Option<u32>,
        /// Every lesson, with done / next / locked / needs-a-newer-build.
        #[arg(long)]
        list: bool,
        /// Start over: a fresh copy of every fixture, no progress.
        #[arg(long)]
        reset: bool,
        /// Where the fixtures' copies, the progress and the run log live
        /// (default $GOATBUILDER_TUTOR, else ~/.goatbuilder/tutor).
        #[arg(long)]
        workspace: Option<PathBuf>,
    },
    /// Hidden (src/fun.rs).
    #[command(hide = true)]
    Make {
        #[arg(num_args = 0.., trailing_var_arg = true, allow_hyphen_values = true)]
        words: Vec<String>,
    },
    /// Hidden (src/fun.rs).
    #[command(hide = true)]
    Argan,
    /// Hidden: the signer and verifier of a phase 14 acceptance result, which
    /// `federate test --bilateral` gives acceptance.sh (src/federate/acceptance.rs).
    #[command(hide = true, name = "acceptance-result")]
    AcceptanceResult {
        #[command(subcommand)]
        cmd: AcceptanceResultCmd,
    },
    /// Hidden: a component's play from its source repository, for
    /// ops/scripts/deploy-component.sh (src/source.rs).
    #[command(hide = true, name = "source-play")]
    SourcePlay {
        component: String,
        /// The script goes on to run the play: a tag taken is recorded.
        #[arg(long)]
        record: bool,
    },
    /// Hidden: a target type's kept source held to its commit again, just
    /// before a phase runs one of its plays (src/targets.rs).
    #[command(hide = true, name = "type-source")]
    TypeSource {
        type_name: String,
        play: String,
        /// The commit the run's plan named; a type file that pins another now is refused.
        #[arg(long)]
        commit: Option<String>,
        /// The pin the run's plan was made with (a tag's), as a digest; a type file whose source: differs now is refused.
        #[arg(long)]
        pin: Option<String>,
    },
    /// Hidden: a release component's fetch and verify, and the verdict on a
    /// host's installed file, for ops/scripts/deploy-component.sh, so both
    /// avenues run one implementation (src/release_deploy.rs).
    #[command(hide = true, name = "release-file")]
    ReleaseFile {
        #[command(subcommand)]
        cmd: release_deploy::ReleaseFileCmd,
    },
    /// The declared secrets posture (ADR 1204): which store is in force
    /// (1password, openbao, sops, git-crypt, env-file, env), what is available,
    /// how to supply what is missing, and the store's own checks. `init --env
    /// <goatnet>` writes the zero-SaaS quickstart's env file: a strong random
    /// value for every variable the goatnet's plays template, 0600, gitignored,
    /// never rotating a value already there. Same module as ops/scripts/with-secrets.
    Secrets {
        /// store | available | missing NAME… | hint NAME… | doctor | init --env GOATNET [--file PATH] [--force] | exec -- CMD…
        #[arg(trailing_var_arg = true, allow_hyphen_values = true, required = true)]
        args: Vec<String>,
    },
    /// Read every host's newest deploy-ledger row for one component and say
    /// whether it names the ref main declares (C7). Reads only; exit 3 while any
    /// host is pending or unknown. The same check `deploy --verify-only` runs.
    Verify {
        /// The component (a fleet-pins key).
        component: String,
        /// The environment (the pins' goatnet key).
        #[arg(long)]
        env: String,
        /// One member group of the environment instead of every member.
        #[arg(long)]
        group: Option<String>,
        /// Print what would be read and the digest required; read nothing.
        #[arg(long)]
        dry_run: bool,
    },
    /// What is different from main right now (C8): main's declared ref against
    /// each host's newest ledger row, for one component or, without one, every
    /// component of the environment, read in one pass per member group. Reads
    /// only; exit 3 on any drift or unreadable host.
    Diff {
        /// The component (a fleet-pins key); omit it for every component.
        component: Option<String>,
        /// The environment (the pins' goatnet key).
        #[arg(long)]
        env: String,
        /// Every component the environment runs (the default without a component).
        #[arg(long, conflicts_with = "component")]
        all: bool,
        /// One member group of the environment instead of every member: a
        /// site's own comparison, which another site's drift does not fail.
        #[arg(long)]
        group: Option<String>,
    },
    /// The runs this machine recorded, newest first: one row per run, with its
    /// id, verb, exit code, number of commands and arguments. Each run of a verb
    /// that drives hosts leaves a record at <state>/runs/<id>/run.json, kept until
    /// you remove it. Reads only.
    Runs {
        #[command(subcommand)]
        sub: Option<RunsCmd>,
        /// Only the runs of this verb (standup, join-node, deploy, federate, ...).
        #[arg(long)]
        verb: Option<String>,
        /// How many runs to list.
        #[arg(long, default_value_t = 20)]
        last: usize,
    },
    /// One recorded run, phase by phase and command by command, each with its
    /// exit code and log, then its inputs with their sources. `-o json` prints the
    /// record itself. Reads only.
    Show {
        /// The run: its id, a unique prefix of it, or `last`.
        run: String,
    },
    /// The deploy ledger as a timeline, newest first, on every host of the
    /// environment (C8): one row per record, with the machine, the time, the
    /// action (deploy or rollback) and the version. Each record's prior version
    /// and the operator who ran it are in `-o json`. Reads only.
    History {
        /// The component (a fleet-pins key or a role with a ledger).
        #[arg(required_unless_present = "component_flag")]
        component: Option<String>,
        /// The component, as a flag (the same as the argument).
        #[arg(
            long = "component",
            value_name = "COMPONENT",
            conflicts_with = "component"
        )]
        component_flag: Option<String>,
        /// The environment (the pins' goatnet key).
        #[arg(long)]
        env: String,
    },
    /// Write what a declarative verb would do to a plan file for review: the
    /// declared refs, the play and target, the ledger, main's commit, the
    /// transport (deploy); the artifact type and the target ref (rollback).
    /// Touches no host's state. Run it as reviewed with `apply`.
    Plan {
        /// deploy | rollback
        verb: String,
        /// The component.
        component: String,
        /// The environment (deploy).
        #[arg(long)]
        env: Option<String>,
        /// One member group (deploy).
        #[arg(long)]
        group: Option<String>,
        /// Steps back (rollback).
        #[arg(long, default_value_t = 1)]
        n: u32,
        /// One goatnet to roll back (rollback), its `site:` in the ledger
        /// (its `site_id`). Required for a component that spans more than
        /// one goatnet; carried in the plan so apply stays narrowed to it.
        #[arg(long)]
        site: Option<String>,
        /// Where to write the plan.
        #[arg(long = "out", value_name = "FILE")]
        out: PathBuf,
    },
    /// Run exactly a reviewed plan. Refuses (exit 1, naming what moved) when
    /// main's declaration, the pins commit, the play or the rollback target
    /// moved since the plan was written; a changed transport is reported, not refused.
    Apply {
        /// The plan file `goatbuilder plan` wrote.
        plan: PathBuf,
    },
    /// Declare what an environment already runs: read every host's ledgers
    /// and propose a pins deviation for each component whose running ref
    /// differs from main's declaration. A report by default; with --yes the
    /// edits are written into a fresh worktree of main for review. Never deploys.
    Adopt {
        /// The environment (the pins' goatnet key).
        #[arg(long)]
        env: String,
    },
    /// Check that a goatnet was built correctly, layer by layer: every
    /// acceptance check that applies to the site, including the checks an
    /// operator runs with the goat CLI. The standup's acceptance phase as its
    /// own command. Reads only; exit 3 while any check fails or cannot answer
    Assay {
        /// The goatnet site (its `ops/ansible/group_vars/<site>_hosts` name).
        site: String,
        /// List the checks that apply to this site, by layer; probe nothing.
        #[arg(long)]
        plan: bool,
        /// Run only these checks, by the names `--plan` prints (comma-separated).
        #[arg(long)]
        only: Option<String>,
        /// Override one value for this run (`k=v`), e.g. `goat_via=user@host`
        /// for a machine that holds the goat context.
        #[arg(long = "var", value_name = "K=V")]
        vars: Vec<String>,
        /// Also write each row's verdict to this file as JSON lines.
        #[arg(long = "rows-out", value_name = "FILE")]
        rows_out: Option<PathBuf>,
        /// Use this value set instead of deriving one from the site's
        /// group_vars (a fixture's, for a rehearsal with --plan).
        #[arg(long, value_name = "FILE")]
        values: Option<PathBuf>,
    },
    /// Check that a goatnet is in its declared end state: every service its own
    /// declarations say it runs is deployed, running, healthy and doing its job,
    /// with its zero-trust edges wired, and nothing runs that it does not declare.
    /// Reads only; exit 3 while anything is off
    Endstate {
        /// The goatnet site (its `ops/ansible/group_vars/<site>_hosts` name).
        site: String,
        /// Grade facts read earlier (`endstate.py observe`) instead of reading the hosts.
        #[arg(long, value_name = "FILE")]
        facts: Option<PathBuf>,
        /// The assay's rows (`goatbuilder assay --rows-out`) for the functional grade,
        /// instead of running the assay first.
        #[arg(long = "assay-rows", value_name = "FILE")]
        assay_rows: Option<PathBuf>,
        /// Skip the assay: the functional grade then reads unknown.
        #[arg(long = "no-assay")]
        no_assay: bool,
        /// A grade nothing can observe (no health signal, no acceptance row) fails too.
        #[arg(long)]
        strict: bool,
        /// Read the declarations from this tree instead of the repository (a fixture).
        #[arg(long, value_name = "DIR")]
        root: Option<PathBuf>,
    },
    /// How consistent the software is inside each goatnet and across the
    /// ladder's goatnets, read in one parallel pass. Reads only.
    ///
    /// Inside a goatnet: main's declared ref against each host's newest ledger
    /// row and the containers it runs from that image (a running one; a stopped
    /// one only on a warm standby with none running), hosts of one goatnet that
    /// disagree, the goat CLI on each host against the one its goatnet serves,
    /// and what goat-get serves against main. Across goatnets: one row per
    /// component, one column per goatnet, with the ladder's grade for every
    /// difference, as promote status grades it. Exit 3 on any drift or anything unread; a
    /// difference the ladder declares is reported, not failed.
    Survey {
        /// One goatnet (repeatable); default the ladder's rungs (dev, preprod, prod).
        #[arg(long = "env", value_name = "GOATNET")]
        envs: Vec<String>,
        /// Every goatnet fleet-pins.yaml declares, not only the ladder's.
        #[arg(long, conflicts_with = "envs")]
        all: bool,
        /// Only the findings inside each goatnet.
        #[arg(long, conflicts_with = "inter")]
        intra: bool,
        /// Only the findings across goatnets, and the matrix.
        #[arg(long)]
        inter: bool,
        /// Also write a self-contained HTML report to this file (or `survey.html` in this directory).
        #[arg(long, value_name = "FILE")]
        html: Option<PathBuf>,
    },
    /// Write the label sheet of a site's machines (ADR 1282), from the inventory.
    /// Reads the inventory only
    ///
    /// A front, a top and a box label for each machine of an inventory group,
    /// with its name, its role in words, its rung, site and location, its
    /// persistent port and that port's MAC (a blank line until `goat_mac` is
    /// declared), and on the box its model and serial. One self-contained HTML file per paper size; print it
    /// from a browser. Every name is held to ADR 1282 first (GB-473), and a
    /// label that cannot be filled is refused (GB-474); nothing is written then.
    Labels(LabelsArgs),
    /// Replace this binary with the release its goatnet serves at
    /// `get.<site>.<zone>/goatbuilder/`: the download is checked against its
    /// `.sha256` and the signed `SHA256SUMS` before anything is touched, and the
    /// swap is atomic. Already current: one row, exit 0. `--check` reads only
    /// (exit 3 when behind). The surface: `GOATBUILDER_UPDATE_URL`, else `--site`
    /// from its group_vars, else the one the last update used.
    #[command(args_conflicts_with_subcommands = true)]
    Update {
        #[command(subcommand)]
        action: Option<UpdateAction>,
        /// The goatnet that serves goatbuilder (its group_vars site).
        #[arg(long)]
        site: Option<String>,
        /// Report running against served; change nothing.
        #[arg(long)]
        check: bool,
        /// Reinstall the running version (re-verifies the checksum); never an older one.
        #[arg(long, conflicts_with = "check")]
        force: bool,
        /// Install the served release even when it is older than this binary.
        #[arg(long, conflicts_with = "check")]
        allow_downgrade: bool,
    },
    /// Print a shell completion script to stdout (`goatbuilder completion zsh >>
    /// ~/.zshrc`). For live candidates a static script cannot know — the sites,
    /// components and goatnets this checkout declares — wire a hook to
    /// `goatbuilder _complete` (see the generated script's header).
    Completion {
        /// The shell to generate for.
        shell: clap_complete::Shell,
    },
    /// The command reference: `goatbuilder docs` points at it; `--markdown`
    /// emits the whole thing, walked from the live command tree so it can never
    /// drift from `--help`.
    Docs {
        /// Emit the full command reference as Markdown (for the committed
        /// reference or offline reading).
        #[arg(long)]
        markdown: bool,
    },
    /// Hidden: emit live completion candidates for shell hooks, one per line
    /// (the sites, components and goatnets this checkout declares). Reads only,
    /// never fails loudly — a completion hook must not corrupt the prompt.
    #[command(name = "_complete", hide = true)]
    Complete {
        #[command(subcommand)]
        op: complete::CompleteCmd,
    },
    /// Hidden (crates/goat-fun).
    #[command(hide = true)]
    Bound,
}

/// One check's result. `fix` is the recovery command when the check refuses.
#[derive(Debug, Clone)]
pub struct Check {
    pub name: String,
    pub ok: bool,
    pub detail: String,
    pub fix: Option<String>,
}

impl Check {
    /// A check that did not run: it reads "not checked", and `ok` only says it
    /// did not fail. `-o json` marks it `"skipped": true`, so a program need not
    /// parse the words (docs/design/goatbuilder-output.md rule 2).
    pub fn skipped(&self) -> bool {
        self.ok && self.detail.starts_with("not checked")
    }
}

impl Serialize for Check {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        use serde::ser::SerializeStruct;
        let skipped = self.skipped();
        let mut st = s.serialize_struct(
            "Check",
            3 + usize::from(self.fix.is_some()) + usize::from(skipped),
        )?;
        st.serialize_field("name", &self.name)?;
        st.serialize_field("ok", &self.ok)?;
        st.serialize_field("detail", &self.detail)?;
        if let Some(fix) = &self.fix {
            st.serialize_field("fix", fix)?;
        }
        if skipped {
            st.serialize_field("skipped", &true)?;
        }
        st.end()
    }
}

/// One graded machine row of `status` or `verify` (contract C7, gate D): the
/// state the row's first word says, as data. `check` is the name of the
/// `checks` row it grades.
#[derive(Serialize, Debug, Clone, PartialEq, Eq)]
pub struct Machine {
    pub environment: String,
    pub host: String,
    pub component: String,
    /// `converged`, `pending` (read, and not there) or `unknown` (not read).
    pub state: &'static str,
    /// Why, from a closed set (docs/design/goatbuilder-output.md, "Machines").
    pub reason: &'static str,
    pub check: String,
}

impl Machine {
    pub fn new(
        environment: &str,
        host: &str,
        component: &str,
        state: &'static str,
        reason: &'static str,
        check: &str,
    ) -> Self {
        Machine {
            environment: environment.to_string(),
            host: host.to_string(),
            component: component.to_string(),
            state,
            reason,
            check: check.to_string(),
        }
    }
}

/// The one shape every verb renders (C10): versioned, so a consumer can pin to it.
#[derive(Serialize, Debug)]
pub struct Report {
    pub schema: &'static str,
    pub verb: &'static str,
    pub ok: bool,
    pub exit: i32,
    pub checks: Vec<Check>,
    /// `status` and `verify`: each graded machine's state, always present on
    /// those two verbs (an empty list when nothing was graded) and absent on
    /// every other verb.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub machines: Option<Vec<Machine>>,
    /// A federate run that stopped to hand a phase to the other driver: the
    /// hand-off object (docs/design/federation-two-drivers.md).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub handoff: Option<serde_json::Value>,
    /// The verb already printed its own human view (a federate dry run's plan
    /// table), so the rows are not printed again as a table. They still go to
    /// -o json and to the tutor's log.
    #[serde(skip)]
    pub printed: bool,
    /// With `printed`: how many leading rows the printed view stands for.
    /// A row after them that did not pass (a stop's verdict, code and reason,
    /// which the view does not show) is printed after the view in table mode
    /// (`output::after_view`). `None`: the view stands for every row.
    #[serde(skip)]
    pub view_rows: Option<usize>,
    /// The deprecated commands, flags and values this run used, each with the
    /// warning it printed on stderr (ADR 1228, "Deprecation"); absent when
    /// it used none.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub deprecations: Vec<deprecation::Used>,
}

impl Report {
    pub fn new(verb: &'static str, checks: Vec<Check>, exit_when_refused: i32) -> Self {
        let ok = checks.iter().all(|c| c.ok);
        Report {
            schema: "goatbuilder.output/v1",
            verb,
            ok,
            exit: if ok { EXIT_OK } else { exit_when_refused },
            checks,
            machines: None,
            handoff: None,
            printed: false,
            view_rows: None,
            deprecations: deprecation::recorded(),
        }
    }

    /// Append rows and recompute the verdict (doctor's `--site` scan rides on the base report).
    pub fn with_checks(mut self, extra: Vec<Check>) -> Self {
        self.checks.extend(extra);
        let ok = self.checks.iter().all(|c| c.ok);
        if !ok && self.ok {
            self.exit = EXIT_REFUSED;
        }
        self.ok = ok;
        self
    }
}

/// One row of `explain --list` under `-o json`/`-o yaml`: the same fields the
/// plain table prints (code, tool, title), plus the exit code a single-code
/// lookup already exposes, so the two output shapes agree on what a catalog
/// entry is.
#[derive(Serialize)]
struct ListRow<'a> {
    code: &'a str,
    tool: &'a str,
    title: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    exit: Option<i32>,
}

/// Without `-C`, the repository is the git toplevel of the current directory —
/// so a run from a subdirectory reads the right config — falling back to the
/// current directory outside a checkout.
/// `goatbuilder explain`: one code, or any text, interpreted against the
/// embedded catalog (ADR 1199). Exit 0 when recognised, 1 when not.
/// A terminal gets the laid-out page; a pipe gets the catalog's text unchanged.
fn explanation_for_stdout(text: &str) -> String {
    if std::io::IsTerminal::is_terminal(&std::io::stdout()) {
        output::explanation_page(text, output::want_color(output::ColorChoice::Auto))
    } else {
        text.to_string()
    }
}

fn explain(input: &[String], report: bool, list: bool, format: OutputFormat) -> i32 {
    if !list {
        if let Some(exit) = explain_phase::dispatch(input, report, format) {
            return exit;
        }
    }
    let cat = goat_errors::catalog();
    if list {
        match format {
            OutputFormat::Table if std::io::IsTerminal::is_terminal(&std::io::stdout()) => {
                let (wc, wt) = (
                    cat.entries.iter().map(|e| e.code.len()).max().unwrap_or(4),
                    cat.entries.iter().map(|e| e.tool.len()).max().unwrap_or(4),
                );
                println!("{:<wc$}  {:<wt$}  MEANING", "CODE", "TOOL");
                let hang = " ".repeat(wc + wt + 4);
                for e in &cat.entries {
                    let first = format!("{:<wc$}  {:<wt$}  ", e.code, e.tool);
                    println!("{}", tutor::fill(&e.title, &first, &hang).trim_end());
                }
            }
            OutputFormat::Table => {
                for e in &cat.entries {
                    println!("{:<22} {:<16} {}", e.code, e.tool, e.title);
                }
            }
            OutputFormat::Json | OutputFormat::Yaml => {
                let rows: Vec<ListRow> = cat
                    .entries
                    .iter()
                    .map(|e| ListRow {
                        code: &e.code,
                        tool: &e.tool,
                        title: &e.title,
                        exit: e.exit,
                    })
                    .collect();
                match format {
                    OutputFormat::Json => println!(
                        "{}",
                        serde_json::to_string_pretty(&rows).unwrap_or_default()
                    ),
                    OutputFormat::Yaml => {
                        println!("{}", serde_yaml::to_string(&rows).unwrap_or_default())
                    }
                    _ => unreachable!("matched above"),
                }
            }
        }
        return EXIT_OK;
    }
    let text = if input.is_empty() || input == ["-"] {
        let mut s = String::new();
        let _ = std::io::Read::read_to_string(&mut std::io::stdin(), &mut s);
        s
    } else {
        input.join(" ")
    };
    let text = text.trim().to_string();
    if text.is_empty() {
        progress::human("goatbuilder explain: give a code or an error text, or `-` to read stdin");
        return EXIT_USAGE;
    }
    // One token that is a code: the entry, no interpretation ceremony.
    if !text.contains(char::is_whitespace) {
        if let Some(e) = goat_errors::explain(&text) {
            match format {
                OutputFormat::Table => print!(
                    "{}",
                    explanation_for_stdout(&goat_errors::render_entry(e, ""))
                ),
                OutputFormat::Json => {
                    println!("{}", serde_json::to_string_pretty(e).unwrap_or_default())
                }
                OutputFormat::Yaml => println!("{}", serde_yaml::to_string(e).unwrap_or_default()),
            }
            return EXIT_OK;
        }
    }
    let interp = goat_errors::interpret(&text);
    match format {
        OutputFormat::Table => {
            println!("{}", interp.summary);
            print!(
                "{}",
                explanation_for_stdout(&goat_errors::render_human(&interp, "goatbuilder"))
            );
        }
        OutputFormat::Json => println!(
            "{}",
            serde_json::to_string_pretty(&interp).unwrap_or_default()
        ),
        OutputFormat::Yaml => println!("{}", serde_yaml::to_string(&interp).unwrap_or_default()),
    }
    if report {
        match goat_errors::write_report(&text, &interp, "goatbuilder") {
            Ok(p) => progress::human(&format!("report written: {}", p.display())),
            Err(e) => progress::human(&format!("report not written: {e}")),
        }
    }
    if interp.unrecognised {
        EXIT_REFUSED
    } else {
        EXIT_OK
    }
}

fn repo_root() -> std::io::Result<PathBuf> {
    let out = runner::Cmd::new("git")
        .args(["rev-parse", "--show-toplevel"])
        .output();
    match out {
        Ok(o) if o.status.success() => {
            let s = String::from_utf8_lossy(&o.stdout).trim().to_string();
            if !s.is_empty() {
                return Ok(PathBuf::from(s));
            }
            std::env::current_dir()
        }
        _ => std::env::current_dir(),
    }
}

/// The verbs that read a fixture directory instead of hosts, as `--mock`
/// promises. Every one of them is a `match &cli.mock` arm in the dispatch, and
/// the list is named in the refusal, so adding a verb means adding it to both.
const FIXTURE_VERBS: &[&str] = &[
    "status",
    "diff",
    "history",
    "deploy",
    "verify",
    "rollback",
    "preflight",
    "plan",
    "apply",
    "adopt",
    "standup",
    "teardown",
    "federate",
    "survey",
];

fn takes_fixture(cmd: &Cmd) -> bool {
    matches!(
        cmd,
        Cmd::Status { .. }
            | Cmd::Diff { .. }
            | Cmd::History { .. }
            | Cmd::Deploy { .. }
            | Cmd::Verify { .. }
            | Cmd::Rollback { .. }
            | Cmd::Preflight { .. }
            | Cmd::Plan { .. }
            | Cmd::Apply { .. }
            | Cmd::Adopt { .. }
            | Cmd::Standup { .. }
            | Cmd::Teardown { .. }
            | Cmd::Federate { .. }
            | Cmd::Survey { .. }
            | Cmd::Tutor { .. }
    )
}

/// What `goatbuilder endpoint-evidence` does.
#[derive(clap::Subcommand, Debug)]
pub enum EndpointEvidenceCmd {
    /// Each record's verdict: accepted when an approver recorded a fresh
    /// install from media on goatnet_known_good_media, for this eviction and a
    /// machine of this extract; otherwise held, with the reason. Exit 0 only
    /// when every record is accepted (GB-676)
    Verify(EndpointVerifyArgs),
}

/// `goatbuilder endpoint-evidence verify`'s arguments.
#[derive(clap::Args, Debug)]
pub struct EndpointVerifyArgs {
    /// The goat-endpoint-evidence/v1 records, each signed beside it (<FILE>.sig).
    #[arg(required = true)]
    pub files: Vec<PathBuf>,
    /// The environment (goatnet).
    #[arg(long)]
    pub env: String,
    /// The site's signed extract (goat-site-extract/v1) the machines come from.
    #[arg(long, value_name = "FILE")]
    pub extract: PathBuf,
    /// The sites presumed compromised, comma-separated: every record must name
    /// the same.
    #[arg(long, value_name = "SITE,...", value_delimiter = ',', required = true)]
    pub scope: Vec<String>,
    /// When the compromise is presumed to have begun (RFC 3339): every record
    /// must name it and be made after it.
    #[arg(long, value_name = "TIME")]
    pub compromised_since: String,
    /// Print one canonical goat-endpoint-verdicts/v1 JSON object (RFC 8785)
    /// for the validation record.
    #[arg(long)]
    pub json: bool,
}

/// What `goatbuilder migrate` moves.
#[derive(clap::Subcommand, Debug)]
pub enum MigrateCmd {
    /// The admin stores (portal registry, ID console onboarding and orgs) into
    /// `goat_admin` (ADR 1296), every site of the environment in its declared
    /// order. Per site: drive.sh preflight and backup, stop the portal and the
    /// ID console, drive.sh merge, the committed `admin_stores_shared_database:
    /// true`, their deploys (the store roles, then the start), their health.
    /// Stops at the first site that fails and prints its rollback; a re-run
    /// skips finished sites. Prints each site's portal and console downtime.
    AdminStores(AdminStoresMigrateArgs),
}

/// `goatbuilder migrate admin-stores`' arguments, built by their own function
/// so the verb adds nothing to the frame of the command tree's builder.
#[derive(clap::Args, Debug)]
pub struct AdminStoresMigrateArgs {
    /// The environment (goatnet) whose sites move, in the order
    /// ops/goatbuilder/goatbuilder.yaml declares them.
    pub env: String,
    /// This run is the drill (drive.sh preflight --drill --goatnet <env>; only
    /// on the drill record's drill_goatnet). Each finished site's downtime is
    /// written into the overlay's ops/drills/admin-stores-merge/record.json.
    #[arg(long)]
    pub drill: bool,
    /// Print every site's steps and the commands they run; run and write nothing.
    #[arg(long)]
    pub dry_run: bool,
    /// Who runs it, passed to each service's deploy (ADR 1211).
    #[arg(long, value_name = "NAME", default_value = "", value_parser = parse_ack)]
    pub ack: String,
}

/// `goatbuilder lock`'s arguments, built by their own function so the verb
/// adds nothing to the frame of the command tree's builder.
#[derive(clap::Args, Debug)]
pub struct LockArgs {
    /// The lock verb and its arguments, passed to ops/scripts/goatnet-lock.py.
    #[arg(value_name = "ARGS", trailing_var_arg = true, allow_hyphen_values = true, num_args = 0..)]
    pub args: Vec<String>,
}

/// `goatbuilder bundle`'s arguments, built by their own function so the verb
/// adds nothing to the frame of the command tree's builder.
#[derive(clap::Args, Debug)]
pub struct BundleArgs {
    /// The environment (goatnet).
    pub env: String,
    /// The site the bundle is for.
    #[arg(long)]
    pub site: String,
    /// The architecture of the site's machines.
    #[arg(long, default_value = "amd64")]
    pub arch: String,
    /// Where to write the bundle (default: the state directory,
    /// site-bundle-<env>-<site>-<arch>).
    #[arg(long)]
    pub out: Option<PathBuf>,
    /// The Ubuntu release of the site's machines, as ops/goatbuilder/bundle-ubuntu.yaml
    /// names it (for example 24.04): the bundle mirrors the site's packages
    /// from that release's archive, resolved in its container with docker.
    #[arg(long)]
    pub ubuntu: Option<String>,
    /// Sign the manifest keylessly with cosign, as you, so whoever receives the
    /// bundle can see who built it. Optional: a run checks each item against its
    /// checkout and does not need this signature; it checks one that is there.
    #[arg(long)]
    pub sign: bool,
    /// Print what would be copied; write nothing.
    #[arg(long)]
    pub dry_run: bool,
}

/// `goatbuilder labels`' arguments, built by their own function so the verb
/// adds nothing to the frame of the command tree's builder.
#[derive(clap::Args, Debug)]
pub struct LabelsArgs {
    /// The inventory group whose machines are labelled, directly or through
    /// its child groups (a site's group, e.g. `zagros_site`).
    pub group: String,
    /// The INI inventory [default: ops/ansible/inventory/mgmt-hosts.ini of the checkout].
    #[arg(long, value_name = "FILE")]
    pub inventory: Option<PathBuf>,
    /// The group_vars directory [default: the inventory's ../group_vars].
    #[arg(long = "group-vars", value_name = "DIR")]
    pub group_vars: Option<PathBuf>,
    /// The paper size of the sheet.
    #[arg(long, value_enum, default_value_t = LabelPaper::Both)]
    pub paper: LabelPaper,
    /// The directory the sheet is written to.
    #[arg(long, value_name = "DIR", default_value = ".")]
    pub out: PathBuf,
}

/// `goatbuilder labels --paper`.
#[derive(Copy, Clone, Debug, ValueEnum)]
pub enum LabelPaper {
    Letter,
    A4,
    Both,
}

/// `goatbuilder update`'s subcommands.
#[derive(Subcommand, Debug)]
pub enum UpdateAction {
    /// Verify a downloaded goatbuilder release without installing it: the keyless
    /// signature over `<DIR>/SHA256SUMS` (`SHA256SUMS.cosign-bundle`), with the
    /// checks `update` makes before it installs, for the release workflow of
    /// `--signer` at `goatbuilder/v<version>`; then every other file in `<DIR>`
    /// against that `SHA256SUMS`. With `--bundle`, a goat or goatbuilder release
    /// checked from its offline verification bundle, for the declared signers:
    /// signatures, digests, provenance and SBOM, and the source commit (ADR 1317).
    /// Reads only. Exit 0 verified; 1 refused (GB-261 a signature, GB-074 a file,
    /// GB-647 the bundle, GB-648 the commit, GB-649 an attestation)
    #[command(name = "verify-release")]
    VerifyRelease {
        /// The downloaded release: its files, SHA256SUMS and SHA256SUMS.cosign-bundle.
        dir: PathBuf,
        /// `<owner>/<repo>` the release was built and signed in. With
        /// `--bundle`, a signer trusted beside the declared ones
        #[arg(long, value_name = "OWNER/REPO", required_unless_present = "bundle")]
        signer: Option<String>,
        /// The release's version: its tag is `goatbuilder/v<version>`, or
        /// `goat-cli-v<version>` for goat (with `--bundle`)
        #[arg(long)]
        version: String,
        /// A Sigstore trusted_root.json trusted beside the embedded public one.
        #[arg(long, value_name = "FILE")]
        trusted_root: Option<PathBuf>,
        /// The release's offline verification bundle
        /// (`<binary>-offline-bundle.tar`): check the signature, digests,
        /// provenance and SBOM, and source commit from it (ADR 1317)
        #[arg(long, value_name = "BUNDLE")]
        bundle: Option<PathBuf>,
    },
}

#[derive(Subcommand, Debug)]
pub enum RunsCmd {
    /// Compare two recorded runs: their arguments, their inputs (value and
    /// source), their commands in order, and each phase's exit code. Reads only.
    Diff {
        /// The first run: an id, a unique prefix of one, or `last`.
        a: String,
        /// The second run.
        b: String,
    },
}

/// The verb as it is typed, for a message about it.
fn verb_name(cmd: &Cmd) -> &'static str {
    match cmd {
        Cmd::Validate { .. } => "validate",
        Cmd::Doctor { .. } => "doctor",
        Cmd::Image { .. } => "image",
        Cmd::Update { .. } => "update",
        Cmd::Release { .. } => "release",
        Cmd::Fastlane { .. } => "fastlane",
        Cmd::Mitigate { .. } => "mitigate",
        Cmd::Pins { .. } => "pins",
        Cmd::ObsTargets { .. } => "obs-targets",
        Cmd::Promote { .. } => "promote",
        Cmd::Secrets { .. } => "secrets",
        Cmd::Endstate { .. } => "endstate",
        Cmd::Labels(_) => "labels",
        Cmd::RestoreCheck { .. } => "restore-check",
        Cmd::Assay { .. } => "assay",
        Cmd::JoinNode { .. } => "join-node",
        Cmd::AdmitSite { .. } => "admit-site",
        Cmd::Extract { .. } => "extract",
        Cmd::RebuildCheck { .. } => "rebuild-check",
        Cmd::Import { .. } => "import",
        Cmd::EndpointEvidence { .. } => "endpoint-evidence",
        Cmd::Grow { .. } => "grow",
        Cmd::Bundle(_) => "bundle",
        Cmd::Explain { .. } => "explain",
        Cmd::Lock(_) => "lock",
        Cmd::Migrate { .. } => "migrate",
        _ => "this verb",
    }
}

/// Whether this run of a long-running verb writes no run record: it changes
/// nothing, so it begins no run (docs/design/goatbuilder-legibility.md §"Run
/// record"). That is every dry run, and every mode that only lists, reports or
/// reads, from hosts or from files. A mode that changes anything, on a host or in
/// the checkout, writes one.
fn writes_no_record(cmd: &Cmd) -> bool {
    use federate::plan::Stage;
    matches!(
        cmd,
        // Dry runs: each prints the plan and starts none of its phases.
        Cmd::Deploy { dry_run: true, .. }
            | Cmd::Rollback { dry_run: true, .. }
            | Cmd::Release { dry_run: true, .. }
            | Cmd::Fastlane { dry_run: true, .. }
            | Cmd::Standup { dry_run: true, .. }
            | Cmd::JoinNode { dry_run: true, .. }
            | Cmd::AdmitSite { dry_run: true, .. }
            | Cmd::Federate { dry_run: true, .. }
            | Cmd::Teardown { dry_run: true, .. }
            | Cmd::Migrate { what: MigrateCmd::AdminStores(AdminStoresMigrateArgs { dry_run: true, .. }) }
            // Reads only. `deploy --verify-only` reads the ledgers back and runs no play.
            | Cmd::Deploy { verify_only: true, .. }
            // `rollback --list` and `--status` read the ledgers and the running refs
            // and flip nothing, as rollback.sh's do (parity-rollback.sh).
            | Cmd::Rollback { list: true, .. }
            | Cmd::Rollback { status: true, .. }
            // `restore-check` reads the restore it is given.
            | Cmd::RestoreCheck { .. }
            // `mitigate --list` reads fleet-pins.yaml.
            | Cmd::Mitigate { list: true }
            // `assay` probes and grades; with --plan it probes nothing. Its rows
            // go to stdout or to --rows-out.
            | Cmd::Assay { .. }
            // `extract` reads the hub and writes only its own file and signature.
            | Cmd::Extract { .. }
            // `rebuild-check` reads the checkout and the release it is given.
            | Cmd::RebuildCheck { .. }
            // `import` is report-only: it reads files and writes only its record.
            | Cmd::Import { .. }
            // `endpoint-evidence verify` reads the records and the extract.
            | Cmd::EndpointEvidence { .. }
            // `federate plan` and the six federation verbs read packages, hosts or
            // the plan and write only their own output files; `federate backout`
            // and the whole peering change hosts and keep their record.
            | Cmd::Federate { verb: Some(Stage::Plan { .. } | Stage::Verb(_) | Stage::Directory(_)), .. }
    )
}

/// The verb a run record names.
fn run_verb(cmd: &Cmd) -> &'static str {
    match cmd {
        Cmd::Deploy { .. } => "deploy",
        Cmd::Rollback { .. } => "rollback",
        Cmd::Release { .. } => "release",
        Cmd::Fastlane { .. } => "fastlane",
        Cmd::Standup { .. } => "standup",
        Cmd::JoinNode { .. } => "join-node",
        Cmd::AdmitSite { .. } => "admit-site",
        Cmd::Federate { .. } => "federate",
        Cmd::Teardown { .. } => "teardown",
        Cmd::Apply { .. } => "apply",
        Cmd::Assay { .. } => "assay",
        Cmd::Migrate { .. } => "migrate",
        _ => "other",
    }
}

/// The verbs whose output follows the levels and goes to a run's log
/// (goatbuilder-output-levels.md, "Where it applies").
fn shows_progress(cmd: &Cmd) -> bool {
    long_running(cmd)
        || matches!(
            cmd,
            Cmd::Validate { .. }
                | Cmd::Doctor { .. }
                | Cmd::Status { .. }
                | Cmd::Preflight { .. }
                | Cmd::Image { .. }
                | Cmd::Grow { .. }
        )
}

/// A setup key the run withheld from every output (redact.rs, #1586) is shown
/// once here, at the end, when the person asked with `standup
/// --show-setup-key`, to a terminal only: it is in no log, and a pipe or a file
/// never gets it.
fn show_setup_keys_once() {
    let keys = redact::setup_keys();
    if !redact::showing_setup_keys()
        || keys.is_empty()
        || progress::json()
        || !std::io::IsTerminal::is_terminal(&std::io::stderr())
    {
        return;
    }
    let (what, it) = if keys.len() == 1 {
        ("key", "it")
    } else {
        ("keys", "them")
    };
    eprintln!("\nThe single-use setup {what} this run made, shown once and kept in no log. Copy {it} now:");
    for k in &keys {
        eprintln!("  {k}");
    }
}

/// The verb's name in its run log's id.
fn progress_verb(cmd: &Cmd) -> &'static str {
    match cmd {
        Cmd::Validate { .. } => "validate",
        Cmd::Doctor { .. } => "doctor",
        Cmd::Status { .. } => "status",
        Cmd::Preflight { .. } => "preflight",
        Cmd::Image { .. } => "image",
        Cmd::Grow { .. } => "grow",
        _ => run_verb(cmd),
    }
}

/// The verbs that drive hosts for minutes to an hour; a fixture run takes
/// milliseconds and needs no sleep assertion.
fn long_running(cmd: &Cmd) -> bool {
    matches!(
        cmd,
        Cmd::Deploy { .. }
            | Cmd::Rollback { .. }
            | Cmd::Release { .. }
            | Cmd::Fastlane { .. }
            | Cmd::Standup { .. }
            | Cmd::JoinNode { .. }
            | Cmd::Federate { .. }
            | Cmd::Teardown { .. }
            | Cmd::Apply { .. }
            | Cmd::Assay { .. }
            | Cmd::Migrate { .. }
    )
}

/// The verbs that are not long-running but have steps of their own, framed by
/// the runner and kept in a run record (goatbuilder-output-levels.md, "Where it
/// applies"): a real `grow`'s hand-over, and a real `image --step`. `image`
/// without a step, with `--check` or `--dry-run`, only reads.
fn has_steps_of_its_own(cmd: &Cmd) -> bool {
    matches!(
        cmd,
        Cmd::Grow { dry_run: false }
            | Cmd::Image {
                step: Some(_),
                check: false,
                dry_run: false,
                ..
            }
    )
}

/// A command line clap cannot parse: its own message, then the catalog code
/// (GB-242, gate row C5), and clap's exit code (2). Help and version are not
/// refusals: they print and exit as clap does.
fn usage_exit(e: clap::Error) -> ! {
    use clap::error::ErrorKind;
    if matches!(e.kind(), ErrorKind::DisplayHelp | ErrorKind::DisplayVersion) {
        e.exit()
    }
    // --progress json: the refusal is the run-finish event, as every refusal is.
    if progress::preparse_json(std::env::args()) {
        progress::set_json(true);
        let text = e.render().to_string();
        let text = text
            .trim_end()
            .strip_prefix("error: ")
            .unwrap_or(text.trim_end());
        progress::run_finish_error(e.exit_code(), text, Some("GB-242"));
        std::process::exit(e.exit_code())
    }
    let _ = e.print();
    eprintln!("  (GB-242 — goatbuilder explain GB-242)");
    std::process::exit(e.exit_code())
}

/// One stderr line per deprecated command, flag or value this run's command
/// line uses. The list is compiled in, and a test reads it, so it always reads.
/// The same items, with those lines, are the `deprecations` field of the run's
/// document (`deprecation::record`, read by `Report::new` and the error document).
fn warn_deprecated(matches: &clap::ArgMatches) {
    let argv: Vec<String> = std::env::args_os()
        .map(|a| a.to_string_lossy().into_owned())
        .collect();
    match deprecation::shipped() {
        Ok(deps) => {
            let used = deprecation::in_use(
                &deps,
                &Cli::command(),
                matches,
                &argv,
                env!("CARGO_PKG_VERSION"),
            );
            for u in &used {
                progress::human(&u.warning);
            }
            deprecation::record(used);
        }
        Err(e) => progress::human(&format!("goatbuilder: {e}")),
    }
}

/// `goatbuilder acceptance-result sign|verify` (hidden).
#[derive(Subcommand, Debug)]
pub enum AcceptanceResultCmd {
    /// Sign our phase 14 result: print its signature document.
    Sign(federate::acceptance::SignArgs),
    /// Verify the partner's result under the key bound at phase 5.
    Verify(federate::acceptance::VerifyArgs),
}

fn main() {
    // The language is chosen before clap builds the command, so the help clap
    // prints is already localized (goat's order, docs/design/goat-cli-i18n.md).
    i18n::select_language(i18n::preparse_lang().as_deref());
    let matches = i18n::localize_command(Cli::command())
        .try_get_matches()
        .unwrap_or_else(|e| usage_exit(e));
    let cli = Cli::from_arg_matches(&matches).unwrap_or_else(|e| usage_exit(e));
    // --progress json first: from here every stderr line is an event, a refusal
    // of the level or of a flag included.
    progress::set_json(cli.progress == ProgressFormat::Json);
    if cli.offline {
        // The plays and the ledger row read it from the environment, as from the script avenue.
        // main only, before any thread starts, so set_var is sound here; nowhere else in
        // goatbuilder writes the process environment (tests/no_process_env_in_unit_tests.rs).
        std::env::set_var("GOAT_DEPLOY_OFFLINE", "1");
    }
    if cli.yes {
        // A step that would wait on the operator's terminal (the token step, for a secret
        // store that stopped answering) fails at once instead. Set here for the same reason.
        std::env::set_var("GOAT_ASSUME_YES", "1");
    }
    // The output level every verb shares (goatbuilder-output-levels.md). At
    // debug (-vv) goatbuilder's own events go to stderr; RUST_LOG otherwise.
    // A harness that keeps a run's output sets GOATBUILDER_LEVEL once; a flag wins.
    let level = match progress::Level::resolve(
        cli.quiet,
        cli.verbose,
        std::env::var("GOATBUILDER_LEVEL").ok().as_deref(),
    ) {
        Ok(l) => l,
        Err(text) => {
            progress::refuse_if_json(EXIT_USAGE, &text, Some("GB-433"));
            eprintln!("goatbuilder: {text}");
            if goat_errors::explain_on_stderr() {
                eprint!(
                    "{}",
                    goat_errors::render_human(
                        &goat_errors::interpret_coded("GB-433", &text),
                        "goatbuilder"
                    )
                );
            } else {
                eprintln!("  (GB-433 \u{2014} goatbuilder explain GB-433)");
            }
            std::process::exit(EXIT_USAGE);
        }
    };
    progress::set_level(level);
    // standup --show-setup-key: shown once at the end, to a terminal only (#1586).
    if let Cmd::Standup {
        show_setup_key: true,
        ..
    } = &cli.cmd
    {
        // Under --progress json stderr is a program's events, never a person's
        // terminal, and the key goes in no log: refused as for a pipe.
        progress::refuse_if_json(
            EXIT_USAGE,
            "--show-setup-key shows the key to a terminal only, and --progress json makes stderr a program's events: leave out one of the two flags, or make another key in the NetBird dashboard under Setup Keys",
            Some("GB-434"),
        );
        if !std::io::IsTerminal::is_terminal(&std::io::stderr()) {
            let text = "--show-setup-key shows the key to a terminal only, and stderr is not one: run it at a terminal, or leave the flag out and make another key in the NetBird dashboard under Setup Keys";
            eprintln!("goatbuilder: GB-434: {text}");
            if goat_errors::explain_on_stderr() {
                eprint!(
                    "{}",
                    goat_errors::render_human(
                        &goat_errors::interpret_coded("GB-434", text),
                        "goatbuilder"
                    )
                );
            } else {
                eprintln!("  (GB-434 \u{2014} goatbuilder explain GB-434)");
            }
            std::process::exit(EXIT_USAGE);
        }
        redact::show_setup_keys(true);
    }
    trace::init(level == progress::Level::Debug);
    // completion scripts, the reference and the candidate lists are machine-
    // consumed stdout: no human notice, no translation warning.
    let machine_surface = matches!(
        cli.cmd,
        Cmd::Completion { .. } | Cmd::Docs { .. } | Cmd::Complete { .. }
    );
    if !machine_surface {
        i18n::warn_if_machine_translated();
        // A deprecated command, flag or value still works and says so here,
        // with what replaces it (ADR 1228, "Deprecation";
        // ops/goatbuilder/compat/deprecations.yaml).
        warn_deprecated(&matches);
    }
    // Verbs that need no repository: the eggs touch nothing (src/fun.rs); the
    // completion script and the reference are walked from the clap tree; the
    // candidate lists read the checkout leniently and never fail loudly.
    // The six federation verbs read only the files they are named, and the
    // site (federate/verbs.rs): no repository, no config.
    if let Cmd::Federate {
        verb: Some(federate::plan::Stage::Verb(_)),
        ..
    } = &cli.cmd
    {
        // The verbs read no repository, fixture or table output, so a flag that
        // would choose one is refused rather than silently ignored: under
        // --mock, `apply --confirm` would still write the files it names.
        // -C/--repo is the one exception: `init --over-ssh` reads the plays'
        // inventory in the checkout it names (federate/measure.rs).
        let over_ssh = matches!(&cli.cmd, Cmd::Federate { measure, .. } if !measure.is_empty());
        if cli.mock.is_some()
            || (cli.repo.is_some() && !over_ssh)
            || !matches!(cli.output, OutputFormat::Table)
        {
            progress::refuse_if_json(2, "--mock, -C/--repo and -o/--output do not apply to goatbuilder federate init|lint|compose|diff|verify|apply: drop the flag (the verbs take --json for a JSON report; -C/--repo is taken only by init --over-ssh)", Some("GB-239"));
            eprintln!(
                "goatbuilder: --mock, -C/--repo and -o/--output do not apply to goatbuilder federate init|lint|compose|diff|verify|apply: \
                 the verbs read only the files they are named and the party's context, and run for real; \
                 drop the flag (the verbs take --json for a JSON report; -C/--repo is taken only by init --over-ssh)"
            );
            eprintln!("  (GB-239 — goatbuilder explain GB-239)");
            std::process::exit(2);
        }
        if let Cmd::Federate {
            verb: Some(federate::plan::Stage::Verb(verb)),
            site,
            measure,
            ..
        } = cli.cmd
        {
            // Only init --over-ssh reads the checkout (its ansible inventory).
            let repo = (!measure.is_empty())
                .then(|| cli.repo.clone().or_else(|| repo_root().ok()))
                .flatten();
            std::process::exit(federate::verbs::exit_of(
                verb,
                &site,
                &measure,
                repo.as_deref(),
            ));
        }
    }
    match &cli.cmd {
        Cmd::Make { words } => std::process::exit(fun::make(words, cli.yes)),
        Cmd::Argan => std::process::exit(fun::argan()),
        Cmd::AcceptanceResult { cmd } => {
            std::process::exit(federate::acceptance::print(match cmd {
                AcceptanceResultCmd::Sign(a) => federate::acceptance::sign(a),
                AcceptanceResultCmd::Verify(a) => federate::acceptance::verify(a),
            }))
        }
        Cmd::Bound => std::process::exit(goat_fun::bound("goatbuilder")),
        Cmd::Completion { shell } => {
            let mut c = Cli::command();
            let name = c.get_name().to_string();
            // Written through a buffer: a closed pipe (`completion zsh | head`)
            // is the reader's right, not an error, so EPIPE is not a panic.
            let mut buf = Vec::new();
            clap_complete::generate(*shell, &mut c, name, &mut buf);
            use std::io::Write;
            let _ = std::io::stdout().write_all(&buf);
            let _ = std::io::stdout().flush();
            std::process::exit(EXIT_OK);
        }
        Cmd::Docs { markdown } => {
            let exit = match docs::run(*markdown) {
                Ok(()) => EXIT_OK,
                Err(e) => {
                    progress::human(&format!("goatbuilder: {e}"));
                    let code = e
                        .downcast_ref::<goat_errors::Coded>()
                        .map(|c| c.code.clone());
                    if let Some(c) = &code {
                        progress::human(&format!("  ({c} — goatbuilder explain {c})"));
                    }
                    code.as_deref()
                        .and_then(goat_errors::explain)
                        .and_then(|x| x.exit)
                        .unwrap_or(EXIT_USAGE)
                }
            };
            std::process::exit(exit);
        }
        Cmd::Complete { op } => {
            let repo = cli
                .repo
                .clone()
                .or_else(|| repo_root().ok())
                .unwrap_or_else(|| PathBuf::from("."));
            complete::run(&repo, op);
            std::process::exit(EXIT_OK);
        }
        _ => {}
    }
    // A fixture is not a flag a verb can half-honour: a run that names one and
    // then reads the real checkout tells the person about a file they never
    // pointed it at (output standard, rule 2).
    if cli.mock.is_some() && !takes_fixture(&cli.cmd) {
        let text = format!(
            "--mock reads a fixture instead of hosts, and {} reads this checkout, so the fixture would have been ignored. The verbs that take one: {}.",
            verb_name(&cli.cmd),
            FIXTURE_VERBS.join(", "),
        );
        progress::refuse_if_json(EXIT_USAGE, &text, Some("GB-276"));
        eprintln!("goatbuilder: {text}");
        if goat_errors::explain_on_stderr() {
            eprint!(
                "{}",
                goat_errors::render_human(
                    &goat_errors::interpret_coded("GB-276", &text),
                    "goatbuilder"
                )
            );
        } else {
            eprintln!("  (GB-276 — goatbuilder explain GB-276)");
        }
        std::process::exit(EXIT_USAGE);
    }
    // Long-running verbs hold the Mac awake for their own lifetime (#2122).
    awake::hold(cli.mock.is_none() && long_running(&cli.cmd));
    let repo = match cli.repo.clone().map(Ok).unwrap_or_else(repo_root) {
        Ok(p) => p,
        Err(e) => {
            let text = format!("cannot resolve the repository root: {e}");
            progress::refuse_if_json(EXIT_USAGE, &text, Some("GB-027"));
            eprintln!("goatbuilder: {text}");
            if goat_errors::explain_on_stderr() {
                eprint!(
                    "{}",
                    goat_errors::render_human(
                        &goat_errors::interpret_coded("GB-027", &text),
                        "goatbuilder"
                    )
                );
            }
            std::process::exit(EXIT_USAGE);
        }
    };
    output::set_machine_output(!matches!(cli.output, OutputFormat::Table));
    settings::init(&repo);
    tutor::init(&repo);
    // A verb that drives hosts runs inside a run: every process it starts is framed,
    // logged and recorded under <state>/runs/<id>/ (runner.rs).
    // A run that changes nothing (a dry run, a listing, a read) leaves no record.
    // Every verb that shows progress writes its whole output to the run's log
    // (goatbuilder-output-levels.md): <state>/runs/<id>/output.log, or under the
    // system's temporary directory for a --mock run.
    if shows_progress(&cli.cmd) {
        let root = match &cli.mock {
            Some(_) => progress::mock_runs_root(),
            None => std::path::Path::new(&settings::state_dir_abs(&repo)).join("runs"),
        };
        progress::start(&root, progress_verb(&cli.cmd));
        // Only a read-only verb's child processes show as probes outside a run.
        // With -o json or -o yaml their probes go to the log alone: stdout is
        // the caller's document, and callers read stdout and stderr together.
        runner::show_probes_outside_a_run(
            matches!(
                cli.cmd,
                Cmd::Doctor { .. }
                    | Cmd::Status { .. }
                    | Cmd::Preflight { .. }
                    | Cmd::Validate { .. }
            ),
            matches!(cli.output, OutputFormat::Table),
        );
        progress::log(&format!(
            "goatbuilder {}",
            std::env::args().skip(1).collect::<Vec<_>>().join(" ")
        ));
        progress::run_start(progress_verb(&cli.cmd));
    }
    if cli.mock.is_none()
        && (long_running(&cli.cmd) || has_steps_of_its_own(&cli.cmd))
        && !writes_no_record(&cli.cmd)
    {
        runner::begin(
            std::path::Path::new(&settings::state_dir_abs(&repo)),
            run_verb(&cli.cmd),
            std::env::args().skip(1).collect(),
            runs::tree_commit(&repo),
        );
    }
    if let Some(owner) = config::owner(&repo) {
        output::set_owner(owner);
    }

    tracing::debug!(repo = %repo.display(), cmd = ?cli.cmd, "dispatch");

    // At most once a day, on a terminal: this binary is behind the one its goatnet serves.
    if !matches!(cli.cmd, Cmd::Update { .. } | Cmd::Explain { .. }) {
        update::notice(cli.output);
    }

    if let Cmd::Explain {
        input,
        report,
        list,
    } = &cli.cmd
    {
        let exit = explain(input, *report, *list, cli.output);
        // The tutor sees an explain run by the codes it named.
        let text = input.join(" ");
        // A phase answer names no error: the tutor logs no codes for it.
        let codes: Vec<String> = if explain_phase::is_phase_query(input) {
            Vec::new()
        } else {
            match goat_errors::explain(text.trim()) {
                Some(e) => vec![e.code.clone()],
                None => goat_errors::interpret(&text)
                    .hits
                    .iter()
                    .map(|h| h.code.clone())
                    .collect(),
            }
        };
        let rows = codes
            .into_iter()
            .map(|c| Check {
                name: "explain".into(),
                ok: true,
                detail: c,
                fix: None,
            })
            .collect();
        let mut r = Report::new("explain", rows, exit);
        r.exit = exit;
        if let Some(done) = tutor::log_run(&cli, &Ok(r)) {
            progress::human(&done);
        }
        progress::run_finish(exit, None);
        std::process::exit(exit);
    }

    let report = match &cli.cmd {
        Cmd::Explain { .. } => unreachable!("explain exits above"),
        Cmd::Make { .. } | Cmd::Argan | Cmd::Bound | Cmd::AcceptanceResult { .. } => unreachable!("the hidden verbs exit above"),
        Cmd::Completion { .. } | Cmd::Docs { .. } | Cmd::Complete { .. } => unreachable!("the machine surfaces exit above"),
        Cmd::SourcePlay { component, record } => std::process::exit(source::run(&repo, component, *record)),
        Cmd::Lock(LockArgs { args }) => std::process::exit(lock::run(&repo, args)),
        Cmd::TypeSource { type_name, play, commit, pin } => std::process::exit(targets::source_check(&repo, type_name, play, commit.as_deref(), pin.as_deref())),
        Cmd::ReleaseFile { cmd } => std::process::exit(release_deploy::run(&repo, cmd)),
        Cmd::Validate { config: path } => {
            // A checkout with no config of its own (the open-source export) is judged by
            // the file that declares its goatnet, goatlite.yaml, when that is all it has.
            let own = repo.join("ops/goatbuilder/goatbuilder.yaml");
            let lite = repo.join("goatlite.yaml");
            let path = path.clone().unwrap_or_else(|| if !own.is_file() && lite.is_file() { lite } else { own.clone() });
            // The checkout's own config is generated: a hand edit is refused (GB-613).
            config::validate_report(&path).map(|r| if path == own { r.with_checks(genconfig::checks(&repo)) } else { r })
        }
        Cmd::Image { model, step, check, host, device, image, unlock, headless, dry_run, ubuntu, keys } => image::run(
            &repo,
            &image::Options { model, step: step.as_deref(), check: *check, host: host.as_deref(), device: device.as_deref(), image: image.as_deref(), unlock: *unlock, headless: *headless, dry_run: *dry_run, ubuntu: ubuntu.as_deref(), authorized_keys: &keys.authorized_key, yes: cli.yes },
        ),
        Cmd::Doctor { site: Some(site), target: Some(target), node, live, .. } => doctor::target(&repo, target, site, node.as_deref(), *live),
        Cmd::Doctor { env, site, all, credentials, browser_tests, .. } => doctor::run(&repo, env.as_deref(), site.as_deref(), cli.frozen, *credentials, *browser_tests).map(|mut r| {
            if let Some(site) = site {
                let extra = doctor::site_inputs(&repo, site);
                r = r.with_checks(extra);
            }
            if let Some(row) = update::doctor_row(&repo, site.as_deref()) {
                r = r.with_checks(vec![row]);
            }
            // The rows stay on the report for -o json and the tutor's log.
            if !*all && matches!(cli.output, OutputFormat::Table) {
                println!("{}", doctor::summary(&r, &repo, env.as_deref(), site.as_deref(), output::want_color(cli.color)));
                r.printed = true;
            }
            r
        }),
        Cmd::Update { action: Some(UpdateAction::VerifyRelease { dir, signer, version, trusted_root, bundle }), .. } => update::verify_release(&update::VerifyRelease { dir, repo: signer.as_deref(), version, trusted_root: trusted_root.as_deref(), bundle: bundle.as_deref() }),
        Cmd::Update { action: None, site, check, force, allow_downgrade } => update::run(&repo, &update::Options { site: site.as_deref(), check: *check, force: *force, allow_downgrade: *allow_downgrade, output: cli.output, timeout: cli.timeout }),
        // Every converging verb goes through the one converger `select` gives
        // (gate D): the fixture's under --mock, else the push converger.
        Cmd::Status { env, component } => converger::select(&repo, cli.mock.as_deref()).and_then(|t| t.status(env, component.as_deref())).map(|mut r| {
            // The rows stay on the report for -o json and the tutor's log. On real
            // hosts the rows are the page (gate row C3).
            if cli.mock.is_some() && matches!(cli.output, OutputFormat::Table) {
                println!("{}", verbs::status_page(&r, env, output::want_color(cli.color)));
                r.printed = true;
            }
            r
        }),
        Cmd::Deploy { env, component, ack, group, node, dry_run, verify_only, skip_rung, reason } => {
            // A mutation without a terminal needs --yes (C10); a fixture's deploy has
            // no read-only form, so --verify-only does not lift that on --mock.
            let unconfirmed = !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin());
            if cli.mock.is_some() && node.is_some() {
                Err(goat_errors::coded("GB-242", "--node is for real hosts; a fixture has no inventory to name one from").into())
            } else if cli.mock.is_none() && component.is_none() {
                Err(goat_errors::coded("GB-018", "deploy on real hosts takes one --component").into())
            } else if let Err(e) = ladder::check_flags(*skip_rung, reason) {
                Err(e)
            } else if unconfirmed && (cli.mock.is_some() || !*verify_only) {
                Err(goat_errors::coded("GB-008", "deploy is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                let ladder = if *skip_rung { ladder::Mode::SkipRung { reason, ack } } else { ladder::Mode::Gate };
                let req = converger::Converge { env, component: component.as_deref(), group: group.as_deref(), node: node.as_deref(), actor: ack, dry_run: *dry_run, verify_only: *verify_only, frozen: cli.frozen, ladder };
                converger::select(&repo, cli.mock.as_deref()).and_then(|mut t| t.deploy(&req))
            }
        }
        Cmd::Preflight { component, env, site } => match &cli.mock {
            Some(dir) => verbs::Fixture::open(dir).and_then(|f| preflight::run_mock(f, env, component)),
            None => preflight::run(&repo, &preflight::Options { component, goatnet: env, site: site.as_deref() }),
        },
        Cmd::Release { component, version, rc, ack, from, tag, dry_run } => release::From::parse(from).and_then(|from| {
            if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                return Err(goat_errors::coded("GB-008", "release is a mutation: pass --yes without a terminal (C10)").into());
            }
            release::release(&repo, &release::Options { component, version: version.as_deref(), rc: *rc, ack, from, tag: tag.as_deref(), dry_run: *dry_run })
        }),
        Cmd::Fastlane { component, r#ref, reason, ack, dry_run, no_deploy } => {
            if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "fastlane is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                fastlane::fastlane(&repo, &fastlane::Options { component, reference: r#ref, reason, ack, dry_run: *dry_run, deploy: !*no_deploy })
            }
        }
        Cmd::Migrate { what: MigrateCmd::AdminStores(AdminStoresMigrateArgs { env, drill, dry_run, ack }) } => {
            if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "migrate admin-stores is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                admin_stores::run(&repo, &admin_stores::Options { env, drill: *drill, dry_run: *dry_run, ack })
            }
        }
        Cmd::Mitigate { .. } => mitigate::list(&repo),
        Cmd::Pins { check } => pins::run(&repo, *check),
        Cmd::ObsTargets { site, check, dry_run } => obs_targets::run(&repo, site, *check, *dry_run),
        Cmd::EndpointEvidence { what: EndpointEvidenceCmd::Verify(a) } => {
            if a.json && !matches!(cli.output, OutputFormat::Table) {
                Err(goat_errors::coded("GB-242", "endpoint-evidence verify --json prints its own document: leave out -o json|yaml, or --json").into())
            } else {
                let mut scope: Vec<String> = a.scope.iter().map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect();
                scope.sort();
                scope.dedup();
                endpoint_evidence::run(&repo, &endpoint_evidence::Options { env: &a.env, files: &a.files, extract: &a.extract, scope: &scope, compromised_since: &a.compromised_since, json: a.json, table: matches!(cli.output, OutputFormat::Table).then_some(cli.color) })
            }
        }
        Cmd::RebuildCheck { env, mode, release_dir, version, bundle, compromised_since, scope, workstation, ca_custody, token_statement, json } => {
            if *json && !matches!(cli.output, OutputFormat::Table) {
                Err(goat_errors::coded("GB-242", "rebuild-check --json prints its own document: leave out -o json|yaml, or --json").into())
            } else {
                rebuild_check::run(&repo, &rebuild_check::Options { env, mode, release_dir: release_dir.as_deref(), version: version.as_deref(), bundle: bundle.as_deref(), compromised_since: compromised_since.as_deref(), scope, workstation: workstation.as_deref(), custody: ca_custody.as_deref(), tokens: token_statement, json: *json, table: matches!(cli.output, OutputFormat::Table).then_some(cli.color) })
            }
        }
        Cmd::Extract { env, site, signer, key, out, at_site, via, dry_run, mode, scope, compromised_since } => extract::run(
            &repo,
            &extract::Options { env, site, signer, key, out: out.as_deref(), at_site: *at_site, via, dry_run: *dry_run, mode, scope, compromised_since: compromised_since.as_deref() },
        ),
        Cmd::Import { env, site, extract, signer, key, out, recent_change_days, dormancy_days, dry_run, offline, via, approve, strike } => import::run(
            &repo,
            &import::Options { env, site, extract, signer, key, out: out.as_deref(), recent_change_days: *recent_change_days, dormancy_days: *dormancy_days, dry_run: *dry_run, offline: *offline, via, approve: approve.as_deref(), strike },
        ),
        Cmd::AdmitSite { env, site, reason, expires, ack, via, dry_run } => {
            if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "admit-site is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                admit_site::run(&repo, &admit_site::Options { env, site, reason, expires, ack, via, dry_run: *dry_run })
            }
        }
        Cmd::Promote { cmd } => promote::run(&repo, cmd, cli.yes),
        Cmd::Secrets { args } => secrets::run(&repo, args),
        Cmd::Tutor { lesson, lesson_flag, list, reset, workspace } => {
            let lesson = &lesson.or(*lesson_flag);
            let ws = workspace.clone().unwrap_or_else(tutor::default_workspace);
            tutor::run(&repo, &ws, *lesson, *list, *reset, cli.output, output::want_color(cli.color))
        }
        Cmd::Rollback { component, n, list, status, dry_run, env, site, ack } => {
            if let Some(dir) = &cli.mock {
                match env {
                    None => Err(goat_errors::coded("GB-039", "rollback on a fixture takes --env <environment>").into()),
                    Some(_) if *list || *status => Err(goat_errors::coded("GB-039", "--list and --status read host ledgers; on a fixture, read the state with `status --env <env>`").into()),
                    Some(e) => {
                        if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                            Err(goat_errors::coded("GB-008", "rollback is a mutation: pass --yes without a terminal (C10)").into())
                        } else {
                            verbs::Fixture::open(dir).and_then(|mut f| verbs::rollback(&mut f, e, component, *n, ack, *dry_run))
                        }
                    }
                }
            } else if *list {
                rollback::list(&repo, component, site.as_deref())
            } else if *status {
                rollback::status(&repo, component, site.as_deref())
            } else if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "rollback is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                rollback::roll(&repo, component, *n, *dry_run, site.as_deref())
            }
        }
        Cmd::Verify { component, env, group, dry_run } => {
            let req = converger::Converge { env, component: Some(component), group: group.as_deref(), node: None, actor: "", dry_run: *dry_run, verify_only: true, frozen: false, ladder: Default::default() };
            converger::select(&repo, cli.mock.as_deref()).and_then(|t| t.verify(&req))
        }
        Cmd::Diff { component, env, all: _, group } => match &cli.mock {
            Some(_) if group.is_some() => Err(goat_errors::coded("GB-242", "diff --group reads real hosts; a --mock fixture has no member groups to choose from".to_string()).into()),
            Some(dir) => verbs::Fixture::open(dir).and_then(|f| inspect::diff_mock(&f, env, component.as_deref())),
            None => inspect::diff(&repo, env, component.as_deref(), group.as_deref()),
        },
        Cmd::Runs { sub, verb, last } => {
            let state = PathBuf::from(settings::state_dir_abs(&repo));
            match sub {
                None => Ok(runs::list(&state, verb.as_deref(), *last)),
                Some(RunsCmd::Diff { a, b }) => runs::diff(&state, a, b),
            }
        }
        Cmd::Show { run } => runs::show(&PathBuf::from(settings::state_dir_abs(&repo)), run, !matches!(cli.output, OutputFormat::Table)),
        Cmd::History { component, component_flag, env } => {
            let component = component.as_deref().or(component_flag.as_deref()).unwrap_or_default();
            match &cli.mock {
                Some(dir) => verbs::Fixture::open(dir).and_then(|f| inspect::history_mock(&f, component, env)),
                None => inspect::history(&repo, component, env),
            }
        }
        Cmd::Plan { verb, component, env, group, n, site, out } => inspect::plan(&repo, cli.mock.as_deref(), &inspect::PlanOpts { verb, component, env: env.as_deref(), group: group.as_deref(), n: *n, site: site.as_deref(), out }),
        Cmd::Apply { plan } => {
            if !cli.yes && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "apply is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                inspect::apply(&repo, cli.mock.as_deref(), plan)
            }
        }
        Cmd::Endstate { site, facts, assay_rows, no_assay, strict, root } => endstate::run(
            &repo,
            &endstate::Options {
                site,
                facts: facts.as_deref(),
                assay_rows: assay_rows.as_deref(),
                run_assay: !*no_assay && facts.is_none(),
                strict: *strict,
                root: root.as_deref(),
                stream: matches!(cli.output, OutputFormat::Table),
            },
        ),
        Cmd::Assay { site, plan, only, vars, rows_out, values } => assay::run(
            &repo,
            &assay::Options { site, plan: *plan, only: only.as_deref(), vars, json_out: rows_out.as_deref(), values: values.as_deref(), stream: matches!(cli.output, OutputFormat::Table) },
        ),
        Cmd::Labels(LabelsArgs { group, inventory, group_vars, paper, out }) => labels::run(
            &repo,
            &labels::Options {
                group,
                inventory: inventory.as_deref(),
                group_vars: group_vars.as_deref(),
                papers: match paper {
                    LabelPaper::Letter => vec![labels::Paper::Letter],
                    LabelPaper::A4 => vec![labels::Paper::A4],
                    LabelPaper::Both => vec![labels::Paper::Letter, labels::Paper::A4],
                },
                out,
            },
        ),
        Cmd::Survey { envs, all, intra, inter, html } => {
            let html = html.as_deref().map(survey::html_path);
            let o = survey::Options { envs, all: *all, intra: *intra || !*inter, inter: *inter || !*intra, html: html.as_deref(), output: cli.output };
            match &cli.mock {
                Some(dir) => verbs::Fixture::open(dir).and_then(|f| survey::run_mock(&f, &o)),
                None => survey::run(&repo, &o),
            }
        }
        Cmd::Adopt { env } => match &cli.mock {
            Some(dir) => verbs::Fixture::open(dir).and_then(|f| inspect::adopt_mock(&f, env, cli.yes)),
            None => inspect::adopt(&repo, env, cli.yes),
        },
        Cmd::Standup { env, site, profile, ack, from, to, skip_obs, obs_only, dry_run, mode, parallel, graph, graph_charset, bundle, check, .. } => match &cli.mock {
            // The site is derived when --site is left out (one box, ADR 1213), and a
            // rehearsal still honours --dry-run, --from and --to.
            Some(dir) => verbs::Fixture::open(dir).and_then(|mut f| {
                let site = standup::site_for(&repo, Some(&f.config), env, site.as_deref())?;
                standup::mock(&mut f, env, &site, ack, standup::MockRun { dry_run: *dry_run, from: *from, to: *to })
            }),
            None => standup::site_for(&repo, None, env, site.as_deref()).and_then(|site| {
                if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                    Err(goat_errors::coded("GB-008", "standup is a mutation: pass --yes without a terminal (C10)").into())
                } else {
                    {
                    if *parallel {
                        progress::human("goatbuilder: --parallel is --mode max-speed, and is kept for one release; use --mode max-speed");
                    }
                    let max_speed = *parallel || *mode != Some(standup::RunMode::Sequential);
                    let graph = graph.unwrap_or(if *dry_run { standup::GraphView::Detailed } else { standup::GraphView::Main });
                    rungraph::set_charset(*graph_charset);
                    standup::standup(&repo, &standup::Options { ack, env, site: &site, profile: profile.as_deref(), from: *from, to: *to, skip_obs: *skip_obs, obs_only: *obs_only, dry_run: *dry_run, parallel: max_speed, graph, bundle: bundle.as_deref(), check: *check })
                }
                }
            }),
        },
        Cmd::Teardown { env, site, profile, dry_run, services, from, to, mode, graph, graph_charset } => match &cli.mock {
            Some(dir) => verbs::Fixture::open(dir).and_then(|mut f| standup::teardown_mock(&mut f, env, site, standup::MockRun { dry_run: *dry_run, from: *from, to: *to })),
            None if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) => {
                Err(goat_errors::coded("GB-008", "teardown is a mutation: pass --yes without a terminal (C10)").into())
            }
            None => {
                let graph = graph.unwrap_or(if *dry_run { standup::GraphView::Detailed } else { standup::GraphView::Main });
                rungraph::set_charset(*graph_charset);
                standup::teardown(&repo, &standup::Options { ack: "", env, site, profile: profile.as_deref(), from: *from, to: *to, skip_obs: false, obs_only: false, dry_run: *dry_run, parallel: *mode == Some(standup::RunMode::MaxSpeed), graph, bundle: None, check: false }, *services)
            }
        },
        Cmd::JoinNode { env, site, node, class, address, and, bundle, pass_var, via, from, to, dry_run, mode, graph, graph_charset, reseed, slots, peer, accept, ack } => {
            let graph = graph.unwrap_or(if *dry_run { standup::GraphView::Detailed } else { standup::GraphView::Main });
            rungraph::set_charset(*graph_charset);
            let o = joinnode::Options { ack, env, site, node, class, address: address.as_deref(), pass_var: pass_var.as_deref(), via, from: *from, to: *to, dry_run: *dry_run, parallel: *mode == Some(standup::RunMode::MaxSpeed), graph, bundle: bundle.as_deref() };
            if !peer.is_empty() && !*slots && !*reseed {
                Err(goat_errors::coded("GB-247", "--peer names a site whose side of the slots --slots or --reseed reads; give it with one of them").into())
            } else if accept.is_some() && !*reseed {
                Err(goat_errors::coded("GB-247", "--accept takes the digest the export or replay step of --reseed printed; give it with --reseed").into())
            } else if *slots {
                reseed::slots(&repo, &o, peer)
            } else if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "join-node is a mutation: pass --yes without a terminal (C10)").into())
            } else if *reseed {
                if peer.is_empty() && accept.is_none() {
                    joinnode::reseed(&repo, &o)
                } else {
                    reseed::rebuild(&repo, &o, peer, accept.as_deref())
                }
            } else if !and.is_empty() {
                let mut machines = vec![(node.clone(), address.clone().unwrap_or_default())];
                let parsed: std::result::Result<Vec<(String, String)>, String> = and.iter().map(|a| joinmany::parse_and(a)).collect();
                if let Err(e) = &parsed {
                    Err(goat_errors::coded("GB-247", e.clone()).into())
                } else if machines[0].1.is_empty() || *via == "usb" {
                    Err(goat_errors::coded("GB-247", "--and joins machines reached at an address: give --address for --node, and no --via usb").into())
                } else {
                    machines.extend(parsed.unwrap_or_default());
                    joinmany::join_many(&repo, &o, &machines)
                }
            } else {
                joinnode::join_node(&repo, &o)
            }
        }
        Cmd::RestoreCheck { path, kind, json } => {
            if *json && !matches!(cli.output, OutputFormat::Table) {
                Err(goat_errors::coded("GB-242", "restore-check --json prints its own document: leave out -o json|yaml, or --json").into())
            } else {
                restore_check::run(&restore_check::Options { path, kind, json: *json, table: matches!(cli.output, OutputFormat::Table).then_some(cli.color) })
            }
        }
        Cmd::Bundle(BundleArgs { env, site, arch, out, ubuntu, sign, dry_run }) => bundle::bundle(&repo, &bundle::Options { env, site, arch, out: out.as_deref(), ubuntu: ubuntu.as_deref(), sign: *sign, dry_run: *dry_run }),
        Cmd::Grow { dry_run } => {
            if !cli.yes && !*dry_run && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "grow is a mutation: pass --yes without a terminal (C10)").into())
            } else if !cli.yes && !*dry_run && federate::prompt::Terminal::present() {
                // At a terminal without --yes: every write is shown, then asked.
                grow::grow_with(&repo, false, Some(&mut federate::prompt::Terminal))
            } else if !cli.yes && !*dry_run {
                // stdin is a terminal but stderr is not (`grow 2>file`): a question
                // could not be seen, so without --yes nothing is written (C10).
                Err(goat_errors::coded("GB-008", "grow is a mutation: pass --yes without a terminal (C10); its question needs stdin and stderr at a terminal").into())
            } else {
                grow::grow(&repo, *dry_run)
            }
        }
        Cmd::Federate { verb: Some(federate::plan::Stage::Directory(d)), .. } => federate::directory::run(d, cli.output),
        Cmd::Federate { verb: Some(federate::plan::Stage::Backout(b)), .. } => {
            if !cli.yes && !b.dry_run && cli.mock.is_none() && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "federate backout is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                federate::backout::backout(&repo, &b.options(cli.mock.as_deref(), cli.yes, matches!(cli.output, OutputFormat::Table)))
            }
        }
        Cmd::Federate { verb: Some(federate::plan::Stage::Rotate(r)), .. } => {
            // A key this build does not rotate is refused before anything else.
            if let Err(e) = federate::rotation::refused(&r.partner, &r.key)
                .and_then(|()| federate::rotation::refused_stage(&r.partner, &r.key, r.stage.as_deref()))
            {
                Err(e)
            } else if !cli.yes && !r.dry_run && cli.mock.is_none() && !(r.key == "ca" && r.stage.is_none()) && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                // `rotate <partner> ca` with no stage only reads: it is not a mutation.
                Err(goat_errors::coded("GB-008", "federate rotate is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                federate::rotation::rotate(&repo, &r.options(cli.mock.as_deref(), matches!(cli.output, OutputFormat::Table)), &r.key, r.partner_holds_ipsec_ca.as_deref(), r.retire.as_deref(), r.new_seed.as_deref(), &r.ca_args())
            }
        }
        Cmd::Federate { verb: Some(stage), site, measure, .. } => {
            if !site.is_empty() {
                Err(goat_errors::coded("GB-239", "--context-dir, --cert, --ca-roots, --context and --profile-dir apply to the six verbs (goatbuilder federate init|lint|compose|diff|verify|apply), not to goatbuilder federate plan").into())
            } else if !measure.is_empty() {
                Err(goat_errors::coded("GB-239", "--over-ssh and its host flags apply to `goatbuilder federate init`, not to goatbuilder federate plan").into())
            } else {
                federate::plan::run(&repo, stage, cli.mock.as_deref())
            }
        }
        Cmd::Federate { verb: None, site, measure, edge_run, with, partner, plan, approve_plan, confirm, no_confirm, partner_key, partner_ca_fingerprint, agreement_digest, place_pointer_package, accept_partner_package, approve_admission, review_in_pr, env, as_party, edge_group, work, from, to, dry_run, resume, no_resume, bilateral } => {
            let with = with.as_deref().unwrap_or_default();
            let cfg_path = cli.mock.as_ref().map(|m| m.join("goatbuilder.yaml")).unwrap_or_else(|| repo.join("ops/goatbuilder/goatbuilder.yaml"));
            // `--side edge` alone on a peering run is the edge driver's run of
            // a two-driver peering (federate/handoff.rs). `--side` is also init's
            // phase-3 half (federate/measure.rs): beside another measure flag,
            // after a verb's name, or on status or allocate, it is a misplaced
            // init flag or ignored, and gets the message it always got below.
            let side_edge_alone = measure.side.as_deref() == Some("edge")
                && federate::measure::MeasureArgs { side: None, ..(**measure).clone() }.is_empty()
                && !goat_federation::verbs::VERB_NAMES.contains(&with)
                && !matches!(with, "status" | "allocate");
            if side_edge_alone {
                if !cli.yes && !*dry_run && cli.mock.is_none() && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                    Err(goat_errors::coded("GB-008", "federate is a mutation: pass --yes without a terminal (C10)").into())
                } else {
                    let o = federate::Options { with, env: env.as_deref(), r#as: as_party.as_deref(), edge_group: edge_group.as_deref(), work: work.as_deref(), mock: cli.mock.as_deref(), from: *from, to: *to, dry_run: *dry_run, table: matches!(cli.output, OutputFormat::Table) };
                    let at = federate::work_dir(&o);
                    // The edge group the edge driver's run uses, and the scope its
                    // printed commands carry back to the controller.
                    let group = edge_group.clone().unwrap_or_else(|| format!("{with}_edge"));
                    let mut scope = vec!["--edge-group".to_string(), group.clone()];
                    if let Some(e) = env.as_deref() {
                        scope.extend(["--env".to_string(), e.to_string()]);
                    }
                    federate::handoff::edge_run(&repo, edge_run, *from, *to, std::path::Path::new(&at), &group, scope).and_then(|e| {
                        let mut s = federate::Surface { edge: Some(e), ..Default::default() };
                        federate::federate_with(&repo, &o, &mut s)
                    })
                }
            } else if edge_run.expect_commit.is_some() || !edge_run.expect.is_empty() || edge_run.stop.is_some() {
                Err(goat_errors::coded("GB-189", "--expect-commit, --expect and --stop belong to the edge driver's run, `goatbuilder federate <partner> --side edge`").into())
            } else if with == "status" {
                let format = match cli.output {
                    OutputFormat::Table => federate::status::Format::Table,
                    OutputFormat::Json => federate::status::Format::Json,
                    OutputFormat::Yaml => federate::status::Format::Yaml,
                };
                federate::status::status(&cfg_path, partner.as_deref(), env.as_deref(), work.as_deref(), format)
            } else if matches!(with, "deploy" | "test") && partner.is_none() {
                Err(goat_errors::coded("GB-189", format!("`goatbuilder federate {with}` needs the partner: goatbuilder federate {with} <partner>")).into())
            } else if partner.is_some() && !matches!(with, "deploy" | "test" | "allocate") {
                Err(goat_errors::coded("GB-189", format!("unexpected argument '{}': only a stage word (status, deploy, test) takes a partner after it, and `allocate` the one peering to allocate", partner.as_deref().unwrap_or_default())).into())
            } else if (partner_key.is_some() || !partner_ca_fingerprint.is_empty() || agreement_digest.is_some() || place_pointer_package.is_some() || accept_partner_package.is_some()) && matches!(with, "deploy" | "test") {
                Err(goat_errors::coded("GB-189", format!("--partner-key, --partner-ca-fingerprint, --agreement-digest, --place-pointer-package and --accept-partner-package belong to phases 5 and 6 of `goatbuilder federate <partner>`, not to {with}")).into())
            } else if bilateral.is_some() && with != "test" {
                Err(goat_errors::coded("GB-189", "--bilateral belongs to `goatbuilder federate test <partner>`: it runs phase 14 on a session both sides derive").into())
            } else if (*confirm || approve_admission.is_some() || *review_in_pr) && with == "test" {
                Err(goat_errors::coded("GB-189", "--confirm, --approve-admission and --review-in-pr do not apply to `goatbuilder federate test`").into())
            } else if (approve_admission.is_some() || *review_in_pr || *confirm) && with == "deploy" && *from > 10 {
                Err(goat_errors::coded("GB-189", "--approve-admission, --review-in-pr and --confirm are for phase 10, and deploy --from 11 starts after it").into())
            } else if (approve_admission.is_some() || *review_in_pr) && with != "deploy" {
                Err(goat_errors::coded("GB-189", "--approve-admission and --review-in-pr belong to `goatbuilder federate deploy <partner>`: phase 10 is admitted by the command only from an approved plan").into())
            } else if ((partner_key.is_some() || !partner_ca_fingerprint.is_empty() || place_pointer_package.is_some() || accept_partner_package.is_some()) && !(*from <= 5 && 5 <= *to)) || (agreement_digest.is_some() && !(*from <= 6 && 6 <= *to)) {
                Err(goat_errors::coded("GB-189", "--partner-key, --partner-ca-fingerprint, --place-pointer-package and --accept-partner-package are for phase 5 and --agreement-digest for phase 6; this run's --from/--to leave that phase out").into())
            } else if (plan.is_some() || approve_plan.is_some()) && with != "deploy" {
                Err(goat_errors::coded("GB-189", "--plan and --approve-plan belong to `goatbuilder federate deploy <partner>`").into())
            } else if matches!(with, "deploy" | "test") && (*to != 99 || *resume || *no_resume) {
                Err(goat_errors::coded("GB-189", format!("`goatbuilder federate {with}` runs its own phases: --to, --resume and --no-resume do not apply to it")).into())
            // A mock executes nothing, with or without --dry-run, so it mutates nothing.
            } else if !site.is_empty() && goat_federation::verbs::VERB_NAMES.contains(&with) {
                // `federate --context-dir D init`: clap read the verb as a partner.
                Err(goat_errors::coded("GB-238", format!("put --context-dir, --cert, --ca-roots, --context and --profile-dir after the verb: goatbuilder federate {with} --context-dir <dir> ...")).into())
            } else if !site.is_empty() {
                Err(goat_errors::coded("GB-239", "--context-dir, --cert, --ca-roots, --context and --profile-dir apply to the six verbs (goatbuilder federate init|lint|compose|diff|verify|apply), not to a peering run").into())
            } else if !measure.is_empty() {
                Err(goat_errors::coded("GB-239", "--over-ssh and its host flags apply to `goatbuilder federate init`; a peering run measures phase 3 over SSH with FED_MEASURE=ssh (for init, put the flags after the word init)").into())
            } else if !cli.yes && !*dry_run && cli.mock.is_none() && !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
                Err(goat_errors::coded("GB-008", "federate is a mutation: pass --yes without a terminal (C10)").into())
            } else {
                let name = partner.as_deref().unwrap_or(with);
                let o = federate::Options { with: name, env: env.as_deref(), r#as: as_party.as_deref(), edge_group: edge_group.as_deref(), work: work.as_deref(), mock: cli.mock.as_deref(), from: *from, to: *to, dry_run: *dry_run, table: matches!(cli.output, OutputFormat::Table) };
                match with {
                    "deploy" => federate::deploy::deploy(&repo, &o, plan.as_deref(), approve_plan.as_deref(), &mut federate::prompt::Terminal, federate::Admission { approve: approve_admission.clone(), review_in_pr: *review_in_pr, by_hand: *no_confirm }, federate::prompt::ask_by_default(*confirm, *no_confirm)),
                    "test" => federate::deploy::test_bilateral(&repo, &o, *bilateral),
                    // `allocate <peering>`: that peering alone, beside hand-written ones.
                    "allocate" if partner.is_some() => federate::peering_files::run_scoped(&repo, &federate::Options { with, ..o }, partner.as_deref()),
                    _ => {
                        let values = federate::Values { ask: federate::prompt::ask_by_default(*confirm, *no_confirm), partner_key: partner_key.clone(), partner_ca_fingerprint: partner_ca_fingerprint.clone(), agreement_digest: agreement_digest.clone(), pointer_package: place_pointer_package.clone(), partner_package: accept_partner_package.clone() };
                        let admission = federate::Admission { approve: approve_admission.clone(), review_in_pr: *review_in_pr, by_hand: *no_confirm };
                        let ask = values.ask;
                        // With a person at the terminal, phase 10 hands over to
                        // plan, deploy and test: one command, the two prompts.
                        let hand_off_at_10 = ask && federate::prompt::Terminal::present() && !*dry_run && cli.mock.is_none();
                        let mut s = federate::Surface { resume: !*no_resume, values, admission: admission.clone(), ask: Some(Box::new(federate::prompt::Terminal)), hand_off_at_10, ..Default::default() };
                        federate::deploy::whole(&repo, &o, &mut s, &mut federate::prompt::Terminal, admission, ask)
                    }
                }
            }
        }
    };
    // The run ends with the verb: its record goes to <state>/runs/<id>/run.json.
    // Every run that reached its first phase, or started a process, is recorded,
    // a refusal or failure inside a phase included: that is why it stopped. A
    // refusal of the arguments before any phase leaves nothing; its reason is
    // already printed.
    if let Some(run) = runner::end().filter(|r| !r.phases.is_empty() || !r.commands.is_empty()) {
        let (exit, error, stop) = match &report {
            Ok(r) => (r.exit, None, runs::stop_rows(r)),
            Err(e) => {
                let code = e
                    .downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.clone());
                (
                    code.as_deref()
                        .and_then(goat_errors::explain)
                        .and_then(|x| x.exit)
                        .unwrap_or(EXIT_USAGE),
                    Some(format!("{e:#}")),
                    Vec::new(),
                )
            }
        };
        // What the steps left owed prints where the run ends, so a run that
        // passed with a peer it could not read does not read as complete.
        for o in &run.owed {
            progress::human(&format!("owed (phase {}): {}", o.phase, o.line));
        }
        match runs::write(&run, exit, error.as_deref(), &stop) {
            Ok(path) => progress::human(&format!("run record: {}", path.display())),
            Err(e) => progress::human(&format!(
                "goatbuilder: the run record was not written: {e:#}"
            )),
        }
    }

    // A run inside the tutor's workspace (or with $GOATBUILDER_TUTOR set) is
    // logged there, so `goatbuilder tutor` can check what the learner did.
    // `secrets exec -- <command>` carries someone else's command line, which
    // can hold anything; the tutor has no lesson that needs it recorded.
    let tutor_done = if matches!(cli.cmd, Cmd::Tutor { .. } | Cmd::Secrets { .. }) {
        None
    } else {
        tutor::log_run(&cli, &report)
    };

    match report {
        Ok(report) => {
            // A verb that printed a document of its own (`promote status --json`,
            // `promote readiness`) carries no rows; nothing is appended to it.
            let already_shown = report.printed && matches!(cli.output, OutputFormat::Table);
            if !report.checks.is_empty() && !already_shown {
                println!("{}", output::render(&report, cli.output, cli.color));
            }
            // A stop after the verb's own view (its verdict, code and reason)
            // still reaches the terminal: the view does not say why it stopped.
            if already_shown {
                if let Some(rows) = output::after_view(&report, cli.color) {
                    println!("{rows}");
                }
            }
            if let Some(done) = tutor_done.as_ref().filter(|_| !progress::json()) {
                eprintln!("{done}");
            }
            show_setup_keys_once();
            progress::run_finish(report.exit, runner::failed_step().as_deref());
            std::process::exit(report.exit);
        }
        Err(e) => {
            // Every error leaves this binary interpreted (ADR 1199): the
            // message in the script's own words, then — at a terminal, or
            // with GOAT_EXPLAIN=1 — what it means and what to do, for our own
            // coded refusal and for any tool's words carried inside it.
            let text = format!("{e:#}");
            let code = e
                .downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.clone());
            let interp = match &code {
                Some(c) => goat_errors::interpret_coded(c, &text),
                None => goat_errors::interpret(&text),
            };
            let exit = code
                .as_deref()
                .and_then(goat_errors::explain)
                .and_then(|e| e.exit)
                .unwrap_or(EXIT_USAGE);
            // --progress json: stderr is the events, so the error is the run-finish
            // event's; a document on stdout is still written below.
            if progress::json() {
                progress::run_finish_error(exit, &text, code.as_deref());
                match cli.output {
                    OutputFormat::Table => {}
                    OutputFormat::Json => println!(
                        "{}",
                        serde_json::to_string_pretty(&ErrorOut::new(
                            &text,
                            code.as_deref(),
                            &interp
                        ))
                        .unwrap_or_default()
                    ),
                    OutputFormat::Yaml => println!(
                        "{}",
                        serde_yaml::to_string(&ErrorOut::new(&text, code.as_deref(), &interp))
                            .unwrap_or_default()
                    ),
                }
                std::process::exit(exit);
            }
            match cli.output {
                OutputFormat::Table => {
                    let terminal = std::io::IsTerminal::is_terminal(&std::io::stderr());
                    let on = output::want_color(cli.color);
                    if terminal {
                        eprintln!("{}\n", output::refusal_line(&text, on));
                    } else {
                        eprintln!("goatbuilder: {text}");
                    }
                    if goat_errors::explain_on_stderr() {
                        let human = goat_errors::render_human(&interp, "goatbuilder");
                        if terminal {
                            eprint!("{}", output::explanation_page(&human, on));
                        } else {
                            eprint!("{human}");
                        }
                    } else if let Some(c) = &code {
                        eprintln!("  ({c} — goatbuilder explain {c})");
                    }
                    if let Some(done) = &tutor_done {
                        eprintln!("{done}");
                    }
                }
                // The human line stays on stderr, with its code as in table
                // mode, so a log of stderr alone names it; the structured
                // document goes to stdout like every report, so a consumer
                // parses one stream.
                OutputFormat::Json => {
                    eprintln!("goatbuilder: {text}");
                    if let Some(c) = &code {
                        eprintln!("  ({c} — goatbuilder explain {c})");
                    }
                    println!(
                        "{}",
                        serde_json::to_string_pretty(&ErrorOut::new(
                            &text,
                            code.as_deref(),
                            &interp
                        ))
                        .unwrap_or_default()
                    );
                }
                OutputFormat::Yaml => {
                    eprintln!("goatbuilder: {text}");
                    if let Some(c) = &code {
                        eprintln!("  ({c} — goatbuilder explain {c})");
                    }
                    println!(
                        "{}",
                        serde_yaml::to_string(&ErrorOut::new(&text, code.as_deref(), &interp))
                            .unwrap_or_default()
                    );
                }
            }
            show_setup_keys_once();
            std::process::exit(exit);
        }
    }
}

/// The machine shape of an interpreted error (`-o json|yaml`).
#[derive(Serialize)]
struct ErrorOut<'a> {
    schema: &'static str,
    error: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    code: Option<&'a str>,
    interpretation: &'a goat_errors::Interpretation,
    /// As a report's: the deprecated items this run used, absent when none.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    deprecations: Vec<deprecation::Used>,
}

impl<'a> ErrorOut<'a> {
    /// A refused run's document, with the deprecated items the run recorded
    /// (`deprecation::record`), as `Report::new` carries them.
    fn new(
        error: &'a str,
        code: Option<&'a str>,
        interpretation: &'a goat_errors::Interpretation,
    ) -> Self {
        ErrorOut {
            schema: "goatbuilder.error/v1",
            error,
            code,
            interpretation,
            deprecations: deprecation::recorded(),
        }
    }
}

#[cfg(test)]
mod ack_tests {
    use super::parse_ack;

    /// A placeholder never reaches the record as the actor; a name does, and
    /// an empty value (no --ack given) is left for each verb to require.
    #[test]
    fn a_placeholder_ack_is_refused() {
        assert!(parse_ack("<your name>").is_err());
        assert!(parse_ack("<name>").is_err());
        assert_eq!(parse_ack("Test Person").unwrap(), "Test Person");
        assert_eq!(parse_ack("").unwrap(), "");
    }
}

#[cfg(test)]
mod deprecation_tests {
    use super::Cli;
    use clap::CommandFactory;

    /// The whole command tree parsed on a thread with the main thread's stack
    /// (8 MiB): a test thread's 2 MiB default is too small for it in a debug build.
    fn on_main_sized_stack<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> T {
        std::thread::Builder::new()
            .stack_size(8 << 20)
            .spawn(f)
            .unwrap()
            .join()
            .unwrap()
    }

    fn warnings_for(list: &str, argv: &[&str]) -> Vec<String> {
        let (list, argv): (String, Vec<String>) = (
            list.to_string(),
            argv.iter().map(|s| s.to_string()).collect(),
        );
        on_main_sized_stack(move || {
            let deps = crate::deprecation::parse(&list).unwrap();
            let m = Cli::command().try_get_matches_from(&argv).unwrap();
            crate::deprecation::warnings(&deps, &Cli::command(), &m, &argv, "0.7.0")
        })
    }

    const STATUS_COMPONENT: &str = "deprecations:\n  - {command: goatbuilder status, flag: --component, replacement: --only, deprecated_in: goatbuilder/v0.7.0}\n";

    /// The command tree main parses with is the one the list is read against:
    /// a real command and flag of this build, named in a list, warn when used.
    #[test]
    fn a_listed_flag_of_this_build_warns_when_used_and_only_then() {
        assert_eq!(
            warnings_for(STATUS_COMPONENT, &["goatbuilder", "status", "--env", "dev", "--component", "netbird"]),
            vec!["warning: `goatbuilder status --component` is deprecated since goatbuilder/v0.7.0 and will be removed in a later release; use --only instead".to_string()]
        );
        assert!(
            warnings_for(STATUS_COMPONENT, &["goatbuilder", "status", "--env", "dev"]).is_empty()
        );
    }

    fn used_for(list: &str, argv: &[&str]) -> Vec<crate::deprecation::Used> {
        let (list, argv): (String, Vec<String>) = (
            list.to_string(),
            argv.iter().map(|s| s.to_string()).collect(),
        );
        on_main_sized_stack(move || {
            let deps = crate::deprecation::parse(&list).unwrap();
            let m = Cli::command().try_get_matches_from(&argv).unwrap();
            crate::deprecation::in_use(&deps, &Cli::command(), &m, &argv, "0.7.0")
        })
    }

    /// The run's document carries the deprecated items it used, under
    /// `deprecations`, in -o json and -o yaml alike; a run that used none has
    /// no such field, so the documents of the last release are unchanged.
    #[test]
    fn a_report_lists_the_deprecated_items_the_run_used() {
        let used = used_for(
            STATUS_COMPONENT,
            &[
                "goatbuilder",
                "status",
                "--env",
                "dev",
                "--component",
                "netbird",
            ],
        );
        let mut r = crate::Report::new("status", vec![], crate::EXIT_REFUSED);
        let plain = crate::output::render(
            &r,
            crate::OutputFormat::Json,
            crate::output::ColorChoice::Never,
        );
        let v: serde_json::Value = serde_json::from_str(&plain).unwrap();
        assert!(v.get("deprecations").is_none(), "{plain}");
        r.deprecations = used;
        let v: serde_json::Value = serde_json::from_str(&crate::output::render(
            &r,
            crate::OutputFormat::Json,
            crate::output::ColorChoice::Never,
        ))
        .unwrap();
        assert_eq!(v["deprecations"][0]["flag"], "--component");
        assert_eq!(v["deprecations"][0]["replacement"], "--only");
        assert!(v["deprecations"][0]["warning"]
            .as_str()
            .unwrap()
            .starts_with("warning: `goatbuilder status --component`"));
        let y: serde_yaml::Value = serde_yaml::from_str(&crate::output::render(
            &r,
            crate::OutputFormat::Yaml,
            crate::output::ColorChoice::Never,
        ))
        .unwrap();
        assert_eq!(y["deprecations"][0]["flag"].as_str(), Some("--component"));
    }

    /// A refused run's error document carries them too.
    #[test]
    fn an_error_document_lists_the_deprecated_items_the_run_used() {
        let used = used_for(
            STATUS_COMPONENT,
            &[
                "goatbuilder",
                "status",
                "--env",
                "dev",
                "--component",
                "netbird",
            ],
        );
        let interp = goat_errors::interpret("nothing known");
        let doc = |d: &[crate::deprecation::Used]| {
            serde_json::to_value(crate::ErrorOut {
                schema: "goatbuilder.error/v1",
                error: "x",
                code: None,
                interpretation: &interp,
                deprecations: d.to_vec(),
            })
            .unwrap()
        };
        assert!(doc(&[]).get("deprecations").is_none());
        assert_eq!(doc(&used)["deprecations"][0]["flag"], "--component");
    }

    /// What main records reaches every document the run builds: `Report::new`
    /// and the error document read the list `deprecation::record` keeps. The
    /// list is a process-wide OnceLock that is set once, so the check runs in a
    /// process of its own (this test binary, re-run on the one ignored test
    /// below); recorded here, it would reach every other test's report.
    #[test]
    fn a_recorded_list_reaches_the_reports_and_error_documents_of_the_run() {
        let exe = std::env::current_exe().unwrap();
        let out = std::process::Command::new(exe)
            .args([
                "deprecation_tests::recorded_in_its_own_process",
                "--exact",
                "--ignored",
                "--test-threads=1",
                "--nocapture",
            ])
            .output()
            .unwrap();
        let said = format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(out.status.success(), "{said}");
        assert!(
            said.contains("test result: ok. 1 passed"),
            "the child ran no test: {said}"
        );
    }

    /// Run only by the test above, in its own process.
    #[test]
    #[ignore = "records the process-wide list; run in its own process by a_recorded_list_reaches_the_reports_and_error_documents_of_the_run"]
    fn recorded_in_its_own_process() {
        // Under --include-ignored beside the other tests it would record into
        // their process; it acts only when named alone, as the test above runs it.
        if !std::env::args().any(|a| a == "deprecation_tests::recorded_in_its_own_process") {
            return;
        }
        assert!(
            crate::Report::new("status", vec![], crate::EXIT_REFUSED)
                .deprecations
                .is_empty(),
            "nothing recorded yet"
        );
        crate::deprecation::record(used_for(
            STATUS_COMPONENT,
            &[
                "goatbuilder",
                "status",
                "--env",
                "dev",
                "--component",
                "netbird",
            ],
        ));
        let r = crate::Report::new("status", vec![], crate::EXIT_REFUSED);
        let v: serde_json::Value = serde_json::from_str(&crate::output::render(
            &r,
            crate::OutputFormat::Json,
            crate::output::ColorChoice::Never,
        ))
        .unwrap();
        assert_eq!(v["deprecations"][0]["flag"], "--component", "{v}");
        let interp = goat_errors::interpret("nothing known");
        let e = serde_json::to_value(crate::ErrorOut::new("x", None, &interp)).unwrap();
        assert_eq!(e["deprecations"][0]["replacement"], "--only", "{e}");
    }

    /// The list this build ships reads, so main never runs without it.
    #[test]
    fn the_shipped_list_reads() {
        crate::deprecation::shipped().unwrap();
    }
}

#[cfg(test)]
mod join_node_help_tests {
    use super::Cli;
    use clap::CommandFactory;

    /// `join-node --help` names, under `--class`, exactly the types whose files
    /// are in ops/goatbuilder/targets/: the classes join-node accepts.
    #[test]
    fn join_node_help_lists_every_type_file() {
        let dir =
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/goatbuilder/targets");
        let mut files: Vec<String> = std::fs::read_dir(&dir)
            .unwrap()
            .flatten()
            .filter_map(|e| {
                e.file_name()
                    .to_str()?
                    .strip_suffix(".yaml")
                    .map(String::from)
            })
            .collect();
        files.sort();
        // The whole command tree needs the main thread's stack in a debug build.
        let help = std::thread::Builder::new()
            .stack_size(8 << 20)
            .spawn(|| {
                let cmd = Cli::command();
                let join = cmd.find_subcommand("join-node").unwrap();
                let help = join
                    .get_arguments()
                    .find(|a| a.get_id() == "class")
                    .and_then(|a| a.get_help())
                    .map(|h| h.to_string())
                    .unwrap_or_default();
                help
            })
            .unwrap()
            .join()
            .unwrap();
        // The names are listed after the help's first colon, up to its first full stop.
        let list = help
            .split_once(": ")
            .map(|(_, r)| r.split('.').next().unwrap_or(r))
            .unwrap_or("");
        let mut listed: Vec<String> = list
            .split([',', '|'])
            .map(|w| w.trim().to_string())
            .filter(|w| !w.is_empty())
            .collect();
        listed.sort();
        assert_eq!(
            listed,
            files,
            "join-node --help lists {} classes; {} has {} type files. The help: {help}",
            listed.len(),
            dir.display(),
            files.len()
        );
    }
}
