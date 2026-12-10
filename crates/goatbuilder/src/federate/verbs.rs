//! `goatbuilder federate init|lint|compose|diff|verify|apply`: the six
//! federation verbs, run in process from the `goat-federation` library, with
//! the same arguments, output and exit codes as `goat federate <verb>`
//! (`goat_federation::verbs`).
//!
//! What goatbuilder supplies that the library cannot know is where this
//! party's own state is: the declaration (`federation.toml`), the mTLS
//! certificate and the CA roots. goatbuilder has no profile of its own, so
//! these come from, in order:
//!
//!   1. `--context-dir DIR` (or `$GOAT_CONTEXT_DIR`): the directory that holds
//!      `federation.toml`, `mtls.cert.pem` and `ca-roots.pem`;
//!   2. otherwise the goat context directory, found the way `goat` finds it
//!      (crates/goat-cli/src/profile.rs `Profile::resolve`): `--profile-dir`,
//!      else `$GOAT_PROFILE_DIR`, else `$HOME/.goat` (`%USERPROFILE%` when
//!      `$HOME` is unset), then `contexts/<name>` where the name is
//!      `--context`, else `$GOAT_CONTEXT`, else `current_context` in
//!      `config.toml` (read with goat's own line rule), else `default`;
//!
//! and `--cert FILE` / `--ca-roots FILE` override the two files inside it.
//! Only `init` reads all three; `verify` and `apply` read the declaration only
//! when `--as` is absent; lint, compose and diff read none of it. When none of
//! these resolves, the verb stops with GB-100 and names what to supply.

use std::io::Write;
use std::path::{Path, PathBuf};

use anyhow::Result;
use clap::{Args, Parser};
use goat_federation::verbs::{self, FederateCmd, Site};

use super::measure::MeasureArgs;

/// Where this party's own state is, for the verbs that read it.
#[derive(Args, Debug, Clone, Default)]
pub struct SiteArgs {
    /// The six verbs: the directory holding federation.toml, mtls.cert.pem and
    /// ca-roots.pem (default: $GOAT_CONTEXT_DIR, else the goat context
    /// directory, found the way goat finds it).
    #[arg(long, value_name = "DIR", global = true)]
    pub context_dir: Option<PathBuf>,
    /// The six verbs: our mTLS certificate (default: mtls.cert.pem in the
    /// context directory).
    #[arg(long, value_name = "FILE", global = true)]
    pub cert: Option<PathBuf>,
    /// The six verbs: the CA roots (default: ca-roots.pem in the context
    /// directory).
    #[arg(long, value_name = "FILE", global = true)]
    pub ca_roots: Option<PathBuf>,
    /// The six verbs: the goat context to read, as `goat --context` (default:
    /// $GOAT_CONTEXT, else current_context in the profile's config.toml, else
    /// default).
    #[arg(long, value_name = "NAME", global = true)]
    pub context: Option<String>,
    /// The six verbs: the goat profile directory, as `goat --profile-dir`
    /// (default: $GOAT_PROFILE_DIR, else ~/.goat).
    #[arg(long, value_name = "DIR", global = true)]
    pub profile_dir: Option<PathBuf>,
}

impl SiteArgs {
    pub fn is_empty(&self) -> bool {
        self.context_dir.is_none()
            && self.cert.is_none()
            && self.ca_roots.is_none()
            && self.context.is_none()
            && self.profile_dir.is_none()
    }
}

/// The file names inside a goat context directory (crates/goat-cli/src/profile.rs).
const CERT_FILE: &str = "mtls.cert.pem";
const CA_ROOTS_FILE: &str = "ca-roots.pem";

/// The site the verbs read, from the flags, else the goat context directory.
pub fn resolve_site(a: &SiteArgs) -> Result<Site> {
    let explicit = a.context_dir.clone().filter(|p| !p.as_os_str().is_empty());
    let context_dir =
        match explicit.or_else(|| non_empty_env("GOAT_CONTEXT_DIR").map(PathBuf::from)) {
            Some(d) => d,
            None => goat_context_dir(a)?,
        };
    Ok(Site {
        cert_path: a
            .cert
            .clone()
            .unwrap_or_else(|| context_dir.join(CERT_FILE)),
        ca_roots_path: a
            .ca_roots
            .clone()
            .unwrap_or_else(|| context_dir.join(CA_ROOTS_FILE)),
        context_dir,
    })
}

