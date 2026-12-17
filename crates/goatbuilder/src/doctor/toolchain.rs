//! The operator's toolchain rows: git, Python, Ansible and its collections, AWS,
//! 1Password, compose, crane and the live-run tools.

use super::*;

pub(super) fn which(tool: &str) -> bool {
    Cmd::new("sh")
        .args(["-c", &format!("command -v {tool} >/dev/null 2>&1")])
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

pub(super) fn python_has(modules: &[&str]) -> Result<bool> {
    let code = format!("import {}", modules.join(", "));
    // Quiet: the python:deps row reports a missing module, not a traceback.
    let status = Cmd::new("python3")
        .args(["-c", &code])
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status()
        .map_err(|e| goat_errors::coded("GB-320", format!("could not start python3: {e}")))?;
    Ok(status.success())
}

pub(super) fn git(repo: &Path, args: &[&str]) -> Result<String> {
    let out = Cmd::new("git")
        .arg("-C")
        .arg(repo)
        .args(args)
        .output()
        .map_err(|e| goat_errors::coded("GB-320", format!("could not start git: {e}")))?;
    if !out.status.success() {
        return Err(goat_errors::coded(
            "GB-258",
            format!(
                "git {} failed: {}",
                args.join(" "),
                String::from_utf8_lossy(&out.stderr).trim()
            ),
        )
        .into());
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

/// Every `op://` value in the environment has at least vault/item/field, or
/// the row names the variable and the way around it (catalog GB-031).
pub(super) fn op_refs_check(vars: impl Iterator<Item = (String, String)>) -> Check {
    let mut bad: Vec<String> = Vec::new();
    let mut seen = 0usize;
    for (k, v) in vars {
        if let Some(rest) = v.strip_prefix("op://") {
            seen += 1;
            let segments = rest.split('/').filter(|s| !s.is_empty()).count();
            if segments < 3 {
                bad.push(k);
            }
        }
    }
    bad.sort();
    if bad.is_empty() {
        return ok(
            "env:op-refs",
            match seen {
                0 => {
                    "no op:// reference in the environment (op run will validate only the env-file)"
                        .to_string()
                }
                n => {
                    format!("{n} op:// reference(s) in the environment, each with vault/item/field")
                }
            },
        );
    }
    refused(
        "env:op-refs",
        format!(
            "incomplete op:// reference in {}: op run refuses the whole run on it (too few '/': vault, item and field are required)",
            bad.join(", ")
        ),
        &format!(
            "env -u {} op run --env-file=… -- <command>   (or complete the reference to op://<vault>/<item>/<field>)",
            bad.join(" -u ")
        ),
    )
}

/// Under the lite preset the browser toolchain is not needed to stand a goatnet up:
/// it serves the release acceptance rows, and a goatlite cuts no release.
pub(super) fn live_rows_skipped() -> Check {
    ok("tool:live-rows", "skipped: declared: a goatlite cuts no release, so the browser rows do not run from this machine".to_string())
}

/// How a row skipped as declared begins: "not checked", so it is counted as a
/// check that did not run (Check::skipped), not as a pass.
pub(super) const DECLARED_SKIP: &str = "not checked: declared: ";

/// A row only a release reads, skipped with the reason no release is cut here.
pub(super) fn release_row_skipped(name: &str, why: &str, what: &str) -> Check {
    ok(
        name,
        format!("{DECLARED_SKIP}{why}, so this machine does not need {what}"),
    )
}

/// Under the lite preset phase 1 of the standup creates the secrets file (its
/// "create the local secrets store" step, `posture.py init --if-env-file`),
/// and phase 3 adds the per-instance values to it, so before the first
/// standup its absence is the expected state, named with the phase that
/// creates it, not a refusal.
pub(super) fn lite_secrets_row(c: Check) -> Check {
    if c.name == "secrets:env-file" && !c.ok && c.detail.contains("does not exist") {
        return ok(
            &c.name,
            format!("{}: created by phase 1 of the standup", c.detail),
        );
    }
    c
}

/// The oldest ansible-core goatbuilder supports, `major.minor`. Before 2.19 a
/// template turns an unset value (`default(none)`) into an empty string, so a role
/// that tells unset from false reads it wrong: `goat-peering-spire` refuses a
/// founder's SPIRE server host whose `goatnet_founder` is unset (GB-493). federate's
/// phase 1 and `ansible-preflight.sh` read the same file (GB-694).
const ANSIBLE_CORE_MIN: &str = include_str!("../../../../ops/ansible/ansible-core-min.txt");

/// `major.minor` at the start of a version (`2.20.11`, `2.19.0rc1`).
fn major_minor(version: &str) -> Option<(u32, u32)> {
    let mut parts = version.split(|c: char| !c.is_ascii_digit());
    Some((parts.next()?.parse().ok()?, parts.next()?.parse().ok()?))
}

/// The release in `ansible-playbook --version`'s first line: `ansible-playbook
/// [core 2.20.11]`, or `ansible-playbook 2.10.8` as releases before 2.11 print it.
fn ansible_core_release(first_line: &str) -> Option<(u32, u32)> {
    let rest = first_line.strip_prefix("ansible-playbook ")?;
    major_minor(rest.strip_prefix("[core ").unwrap_or(rest))
}

/// ansible-core supports only some Python releases as its controller: 2.20 runs
/// on 3.12 to 3.14 and stops with a traceback on 3.15, which is what Homebrew's
/// `python` formula installs. On PATH is therefore not enough; the row runs
/// `ansible-playbook --version` and names the interpreter it reports. An
/// ansible-core older than `ANSIBLE_CORE_MIN`, or a release it cannot read, is
/// refused (GB-694).
pub(super) fn ansible_row(out: std::io::Result<std::process::Output>) -> Check {
    const FIX: &str = "ansible-core 2.20 runs on Python 3.12 to 3.14: recreate the venv with one (macOS: brew install python@3.14, then python3.14 -m venv --clear ~/.venvs/goatlite) and reinstall its modules (docs/tutorials/00-goatlite.md section 1)";
    match out {
        Ok(o) if o.status.success() => {
            let text = String::from_utf8_lossy(&o.stdout);
            let core = text.lines().next().unwrap_or("").trim().to_string();
            const INSTALL: &str = "install ansible-core 2.20.11 in the Python environment ansible-playbook runs from (docs/tutorials/00-goatlite.md section 1)";
            let min = ANSIBLE_CORE_MIN.trim();
            match ansible_core_release(&core) {
                Some(v) if major_minor(min).is_some_and(|m| v >= m) => {}
                Some(_) => {
                    return refused(
                        "tool:ansible-playbook",
                        format!("GB-694 {core} is too old: ansible-core {min} is the oldest goatbuilder supports"),
                        INSTALL,
                    )
                }
                None => {
                    return refused(
                        "tool:ansible-playbook",
                        format!("GB-694 no release can be read from the first line of ansible-playbook --version ({core:?}): ansible-core {min} is the oldest goatbuilder supports"),
                        INSTALL,
                    )
                }
            }
            let py = text
                .lines()
                .find_map(|l| l.trim().strip_prefix("python version = "))
                .map(|v| v.split_whitespace().next().unwrap_or(v).to_string());
            match py {
                Some(v) => ok(
                    "tool:ansible-playbook",
                    format!("{core} on Python {v} (the push converger)"),
                ),
                None => ok(
                    "tool:ansible-playbook",
                    format!("{core} (the push converger)"),
                ),
            }
        }
        Ok(o) => {
            let err = String::from_utf8_lossy(&o.stderr);
            let last = err
                .lines()
                .rev()
                .find(|l| !l.trim().is_empty())
                .unwrap_or("no output")
                .trim()
                .to_string();
            refused(
                "tool:ansible-playbook",
                format!("ansible-playbook is on PATH but does not start: {last}"),
                FIX,
            )
        }
        Err(e) => refused(
            "tool:ansible-playbook",
            format!("ansible-playbook is on PATH but cannot run: {e}"),
            FIX,
        ),
    }
}

/// The collections `ops/ansible/requirements.yml` lists, by name (`- name: ansible.posix`).
pub(super) fn required_collections(repo: &Path) -> Vec<String> {
    let Ok(text) = std::fs::read_to_string(repo.join("ops/ansible/requirements.yml")) else {
        return Vec::new();
    };
    text.lines()
        .filter_map(|l| l.trim().strip_prefix("- name:"))
        .map(|v| {
            v.split('#')
                .next()
                .unwrap_or("")
                .trim()
                .trim_matches(|c| c == '"' || c == '\'')
                .to_string()
        })
        .filter(|n| !n.is_empty())
        .collect()
}

/// Where `tool` is on PATH, as the shell resolves it.
pub(super) fn which_path(tool: &str) -> Option<PathBuf> {
    let out = Cmd::new("sh")
        .args(["-c", &format!("command -v {tool}")])
        .output()
        .ok()?;
    let p = String::from_utf8_lossy(&out.stdout).trim().to_string();
    (out.status.success() && !p.is_empty()).then(|| PathBuf::from(p))
}

/// The Python interpreter ansible-playbook runs on, from its `--version` text
/// (`python version = 3.12.3 (main, ...) [GCC 13.3.0] (/usr/bin/python3)`).
pub(super) fn ansible_python(version_text: &str) -> Option<String> {
    let line = version_text
        .lines()
        .find_map(|l| l.trim().strip_prefix("python version = "))?;
    let start = line.rfind(" (")? + 2;
    let path = line[start..].strip_suffix(')')?;
    path.starts_with('/').then(|| path.to_string())
}

/// `ansible-galaxy collection list --format json`'s answer: its JSON, or why it
/// gave none. On a machine where no collection was ever installed, no collection
/// directory exists and it refuses with "None of the provided paths were usable":
/// that is an empty listing, so the row names every collection as missing.
pub(super) fn galaxy_listing(
    success: bool,
    stdout: &str,
    stderr: &str,
) -> std::result::Result<String, String> {
    if success {
        return Ok(stdout.to_string());
    }
    if stderr.contains("None of the provided paths were usable") {
        return Ok("{}".to_string());
    }
    Err(stderr
        .lines()
        .rev()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("no output")
        .trim()
        .to_string())
}

/// Every collection requirements.yml lists is installed where the ansible-galaxy
/// beside ansible-playbook looks (`galaxy`, its path; `listed`, its
/// `collection list --format json` output or why it did not run). A second
/// ansible-galaxy elsewhere on PATH can answer an install for another ansible.
pub(super) fn collections_row(
    required: &[String],
    galaxy: &Path,
    listed: std::result::Result<String, String>,
) -> Check {
    let name = "ansible:collections";
    let fix = format!(
        "{} collection install -r ops/ansible/requirements.yml",
        galaxy.display()
    );
    let text = match listed {
        Ok(t) => t,
        Err(e) => {
            return refused(
                name,
                format!(
                    "{} did not list the installed collections: {e}",
                    galaxy.display()
                ),
                &fix,
            )
        }
    };
    let have: std::collections::BTreeSet<String> = serde_json::from_str::<serde_json::Value>(&text)
        .ok()
        .and_then(|v| v.as_object().cloned())
        .map(|paths| {
            paths
                .values()
                .filter_map(|c| c.as_object())
                .flat_map(|c| c.keys().cloned().collect::<Vec<_>>())
                .collect()
        })
        .unwrap_or_default();
    let missing: Vec<&str> = required
        .iter()
        .map(String::as_str)
        .filter(|c| !have.contains(*c))
        .collect();
    if missing.is_empty() {
        ok(
            name,
            format!(
                "{} collection(s) of ops/ansible/requirements.yml installed for {}",
                required.len(),
                galaxy.display()
            ),
        )
    } else {
        refused(name, format!("not installed for {}: {} (ops/ansible/requirements.yml lists them; a play using one stops at parse time)", galaxy.display(), missing.join(", ")), &fix)
    }
}

/// Why this run needs AWS Systems Manager on this machine. Two uses differ in
/// what they need: an ansible connection `community.aws.aws_ssm` imports boto3
/// and botocore in ansible's Python and runs the Session Manager plugin; an ssm
/// door (`aws ssm start-session`, env-door.sh) runs the plugin only, and ansible
/// then connects through it over ssh.
#[derive(Debug, Default, PartialEq)]
pub(super) struct SsmNeed {
    /// Why ansible connects over aws_ssm, or None.
    pub(super) connection: Option<String>,
    /// Why an ssm door is opened, or None.
    pub(super) door: Option<String>,
}

/// The SSM needs of the environments and sites this run checks (`only_env`,
/// `only_site`; all declared ones without them). Ansible connects over aws_ssm
/// when an inventory under ops/ansible/inventory/ already says so, or when a
/// site's standup writes one: generate-relays.sh writes the relay inventory of
/// every internet site (a joiner's is its founder's) with an aws_ssm connection,
/// in the run itself, so a fresh checkout holds no such file yet. A site is an
/// internet site as standup decides it: `dashboard_cert_delivery_mode: acme` in
/// its group's vars.yml, or a goatlite with a `lite.internet` block.
pub(super) fn aws_ssm_need(
    repo: &Path,
    cfg: Option<&config::Config>,
    lite: Option<&config::Config>,
    only_env: Option<&str>,
    only_site: Option<&str>,
) -> SsmNeed {
    let mut need = SsmNeed::default();
    let dir = repo.join("ops/ansible/inventory");
    let mut files: Vec<PathBuf> = std::fs::read_dir(&dir)
        .map(|rd| {
            rd.flatten()
                .map(|e| e.path())
                .filter(|p| p.extension().is_some_and(|x| x == "ini"))
                .collect()
        })
        .unwrap_or_default();
    files.sort();
    need.connection = files.iter().find_map(|f| {
        let t = std::fs::read_to_string(f).ok()?;
        t.lines()
            .any(|l| {
                !l.trim_start().starts_with(['#', ';'])
                    && l.contains("ansible_connection")
                    && l.contains("aws_ssm")
            })
            .then(|| format!("{} connects over aws_ssm", rel(repo, f)))
    });
    let envs: Vec<&config::Environment> = cfg
        .map(|c| {
            c.environments
                .iter()
                .filter(|e| only_env.is_none_or(|o| o == e.name))
                .collect()
        })
        .unwrap_or_default();
    let in_scope = |site: &str| only_site.is_none_or(|o| o == site);
    let sites: Vec<String> = match only_site {
        Some(s) => vec![s.to_string()],
        None => envs
            .iter()
            .flat_map(|e| e.sites.iter().map(|s| s.name.clone()))
            .collect(),
    };
    if need.connection.is_none() {
        need.connection = sites.iter().find_map(|site| {
            let gv = repo.join("ops/ansible/group_vars").join(format!("{}_hosts", site.replace('-', "_"))).join("vars.yml");
            crate::shared::gv_matches(&gv, "dashboard_cert_delivery_mode", "acme").then(|| {
                format!("site {site} is an internet site (dashboard_cert_delivery_mode: acme), so its standup writes a relay inventory with generate-relays.sh that connects over aws_ssm")
            })
        });
    }
    if need.connection.is_none() {
        need.connection = lite.and_then(|c| c.lite.as_ref()).filter(|l| l.internet.is_some()).map(|l| {
            format!("goatlite {} declares lite.internet, so its standup writes a relay inventory with generate-relays.sh that connects over aws_ssm", l.name)
        });
    }
    need.door = envs.iter().find_map(|e| {
        if e.transport.as_deref() == Some("ssm") {
            return Some(format!("environment {} opens an ssm door", e.name));
        }
        e.sites
            .iter()
            .find(|s| in_scope(&s.name) && s.transport.as_deref() == Some("ssm"))
            .map(|s| {
                format!(
                    "site {} of environment {} opens an ssm door",
                    s.name, e.name
                )
            })
    });
    need
}

/// The rows for `need` on this machine: boto3 and botocore in the Python
/// ansible runs on (`py`; `has`, whether both import, asked only for an aws_ssm
/// connection) and the Session Manager plugin on PATH (`plugin`), which both
/// uses run.
pub(super) fn aws_ssm_rows(
    need: &SsmNeed,
    py: &str,
    has: Option<Result<bool>>,
    plugin: bool,
) -> Vec<Check> {
    let mut rows = Vec::new();
    if let (Some(reason), Some(has)) = (need.connection.as_deref(), has) {
        let pip = format!("{py} -m pip install -r ops/ansible/requirements.txt");
        rows.push(match has {
            Ok(true) => ok("python:aws-ssm", format!("boto3 + botocore present in {py} ({reason})")),
            Ok(false) => refused("python:aws-ssm", format!("GB-616 boto3 or botocore missing from {py}, the Python ansible runs on: {reason}, and that connection imports both"), &pip),
            Err(e) => refused("python:aws-ssm", format!("GB-616 {py} not runnable: {e:#}"), &pip),
        });
    }
    if let Some(reason) = need.connection.as_deref().or(need.door.as_deref()) {
        rows.push(if plugin {
            ok("tool:session-manager-plugin", format!("on PATH ({reason})"))
        } else {
            refused("tool:session-manager-plugin", format!("GB-616 session-manager-plugin is not on PATH: {reason}, and that runs it"), "install the AWS Session Manager plugin (macOS: brew install --cask session-manager-plugin)")
        });
    }
    rows
}

pub(super) fn python_at_has(py: &str, modules: &[&str]) -> Result<bool> {
    let code = format!("import {}", modules.join(", "));
    let status = Cmd::new(py)
        .args(["-c", &code])
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status()
        .map_err(|e| goat_errors::coded("GB-320", format!("could not start {py}: {e}")))?;
    Ok(status.success())
}

/// Whether site `site`'s group (`<site>_hosts`, hyphens as underscores, the
/// group standup reads) declares `assay_probe_enabled` true in its vars.yml, read
/// as phase 12 reads it: a top-level key with a true value (true, yes, on or 1,
/// any case, quoted or not).
pub(super) fn assay_probe_declared(repo: &Path, site: &str) -> bool {
    let f = repo
        .join("ops/ansible/group_vars")
        .join(format!("{}_hosts", site.replace('-', "_")))
        .join("vars.yml");
    let Ok(t) = std::fs::read_to_string(f) else {
        return false;
    };
    t.lines().any(|l| {
        let Some(v) = l.strip_prefix("assay_probe_enabled:") else {
            return false;
        };
        let v = v
            .split('#')
            .next()
            .unwrap_or("")
            .trim()
            .trim_matches(|c| c == '"' || c == '\'');
        matches!(v.to_ascii_lowercase().as_str(), "true" | "yes" | "on" | "1")
    })
}

/// goat on this machine (`version`, its `goat --version` line; None when it is
/// not on PATH or does not run), for a site that declares assay_probe_enabled:
/// phase 12's probe step installs on the management machine the goat-cli
/// release of this machine's goat, and stops without one.
pub(super) fn assay_goat_row(site: &str, version: Option<String>) -> Check {
    let name = format!("site:{site}:goat");
    let why = format!("site {site} declares assay_probe_enabled, and phase 12 installs on its management machine the goat-cli release of the goat on this machine");
    match version.filter(|v| !v.is_empty()) {
        Some(v) => ok(&name, format!("{v} ({why})")),
        None => refused(&name, format!("goat is not on PATH, or does not run: {why}"), "build goat (docs/tutorials/00-goatlite.md section 1) and put it on PATH, then: goat --version"),
    }
}

/// `docker compose version` on this machine, for an environment that declares
/// peerings with `partners`: `goatbuilder federate` phase 12 deploys the edge
/// with `docker compose`, and `plan` refuses without it (GB-146). GB-543 says
/// so here, before the run.
pub(super) fn compose_row(
    env: &str,
    partners: &[&str],
    out: std::io::Result<std::process::Output>,
) -> Check {
    const FIX: &str = "install the docker compose plugin on this machine (Debian/Ubuntu: apt install docker-compose-plugin; macOS: Docker Desktop, or brew install docker-compose and link it into ~/.docker/cli-plugins), then: docker compose version";
    let name = format!("env:{env}:docker-compose");
    let why = format!("environment {env} declares peerings with {}, and goatbuilder federate phase 12 deploys the edge with docker compose from this machine", partners.join(", "));
    match out {
        Ok(o) if o.status.success() => {
            let text = String::from_utf8_lossy(&o.stdout);
            match text.lines().map(str::trim).find(|l| !l.is_empty()) {
                Some(v) => ok(&name, format!("{v} ({why})")),
                None => refused(
                    &name,
                    format!("GB-543 docker compose version printed nothing: {why}"),
                    FIX,
                ),
            }
        }
        Ok(o) => {
            let err = String::from_utf8_lossy(&o.stderr);
            let last = err
                .lines()
                .rev()
                .find(|l| !l.trim().is_empty())
                .unwrap_or("no output")
                .trim()
                .to_string();
            refused(
                &name,
                format!("GB-543 docker compose does not run here ({last}): {why}"),
                FIX,
            )
        }
        Err(e) => refused(
            &name,
            format!("GB-543 no docker on this machine ({e}): {why}"),
            FIX,
        ),
    }
}

/// The image-pull token (goatlite.md §5 row 7). The goatnet's images are public
/// on ghcr.io and a goatlite standup pulls every one without credentials, so
/// unset is the normal case and prints no note; set, phase 5 logs in with it
/// (a mirror or private registry that needs one).
pub(super) fn image_token_row(set: bool) -> Check {
    if set {
        return ok(
            "secret:GHCR_READ_TOKEN",
            "set: phase 5 logs in to the registry with it".to_string(),
        );
    }
    ok(
        "secret:GHCR_READ_TOKEN",
        "not set: the goatnet's images are public and pull without it".to_string(),
    )
}

/// The toolchain the live rows need on this machine: the console e2e suite's
/// node_modules, a Playwright that answers, and a chromium under its
/// browsers directory. The fix is the smoke script's own install line.
/// Only a release runs the live rows, so unless `required` (doctor
/// `--browser-tests`) a missing piece is a note: the row passes and carries
/// its fix.
pub(super) fn live_rows_check(repo: &Path, required: bool) -> Check {
    let c = live_rows_toolchain(repo);
    if c.ok || required {
        return c;
    }
    Check {
        ok: true,
        detail: format!("{}; optional unless a release runs the live rows (`goatbuilder doctor --browser-tests` makes this a failure)", c.detail),
        ..c
    }
}

fn live_rows_toolchain(repo: &Path) -> Check {
    let e2e = repo.join("ops/goat-id-console/web/e2e");
    let fix = format!(
        "(cd {} && npm ci && npx playwright install chromium)",
        e2e.display()
    );
    if !e2e.join("node_modules").is_dir() {
        return refused(
            "tool:live-rows",
            format!("{} has no node_modules: the live rows (intake-form-browser-submit, review-gate-accepts-open-field-invite) run onboard-intake-smoke.sh from this machine and it exits 2 before touching the goatnet", rel(repo, &e2e)),
            &fix,
        );
    }
    let version = Cmd::new("npx")
        .args(["--no-install", "playwright", "--version"])
        .current_dir(&e2e)
        .output()
        .ok()
        .filter(|o| o.status.success())
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string());
    let Some(version) = version else {
        return refused(
            "tool:live-rows",
            format!("{}: `npx playwright --version` does not answer (node_modules present, Playwright not runnable)", rel(repo, &e2e)),
            &fix,
        );
    };
    if !chromium_installed() {
        return refused(
            "tool:live-rows",
            format!(
                "{} has {version} but no chromium in the Playwright browsers directory",
                rel(repo, &e2e)
            ),
            &fix,
        );
    }
    ok(
        "tool:live-rows",
        format!(
            "{} present with chromium: the live rows can run from this machine",
            version
        ),
    )
}

/// Run a command with a deadline, so a tool that waits on a keychain or a
/// browser prompt (aws-vault, op) cannot hang doctor. Returns (success, stdout+stderr).
pub(super) fn run_with_deadline(cmd: &str, args: &[&str], secs: u64) -> (bool, String) {
    let child = Cmd::new(cmd)
        .args(args)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn();
    let mut child = match child {
        Ok(c) => c,
        Err(e) => return (false, format!("{cmd}: {e}")),
    };
    let start = std::time::Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                let out = child
                    .wait_with_output()
                    .map(|o| {
                        format!(
                            "{}{}",
                            String::from_utf8_lossy(&o.stdout),
                            String::from_utf8_lossy(&o.stderr)
                        )
                    })
                    .unwrap_or_default();
                return (status.success(), out.trim().to_string());
            }
            Ok(None) if start.elapsed().as_secs() >= secs => {
                let _ = child.kill();
                let _ = child.wait();
                return (
                    false,
                    format!("{cmd} did not answer within {secs}s (waiting on a prompt?)"),
                );
            }
            Ok(None) => std::thread::sleep(std::time::Duration::from_millis(100)),
            Err(e) => return (false, format!("{cmd}: {e}")),
        }
    }
}

