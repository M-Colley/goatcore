//! Phase arguments, and the command, environment and tokens each phase runs with.

use super::*;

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
pub(super) fn lock_before_resume(repo: &Path, group: &str) -> Option<String> {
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

pub(super) fn in_range(n: u32, o: &Options) -> bool {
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
pub(super) const PUBSUB_TOKEN: &str = "FORGEJO_PUBSUB_TOKEN";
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
pub(super) struct RunState {
    pub(super) trunk: Option<String>,
    pub(super) pubsub_token: Option<String>,
    /// The service tokens this run's own mint step made (or found in the
    /// store), by variable name. The mint stores each one and writes a
    /// reference; a run whose shell already holds resolved values reads no new
    /// reference, so the steps after the mint found them empty. Held here and
    /// handed to each later phase child; never written to disk.
    pub(super) minted: Vec<(String, String)>,
}

impl RunState {
    /// The secret values this run holds, withheld from every line of output
    /// from now on (crate::redact, #1586).
    pub(super) fn withhold(&self) {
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
    pub(super) fn from_operator() -> Self {
        RunState {
            trunk: None,
            pubsub_token: std::env::var(PUBSUB_TOKEN).ok().filter(|v| !v.is_empty()),
            minted: Vec::new(),
        }
    }
}

/// The step that mints the goatnet's NetBird service identities.
pub(super) fn is_identity_mint(cmd: &str) -> bool {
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
pub(super) fn minted_tokens(
    repo: &Path,
    s: &Site,
    cmd: &str,
    rs: &RunState,
) -> Vec<(String, String)> {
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
pub(super) fn resumed_tokens(
    repo: &Path,
    s: &Site,
    rs: &RunState,
) -> Result<Vec<(String, String)>, String> {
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
pub(super) fn site_phase_command(repo: &Path, s: &Site, cmd: &str, rs: &RunState) -> Cmd {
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
    // The registry read token for the phase's plays (src/registry_token.rs).
    crate::registry_token::apply(repo, &mut c);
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
pub(super) fn phase11_owner_word(owner: &str) -> String {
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
pub(super) fn bootstrap_owner(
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

pub(super) fn owner_word(owner: &str) -> String {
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

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;
    use std::process::Command;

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

    /// A phase number is 1..14; a lettered id from the old numbering is refused
    /// with the phase it became, in goat-standup.sh's words; anything else is
    /// refused with the range.
    #[test]
    fn a_phase_argument_is_a_whole_phase_or_names_the_phase_it_became() {
        assert_eq!(phase_arg("1"), Ok(1));
        assert_eq!(phase_arg("7"), Ok(7));
        assert_eq!(phase_arg("14"), Ok(LAST_PHASE));
        let range = Err(format!("want a phase number 1..{LAST_PHASE} (docs/operations/goatnet-standup.md §\"Phase numbers\")"));
        for v in ["15", "x", "", "-1"] {
            assert_eq!(phase_arg(v), range, "{v:?}");
        }
        let start = Err(
            "phases start at 1 now; the gates are phase 1, the host baseline phase 2".to_string(),
        );
        assert_eq!(phase_arg("0"), start);
        assert_eq!(phase_arg("0b"), start);
        assert_eq!(
            phase_arg("6b"),
            Err("phase 6b is now part of phase 5".to_string())
        );
        for v in ["7a", "7b", "7c"] {
            assert_eq!(
                phase_arg(v),
                Err(format!("phase {v} is now part of phase 6"))
            );
        }
        for v in ["9b", "9c"] {
            assert_eq!(
                phase_arg(v),
                Err(format!("phase {v} is now part of phase 7"))
            );
        }
        assert_eq!(
            phase_arg("12m"),
            Err("the first-login step is now phase 11".to_string())
        );
    }

    /// Resuming past phase 1: a free lock (or this session's) is None; a held
    /// one is the script's own words, stdout then stderr.
    #[test]
    fn a_resume_reads_the_lock_scripts_refusal() {
        let repo = crate::testdir::path("gb-lock-resume-");
        std::fs::create_dir_all(repo.join("ops/scripts")).unwrap();
        std::fs::write(
            repo.join(crate::lock::SCRIPT),
            "import sys\nargs = sys.argv[1:]\nif args[2:3] != ['check-groups']:\n    sys.exit(9)\nif args[3] == 'held_hosts':\n    print('held by another operator')\n    sys.stderr.write('GB-510: the goatnet lock is held\\n')\n    sys.exit(3)\n",
        )
        .unwrap();
        assert_eq!(lock_before_resume(&repo, "free_hosts"), None);
        assert_eq!(
            lock_before_resume(&repo, "held_hosts").as_deref(),
            Some("held by another operator\nGB-510: the goatnet lock is held")
        );
    }

    /// The tokens a mint step made are read back from its emitter (`--emit-env`,
    /// NUL-ended records) through the runner; a failed read is an empty list.
    #[test]
    fn the_mint_steps_tokens_are_read_back_from_its_emitter() {
        let repo = crate::testdir::path("gb-minted-tokens-");
        crate::test_support::executable(
            &repo.join("ops/scripts/standup-phase-run"),
            STAND_IN_RUNNER,
        );
        crate::test_support::executable(
            &repo.join("ops/scripts/ids"),
            "#!/bin/sh\n[ \"$1\" = --emit-env ] || exit 7\nprintf 'ZAGROS_PORTAL_NB_SVC_TOKEN=nbp_one\\000ZAGROS_WARRANT_NB_API_TOKEN=nbp_two\\000'\n",
        );
        let s = test_site(false);
        let mint = format!("'{}/ops/scripts/ids' --mint", repo.display());
        assert_eq!(
            minted_tokens(&repo, &s, &mint, &RunState::default()),
            vec![
                (
                    "ZAGROS_PORTAL_NB_SVC_TOKEN".to_string(),
                    "nbp_one".to_string()
                ),
                (
                    "ZAGROS_WARRANT_NB_API_TOKEN".to_string(),
                    "nbp_two".to_string()
                )
            ]
        );
        assert!(minted_tokens(&repo, &s, "false --mint", &RunState::default()).is_empty());
    }

    /// A resume past the mint loads every stored token in one read, without the
    /// completeness marker; a refusal is the tool's own words.
    #[test]
    fn a_resume_loads_the_stored_tokens_or_says_why_not() {
        assert_eq!(resume_tokens_command(Path::new("/r"), &test_site(false)), "python3 '/r/ops/scripts/netbird-service-identities.py' zagros --group zagros_hosts --emit-env --require-all");
        let repo = crate::testdir::path("gb-resumed-tokens-");
        crate::test_support::executable(
            &repo.join("ops/scripts/standup-phase-run"),
            STAND_IN_RUNNER,
        );
        std::fs::write(
            repo.join("ops/scripts/netbird-service-identities.py"),
            r#"import sys
args = sys.argv[1:]
if "--emit-env" not in args or "--require-all" not in args:
    sys.exit(9)
if args[0] == "zagros":
    sys.stdout.write("ZAGROS_PORTAL_NB_SVC_TOKEN=nbp_one\0GOAT_EMIT_COMPLETE=1\0")
else:
    sys.stderr.write("GB-395: not stored: OTHER_PORTAL_NB_SVC_TOKEN\n")
    sys.exit(1)
"#,
        )
        .unwrap();
        assert_eq!(
            resumed_tokens(&repo, &test_site(false), &RunState::default()),
            Ok(vec![(
                "ZAGROS_PORTAL_NB_SVC_TOKEN".to_string(),
                "nbp_one".to_string()
            )])
        );
        let other = Site {
            site: "other".into(),
            group: "other_hosts".into(),
            ..test_site(false)
        };
        assert_eq!(
            resumed_tokens(&repo, &other, &RunState::default()),
            Err("GB-395: not stored: OTHER_PORTAL_NB_SVC_TOKEN".to_string())
        );
    }

    /// The secret values a run holds are withheld from its output from then on;
    /// the trunk commit is not a secret.
    #[test]
    fn the_runs_secret_values_are_withheld_from_its_output() {
        let rs = RunState {
            trunk: Some("0123456789abcdef".into()),
            pubsub_token: Some("pubsub-withheld-4b1e9c".into()),
            minted: vec![(
                "ZAGROS_PORTAL_NB_SVC_TOKEN".into(),
                "minted-withheld-7d2f0a".into(),
            )],
        };
        rs.withhold();
        let w = crate::redact::WITHHELD;
        assert_eq!(
            crate::redact::line("token pubsub-withheld-4b1e9c and minted-withheld-7d2f0a"),
            format!("token {w} and {w}")
        );
        assert_eq!(
            crate::redact::line("trunk 0123456789abcdef"),
            "trunk 0123456789abcdef"
        );
    }

    /// The operator's environment is read once, at the start: GOAT_AWS_PROFILE
    /// and HOME for the site, FORGEJO_PUBSUB_TOKEN for the run, an empty value
    /// being none. Each is read in a process of its own (this test binary, run
    /// on the ignored test below), so no other test's environment is changed.
    #[test]
    fn the_operator_environment_is_read_at_the_start_and_an_empty_value_is_none() {
        let exe = std::env::current_exe().unwrap();
        for (aws, token, want) in [
            ("acme-prof", "pubsub-token-value", "set"),
            ("", "", "empty"),
        ] {
            let out = Command::new(&exe)
                .args([
                    "standup::tests::operator_environment_in_its_own_process",
                    "--exact",
                    "--ignored",
                    "--test-threads=1",
                    "--nocapture",
                ])
                .env("GOAT_AWS_PROFILE", aws)
                .env(PUBSUB_TOKEN, token)
                .env("HOME", "/home/a-test-user")
                .env("GB_TEST_OPERATOR_ENV", want)
                .output()
                .unwrap();
            let said = format!(
                "{}{}",
                String::from_utf8_lossy(&out.stdout),
                String::from_utf8_lossy(&out.stderr)
            );
            assert!(out.status.success(), "{want}: {said}");
            assert!(
                said.contains("test result: ok. 1 passed"),
                "{want}: the child ran no test: {said}"
            );
        }
    }
}
