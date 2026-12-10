//! The forge the release path lands its changes on (ADR 1308).
//!
//! `release`, `fastlane` and `doctor` reach the code-hosting service only
//! through [`Forge`]: who is calling and their role, whether a workflow runs,
//! the pull request that lands a change, the run a tag starts, and a tag's
//! image digest. [`select`] picks the value from `repo.forge` in
//! `ops/goatbuilder/goatbuilder.yaml`; `github` is the only value and the
//! default, and it makes the same `gh` calls, with the same arguments, that
//! these verbs made before the interface existed.

use crate::runner::Cmd;
use std::path::Path;
use std::process::Stdio;

use anyhow::Result;

/// The code `select` refuses an unknown `repo.forge` with (ops/errors/catalog.yaml).
pub const UNKNOWN_FORGE_CODE: &str = "GB-650";

/// The values `repo.forge` may take.
pub const KNOWN: &[&str] = &["github"];

/// The command-line tool a forge value runs, as `doctor` names it in its
/// `tool:<name>` row and `fastlane` names it when it is missing.
pub struct Tool {
    pub name: &'static str,
    /// How a sentence names it: "the GitHub CLI (gh)".
    pub label: &'static str,
    pub why: &'static str,
    pub fix: &'static str,
}

/// One pull request to land: the arguments `pr-land.sh` takes.
pub struct Land<'a> {
    pub worktree: &'a str,
    pub branch: &'a str,
    pub title: &'a str,
    pub body_file: &'a str,
    /// The paths to commit; empty commits everything the worktree changed.
    pub paths: &'a [&'a str],
}

/// What the release path asks of a forge, and nothing more (ADR 1308 decision 1).
pub trait Forge {
    /// The tool this value runs.
    fn tool(&self) -> Tool;
    /// The login the forge's credential belongs to.
    fn caller(&self) -> Result<String>;
    /// `login`'s role on `repo` (owner/name), as the forge names it.
    fn role(&self, repo: &str, login: &str) -> Result<String>;
    /// Whether `repo` runs the workflow `name`.
    fn has_workflow(&self, repo: &str, name: &str) -> bool;
    /// The command that commits, pushes, finds or opens the pull request,
    /// waits on its checks and merges it, run from the checkout at `root`.
    /// It is returned, not run, so a dry run prints it and a real run starts
    /// it through the verb's own runner.
    fn land(&self, root: &Path, req: &Land) -> Cmd;
    /// The conclusion of `workflow`'s run for `tag` on `repo`, once it ends.
    /// No run within the wait is GB-012.
    fn wait_run(&self, repo: &str, workflow: &str, tag: &str) -> Result<String>;
    /// The first version name the registry holds for `owner`'s `image` at
    /// `tag` (empty when there is none); the caller checks it is a digest.
    fn package_digest(&self, owner: &str, image: &str, tag: &str) -> Result<String>;
}

/// The forge this checkout declares: `repo.forge`, or `github` when the file
/// or the key is absent. Any other value is refused before anything changes.
pub fn select(repo: &Path) -> Result<Box<dyn Forge>> {
    let path = repo.join("ops/goatbuilder/goatbuilder.yaml");
    let declared = match crate::config::load_value(&path) {
        Ok(v) => v.get("repo").and_then(|r| r.get("forge")).cloned(),
        Err(_) => None,
    };
    by_name(declared.as_ref(), &path)
}

fn by_name(declared: Option<&serde_json::Value>, path: &Path) -> Result<Box<dyn Forge>> {
    match declared {
        None => Ok(Box::new(GitHub)),
        Some(serde_json::Value::String(s)) if s == "github" => Ok(Box::new(GitHub)),
        Some(v) => {
            let shown = v
                .as_str()
                .map(String::from)
                .unwrap_or_else(|| v.to_string());
            Err(goat_errors::coded(UNKNOWN_FORGE_CODE, format!("{}: repo.forge is '{shown}', which this goatbuilder has no value for; the values it knows: {}. Nothing was changed.", path.display(), KNOWN.join(", "))).into())
        }
    }
}

/// `github`: the `gh` command, and `ops/scripts/pr-land.sh` for landing.
pub struct GitHub;

impl Forge for GitHub {
    fn tool(&self) -> Tool {
        Tool {
            name: "gh",
            label: "the GitHub CLI (gh)",
            why: "release tags, pull requests and checks",
            fix: "install the GitHub CLI and run `gh auth login`",
        }
    }