/// When this checkout carries a refs file or OP_ACCOUNT is set, `op whoami`
/// has to answer: every secret the plays template resolves through it.
pub(super) fn op_session_check(repo: &Path, deep: bool) -> Check {
    let refs = std::fs::read_dir(repo.join(".envrc.local.d"))
        .map(|rd| {
            rd.flatten()
                .filter(|e| e.file_name().to_string_lossy().ends_with(".refs"))
                .count()
        })
        .unwrap_or(0);
    let account = std::env::var("OP_ACCOUNT").ok().filter(|v| !v.is_empty());
    if refs == 0 && account.is_none() {
        return ok(
            "tool:op-session",
            "no .envrc.local.d/*.refs and OP_ACCOUNT unset: nothing here resolves through op"
                .to_string(),
        );
    }
    if !which("op") {
        return refused(
            "tool:op-session",
            "the 1Password CLI (op) is not on PATH, and this checkout resolves secrets through it"
                .to_string(),
            "brew install 1password-cli, then: eval $(op signin)",
        );
    }
    if !deep {
        // Asking op who is signed in can raise a biometric prompt where the
        // machine has one, and wait on a session where it does not. A read-only
        // command may do neither on every run.
        return ok(
            "tool:op-session",
            format!("not checked: op is on PATH and {refs} refs file(s) are here; whether a session is open was not read, so nothing prompted you"),
        );
    }
    let (okay, out) = run_with_deadline("op", &["whoami"], 15);
    if okay {
        return ok(
            "tool:op-session",
            format!(
                "op signed in ({} refs file(s){})",
                refs,
                account
                    .map(|a| format!(", OP_ACCOUNT={a}"))
                    .unwrap_or_default()
            ),
        );
    }
    let pinned = crate::config::op_account(repo)
        .map(|a| format!("   (OP_ACCOUNT={a}, which goatbuilder.yaml pins)"))
        .unwrap_or_default();
    refused(
        "tool:op-session",
        format!("op is not signed in: {}", out.lines().next().unwrap_or("")),
        &format!("eval $(op signin){pinned}"),
    )
}

