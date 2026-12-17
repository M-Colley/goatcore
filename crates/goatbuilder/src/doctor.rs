//! `doctor` — what a run needs, checked before anything is cut, each failure with
//! its recovery command. The checks are the ones the first microscope release
//! candidate lacked: the Python the pins need, a current `main` checkout (C3),
//! the transport each environment will use (the mesh first, a door only when not
//! meshed), and — F-587's class — that every component's deploy playbook
//! resolves, through any alias, to a play with a definite target mode.

use crate::runner::Cmd;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use anyhow::Result;

use crate::config::{self, Component};
use crate::shared::{ok, refused};
use crate::{Check, Report, EXIT_REFUSED};

mod checkout;
mod contexts;
mod secrets;
mod site_inputs;
mod summary;
mod target;
mod target_mode;
mod task_walk;
mod toolchain;

pub use checkout::*;
use contexts::*;
pub use secrets::*;
pub use site_inputs::*;
pub use summary::*;
pub use target::*;
pub use target_mode::*;
pub use task_walk::*;
use toolchain::*;

pub fn run(
    repo: &Path,
    only_env: Option<&str>,
    only_site: Option<&str>,
    frozen: bool,
    credentials: bool,
    browser_tests: bool,
) -> Result<Report> {
    let mut checks = Vec::new();

    // 1. The config itself.
    let cfg_path = repo.join("ops/goatbuilder/goatbuilder.yaml");
    let lite_path = repo.join("goatlite.yaml");
    let cfg = match config::load(&cfg_path) {
        // A goatlite checkout with no config of its own (the open-source export):
        // goatlite.yaml declares the goatnet, and row `lite` below judges that file.
        Err(_) if !cfg_path.is_file() && lite_path.is_file() => {
            checks.push(ok(
                "config",
                format!(
                    "{} is absent: goatlite.yaml declares this checkout's goatnet",
                    rel(repo, &cfg_path)
                ),
            ));
            None
        }
        Ok(c) => {
            checks.push(ok(
                "config",
                format!(
                    "{} validates ({}, preset {})",
                    rel(repo, &cfg_path),
                    c.schema,
                    c.preset.as_deref().unwrap_or("full")
                ),
            ));
            if let Some(r) = &c.repo {
                checks.push(ok(
                    "repo",
                    format!(
                        "source {}, images under {}, declarations signed by {}",
                        r.source,
                        r.image_namespace,
                        r.signing.as_deref().unwrap_or("intent-sign")
                    ),
                ));
            }
            if let Some(l) = &c.lite {
                checks.push(ok(
                    "lite",
                    lite_summary(l, c.secrets.as_ref().map(|s| s.store.as_str())),
                ));
            }
            // The config is generated from the pins, the ladder and the project
            // values: a hand edit is refused with the regenerate line (GB-613).
            checks.extend(crate::genconfig::checks(repo));
            Some(c)
        }
        Err(e) => {
            checks.push(refused(
                "config",
                format!("{e:#}"),
                "fix the config, then re-run `goatbuilder validate`",
            ));
            None
        }
    };

    // 1b. A goatlite (ADR 1213): the learner's goatlite.yaml at the checkout root,
    // when there is one. Its row names every decision the preset made, and its
    // environment (direct, no door) is the one the AWS rows below are judged by.
    let lite_cfg = if lite_path.is_file() {
        match config::load(&lite_path) {
            Ok(c) if c.preset.as_deref() == Some("lite") && c.lite.is_some() => {
                checks.push(ok(
                    "lite",
                    lite_summary(
                        c.lite.as_ref().expect("checked"),
                        c.secrets.as_ref().map(|s| s.store.as_str()),
                    ),
                ));
                Some(c)
            }
            Ok(_) => {
                checks.push(ok("lite", "goatlite.yaml is not a lite config (no preset: lite with a lite: block); ignored".to_string()));
                None
            }
            Err(e) => {
                checks.push(refused(
                    "lite",
                    format!("{e:#}"),
                    "fix goatlite.yaml, then re-run `goatbuilder validate goatlite.yaml`",
                ));
                None
            }
        }
    } else {
        None
    };

    // 1c. The machine-type and family files, read as the standup reads them:
    // a checkout newer than this goatbuilder can change their format (GB-374).
    checks.push(targets_check(repo));

    // 2. Tools on the path. The AWS rows are skipped, as declared, when nothing
    // in the run reaches AWS (goatlite.md §5 row 1): GOAT_AWS_MODE=none, or every
    // declared environment is reached directly and no door is ssm.
    let aws_skip = aws_rows_skipped(
        lite_cfg.as_ref().or(cfg.as_ref()),
        std::env::var("GOAT_AWS_MODE").ok().as_deref(),
    );
    // A goatlite cuts no release (ADR 1213), and neither does the stand-up of
    // one environment that `--env` checks: the rows that only a release reads
    // (gh, a candidate's digest, crane, the live rows' goat contexts) are
    // skipped, as declared, so the doctor grades only what the standup needs
    // (#148). With no --env, before a release, they are required.
    let lite = lite_cfg.is_some();
    let no_release: Option<&str> = if lite {
        Some("a goatlite cuts no release")
    } else if only_env.is_some() {
        Some("--env checks one environment's stand-up, which cuts no release (before a release, run goatbuilder doctor with no --env)")
    } else {
        None
    };
    let mut ansible_version: Option<String> = None;
    // The forge's tool (ADR 1308): `gh` for `github`. An unknown repo.forge is
    // its own row, and the tool row is not graded.
    let forge_tool = match crate::forge::select(repo) {
        Ok(f) => Some(f.tool()),
        Err(e) => {
            match no_release {
                Some(skip) => checks.push(release_row_skipped("forge", skip, "a repo.forge it knows")),
                None => checks.push(refused("forge", format!("{e:#}"), &format!("set repo.forge in ops/goatbuilder/project.yml to one of: {} (or remove it for github), then run python3 ops/goatbuilder/gen-config.py", crate::forge::KNOWN.join(", ")))),
            }
            None
        }
    };
    let forge_name = forge_tool.as_ref().map(|t| t.name).unwrap_or("");
    let forge_row = forge_tool.as_ref().map(|t| (t.name, t.why, t.fix));
    for (tool, why, fix) in [
        Some(("git", "the source of record", "install git")),
        forge_row,
        Some((
            "ansible-playbook",
            "the push converger",
            "install ansible-core 2.20.11 in a Python environment on PATH (docs/tutorials/00-goatlite.md section 1)",
        )),
        Some((
            "aws-vault",
            "every ansible call runs under the AWS profile the checkout declares (deploy.aws_profile); the door needs it too",
            "brew install aws-vault, then aws-vault add <your AWS profile>",
        )),
        Some((
            "go",
            "signs the regenerated intents (ops/enrollment/cmd/intent-sign) on release and fastlane",
            "brew install go",
        )),
        Some((
            "ssh",
            "reaches the hosts (mesh or door) and reads their ledgers",
            "ships with the OS",
        )),
    ]
    .into_iter()
    .flatten()
    {
        if let (true, Some(skip)) = (tool == forge_name, no_release) {
            checks.push(release_row_skipped(&format!("tool:{tool}"), skip, why));
            continue;
        }
        if tool == "aws-vault" {
            if let Some(reason) = aws_skip.as_deref() {
                checks.push(ok("tool:aws-vault", format!("skipped: declared: {reason}")));
                continue;
            }
        }
        if tool == "ansible-playbook" && which(tool) {
            let out = Cmd::new(tool).arg("--version").output();
            ansible_version = out.as_ref().ok().filter(|o| o.status.success()).map(|o| String::from_utf8_lossy(&o.stdout).to_string());
            checks.push(ansible_row(out));
            continue;
        }
        if which(tool) {
            checks.push(ok(&format!("tool:{tool}"), why.to_string()));
        } else {
            checks.push(refused(
                &format!("tool:{tool}"),
                format!("{tool} is not on PATH ({why})"),
                fix,
            ));
        }
    }
    // A candidate's digest: ops/scripts/image-digest uses whichever of crane,
    // skopeo or docker is on PATH (ADR 1204).
    match (no_release, ["crane", "skopeo", "docker"].iter().find(|t| which(t))) {
        (Some(why), _) => checks.push(release_row_skipped("tool:image-digest", why, "a candidate's digest")),
        (None, Some(t)) => checks.push(ok("tool:image-digest", format!("{t} reads a candidate's digest from the registry (release)"))),
        (None, None) => checks.push(refused("tool:image-digest", "none of crane, skopeo or docker is on PATH (release reads a candidate's digest with one)".to_string(), "brew install crane (or skopeo, or Docker)")),
    }
    if which("cosign") {
        checks.push(ok(
            "tool:cosign",
            "verifies signed releases (C2)".to_string(),
        ));
    } else {
        checks.push(ok(
            "tool:cosign",
            "not on PATH: needed only for a cosign-signed publication".to_string(),
        ));
    }
    // A long run from a Mac holds it awake with caffeinate (#2122); without it a
    // run stalls whenever the Mac idles into sleep and the mesh drops.
    if cfg!(target_os = "macos") {
        if which("caffeinate") {
            checks.push(ok(
                "tool:caffeinate",
                "holds the Mac awake for the life of a long verb (#2122)".to_string(),
            ));
        } else {
            checks.push(ok(
                "tool:caffeinate",
                "not on PATH: a long run stalls if the Mac idles into sleep; keep it awake by hand"
                    .to_string(),
            ));
        }
    }
    match python_has(&["yaml", "jsonschema"]) {
        Ok(true) => checks.push(ok(
            "python:deps",
            "PyYAML + jsonschema present (the pins and intents render)".to_string(),
        )),
        Ok(false) => checks.push(refused(
            "python:deps",
            "PyYAML or jsonschema missing".to_string(),
            "pip install pyyaml jsonschema (or pipx/venv)",
        )),
        Err(e) => checks.push(refused(
            "python:deps",
            format!("python3 not runnable: {e}"),
            "install python3",
        )),
    }

    // 2a. What the plays need from the ansible that runs them: the collections
    // ops/ansible/requirements.yml lists, read by the ansible-galaxy beside
    // ansible-playbook; and, where a connection goes through AWS Systems
    // Manager, boto3 and botocore in ansible's own Python and the Session
    // Manager plugin.
    if let Some(playbook) = which_path("ansible-playbook") {
        let required = required_collections(repo);
        if !required.is_empty() {
            let galaxy = playbook.with_file_name("ansible-galaxy");
            let listed = Cmd::new(&galaxy)
                .args(["collection", "list", "--format", "json"])
                .output()
                .map_err(|e| e.to_string())
                .and_then(|o| {
                    galaxy_listing(
                        o.status.success(),
                        &String::from_utf8_lossy(&o.stdout),
                        &String::from_utf8_lossy(&o.stderr),
                    )
                });
            checks.push(collections_row(&required, &galaxy, listed));
        }
    }
    let ssm = aws_ssm_need(repo, cfg.as_ref(), lite_cfg.as_ref(), only_env, only_site);
    if ssm.connection.is_some() || ssm.door.is_some() {
        if let Some(skip) = aws_skip.as_deref() {
            checks.push(ok("python:aws-ssm", format!("skipped: declared: {skip}")));
        } else {
            let py = ansible_version
                .as_deref()
                .and_then(ansible_python)
                .unwrap_or_else(|| "python3".to_string());
            let has = ssm
                .connection
                .is_some()
                .then(|| python_at_has(&py, &["boto3", "botocore"]));
            checks.extend(aws_ssm_rows(
                &ssm,
                &py,
                has,
                which("session-manager-plugin"),
            ));
        }
    }

    // 2b. The environment's own op:// references. `op run` validates EVERY
    // variable whose value starts with op://, not only the env-file, and
    // refuses the whole run on one with fewer than vault/item/field — so a
    // stray export from a shell profile stops a deploy before any host.
    checks.push(op_refs_check(std::env::vars()));

    // 2c. The live acceptance rows run the console's Playwright suite from
    // this laptop (ops/scripts/onboard-intake-smoke.sh); without its
    // toolchain a release reads as failed on the goatnet when it failed here.
    // Only a release runs them, so a missing toolchain is a note unless the run
    // asks for it (--browser-tests).
    checks.push(if lite_cfg.is_some() {
        live_rows_skipped()
    } else {
        live_rows_check(repo, browser_tests)
    });
    if lite_cfg.is_some() {
        checks.push(image_token_row(
            std::env::var("GHCR_READ_TOKEN")
                .ok()
                .filter(|v| !v.is_empty())
                .is_some()
                || crate::secrets::available(repo, &["GHCR_READ_TOKEN".to_string()])
                    .contains("GHCR_READ_TOKEN"),
        ));
    }

    // 2c'. The registry App goatbuilder mints each play's registry read token
    // from (src/registry_token.rs), or the long-lived token it replaces.
    {
        let names: Vec<String> = [
            crate::registry_token::APP_ID,
            crate::registry_token::INSTALLATION_ID,
            crate::registry_token::APP_KEY,
        ]
        .iter()
        .map(|s| s.to_string())
        .collect();
        let get = |k: &str| std::env::var(k).ok();
        // Declared in the store: as references (in this environment or the
        // checkout's .refs files, which with-secrets loads), or as values a
        // value store holds.
        let stored = crate::registry_token::from_env(&get).is_none()
            && (crate::registry_token::declared_as_references(repo, &get)
                || crate::secrets::available(repo, &names).len() == names.len());
        let pat = std::env::var("GHCR_READ_TOKEN").is_ok_and(|v| !v.is_empty())
            || crate::secrets::available(repo, &["GHCR_READ_TOKEN".to_string()])
                .contains("GHCR_READ_TOKEN");
        checks.push(crate::registry_token::doctor_row(&get, stored, pat));
    }

    // 2d. The sessions and tools a release leans on and only discovers
    // mid-run: the 1Password session, the aws-vault credential, crane (rc.sh
    // resolves digests with it and discards its error), and the goat
    // contexts the live rows mint invites from.
    checks.push(op_session_check(repo, credentials));
    checks.extend(aws_vault_check(repo, aws_skip.as_deref(), credentials));
    if let Some(why) = no_release {
        checks.push(release_row_skipped(
            "tool:crane",
            why,
            "a candidate's digest",
        ));
        checks.push(release_row_skipped(
            "tool:goat-contexts",
            why,
            "the goat contexts the live rows mint invites from",
        ));
    } else {
        checks.push(crane_check());
        checks.extend(goat_contexts_check(repo));
    }

    // 3. The checkout: on main/master, and current with origin (C3); or an
    // assembled tree, which its .goat-assembled marker names. Under --offline
    // (main sets GOAT_DEPLOY_OFFLINE) nothing is fetched: the checkout is judged
    // against the cached origin, as the fresh-source check of the next run is.
    let offline = std::env::var("GOAT_DEPLOY_OFFLINE").is_ok_and(|v| v == "1");
    checks.push(checkout_check(repo, frozen, offline));

    // 3b. The declared secrets posture and whether its store can serve (ADR 1204).
    let secrets = crate::secrets::doctor_rows(repo, credentials);
    checks.extend(if lite {
        secrets.into_iter().map(lite_secrets_row).collect()
    } else {
        secrets
    });

    if let Some(cfg) = cfg {
        // 4. Each environment's transport, as the resolver would choose it.
        for env in cfg
            .environments
            .iter()
            .filter(|e| only_env.map(|o| o == e.name).unwrap_or(true))
        {
            let mut detail = match (env.converger.as_str(), env.transport.as_deref()) {
                ("pull-agent", _) => "pull-agent: no transport, and no pull converger to use".to_string(),
                (_, Some("ssm")) => "push over the mesh when this machine is on the environment's profile; otherwise its SSM door (bootstrap/break-glass grade: ~20-minute idle timeout: not for a long play)".to_string(),
                (_, Some("direct")) | (_, None) => "push over the mesh (direct, SSH with the inventory)".to_string(),
                (_, Some(other)) => format!("transport '{other}' is not one this binary knows"),
            };
            if let Some(inv) = env.inventory.as_deref() {
                detail.push_str(&format!("; inventory {inv}"));
            }
            for site in &env.sites {
                let mut s = format!(
                    "; site {} ({}",
                    site.name,
                    site.role.as_deref().unwrap_or("founder")
                );
                if let Some(j) = site.joins.as_deref() {
                    s.push_str(&format!(" joins {j}"));
                }
                if let Some(c) = site.converger.as_deref() {
                    s.push_str(&format!(", converger {c}"));
                }
                let overrides: Vec<String> = site
                    .classes
                    .iter()
                    .filter_map(|(k, c)| c.converger.as_ref().map(|v| format!("{k}: {v}")))
                    .collect();
                if !overrides.is_empty() {
                    s.push_str(&format!(", class overrides [{}]", overrides.join(", ")));
                }
                s.push(')');
                detail.push_str(&s);
            }
            checks.push(ok(&format!("env:{}", env.name), detail));
            checks.extend(pull_agent_check(env));
            // federate's phase 12 deploys the edge with `docker compose` from this
            // machine: an environment that declares a peering needs it here (GB-543).
            let partners: Vec<&str> = cfg
                .peerings
                .iter()
                .filter(|p| p.environment == env.name)
                .map(|p| p.with.as_str())
                .collect();
            if !partners.is_empty() {
                checks.push(compose_row(
                    &env.name,
                    &partners,
                    Cmd::new("docker").args(["compose", "version"]).output(),
                ));
            }
            // Phase 12's probe step installs on the management machine the goat-cli
            // release of the goat on this machine (create-assay-probe-identity.sh).
            for site in env
                .sites
                .iter()
                .filter(|s| assay_probe_declared(repo, &s.name))
            {
                let goat = if which("goat") {
                    Cmd::new("goat")
                        .arg("--version")
                        .output()
                        .ok()
                        .filter(|o| o.status.success())
                        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
                } else {
                    None
                };
                checks.push(assay_goat_row(&site.name, goat));
            }
            if env.converger != "pull-agent" {
                checks.push(reach_check(repo, env));
            }
        }

        // 5. The promotion path, stage by stage.
        let path: Vec<String> = cfg
            .promotion
            .path
            .iter()
            .map(|s| format!("{} ({})", s.name, s.kind))
            .collect();
        checks.push(ok("promotion", path.join(" → ")));

        // 6. Every component's deploy playbook resolves to a definite target mode.
        for (name, comp) in &cfg.components {
            checks.push(playbook_check(repo, name, comp));
        }

        // 7. The secrets each component's deploy templates from this environment,
        //    named before any host is touched (the class the first external
        //    deployer hit: one assert on the host per run).
        // What this machine can supply does not change between components, and
        // reading it means a posture call and a walk of .envrc.local.d: once,
        // for the names some component needs and no others (a run keeps the
        // probe's answer in its record).
        let mut wanted = Vec::new();
        let table = crate::pins::load_table(&crate::pins::Paths::new(repo).table()).ok();
        let scoped: Vec<config::Environment> = cfg
            .environments
            .iter()
            .filter(|e| only_env.map(|o| o == e.name).unwrap_or(true))
            .filter(|e| e.converger != "pull-agent" && !e.groups.is_empty())
            .map(|e| config::Environment {
                groups: secrets_groups(e, only_site),
                ..e.clone()
            })
            .collect();
        for env in &scoped {
            for (name, comp) in &cfg.components {
                if let Some(var) =
                    declared_off(repo, &env.groups, comp.ledger.as_deref().unwrap_or(name))
                {
                    checks.push(declared_off_row(&env.name, &env.groups, name, &var));
                    continue;
                }
                if let Some(goatnets) = declared_absent(
                    repo,
                    table.as_ref(),
                    &env.groups,
                    comp.ledger.as_deref().unwrap_or(name),
                ) {
                    checks.push(declared_absent_row(&env.name, name, &goatnets));
                    continue;
                }
                if let Some(needed) = component_secrets(repo, env, name, comp) {
                    wanted.push((env, name, needed));
                }
            }
        }
        let names: Vec<String> = wanted
            .iter()
            .flat_map(|(_, _, n)| n.values().cloned())
            .collect::<std::collections::BTreeSet<_>>()
            .into_iter()
            .collect();
        let mut have = crate::secrets::available(repo, &names);
        let state = PathBuf::from(crate::settings::state_dir_abs(repo));
        have.extend(names_on_this_machine(repo));
        for (env, name, needed) in &wanted {
            checks.push(secrets_row(repo, &state, env, name, needed, &have));
        }
    }

    Ok(Report::new("doctor", checks, EXIT_REFUSED))
}