    fn caller(&self) -> Result<String> {
        sh("gh", &["api", "user", "-q", ".login"])
    }

    fn role(&self, repo: &str, login: &str) -> Result<String> {
        sh(
            "gh",
            &[
                "api",
                &format!("repos/{repo}/collaborators/{login}/permission"),
                "-q",
                ".role_name",
            ],
        )
    }

    fn has_workflow(&self, repo: &str, name: &str) -> bool {
        sh(
            "gh",
            &[
                "api",
                &format!("repos/{repo}/actions/workflows/{name}"),
                "-q",
                ".state",
            ],
        )
        .is_ok()
    }

    fn land(&self, root: &Path, req: &Land) -> Cmd {
        let mut c = Cmd::new(root.join("ops/scripts/pr-land.sh"));
        c.args([
            "--worktree",
            req.worktree,
            "--branch",
            req.branch,
            "--title",
            req.title,
            "--body-file",
            req.body_file,
        ]);
        if !req.paths.is_empty() {
            c.arg("--paths");
            c.args(req.paths);
        }
        c
    }

    fn wait_run(&self, repo: &str, workflow: &str, tag: &str) -> Result<String> {
        let mut rid = String::new();
        for _ in 0..20 {
            rid = sh(
                "gh",
                &[
                    "run",
                    "list",
                    "-R",
                    repo,
                    "--workflow",
                    workflow,
                    "-L",
                    "5",
                    "--json",
                    "databaseId,headBranch",
                    "-q",
                    &format!(".[] | select(.headBranch==\"{tag}\") | .databaseId"),
                ],
            )
            .unwrap_or_default()
            .lines()
            .next()
            .unwrap_or("")
            .to_string();
            if !rid.is_empty() {
                break;
            }
            std::thread::sleep(std::time::Duration::from_secs(10));
        }
        if rid.is_empty() {
            return Err(goat_errors::coded(
                "GB-012",
                format!("no {workflow} run appeared for {tag}"),
            )
            .into());
        }
        let mut watch = Cmd::new("gh");
        watch
            .args(["run", "watch", &rid, "-R", repo, "--exit-status"])
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        let _ = watch.status();
        Ok(sh(
            "gh",
            &[
                "run",
                "view",
                &rid,
                "-R",
                repo,
                "--json",
                "conclusion",
                "-q",
                ".conclusion",
            ],
        )
        .unwrap_or_default())
    }

    fn package_digest(&self, owner: &str, image: &str, tag: &str) -> Result<String> {
        // Every page: a busy image has hundreds of versions, and the tag asked
        // for is often not among the newest.
        let api = format!("/orgs/{owner}/packages/container/{image}/versions?per_page=100");
        let out = Cmd::new("gh")
            .args([
                "api",
                "--paginate",
                &api,
                "--jq",
                &format!(".[]|select(.metadata.container.tags|index(\"{tag}\"))|.name"),
            ])
            .output()
            .map_err(|e| goat_errors::coded("GB-320", format!("could not start gh: {e}")))?;
        if !out.status.success() {
            return Err(anyhow::Error::from(goat_errors::coded(
                "GB-258",
                String::from_utf8_lossy(&out.stderr).trim().to_string(),
            )));
        }
        Ok(String::from_utf8_lossy(&out.stdout)
            .trim()
            .lines()
            .next()
            .unwrap_or("")
            .to_string())
    }
}

/// Whether `tool` starts at all: the test `fastlane` makes before it reads a digest.
pub fn starts(tool: &str) -> bool {
    Cmd::new(tool)
        .arg("--version")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .is_ok()
}