/// The AWS profile every avenue runs under: `GOAT_AWS_PROFILE` (the driver's
/// name, goatlite.md §5 row 2), else the deprecated `GOAT_AWS_VAULT_PROFILE`
/// with a note, else what the checkout declares (`deploy.aws_profile`), else
/// `default`. `get` is the environment, injectable for tests.
fn aws_profile(
    get: &dyn Fn(&str) -> Option<String>,
    declared: Option<String>,
) -> (String, Option<String>) {
    let set = |k: &str| get(k).filter(|v| !v.is_empty());
    if let Some(p) = set("GOAT_AWS_PROFILE") {
        return (p, None);
    }
    if let Some(p) = set("GOAT_AWS_VAULT_PROFILE") {
        return (p.clone(), Some(format!("GOAT_AWS_VAULT_PROFILE is deprecated: set GOAT_AWS_PROFILE={p} (the one name every avenue reads)")));
    }
    (declared.unwrap_or_else(|| "default".to_string()), None)
}

/// Why the AWS rows are skipped, or `None` when the run reaches AWS: the operator
/// declared `GOAT_AWS_MODE=none`, or every declared environment is reached
/// directly (`transport: direct` on each) and no environment or site says `ssm`.
/// An environment with no transport declared keeps the rows: the default
/// resolver may still open an SSM door for it.
pub(super) fn aws_rows_skipped(cfg: Option<&config::Config>, mode: Option<&str>) -> Option<String> {
    if mode == Some("none") {
        return Some(
            "GOAT_AWS_MODE=none: no door, no Terraform tree, no AWS call in this run".to_string(),
        );
    }
    let cfg = cfg?;
    if cfg.environments.is_empty() {
        return None;
    }
    let all_direct = cfg
        .environments
        .iter()
        .all(|e| e.transport.as_deref() == Some("direct"));
    let any_ssm = cfg.environments.iter().any(|e| {
        e.transport.as_deref() == Some("ssm")
            || e.sites
                .iter()
                .any(|s| s.transport.as_deref() == Some("ssm"))
    });
    (all_direct && !any_ssm).then(|| {
        format!(
        "every declared environment ({}) is reached directly at its inventory address; no ssm door",
        cfg.environments.iter().map(|e| e.name.as_str()).collect::<Vec<_>>().join(", ")
    )
    })
}