#[cfg(test)]
mod tests {
    use super::*;

    pub(super) fn write(root: &Path, rel: &str, text: &str) {
        let p = root.join(rel);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(p, text).unwrap();
    }

    /// A row skipped as declared did not run: the summary counts it apart from
    /// the passes, names it, and does not send the reader to --credentials.
    #[test]
    fn a_declared_skip_is_counted_as_not_run_and_named() {
        let rows = vec![
            ok("tool:git", "the source of record".to_string()),
            release_row_skipped(
                "tool:gh",
                "--env checks one environment's stand-up, which cuts no release",
                "release tags",
            ),
        ];
        assert!(rows[1].skipped(), "{:?}", rows[1]);
        let r = crate::Report::new("doctor", rows, crate::EXIT_REFUSED);
        let p = summary(&r, Path::new("/no/such/repo"), None, None, false);
        assert!(p.contains("1 check passed, and 1 did not run."), "{p}");
        assert!(p.contains("Not checked, as declared: tool:gh"), "{p}");
        assert!(
            !p.contains("--credentials"),
            "a declared skip is not a credentials question: {p}"
        );
    }

    /// The real audit-subscriber play in durable-write mode on a synthetic goatnet.
    #[test]
    fn audit_subscriber_names_its_s3_and_store_root_pairs() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let t = tempfile::tempdir().unwrap();
        let r = t.path();
        let a = r.join("ops/ansible");
        let copy = |rel: &str| {
            let src = repo.join("ops/ansible").join(rel);
            let mut stack = vec![src.clone()];
            while let Some(d) = stack.pop() {
                for e in std::fs::read_dir(&d).unwrap().flatten() {
                    let p = e.path();
                    let dst = a.join(rel).join(p.strip_prefix(&src).unwrap());
                    if p.is_dir() {
                        stack.push(p);
                    } else {
                        std::fs::create_dir_all(dst.parent().unwrap()).unwrap();
                        std::fs::copy(&p, &dst).unwrap();
                    }
                }
            }
        };
        copy("roles/audit-subscriber");
        copy("roles/rollback-ledger");
        std::fs::copy(
            repo.join("ops/ansible/audit-subscriber-deploy.yml"),
            a.join("audit-subscriber-deploy.yml"),
        )
        .unwrap();
        let fixture = "site_id: fixture\naudit_subscriber_s3_endpoint: \"http://127.0.0.1:9000\"\nminio_root_user_envvar: \"FIXTURE_MINIO_ROOT_USER\"\nminio_root_password_envvar: \"FIXTURE_MINIO_ROOT_PASSWORD\"\n";
        write(
            r,
            "ops/ansible/group_vars/fixture_hosts/audit-subscriber.yml",
            fixture,
        );
        let got = secrets_needed(
            r,
            &["fixture_hosts".into()],
            "audit-subscriber",
            "audit-subscriber",
            &a.join("audit-subscriber-deploy.yml"),
        );
        let names: std::collections::BTreeSet<&str> = got.values().map(String::as_str).collect();
        for n in [
            "FIXTURE_AUDIT_SUBSCRIBER_S3_ACCESS_KEY",
            "FIXTURE_AUDIT_SUBSCRIBER_S3_SECRET_KEY",
            "FIXTURE_MINIO_ROOT_USER",
            "FIXTURE_MINIO_ROOT_PASSWORD",
        ] {
            assert!(names.contains(n), "{n} missing from {got:?}");
        }
    }

    #[cfg(unix)]
    pub(super) fn output(code: i32, stdout: &str, stderr: &str) -> std::process::Output {
        use std::os::unix::process::ExitStatusExt;
        std::process::Output {
            status: std::process::ExitStatus::from_raw(code << 8),
            stdout: stdout.into(),
            stderr: stderr.into(),
        }
    }

    /// Not asked for (no --browser-tests), the missing toolchain is a note: the
    /// row passes, keeps its fix, and the page prints it under "Note:".
    #[test]
    fn absent_node_modules_is_a_note_unless_browser_tests_is_asked_for() {
        let t = crate::testdir::path("gb-live-rows-note-");
        std::fs::create_dir_all(t.join("ops/goat-id-console/web/e2e")).unwrap();
        let c = live_rows_check(&t, false);
        assert!(c.ok, "{c:?}");
        assert!(
            c.detail.contains("has no node_modules") && c.detail.contains("--browser-tests"),
            "{}",
            c.detail
        );
        assert!(c
            .fix
            .as_deref()
            .unwrap_or("")
            .contains("npm ci && npx playwright install chromium"));
        let r = crate::Report::new("doctor", vec![c], crate::EXIT_REFUSED);
        let p = summary(&r, &t, None, None, false);
        assert!(p.contains("All 1 checks passed."), "{p}");
        assert!(
            p.contains("Note: ops/goat-id-console/web/e2e has no node_modules"),
            "{p}"
        );
        let r = crate::Report::new(
            "doctor",
            vec![live_rows_check(&t, false)],
            crate::EXIT_REFUSED,
        );
        assert_eq!(r.exit, 0);
        let r = crate::Report::new(
            "doctor",
            vec![live_rows_check(&t, true)],
            crate::EXIT_REFUSED,
        );
        assert_eq!(r.exit, crate::EXIT_REFUSED);
        let _ = std::fs::remove_dir_all(&t);
    }

    pub(super) fn env(name: &str) -> config::Environment {
        config::Environment {
            name: name.to_string(),
            converger: "push-ansible".to_string(),
            transport: None,
            inventory: None,
            groups: vec![],
            sites: vec![],
            peering_edge_reserved_udp: None,
            peering_directory: None,
        }
    }
}