fn non_empty_env(name: &str) -> Option<String> {
    crate::federate::runenv::var(name)
        .ok()
        .filter(|v| !v.is_empty())
}

/// The goat context directory, resolved the way `goat` resolves it
/// (crates/goat-cli/src/profile.rs `Profile::resolve` and `resolve_home_dir`;
/// goat reads GOAT_PROFILE_DIR and GOAT_CONTEXT through clap, which ignores an
/// empty value, as `non_empty_env` does).
fn goat_context_dir(a: &SiteArgs) -> Result<PathBuf> {
    let home = || {
        non_empty_env("HOME")
            .or_else(|| non_empty_env("USERPROFILE"))
            .map(|h| Path::new(&h).join(".goat"))
    };
    let profile = match a
        .profile_dir
        .clone()
        .or_else(|| non_empty_env("GOAT_PROFILE_DIR").map(PathBuf::from))
        .or_else(home)
    {
        Some(p) => p,
        None => {
            return Err(goat_errors::coded(
                "GB-100",
                "no context directory for the federation verbs: pass --context-dir <dir> (the \
                 directory holding federation.toml, mtls.cert.pem and ca-roots.pem), or set \
                 GOAT_CONTEXT_DIR, or GOAT_PROFILE_DIR for a goat profile",
            )
            .into())
        }
    };
    let name = a
        .context
        .clone()
        .or_else(|| non_empty_env("GOAT_CONTEXT"))
        .or_else(|| read_current_context(&profile.join("config.toml")))
        .unwrap_or_else(|| "default".to_string());
    Ok(profile.join("contexts").join(name))
}

/// `current_context = "<name>"` from a goat `config.toml`, read with goat's
/// own rule (crates/goat-cli/src/profile.rs `read_current_context` and
/// `extract_toml_field`), not a TOML parser, so both tools pick the same
/// context from the same file: the first line, trimmed, that starts with the
/// key followed by `=`, its value trimmed and stripped of quotes; empty means
/// none.
fn read_current_context(path: &Path) -> Option<String> {
    let body = std::fs::read_to_string(path).ok()?;
    goat_toml_field(&body, "current_context").filter(|s| !s.is_empty())
}

/// goat's `extract_toml_field`, line for line.
fn goat_toml_field(toml: &str, key: &str) -> Option<String> {
    for line in toml.lines() {
        let line = line.trim();
        if let Some(rest) = line.strip_prefix(key) {
            let rest = rest.trim_start();
            if let Some(rest) = rest.strip_prefix('=') {
                return Some(rest.trim().trim_matches('"').to_string());
            }
        }
    }
    None
}

/// Run one verb, its report on `out`. Returns the verb's exit code.
///
/// `init` measures the core router with this run's `DOCKER_HOST` and
/// `FED_ROUTER_CONTAINER` ([`router_env`]), passed to the library as values,
/// so an in-process `init` never writes them into the process environment.
pub fn run_to(cmd: FederateCmd, site: &SiteArgs, out: &mut dyn Write) -> Result<i32> {
    match cmd {
        FederateCmd::Init(a) => {
            let router = router_env();
            let measure = |interface: Option<&str>| verbs::measure_here_with(&router, interface);
            verbs::run_init_measured(&resolve_site(site)?, &a, out, &measure)
        }
        cmd => {
            // The verb composes only the partner's package confirmed at phase 5 of
            // the peering whose working folder it reads, as phase 6 does.
            if let FederateCmd::Compose(c) = &cmd {
                super::confirm::compose_verb_guard(&[c.first.as_path(), c.second.as_path()])?;
            }
            let resolve = || resolve_site(site);
            verbs::run(cmd, &resolve, out)
        }
    }
}

/// The core router's `DOCKER_HOST` and `FED_ROUTER_CONTAINER` as this run sees
/// them: the value the run recorded (runenv), else the process environment's,
/// as `goat federate init` reads them.
pub fn router_env() -> goat_federation::derive::RouterEnv {
    goat_federation::derive::RouterEnv {
        docker_host: super::runenv::var_os("DOCKER_HOST").map(|v| v.to_string_lossy().into_owned()),
        container: super::runenv::var("FED_ROUTER_CONTAINER").ok(),
    }
}