/// Whether the AWS config declares the profile: a read of a file, which unlocks
/// nothing. `AWS_CONFIG_FILE` overrides the path, as the AWS tools read it.
fn aws_profile_declared(profile: &str) -> Option<bool> {
    let path = std::env::var_os("AWS_CONFIG_FILE")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".aws/config")))?;
    let text = std::fs::read_to_string(path).ok()?;
    Some(
        text.lines()
            .map(str::trim)
            .any(|l| l == format!("[profile {profile}]") || l == format!("[{profile}]")),
    )
}

/// What the lite preset derived from the four facts (ADR 1213 D2), in one row,
/// so the learner sees every decision the preset made for them.
pub(super) fn lite_summary(l: &config::Lite, store: Option<&str>) -> String {
    let internet = match &l.internet {
        None => "LAN only".to_string(),
        Some(i) => format!(
            "internet zone {}{}{} (declared; growing out is not built yet)",
            i.zone,
            i.aws_profile
                .as_deref()
                .map(|p| format!(", aws profile {p}"))
                .unwrap_or_default(),
            i.cloudflare_token_ref
                .as_deref()
                .map(|r| format!(", cloudflare token ref {r}"))
                .unwrap_or_default()
        ),
    };
    format!(
        "goatlite {}: one box {} as {}, administrator {}, zone {}, environment {} (group {}_hosts, site {}, class core), disk encryption {}{}{}, secrets store {}, {}",
        l.name,
        l.host,
        l.ssh_user,
        l.admin,
        l.zone(),
        l.env_name(),
        l.env_name(),
        l.name,
        if l.disk_encryption.unwrap_or(true) { "on" } else { "off (declared exclusion)" },
        l.data_disk.as_deref().map(|d| format!(" (data disk {d})")).unwrap_or_default(),
        l.ssh_pubkey.as_deref().map(|k| format!(", ssh public key {k}")).unwrap_or_default(),
        store.unwrap_or("env-file"),
        internet
    )
}