#[cfg(test)]
mod more_tests {
    use super::*;

    fn plays(files: &[(&str, &str)]) -> tempfile::TempDir {
        let t = tempfile::tempdir().unwrap();
        for (n, b) in files {
            std::fs::write(t.path().join(n), b).unwrap();
        }
        t
    }

    #[test]
    fn a_direct_mandatory_target_is_an_extra_var() {
        let t = plays(&[(
            "p.yml",
            "- name: x\n  hosts: \"{{ target | mandatory }}\"\n",
        )]);
        let m = resolve_target_mode(t.path(), &t.path().join("p.yml")).unwrap();
        assert_eq!(m.mode, "-e target=<group>");
    }

    #[test]
    fn two_alias_hops_are_followed_to_the_play_that_declares_hosts() {
        let t = plays(&[
            ("a.yml", "- import_playbook: b.yml\n"),
            ("b.yml", "- import_playbook: c.yml\n"),
            (
                "c.yml",
                "- name: herd\n  hosts: \"{{ herd_target_hosts | mandatory }}\"\n",
            ),
        ]);
        let m = resolve_target_mode(t.path(), &t.path().join("a.yml")).unwrap();
        assert_eq!(m.mode, "-e herd_target_hosts=<group>");
        assert!(m.play.ends_with("c.yml"));
    }