/// [`run_to`], with init measuring over SSH when `measure` says
/// `--over-ssh` (federate/measure.rs). `repo` is the checkout whose
/// ops/ansible inventory names the hosts; only `--over-ssh` reads it.
pub fn run_measured_to(
    cmd: FederateCmd,
    site: &SiteArgs,
    measure: &MeasureArgs,
    repo: Option<&Path>,
    out: &mut dyn Write,
) -> Result<i32> {
    match (measure.peering()?, cmd) {
        (None, cmd) => run_to(cmd, site, out),
        (Some(_), FederateCmd::Init(a)) => {
            let repo = repo.ok_or_else(|| {
                goat_errors::coded(
                    "GB-325",
                    "init --over-ssh reads the plays' inventory: pass -C <repository>",
                )
            })?;
            super::measure::run_init(repo, &resolve_site(site)?, &a, measure, out)
        }
        (Some(_), _) => Err(goat_errors::coded(
            "GB-239",
            "--over-ssh and its host flags apply to `goatbuilder federate init` only",
        )
        .into()),
    }
}

/// Run one verb, its report on stdout.
pub fn run(
    cmd: FederateCmd,
    site: &SiteArgs,
    measure: &MeasureArgs,
    repo: Option<&Path>,
) -> Result<i32> {
    let mut out = std::io::stdout().lock();
    run_measured_to(cmd, site, measure, repo, &mut out)
}

/// `goatbuilder federate <verb>` from the command line: run it, and turn a
/// fault into goatbuilder's refusal line. The exit code is the verb's own
/// (0, or 20 to 24 as `goat federate` exits); a fault exits 1, as it does in
/// goat, and a coded refusal (GB-100) exits with its catalog code.
pub fn exit_of(
    cmd: FederateCmd,
    site: &SiteArgs,
    measure: &MeasureArgs,
    repo: Option<&Path>,
) -> i32 {
    match run(cmd, site, measure, repo) {
        Ok(code) => code,
        Err(e) => fault_exit(&e),
    }
}

/// The code of a fault the shared library raised without one: a federation
/// verb faulted, the message naming what (in practice, its report could not
/// be written). It exits 1, as the fault did before and as it does in goat.
/// The library's own refusals carry their codes (X-FED-nnn).
pub const LIBRARY_FAULT: &str = "GB-338";

/// Print a verb's fault as goatbuilder's refusal line and return its exit
/// code: a coded refusal (GB-100) exits with its catalog code. One of the
/// library's own refusals (X-FED-nnn) has no catalog exit, the library not
/// being a binary, and exits 1, as in goat. A fault the library raised with
/// no code prints [`LIBRARY_FAULT`] the same way and exits 1, its catalog
/// exit, as it does in goat, so the two binaries still exit alike.
pub fn fault_exit(e: &anyhow::Error) -> i32 {
    eprintln!("goatbuilder: {e:#}");
    if e.downcast_ref::<clap::Error>().is_some() {
        return 2;
    }
    match e.downcast_ref::<goat_errors::Coded>() {
        Some(c) => {
            eprintln!("  ({} — goatbuilder explain {})", c.code, c.code);
            match goat_errors::explain(&c.code) {
                Some(x) => x.exit.unwrap_or(1),
                None => 2,
            }
        }
        None => {
            eprintln!("  ({LIBRARY_FAULT} — goatbuilder explain {LIBRARY_FAULT})");
            1
        }
    }
}

/// One verb's command line after `goatbuilder federate`, as the driver plans it.
#[derive(Parser, Debug)]
#[command(name = "goatbuilder federate", no_binary_name = true)]
struct VerbLine {
    #[command(flatten)]
    site: SiteArgs,
    #[command(flatten)]
    measure: MeasureArgs,
    /// The repository root, as `goatbuilder -C` names it.
    #[arg(short = 'C', long, value_name = "DIR", global = true)]
    repo: Option<PathBuf>,
    #[command(subcommand)]
    cmd: FederateCmd,
}