/// The aws-vault credential the doors and the deploy wrapper run under, or the
/// declared reason the row is skipped (never silent). `GOAT_AWS_PROFILE` names
/// the profile; the old `GOAT_AWS_VAULT_PROFILE` still works and says so.
///
/// Exercising the credential unlocks the operator's credential store: a Keychain
/// prompt on a Mac, a passphrase on stdin with aws-vault's `pass` or `file`
/// backend elsewhere. A read-only command may not do that on every run, so by
/// default this reads the AWS config and says so; `--credentials` exercises it.
pub(super) fn aws_vault_check(repo: &Path, skip: Option<&str>, deep: bool) -> Vec<Check> {
    let mut out = Vec::new();
    let (profile, note) = aws_profile(
        &|k| std::env::var(k).ok(),
        crate::settings::declared_aws_profile(repo),
    );
    if let Some(n) = note {
        out.push(ok("tool:aws-profile", n));
    }
    // A goatnet that declares it needs no AWS says so here, rather than the row
    // going quiet (ADR 1213: a LAN goatnet reaches no door).
    if let Some(reason) = skip {
        out.push(ok(
            "tool:aws-vault",
            format!("sts get-caller-identity skipped: declared: {reason}"),
        ));
        return out;
    }
    let keychain = std::env::var("AWS_VAULT_KEYCHAIN_NAME")
        .ok()
        .filter(|v| !v.is_empty());
    if !which("aws-vault") {
        out.push(refused(
            "tool:aws-vault",
            "aws-vault is not on PATH (the SSM doors and ansible-preflight run under it)"
                .to_string(),
            &format!("brew install aws-vault && aws-vault add {profile}"),
        ));
        return out;
    }
    let keychain_note = keychain
        .as_ref()
        .map(|k| format!("; AWS_VAULT_KEYCHAIN_NAME={k} is set in this environment"))
        .unwrap_or_default();
    if !deep {
        out.push(match aws_profile_declared(&profile) {
            Some(false) => refused("tool:aws-vault", format!("no profile {profile} in the AWS config{keychain_note}"), &format!("aws-vault add {profile}")),
            // Declared, or the config could not be read: either way nothing was
            // unlocked, and the row says what was not checked.
            _ => ok("tool:aws-vault", format!("not checked: profile {profile} is declared; its credentials were not read, so nothing unlocked your credential store{keychain_note}")),
        });
        return out;
    }
    let (okay, text) = run_with_deadline(
        "aws-vault",
        &[
            "exec",
            &profile,
            "--no-session",
            "--",
            "aws",
            "sts",
            "get-caller-identity",
        ],
        25,
    );
    if okay {
        out.push(ok(
            "tool:aws-vault",
            format!("profile {profile} answers sts get-caller-identity{keychain_note}"),
        ));
        return out;
    }
    let first = text
        .lines()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("")
        .to_string();
    let fix = aws_vault_fix(&profile, keychain.is_some(), &text);
    out.push(refused(
        "tool:aws-vault",
        format!(
            "profile {profile} does not answer sts get-caller-identity: {first}{keychain_note}"
        ),
        &fix,
    ));
    out
}

/// What to do about a credential that did not answer. It reads the error first,
/// and never leads with deleting the stored key: the usual causes (an expired
/// `aws login` session, a keychain name set by direnv) leave the key intact.
pub(super) fn aws_vault_fix(profile: &str, keychain_set: bool, out: &str) -> String {
    if keychain_set {
        // The command proves the cause; the second sentence is the way out, or
        // the loop is plain doctor saying "use direnv" and direnv's doctor
        // saying "AWS is broken", forever (.envrc exports the keychain name).
        return format!("env -u AWS_VAULT_KEYCHAIN_NAME aws-vault exec {profile} --no-session -- aws sts get-caller-identity   (if that answers, AWS_VAULT_KEYCHAIN_NAME points aws-vault at the wrong keychain. For this machine: echo 'unset AWS_VAULT_KEYCHAIN_NAME' > .envrc.local.d/90-local.envrc, then direnv allow. Taking it out of .envrc itself is a committed choice for everyone.)");
    }
    if out.contains("aws login") {
        return "aws login".to_string();
    }
    format!("aws-vault list   (if {profile} is not listed, or its key was rotated: aws-vault add {profile}, which replaces the stored key without deleting it first)")
}