    #[test]
    fn more_than_three_hops_is_refused_rather_than_guessed() {
        let t = plays(&[
            ("a.yml", "- import_playbook: b.yml\n"),
            ("b.yml", "- import_playbook: c.yml\n"),
            ("c.yml", "- import_playbook: d.yml\n"),
            ("d.yml", "- name: d\n  hosts: all\n"),
        ]);
        let e = resolve_target_mode(t.path(), &t.path().join("a.yml"))
            .unwrap_err()
            .to_string();
        assert!(e.contains("three import_playbook hops"), "{e}");
    }

    #[test]
    fn a_play_with_neither_hosts_nor_an_import_is_refused() {
        let t = plays(&[("p.yml", "- name: tasks only\n  tasks: []\n")]);
        let e = resolve_target_mode(t.path(), &t.path().join("p.yml"))
            .unwrap_err()
            .to_string();
        assert!(e.contains("no hosts: line and no import_playbook"), "{e}");
    }

    #[test]
    fn every_repository_play_with_a_templated_target_resolves_to_an_extra_var() {
        // Both avenues read a templated `hosts:` only when it is double-quoted or
        // bare and not the first key of the play. A single-quoted '{{ target }}'
        // would be read as a plain `-l <group>` limit — the F-587 failure shape —
        // so no repository play may be written that way.
        let ansible = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible");
        let mut checked = 0;
        for e in std::fs::read_dir(&ansible).unwrap() {
            let p = e.unwrap().path();
            if p.extension().map(|x| x != "yml").unwrap_or(true) {
                continue;
            }
            let text = std::fs::read_to_string(&p).unwrap_or_default();
            let Some(line) = text
                .lines()
                .map(str::trim_start)
                .find(|l| l.starts_with("hosts:") || l.starts_with("- hosts:"))
            else {
                continue;
            };
            if !line.contains("{{") {
                continue;
            }
            let m = resolve_target_mode(&ansible, &p)
                .unwrap_or_else(|e| panic!("{}: {e}", p.display()));
            assert!(
                m.mode.starts_with("-e "),
                "{}: a templated hosts line resolves to `{}`, not an extra var",
                p.display(),
                m.mode
            );
            checked += 1;
        }
        assert!(
            checked >= 20,
            "expected the repository's templated plays, checked {checked}"
        );
    }