/// Run `goatbuilder federate <argv...>` in process, with the verb's report on
/// `out`: the driver's phases 3, 4, 6, 7 and 9 when FED_VERBS=goatbuilder,
/// which pass stderr (stdout carries the run's own report). The words parsed
/// are the words the plan prints, so the plan cannot say one thing and run
/// another.
pub fn run_argv_to(argv: &[String], out: &mut dyn Write) -> Result<i32> {
    // GB-242, goatbuilder's code for a command line it cannot parse, raised as a
    // coded error: `fault_exit` exits with its catalog exit, 2, as goat does.
    let line = VerbLine::try_parse_from(argv).map_err(|e| {
        goat_errors::coded(
            "GB-242",
            format!("goatbuilder federate {}: {e}", argv.join(" ")),
        )
    })?;
    run_measured_to(
        line.cmd,
        &line.site,
        &line.measure,
        line.repo.as_deref(),
        out,
    )
}

/// Whether `goatbuilder federate <words>` parses as a verb line: what a plan
/// prints is what it runs. The tests hold every plan's verb phases to it.
#[cfg(test)]
pub(crate) fn parses(words: &[String]) -> bool {
    VerbLine::try_parse_from(words).is_ok()
}

#[cfg(test)]
mod tests {
    use super::*;
    use anyhow::anyhow;

    /// Gate row C5: every fault the shared library raises with no code, a file
    /// error included (its message names the file), takes GB-338 at
    /// goatbuilder's boundary, and the code's catalog exit is the exit, 1.
    #[test]
    fn an_uncoded_library_fault_takes_gb_338_and_exits_1() {
        let e = goat_errors::explain(LIBRARY_FAULT).expect("GB-338 is in the catalog");
        assert_eq!(e.exit, Some(1));
        for fault in [
            anyhow::anyhow!("/nonexistent/package.json: No such file or directory (os error 2)"),
            anyhow::Error::from(std::io::Error::new(
                std::io::ErrorKind::BrokenPipe,
                "Broken pipe (os error 32)",
            )),
            anyhow::anyhow!("--now `x` is not a YYYY-MM-DD date"),
        ] {
            assert_eq!(fault_exit(&fault), 1, "{fault:#}");
        }
    }

    /// Gate row C5: the shared library's own refusals carry X-FED-nnn, which
    /// has no catalog exit (the library is not a binary). goatbuilder prints
    /// the code and exits 1 for them, as goat does, so the binaries exit alike.
    #[test]
    fn a_library_refusal_with_no_catalog_exit_exits_1() {
        for n in 1..=7 {
            let code = format!("X-FED-{n:03}");
            let e =
                goat_errors::explain(&code).unwrap_or_else(|| panic!("{code} is in the catalog"));
            assert_eq!(e.exit, None, "{code} has no catalog exit");
            let fault = anyhow::Error::from(goat_errors::coded(&code, "the library refused"));
            assert_eq!(fault_exit(&fault), 1, "{code}");
        }
    }

    /// An in-process init reads the core router's DOCKER_HOST and container
    /// from the run (runenv), as values, and the process environment holds
    /// neither, during or after.
    #[test]
    fn init_gets_the_routers_values_from_the_run_not_the_process() {
        super::super::runenv::set("DOCKER_HOST", "ssh://goat@192.0.2.20");
        super::super::runenv::set("FED_ROUTER_CONTAINER", "zagros-zenoh-router");
        let r = router_env();
        super::super::runenv::unset("DOCKER_HOST");
        super::super::runenv::unset("FED_ROUTER_CONTAINER");
        assert_eq!(r.docker_host.as_deref(), Some("ssh://goat@192.0.2.20"));
        assert_eq!(r.container.as_deref(), Some("zagros-zenoh-router"));
        assert_ne!(
            std::env::var("DOCKER_HOST").ok().as_deref(),
            Some("ssh://goat@192.0.2.20"),
            "the process environment was written"
        );
    }