fn sh(cmd: &str, args: &[&str]) -> Result<String> {
    let mut c = Cmd::new(cmd);
    c.args(args);
    let out = c.output().map_err(|e| {
        goat_errors::coded(
            "GB-320",
            format!("could not start {cmd} {}: {e}", args.join(" ")),
        )
    })?;
    if !out.status.success() {
        return Err(anyhow::Error::from(goat_errors::coded(
            "GB-258",
            String::from_utf8_lossy(&out.stderr).trim().to_string(),
        )));
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

/// A forge that answers from a script and records every call: what the verbs'
/// tests drive the release path's forge steps through, with no `gh` on PATH.
#[cfg(test)]
pub struct Recording {
    pub calls: std::cell::RefCell<Vec<String>>,
    pub login: String,
    pub roles: std::collections::BTreeMap<String, String>,
    pub workflows: Vec<String>,
    pub conclusions: std::collections::BTreeMap<String, String>,
    pub digests: std::collections::BTreeMap<String, String>,
}

#[cfg(test)]
impl Recording {
    pub fn new(login: &str) -> Recording {
        Recording {
            calls: Default::default(),
            login: login.into(),
            roles: Default::default(),
            workflows: vec![],
            conclusions: Default::default(),
            digests: Default::default(),
        }
    }
    fn log(&self, s: String) {
        self.calls.borrow_mut().push(s);
    }
}

#[cfg(test)]
impl Forge for Recording {
    fn tool(&self) -> Tool {
        Tool {
            name: "true",
            label: "the recording forge",
            why: "tests",
            fix: "none",
        }
    }
    fn caller(&self) -> Result<String> {
        self.log("caller".into());
        Ok(self.login.clone())
    }
    fn role(&self, repo: &str, login: &str) -> Result<String> {
        self.log(format!("role {repo} {login}"));
        self.roles
            .get(&format!("{repo} {login}"))
            .cloned()
            .ok_or_else(|| anyhow::anyhow!("no role"))
    }
    fn has_workflow(&self, repo: &str, name: &str) -> bool {
        self.log(format!("has_workflow {repo} {name}"));
        self.workflows.iter().any(|w| w == name)
    }
    fn land(&self, root: &Path, req: &Land) -> Cmd {
        self.log(format!("land {} {}", req.worktree, req.branch));
        GitHub.land(root, req)
    }
    fn wait_run(&self, repo: &str, workflow: &str, tag: &str) -> Result<String> {
        self.log(format!("wait_run {repo} {workflow} {tag}"));
        self.conclusions.get(workflow).cloned().ok_or_else(|| {
            goat_errors::coded("GB-012", format!("no {workflow} run appeared for {tag}")).into()
        })
    }
    fn package_digest(&self, owner: &str, image: &str, tag: &str) -> Result<String> {
        self.log(format!("package_digest {owner} {image} {tag}"));
        Ok(self
            .digests
            .get(&format!("{owner}/{image}:{tag}"))
            .cloned()
            .unwrap_or_default())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn code_of(e: &anyhow::Error) -> Option<String> {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.clone())
    }

    #[test]
    fn no_file_and_no_key_select_github() {
        let d = crate::testdir::path("goatbuilder-forge-none-");
        std::fs::create_dir_all(&d).unwrap();
        assert_eq!(select(&d).unwrap().tool().name, "gh");
        assert_eq!(
            by_name(None, Path::new("g.yaml")).unwrap().tool().name,
            "gh"
        );
        assert_eq!(
            by_name(Some(&serde_json::json!("github")), Path::new("g.yaml"))
                .unwrap()
                .tool()
                .name,
            "gh"
        );
    }

    #[test]
    fn an_unknown_forge_is_refused_naming_the_values_known() {
        for v in [
            serde_json::json!("gitlab"),
            serde_json::json!("GitHub"),
            serde_json::json!(7),
        ] {
            let e = by_name(Some(&v), Path::new("ops/goatbuilder/goatbuilder.yaml"))
                .err()
                .expect("refused");
            let s = format!("{e:#}");
            assert_eq!(code_of(&e).as_deref(), Some(UNKNOWN_FORGE_CODE), "{s}");
            assert!(
                s.contains("the values it knows: github") && s.contains("Nothing was changed"),
                "{s}"
            );
        }
    }

    /// A checkout whose goatbuilder.yaml names an unknown forge, and nothing else.
    fn checkout_with_forge(forge: &str) -> crate::testdir::Held<std::path::PathBuf> {
        let d = crate::testdir::path("goatbuilder-forge-unknown-");
        std::fs::create_dir_all(d.join("ops/goatbuilder")).unwrap();
        std::fs::write(d.join("ops/goatbuilder/goatbuilder.yaml"), format!("schema: goatbuilder/v1\nrepo:\n  source: example-org/zagros\n  image_namespace: ghcr.io/example-org\n  forge: {forge}\n")).unwrap();
        d
    }

    #[test]
    fn select_reads_repo_forge_from_the_checkout() {
        let e = select(&checkout_with_forge("gitlab"))
            .err()
            .expect("refused");
        assert_eq!(code_of(&e).as_deref(), Some(UNKNOWN_FORGE_CODE), "{e:#}");
        assert!(format!("{e:#}").contains("repo.forge is 'gitlab'"), "{e:#}");
        assert_eq!(
            select(&checkout_with_forge("github")).unwrap().tool().name,
            "gh"
        );
    }

    /// release and fastlane refuse an unknown forge before they read anything
    /// else: the checkout holds no pins, no ladder and no git repository, and
    /// the refusal is GB-650, not a missing file.
    #[test]
    fn release_and_fastlane_refuse_an_unknown_forge_before_anything_else() {
        let d = checkout_with_forge("gitlab");
        let o = crate::fastlane::Options {
            component: "portal",
            reference: "sha-abc",
            reason: "r",
            ack: "a",
            dry_run: true,
            deploy: false,
        };
        let r = crate::fastlane::fastlane(&d, &o).unwrap();
        assert_eq!(r.exit, crate::EXIT_REFUSED);
        assert_eq!(
            r.checks.len(),
            1,
            "nothing ran before the refusal: {:?}",
            r.checks.iter().map(|c| &c.detail).collect::<Vec<_>>()
        );
        assert!(
            r.checks[0].detail.contains("repo.forge is 'gitlab'"),
            "{}",
            r.checks[0].detail
        );
        let o = crate::release::Options {
            component: "portal",
            version: Some("1.0.0"),
            rc: None,
            ack: "a",
            from: crate::release::From::Tag,
            tag: None,
            dry_run: true,
        };
        let r = crate::release::release(&d, &o).unwrap();
        assert_eq!(r.exit, crate::EXIT_REFUSED);
        let last = r.checks.last().unwrap();
        assert!(
            last.detail.contains("repo.forge is 'gitlab'") && last.detail.ends_with("(GB-650)"),
            "{}",
            last.detail
        );
        assert!(
            !r.checks.iter().any(|c| c.name == "step"),
            "no step began before the refusal"
        );
    }

    #[test]
    fn the_repository_declares_a_forge_select_accepts() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        assert_eq!(select(&repo).unwrap().tool().name, "gh");
    }

    /// `github` lands through pr-land.sh with exactly the arguments release and
    /// fastlane passed it before the interface.
    #[test]
    fn github_lands_through_pr_land_with_the_same_arguments() {
        let root = Path::new("/r");
        let c = GitHub.land(
            root,
            &Land {
                worktree: "/w",
                branch: "b",
                title: "t",
                body_file: "/tmp/body",
                paths: &[],
            },
        );
        assert_eq!(
            c.argv(),
            [
                "/r/ops/scripts/pr-land.sh",
                "--worktree",
                "/w",
                "--branch",
                "b",
                "--title",
                "t",
                "--body-file",
                "/tmp/body"
            ]
        );
        let c = GitHub.land(
            root,
            &Land {
                worktree: "/w",
                branch: "b",
                title: "t",
                body_file: "/tmp/body",
                paths: &["ops/pins/fleet-pins.yaml", "ops/release/records"],
            },
        );
        assert_eq!(
            c.argv()[9..],
            ["--paths", "ops/pins/fleet-pins.yaml", "ops/release/records"]
        );
    }

    #[test]
    fn a_recording_forge_records_each_operation_in_order() {
        let mut f = Recording::new("alice");
        f.roles.insert("o/r alice".into(), "admin".into());
        f.workflows.push("rc-validate.yml".into());
        f.conclusions
            .insert("rc-validate.yml".into(), "success".into());
        let me = f.caller().unwrap();
        assert_eq!(f.role("o/r", &me).unwrap(), "admin");
        assert!(f.has_workflow("o/r", "rc-validate.yml"));
        assert_eq!(
            f.wait_run("o/r", "rc-validate.yml", "c/v1.0.0-rc.1")
                .unwrap(),
            "success"
        );
        let e = f
            .wait_run("o/r", "c-image.yml", "c/v1.0.0-rc.1")
            .unwrap_err();
        assert_eq!(code_of(&e).as_deref(), Some("GB-012"));
        assert_eq!(
            format!("{e:#}"),
            "no c-image.yml run appeared for c/v1.0.0-rc.1"
        );
        assert_eq!(
            *f.calls.borrow(),
            vec![
                "caller",
                "role o/r alice",
                "has_workflow o/r rc-validate.yml",
                "wait_run o/r rc-validate.yml c/v1.0.0-rc.1",
                "wait_run o/r c-image.yml c/v1.0.0-rc.1"
            ]
        );
    }
}