    #[test]
    fn hosts_as_the_first_key_of_a_play_is_refused_by_name_not_misrouted() {
        // `- hosts: x` is valid Ansible. Both avenues read `hosts:` only as a
        // non-first key (deploy-component.sh's grep too), and no repository play
        // is written this way; the contract is that such a play is refused by
        // name rather than deployed with a guessed target mode.
        let t = plays(&[("p.yml", "- hosts: \"{{ target | mandatory }}\"\n")]);
        let e = resolve_target_mode(t.path(), &t.path().join("p.yml"))
            .unwrap_err()
            .to_string();
        assert!(e.contains("p.yml"), "{e}");
    }

    #[test]
    fn a_relative_path_is_rendered_against_the_repository() {
        let repo = Path::new("/r");
        assert_eq!(rel(repo, Path::new("/r/ops/x.yml")), "ops/x.yml");
    }
}

#[cfg(test)]
mod decision_tests {
    use super::*;

    fn map(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }

    fn write(root: &Path, rel: &str, text: &str) {
        let p = root.join(rel);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(p, text).unwrap();
    }

    #[test]
    fn eval_when_decides_each_condition_shape() {
        let v = map(&[
            ("on", "true"),
            ("off", "false"),
            ("two", "ab"),
            ("empty", ""),
            ("word", "maybe"),
            ("paren", "a(b)"),
            ("mode", "on"),
        ]);
        let r = BTreeMap::new();
        let e = |c: &str| eval_when(c, &v, &r);
        // truthy and falsy words
        for c in [
            "on",
            "on | bool",
            "(on)",
            "word",
            "mode == 'on'",
            "mode == \"on\"",
            "mode != 'off'",
        ] {
            assert_eq!(e(c), Some(true), "{c}");
        }
        for c in [
            "off",
            "off | bool",
            "empty",
            "not on",
            "mode != 'on'",
            "mode == 'off'",
        ] {
            assert_eq!(e(c), Some(false), "{c}");
        }
        assert_eq!(
            e("word | bool"),
            None,
            "a word that is no boolean under | bool is not decided"
        );
        assert_eq!(e("not off"), Some(true));
        assert_eq!(e("missing"), None);
        assert_eq!(e("mode > 1"), None, "an order on a string is not decided");
        assert_eq!(e("on or off"), None);
        // and: any false decides; else any unknown leaves it open
        assert_eq!(e("on and on"), Some(true));
        assert_eq!(e("on and off"), Some(false));
        assert_eq!(e("missing and off"), Some(false));
        assert_eq!(e("on and missing"), None);
        // outer parentheses come off only when they are the only ones
        assert_eq!(e("(two | length > 1)"), Some(true));
        assert_eq!(
            e("paren == 'a(b)'"),
            Some(true),
            "a value with parentheses is compared whole"
        );
        // length and its comparisons, at their edges
        assert_eq!(e("two | length"), Some(true));
        assert_eq!(e("empty | length"), Some(false));
        for (c, want) in [
            ("two | length == 2", true),
            ("two | length == 1", false),
            ("two | length != 2", false),
            ("two | length != 1", true),
            ("two | length > 2", false),
            ("two | length > 1", true),
            ("two | length >= 2", true),
            ("two | length >= 3", false),
            ("two | length < 2", false),
            ("two | length < 3", true),
            ("two | length <= 2", true),
            ("two | length <= 1", false),
        ] {
            assert_eq!(e(c), Some(want), "{c}");
        }
        assert_eq!(
            e("two | length > x"),
            None,
            "a length compared with no number is not decided"
        );
    }

    #[test]
    fn var_value_follows_aliases_a_bounded_number_of_hops() {
        let r = map(&[("from_role", "r")]);
        let v = map(&[
            ("a", "{{ b }}"),
            ("b", "'x'"),
            ("d", "{{ undeclared | default('z') }}"),
            ("n", "{{ undeclared }}"),
            ("to_role", "{{ from_role | default('d') }}"),
            ("t", "{{ a ~ b }}"),
            ("h0", "{{ h1 }}"),
            ("h1", "{{ h2 }}"),
            ("h2", "{{ h3 }}"),
            ("h3", "{{ h4 }}"),
            ("h4", "v"),
            ("g0", "{{ g1 }}"),
            ("g1", "{{ g2 }}"),
            ("g2", "{{ g3 }}"),
            ("g3", "{{ g4 }}"),
            ("g4", "{{ g5 }}"),
            ("g5", "v"),
        ]);
        assert_eq!(var_value("a", &v, &r).as_deref(), Some("x"));
        assert_eq!(
            var_value("d", &v, &r).as_deref(),
            Some("z"),
            "an undeclared alias falls to its default"
        );
        assert_eq!(var_value("n", &v, &r), None);
        assert_eq!(
            var_value("to_role", &v, &r).as_deref(),
            Some("r"),
            "an alias declared only by a role is followed"
        );
        assert_eq!(var_value("from_role", &v, &r).as_deref(), Some("r"));
        assert_eq!(var_value("t", &v, &r), None, "an expression is not a value");
        assert_eq!(
            var_value("h0", &v, &r).as_deref(),
            Some("v"),
            "four hops are followed"
        );
        assert_eq!(var_value("g0", &v, &r), None, "a fifth hop is not");
    }

    #[test]
    fn name_in_reads_literal_computed_and_aliased_names() {
        let r = map(&[("from_role", "ROLE_NAME")]);
        let v = map(&[
            ("lit", "LIT_NAME"),
            ("from_role", ""),
            ("site_id", "ab-c"),
            ("comp", "{{ site_id }}_TOKEN"),
            ("comp_r", "{{ site_id | replace('-', '_') | upper }}_TOKEN"),
            ("up", "{{ site_id_upper }}_UP"),
            (
                "founder",
                "{{ (join_founder_site | default(site_id, true)) | upper }}_DB",
            ),
            ("hop", "{{ undeclared | default('DEF') }}"),
            ("hop_real", "{{ lit | default('DEF') }}"),
            ("x0", "{{ x1 }}"),
            ("x1", "{{ x2 }}"),
            ("x2", "{{ x3 }}"),
            ("x3", "NAME3"),
            ("y0", "{{ y1 }}"),
            ("y1", "{{ y2 }}"),
            ("y2", "{{ y3 }}"),
            ("y3", "{{ y4 }}"),
            ("y4", "NAME4"),
        ]);
        let n = |var: &str, vars: &BTreeMap<String, String>| name_in(var, vars, &r, 0);
        assert_eq!(n("lit", &v).as_deref(), Some("LIT_NAME"));
        assert_eq!(
            n("from_role", &v).as_deref(),
            Some("ROLE_NAME"),
            "an empty group value falls to the role's"
        );
        assert_eq!(n("comp", &v).as_deref(), Some("AB-C_TOKEN"));
        assert_eq!(n("comp_r", &v).as_deref(), Some("AB_C_TOKEN"));
        assert_eq!(
            n("up", &v),
            None,
            "no site_id_upper and no default: no name"
        );
        let with_upper = map(&[("up", "{{ site_id_upper }}_UP"), ("site_id_upper", "ZZ")]);
        assert_eq!(n("up", &with_upper).as_deref(), Some("ZZ_UP"));
        let empty_upper = map(&[
            ("up", "{{ site_id_upper | default('YY') }}_UP"),
            ("site_id_upper", ""),
        ]);
        assert_eq!(
            n("up", &empty_upper).as_deref(),
            Some("YY_UP"),
            "an empty site_id_upper falls to the default"
        );
        assert_eq!(
            n("founder", &v).as_deref(),
            Some("AB-C_DB"),
            "no founder: the site's own"
        );
        let mut joiner = v.clone();
        joiner.insert("join_founder_site".into(), "fd".into());
        assert_eq!(n("founder", &joiner).as_deref(), Some("FD_DB"));
        joiner.insert("join_founder_site".into(), String::new());
        assert_eq!(
            n("founder", &joiner).as_deref(),
            Some("AB-C_DB"),
            "an empty founder is no founder"
        );
        assert_eq!(
            n(
                "comp",
                &map(&[("comp", "{{ site_id }}_T"), ("site_id", "{{ h }}")])
            ),
            None,
            "a templated site_id is no name"
        );
        assert_eq!(n("hop", &v).as_deref(), Some("DEF"));
        assert_eq!(n("hop_real", &v).as_deref(), Some("LIT_NAME"));
        assert_eq!(
            n("x0", &v).as_deref(),
            Some("NAME3"),
            "three hops are followed"
        );
        assert_eq!(n("y0", &v), None, "a fourth is not");
    }