    /// The context name is read from config.toml the way goat reads it, so a
    /// file a TOML parser reads differently (or refuses) names the same
    /// context in both tools.
    #[test]
    fn current_context_is_read_with_goats_line_rule() {
        let d = tempfile::tempdir().unwrap();
        let cfg = d.path().join("config.toml");
        let read = |body: &str| {
            std::fs::write(&cfg, body).unwrap();
            read_current_context(&cfg)
        };
        // Not valid TOML (an unquoted value): goat still reads it.
        assert_eq!(
            read("current_context = zagros\n").as_deref(),
            Some("zagros")
        );
        // Under a table, where TOML would put it in [ui]: goat reads the line.
        assert_eq!(
            read("[ui]\n  current_context   =  \"xab\"  \n").as_deref(),
            Some("xab")
        );
        // A longer key with the same prefix is not the key.
        assert_eq!(
            read("current_context_old = \"a\"\ncurrent_context = \"b\"\n").as_deref(),
            Some("b")
        );
        // The first match wins, as in goat.
        assert_eq!(
            read("current_context = \"one\"\ncurrent_context = \"two\"\n").as_deref(),
            Some("one")
        );
        assert_eq!(read("current_context = \"\"\n"), None);
        assert_eq!(read("# current_context = \"c\"\n"), None);
    }

    /// --profile-dir and --context choose the context directory as goat's
    /// flags do.
    #[test]
    fn profile_dir_and_context_flags_choose_the_context() {
        let d = tempfile::tempdir().unwrap();
        std::fs::write(d.path().join("config.toml"), "current_context = \"xaa\"\n").unwrap();
        let mut a = SiteArgs {
            profile_dir: Some(d.path().to_path_buf()),
            context: Some("xab".into()),
            ..Default::default()
        };
        assert_eq!(goat_context_dir(&a).unwrap(), d.path().join("contexts/xab"));
        if crate::federate::runenv::var_os("GOAT_CONTEXT").is_none() {
            a.context = None;
            assert_eq!(goat_context_dir(&a).unwrap(), d.path().join("contexts/xaa"));
        }
    }