/// rc.sh and release resolve image digests with crane and discard its error,
/// so a missing crane reads as "image not found" for an image that exists.
pub(super) fn crane_check() -> Check {
    if which("crane") {
        ok(
            "tool:crane",
            "resolves image digests for a candidate".to_string(),
        )
    } else {
        refused("tool:crane", "crane is not on PATH: a candidate's digest cannot be resolved, and the refusal reads as the image not existing".to_string(), "brew install crane")
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;

    /// Phase 12's probe step installs on the management machine the goat-cli
    /// release of the goat on this machine (create-assay-probe-identity.sh): a
    /// site whose group declares assay_probe_enabled needs goat here.
    #[test]
    fn a_declared_assay_probe_needs_goat_on_this_machine() {
        let t = tempfile::tempdir().unwrap();
        let r = t.path();
        assert!(
            !assay_probe_declared(r, "dev-a"),
            "no group_vars: nothing declared"
        );
        write(
            r,
            "ops/ansible/group_vars/dev_a_hosts/vars.yml",
            "site_id: dev-a\nassay_probe_enabled: false\n",
        );
        assert!(!assay_probe_declared(r, "dev-a"));
        write(
            r,
            "ops/ansible/group_vars/dev_a_hosts/vars.yml",
            "site_id: dev-a\n  assay_probe_enabled: true\n",
        );
        assert!(
            !assay_probe_declared(r, "dev-a"),
            "an indented key is a field inside a structure"
        );
        for v in [
            "true",
            "True",
            "yes",
            "on",
            "1",
            "\"true\"",
            "true  # the assay's goat rows",
        ] {
            write(
                r,
                "ops/ansible/group_vars/dev_a_hosts/vars.yml",
                &format!("site_id: dev-a\nassay_probe_enabled: {v}\n"),
            );
            assert!(assay_probe_declared(r, "dev-a"), "{v}");
        }
        let missing = assay_goat_row("dev-a", None);
        assert!(!missing.ok);
        assert_eq!(missing.name, "site:dev-a:goat");
        assert!(
            missing.detail.contains("goat is not on PATH")
                && missing.detail.contains("assay_probe_enabled"),
            "{}",
            missing.detail
        );
        assert!(
            missing
                .fix
                .as_deref()
                .unwrap_or("")
                .contains("docs/tutorials/00-goatlite.md"),
            "{:?}",
            missing.fix
        );
        let here = assay_goat_row("dev-a", Some("goat 0.12.0".into()));
        assert!(
            here.ok && here.detail.starts_with("goat 0.12.0"),
            "{}",
            here.detail
        );
    }

    #[test]
    fn requirements_collections_are_read_by_name() {
        let d = tempfile::tempdir().unwrap();
        write(d.path(), "ops/ansible/requirements.yml", "collections:\n  - name: ansible.posix\n    version: \">=1.5.0\"   # sysctl\n  - name: community.aws\n");
        assert_eq!(
            required_collections(d.path()),
            vec!["ansible.posix".to_string(), "community.aws".to_string()]
        );
    }

    #[test]
    fn collections_row_names_each_missing_collection_and_the_galaxy_beside_the_playbook() {
        let req = vec!["ansible.posix".to_string(), "community.docker".to_string()];
        let galaxy = Path::new("/venv/bin/ansible-galaxy");
        let listed =
            r#"{"/venv/lib/ansible_collections": {"community.docker": {"version": "3.4.0"}}}"#;
        let r = collections_row(&req, galaxy, Ok(listed.to_string()));
        assert!(
            !r.ok && r.detail.contains("ansible.posix") && !r.detail.contains("community.docker"),
            "{}",
            r.detail
        );
        assert_eq!(
            r.fix.as_deref(),
            Some("/venv/bin/ansible-galaxy collection install -r ops/ansible/requirements.yml")
        );
        let both = r#"{"/a": {"community.docker": {"version": "3.4.0"}}, "/b": {"ansible.posix": {"version": "1.5.4"}}}"#;
        assert!(collections_row(&req, galaxy, Ok(both.to_string())).ok);
        assert!(!collections_row(&req, galaxy, Ok("{}".to_string())).ok);
        assert!(!collections_row(&req, galaxy, Err("No such file".to_string())).ok);
    }

    #[test]
    fn a_machine_with_no_collection_directory_lists_every_collection_as_missing() {
        let err = "[ERROR]: - None of the provided paths were usable. Please specify a valid path with --collections-path\n";
        let listed = galaxy_listing(false, "", err);
        assert_eq!(listed.as_deref(), Ok("{}"));
        let r = collections_row(
            &["ansible.posix".to_string()],
            Path::new("/venv/bin/ansible-galaxy"),
            listed,
        );
        assert!(
            !r.ok
                && r.detail
                    .starts_with("not installed for /venv/bin/ansible-galaxy: ansible.posix"),
            "{}",
            r.detail
        );
        assert_eq!(galaxy_listing(false, "", "boom\n"), Err("boom".to_string()));
    }

    #[test]
    fn ansible_python_is_read_from_the_version_text() {
        let t = "ansible-playbook [core 2.20.0]\n  config file = None\n  python version = 3.12.3 (main, Nov  6 2025, 13:44:16) [GCC 13.3.0] (/home/op/.venvs/goat/bin/python3)\n  jinja version = 3.1.6\n";
        assert_eq!(
            ansible_python(t).as_deref(),
            Some("/home/op/.venvs/goat/bin/python3")
        );
        assert_eq!(ansible_python("ansible-playbook [core 2.20.0]\n"), None);
    }

    #[test]
    fn an_aws_ssm_inventory_needs_boto3_botocore_and_the_session_manager_plugin() {
        let d = tempfile::tempdir().unwrap();
        assert_eq!(
            aws_ssm_need(d.path(), None, None, None, None),
            SsmNeed::default()
        );
        write(d.path(), "ops/ansible/inventory/mgmt-hosts.ini", "[mgmt]\ncore-a ansible_host=192.0.2.10\n# ansible_connection=community.aws.aws_ssm in a comment\n");
        assert_eq!(
            aws_ssm_need(d.path(), None, None, None, None),
            SsmNeed::default()
        );
        write(d.path(), "ops/ansible/inventory/hosts-zagros.ini", "[goat_relay_hosts]\nrelay-1 ansible_connection=community.aws.aws_ssm ansible_aws_ssm_instance_id=i-0\n");
        let need = aws_ssm_need(d.path(), None, None, None, None);
        assert!(
            need.connection
                .as_deref()
                .expect("an aws_ssm inventory is a reason")
                .contains("hosts-zagros.ini"),
            "{need:?}"
        );
        let rows = aws_ssm_rows(&need, "/venv/bin/python3", Some(Ok(false)), false);
        assert_eq!(rows.len(), 2);
        assert!(rows.iter().all(|r| !r.ok));
        assert!(rows[0]
            .fix
            .as_deref()
            .unwrap_or("")
            .starts_with("/venv/bin/python3 -m pip install -r ops/ansible/requirements.txt"));
        assert!(rows[1].name == "tool:session-manager-plugin");
        assert!(
            aws_ssm_rows(&need, "/venv/bin/python3", Some(Ok(true)), true)
                .iter()
                .all(|r| r.ok)
        );
    }

    /// A refused aws_ssm row carries GB-616, and the catalog entry names what to
    /// install: the modules from ops/ansible/requirements.txt into ansible's
    /// Python, and the Session Manager plugin.
    #[test]
    fn a_refused_aws_ssm_row_cites_a_catalogued_code_naming_what_to_install() {
        let need = SsmNeed {
            connection: Some("site zagros is an internet site".into()),
            door: None,
        };
        let mut rows = aws_ssm_rows(&need, "/venv/bin/python3", Some(Ok(false)), false);
        rows.extend(aws_ssm_rows(
            &need,
            "/nowhere/python3",
            Some(Err(anyhow::anyhow!("no such file"))),
            true,
        ));
        for r in rows.iter().filter(|r| !r.ok) {
            assert!(r.detail.starts_with("GB-616 "), "{}: {}", r.name, r.detail);
        }
        assert_eq!(rows.iter().filter(|r| !r.ok).count(), 3);
        let e = goat_errors::explain("GB-616").expect("GB-616 is catalogued");
        let fixes = e.fixes.join("\n");
        for needle in [
            "-m pip install -r ops/ansible/requirements.txt",
            "boto3",
            "botocore",
            "session-manager-plugin",
        ] {
            assert!(
                fixes.contains(needle) || e.what.contains(needle),
                "GB-616 does not name {needle}: {fixes}"
            );
        }
    }

    fn env_with_site(
        name: &str,
        transport: Option<&str>,
        site: &str,
        site_transport: Option<&str>,
    ) -> config::Environment {
        let mut e = env_t(name, transport);
        e.sites.push(config::Site {
            name: site.into(),
            role: None,
            joins: None,
            converger: None,
            transport: site_transport.map(str::to_string),
            classes: Default::default(),
        });
        e
    }

    /// An internet site's standup writes its relay inventory (aws_ssm) in the
    /// run: with none on disk yet, doctor still asks for what that connection needs.
    #[test]
    fn an_internet_site_needs_the_aws_ssm_rows_before_its_relay_inventory_exists() {
        let d = tempfile::tempdir().unwrap();
        write(
            d.path(),
            "ops/ansible/group_vars/zagros_hosts/vars.yml",
            "dashboard_cert_delivery_mode: acme\n",
        );
        write(
            d.path(),
            "ops/ansible/group_vars/pasture_hosts/vars.yml",
            "dashboard_cert_delivery_mode: internal\n",
        );
        let cfg = cfg_with(vec![
            env_with_site("zagros", Some("direct"), "zagros", None),
            env_with_site("pasture", Some("direct"), "pasture", None),
        ]);
        let need = aws_ssm_need(d.path(), Some(&cfg), None, None, None);
        assert!(
            need.connection
                .as_deref()
                .is_some_and(|r| r.contains("site zagros") && r.contains("generate-relays.sh")),
            "{need:?}"
        );
        assert_eq!(need.door, None);
        assert!(
            aws_ssm_need(d.path(), None, None, None, Some("zagros"))
                .connection
                .is_some(),
            "--site alone names the site"
        );
        assert_eq!(
            aws_ssm_need(d.path(), Some(&cfg), None, None, Some("pasture")),
            SsmNeed::default(),
            "a lan site writes no relay inventory"
        );
        assert_eq!(
            aws_ssm_need(d.path(), Some(&cfg), None, Some("pasture"), None),
            SsmNeed::default(),
            "--env scopes the sites"
        );
        let rows = aws_ssm_rows(&need, "/venv/bin/python3", Some(Ok(false)), true);
        assert_eq!(
            rows.iter()
                .map(|r| (r.name.as_str(), r.ok))
                .collect::<Vec<_>>(),
            [
                ("python:aws-ssm", false),
                ("tool:session-manager-plugin", true)
            ]
        );
    }

    /// An ssm door is an aws-CLI port forward and ansible connects through it
    /// over ssh: the door needs the plugin, not boto3 or botocore.
    #[test]
    fn an_ssm_door_needs_only_the_session_manager_plugin() {
        let d = tempfile::tempdir().unwrap();
        let cfg = cfg_with(vec![
            env_with_site("zagros", Some("ssm"), "zagros", None),
            env_with_site("pasture", Some("direct"), "pasture", Some("ssm")),
        ]);
        let need = aws_ssm_need(d.path(), Some(&cfg), None, Some("zagros"), None);
        assert_eq!(need.connection, None);
        assert!(
            need.door
                .as_deref()
                .is_some_and(|r| r.contains("environment zagros")),
            "{need:?}"
        );
        let rows = aws_ssm_rows(&need, "/venv/bin/python3", None, false);
        assert_eq!(
            rows.iter()
                .map(|r| (r.name.as_str(), r.ok))
                .collect::<Vec<_>>(),
            [("tool:session-manager-plugin", false)]
        );
        assert!(
            aws_ssm_need(d.path(), Some(&cfg), None, Some("pasture"), None)
                .door
                .as_deref()
                .is_some_and(|r| r.contains("site pasture"))
        );
        assert_eq!(
            aws_ssm_need(d.path(), Some(&cfg), None, Some("pasture"), Some("other")).door,
            None,
            "--site scopes a site's own door"
        );
    }

    #[test]
    fn under_lite_the_browser_rows_are_skipped_as_declared() {
        let c = live_rows_skipped();
        assert!(
            c.ok && c.detail.starts_with("skipped: declared"),
            "{}",
            c.detail
        );
    }

    #[test]
    fn under_lite_the_release_rows_are_skipped_as_declared() {
        for (name, what) in [
            ("tool:gh", "release tags"),
            ("tool:crane", "a candidate's digest"),
        ] {
            let c = release_row_skipped(name, "a goatlite cuts no release", what);
            assert!(
                c.ok && c.fix.is_none()
                    && c.skipped()
                    && c.detail.starts_with("not checked: declared"),
                "{c:?}"
            );
        }
    }

    #[test]
    fn under_lite_a_missing_secrets_file_is_phase_1s_and_other_rows_keep_their_grade() {
        let missing = Check {
            name: "secrets:env-file".into(),
            ok: false,
            detail: ".envrc.local.d/secrets.env does not exist".into(),
            fix: Some("goatbuilder secrets init --env <goatnet>".into()),
        };
        let c = lite_secrets_row(missing);
        // Phase 1's "create the local secrets store" step writes it (standup.rs);
        // phase 3 only adds the per-instance values to a file that exists.
        assert!(
            c.ok && c.detail.ends_with("created by phase 1 of the standup"),
            "{c:?}"
        );
        let unreadable = Check {
            name: "secrets:env-file".into(),
            ok: false,
            detail: ".envrc.local.d/secrets.env is mode 0644".into(),
            fix: Some("chmod 600".into()),
        };
        assert!(!lite_secrets_row(unreadable).ok);
        let other = Check {
            name: "secrets:posture".into(),
            ok: false,
            detail: "does not exist".into(),
            fix: None,
        };
        assert!(!lite_secrets_row(other).ok);
    }

    #[cfg(unix)]
    #[test]
    fn an_ansible_that_does_not_start_refuses_and_names_the_python_range() {
        let good = ansible_row(Ok(output(0, "ansible-playbook [core 2.20.11]\n  config file = None\n  python version = 3.14.10 (main) [Clang]\n", "")));
        assert!(
            good.ok
                && good.detail.contains("core 2.20.11")
                && good.detail.contains("Python 3.14.10"),
            "{good:?}"
        );
        let crash = ansible_row(Ok(output(1, "", "Traceback (most recent call last):\nAttributeError: module 'dataclasses' has no attribute '_is_type'\n")));
        assert!(!crash.ok && crash.detail.contains("_is_type"), "{crash:?}");
        assert!(
            crash.fix.as_deref().unwrap_or("").contains("python@3.14"),
            "{crash:?}"
        );
        let gone = ansible_row(Err(std::io::Error::from(std::io::ErrorKind::NotFound)));
        assert!(!gone.ok);
    }

    #[cfg(unix)]
    #[test]
    fn an_ansible_core_older_than_the_minimum_is_refused() {
        let row = |first: &str| {
            let text = format!("{first}\n  python version = 3.12.3 (main) [GCC]\n");
            ansible_row(Ok(output(0, &text, "[WARNING]: a warning on stderr\n")))
        };
        // Ubuntu 20.04, Ubuntu 22.04, Debian 12 and Ubuntu 24.04 packages, then pip.
        for old in [
            "ansible-playbook 2.9.6",
            "ansible-playbook 2.10.8",
            "ansible-playbook [core 2.14.18]",
            "ansible-playbook [core 2.16.3]",
            "ansible-playbook [core 2.18.20]",
        ] {
            let r = row(old);
            assert!(
                !r.ok
                    && r.detail.contains("GB-694")
                    && r.detail.contains(old)
                    && r.detail.contains("2.19"),
                "{r:?}"
            );
            assert!(
                r.fix
                    .as_deref()
                    .unwrap_or("")
                    .contains("ansible-core 2.20.11"),
                "{r:?}"
            );
        }
        for new in ["2.19.0", "2.19.0rc1", "2.20.11", "2.21.3", "3.0.0"] {
            assert!(row(&format!("ansible-playbook [core {new}]")).ok, "{new}");
        }
        for unreadable in [
            "",
            "ansible-playbook",
            "ansible-playbook [core devel]",
            "a wrapper 2.20.11",
        ] {
            let r = row(unreadable);
            assert!(
                !r.ok && r.detail.contains("GB-694") && r.detail.contains("no release can be read"),
                "{r:?}"
            );
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_peering_environment_needs_docker_compose_on_this_machine() {
        let good = compose_row(
            "zagros",
            &["hello-ally"],
            Ok(output(0, "Docker Compose version v2.29.1\n", "")),
        );
        assert!(
            good.ok && good.name == "env:zagros:docker-compose",
            "{good:?}"
        );
        assert!(
            good.detail.contains("Docker Compose version v2.29.1")
                && good.detail.contains("hello-ally"),
            "{good:?}"
        );
        let no_plugin = compose_row(
            "zagros",
            &["hello-ally"],
            Ok(output(
                1,
                "",
                "docker: 'compose' is not a docker command.\n",
            )),
        );
        assert!(
            !no_plugin.ok && no_plugin.detail.starts_with("GB-543 "),
            "{no_plugin:?}"
        );
        assert!(
            no_plugin
                .detail
                .contains("'compose' is not a docker command")
                && no_plugin.detail.contains("hello-ally"),
            "{no_plugin:?}"
        );
        assert!(
            no_plugin
                .fix
                .as_deref()
                .unwrap_or("")
                .contains("docker-compose-plugin"),
            "{no_plugin:?}"
        );
        let no_docker = compose_row(
            "zagros",
            &["hello-ally"],
            Err(std::io::Error::from(std::io::ErrorKind::NotFound)),
        );
        assert!(
            !no_docker.ok
                && no_docker.detail.starts_with("GB-543 ")
                && no_docker.detail.contains("no docker"),
            "{no_docker:?}"
        );
        let silent = compose_row("zagros", &["hello-ally"], Ok(output(0, "", "")));
        assert!(
            !silent.ok && silent.detail.starts_with("GB-543 "),
            "{silent:?}"
        );
    }

    #[test]
    fn the_image_token_row_never_refuses_and_needs_no_token() {
        let unset = image_token_row(false);
        assert!(
            unset.ok && unset.fix.is_none() && unset.detail.contains("public"),
            "{unset:?}"
        );
        let set = image_token_row(true);
        assert!(set.ok && set.fix.is_none());
    }

    #[test]
    fn live_rows_check_names_the_install_line_when_node_modules_is_absent() {
        let t = crate::testdir::path("gb-live-rows-");
        std::fs::create_dir_all(t.join("ops/goat-id-console/web/e2e")).unwrap();
        let c = live_rows_check(&t, true);
        assert!(!c.ok);
        assert!(c.detail.contains("has no node_modules"), "{}", c.detail);
        assert!(c
            .fix
            .as_deref()
            .unwrap_or("")
            .contains("npm ci && npx playwright install chromium"));
        let _ = std::fs::remove_dir_all(&t);
    }

    #[test]
    fn op_refs_check_names_the_incomplete_variable_and_the_way_around_it() {
        let env = vec![
            ("GOOD".to_string(), "op://vault/item/field".to_string()),
            (
                "OTHER_PROJECT_GCP".to_string(),
                "op://vault/incomplete-item".to_string(),
            ),
            ("PLAIN".to_string(), "not a ref".to_string()),
        ];
        let c = op_refs_check(env.into_iter());
        assert!(!c.ok);
        assert!(c.detail.contains("OTHER_PROJECT_GCP"), "{}", c.detail);
        assert!(!c.detail.contains("GOOD"));
        assert!(c
            .fix
            .as_deref()
            .unwrap_or("")
            .contains("env -u OTHER_PROJECT_GCP"));
        let clean = op_refs_check(vec![("GOOD".to_string(), "op://v/i/f".to_string())].into_iter());
        assert!(clean.ok);
    }

    fn cfg_with(envs: Vec<config::Environment>) -> config::Config {
        let base = config::load(
            &Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../ops/goatbuilder/fixtures/standup/goatbuilder.yaml"),
        )
        .unwrap();
        config::Config {
            environments: envs,
            ..base
        }
    }

    fn env_t(name: &str, transport: Option<&str>) -> config::Environment {
        config::Environment {
            transport: transport.map(str::to_string),
            ..env(name)
        }
    }

    /// goatlite.md §5 row 1: the AWS rows are skipped, as declared, under
    /// GOAT_AWS_MODE=none or when every environment is reached directly and no
    /// door is ssm; a default (undeclared) transport or any ssm keeps them.
    #[test]
    fn aws_rows_are_skipped_only_when_declared_or_when_nothing_reaches_aws() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        assert!(aws_rows_skipped(None, Some("none"))
            .unwrap()
            .contains("GOAT_AWS_MODE=none"));
        assert_eq!(aws_rows_skipped(None, None), None);
        let direct = cfg_with(vec![env_t("pasture", Some("direct"))]);
        assert!(aws_rows_skipped(Some(&direct), None)
            .unwrap()
            .contains("pasture"));
        assert!(
            aws_rows_skipped(Some(&direct), Some("aws-vault")).is_some(),
            "the mode only forces a skip, never a keep"
        );
        let mixed = cfg_with(vec![
            env_t("pasture", Some("direct")),
            env_t("zagros", Some("ssm")),
        ]);
        assert_eq!(aws_rows_skipped(Some(&mixed), None), None);
        let undeclared = cfg_with(vec![
            env_t("pasture", Some("direct")),
            env_t("zagros", None),
        ]);
        assert_eq!(
            aws_rows_skipped(Some(&undeclared), None),
            None,
            "an undeclared transport may still open an SSM door"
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
        assert_eq!(
            aws_rows_skipped(Some(&cfg_with(vec![site_ssm])), None),
            None,
            "a site's ssm keeps the rows"
        );
        // goat's own config declares no transports: its doctor keeps the AWS rows.
        let own = config::load(
            &Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/goatbuilder/goatbuilder.yaml"),
        )
        .unwrap();
        assert_eq!(aws_rows_skipped(Some(&own), None), None);
        // The skipped rows are rows, not silence, and never refuse.
        let rows = aws_vault_check(Path::new("."), Some("test reason"), false);
        assert!(
            rows.iter().any(|c| c.name == "tool:aws-vault"
                && c.ok
                && c.detail.contains("skipped: declared: test reason")),
            "{rows:?}"
        );
    }

    /// The fixture's four facts read back as every decision the preset made.
    #[test]
    fn the_lite_row_names_every_derived_decision() {
        let cfg = config::load(&Path::new(env!("CARGO_MANIFEST_DIR")).join(
            "../../ops/goatbuilder/fixtures/goatnet-from-scratch/00-goatlite/goatbuilder.yaml",
        ))
        .unwrap();
        let row = lite_summary(
            cfg.lite.as_ref().unwrap(),
            cfg.secrets.as_ref().map(|s| s.store.as_str()),
        );
        assert_eq!(row, "goatlite pasture: one box pasture-box.lan as ubuntu, administrator admin@example.org, zone pasture.lan, environment pasture (group pasture_hosts, site pasture, class core), disk encryption on, secrets store env-file, LAN only");
        let mut l = cfg.lite.unwrap();
        l.disk_encryption = Some(false);
        l.internet = Some(config::LiteInternet {
            zone: "pasture.example.org".into(),
            aws_profile: Some("pasture".into()),
            cloudflare_token_ref: None,
        });
        l.data_disk = Some("/dev/sda".into());
        l.ssh_pubkey = Some("~/.ssh/id_ed25519.pub".into());
        let row = lite_summary(&l, Some("sops"));
        assert!(row.contains("disk encryption off (declared exclusion) (data disk /dev/sda), ssh public key ~/.ssh/id_ed25519.pub") && row.contains("secrets store sops") && row.contains("internet zone pasture.example.org, aws profile pasture (declared"), "{row}");
    }

    /// goatlite.md §5 row 2: one variable name. GOAT_AWS_PROFILE wins; the old
    /// GOAT_AWS_VAULT_PROFILE still works and is named as deprecated; default usareur-af.
    #[test]
    fn the_aws_profile_is_read_from_one_name_with_the_old_one_deprecated() {
        let get = |vars: &'static [(&str, &str)]| {
            move |k: &str| {
                vars.iter()
                    .find(|(n, _)| *n == k)
                    .map(|(_, v)| v.to_string())
            }
        };
        assert_eq!(aws_profile(&get(&[]), None), ("default".to_string(), None));
        assert_eq!(
            aws_profile(&get(&[("GOAT_AWS_PROFILE", "pasture")]), None),
            ("pasture".to_string(), None)
        );
        assert_eq!(
            aws_profile(
                &get(&[
                    ("GOAT_AWS_PROFILE", "pasture"),
                    ("GOAT_AWS_VAULT_PROFILE", "old")
                ]),
                None
            ),
            ("pasture".to_string(), None)
        );
        let (p, note) = aws_profile(&get(&[("GOAT_AWS_VAULT_PROFILE", "old")]), None);
        assert_eq!(p, "old");
        assert!(note.unwrap().contains("deprecated"));
        assert_eq!(
            aws_profile(&get(&[("GOAT_AWS_PROFILE", "")]), None),
            ("default".to_string(), None),
            "empty is unset"
        );
    }
}