    #[test]
    fn scalar_text_and_strings_of_read_what_a_task_holds() {
        assert_eq!(
            scalar_text(&serde_yaml::Value::Bool(true)).as_deref(),
            Some("True")
        );
        assert_eq!(
            scalar_text(&serde_yaml::Value::Bool(false)).as_deref(),
            Some("False")
        );
        assert_eq!(
            scalar_text(&serde_yaml::from_str("3").unwrap()).as_deref(),
            Some("3")
        );
        assert_eq!(
            scalar_text(&serde_yaml::Value::String("s".into())).as_deref(),
            Some("s")
        );
        assert_eq!(scalar_text(&serde_yaml::Value::Null), None);
        let task: serde_yaml::Value = serde_yaml::from_str("{name: skip, copy: {content: a, dest: b}, listen: x, when: y, list: [c, {inner: d}], n: 1}").unwrap();
        let mut out = Vec::new();
        strings_of(&task, None, &mut out);
        let want: Vec<(Option<String>, String)> = [
            ("content", "a"),
            ("dest", "b"),
            ("list", "c"),
            ("inner", "d"),
        ]
        .iter()
        .map(|(k, s)| (Some(k.to_string()), s.to_string()))
        .collect();
        assert_eq!(out, want);
    }

    #[test]
    fn play_roles_follow_imports_three_deep_and_skip_templated_names() {
        let t = tempfile::tempdir().unwrap();
        let d = t.path();
        write(d, "p0.yml", "- import_playbook: p1.yml\n- hosts: all\n  roles:\n    - a\n    - role: b\n    - name: c\n    - \"{{ templ }}\"\n");
        for i in 1..5 {
            write(d, &format!("p{i}.yml"), &format!("- import_playbook: p{i}.yml\n- import_playbook: p{}.yml\n- hosts: all\n  roles: [r{i}]\n", i + 1));
        }
        assert_eq!(
            play_roles(&d.join("p0.yml"), 0),
            ["r3", "r2", "r1", "a", "b", "c"]
        );
    }

    #[test]
    fn the_task_walk_finds_the_lookups_of_the_tasks_that_run() {
        let t = tempfile::tempdir().unwrap();
        let repo = t.path();
        let fact = |name: &str, env: &str| {
            format!("    - set_fact:\n        {name}: \"{{{{ lookup('env', \x27{env}') }}}}\"\n")
        };
        let mut p0 = String::from("- import_playbook: p1.yml\n- hosts: all\n  pre_tasks:\n");
        p0 += &fact("pre0", "PRE0");
        p0 += "  roles:\n    - r_main\n    - role: r_off\n      when: feature_off | bool\n    - \"{{ templ }}\"\n  tasks:\n";
        p0 += &fact("task0", "TASK0");
        p0 += &fact("never0", "NEVER0");
        p0 += "      tags: [never]\n";
        p0 += &fact("nevers", "NEVERS");
        p0 += "      tags: \"never,x\"\n";
        p0 += &fact("off0", "OFF0");
        p0 += "      when: feature_off\n";
        p0 += &fact("false0", "FALSE0");
        p0 += "      when: false\n";
        p0 += &fact("lk0", "LK0");
        // \x27 is the quote before each env name, so .envrc.example's generator
        // does not take the fixture's names for variables goatbuilder reads.
        p0 += "      when: \"lookup('env', \x27GATE')\"\n";
        p0 += "    - block:\n        - set_fact:\n            blk: \"{{ lookup('env', \x27BLK') }}\"\n      rescue:\n        - set_fact:\n            resc: \"{{ lookup('env', \x27RESC') }}\"\n";
        p0 += "    - include_tasks: inc.yml\n    - include_tasks:\n        file: inc2.yml\n    - include_tasks: \"{{ dyn }}.yml\"\n    - include_tasks: loop.yml\n";
        p0 += "    - include_role:\n        name: r_inc\n        tasks_from: extra\n";
        p0 += "    - debug:\n        msg: \"{{ lookup('env', \x27MSG_ONLY') }}\"\n";
        p0 += "    - copy:\n        content: \"{{ lookup('env', \x27COPIED') }}\"\n        dest: /x\n";
        p0 += "    - set_fact:\n        soft: \"{{ lookup('env', \x27SOFT') if x else 'y' }}\"\n";
        p0 += "  post_tasks:\n";
        p0 += &fact("post0", "POST0");
        write(repo, "ops/ansible/p0.yml", &p0);
        for i in 1..5 {
            let mut p = format!(
                "- import_playbook: p{i}.yml\n- import_playbook: p{}.yml\n- hosts: all\n  tasks:\n",
                i + 1
            );
            p += &fact(&format!("depth{i}"), &format!("DEPTH{i}"));
            write(repo, &format!("ops/ansible/p{i}.yml"), &p);
        }
        write(repo, "ops/ansible/inc.yml", &fact("incf", "INCF"));
        write(repo, "ops/ansible/inc2.yml", &fact("inc2f", "INC2F"));
        write(
            repo,
            "ops/ansible/loop.yml",
            "    - include_tasks: loop.yml\n",
        );
        let roles = "ops/ansible/roles";
        write(
            repo,
            &format!("{roles}/r_main/tasks/main.yml"),
            &(fact("main0", "MAIN0")
                + "    - assert:\n        that: [\"lookup('env', \x27ASSERTED') | length > 0\"]\n"),
        );
        write(repo, &format!("{roles}/r_main/meta/main.yml"), "dependencies:\n  - r_dep\n  - role: r_dep2\n    when: feature_off\n  - \"{{ templ }}\"\n  - r_missing\n");
        write(
            repo,
            &format!("{roles}/r_dep/tasks/main.yml"),
            &fact("dep0", "DEP0"),
        );
        write(
            repo,
            &format!("{roles}/r_dep/meta/main.yml"),
            "dependencies: [r_main]\n",
        );
        write(
            repo,
            &format!("{roles}/r_dep2/tasks/main.yml"),
            &fact("dep2", "DEP2"),
        );
        write(
            repo,
            &format!("{roles}/r_off/tasks/main.yml"),
            &fact("roff", "ROFF"),
        );
        write(
            repo,
            &format!("{roles}/r_inc/tasks/main.yml"),
            &fact("incmain", "INCMAIN"),
        );
        write(
            repo,
            &format!("{roles}/r_inc/tasks/extra.yaml"),
            &fact("extra0", "EXTRA0"),
        );
        let vars = map(&[("feature_off", "false")]);
        let got = task_bindings(
            repo,
            &repo.join("ops/ansible/p0.yml"),
            &["r_main".to_string()],
            &vars,
        );
        let keys: Vec<&str> = got.keys().map(String::as_str).collect();
        let mut want = vec![
            "blk",
            "dep0",
            "depth1",
            "depth2",
            "depth3",
            "extra0",
            "inc2f",
            "incf",
            "main0",
            "play:COPIED",
            "post0",
            "pre0",
            "r_main:ASSERTED",
            "resc",
            "task0",
        ];
        want.sort();
        assert_eq!(keys, want);
        assert_eq!(got["task0"], ["TASK0"]);
    }