    fn vectors() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/federation/vectors")
    }

    fn line(words: &[&str]) -> VerbLine {
        VerbLine::try_parse_from(words.iter().map(|s| s.to_string())).unwrap()
    }

    fn capture(words: &[&str]) -> (i32, String) {
        let l = line(words);
        let mut out = Vec::new();
        let code = run_to(l.cmd, &l.site, &mut out).unwrap();
        (code, String::from_utf8(out).unwrap())
    }

    fn keys() -> Vec<String> {
        ["xaa", "xab"]
            .iter()
            .map(|p| {
                let k = std::fs::read_to_string(vectors().join(format!("testkeys/{p}.public.b64")))
                    .unwrap();
                format!("{p}={}", k.trim())
            })
            .collect()
    }

    fn now() -> String {
        std::fs::read_to_string(vectors().join("now.txt"))
            .unwrap()
            .trim()
            .to_string()
    }

    /// The two packages of a vector pair (a refusal pair may name its second
    /// package differently, as `refuse-same-sovereign-id` does).
    fn pair(dir: &Path) -> Vec<String> {
        let mut p: Vec<String> = std::fs::read_dir(dir)
            .unwrap()
            .map(|e| e.unwrap().path())
            .filter(|p| {
                let n = p.file_name().unwrap().to_string_lossy();
                n.starts_with("package-")
                    && n.ends_with(".canonical.json")
                    && !n.contains("signing-input")
            })
            .map(|p| p.display().to_string())
            .collect();
        p.sort();
        assert_eq!(p.len(), 2, "{}: {p:?}", dir.display());
        p
    }

    fn compose_words<'a>(
        dir: &'a str,
        keys: &'a [String],
        now: &'a str,
        extra: &[&'a str],
    ) -> Vec<String> {
        let mut w = vec!["compose".to_string()];
        w.extend(pair(&vectors().join(dir)));
        w.extend(["--now".to_string(), now.to_string()]);
        for k in keys {
            w.extend(["--key".to_string(), k.clone()]);
        }
        w.extend(extra.iter().map(|s| s.to_string()));
        w
    }

    /// A verb line the in-process driver cannot parse is GB-242, a coded error,
    /// and exits 2 (usage), as before it was coded.
    #[test]
    fn an_unparsable_verb_line_is_gb_242_and_exits_2() {
        let e = run_argv_to(
            &["lint".to_string(), "--no-such-flag".to_string()],
            &mut std::io::sink(),
        )
        .unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-242"),
            "{e:#}"
        );
        assert_eq!(fault_exit(&e), 2);
    }

    /// `goatbuilder federate compose` run as a verb on a peering's working folder
    /// (one with a run journal) composes the partner's package only when it is the
    /// one confirmed at phase 5 there, as phase 6 of the stage driver does; it is
    /// refused with GB-191 (exit 1) otherwise. A folder with no journal composes.
    #[test]
    fn the_compose_verb_composes_only_the_package_confirmed_at_phase_5() {
        let (keys, now) = (keys(), now());
        let work = tempfile::tempdir().unwrap();
        let src = vectors().join("compose-full");
        let ours = work.path().join("ours.canonical.json");
        let theirs = work.path().join("theirs.canonical.json");
        std::fs::copy(src.join("package-xaa.canonical.json"), &ours).unwrap();
        std::fs::copy(src.join("package-xab.canonical.json"), &theirs).unwrap();
        let words = |extra: &[&str]| {
            let mut w = vec![
                "compose".to_string(),
                ours.display().to_string(),
                theirs.display().to_string(),
            ];
            w.extend(["--now".to_string(), now.clone()]);
            for k in &keys {
                w.extend(["--key".to_string(), k.clone()]);
            }
            w.extend(extra.iter().map(|s| s.to_string()));
            w
        };
        let run_words = |w: &[String]| {
            let l = line(&w.iter().map(String::as_str).collect::<Vec<_>>());
            let mut out = Vec::new();
            run_to(l.cmd, &l.site, &mut out)
        };
        // No journal: composes, as before.
        assert_eq!(run_words(&words(&[])).unwrap(), verbs::EXIT_OK);
        // A journal whose phase 5 confirmed another package: refused.
        let mut st = super::super::state::State::new("xab");
        st.confirm(
            "r1",
            5,
            "partner-package",
            "flag",
            &format!("sha256:{}", "0".repeat(64)),
            Default::default(),
        );
        std::fs::write(
            super::super::state::State::path(work.path()),
            serde_json::to_string(&st).unwrap(),
        )
        .unwrap();
        let e = run_words(&words(&[])).unwrap_err();
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-191"),
            "{e:#}"
        );
        assert!(
            format!("{e:#}").contains("not the one confirmed at phase 5"),
            "{e:#}"
        );
        assert_eq!(fault_exit(&e), 1);
        // The package confirmed there: composes.
        let digest = super::super::confirm::sha256(&std::fs::read(&theirs).unwrap());
        let mut st = super::super::state::State::new("xab");
        st.confirm(
            "r1",
            5,
            "partner-package",
            "flag",
            &digest,
            Default::default(),
        );
        std::fs::write(
            super::super::state::State::path(work.path()),
            serde_json::to_string(&st).unwrap(),
        )
        .unwrap();
        assert_eq!(run_words(&words(&[])).unwrap(), verbs::EXIT_OK);
    }

    /// `compose --package-version v2` composes a v2 pair to its vector's digest;
    /// a v1 pair with v2 selected, and a v2 pair with v1 (the default), are each
    /// refused by name and compose nothing. `init` takes the same flag.
    #[test]
    fn compose_and_init_take_the_selected_package_version() {
        let (keys, now) = (keys(), now());
        let v2 = vectors().join("../vectors-v2/compose-next-one-side");
        let words = |dir: &Path, extra: &[&str]| {
            let mut w = vec!["compose".to_string()];
            w.extend(pair(dir));
            w.extend(["--now".to_string(), now.clone(), "--json".to_string()]);
            for k in &keys {
                w.extend(["--key".to_string(), k.clone()]);
            }
            w.extend(extra.iter().map(|s| s.to_string()));
            w
        };
        let run = |w: &[String]| capture(&w.iter().map(String::as_str).collect::<Vec<_>>());
        let (code, out) = run(&words(&v2, &["--package-version", "v2"]));
        assert_eq!(code, verbs::EXIT_OK, "{out}");
        let v: serde_json::Value = serde_json::from_str(&out).unwrap();
        let want = std::fs::read_to_string(v2.join("agreement.digest.txt")).unwrap();
        assert_eq!(v["digest"].as_str().unwrap(), want.trim());
        for (dir, extra, rule) in [
            (
                vectors().join("compose-full"),
                vec!["--package-version", "v2"],
                "C_SPEC_PIN",
            ),
            (v2.clone(), vec![], "C_SPEC_PIN"),
        ] {
            let (code, out) = run(&words(&dir, &extra));
            assert_ne!(code, verbs::EXIT_OK, "{out}");
            let v: serde_json::Value = serde_json::from_str(&out).unwrap();
            assert_eq!(v["rule"].as_str(), Some(rule), "{out}");
        }
        assert!(parses(&[
            "init".into(),
            "--package-version".into(),
            "v2".into()
        ]));
        assert!(!parses(&[
            "init".into(),
            "--package-version".into(),
            "v3".into()
        ]));
    }
    /// Every composing vector composes to its normative digest, in process.
    #[test]
    fn compose_reaches_every_vectors_digest() {
        let (keys, now) = (keys(), now());
        let mut seen = 0;
        for e in std::fs::read_dir(vectors()).unwrap() {
            let dir = e.unwrap().file_name().to_string_lossy().into_owned();
            if !dir.starts_with("compose-") {
                continue;
            }
            let want =
                std::fs::read_to_string(vectors().join(&dir).join("agreement.digest.txt")).unwrap();
            let w = compose_words(&dir, &keys, &now, &["--json"]);
            let (code, out) = capture(&w.iter().map(String::as_str).collect::<Vec<_>>());
            assert_eq!(code, verbs::EXIT_OK, "{dir}: {out}");
            let v: serde_json::Value = serde_json::from_str(&out).unwrap();
            assert_eq!(v["digest"].as_str().unwrap(), want.trim(), "{dir}");
            seen += 1;
        }
        assert!(seen >= 10, "found only {seen} composing vectors");
    }

    /// Every refusing vector refuses with exit 20, and names the rule.
    #[test]
    fn compose_refuses_every_refusal_vector_with_exit_20() {
        let (keys, now) = (keys(), now());
        let mut seen = 0;
        for e in std::fs::read_dir(vectors()).unwrap() {
            let dir = e.unwrap().file_name().to_string_lossy().into_owned();
            if !dir.starts_with("refuse-") {
                continue;
            }
            let w = compose_words(&dir, &keys, &now, &["--json"]);
            let (code, out) = capture(&w.iter().map(String::as_str).collect::<Vec<_>>());
            assert_eq!(code, verbs::EXIT_FED_REFUSED, "{dir}: {out}");
            let v: serde_json::Value = serde_json::from_str(&out).unwrap();
            assert!(
                v["rule"].as_str().is_some_and(|r| !r.is_empty()),
                "{dir}: {out}"
            );
            seen += 1;
        }
        assert!(seen >= 9, "found only {seen} refusal vectors");
    }

    /// lint passes each composing vector's packages and refuses every malformed
    /// one with exit 21.
    #[test]
    fn lint_passes_good_packages_and_refuses_malformed_ones() {
        let v = vectors();
        let good = v
            .join("compose-full/package-xaa.canonical.json")
            .display()
            .to_string();
        let (code, out) = capture(&["lint", &good]);
        assert_eq!(code, verbs::EXIT_OK, "{out}");
        assert!(
            out.starts_with("package ") && out.contains("[✓] well-formed"),
            "{out}"
        );
        let mut seen = 0;
        for e in std::fs::read_dir(v.join("malformed")).unwrap() {
            let p = e.unwrap().path();
            if p.extension().and_then(|x| x.to_str()) != Some("json") {
                continue;
            }
            let s = p.display().to_string();
            let (code, out) = capture(&["lint", "--json", &s]);
            assert_eq!(code, verbs::EXIT_FED_MALFORMED, "{s}: {out}");
            seen += 1;
        }
        assert!(seen >= 10, "found only {seen} malformed packages");
    }

    /// diff: identical agreements match (0); different ones name fields (22);
    /// a pretty-printed copy of the same agreement differs in bytes only.
    #[test]
    fn diff_names_fields_and_bytes() {
        let v = vectors();
        let full = v
            .join("compose-full/agreement.canonical.json")
            .display()
            .to_string();
        let noflows = v
            .join("compose-no-flows/agreement.canonical.json")
            .display()
            .to_string();
        let pretty = v
            .join("compose-full/agreement.pretty.json")
            .display()
            .to_string();
        assert_eq!(capture(&["diff", &full, &full]).0, verbs::EXIT_OK);
        let (code, out) = capture(&["diff", "--json", &full, &noflows]);
        assert_eq!(code, verbs::EXIT_FED_MISMATCH, "{out}");
        assert!(out.contains(r#""kind":"fields""#), "{out}");
        let (code, out) = capture(&["diff", "--json", &full, &pretty]);
        assert_eq!(code, verbs::EXIT_FED_MISMATCH, "{out}");
        assert!(out.contains(r#""kind":"bytes""#), "{out}");
    }

    /// The site comes from --context-dir, and --cert/--ca-roots override the
    /// two files in it.
    #[test]
    fn the_site_comes_from_the_flags() {
        let s = resolve_site(&SiteArgs {
            context_dir: Some("/ctx".into()),
            cert: None,
            ca_roots: Some("/ca.pem".into()),
            ..Default::default()
        })
        .unwrap();
        assert_eq!(s.context_dir, PathBuf::from("/ctx"));
        assert_eq!(s.cert_path, PathBuf::from("/ctx/mtls.cert.pem"));
        assert_eq!(s.ca_roots_path, PathBuf::from("/ca.pem"));
        assert_eq!(s.declaration_path(), PathBuf::from("/ctx/federation.toml"));
    }

    /// init with no declaration in the context directory says where it looked,
    /// prints the template and exits 23, as goat does.
    #[test]
    fn init_without_a_declaration_names_the_file_and_exits_23() {
        let d = tempfile::tempdir().unwrap();
        let ctx = d.path().display().to_string();
        let (code, out) = capture(&["init", "--context-dir", &ctx]);
        assert_eq!(code, verbs::EXIT_FED_UNDERIVED, "{out}");
        assert!(
            out.contains(&format!("no federation.toml at {ctx}/federation.toml")),
            "{out}"
        );
        assert!(
            out.contains("sovereign_id = \"xaa\""),
            "the template follows: {out}"
        );
    }

    /// verify with --as reads no site at all, so it runs where none resolves.
    /// It judges the term on today's date, so it reads the far-term test
    /// fixture (expires 2099-12-31) and must attest exactly.
    #[test]
    fn verify_with_as_reads_no_site() {
        let far = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../ops/federation/fixtures/far-term/agreement.canonical.json")
            .display()
            .to_string();
        let l = line(&["verify", &far, "--as", "xta", "--json"]);
        let mut out = Vec::new();
        let unreachable = || -> Result<Site> { Err(anyhow!("no site here")) };
        let code = verbs::run(l.cmd, &unreachable, &mut out).unwrap();
        let text = String::from_utf8(out).unwrap();
        assert!(!text.contains("no site here"), "{text}");
        assert_eq!(code, verbs::EXIT_OK, "{text}");
    }

    /// A word the plan prints that the verbs do not take is an error, not a
    /// silent skip.
    #[test]
    fn run_argv_refuses_an_unknown_flag() {
        let e = run_argv_to(
            &["lint".into(), "x".into(), "--no-such-flag".into()],
            &mut std::io::sink(),
        )
        .unwrap_err();
        assert!(format!("{e:#}").contains("--no-such-flag"), "{e:#}");
        assert_eq!(
            fault_exit(&e),
            2,
            "a command line clap refuses exits 2, as in goat"
        );
    }

    /// `--over-ssh` belongs to init; on another verb it is refused, and a
    /// host flag without it is refused rather than measuring this machine.
    #[test]
    fn over_ssh_is_init_only_and_its_host_flags_need_it() {
        let e = run_argv_to(
            &["lint".into(), "x".into(), "--over-ssh".into(), "xab".into()],
            &mut std::io::sink(),
        )
        .unwrap_err();
        assert!(e.to_string().contains("init` only"), "{e}");
        let e = run_argv_to(
            &["init".into(), "--edge-host".into(), "xaa-edge".into()],
            &mut std::io::sink(),
        )
        .unwrap_err();
        assert!(e.to_string().contains("without --over-ssh"), "{e}");
    }
}