    #[test]
    fn role_scalars_closure_and_group_files_read_what_ansible_reads() {
        let t = tempfile::tempdir().unwrap();
        let repo = t.path();
        let roles = "ops/ansible/roles";
        write(
            repo,
            &format!("{roles}/one/defaults/main.yaml"),
            "a_var: 'one' # why\nb_var: two\n",
        );
        write(
            repo,
            &format!("{roles}/one/defaults/notes.txt"),
            "c_var: no\n",
        );
        write(
            repo,
            &format!("{roles}/one/vars/main.yml"),
            "a_var: other\nd_var: \"four\"\n",
        );
        write(
            repo,
            &format!("{roles}/two/defaults/main.yml"),
            "a_var: second\ne_var: five\n",
        );
        let got = role_scalars(repo, &["one".into(), "two".into()]);
        assert_eq!(
            got,
            map(&[
                ("a_var", "one"),
                ("b_var", "two"),
                ("d_var", "four"),
                ("e_var", "five")
            ])
        );

        write(
            repo,
            &format!("{roles}/r1/tasks/main.yml"),
            "- include_role:\n    name: r2\n",
        );
        write(
            repo,
            &format!("{roles}/r1/tasks/notes.txt"),
            "- include_role:\n    name: not_a_role\n",
        );
        write(
            repo,
            &format!("{roles}/r1/handlers/sub/x.yaml"),
            "- import_role:\n    name: r3\n",
        );
        write(
            repo,
            &format!("{roles}/r1/meta/main.yml"),
            "dependencies:\n  - r4\n  - role: r5\n  - \"{{ t }}\"\n",
        );
        write(
            repo,
            &format!("{roles}/r2/tasks/main.yml"),
            "- include_role:\n    name: r1\n",
        );
        let mut got = role_closure(repo, &["r1".into()]);
        got.sort();
        assert_eq!(got, ["r1", "r2", "r3", "r4", "r5"]);

        write(repo, "ops/ansible/group_vars/g_dir/b.yaml", "");
        write(repo, "ops/ansible/group_vars/g_dir/a.yml", "");
        write(repo, "ops/ansible/group_vars/g_dir/c.txt", "");
        write(repo, "ops/ansible/group_vars/g_dir.yml", "");
        let gv = repo.join("ops/ansible/group_vars");
        assert_eq!(
            group_vars_files(repo, "g_dir"),
            [gv.join("g_dir/a.yml"), gv.join("g_dir/b.yaml")]
        );
        write(repo, "ops/ansible/group_vars/g_file.yaml", "");
        assert_eq!(group_vars_files(repo, "g_file"), [gv.join("g_file.yaml")]);
        write(repo, "ops/ansible/group_vars/g_both.yml", "");
        write(repo, "ops/ansible/group_vars/g_both.yaml", "");
        assert_eq!(group_vars_files(repo, "g_both"), [gv.join("g_both.yml")]);
        assert!(group_vars_files(repo, "g_none").is_empty());
    }

    #[test]
    fn a_group_lookup_is_needed_only_when_a_play_or_role_names_its_variable() {
        // \x27 is the quote before each env name, so .envrc.example's generator
        // does not take the fixture's names for variables goatbuilder reads.
        let t = tempfile::tempdir().unwrap();
        let repo = t.path();
        write(
            repo,
            "ops/ansible/group_vars/g_hosts/vars.yml",
            concat!(
                "x: \"{{ lookup('env', \x27X_ONE') }}\"\n",
                "ab: \"{{ lookup('env', \x27AB_TWO') }}\"\n",
                "lives: \"{{ lookup('env', \x27LIVES') }}\"\n",
                "imported_var: \"{{ lookup('env', \x27IMPORTED') }}\"\n",
                "led_var: \"{{ lookup('env', \x27LED') }}\"\n",
                "tail_word: \"{{ lookup('env', \x27TAIL') }}\"\n",
                "dq: \"{{ lookup(\"env\", \"DQ\") }}\"\n",
                "opt: \"{{ lookup('env', \x27OPT') | default('v') }}\"\n",
                "_hidden: \"{{ lookup('env', \x27HIDDEN') }}\"\n",
                ": \"{{ lookup('env', \x27EMPTYKEY') }}\"\n",
                "  indented: \"{{ lookup('env', \x27INDENTED') }}\"\n",
                "spaced key: \"{{ lookup('env', \x27SPACED') }}\"\n",
                "notenv: \"{{ lookup('file', 'NOTENV') }}\"\n",
                "noname: \"{{ lookup('env', \x27lower') }}\"\n",
                "unused_var: \"{{ lookup('env', \x27UNUSED') }}\"\n",
            ),
        );
        write(repo, "ops/ansible/base.yml", "# imported_var\n");
        let play = repo.join("ops/ansible/app-deploy.yml");
        write(
            repo,
            "ops/ansible/app-deploy.yml",
            concat!(
                "- import_playbook: base.yml\n- hosts: all\n  tasks:\n",
                "    - set_fact:\n        ab: \"{{ lookup('env', \x27AB_OTHER') }}\"\n",
                "    - set_fact:\n        again: \"{{ lookup('env', \x27LIVES') }}\"\n",
                "    - set_fact:\n        fresh: \"{{ lookup('env', \x27FRESH') }}\"\n",
            ),
        );
        write(
            repo,
            "ops/ansible/roles/app/tasks/main.yml",
            "x ab 9lives _hidden noname notenv dq indented spaced key opt\nends with tail_word",
        );
        write(repo, "ops/ansible/roles/led/notes.txt", "led_var\n");
        let got = secrets_needed(repo, &["g_hosts".into()], "app", "led", &play);
        let want = map(&[
            ("ab", "AB_TWO"),
            ("dq", "DQ"),
            ("fresh", "FRESH"),
            ("imported_var", "IMPORTED"),
            ("led_var", "LED"),
            ("lives", "LIVES"),
            ("tail_word", "TAIL"),
        ]);
        assert_eq!(got, want);

        let env = config::Environment {
            name: "dev".into(),
            converger: "push-ansible".into(),
            transport: None,
            inventory: None,
            groups: vec!["g_hosts".into()],
            sites: vec![],
            peering_edge_reserved_udp: None,
            peering_directory: None,
        };
        let comp = |ledger: Option<&str>| Component {
            image_workflow: None,
            var: None,
            declared_in: "test".into(),
            ledger: ledger.map(String::from),
        };
        assert_eq!(
            component_secrets(repo, &env, "app", &comp(Some("led"))),
            Some(want),
            "the component's own play when its ledger has none"
        );
        assert_eq!(
            component_secrets(repo, &env, "nothing", &comp(None)),
            None,
            "no deploy play: nothing"
        );
        write(repo, "ops/ansible/quiet-deploy.yml", "- hosts: all\n");
        assert_eq!(
            component_secrets(repo, &env, "quiet", &comp(None)),
            None,
            "a play that templates nothing needs nothing"
        );
    }

    #[test]
    fn the_catalog_finds_a_service_by_name_or_ledger() {
        let t = tempfile::tempdir().unwrap();
        let repo = t.path();
        write(repo, "ops/goatbuilder/endstate/catalog.yaml", "services:\n  alpha:\n    ledger: alpha-led\n    present: {var: alpha_enabled, pin: alpha}\n  beta: {}\n");
        assert_eq!(
            catalog_present(repo, "alpha", "var").as_deref(),
            Some("alpha_enabled")
        );
        assert_eq!(
            catalog_present(repo, "alpha-led", "pin").as_deref(),
            Some("alpha")
        );
        assert_eq!(catalog_present(repo, "beta", "var"), None);
        assert_eq!(catalog_present(repo, "gamma", "var"), None);
    }

    #[test]
    fn secrets_advice_names_the_cause_and_the_steps_of_the_store() {
        let t = tempfile::tempdir().unwrap();
        let repo = t.path();
        let (why, _) = secrets_advice(1, true, "vault", false, repo, &[]);
        assert!(why.contains("the vault store is signed out"), "{why}");
        let (why, _) = secrets_advice(1, false, "vault", true, repo, &[]);
        assert!(why.contains("resolves them per command"), "{why}");
        let (why, _) = secrets_advice(1, false, "vault", false, repo, &[]);
        assert!(why.contains("Some are not in the vault store"), "{why}");
        let (why, _) = secrets_advice(0, true, "vault", false, repo, &[]);
        assert!(
            why.contains("cannot read the vault store until you sign in"),
            "{why}"
        );
        assert_eq!(
            secrets_advice(0, true, "vault", false, repo, &[]).1,
            ["sign in to the vault store"]
        );
        assert!(
            secrets_advice(1, false, "vault", false, repo, &[])
                .1
                .is_empty(),
            "signed in, with no hint to give: no step"
        );
        let (_, steps) = secrets_advice(2, true, "1password", true, repo, &[]);
        assert_eq!(steps.len(), 5, "{steps:?}");
        assert_eq!(steps[0], "mkdir -p .envrc.local.d &&");
        assert_eq!(steps[4], "eval $(op signin)");
        assert_eq!(
            secrets_advice(0, true, "1password", true, repo, &[]).1,
            ["eval $(op signin)"]
        );
        assert!(secrets_advice(0, false, "1password", true, repo, &[])
            .1
            .is_empty());
    }

    #[test]
    fn the_fix_layout_decides_what_is_a_command() {
        for c in [
            "OP_ACCOUNT=x op run",
            "A_B=1 x",
            "AB=1 x",
            "A1=x y",
            "(cd /x && y)",
            "./run.sh",
            "ops/scripts/x",
            "git status",
            "mkdir -p d",
            "goatbuilder doctor",
        ] {
            assert!(is_command(c), "{c}");
        }
        for c in [
            "lower=x foo",
            "=x foo",
            "sign in: eval $(op signin)",
            "",
            "put a line",
        ] {
            assert!(!is_command(c), "{c}");
        }
        // A command with a `; ` stays one step; a sentence with one is two.
        assert_eq!(fix_lines_at("git a; git b", "> ", "  "), "> git a; git b\n");
        assert_eq!(fix_lines_at("do a; do b", "> ", "  "), "> do a\n  do b\n");
        // Every part of a broken command but the last ends with `&&`.
        let long = "(cd /very/long/path/that/goes/on/and/on/for/ever/and/ever/and/then/some/more && npm ci && npx playwright install chromium)";
        let laid = fix_lines_at(long, "        fix: ", "             ");
        assert!(laid.ends_with("chromium)\n"), "{laid}");
        assert_eq!(laid.matches(" &&").count(), 2, "{laid}");
    }

    #[test]
    fn yellow_fix_colors_only_a_whole_label() {
        let block = "    Fix: run this\nshort\n    Fix: \n    Fix:\u{e9}x";
        assert_eq!(yellow_fix(block, false), block);
        let got = yellow_fix(block, true);
        let lines: Vec<&str> = got.lines().collect();
        assert_eq!(lines[0], "    \x1b[1mFix:\x1b[0m \x1b[33mrun this\x1b[0m");
        assert_eq!(lines[1], "short");
        assert_eq!(
            lines[2], "    \x1b[1mFix:\x1b[0m \x1b[33m\x1b[0m",
            "a label of exactly nine bytes is colored"
        );
        assert_eq!(
            lines[3], "    Fix:\u{e9}x",
            "a label that ends inside a character is left alone"
        );
    }

    #[test]
    fn run_with_deadline_answers_success_failure_and_a_timeout() {
        let (ok_, out) = run_with_deadline("sh", &["-c", "echo hi"], 30);
        assert!(ok_ && out == "hi", "{ok_} {out}");
        let (ok_, out) = run_with_deadline("sh", &["-c", "echo no >&2; exit 3"], 30);
        assert!(!ok_ && out == "no", "{ok_} {out}");
        let (ok_, out) = run_with_deadline("sleep", &["3"], 0);
        assert!(
            !ok_ && out.contains("did not answer within 0s"),
            "{ok_} {out}"
        );
        let (ok_, out) = run_with_deadline("goatbuilder-no-such-tool", &[], 5);
        assert!(
            !ok_ && out.starts_with("goatbuilder-no-such-tool: "),
            "{ok_} {out}"
        );
    }

    fn env_t(name: &str, transport: Option<&str>) -> config::Environment {
        config::Environment {
            name: name.into(),
            converger: "push-ansible".into(),
            transport: transport.map(String::from),
            inventory: None,
            groups: vec![],
            sites: vec![],
            peering_edge_reserved_udp: None,
            peering_directory: None,
        }
    }

    #[test]
    fn aws_rows_are_skipped_only_as_declared_on_the_fixture() {
        let base = config::load(
            &Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../ops/goatbuilder/fixtures/standup/goatbuilder.yaml"),
        )
        .unwrap();
        let cfg = |envs: Vec<config::Environment>| config::Config {
            environments: envs,
            ..base.clone()
        };
        assert!(aws_rows_skipped(None, Some("none"))
            .unwrap()
            .contains("GOAT_AWS_MODE=none"));
        assert_eq!(aws_rows_skipped(None, Some("aws-vault")), None);
        assert_eq!(
            aws_rows_skipped(Some(&cfg(vec![])), None),
            None,
            "no environment: the rows stay"
        );
        let direct = cfg(vec![
            env_t("pasture", Some("direct")),
            env_t("meadow", Some("direct")),
        ]);
        assert_eq!(
            aws_rows_skipped(Some(&direct), None).as_deref(),
            Some("every declared environment (pasture, meadow) is reached directly at its inventory address; no ssm door")
        );
        assert_eq!(
            aws_rows_skipped(
                Some(&cfg(vec![
                    env_t("pasture", Some("direct")),
                    env_t("zagros", Some("ssm"))
                ])),
                None
            ),
            None
        );
        assert_eq!(
            aws_rows_skipped(
                Some(&cfg(vec![
                    env_t("pasture", Some("direct")),
                    env_t("zagros", None)
                ])),
                None
            ),
            None
        );
        let mut site_ssm = env_t("pasture", Some("direct"));
        site_ssm.sites.push(config::Site {
            name: "pasture".into(),
            role: None,
            joins: None,
            converger: None,
            transport: Some("ssm".into()),
            classes: Default::default(),
        });
        assert_eq!(aws_rows_skipped(Some(&cfg(vec![site_ssm])), None), None);
    }

    // --- doctor --target ------------------------------------------------------
}
