//! Confirmation 2, phase 10: what our core will admit, approved by a person,
//! then done by the command.
//!
//! Everything our core will load is staged first, in
//! `<work>/admission/<run>/`, from bytes read once: the core's org fragment
//! with this partner's block merged in (one block per partner, replaced on a
//! re-run, every other line kept), the core configuration assembled from it
//! with `roles/goat-zenoh/files/acl-assemble.py` (when the deployment
//! assembles one), their CA certificate, and our core certificate and key.
//! The summary shows the fragment as rendered, region by region, the
//! certificates (every one their CA file holds, in the file's order, with its
//! role, subject, fingerprint and validity), and where each staged file goes.
//! Approval binds to a digest over every staged file, that certificate list, the fragment, the agreement digest, the plan hash
//! (in `deploy`) and the targets and restart route. A changed input is a
//! different digest, so an old approval never carries over to it.
//!
//! A goat-zenoh role core in per-uuid-slot-pool mode, with FED_CORE_ACL_ORG
//! unset, keeps no org fragment: the role renders its whole access control
//! from its declarations (config.json5.j2), each partner's rules from
//! `zenoh_sovereign_peerings`. There nothing is fetched, merged, assembled or
//! placed for a fragment. Before approval the role's dry run runs with the
//! staged `zenoh_sovereign_peerings` as extra variables, and its diff of the
//! core configuration is what the summary shows as the rules our core will
//! load (the agreement's fragment is shown as the agreed rules, not as what
//! the core loads); the approval digest covers that diff, and the dry run
//! after placing must change the configuration exactly as it did.
//!
//! On approval, in this order, stopping at the first failure:
//!   1. place the staged files where the deployment names, each written
//!      beside its target and renamed into place, keeping a backup per run in
//!      `<work>/admission/<run>/backup/`. The router reads its access control
//!      only when it restarts, so nothing is live yet;
//!   2. the core router's dry run (the deployment's play with `--check --diff`,
//!      or its own command);
//!   3. the committed slot list checked against the registry
//!      (`ops/scripts/sync-slot-anchors.py --check`), just before the restart;
//!   4. the restart, through the deployment's play or its own command.
//!
//! A failure in 1 to 3 puts the backups back and says whether every one went
//! back. After 4, the journal records the admission as placed, bound to the
//! digest of what was placed (the approval digest without the plan hash). A
//! later run whose admission has that digest, with every target byte for
//! byte what it would place (on a goat-zenoh role core, the fragment fetched
//! from the host as well), places nothing, restarts nothing and asks for no
//! approval: there is nothing to approve. A target changed by hand, or a
//! restart that failed, is admitted again. "Review in a pull request instead" (`pr` at the terminal, or
//! `--review-in-pr`) writes the summary to `<work>/admission/review.md` and
//! stops; the next run asks again, or takes `--approve-admission <digest>`.
//!
//! This runs only when asked for: `--approve-admission`, `--review-in-pr`,
//! or `--confirm` at a terminal. Otherwise phase 10 stops for the operator
//! exactly as before. It needs the agreement digest confirmed with the
//! partner (confirmation 1) for the agreement in place.
//!
//! Every path and command comes from the deployment's environment (one build
//! for every deployment): FED_CORE_ACL_ORG (the core's org fragment,
//! required: it is what every other vendor and partner is kept from), and
//! FED_CORE_ACL_SEED with FED_CORE_ACL_OUT when the core configuration is
//! assembled; FED_CORE_CERT and FED_CORE_KEY (on a goat-zenoh role core, where
//! the role reads the router leaf: federate/admit_leaf.rs); FED_CORE_PLAY (with
//! FED_CORE_GROUP) or FED_CORE_RESTART and FED_CORE_DRY_RUN, unless the core
//! is the goat-zenoh role's (federate/admit_role.rs: its own play, found from
//! its declarations); and
//! FED_SLOT_REGISTRY_DB or FED_SLOT_PG_SSH (or FED_SLOT_CHECK=skip). A
//! deployment that keeps no committed slot list (no
//! `group_vars/<env>_hosts/zenoh-lazy-storage.yml`, `FED_SLOT_ENV` naming
//! another environment) needs none of those: the check is NOT APPLICABLE, as
//! preflight judges it.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use super::confirm::{
    pem_fingerprints, pem_fingerprints_strict, pem_reencoded, sha256, Step, Verdict,
};
use super::prompt::{self, groups};
use super::run::{Paths, Surface};
use super::state::{digest, State};
use crate::Check;

const REGIONS: [&str; 4] = ["storages", "write-rules", "subjects", "policies"];
const HDR: &str = "##ACL-ORG-REGION ";

fn ok(name: &str, detail: impl Into<String>) -> Check {
    Check {
        name: name.into(),
        ok: true,
        detail: detail.into(),
        fix: None,
    }
}

fn fail(code: &str, detail: impl Into<String>, fix: impl Into<String>) -> Step {
    let d = format!("{code}: {}", detail.into());
    Step {
        rows: vec![Check {
            name: "failed".into(),
            ok: false,
            detail: d.clone(),
            fix: Some(fix.into()),
        }],
        verdict: Verdict::Fail(d),
    }
}

fn env(name: &str) -> Option<String> {
    crate::federate::runenv::var(name)
        .ok()
        .filter(|v| !v.trim().is_empty())
}

/// Lines before the first header, and each region's lines.
type Regions = (Vec<String>, BTreeMap<&'static str, Vec<String>>);

/// A fragment split into its regions.
fn regions(text: &str) -> Result<Regions, String> {
    let mut pre = Vec::new();
    let mut map: BTreeMap<&'static str, Vec<String>> =
        REGIONS.iter().map(|r| (*r, Vec::new())).collect();
    let mut cur: Option<&'static str> = None;
    for line in text.lines() {
        if let Some(name) = line.strip_prefix(HDR) {
            let name = name.trim();
            cur = Some(
                *REGIONS
                    .iter()
                    .find(|r| **r == name)
                    .ok_or_else(|| format!("unknown region '{name}'"))?,
            );
        } else if let Some(c) = cur {
            map.get_mut(c)
                .expect("every region is in the map")
                .push(line.to_string());
        } else {
            pre.push(line.to_string());
        }
    }
    Ok((pre, map))
}

fn begin(them: &str) -> String {
    format!("      // BEGIN peering {them} (goatbuilder federate)")
}
fn end(them: &str) -> String {
    format!("      // END peering {them}")
}

/// The core's org fragment with this partner's block in each region: any
/// earlier block for the same partner is replaced, every other line is kept.
/// A block that begins and never ends is refused, never guessed at.
pub fn merge_org(existing: &str, partner: &str, them: &str) -> Result<String, String> {
    let (pre, mut cur) = regions(existing)?;
    let (_, add) = regions(partner)?;
    let (b, e) = (begin(them), end(them));
    let mut out = String::new();
    for l in &pre {
        out.push_str(l);
        out.push('\n');
    }
    for r in REGIONS {
        let lines = cur.get_mut(r).expect("region");
        let mut kept = Vec::new();
        let mut inside = false;
        for l in lines.iter() {
            if l.trim() == b.trim() {
                if inside {
                    return Err(format!(
                        "region {r}: the block for {them} begins twice without ending"
                    ));
                }
                inside = true;
            } else if inside && l.trim() == e.trim() {
                inside = false;
            } else if !inside {
                kept.push(l.clone());
            }
        }
        if inside {
            return Err(format!(
                "region {r}: the block for {them} begins and never ends"
            ));
        }
        out.push_str(&format!("{HDR}{r}\n"));
        for l in kept {
            out.push_str(&l);
            out.push('\n');
        }
        if add[r].iter().any(|l| !l.trim().is_empty()) {
            out.push_str(&b);
            out.push('\n');
            for l in &add[r] {
                out.push_str(l);
                out.push('\n');
            }
            out.push_str(&e);
            out.push('\n');
        }
    }
    Ok(out)
}

fn sh_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', "'\\''"))
}

fn cert_line(p: &Path) -> String {
    let out = crate::federate::runenv::command("openssl")
        .args(["x509", "-noout", "-subject", "-enddate", "-in"])
        .arg(p)
        .output();
    match out {
        Ok(o) if o.status.success() => String::from_utf8_lossy(&o.stdout)
            .lines()
            .map(|l| l.replace("notAfter=", "valid until ").trim().to_string())
            .collect::<Vec<_>>()
            .join(", "),
        _ => std::fs::read(p)
            .map(|b| sha256(&b))
            .unwrap_or_else(|_| "absent".into()),
    }
}

enum Slot {
    Db(String),
    Pg(String),
    Skip,
    /// The deployment declares no lazy slot storage, so there is no slot list
    /// to check (the reason, as preflight words it).
    NotApplicable(String),
}

/// The committed slot list a deployment with lazy slot storage keeps, as
/// preflight finds it (preflight_live.py `slot_anchor_file`).
fn slot_anchor_file(repo: &Path, env_name: &str) -> PathBuf {
    repo.join("ops/ansible/group_vars")
        .join(format!("{}_hosts", env_name.replace('-', "_")))
        .join("zenoh-lazy-storage.yml")
}

/// The goat-zenoh role core admission restarts through, when the deployment
/// names no restart of its own (FED_CORE_PLAY and FED_CORE_RESTART unset): the
/// role group whose address is FED_CORE_GROUP's, else `<with>_core`'s. The
/// back-out decides the same way (backout.rs `driver_core`).
pub(super) fn role_core(
    repo: &Path,
    with: &str,
    var: impl Fn(&str) -> Option<String>,
) -> Result<Option<super::admit_role::RoleCore>, String> {
    let env = |k: &str| var(k).filter(|v| !v.trim().is_empty());
    if env("FED_CORE_PLAY").is_some() || env("FED_CORE_RESTART").is_some() {
        return Ok(None);
    }
    let core_group = env("FED_CORE_GROUP").unwrap_or_else(|| format!("{with}_core"));
    super::admit_role::find(repo, &core_group)
}

/// Where our core router's leaf goes: FED_CORE_CERT and FED_CORE_KEY, else,
/// on a goat-zenoh role core, where the role reads it (admit_leaf.rs
/// `router_leaf`). The one composition, for admission's `Core` and the
/// back-out's `role_leaf`, so the two never disagree.
pub(super) fn router_leaf_paths(
    repo: &Path,
    role: Option<&super::admit_role::RoleCore>,
    var: impl Fn(&str) -> Option<String>,
) -> (Option<PathBuf>, Option<PathBuf>) {
    let env = |k: &str| var(k).filter(|v| !v.trim().is_empty());
    let (cert, key) = match role {
        Some(r) => super::admit_leaf::router_leaf(repo, r),
        None => (None, None),
    };
    (
        env("FED_CORE_CERT")
            .map(PathBuf::from)
            .or(cert.map(|c| c.0)),
        env("FED_CORE_KEY").map(PathBuf::from).or(key.map(|k| k.0)),
    )
}

pub(super) struct Core {
    /// The org fragment as a file on this machine (FED_CORE_ACL_ORG); `None`
    /// on a goat-zenoh role core, whose fragment is read and placed on the core
    /// host at the role's goat_zenoh_acl_org_path, or which keeps none
    /// (per-uuid-slot-pool mode).
    pub(super) org: Option<PathBuf>,
    pub(super) seed: Option<PathBuf>,
    pub(super) out: Option<PathBuf>,
    pub(super) cert: Option<PathBuf>,
    pub(super) key: Option<PathBuf>,
    pub(super) play: Option<String>,
    pub(super) group: String,
    pub(super) restart: Option<String>,
    pub(super) dry_run: Option<String>,
    slot: Slot,
    /// The goat-zenoh role core, when the deployment names no route of its own
    /// (federate/admit_role.rs).
    role: Option<super::admit_role::RoleCore>,
}

impl Core {
    /// The deployment's settings, or the names of the ones missing (GB-194).
    fn from_env(
        repo: &Path,
        with: &str,
        env_name: &str,
        role: Option<super::admit_role::RoleCore>,
    ) -> Result<Core, Vec<&'static str>> {
        Core::from_vars(repo, with, env_name, role, env)
    }

    /// [`Core::from_env`], with each variable read through `var` (the
    /// back-out reads the same route the same way: backout.rs `driver_core`).
    pub(super) fn from_vars(
        repo: &Path,
        with: &str,
        env_name: &str,
        role: Option<super::admit_role::RoleCore>,
        var: impl Fn(&str) -> Option<String>,
    ) -> Result<Core, Vec<&'static str>> {
        let env = |k: &str| var(k).filter(|v| !v.trim().is_empty());
        let mut missing = Vec::new();
        let (org, seed, out) = (
            env("FED_CORE_ACL_ORG").map(PathBuf::from),
            env("FED_CORE_ACL_SEED").map(PathBuf::from),
            env("FED_CORE_ACL_OUT").map(PathBuf::from),
        );
        if org.is_none() && role.is_none() {
            missing.push("FED_CORE_ACL_ORG (our core's org fragment: every other vendor and partner is kept from it)");
        }
        if seed.is_some() != out.is_some() {
            missing.push("FED_CORE_ACL_SEED and FED_CORE_ACL_OUT together");
        }
        let (play, restart, dry_run) = (
            env("FED_CORE_PLAY"),
            env("FED_CORE_RESTART"),
            env("FED_CORE_DRY_RUN"),
        );
        if play.is_none() && restart.is_none() && role.is_none() {
            missing
                .push("FED_CORE_PLAY (the play that deploys our core router) or FED_CORE_RESTART");
        }
        if play.is_none() && restart.is_some() && dry_run.is_none() {
            missing.push("FED_CORE_DRY_RUN (a command, or skip) beside FED_CORE_RESTART");
        }
        let slot_env = env("FED_SLOT_ENV").unwrap_or_else(|| env_name.to_string());
        let slot = match (
            env("FED_SLOT_CHECK").as_deref(),
            env("FED_SLOT_REGISTRY_DB"),
            env("FED_SLOT_PG_SSH"),
        ) {
            (Some("skip"), _, _) => Slot::Skip,
            (_, Some(db), _) => Slot::Db(db),
            (_, None, Some(h)) => Slot::Pg(h),
            // No registry named: when the deployment keeps no slot list there
            // is nothing to check, exactly as preflight judges it.
            _ if !slot_anchor_file(repo, &slot_env).is_file() => Slot::NotApplicable(format!(
                "no {}: this deployment declares no lazy slot storage",
                slot_anchor_file(Path::new(""), &slot_env).display()
            )),
            _ => {
                missing.push("FED_SLOT_REGISTRY_DB or FED_SLOT_PG_SSH (or FED_SLOT_CHECK=skip)");
                Slot::Skip
            }
        };
        if !missing.is_empty() {
            return Err(missing);
        }
        // On a goat-zenoh role core the router leaf goes where the role
        // reads it (federate/admit_leaf.rs); FED_CORE_CERT/KEY override.
        let (cert, key) = router_leaf_paths(repo, role.as_ref(), &var);
        Ok(Core {
            org,
            seed,
            out,
            cert,
            key,
            play,
            group: env("FED_CORE_GROUP").unwrap_or_else(|| format!("{with}_core")),
            restart,
            dry_run,
            slot,
            role,
        })
    }

    pub(super) fn play_cmd(&self, repo: &Path, work: &Path, check: bool) -> Option<String> {
        let Some(play) = self.play.as_ref() else {
            return self.role.as_ref().map(|r| r.play_cmd(repo, check));
        };
        let aws = crate::settings::aws_profile(repo);
        // The per-peering inventory files too, as the driver's plays read
        // them: the core group may be in one of them (plan::per_peering_inventories).
        let inventories = super::plan::inventory_args(repo);
        Some(format!(
            "cd {} && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws {} -- ../scripts/ansible-preflight.sh {inventories} --limit {} -e fed_work={} {}{}",
            sh_quote(&repo.join("ops/ansible").display().to_string()),
            sh_quote(&aws),
            sh_quote(&self.group),
            sh_quote(&work.display().to_string()),
            sh_quote(play),
            if check { " --check --diff" } else { "" }
        ))
    }

    pub(super) fn route(&self) -> String {
        match (&self.play, &self.restart) {
            (Some(p), _) => format!("the play {p} on {}", self.group),
            (None, Some(c)) => format!("FED_CORE_RESTART ({c})"),
            (None, None) => self
                .role
                .as_ref()
                .map(|r| r.route())
                .unwrap_or_else(|| "nothing".into()),
        }
    }
}

fn bash(repo: &Path, cmd: &str) -> Result<(), i32> {
    // Their output goes to stderr: stdout carries the report (-o json).
    match crate::federate::runenv::command("bash")
        .args(["-euo", "pipefail", "-c", cmd])
        .current_dir(repo)
        .stdout(std::process::Stdio::from(std::io::stderr()))
        .status()
    {
        Ok(s) if s.success() => Ok(()),
        Ok(s) => Err(s.code().unwrap_or(1)),
        Err(_) => Err(127),
    }
}

/// [`bash`], with what the command prints kept and also passed to stderr.
fn capture(repo: &Path, cmd: &str) -> Result<String, i32> {
    use std::io::Write;
    match crate::federate::runenv::command("bash")
        .args(["-euo", "pipefail", "-c", cmd])
        .current_dir(repo)
        .stderr(std::process::Stdio::from(std::io::stderr()))
        .output()
    {
        Ok(o) => {
            let _ = std::io::stderr().write_all(&o.stdout);
            if o.status.success() {
                Ok(String::from_utf8_lossy(&o.stdout).into_owned())
            } else {
                Err(o.status.code().unwrap_or(1))
            }
        }
        Err(_) => Err(127),
    }
}

/// What admission reads from a slot-pool role core's dry run.
struct Rules {
    /// The role's goat_zenoh_config_path, as the core machine resolves it.
    cfg: String,
    /// What the dry run changes in it, by entry.
    changes: super::acl_entries::Changes,
    /// Every certificate CN the staged and the declared lists give, with
    /// its sovereign.
    cns: BTreeMap<String, String>,
    /// Whether the staged `zenoh_sovereign_peerings` differs from what the
    /// group declares now: then the dry run must change this partner's entries.
    list_changes: bool,
}

/// One read of a slot-pool role core's dry run: the live configuration
/// fetched from the core host (`<dir>/role-live-<tag>.json5`), the role's
/// dry run `cmd` (its diff of `cfg` kept in `<dir>/role-dry-run-<tag>.diff`),
/// and what it changes, by entry ([`super::acl_entries::changes`]). Refused
/// as well when it changes none of this partner's entries while the
/// admission changes the list. "No change" holds only when the staged list is
/// the declared one.
#[allow(clippy::too_many_arguments)]
fn read_rules(
    repo: &Path,
    r: &super::admit_role::RoleCore,
    cfg: &str,
    cmd: &str,
    them: &str,
    cns: &BTreeMap<String, String>,
    list_changes: bool,
    dir: &Path,
    tag: &str,
) -> Result<super::acl_entries::Changes, String> {
    let live = dir.join(format!("role-live-{tag}.json5"));
    let _ = std::fs::remove_file(&live);
    capture(repo, &r.fetch_cmd(repo, cfg, &live)).map_err(|rc| {
        format!("the live configuration {cfg} could not be read from the core host (exit {rc})")
    })?;
    let before = std::fs::read_to_string(&live).map_err(|e| {
        format!(
            "the live configuration fetched to {} cannot be read ({e})",
            live.display()
        )
    })?;
    let out = capture(repo, cmd).map_err(|rc| format!("the role's dry run failed (exit {rc})"))?;
    let diff = super::admit_role::render_diff(&out, cfg)?;
    let _ = std::fs::write(dir.join(format!("role-dry-run-{tag}.diff")), &diff);
    let c = super::acl_entries::changes(&before, &diff, them, cns)?;
    if c.partner_changed == 0 && list_changes {
        return Err(format!(
            "the dry run changes none of {them}'s entries in {cfg}, yet this admission changes {them}'s zenoh_sovereign_peerings entry, so what the core would load cannot be shown"
        ));
    }
    Ok(c)
}

/// On a slot-pool role core, the rules it will load: the role's dry run with
/// the staged peerings.yml's `zenoh_sovereign_peerings` as extra variables
/// (`<dir>/role-dry-run-vars.json`, that list alone) and Ansible's diff size
/// limit raised, read by entry ([`read_rules`]).
fn role_rules(
    repo: &Path,
    r: &super::admit_role::RoleCore,
    them: &str,
    plan: &[(String, Vec<u8>, PathBuf)],
    dir: &Path,
) -> Result<Rules, Step> {
    let cfg = r.resolved(repo, "goat_zenoh_config_path").map_err(|e| {
        fail(
            "GB-236",
            e,
            "declare goat_zenoh_config_path as a plain value for the core router",
        )
    })?;
    let staged_text = plan
        .iter()
        .find(|(n, _, _)| n == "peerings.yml")
        .map(|(_, b, _)| String::from_utf8_lossy(b).into_owned())
        .unwrap_or_default();
    let declared_text = std::fs::read_to_string(super::admit_role::peerings_file(repo, &r.group))
        .unwrap_or_default();
    for (text, which) in [(&staged_text, "staged"), (&declared_text, "declared")] {
        super::admit_role::check_peerings(text, them).map_err(|e| {
            fail(
                "GB-194",
                format!("the {which} zenoh_sovereign_peerings of [{}] cannot be admitted on a slot-pool core: {e}", r.group),
                "write every sovereign id as 2 to 16 of a-z, 0-9 and '-', and every CN with A-Z, a-z, 0-9, '.' and '-' only",
            )
        })?;
    }
    let list_of = |text: &str| {
        serde_yaml::from_str::<serde_yaml::Value>(text)
            .ok()
            .and_then(|d| d.get("zenoh_sovereign_peerings").cloned())
            .filter(|l| !l.is_null())
            .unwrap_or_else(|| serde_yaml::Value::Sequence(Vec::new()))
    };
    let list = list_of(&staged_text);
    let list_changes = list != list_of(&declared_text);
    let mut cns: BTreeMap<String, String> = BTreeMap::new();
    for (cn, s) in super::admit_role::peering_cns(&staged_text)
        .into_iter()
        .chain(super::admit_role::peering_cns(&declared_text))
    {
        if let Some(o) = cns.insert(cn.clone(), s.clone()).filter(|o| *o != s) {
            return Err(fail(
                "GB-194",
                format!(
                    "the CN {cn} is given to both {o} and {s} in zenoh_sovereign_peerings of [{}]",
                    r.group
                ),
                "give each sovereign its own CN",
            ));
        }
    }
    let vars = dir.join("role-dry-run-vars.json");
    let body = serde_json::to_vec_pretty(&serde_json::json!({ "zenoh_sovereign_peerings": list }))
        .map_err(|e| fail("GB-194", format!("the staged zenoh_sovereign_peerings cannot be written as extra variables ({e})"), "check the core router group's peerings.yml holds a plain list"))?;
    std::fs::create_dir_all(dir)
        .and_then(|_| write_private(&vars, &body, 0o600))
        .map_err(|e| {
            fail(
                "GB-194",
                format!("cannot write {}: {e}", vars.display()),
                "check the working folder is writable",
            )
        })?;
    let cmd = r.check_cmd_with_vars(repo, &vars);
    let changes = read_rules(repo, r, &cfg, &cmd, them, &cns, list_changes, dir, "approved").map_err(|why| {
        fail(
            "GB-195",
            format!("the core router's dry run before approval cannot be approved: {why}; nothing on the core changed"),
            format!("run it by hand to read why: {cmd}"),
        )
    })?;
    Ok(Rules {
        cfg,
        changes,
        cns,
        list_changes,
    })
}

/// On a slot-pool role core, the CA bundle the router loads at the restart
/// (`<goat_zenoh_tls_dir>/ca-root-cert.pem` as the core machine resolves it),
/// read from the core host.
struct Trust {
    /// The bundle's path on the core host.
    path: String,
    /// Its certificates, (fingerprint, subject), in its order.
    certs: Vec<(String, String)>,
    /// The compose file the restart uses, on the core host, and its digest.
    compose: String,
    compose_sha: String,
    compose_text: String,
    /// The router's container, as the compose file names it.
    container: String,
    /// The TLS folder and the configuration the router's mounts bind.
    tls: String,
    cfg: String,
}

impl Trust {
    /// The fingerprints, sorted: what the approval digest binds.
    fn bound(&self) -> String {
        let mut f: Vec<&str> = self.certs.iter().map(|(f, _)| f.as_str()).collect();
        f.sort();
        f.join("\n")
    }
}

/// The certificates of `remote` on the core host, fetched to `local`.
fn fetch_certs(
    repo: &Path,
    r: &super::admit_role::RoleCore,
    remote: &str,
    local: &Path,
) -> Result<Vec<(String, String)>, String> {
    let _ = std::fs::remove_file(local);
    capture(repo, &r.fetch_cmd(repo, remote, local))
        .map_err(|rc| format!("{remote} could not be read from the core host (exit {rc})"))?;
    let pem =
        std::fs::read(local).map_err(|e| format!("{} cannot be read ({e})", local.display()))?;
    super::admit_role::pem_certs(&pem).map_err(|e| format!("{remote} on the core host: {e}"))
}

/// Neither the configuration admission renders nor the TLS folder, nor
/// anything in that folder, is a symbolic link on the core host: Ansible
/// reads a link on the host, while the router resolves one inside its
/// container, where another mount can put another file at its target.
fn no_links(
    repo: &Path,
    r: &super::admit_role::RoleCore,
    cfg: &str,
    tls: &str,
) -> Result<(), String> {
    for p in [cfg, tls] {
        let out = capture(repo, &r.stat_cmd(repo, p))
            .map_err(|rc| format!("{p} could not be read on the core host (exit {rc})"))?;
        super::admit_role::not_a_link(&super::admit_role::module_result(&out)?, p)?;
    }
    let out = capture(repo, &r.links_cmd(repo, tls)).map_err(|rc| {
        format!("the symbolic links in {tls} on the core host could not be listed (exit {rc})")
    })?;
    super::admit_role::no_links_found(&super::admit_role::module_result(&out)?, tls)
}

/// The compose file on the core host, fetched to `local`, is the one
/// approved.
fn compose_held(
    repo: &Path,
    r: &super::admit_role::RoleCore,
    t: &Trust,
    local: &Path,
) -> Result<(), String> {
    let _ = std::fs::remove_file(local);
    capture(repo, &r.fetch_cmd(repo, &t.compose, local))
        .map_err(|rc| format!("it could not be read (exit {rc})"))?;
    let b =
        std::fs::read(local).map_err(|e| format!("{} cannot be read ({e})", local.display()))?;
    if sha256(&b) == t.compose_sha {
        Ok(())
    } else {
        Err(format!("it is {} now ({})", sha256(&b), local.display()))
    }
}

/// The router leaf goes where the role reads it on the core machine
/// (`zenoh_router_leaf_cert_path` and `_key_path` as `ansible-inventory --host`
/// resolves them, host_vars included): a leaf placed anywhere else would not
/// be the one the router loads.
fn role_leaf_check(
    repo: &Path,
    r: &super::admit_role::RoleCore,
    cert: Option<&Path>,
    key: Option<&Path>,
) -> Result<(), Step> {
    for (var, file, placed, env) in [
        (
            "zenoh_router_leaf_cert_path",
            "router-cert.pem",
            cert,
            "FED_CORE_CERT",
        ),
        (
            "zenoh_router_leaf_key_path",
            "router-key.pem",
            key,
            "FED_CORE_KEY",
        ),
    ] {
        let want = r.leaf_path(repo, var, file).map_err(|e| {
            fail(
                "GB-236",
                e,
                format!("declare {var} as a plain path for the core router's machine"),
            )
        })?;
        if placed != Some(want.as_path()) {
            return Err(fail(
                "GB-236",
                format!(
                    "our core router's goat-zenoh role declarations do not resolve (GB-236): admission would place the router leaf at {}, but the role reads it on [{}]'s machine at {} ({var} as ansible-inventory --host resolves it, host_vars included)",
                    placed.map(|p| p.display().to_string()).unwrap_or_else(|| "no path".into()),
                    r.group,
                    want.display()
                ),
                format!("declare {var} once, for the core router's machine, or set {env} to that path, then run this again"),
            ));
        }
    }
    Ok(())
}

/// Refuse a core whose inventory sets the variable only admission's restart
/// run passes, and one whose machine's variables cannot be read, so that
/// whether it is set is not known. Run first, before anything else reads
/// those variables.
fn role_restart_var_check(repo: &Path, r: &super::admit_role::RoleCore) -> Result<(), Step> {
    // Only admission's restart run asks for the restart: an inventory that
    // sets the variable would restart the router on every run of the play.
    let var = super::admit_role::ADMIT_RESTART_VAR;
    let vars = r
        .host(repo)
        .ok_or_else(|| {
            format!(
                "the core router's group [{}] does not hold one machine",
                r.group
            )
        })
        .and_then(|h| r.host_vars(repo, &h));
    match vars {
        Err(e) => Err(fail(
            "GB-236",
            format!("whether our core router's inventory sets {var} is not known: its machine's variables cannot be read ({e}); nothing on the core changed"),
            format!("make ansible-inventory --host read the core machine's variables, check {var} is not set in them, then run this admission again"),
        )),
        Ok(vars) if vars.contains_key(var) => Err(fail(
            "GB-236",
            format!("our core router's inventory sets {var} for [{}], which only admission's restart run passes; nothing on the core changed", r.group),
            format!("remove {var} from the inventory's group_vars and host_vars, then run this admission again"),
        )),
        Ok(_) => Ok(()),
    }
}

/// Read the CA bundle the router loads at the restart, and refuse a trust
/// root that `goat_zenoh_extra_ca_paths` names on the core but the bundle
/// does not hold yet: admission never delivers trust roots, and the role's
/// normal deploy appends them.
fn role_trust(
    repo: &Path,
    r: &super::admit_role::RoleCore,
    dir: &Path,
    rendered: &str,
    cfg: &str,
) -> Result<Trust, Step> {
    let tls = r.resolved(repo, "goat_zenoh_tls_dir").map_err(|e| {
        fail(
            "GB-236",
            e,
            "declare goat_zenoh_tls_dir as a plain value for the core router",
        )
    })?;
    let tls = tls.trim_end_matches('/').to_string();
    let path = format!("{tls}/ca-root-cert.pem");
    // The bundle is the one the render names, and the render names no other.
    let named = super::admit_role::rendered_root_ca(rendered).map_err(|e| {
        fail(
            "GB-195",
            format!("the core router's dry run before approval cannot be approved: {e}; nothing on the core changed"),
            "declare every trust root through the CA bundle the role delivers in a deploy of the core router, not in an endpoint or another key",
        )
    })?;
    if named != path {
        return Err(fail(
            "GB-195",
            format!("the core router's dry run before approval cannot be approved: the render makes the router load the CA bundle {named}, where the bundle the role delivers and admission binds is {path} (goat_zenoh_tls_dir); nothing on the core changed"),
            "render root_ca_certificate from goat_zenoh_tls_dir, as the role's template does",
        ));
    }
    // The compose file the restart's `docker compose up` uses: it decides
    // what the router mounts, so its configuration mount must be the file
    // admission renders and reads back, and its TLS mount the folder the
    // bundle and the leaf are in.
    let compose = r.resolved(repo, "goat_zenoh_compose_path").map_err(|e| {
        fail(
            "GB-236",
            e,
            "declare goat_zenoh_compose_path as a plain value for the core router",
        )
    })?;
    let local = dir.join("compose-approved.yml");
    let _ = std::fs::remove_file(&local);
    let read = capture(repo, &r.fetch_cmd(repo, &compose, &local))
        .map_err(|rc| format!("it could not be read from the core host (exit {rc})"))
        .and_then(|_| {
            std::fs::read(&local).map_err(|e| format!("{} cannot be read ({e})", local.display()))
        });
    let bytes = read.map_err(|e| {
        fail(
            "GB-195",
            format!(
                "the compose file {compose} the restart uses: {e}; nothing on the core changed"
            ),
            format!(
                "deploy the core router with its play ({}) first, then run this admission again",
                r.play
            ),
        )
    })?;
    let text = String::from_utf8_lossy(&bytes).into_owned();
    let mounts = super::admit_role::compose_mounts(&text).map_err(|e| {
        fail(
            "GB-195",
            format!("the compose file {compose} on [{}] cannot be read: {e}; nothing on the core changed", r.group),
            format!("deploy the core router with its play ({}) first, then run this admission again", r.play),
        )
    })?;
    // compose_mounts refuses paths Compose would clean, duplicate targets and
    // nested mounts, so a target names at most one mount; one is required.
    let src = |target: &str| match mounts
        .iter()
        .filter(|(_, t)| t == target)
        .collect::<Vec<_>>()[..]
    {
        [(s, _)] => Some(s.clone()),
        _ => None,
    };
    for (what, target, want) in [
        ("configuration", "/etc/zenoh/config.json5", cfg.to_string()),
        ("TLS folder", tls.as_str(), tls.clone()),
    ] {
        let got = src(target);
        if got.as_deref() != Some(want.as_str()) {
            return Err(fail(
                "GB-195",
                format!(
                    "the compose file {compose} on [{}], which the restart uses, mounts the router's {what} at {target} from {}, but admission renders, reads and binds {want}; the restart would load other files than the ones approved; nothing on the core changed",
                    r.group,
                    got.unwrap_or_else(|| format!(
                        "nowhere (its mounts: {})",
                        mounts.iter().map(|(s, d)| format!("{s}:{d}")).collect::<Vec<_>>().join(", ")
                    ))
                ),
                format!("deploy the core router with its play ({}) first, so the compose file is rendered from the declarations, then run this admission again", r.play),
            ));
        }
    }
    no_links(repo, r, cfg, &tls).map_err(|e| {
        fail(
            "GB-195",
            format!("the files our core router loads cannot be bound: {e}; the router resolves a link inside its container, so it may load another file than the one admission reads; nothing on the core changed"),
            format!("replace the link with the file it points to on [{}] (the role delivers regular files), then run this admission again", r.group),
        )
    })?;
    let stack = r.resolved(repo, "zenoh_stack").map_err(|e| {
        fail(
            "GB-236",
            e,
            "declare zenoh_stack as a plain value for the core router",
        )
    })?;
    let certs = fetch_certs(repo, r, &path, &dir.join("ca-bundle-approved.pem")).map_err(|e| {
        fail(
            "GB-195",
            format!("the CA bundle our core router loads cannot be read: {e}; nothing on the core changed"),
            format!("check {path} on [{}] holds the goatnet's CA certificates", r.group),
        )
    })?;
    let extra = r
        .resolved_list(repo, "goat_zenoh_extra_ca_paths")
        .map_err(|e| {
            fail(
                "GB-236",
                e,
                "declare goat_zenoh_extra_ca_paths as a list of plain paths",
            )
        })?;
    for (i, x) in extra.iter().enumerate() {
        let have = fetch_certs(repo, r, x, &dir.join(format!("extra-ca-{}.pem", i + 1))).map_err(|e| {
            fail(
                "GB-195",
                format!("a trust root goat_zenoh_extra_ca_paths names cannot be read: {e}; nothing on the core changed"),
                format!("deploy the core router with its play ({}) first, then run this admission again", r.play),
            )
        })?;
        if let Some((f, s)) = have
            .iter()
            .find(|(f, _)| !certs.iter().any(|(b, _)| b == f))
        {
            return Err(fail(
                "GB-195",
                format!(
                    "the trust root {f} ({s}) in {x}, which goat_zenoh_extra_ca_paths names on [{}], is not in the CA bundle {path} the router loads; admission never delivers trust roots, so it is not admitted with this partner; nothing on the core changed",
                    r.group
                ),
                format!("deploy the core router with its play ({}) first, which appends it to the bundle, then run this admission again", r.play),
            ));
        }
    }
    Ok(Trust {
        path,
        certs,
        compose,
        compose_sha: sha256(&bytes),
        compose_text: String::from_utf8_lossy(&bytes).into_owned(),
        container: format!("{stack}-router"),
        tls,
        cfg: cfg.to_string(),
    })
}

/// Write a file only its owner can read (a key, or a staged copy of one).
fn write_private(p: &Path, bytes: &[u8], mode: u32) -> std::io::Result<()> {
    use std::io::Write;
    #[cfg(unix)]
    use std::os::unix::fs::OpenOptionsExt;
    let _ = std::fs::remove_file(p);
    let mut o = std::fs::OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    o.mode(mode);
    o.open(p)?.write_all(bytes)
}

/// Write `bytes` beside `to` and rename it into place. The file keeps the
/// mode of what it replaces; a new key file is 0600.
fn write_in_place(to: &Path, bytes: &[u8]) -> std::io::Result<()> {
    if let Some(d) = to.parent() {
        std::fs::create_dir_all(d)?;
    }
    let tmp = to.with_file_name(format!(
        ".{}.goatbuilder-new",
        to.file_name()
            .map(|f| f.to_string_lossy().to_string())
            .unwrap_or_default()
    ));
    #[cfg(unix)]
    let mode = {
        use std::os::unix::fs::PermissionsExt;
        match std::fs::metadata(to) {
            Ok(m) => m.permissions().mode() & 0o7777,
            Err(_) if to.to_string_lossy().contains("key") => 0o600,
            Err(_) => 0o644,
        }
    };
    #[cfg(not(unix))]
    let mode = 0o644;
    write_private(&tmp, bytes, mode)?;
    std::fs::rename(&tmp, to)
}

/// One file [`publish`] placed: where, the backup of what was there (none
/// when nothing was), and the record it left beside the backups.
pub(super) type Placed = (PathBuf, Option<PathBuf>, PathBuf);

/// The second line of a `<n>-<file name>.target` record when admission
/// placed the file where nothing was (see [`publish`]).
pub(super) const ABSENT: &str = "absent";

/// Place `bytes` at `to`, keeping what was there in `backups` (in `dir`).
///
/// Every file placed leaves a record beside the backups,
/// `<n>-<file name>.target`: its first line is the path placed, and its
/// second is [`ABSENT`] when nothing was there, else the backup is
/// `<n>-<file name>`. The back-out puts a path back by the earliest record of
/// it (backout.rs `CoreLeaf::first_record`).
pub(super) fn publish(
    bytes: &[u8],
    to: &Path,
    backups: &mut Vec<Placed>,
    dir: &Path,
) -> std::io::Result<()> {
    std::fs::create_dir_all(dir)?;
    let name = format!(
        "{}-{}",
        backups.len(),
        to.file_name()
            .map(|f| f.to_string_lossy().to_string())
            .unwrap_or_default()
    );
    let record = dir.join(format!("{name}.target"));
    let kept = if to.exists() {
        let b = dir.join(&name);
        std::fs::copy(to, &b)?;
        std::fs::write(&record, format!("{}\n", to.display()))?;
        Some(b)
    } else {
        std::fs::write(&record, format!("{}\n{ABSENT}\n", to.display()))?;
        None
    };
    backups.push((to.to_path_buf(), kept, record));
    write_in_place(to, bytes)
}

/// Put every backup back; the files that could not be, by name. When every
/// one is put back, the run never took effect: its records and backups are
/// deleted, so a later back-out is not decided by them (backout.rs
/// `CoreLeaf::first_record`). When one is not, they stay, to copy by hand.
fn restore(backups: &[Placed]) -> Vec<String> {
    let mut failed = Vec::new();
    for (to, kept, _) in backups.iter().rev() {
        let r = match kept {
            Some(b) => std::fs::read(b).and_then(|bytes| write_in_place(to, &bytes)),
            None => std::fs::remove_file(to).or_else(|e| {
                if e.kind() == std::io::ErrorKind::NotFound {
                    Ok(())
                } else {
                    Err(e)
                }
            }),
        };
        if let Err(e) = r {
            failed.push(format!("{} ({e})", to.display()));
        }
    }
    if failed.is_empty() {
        for (to, kept, record) in backups {
            for f in kept.iter().chain(std::iter::once(record)) {
                if let Err(e) = std::fs::remove_file(f) {
                    if e.kind() != std::io::ErrorKind::NotFound {
                        failed.push(format!(
                            "the record of {} at {} ({e})",
                            to.display(),
                            f.display()
                        ));
                    }
                }
            }
        }
    }
    failed
}

pub(super) fn put_back(backups: &[Placed]) -> String {
    match restore(backups).as_slice() {
        [] => "every file placed is put back".into(),
        f => format!(
            "NOT every file could be put back: {}; the backups are in place to copy by hand",
            f.join(", ")
        ),
    }
}

/// What the person gives for confirmation 2: by flag, or at a terminal.
#[derive(Default, Clone)]
pub struct Admission {
    /// `--approve-admission <digest>`.
    pub approve: Option<String>,
    /// `--review-in-pr`.
    pub review_in_pr: bool,
    /// `--no-confirm`: phase 10 stops for the admission by hand.
    pub by_hand: bool,
}

/// Whether phase 10 admits by the command in this run. Only a deploy, which
/// executes an approved and rechecked plan, admits the edge by the command,
/// and it does unless `--no-confirm` asks for the admission by hand: without
/// a terminal and without `--approve-admission` it shows the summary and its
/// digest and refuses (GB-630), so the run says which value it lacks.
pub fn active(s: &Surface) -> bool {
    s.plan.is_some()
        && (s.admission.approve.is_some()
            || s.admission.review_in_pr
            || s.values.ask
            || !s.admission.by_hand)
}

fn stop(code: &str, detail: impl Into<String>, fix: impl Into<String>) -> Step {
    let d = format!("{code}: {}", detail.into());
    Step {
        rows: vec![
            Check {
                name: "stopped".into(),
                ok: true,
                detail: d.clone(),
                fix: Some(fix.into()),
            },
            ok(
                "note",
                "^ or admit by hand as before, then re-run with --from 11",
            ),
        ],
        verdict: Verdict::Stop(d),
    }
}

/// The fragment as rendered, region by region, for a person to read.
fn fragment_text(fragment: &str) -> String {
    let mut s = String::new();
    if let Ok((_, map)) = regions(fragment) {
        for r in REGIONS {
            let body: Vec<&String> = map[r].iter().filter(|l| !l.trim().is_empty()).collect();
            if body.is_empty() {
                continue;
            }
            s.push_str(&format!("    [{r}]\n"));
            for l in body {
                s.push_str(&format!("      {}\n", l.trim_end()));
            }
        }
    }
    s
}

/// The journal's record of an admission placed and restarted, bound to the
/// digest of what was placed (the approval digest without the plan).
const PLACED: &str = "admission-placed";

/// The CA fingerprints the agreement names for `party`: its current CA, then
/// on an agreement v2 the next CA it announces (ADR 1242). v1's grammar has
/// no next CA, so a member that says so in a v1 agreement is not read.
pub(super) fn their_ca_set(
    party: &serde_json::Value,
    agreement: &serde_json::Value,
) -> Vec<String> {
    let s = |v: &serde_json::Value, k: &str| v.get(k).and_then(|x| x.as_str()).map(String::from);
    let v2 = s(agreement, "spec").as_deref() == Some("federation-agreement/v2");
    std::iter::once(s(party, "ca_fingerprint").unwrap_or_default())
        .chain(s(party, "ca_fingerprint_next").filter(|_| v2))
        .collect()
}

/// Their CA file holds exactly one certificate per fingerprint in `set`, in
/// any order: every certificate in it is trusted on the partner-facing
/// listener, so one the agreement does not name is refused, not ignored.
pub(super) fn check_their_ca(pem: &[u8], set: &[String]) -> Result<(), String> {
    let got = pem_fingerprints_strict(pem)?;
    let mut seen: Vec<&String> = Vec::new();
    for f in &got {
        if seen.contains(&f) {
            return Err(format!("{f} is in it more than once"));
        }
        seen.push(f);
    }
    if let Some(f) = got.iter().find(|f| !set.contains(f)) {
        return Err(format!("it holds {f}, which the agreement does not name"));
    }
    if let Some(f) = set.iter().find(|f| !got.contains(f)) {
        return Err(format!("no certificate in it has {f}"));
    }
    Ok(())
}

/// One certificate of their CA file as the review names it, in the file's
/// order: its role in the agreement's set, subject, fingerprint, validity.
#[derive(Debug, Clone, PartialEq)]
pub(super) struct CaLine {
    pub role: &'static str,
    pub subject: String,
    pub fingerprint: String,
    pub validity: String,
}

/// Every certificate in `pem`, in the file's order, with its role in `set`
/// (the first is the current CA, the second the next).
pub(super) fn ca_list(pem: &[u8], set: &[String]) -> Vec<CaLine> {
    let text = String::from_utf8_lossy(pem);
    let mut blocks = Vec::new();
    let mut cur: Option<String> = None;
    for line in text.lines() {
        let l = line.trim();
        if l == "-----BEGIN CERTIFICATE-----" {
            cur = Some(format!("{l}\n"));
        } else if let Some(b) = cur.as_mut() {
            b.push_str(l);
            b.push('\n');
            if l == "-----END CERTIFICATE-----" {
                blocks.extend(cur.take());
            }
        }
    }
    blocks
        .iter()
        .map(|b| {
            let fingerprint = pem_fingerprints(b.as_bytes())
                .into_iter()
                .next()
                .unwrap_or_default();
            let role = match set.iter().position(|f| *f == fingerprint) {
                Some(0) => "current",
                Some(_) => "next",
                None => "not in the agreement",
            };
            let (subject, validity) = cert_facts(b.as_bytes());
            CaLine {
                role,
                subject,
                fingerprint,
                validity,
            }
        })
        .collect()
}

/// The subject and the validity of one PEM certificate, as openssl reads them.
fn cert_facts(pem: &[u8]) -> (String, String) {
    use std::io::Write;
    let child = crate::federate::runenv::command("openssl")
        .args([
            "x509",
            "-noout",
            "-subject",
            "-startdate",
            "-enddate",
            "-nameopt",
            "RFC2253",
        ])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::null())
        .spawn();
    let out = child.and_then(|mut c| {
        if let Some(mut i) = c.stdin.take() {
            i.write_all(pem)?;
        }
        c.wait_with_output()
    });
    let Some(o) = out.ok().filter(|o| o.status.success()) else {
        return ("not a readable certificate".into(), "unknown".into());
    };
    let text = String::from_utf8_lossy(&o.stdout).to_string();
    let get = |k: &str| {
        text.lines()
            .find_map(|l| l.strip_prefix(k))
            .map(|v| v.trim().to_string())
            .unwrap_or_default()
    };
    (
        get("subject="),
        format!(
            "valid from {} until {}",
            get("notBefore="),
            get("notAfter=")
        ),
    )
}

/// The certificate section of the summary: one line per certificate, in the
/// file's order.
pub(super) fn review_lines(list: &[CaLine]) -> String {
    list.iter()
        .enumerate()
        .map(|(n, l)| {
            format!(
                "    their CA {} of {}, {:<8} {}\n                     fingerprint {}\n                     {}\n",
                n + 1,
                list.len(),
                l.role,
                l.subject,
                groups(&l.fingerprint),
                l.validity
            )
        })
        .collect()
}

/// The digest of the list as reviewed: role, subject, fingerprint and
/// validity of each certificate, in the file's order.
pub(super) fn list_digest(list: &[CaLine]) -> String {
    let body: String = list
        .iter()
        .map(|l| {
            format!(
                "{}\t{}\t{}\t{}\n",
                l.role, l.subject, l.fingerprint, l.validity
            )
        })
        .collect();
    sha256(body.as_bytes())
}

/// The controller-side file the edge router trusts as the partner's CA
/// (goat_zenoh_edge_partner_ca_path in the edge group's vars), when the edge
/// group names one: admission writes their CA set there, and distrust removes a
/// distrusted CA from it. None when the role installs the CA itself
/// (goat_zenoh_edge_install_certs) and no path is named.
pub(crate) fn edge_partner_ca_path(repo: &Path, edge_group: &str) -> Option<PathBuf> {
    super::preflight::group_var(repo, edge_group, "goat_zenoh_edge_partner_ca_path")
        .filter(|v| !v.trim().is_empty() && !v.contains("{{"))
        .map(PathBuf::from)
}

/// Phase 10 by the command: stage what our core will load, show it, take the
/// approval bound to its digest, then place, dry-run, check slots, restart.
/// An admission already placed and restarted, byte for byte, is not done
/// again (item 1b of docs/design/federation-key-rotation.md §7).
#[allow(clippy::too_many_arguments)]
pub fn admit(
    repo: &Path,
    paths: &Paths,
    with: &str,
    env_name: &str,
    edge_group: &str,
    s: &mut Surface,
    st: &mut State,
    run: &str,
) -> Step {
    let again = s
        .again
        .clone()
        .unwrap_or_else(|| format!("goatbuilder federate {with} --from 10"));
    let by_hand = format!(
        "run it again with --no-confirm so phase 10 stops, admit by hand, then: {again} --from 11"
    );
    let read_json = |p: &Path| {
        std::fs::read(p)
            .ok()
            .and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok())
    };
    let Some(us) = read_json(&paths.ours).and_then(|v| {
        v.get("sovereign_id")
            .and_then(|x| x.as_str())
            .map(String::from)
    }) else {
        return fail(
            "GB-194",
            format!("our half is not at {}", paths.ours.display()),
            "run phase 3 again: goatbuilder federate <partner> --from 3",
        );
    };
    let Ok(ag_bytes) = std::fs::read(&paths.agreement) else {
        return fail(
            "GB-194",
            format!("no agreement at {}", paths.agreement.display()),
            "run phase 6 again",
        );
    };
    let ag: serde_json::Value = serde_json::from_slice(&ag_bytes).unwrap_or_default();
    let agreement_digest = sha256(&ag_bytes);
    let party = ag.get("parties").and_then(|p| p.as_array()).and_then(|ps| {
        ps.iter()
            .find(|p| p.get("sovereign_id").and_then(|x| x.as_str()) != Some(us.as_str()))
            .cloned()
    });
    let Some(party) = party else {
        return fail(
            "GB-194",
            format!("{} names no party besides {us}", paths.agreement.display()),
            "run phase 6 again",
        );
    };
    let them = party
        .get("sovereign_id")
        .and_then(|x| x.as_str())
        .unwrap_or_default()
        .to_string();
    if them.is_empty()
        || !them
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
    {
        return fail(
            "GB-194",
            format!(
                "{} names the other party with an id that is not plain",
                paths.agreement.display()
            ),
            "run phase 6 again",
        );
    }
    if env_name.is_empty() {
        return fail(
            "GB-194",
            format!("no environment is declared for peering '{with}'"),
            "pass --env, or declare the peering's environment in goatbuilder.yaml peerings:",
        );
    }
    let agreed_fp = party
        .get("ca_fingerprint")
        .and_then(|x| x.as_str())
        .unwrap_or_default()
        .to_string();
    let frag_path = paths
        .applied
        .join(format!("ops/federation/acl/{them}-fragment.json5"));
    let Ok(fragment) = std::fs::read_to_string(&frag_path) else {
        return fail(
            "GB-194",
            format!("no access-control fragment at {}", frag_path.display()),
            "run phase 9 again",
        );
    };
    // Their CA set: one certificate per fingerprint the agreement names for
    // them, the current CA and on v2 the next CA (ADR 1242).
    let their_ca = std::fs::read(&paths.their_ca).unwrap_or_default();
    let set = their_ca_set(&party, &ag);
    if set.first().is_none_or(|f| f.is_empty() || *f != agreed_fp) {
        return fail(
            "GB-194",
            format!(
                "{} names no CA fingerprint for {them}",
                paths.agreement.display()
            ),
            "run phase 6 again",
        );
    }
    match super::confirm::distrusted_in(paths, &set) {
        Ok(None) => {}
        Ok(Some(f)) => {
            return fail(
                "GB-319",
                format!("{} names {f} for {them}, a CA this peering distrusted; it is never trusted again, and nothing was placed", paths.agreement.display()),
                "do not admit the edge; ask the partner for a set without it, and run from phase 5 again",
            )
        }
        Err(e) => return fail("GB-319", format!("{e}; nothing was placed"), "make the CA rotation record readable (FED_CA_ROTATION_RECORD), then deploy again"),
    }
    if let Err(e) = check_their_ca(&their_ca, &set) {
        return fail(
            "GB-194",
            format!("{} must hold exactly one certificate per CA the agreement names for {them} ({}): {e}", paths.their_ca.display(), set.join(", ")),
            "do not admit the edge; ask the partner which CAs their package names, and place exactly those certificates",
        );
    }
    // What is placed for the edge, digested and reviewed is the certificates the
    // check read, in standard form.
    let their_ca = match pem_reencoded(&their_ca) {
        Ok(p) => p,
        Err(e) => {
            return fail(
                "GB-194",
                format!("{}: {e}", paths.their_ca.display()),
                "do not admit the edge; ask the partner which CA is current",
            )
        }
    };
    let role = match role_core(repo, with, env) {
        Ok(r) => r,
        Err(e) => return fail("GB-236", e, "declare what it names, or set FED_CORE_PLAY or FED_CORE_RESTART, make a new plan, and deploy again"),
    };
    let core = match Core::from_env(repo, with, env_name, role) {
        Ok(c) => c,
        Err(missing) => {
            return fail(
                "GB-194",
                format!(
                    "the deployment does not say how to admit the edge on our core: set {}",
                    missing.join("; ")
                ),
                by_hand,
            )
        }
    };

    // Stage everything the core will load, from bytes read once.
    let dir = paths.work.join("admission").join(run);
    let staged = dir.join("staged");
    // On a goat-zenoh role core in per-uuid-slot-pool mode (FED_CORE_ACL_ORG
    // unset), the role renders the whole access control from its own
    // declarations (config.json5.j2), the partner's rules from
    // zenoh_sovereign_peerings: there is no org fragment to fetch, merge,
    // assemble or place, and the role's dry run shows the rules it admits.
    // The mode as the core machines resolve it; when their variables cannot
    // be read, the run says so (`inventory`) and the group's files decide.
    let (role_mode, inventory_note) = core
        .role
        .as_ref()
        .map(|r| r.mode(repo))
        .unwrap_or((false, None));
    let slot_pool = core.org.is_none() && role_mode;
    if let (true, Some(r)) = (slot_pool, &core.role) {
        if core.seed.is_some() || core.out.is_some() {
            return fail(
                "GB-194",
                format!("FED_CORE_ACL_SEED or FED_CORE_ACL_OUT is set, but [{}] runs the goat-zenoh role in per-uuid-slot-pool mode, which renders the whole core configuration from the role and keeps no org fragment to assemble", r.group),
                "unset FED_CORE_ACL_SEED and FED_CORE_ACL_OUT",
            );
        }
        // Counted as Ansible lists the group: host ranges and child groups;
        // never from the inventory file's own lines.
        let machines = match r.inventory_hosts(repo) {
            Ok(h) => h.len(),
            Err(e) => return fail(
                "GB-236",
                format!("our core router's goat-zenoh role declarations do not resolve (GB-236): the machines of [{}] in {} could not be listed ({e}), and admission counts them only as Ansible lists them", r.group, r.inventory),
                format!("make ansible-inventory list the core router's inventory; run it by hand to read why: cd ops/ansible && ansible-inventory -i {} --playbook-dir . --list", r.inventory),
            ),
        };
        if machines != 1 {
            return fail("GB-236", format!("our core router's goat-zenoh role declarations do not resolve (GB-236): [{}] in {} holds {machines} machines, and admission shows and checks one machine's dry run", r.group, r.inventory), "keep one machine in the core router's group");
        }
    }
    // On a goat-zenoh role core the fragment lives on the core host, at the
    // role's goat_zenoh_acl_org_path: fetched here, merged, and placed back.
    let remote = match (&core.org, &core.role) {
        (Some(_), _) => None,
        (None, Some(_)) if slot_pool => None,
        (None, Some(r)) => match r.role_value(repo, "goat_zenoh_acl_org_path") {
            Ok(p) if r.machines == 1 => Some((r.clone(), p)),
            Ok(_) => return fail("GB-236", format!("our core router's goat-zenoh role declarations do not resolve (GB-236): [{}] in {} holds {} machines, and admission places one org fragment", r.group, r.inventory, r.machines), "keep one machine in the core router's group, or set FED_CORE_ACL_ORG"),
            Err(e) => return fail("GB-236", e, "declare it in the core router's group_vars, or set FED_CORE_ACL_ORG"),
        },
        (None, None) => unreachable!("from_env asks for FED_CORE_ACL_ORG without a role core"),
    };
    let fetched = dir.join("fetched").join("acl-org-fragment.json5");
    // The core's org fragment with this partner's block merged in; none on a
    // slot-pool role core.
    let merged: Option<String> = if slot_pool {
        None
    } else {
        let read = match (&core.org, &remote) {
            (Some(org), _) => std::fs::read_to_string(org).map_err(|e| {
                format!(
                    "cannot read our core's org fragment {} ({e})",
                    org.display()
                )
            }),
            (None, Some((r, path))) => {
                let _ = std::fs::create_dir_all(fetched.parent().unwrap_or(&dir));
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700));
                }
                let _ = std::fs::remove_file(&fetched);
                let cmd = r.fetch_cmd(repo, path, &fetched);
                match bash(repo, &cmd) {
                    Ok(()) => std::fs::read_to_string(&fetched).map_err(|e| {
                        format!(
                            "the org fragment fetched from {path} on [{}] is not readable ({e})",
                            r.group
                        )
                    }),
                    Err(rc) => Err(format!(
                        "cannot read our core's org fragment {path} on [{}] (exit {rc}): {cmd}",
                        r.group
                    )),
                }
            }
            (None, None) => unreachable!(),
        };
        let existing = match read {
            Ok(t) => t,
            Err(e) => {
                return fail(
                    "GB-194",
                    e,
                    "check FED_CORE_ACL_ORG, or the core router's goat_zenoh_acl_org_path, names the org fragment our core is assembled from",
                )
            }
        };
        match merge_org(&existing, &fragment, &them) {
            Ok(m) => Some(m),
            Err(e) => return fail("GB-194", format!("the fragment does not merge into the core's org fragment: {e}"), "check both files carry only the four ##ACL-ORG-REGION headers and whole BEGIN/END blocks"),
        }
    };
    let core_pem = paths.pki.join("core.pem");
    let core_cert = std::fs::read(&core_pem).unwrap_or_default();
    let core_key = core
        .key
        .as_ref()
        .map(|_| std::fs::read(paths.pki.join("core-key.pem")).unwrap_or_default());
    // A certificate or key that is to be placed must be there and look like
    // one: an empty file placed at the core's key path would take it down.
    let pem_has =
        |b: &[u8], what: &str| String::from_utf8_lossy(b).contains(&format!("-----BEGIN {what}"));
    if core.cert.is_some() && !pem_has(&core_cert, "CERTIFICATE") {
        return fail(
            "GB-194",
            format!(
                "{} is missing or is not a PEM certificate, and FED_CORE_CERT says to place it",
                core_pem.display()
            ),
            "run phase 8 again (it mints our core certificate when FED_CORE_SAN is set)",
        );
    }
    if let Some(k) = &core_key {
        if !pem_has(k, "") || !String::from_utf8_lossy(k).contains("PRIVATE KEY") {
            return fail(
                "GB-194",
                format!(
                    "{} is missing or is not a PEM private key, and FED_CORE_KEY says to place it",
                    paths.pki.join("core-key.pem").display()
                ),
                "run phase 8 again",
            );
        }
    }
    // Where their CA goes for the edge router: the controller-side file the
    // edge role copies (goat_zenoh_edge_partner_ca_path), unless the role
    // installs it from <work>/theirs-ca.pem itself (goat_zenoh_edge_install_certs,
    // read as allocate and phase 12 read it: the edge group, else peering_edges,
    // else all).
    let edge_ca = edge_partner_ca_path(repo, edge_group);
    let role_installs = super::peering_files::installs_certs(repo, edge_group);
    if edge_ca.is_none() && !role_installs {
        return fail(
            "GB-194",
            format!("nothing says where their CA goes for the edge router: set goat_zenoh_edge_partner_ca_path in group_vars/{edge_group}/, or goat_zenoh_edge_install_certs: true in group_vars/{edge_group}/, group_vars/peering_edges/ or group_vars/all/"),
            "declare it, make a new plan, and deploy again",
        );
    }
    let mut plan: Vec<(String, Vec<u8>, PathBuf)> = core
        .org
        .iter()
        .zip(merged.iter())
        .map(|(org, merged)| {
            (
                "acl-org-fragment.json5".to_string(),
                merged.clone().into_bytes(),
                org.clone(),
            )
        })
        .collect();
    // The staging folder and its files are the owner's only: a key is staged.
    let write_staged = |name: &str, bytes: &[u8]| {
        std::fs::create_dir_all(&staged)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700))?;
        }
        write_private(&staged.join(name), bytes, 0o600)
    };
    if let Some(merged) = &merged {
        if let Err(e) = write_staged("acl-org-fragment.json5", merged.as_bytes()) {
            return fail(
                "GB-194",
                format!("cannot stage in {}: {e}", staged.display()),
                "check the working folder is writable",
            );
        }
    }
    if let (Some(seed), Some(out), false) = (&core.seed, &core.out, slot_pool) {
        let cfg = staged.join("core-config.json5");
        let assembled = crate::federate::runenv::command("python3")
            .arg(repo.join("ops/ansible/roles/goat-zenoh/files/acl-assemble.py"))
            .args(["assemble", "--seed"])
            .arg(seed)
            .arg("--org")
            .arg(staged.join("acl-org-fragment.json5"))
            .arg("--out")
            .arg(&cfg)
            .stdout(std::process::Stdio::from(std::io::stderr()))
            .status();
        let bytes = std::fs::read(&cfg).unwrap_or_default();
        if !assembled.map(|x| x.success()).unwrap_or(false) || bytes.is_empty() {
            return fail(
                "GB-194",
                format!(
                    "acl-assemble.py could not assemble the core configuration from {}",
                    seed.display()
                ),
                "run acl-assemble.py assemble by hand with the same files to see why",
            );
        }
        plan.push(("core-config.json5".into(), bytes, out.clone()));
    }
    if let Some(c) = &core.cert {
        plan.push(("core.pem".into(), core_cert.clone(), c.clone()));
    }
    if let (Some(k), Some(bytes)) = (&core.key, &core_key) {
        plan.push(("core-key.pem".into(), bytes.clone(), k.clone()));
    }
    if let Some(ca) = &edge_ca {
        plan.push(("partner-ca.pem".into(), their_ca.clone(), ca.clone()));
    }
    // On a goat-zenoh role core, the core admits the partner in the role's own
    // declarations too: its zenoh_sovereign_peerings entry, from the fragment.
    if let Some(r) = &core.role {
        // The partner's edge leaf, as the agreement names it.
        let agreed = party.get("peering_cn").and_then(|x| x.as_str());
        let entry = super::admit_role::fragment_cn(&fragment, agreed)
            .map_err(|e| format!("{e} (GB-237)"))
            .and_then(|cn| {
                super::admit_role::fragment_entry(&fragment, &them, &cn)
                    .map_err(|e| format!("{e} (GB-237)"))
            })
            .and_then(|entry| super::admit_role::merge_peerings(repo, &r.group, &them, &entry));
        match entry {
            Ok(text) => plan.push((
                "peerings.yml".into(),
                text.into_bytes(),
                super::admit_role::peerings_file(repo, &r.group),
            )),
            Err(e) => {
                return fail(
                    "GB-237",
                    e,
                    "fix what it names, make a new plan, and deploy again",
                )
            }
        }
    }
    // The key is placed from memory and never written to the staging folder.
    for (name, bytes, _) in plan.iter().filter(|(n, _, _)| n != "core-key.pem") {
        if let Err(e) = write_staged(name, bytes) {
            return fail(
                "GB-194",
                format!("cannot stage {name}: {e}"),
                "check the working folder is writable",
            );
        }
    }
    let plan_hash = s.plan.as_ref().map(|p| p.hash.clone()).unwrap_or_default();
    let targets: String = plan
        .iter()
        .map(|(n, _, to)| format!("{n} -> {}\n", to.display()))
        .collect::<String>()
        + &remote
            .as_ref()
            .map(|(r, p)| format!("acl-org-fragment.json5 -> {p} on [{}]\n", r.group))
            .unwrap_or_default()
        + &core.route();
    let mut parts: Vec<(String, Vec<u8>)> = plan
        .iter()
        .map(|(n, b, _)| (format!("staged:{n}"), b.clone()))
        .collect();
    parts.push(("fragment".into(), fragment.clone().into_bytes()));
    parts.push(("partner-ca".into(), their_ca.clone()));
    // The certificates as the summary names them: the approval binds to this
    // list, so a file holding anything else, or the same set in another order,
    // is not what was approved.
    let their_list = ca_list(&their_ca, &set);
    parts.push((
        "partner-ca-list".into(),
        list_digest(&their_list).into_bytes(),
    ));
    parts.push(("agreement".into(), agreement_digest.clone().into_bytes()));
    parts.push(("plan".into(), plan_hash.clone().into_bytes()));
    parts.push(("targets".into(), targets.into_bytes()));
    let refs: Vec<(&str, &[u8])> = parts
        .iter()
        .map(|(l, b)| (l.as_str(), b.as_slice()))
        .collect();
    // What is placed, without the plan it came from: a new plan of the same
    // admission places the same bytes in the same places.
    let placed_refs: Vec<(&str, &[u8])> =
        refs.iter().filter(|(l, _)| *l != "plan").copied().collect();
    let placed = super::state::digest(&placed_refs);
    // Already in place (item 1b): the admission placed and restarted under
    // this digest, and every file on the core byte for byte what it would
    // place. Nothing is placed and nothing restarted, so a run that only
    // passes through phase 10 (a partner's --from 5 after our new package,
    // a new plan of the same peering) leaves our core router running.
    let same = |to: &Path, bytes: &[u8]| std::fs::read(to).is_ok_and(|b| b == bytes);
    // An admission whose restart was owed to phase 12 and never checked there
    // (the run stopped between them) is not done: it runs again.
    if st
        .confirmed(PLACED, 10, &placed)
        .is_some_and(|c| c.how != RESTART_OWED_HOW)
        && plan.iter().all(|(_, bytes, to)| same(to, bytes))
        && remote
            .as_ref()
            .is_none_or(|_| same(&fetched, merged.as_deref().unwrap_or_default().as_bytes()))
    {
        return Step {
            rows: vec![ok(
                "unchanged",
                format!("the admission placed and restarted as {placed} is on our core byte for byte: nothing placed, nothing restarted"),
            )],
            verdict: Verdict::Continue,
        };
    }

    // On a slot-pool role core what the core loads is what the role renders,
    // and the agreement's fragment is not it: the role's dry run, with this
    // admission's zenoh_sovereign_peerings given as extra variables, before
    // anything is placed. Its diff of the core configuration is the rules
    // shown and approved, and the dry run after placing must show the same.
    let rules: Option<Rules> = match (&core.role, slot_pool) {
        (Some(r), true) => {
            if let Err(f) = role_restart_var_check(repo, r) {
                return f;
            }
            if let Err(f) = role_leaf_check(repo, r, core.cert.as_deref(), core.key.as_deref()) {
                return f;
            }
            match role_rules(repo, r, &them, &plan, &dir) {
                Ok(x) => Some(x),
                Err(f) => return f,
            }
        }
        _ => None,
    };
    // The CA bundle the router loads at the restart, bound by the approval.
    let trust: Option<Trust> = match (&core.role, &rules) {
        (Some(r), Some(rl)) => match role_trust(repo, r, &dir, &rl.changes.after, &rl.cfg) {
            Ok(t) => Some(t),
            Err(f) => return f,
        },
        _ => None,
    };
    // The approval binds the partner's entries and, by their digest, every
    // other change the restart applies (a fresh render's churn, slots the
    // portal assigned): another set of other changes needs another approval.
    let other_sha = rules
        .as_ref()
        .map(|rl| sha256(rl.changes.other_text().as_bytes()));
    if let (Some(r), Some(o)) = (&rules, &other_sha) {
        parts.push(("role-dry-run".into(), r.changes.bound.clone().into_bytes()));
        parts.push(("role-other-changes".into(), o.clone().into_bytes()));
    }
    if let Some(t) = &trust {
        parts.push(("ca-bundle".into(), t.bound().into_bytes()));
        parts.push(("compose".into(), t.compose_sha.clone().into_bytes()));
    }
    let refs: Vec<(&str, &[u8])> = parts
        .iter()
        .map(|(l, b)| (l.as_str(), b.as_slice()))
        .collect();
    let digest = digest(&refs);

    // The summary a person approves.
    let mut sum = match (&rules, &core.role) {
        (Some(rl), Some(r)) => {
            let indent = |s: &str| s.lines().map(|l| format!("    {l}\n")).collect::<String>();
            let others: String = rl
                .changes
                .other
                .iter()
                .map(|l| {
                    let mut f = l.splitn(3, '\t');
                    let (k, st) = (f.next().unwrap_or(""), f.next().unwrap_or(""));
                    format!("    {k} ({st})\n")
                })
                .collect();
            let entries: String = rl
                .changes
                .bound
                .lines()
                .map(|l| {
                    let mut f = l.splitn(3, '\t');
                    let (k, st, v) = (f.next().unwrap_or(""), f.next().unwrap_or(""), f.next().unwrap_or(""));
                    format!("    {k} ({st}): {v}\n")
                })
                .collect();
            format!(
                "What our core will admit for {them}\n\n  The access-control rules our core will load for {them}. [{}] runs the goat-zenoh role in\n  {} mode: the role renders the whole access control from its declarations,\n  this partner's rules from its zenoh_sovereign_peerings entry (peerings.yml below), and\n  keeps no org fragment. The role's dry run with that entry changes {} of {them}'s entries\n  (its own rules, subjects, policies and stores, read by id and CN; the rules its policies\n  name; subjects that name no certificate CN, which match every certificate, and what their\n  policies link; and the access-control settings) in {}. The whole diff:\n{}\n  {them}'s entries as {} will hold them (bound by the approval):\n{}\n  Other changes in {}: {} entry(ies), applied by this restart, not this partner's\n  ({}, part of the approval digest: other changes than these need another approval;\n  checked again after placing and after the restart):\n{}\n  The agreement's access-control fragment (the rules agreed with the partner; this core\n  does not load it, it loads the rules above):\n{}",
                r.group,
                super::admit_role::SLOT_POOL,
                rl.changes.partner_changed,
                rl.cfg,
                if rl.changes.hunks.is_empty() {
                    format!("    (no change: {} already holds these rules)\n", rl.cfg)
                } else {
                    indent(&rl.changes.hunks.concat())
                },
                rl.cfg,
                entries,
                rl.cfg,
                rl.changes.other.len(),
                sha256(rl.changes.other_text().as_bytes()),
                others,
                fragment_text(&fragment)
            )
        }
        _ => format!("What our core will admit for {them}\n\n  The access-control fragment, as rendered from the agreement:\n{}", fragment_text(&fragment)),
    };
    if let (Some(t), Some(r)) = (&trust, &core.role) {
        sum.push_str(&format!(
            "\n  The CA bundle our core loads at the restart, {} on [{}] (bound by the approval;\n  admission never delivers trust roots, and the bundle must be the same just before and\n  after the restart):\n",
            t.path, r.group
        ));
        for (f, s) in &t.certs {
            sum.push_str(&format!("    {f}  {s}\n"));
        }
        sum.push_str(&format!(
            "\n  The compose file the restart uses, {} on [{}] (bound by the approval; it mounts\n  the configuration admission places at /etc/zenoh/config.json5 and the TLS folder\n  of the CA bundle above, with no other mount inside either; the same just before\n  and after the restart): {}\n",
            t.compose, r.group, t.compose_sha
        ));
        for l in t.compose_text.lines() {
            sum.push_str(&format!("    | {l}\n"));
        }
    }
    sum.push_str(&format!(
        "\n  Certificates, every one their CA file holds, in the file's order:\n{}    our core         {}\n\n  Staged in {} (compare each with what is in place before approving):\n",
        review_lines(&their_list),
        cert_line(&core_pem),
        staged.display()
    ));
    for (n, _, to) in &plan {
        sum.push_str(&format!("    {n}  ->  {}\n", to.display()));
    }
    if let Some((r, p)) = &remote {
        sum.push_str(&format!(
            "    acl-org-fragment.json5  ->  {p} on [{}] in {} (what is there now: {})\n",
            r.group,
            r.inventory,
            fetched.display()
        ));
    }
    sum.push_str(&format!("  Then: dry run, slot-list check, restart through {}.\n\n  Agreement digest:  {agreement_digest}\n", core.route()));
    if !plan_hash.is_empty() {
        sum.push_str(&format!("  Plan:              {plan_hash}\n"));
    }
    sum.push_str(&format!("  Approval digest:   {digest}\n"));
    // Shown for reading; the approval digest covers it.
    if let Some(sha) = &other_sha {
        sum.push_str(&format!("  Other changes:     {sha}\n"));
    }

    if let Some(n) = &inventory_note {
        sum.push_str(&format!("\n  Note: {n}.\n"));
    }

    // The decision.
    let terminal = s.asker().interactive();
    let interactive = s.values.ask && terminal;
    // Without a terminal the next run needs --yes as well (GB-008).
    let approve_cmd = format!(
        "{again} --approve-admission {digest}{}",
        if terminal { "" } else { " --yes" }
    );
    let write_review = |sum: &str| -> PathBuf {
        let file = paths.work.join("admission/review.md");
        let _ = std::fs::write(
            &file,
            format!("{sum}\nTo approve after review:\n\n    {approve_cmd}\n"),
        );
        file
    };
    let review = |sum: &str| -> Step {
        let file = write_review(sum);
        stop(
            "GB-197",
            format!(
                "admission written for review to {}; nothing on the core changed",
                file.display()
            ),
            format!(
                "open a pull request with {} and {}, and after it is approved run: {approve_cmd}",
                file.display(),
                staged.display()
            ),
        )
    };
    // Confirmation 1 has to be done for the agreement in place: the command
    // that does it, with this run's scope and the digest itself.
    let phase6_cmd = super::confirm::agreement_command(
        with,
        Some(env_name),
        edge_group,
        &paths.work,
        &agreement_digest,
        !terminal,
    );
    let unconfirmed = || {
        fail(
            "GB-194",
            format!("the agreement digest {agreement_digest} has not been confirmed with the partner, so the edge is not admitted"),
            format!("read the digest to the partner and compare it with theirs, then run: {phase6_cmd}"),
        )
    };
    // Without a terminal and without an approval, the run says first which
    // value it lacks for the step before admission: the agreement digest.
    if st.confirmed("agreement", 6, &agreement_digest).is_none()
        && s.admission.approve.is_none()
        && !s.admission.review_in_pr
        && !interactive
    {
        let mut step = unconfirmed();
        step.rows.insert(0, ok("admission", sum));
        return step;
    }
    let how = match s.admission.approve.clone() {
        Some(v) if prompt::same_value(&v, &digest) => "flag",
        Some(v) => {
            return fail(
                "GB-194",
                format!("--approve-admission {v} is not the digest of what would be admitted now ({digest}); something changed since it was approved"),
                "read the summary again (run the same command without --approve-admission: it shows the summary and the digest), then approve the digest it shows",
            )
        }
        None if s.admission.review_in_pr => return review(&sum),
        None if interactive => {
            s.asker().say(&format!("\n{sum}"));
            let a = s.asker().ask("Type yes to approve and restart our core router, pr to review in a pull request instead, or press Enter to stop:");
            match a.as_deref().map(str::to_ascii_lowercase).as_deref() {
                Some("yes") => "terminal",
                Some("pr") => return review(&sum),
                _ => return stop("GB-197", "the admission was not approved; nothing on the core changed", format!("when you are ready, run: {again}")),
            }
        }
        // No terminal and no --approve-admission: the value the run lacks is
        // the digest, so the run shows the summary, keeps it for review, and
        // refuses naming the digest and the command that carries on.
        None => {
            let file = write_review(&sum);
            let mut step = fail(
                "GB-630",
                format!("no terminal to ask and no --approve-admission: phase 10 needs the admission approved by its digest, {digest}; the summary above is also in {}; nothing on the core changed", file.display()),
                format!("read the summary, then run: {approve_cmd}"),
            );
            step.rows.insert(0, ok("admission", sum));
            return step;
        }
    };

    // Confirmation 1 has to be done for the agreement in place.
    if st.confirmed("agreement", 6, &agreement_digest).is_none() {
        return unconfirmed();
    }
    st.confirm(
        run,
        10,
        "admission",
        how,
        &digest,
        BTreeMap::from([
            ("partner".to_string(), them.clone()),
            ("plan".to_string(), plan_hash.clone()),
        ]),
    );
    let mut rows: Vec<Check> = inventory_note
        .iter()
        .map(|n| ok("inventory", n.clone()))
        .collect();
    rows.extend(vec![ok(
        "confirm",
        format!("admission approved ({how}): {digest}"),
    )]);

    // The plan is read again and its inputs compared right before anything
    // is placed: approval at a terminal can wait.
    if let Some(p) = &s.plan {
        if let Err(e) = super::deploy::inputs_hold(p) {
            return fail(
                "GB-188",
                format!("{e:#}"),
                "make a new plan from what is there now, approve its hash, and deploy again",
            );
        }
    }
    // 1. place the staged bytes, with backups for this run
    let mut backups = Vec::new();
    let bdir = dir.join("backup");
    for (n, bytes, to) in &plan {
        if let Err(e) = publish(bytes, to, &mut backups, &bdir) {
            let back = put_back(&backups);
            return fail(
                "GB-194",
                format!("cannot place {n} at {}: {e}; {back}", to.display()),
                "check the path is writable by this user",
            );
        }
    }
    // The fragment on a role core's host, after the local files; what was
    // there is the copy fetched before the summary, kept with the backups.
    if let Some((r, p)) = &remote {
        let kept = bdir.join("remote-acl-org-fragment.json5");
        if let Err(e) = std::fs::create_dir_all(&bdir).and_then(|_| std::fs::copy(&fetched, &kept))
        {
            let back = put_back(&backups);
            return fail(
                "GB-194",
                format!(
                    "cannot keep the fetched org fragment in {} ({e}); {back}",
                    bdir.display()
                ),
                "check the working folder is writable",
            );
        }
        let cmd = r.place_cmd(repo, &staged.join("acl-org-fragment.json5"), p);
        if let Err(rc) = bash(repo, &cmd) {
            let back = put_back(&backups);
            return fail(
                "GB-194",
                format!(
                    "cannot place the org fragment at {p} on [{}] (exit {rc}); {back}",
                    r.group
                ),
                format!("run it by hand to read why: {cmd}"),
            );
        }
    }
    // Put back the local backups and, on a role core, the fetched fragment.
    let back_all = |backups: &[Placed]| -> String {
        let local = put_back(backups);
        match &remote {
            None => local,
            Some((r, p)) => match bash(repo, &r.place_cmd(repo, &bdir.join("remote-acl-org-fragment.json5"), p)) {
                Ok(()) => format!("{local}; the org fragment at {p} on [{}] is put back", r.group),
                Err(rc) => format!("{local}; the org fragment at {p} on [{}] could NOT be put back (exit {rc}): copy {} there by hand", r.group, bdir.join("remote-acl-org-fragment.json5").display()),
            },
        }
    };
    rows.push(ok(
        "publish",
        format!(
            "{} files placed; backups in {}",
            plan.len() + usize::from(remote.is_some()),
            bdir.display()
        ),
    ));
    // 2. dry run
    let dry = match (
        core.play_cmd(repo, &paths.work, true),
        core.dry_run.as_deref(),
    ) {
        (Some(cmd), _) => Some(cmd),
        (None, Some("skip")) => None,
        (None, Some(cmd)) => Some(cmd.to_string()),
        (None, None) => None,
    };
    // What the core must hold after the restart: the render the dry run
    // after placing read (the approved one until then).
    let mut placed_after = rules
        .as_ref()
        .map(|rl| rl.changes.after.clone())
        .unwrap_or_default();
    match dry {
        // A slot-pool role core: the dry run now, with the entry placed, must
        // change the core configuration exactly as the one approved did.
        Some(_) if rules.is_some() => {
            let rl = rules.as_ref().expect("checked");
            let cfg = &rl.cfg;
            let r = core.role.as_ref().expect("a slot-pool core is a role core");
            let cmd = r.check_cmd_full_diff(repo);
            let placed = read_rules(
                repo,
                r,
                cfg,
                &cmd,
                &them,
                &rl.cns,
                rl.list_changes,
                &dir,
                "placed",
            );
            if let Ok(c) = &placed {
                placed_after = c.after.clone();
            }
            let why = match placed {
                Err(why) => Some(why),
                // The two parts of the approval digest the dry run gives:
                // the partner's entries and the other changes' digest.
                Ok(c) if c.bound != rl.changes.bound || Some(sha256(c.other_text().as_bytes())) != other_sha => Some(format!(
                    "it changes {cfg} otherwise than the dry run that was approved ({}: {them}'s entries {}, other changes {} then and {} now; {} and {})",
                    "the approval digest covers both",
                    if c.bound == rl.changes.bound { "the same" } else { "differ" },
                    other_sha.as_deref().unwrap_or(""),
                    sha256(c.other_text().as_bytes()),
                    dir.join("role-dry-run-approved.diff").display(),
                    dir.join("role-dry-run-placed.diff").display()
                )),
                Ok(_) => None,
            };
            if let Some(why) = why {
                let back = back_all(&backups);
                return fail(
                    "GB-195",
                    format!("the core router's dry run with the admission placed: {why}; {back}"),
                    format!("compare the two, then run it again to read and approve what the role renders now: {again}"),
                );
            }
            rows.push(ok(
                "dry-run",
                format!("the core router's dry run passed, changing {cfg} exactly as approved"),
            ));
        }
        Some(cmd) => {
            if let Err(rc) = bash(repo, &cmd) {
                let back = back_all(&backups);
                return fail(
                    "GB-195",
                    format!("the core router's dry run failed (exit {rc}); {back}"),
                    format!("run it by hand to read why: {cmd}"),
                );
            }
            rows.push(ok("dry-run", "the core router's dry run passed"));
        }
        None => rows.push(ok(
            "dry-run",
            "SKIP: FED_CORE_DRY_RUN=skip, so no dry run ran",
        )),
    }
    // 3. slot list against the registry, just before the restart
    let script = repo.join("ops/scripts/sync-slot-anchors.py");
    let slot = match &core.slot {
        Slot::Skip | Slot::NotApplicable(_) => None,
        Slot::Db(db) => Some(vec![
            "--env".to_string(),
            env_name.to_string(),
            "--check".into(),
            "--db".into(),
            db.clone(),
        ]),
        Slot::Pg(h) => Some(vec![
            "--env".to_string(),
            env_name.to_string(),
            "--check".into(),
            "--registry-store".into(),
            "postgres".into(),
            "--pg-ssh".into(),
            h.clone(),
        ]),
    };
    match slot {
        Some(args) => {
            let rc = crate::federate::runenv::command("python3")
                .arg(&script)
                .args(&args)
                .current_dir(repo)
                .stdout(std::process::Stdio::from(std::io::stderr()))
                .status()
                .map(|s| s.code().unwrap_or(2))
                .unwrap_or(2);
            if rc != 0 {
                let back = back_all(&backups);
                let fix = format!("python3 {} {}   (writes the list; commit it, deploy the core, then run this again)", script.display(), args.iter().filter(|a| *a != "--check").cloned().collect::<Vec<_>>().join(" "));
                return if rc == 1 {
                    fail("GB-195", format!("the committed slot list differs from the registry; restarting now would drop or add stores; {back}"), fix)
                } else {
                    fail("GB-195", format!("the slot registry could not be read (exit {rc}); {back}"), "check FED_SLOT_REGISTRY_DB or FED_SLOT_PG_SSH names a registry this machine can read")
                };
            }
            rows.push(ok("slots", "the committed slot list matches the registry"));
        }
        None => rows.push(ok(
            "slots",
            match &core.slot {
                Slot::NotApplicable(why) => format!("NOT APPLICABLE: {why}"),
                _ => "SKIP: FED_SLOT_CHECK=skip, so the slot list was not checked".into(),
            },
        )),
    }
    // 4. restart. On a slot-pool role core the live configuration must still
    // be the one the dry run after placing read.
    if let (Some(rl), Some(r)) = (&rules, &core.role) {
        let now = dir.join("role-live-restart.json5");
        let _ = std::fs::remove_file(&now);
        let read = capture(repo, &r.fetch_cmd(repo, &rl.cfg, &now))
            .ok()
            .and_then(|_| std::fs::read(&now).ok());
        if read.is_none() || read != std::fs::read(dir.join("role-live-placed.json5")).ok() {
            let back = back_all(&backups);
            return fail(
                "GB-195",
                format!(
                    "the live configuration {} on the core host is not the one the dry run after placing read ({} and {}); {back}",
                    rl.cfg,
                    dir.join("role-live-placed.json5").display(),
                    now.display()
                ),
                format!("run it again to read and approve what the role renders now: {again}"),
            );
        }
    }
    if let (Some(t), Some(r)) = (&trust, &core.role) {
        if let Err(e) = no_links(repo, r, &t.cfg, &t.tls) {
            let back = back_all(&backups);
            return fail(
                "GB-195",
                format!("the files our core router loads cannot be bound: {e}; the router resolves a link inside its container, so it may load another file than the one approved; {back}"),
                format!("replace the link with the file it points to, then run it again: {again}"),
            );
        }
        let now = dir.join("ca-bundle-restart.pem");
        match fetch_certs(repo, r, &t.path, &now) {
            Ok(c) if c == t.certs => {}
            got => {
                let back = back_all(&backups);
                return fail(
                    "GB-195",
                    format!(
                        "the CA bundle {} on the core host is not the one approved ({}): {}; {back}",
                        t.path,
                        dir.join("ca-bundle-approved.pem").display(),
                        match got {
                            Ok(_) => format!("it holds other certificates now ({})", now.display()),
                            Err(e) => e,
                        }
                    ),
                    format!("find what changed it, then run it again to read and approve the bundle there now: {again}"),
                );
            }
        }
        if let Err(why) = compose_held(repo, r, t, &dir.join("compose-restart.yml")) {
            let back = back_all(&backups);
            return fail(
                "GB-195",
                format!("the compose file {} on the core host, which the restart uses, is not the one approved ({}): {why}; {back}", t.compose, dir.join("compose-approved.yml").display()),
                format!("find what changed it, then run it again to read and approve the compose file there now: {again}"),
            );
        }
    }
    // The router container before the restart (none is fine: the restart
    // creates it), so the one after can be told apart.
    let before = match (&trust, &core.role) {
        (Some(t), Some(r)) => capture(repo, &r.inspect_cmd(repo, &t.container))
            .ok()
            .and_then(|o| super::admit_role::docker_state(&o).ok()),
        _ => None,
    };
    // A slot-pool role core restarts through the role's admission subset only.
    // When this run goes on through phase 12 as one driver, the restart is
    // owed to phase 12's joint restart, so the core's new leaf and its edge's
    // new trust load in the same moment and a CA stage stops the flow once.
    let owe = s.owe_core_restart
        && trust.is_some()
        && matches!((&rules, &core.role, &core.play), (Some(_), Some(_), None));
    let restart = match (&rules, &core.role, &core.play) {
        (Some(_), Some(r), None) if owe => Some(r.admit_owe_cmd(repo)),
        (Some(_), Some(r), None) => Some(r.admit_restart_cmd(repo)),
        _ => core.play_cmd(repo, &paths.work, false),
    }
    .or_else(|| core.restart.clone())
    .unwrap_or_default();
    // With the restart owed, the journal carries what phase 12's check reads
    // (owed_core_from_journal): the router's inspect and its state before.
    let mut owed_values: BTreeMap<String, String> = BTreeMap::new();
    let ran = if trust.is_some() {
        capture(repo, &restart)
    } else {
        bash(repo, &restart).map(|_| String::new())
    };
    let ran = match ran {
        Ok(o) => o,
        Err(rc) => {
            return fail(
                "GB-196",
                format!("the core restart failed (exit {rc}); the new access control is in place but may not be loaded; what was there before is in {}", bdir.display()),
                format!("read the play or command output, fix the cause, then run: {again} --approve-admission <the digest it shows>"),
            );
        }
    };
    rows.push(ok(
        "restart",
        if owe {
            format!("our core router's restart is owed to phase 12, which restarts it beside the edge and the republisher; placed through {}", core.route())
        } else {
            format!("our core router restarted through {}", core.route())
        },
    ));
    // On a slot-pool role core the router must have come up: the role's wait
    // for it passed, and its container is a new one, running.
    if let (Some(t), Some(r)) = (&trust, &core.role) {
        // The restart's run re-renders for real: a task outside the render,
        // the leaf and the restart (the compose file) must not have changed.
        if let Err(tasks) = super::admit_role::restart_changes(&ran) {
            return fail(
                "GB-196",
                format!("our core router restarted, but in the restart's own run {tasks} changed the core host, which the approval does not cover; the restart has happened and nothing was put back"),
                format!("read the restart's output for what {tasks} changed on [{}], find what changed it after approval, then run: {again}", r.group),
            );
        }
        if owe {
            owed_values.extend([
                ("inspect".to_string(), r.inspect_cmd(repo, &t.container)),
                ("container".to_string(), t.container.clone()),
                (
                    "before_id".to_string(),
                    before.as_ref().map(|b| b.0.clone()).unwrap_or_default(),
                ),
                (
                    "before_started".to_string(),
                    before.as_ref().map(|b| b.1.clone()).unwrap_or_default(),
                ),
            ]);
        }
        let waited = super::admit_role::wait_passed(&ran, &r.host(repo).unwrap_or_default());
        let after = capture(repo, &r.inspect_cmd(repo, &t.container))
            .map_err(|rc| format!("docker inspect {} failed (exit {rc})", t.container))
            .and_then(|o| super::admit_role::docker_state(&o));
        let why = if owe {
            None
        } else {
            match (&after, waited.as_ref().err()) {
                (Err(e), _) => Some(format!("its container {} cannot be read: {e}", t.container)),
                (Ok((id, _, _)), _) if before.as_ref().is_some_and(|b| &b.0 == id) => {
                    Some(format!(
                "its container {} was not recreated by the restart (still {id}, started {})",
                t.container,
                before.as_ref().map(|b| b.1.as_str()).unwrap_or("")
            ))
                }
                (Ok((id, started, false)), _) => Some(format!(
                    "its new container {} ({id}, started {started}) is not running",
                    t.container
                )),
                (Ok(_), Some(e)) => Some(format!(
                    "the role's wait for it did not pass in the restart's run: {e}"
                )),
                (Ok(_), None) => None,
            }
        };
        if let Some(why) = why {
            return fail(
                "GB-196",
                format!("our core router did not come up on what was approved: {why}; the access control is placed and nothing was put back"),
                format!("read the router's state on [{}] (docker ps, docker logs {}), fix the cause, then run: {again}", r.group, t.container),
            );
        }
        if let (Ok((id, started, _)), false) = (&after, owe) {
            rows.push(ok(
                "router",
                format!("the router container {} is a new one ({id}, started {started}), running, and the role's wait for it passed", t.container),
            ));
        }
    }
    // On a slot-pool role core, read what the router now holds.
    if let (Some(rl), Some(r)) = (&rules, &core.role) {
        let live = dir.join("role-live-after.json5");
        let _ = std::fs::remove_file(&live);
        let held = capture(repo, &r.fetch_cmd(repo, &rl.cfg, &live))
            .map_err(|rc| format!("it could not be read from the core host (exit {rc})"))
            .and_then(|_| {
                std::fs::read_to_string(&live)
                    .map_err(|e| format!("{} cannot be read ({e})", live.display()))
            })
            .and_then(|text| {
                super::acl_entries::held(&text, &placed_after, &rl.cns).map_err(|e| {
                    format!("{e} differ from the render approved and read after placing")
                })
            });
        if let Err(why) = held {
            return fail(
                "GB-196",
                format!(
                    "our core router restarted, but the core does not hold what was approved: in {} on the core host, {why} ({}); the restart has happened and nothing was put back",
                    rl.cfg,
                    live.display()
                ),
                format!("compare {} with the approved dry run in {}, find what changed the core, then run: {again}", live.display(), dir.display()),
            );
        }
        rows.push(ok(
            "live",
            format!("after the restart the core holds the render approved and read after placing, every entry, read from {} on the core host", rl.cfg),
        ));
    }
    if let (Some(t), Some(r)) = (&trust, &core.role) {
        let now = dir.join("ca-bundle-after.pem");
        match fetch_certs(repo, r, &t.path, &now) {
            Ok(c) if c == t.certs => rows.push(ok(
                "trust",
                format!(
                    "after the restart the CA bundle {} holds the {} certificate(s) approved",
                    t.path,
                    c.len()
                ),
            )),
            got => {
                return fail(
                    "GB-196",
                    format!(
                        "our core router restarted, but the CA bundle {} it loads is not the one approved ({}): {}; the restart has happened and nothing was put back",
                        t.path,
                        dir.join("ca-bundle-approved.pem").display(),
                        match got {
                            Ok(_) => format!("it holds other certificates now ({})", now.display()),
                            Err(e) => e,
                        }
                    ),
                    format!("find what changed the bundle on the core, then run: {again}"),
                );
            }
        }
    }
    if let (Some(t), Some(r)) = (&trust, &core.role) {
        if let Err(why) = compose_held(repo, r, t, &dir.join("compose-after.yml")) {
            return fail(
                "GB-196",
                format!("our core router restarted, but the compose file {} it was started from is not the one approved ({}): {why}; the restart has happened and nothing was put back", t.compose, dir.join("compose-approved.yml").display()),
                format!("find what changed the compose file on the core, then run: {again}"),
            );
        }
        rows.push(ok(
            "compose",
            format!(
                "the compose file {} is the one approved ({})",
                t.compose, t.compose_sha
            ),
        ));
    }
    // Placed and restarted: a later run with the same bytes changes nothing.
    st.confirm(
        run,
        10,
        PLACED,
        if owe { RESTART_OWED_HOW } else { "restarted" },
        &placed,
        {
            let mut v = owed_values;
            v.insert("partner".to_string(), them.clone());
            v
        },
    );
    Step {
        rows,
        verdict: Verdict::Continue,
    }
}

/// The core router whose restart admission owed to phase 12: how to read it,
/// and its container as it was before the admission.
#[derive(Clone, Debug)]
pub struct OwedCore {
    inspect: String,
    container: String,
    before: Option<(String, String, bool)>,
    placed: String,
    partner: String,
}

/// The journal's word for an admission placed with its restart owed to phase
/// 12: not done until phase 12's check passes ([`owed_core_done`]).
pub const RESTART_OWED_HOW: &str = "placed, restart owed to phase 12";

/// The core router whose restart an admission owed and no phase 12 has
/// checked yet, from the journal: a run that stopped between admission and
/// phase 12 leaves it there, and the next run's phase 12 checks it.
pub fn owed_core_from_journal(st: &State) -> Option<OwedCore> {
    let c = st
        .confirmations
        .iter()
        .find(|c| c.kind == PLACED && c.phase == 10 && c.how == RESTART_OWED_HOW)?;
    let v = |k: &str| c.values.get(k).cloned().unwrap_or_default();
    let before = (!v("before_id").is_empty()).then(|| (v("before_id"), v("before_started"), true));
    Some(OwedCore {
        inspect: v("inspect"),
        container: v("container"),
        before,
        placed: c.bound_to.clone(),
        partner: v("partner"),
    })
}

/// Phase 12's check passed: the admission is placed and restarted.
pub fn owed_core_done(st: &mut State, run: &str, o: &OwedCore) {
    st.confirm(
        run,
        10,
        PLACED,
        "restarted",
        &o.placed,
        BTreeMap::from([("partner".to_string(), o.partner.clone())]),
    );
}

/// An owed restart has happened: the router runs, started at another time
/// than before the admission (a `docker compose restart` keeps the container),
/// or as a new container.
fn owed_restart_seen(
    before: Option<&(String, String, bool)>,
    after: &(String, String, bool),
) -> Result<(), String> {
    let (id, started, running) = after;
    if !running {
        return Err(format!(
            "its container ({id}, started {started}) is not running"
        ));
    }
    match before {
        Some((b_id, b_started, _)) if b_id == id && b_started == started => Err(format!(
            "its container was not restarted (still {id}, started {started})"
        )),
        _ => Ok(()),
    }
}

/// After phase 12: the core router whose restart admission owed was restarted
/// by phase 12's joint restart and runs.
pub fn owed_core_check(repo: &Path, o: &OwedCore) -> Check {
    let after = capture(repo, &o.inspect)
        .map_err(|rc| format!("docker inspect {} failed (exit {rc})", o.container))
        .and_then(|out| super::admit_role::docker_state(&out));
    match after.and_then(|a| owed_restart_seen(o.before.as_ref(), &a).map(|_| a)) {
        Ok((id, started, _)) => ok(
            "router",
            format!("phase 12 restarted the core router admission owed: {} ({id}, started {started}) is running", o.container),
        ),
        Err(why) => Check {
            name: "router".into(),
            ok: false,
            detail: format!("GB-196: the core router whose restart admission owed to phase 12 did not come up: {why}"),
            fix: Some(format!("read the router's state on the core host (docker ps, docker logs {}), fix the cause, then run phase 12 again", o.container)),
        },
    }
}

#[cfg(test)]
mod tests {
    /// An owed restart (`docker compose restart`) keeps the container and
    /// starts it again: the check after phase 12 wants it running, started
    /// at another time than before the admission; a recreate passes too.
    #[test]
    fn an_owed_restart_is_seen_by_its_new_start() {
        let s = |id: &str, at: &str, up: bool| (id.to_string(), at.to_string(), up);
        let before = s("c1", "2026-12-05T23:00:00Z", true);
        assert!(
            super::owed_restart_seen(Some(&before), &s("c1", "2026-12-05T23:01:00Z", true)).is_ok()
        );
        assert!(
            super::owed_restart_seen(Some(&before), &s("c2", "2026-12-05T23:01:00Z", true)).is_ok()
        );
        assert!(super::owed_restart_seen(None, &s("c2", "2026-12-05T23:01:00Z", true)).is_ok());
        let same = super::owed_restart_seen(Some(&before), &s("c1", "2026-12-05T23:00:00Z", true))
            .unwrap_err();
        assert!(same.contains("not restarted"), "{same}");
        let down = super::owed_restart_seen(Some(&before), &s("c1", "2026-12-05T23:01:00Z", false))
            .unwrap_err();
        assert!(down.contains("not running"), "{down}");
    }

    use super::*;

    const FRAG: &str = "// GENERATED\n##ACL-ORG-REGION storages\n##ACL-ORG-REGION write-rules\n      {\n        id: \"fed-w-xab\",\n        messages: [\"put\", \"delete\"],\n        flows: [\"ingress\"],\n        permission: \"allow\",\n        key_exprs: [\n          \"from/xab/**\",\n        ],\n      },\n##ACL-ORG-REGION subjects\n      {\n        id: \"fed-xab\",\n        cert_common_names: [\"fed.xab.xaa.01\"],\n      },\n##ACL-ORG-REGION policies\n      { rules: [\"fed-w-xab\"], subjects: [\"fed-xab\"] },\n";

    #[test]
    fn a_merge_keeps_other_vendors_and_replaces_this_partner() {
        let existing = "##ACL-ORG-REGION storages\n##ACL-ORG-REGION write-rules\n      { id: \"vendor-a\" },\n##ACL-ORG-REGION subjects\n##ACL-ORG-REGION policies\n";
        let once = merge_org(existing, FRAG, "xab").unwrap();
        assert!(
            once.contains("vendor-a")
                && once.contains("fed-w-xab")
                && once.contains("BEGIN peering xab"),
            "{once}"
        );
        assert_eq!(
            merge_org(&once, FRAG, "xab").unwrap(),
            once,
            "a re-run changes nothing"
        );
        let changed = merge_org(
            &once,
            &FRAG.replace("from/xab/**", "from/xab/all/**"),
            "xab",
        )
        .unwrap();
        assert_eq!(
            changed.matches("id: \"fed-w-xab\"").count(),
            1,
            "the old block is replaced: {changed}"
        );
        let other = merge_org(&once, &FRAG.replace("xab", "xac"), "xac").unwrap();
        assert!(
            other.contains("fed-w-xab") && other.contains("fed-w-xac"),
            "a second partner leaves the first: {other}"
        );
        assert!(merge_org("##ACL-ORG-REGION nonsense\n", FRAG, "xab").is_err());
        // A block that begins and never ends is refused, not swallowed.
        let broken = once.replacen("      // END peering xab\n", "", 1);
        assert!(merge_org(&broken, FRAG, "xab")
            .unwrap_err()
            .contains("never ends"));
        // Indentation changed by hand still matches the markers.
        let reindented = once.replace("      // BEGIN peering xab", "  // BEGIN peering xab");
        assert_eq!(
            merge_org(&reindented, FRAG, "xab")
                .unwrap()
                .matches("BEGIN peering xab")
                .count(),
            3
        );
    }

    #[test]
    fn the_summary_shows_every_region_as_rendered() {
        let t = fragment_text(FRAG);
        assert!(
            t.contains("[write-rules]")
                && t.contains("[subjects]")
                && t.contains("[policies]")
                && !t.contains("[storages]"),
            "{t}"
        );
        assert!(
            t.contains("from/xab/**")
                && t.contains("fed.xab.xaa.01")
                && t.contains("rules: [\"fed-w-xab\"]"),
            "{t}"
        );
    }

    #[test]
    fn a_restore_reports_what_it_could_not_put_back() {
        let d = tempfile::tempdir().unwrap();
        let target = d.path().join("cfg.json5");
        std::fs::write(&target, "old").unwrap();
        let mut backups = Vec::new();
        publish(b"new", &target, &mut backups, &d.path().join("backup")).unwrap();
        let fresh = d.path().join("fresh.json5");
        publish(b"x", &fresh, &mut backups, &d.path().join("backup")).unwrap();
        assert_eq!(std::fs::read_to_string(&target).unwrap(), "new");
        assert!(restore(&backups).is_empty());
        assert_eq!(std::fs::read_to_string(&target).unwrap(), "old");
        assert!(
            !fresh.exists(),
            "a file that was not there is removed again"
        );
        let gone = vec![(
            target.clone(),
            Some(d.path().join("no-such-backup")),
            d.path().join("no-such-record"),
        )];
        assert_eq!(restore(&gone).len(), 1);
    }

    // ---- ADR 1242 decision 4: admission places their CA set, one certificate per
    // ---- fingerprint the agreement names for them.

    fn pem(ders: &[&[u8]]) -> Vec<u8> {
        use base64::Engine;
        ders.iter()
            .map(|d| {
                format!(
                    "-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n",
                    base64::engine::general_purpose::STANDARD.encode(d)
                )
            })
            .collect::<String>()
            .into_bytes()
    }

    fn agreement(spec: &str, next: Option<&str>) -> serde_json::Value {
        let mut them = serde_json::json!({"sovereign_id": "xab", "ca_fingerprint": sha256(b"cur")});
        if let Some(n) = next {
            them["ca_fingerprint_next"] = serde_json::Value::String(n.into());
        }
        serde_json::json!({"spec": spec, "parties": [{"sovereign_id": "xaa", "ca_fingerprint": sha256(b"ours")}, them]})
    }

    #[test]
    fn their_ca_set_is_the_current_ca_and_on_v2_the_next() {
        let next = sha256(b"next");
        let v2 = agreement("federation-agreement/v2", Some(&next));
        assert_eq!(
            their_ca_set(&v2["parties"][1], &v2),
            vec![sha256(b"cur"), next.clone()]
        );
        let v2_one = agreement("federation-agreement/v2", None);
        assert_eq!(
            their_ca_set(&v2_one["parties"][1], &v2_one),
            vec![sha256(b"cur")]
        );
        // v1's grammar has no next CA: a member that says so is not read.
        let v1 = agreement("federation-agreement/v1", Some(&next));
        assert_eq!(their_ca_set(&v1["parties"][1], &v1), vec![sha256(b"cur")]);
    }

    #[test]
    fn their_ca_file_holds_exactly_one_certificate_per_fingerprint_in_any_order() {
        let set = vec![sha256(b"cur"), sha256(b"next")];
        assert_eq!(check_their_ca(&pem(&[b"cur", b"next"]), &set), Ok(()));
        assert_eq!(check_their_ca(&pem(&[b"next", b"cur"]), &set), Ok(()));
        assert_eq!(check_their_ca(&pem(&[b"cur"]), &[sha256(b"cur")]), Ok(()));
        let missing = check_their_ca(&pem(&[b"cur"]), &set).unwrap_err();
        assert!(missing.contains(&sha256(b"next")), "{missing}");
        let extra = check_their_ca(&pem(&[b"cur", b"next", b"other"]), &set).unwrap_err();
        assert!(extra.contains(&sha256(b"other")), "{extra}");
        let twice = check_their_ca(&pem(&[b"cur", b"cur", b"next"]), &set).unwrap_err();
        assert!(twice.contains("more than once"), "{twice}");
        assert!(
            check_their_ca(&pem(&[b"cur", b"next"]), &[sha256(b"cur")]).is_err(),
            "a next CA the agreement does not name is not placed"
        );
        assert!(check_their_ca(b"", &set).is_err());
    }

    /// A certificate block that does not decode is refused, not skipped: the
    /// file would not be the set the review shows.
    #[test]
    fn their_ca_file_with_a_block_that_does_not_decode_is_refused() {
        let set = vec![sha256(b"cur")];
        let mut bad = pem(&[b"cur"]);
        bad.extend_from_slice(
            b"-----BEGIN CERTIFICATE-----\n!!!not base64!!!\n-----END CERTIFICATE-----\n",
        );
        let e = check_their_ca(&bad, &set).unwrap_err();
        assert!(e.contains("does not decode"), "{e}");
        let mut open = pem(&[b"cur"]);
        open.extend_from_slice(b"-----BEGIN CERTIFICATE-----\nAAAA\n");
        assert!(
            check_their_ca(&open, &set).is_err(),
            "an unterminated block is refused"
        );
    }

    #[test]
    fn their_ca_file_holds_only_certificate_blocks_in_the_standard_form() {
        let set = vec![sha256(b"cur"), sha256(b"next")];
        let one = String::from_utf8(pem(&[b"cur"])).unwrap();
        let two = String::from_utf8(pem(&[b"next"])).unwrap();
        for (what, bad) in [
            ("text between blocks", format!("{one}subject=CN=next\n{two}")),
            ("a block that is not a certificate", format!("{one}{two}-----BEGIN X509 CRL-----\nAAAA\n-----END X509 CRL-----\n")),
            ("an undecodable block", format!("{one}-----BEGIN CERTIFICATE-----\n!!!not base64!!!\n-----END CERTIFICATE-----\n{two}")),
        ] {
            let e = check_their_ca(bad.as_bytes(), &set).unwrap_err();
            assert!(e.contains("a CA file holds only CERTIFICATE blocks in the standard form"), "{what}: {e}");
        }
        let crlf = format!("{one}{two}").replace('\n', "\r\n");
        assert_eq!(
            check_their_ca(crlf.as_bytes(), &set),
            Ok(()),
            "CRLF line ends are the standard form too"
        );
    }

    // ---- ADR 1242 decision 4: the summary names every
    // ---- certificate the placed file holds, in the file's order.

    fn ca(cn: &str) -> String {
        let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
        p.distinguished_name.push(rcgen::DnType::CommonName, cn);
        p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
        p.not_before = time::OffsetDateTime::from_unix_timestamp(1_790_000_000).unwrap();
        p.not_after = time::OffsetDateTime::from_unix_timestamp(1_800_000_000).unwrap();
        p.self_signed(&key).unwrap().pem()
    }

    #[test]
    fn the_review_lists_every_certificate_in_file_order_with_role_subject_fingerprint_and_validity()
    {
        let (cur, next) = (ca("xab current CA"), ca("xab next CA"));
        let fp = |pem: &str| pem_fingerprints(pem.as_bytes())[0].clone();
        let set = vec![fp(&cur), fp(&next)];
        // The next CA first in the file: the list follows the file, not the set.
        let file = format!("{next}{cur}");
        let list = ca_list(file.as_bytes(), &set);
        assert_eq!(list.len(), 2, "{list:?}");
        assert_eq!((list[0].role, list[1].role), ("next", "current"));
        assert_eq!(
            (list[0].fingerprint.as_str(), list[1].fingerprint.as_str()),
            (set[1].as_str(), set[0].as_str())
        );
        assert!(
            list[0].subject.contains("xab next CA") && list[1].subject.contains("xab current CA"),
            "{list:?}"
        );
        for l in &list {
            assert!(
                l.validity.contains("2026") && l.validity.contains("2027"),
                "{l:?}"
            );
        }
        let text = review_lines(&list);
        let (a, b) = (
            text.find("xab next CA").unwrap(),
            text.find("xab current CA").unwrap(),
        );
        assert!(a < b, "in the file's order: {text}");
        assert!(
            text.contains(&groups(&set[0])) && text.contains(&groups(&set[1])),
            "{text}"
        );
        // The list's digest moves with the file's order, so an approval of one
        // order does not place the other.
        assert_ne!(
            list_digest(&list),
            list_digest(&ca_list(format!("{cur}{next}").as_bytes(), &set))
        );
    }

    // ---- Mutation testing (ops/quality/rust, scope gb-federate-admit): the
    // ---- helpers phase 10 decides with, each on its own.

    #[test]
    fn a_setting_is_read_from_the_run_and_a_blank_one_is_unset() {
        let k = "FED_GB_ADMIT_ENV_TEST";
        crate::federate::runenv::set(k, "/etc/x");
        assert_eq!(env(k).as_deref(), Some("/etc/x"));
        crate::federate::runenv::set(k, "  ");
        assert_eq!(env(k), None);
        crate::federate::runenv::unset(k);
        assert_eq!(env(k), None);
    }

    #[test]
    fn a_certificate_line_is_its_subject_and_end_date_else_the_files_digest() {
        let d = tempfile::tempdir().unwrap();
        let c = d.path().join("ca.pem");
        std::fs::write(&c, ca("xab line CA")).unwrap();
        let line = cert_line(&c);
        assert!(
            line.contains("xab line CA") && line.contains("valid until "),
            "{line}"
        );
        let junk = d.path().join("junk.pem");
        std::fs::write(&junk, b"not a certificate").unwrap();
        assert_eq!(cert_line(&junk), sha256(b"not a certificate"));
        assert_eq!(cert_line(&d.path().join("none.pem")), "absent");
    }

    fn core_with(repo: &Path, pairs: &[(&str, &str)]) -> Result<Core, Vec<&'static str>> {
        let m: BTreeMap<String, String> = pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect();
        Core::from_vars(repo, "xab", "zagros", None, move |k| m.get(k).cloned())
    }

    /// The slot check is the one the deployment names: skip, a registry
    /// database, a registry over ssh; with none named, not applicable when
    /// the deployment keeps no slot list (FED_SLOT_ENV names whose), and
    /// refused when it keeps one.
    #[test]
    fn the_slot_check_is_the_one_the_deployment_names() {
        let d = tempfile::tempdir().unwrap();
        assert_eq!(
            slot_anchor_file(Path::new("/r"), "zagros-dev"),
            PathBuf::from("/r/ops/ansible/group_vars/zagros_dev_hosts/zenoh-lazy-storage.yml")
        );
        let base = [
            ("FED_CORE_ACL_ORG", "/w/org.json5"),
            ("FED_CORE_PLAY", "core.yml"),
        ];
        let with = |extra: &[(&str, &str)]| core_with(d.path(), &[&base[..], extra].concat());
        assert!(matches!(
            with(&[
                ("FED_SLOT_CHECK", "skip"),
                ("FED_SLOT_REGISTRY_DB", "reg.db")
            ])
            .unwrap()
            .slot,
            Slot::Skip
        ));
        assert!(matches!(
            with(&[("FED_SLOT_REGISTRY_DB", "reg.db"), ("FED_SLOT_PG_SSH", "pg-host")]).unwrap().slot,
            Slot::Db(ref s) if s == "reg.db"
        ));
        assert!(matches!(
            with(&[("FED_SLOT_PG_SSH", "pg-host")]).unwrap().slot,
            Slot::Pg(ref s) if s == "pg-host"
        ));
        assert!(matches!(
            with(&[]).unwrap().slot,
            Slot::NotApplicable(ref why) if why.contains("zagros_hosts/zenoh-lazy-storage.yml")
        ));
        let anchors = slot_anchor_file(d.path(), "zagros");
        std::fs::create_dir_all(anchors.parent().unwrap()).unwrap();
        std::fs::write(&anchors, "zenoh_slot_anchors: []\n").unwrap();
        let Err(missing) = with(&[]) else {
            panic!("a kept slot list with no registry named is admitted")
        };
        assert!(
            missing
                .iter()
                .any(|m| m.starts_with("FED_SLOT_REGISTRY_DB")),
            "{missing:?}"
        );
        assert!(matches!(
            with(&[("FED_SLOT_ENV", "other")]).unwrap().slot,
            Slot::NotApplicable(_)
        ));
        // The route the restart takes, as the summary names it.
        assert_eq!(
            with(&[("FED_SLOT_CHECK", "skip")]).unwrap().route(),
            "the play core.yml on xab_core"
        );
        let restart = core_with(
            d.path(),
            &[
                ("FED_CORE_ACL_ORG", "/w/org.json5"),
                ("FED_CORE_RESTART", "systemctl restart zenoh"),
                ("FED_CORE_DRY_RUN", "skip"),
                ("FED_SLOT_CHECK", "skip"),
            ],
        )
        .unwrap();
        assert_eq!(
            restart.route(),
            "FED_CORE_RESTART (systemctl restart zenoh)"
        );
    }

    #[test]
    fn a_command_passes_on_exit_0_and_gives_its_exit_code_otherwise() {
        let d = tempfile::tempdir().unwrap();
        assert_eq!(bash(d.path(), "true"), Ok(()));
        assert_eq!(bash(d.path(), "exit 3"), Err(3));
        assert_eq!(
            capture(d.path(), "printf 'one\\ntwo'"),
            Ok("one\ntwo".to_string())
        );
        assert_eq!(capture(d.path(), "printf x; exit 4"), Err(4));
    }

    #[test]
    fn a_restore_of_a_file_that_was_never_placed_or_recorded_succeeds() {
        let d = tempfile::tempdir().unwrap();
        let never = vec![(
            d.path().join("never-placed"),
            None,
            d.path().join("no-record"),
        )];
        assert_eq!(restore(&never), Vec::<String>::new());
    }

    #[cfg(unix)]
    #[test]
    fn a_placed_file_keeps_the_mode_of_what_it_replaces_and_a_new_key_is_private() {
        use std::os::unix::fs::PermissionsExt;
        let d = tempfile::tempdir().unwrap();
        let mode = |p: &Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o7777;
        let kept = d.path().join("cfg.json5");
        std::fs::write(&kept, "old").unwrap();
        std::fs::set_permissions(&kept, std::fs::Permissions::from_mode(0o640)).unwrap();
        write_in_place(&kept, b"new").unwrap();
        assert_eq!(std::fs::read_to_string(&kept).unwrap(), "new");
        assert_eq!(mode(&kept), 0o640);
        let key = d.path().join("router-key.pem");
        write_in_place(&key, b"k").unwrap();
        assert_eq!(mode(&key), 0o600);
        // A new file that is not a key is 0644 (less the umask, as a reference
        // file written the same way shows).
        let fresh = d.path().join("ca.pem");
        write_in_place(&fresh, b"c").unwrap();
        let reference = d.path().join("reference");
        write_private(&reference, b"r", 0o644).unwrap();
        assert_eq!(mode(&fresh), mode(&reference));
    }

    #[test]
    fn the_bound_trust_is_the_bundles_fingerprints_sorted() {
        let t = Trust {
            path: "/etc/x/tls/ca-root-cert.pem".into(),
            certs: vec![
                ("sha256:bb".into(), "CN=b".into()),
                ("sha256:aa".into(), "CN=a".into()),
            ],
            compose: String::new(),
            compose_sha: String::new(),
            compose_text: String::new(),
            container: String::new(),
            tls: String::new(),
            cfg: String::new(),
        };
        assert_eq!(t.bound(), "sha256:aa\nsha256:bb");
    }

    /// Confirmation 2 runs only in a deploy (an approved plan) that asks
    /// for it: by digest, by review in a pull request, or at a terminal.
    #[test]
    fn confirmation_2_is_active_only_in_a_deploy_that_asks_for_it() {
        let active_with = |plan: bool, approve: bool, pr: bool, ask: bool, by_hand: bool| {
            let mut s = Surface {
                plan: plan.then(|| super::super::deploy::Approved {
                    repo: PathBuf::new(),
                    peering: "xab".into(),
                    path: PathBuf::new(),
                    hash: String::new(),
                    how: "flag".into(),
                    resources: Vec::new(),
                }),
                admission: Admission {
                    approve: approve.then(|| "sha256:00".to_string()),
                    review_in_pr: pr,
                    by_hand,
                },
                ..Surface::default()
            };
            s.values.ask = ask;
            active(&s)
        };
        assert!(!active_with(false, true, true, true, false));
        assert!(
            active_with(true, false, false, false, false),
            "a deploy admits by the command unless --no-confirm"
        );
        assert!(!active_with(true, false, false, false, true));
        assert!(active_with(true, true, false, false, true));
        assert!(active_with(true, false, true, false, true));
        assert!(active_with(true, false, false, true, true));
    }

    #[test]
    fn the_edge_partner_ca_path_is_a_plain_value_the_edge_group_names() {
        let d = tempfile::tempdir().unwrap();
        let f = d.path().join("ops/ansible/group_vars/edge/vars.yml");
        std::fs::create_dir_all(f.parent().unwrap()).unwrap();
        let at = |v: &str| {
            std::fs::write(&f, format!("goat_zenoh_edge_partner_ca_path: {v}\n")).unwrap();
            edge_partner_ca_path(d.path(), "edge")
        };
        assert_eq!(
            at("/etc/x/partner-ca.pem"),
            Some(PathBuf::from("/etc/x/partner-ca.pem"))
        );
        assert_eq!(at("\"  \""), None);
        assert_eq!(at("\"{{ edge_ca }}\""), None);
        std::fs::remove_file(&f).unwrap();
        assert_eq!(edge_partner_ca_path(d.path(), "edge"), None);
    }

    // ---- A goat-zenoh role core, its machine's variables given through the
    // ---- admit_role test hooks.

    fn role() -> super::super::admit_role::RoleCore {
        super::super::admit_role::RoleCore {
            group: "core_router".into(),
            inventory: "inventory/core-router.ini".into(),
            site_id: "zagros".into(),
            play: "zenoh-deploy.yml".into(),
            machines: 1,
        }
    }

    /// The core machine's variables, for this test thread.
    fn machine(vars: &[(&str, serde_json::Value)]) {
        use super::super::admit_role::{set_test_host_vars, set_test_inventory_list};
        set_test_inventory_list(Some(
            serde_json::json!({"core_router": {"hosts": ["zagros-core"]}}),
        ));
        set_test_host_vars(Some(Ok(vars
            .iter()
            .map(|(k, x)| (k.to_string(), x.clone()))
            .collect())));
    }

    /// The core machine, its variables unreadable.
    fn machine_unreadable() {
        machine(&[]);
        super::super::admit_role::set_test_host_vars(None);
    }

    fn no_machine() {
        super::super::admit_role::set_test_host_vars(None);
        super::super::admit_role::set_test_inventory_list(None);
    }

    fn why(s: Step) -> String {
        s.rows[0].detail.clone()
    }

    fn refused<T>(r: Result<T, Step>) -> String {
        match r {
            Ok(_) => panic!("not refused"),
            Err(s) => why(s),
        }
    }

    #[test]
    fn a_core_whose_inventory_sets_the_restart_variable_or_cannot_be_read_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let var = super::super::admit_role::ADMIT_RESTART_VAR;
        machine(&[("zenoh_stack", "zagros-zenoh".into())]);
        assert!(role_restart_var_check(d.path(), &role()).is_ok());
        machine(&[(var, true.into())]);
        let e = why(role_restart_var_check(d.path(), &role()).unwrap_err());
        assert!(
            e.contains(var) && e.contains("only admission's restart run passes"),
            "{e}"
        );
        machine_unreadable();
        let e = why(role_restart_var_check(d.path(), &role()).unwrap_err());
        assert!(e.contains("is not known"), "{e}");
        no_machine();
    }

    #[test]
    fn the_router_leaf_goes_where_the_role_reads_it() {
        let d = tempfile::tempdir().unwrap();
        let (cert, key) = (
            "/etc/zagros-zenoh/tls/router-cert.pem",
            "/etc/zagros-zenoh/tls/router-key.pem",
        );
        machine(&[
            ("zenoh_router_leaf_cert_path", cert.into()),
            ("zenoh_router_leaf_key_path", key.into()),
        ]);
        assert!(role_leaf_check(
            d.path(),
            &role(),
            Some(Path::new(cert)),
            Some(Path::new(key))
        )
        .is_ok());
        let e = why(role_leaf_check(
            d.path(),
            &role(),
            Some(Path::new("/w/router-cert.pem")),
            Some(Path::new(key)),
        )
        .unwrap_err());
        assert!(
            e.contains("zenoh_router_leaf_cert_path") && e.contains("/w/router-cert.pem"),
            "{e}"
        );
        let e = why(role_leaf_check(d.path(), &role(), Some(Path::new(cert)), None).unwrap_err());
        assert!(
            e.contains("zenoh_router_leaf_key_path") && e.contains("no path"),
            "{e}"
        );
        no_machine();
    }

    /// `ops/scripts/with-aws` for a checkout whose core host is the folder
    /// `@HOST@`: the Ansible module calls admission makes (fetch, stat, find)
    /// read files under it as the core host's `/`, and the role's play prints
    /// `@HOST@/../dry-run.txt`.
    const FAKE_WITH_AWS: &str = r#"#!/usr/bin/env python3
import json, os, shutil, sys
host = "@HOST@"
a = sys.argv[sys.argv.index("--") + 1:]
if a[0].endswith("ansible-preflight.sh"):
    sys.stdout.write(open(os.path.join(host, "..", "dry-run.txt")).read())
    sys.exit(0)
mod = a[a.index("-m") + 1]
args = json.loads(a[a.index("-a") + 1])
if mod == "ansible.builtin.fetch":
    src = host + args["src"]
    if not os.path.isfile(src):
        print("zagros-core | FAILED! => {}")
        sys.exit(2)
    shutil.copyfile(src, args["dest"])
    print("zagros-core | CHANGED => {}")
elif mod == "ansible.builtin.stat":
    p = host + args["path"]
    st = {"exists": os.path.lexists(p)}
    if st["exists"]:
        st["islnk"] = os.path.islink(p)
    print("zagros-core | SUCCESS => " + json.dumps({"stat": st}))
elif mod == "ansible.builtin.find":
    files = []
    for d, dirs, names in os.walk(host + args["paths"]):
        for n in dirs + names:
            q = os.path.join(d, n)
            if os.path.islink(q):
                files.append({"path": q[len(host):]})
    print("zagros-core | SUCCESS => " + json.dumps({"matched": len(files), "files": files}))
else:
    sys.exit(3)
"#;

    /// A checkout (`<dir>/repo`) whose Ansible calls reach a stand-in core
    /// host (`<dir>/host`) holding `files`.
    #[cfg(unix)]
    fn fake_core(files: &[(&str, Vec<u8>)]) -> tempfile::TempDir {
        use std::os::unix::fs::PermissionsExt;
        let d = tempfile::tempdir().unwrap();
        let host = d.path().join("host");
        for (p, b) in files {
            let f = host.join(p.trim_start_matches('/'));
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(&f, b).unwrap();
        }
        std::fs::create_dir_all(host.join("etc")).unwrap();
        std::fs::create_dir_all(d.path().join("repo/ops/ansible")).unwrap();
        std::fs::create_dir_all(d.path().join("work")).unwrap();
        let script = d.path().join("repo/ops/scripts/with-aws");
        std::fs::create_dir_all(script.parent().unwrap()).unwrap();
        std::fs::write(
            &script,
            FAKE_WITH_AWS.replace("@HOST@", &host.display().to_string()),
        )
        .unwrap();
        std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
        d
    }

    const COMPOSE: &str = include_str!("testdata/goat-zenoh-docker-compose.yml");
    const CFG: &str = "/etc/zagros-zenoh/config.json5";
    const BUNDLE: &str = "/etc/zagros-zenoh/tls/ca-root-cert.pem";
    const EXTRA: &str = "/etc/zagros-zenoh/extra/partner-root.pem";
    const RENDER: &str = r#"{ transport: { link: { tls: { root_ca_certificate: "/etc/zagros-zenoh/tls/ca-root-cert.pem", enable_mtls: true } } },
      listen: { endpoints: ["tls/0.0.0.0:7447"] } }"#;

    fn slot_pool_core_vars() {
        machine(&[
            ("zenoh_stack", "zagros-zenoh".into()),
            ("goat_zenoh_tls_dir", "/etc/zagros-zenoh/tls".into()),
            (
                "goat_zenoh_compose_path",
                "/opt/zagros-zenoh/docker-compose.yml".into(),
            ),
            ("goat_zenoh_config_path", CFG.into()),
            ("goat_zenoh_extra_ca_paths", serde_json::json!([EXTRA])),
        ]);
    }

    /// The trust admission binds: the CA bundle the render names, read from
    /// the core host, with every extra trust root in it, behind a compose
    /// file that mounts the configuration and TLS folder admission reads, and
    /// no symbolic link among them. Then the compose file is held to its
    /// digest at the restart.
    #[cfg(unix)]
    #[test]
    fn the_trust_admission_binds_is_the_bundle_the_render_and_the_compose_file_name() {
        let (root, extra) = (ca("zagros CA"), ca("partner extra root"));
        let bundle = format!("{root}{extra}");
        let host = |extra_file: &str, compose: &str| {
            vec![
                (
                    "/opt/zagros-zenoh/docker-compose.yml",
                    compose.as_bytes().to_vec(),
                ),
                (CFG, b"{}\n".to_vec()),
                (BUNDLE, bundle.as_bytes().to_vec()),
                (EXTRA, extra_file.as_bytes().to_vec()),
            ]
        };
        slot_pool_core_vars();
        let d = fake_core(&host(&extra, COMPOSE));
        let (repo, work) = (d.path().join("repo"), d.path().join("work"));
        let Ok(t) = role_trust(&repo, &role(), &work, RENDER, CFG) else {
            panic!("the trust is not bound")
        };
        assert_eq!(
            (t.path.as_str(), t.tls.as_str(), t.cfg.as_str()),
            (BUNDLE, "/etc/zagros-zenoh/tls", CFG)
        );
        assert_eq!(
            t.certs.iter().map(|(f, _)| f.clone()).collect::<Vec<_>>(),
            pem_fingerprints(bundle.as_bytes())
        );
        assert!(
            t.certs[0].1.contains("zagros CA") && t.certs[1].1.contains("partner extra root"),
            "{:?}",
            t.certs
        );
        assert_eq!(t.container, "zagros-zenoh-router");
        assert_eq!(
            (t.compose_sha.as_str(), t.compose_text.as_str()),
            (sha256(COMPOSE.as_bytes()).as_str(), COMPOSE)
        );
        // The compose file is held to the digest approved.
        let local = work.join("compose-now.yml");
        assert_eq!(compose_held(&repo, &role(), &t, &local), Ok(()));
        std::fs::write(
            d.path().join("host/opt/zagros-zenoh/docker-compose.yml"),
            format!("{COMPOSE}\n"),
        )
        .unwrap();
        let e = compose_held(&repo, &role(), &t, &local).unwrap_err();
        assert!(
            e.contains(&format!(
                "it is {}",
                sha256(format!("{COMPOSE}\n").as_bytes())
            )),
            "{e}"
        );

        // An extra trust root the bundle does not hold.
        let stranger = ca("not in the bundle");
        let d = fake_core(&host(&stranger, COMPOSE));
        let e = refused(role_trust(
            &d.path().join("repo"),
            &role(),
            &d.path().join("work"),
            RENDER,
            CFG,
        ));
        assert!(
            e.contains("is not in the CA bundle") && e.contains(EXTRA),
            "{e}"
        );
        // A render that names another bundle.
        let d = fake_core(&host(&extra, COMPOSE));
        let other = RENDER.replace(BUNDLE, "/etc/zagros-zenoh/other/ca.pem");
        let e = refused(role_trust(
            &d.path().join("repo"),
            &role(),
            &d.path().join("work"),
            &other,
            CFG,
        ));
        assert!(
            e.contains(
                "the render makes the router load the CA bundle /etc/zagros-zenoh/other/ca.pem"
            ),
            "{e}"
        );
        // A compose file that mounts another configuration.
        let moved = COMPOSE.replace(
            "/etc/zagros-zenoh/config.json5:/etc/zenoh/config.json5",
            "/etc/zagros-zenoh/other.json5:/etc/zenoh/config.json5",
        );
        assert_ne!(moved, COMPOSE);
        let d = fake_core(&host(&extra, &moved));
        let e = refused(role_trust(
            &d.path().join("repo"),
            &role(),
            &d.path().join("work"),
            RENDER,
            CFG,
        ));
        assert!(e.contains("mounts the router's configuration at /etc/zenoh/config.json5 from /etc/zagros-zenoh/other.json5"), "{e}");
        // A symbolic link in the TLS folder.
        let d = fake_core(&host(&extra, COMPOSE));
        std::os::unix::fs::symlink("/tmp", d.path().join("host/etc/zagros-zenoh/tls/elsewhere"))
            .unwrap();
        let e = refused(role_trust(
            &d.path().join("repo"),
            &role(),
            &d.path().join("work"),
            RENDER,
            CFG,
        ));
        assert!(
            e.contains("symbolic link") && e.contains("/etc/zagros-zenoh/tls/elsewhere"),
            "{e}"
        );
        no_machine();
    }

    /// A live configuration with this partner's entries (acl_entries.rs's
    /// own test configuration).
    const LIVE: &str = r#"// a core
{
  access_control: {
    rules: [
      {
        id: "sovereign-xab-r",
        messages: ["put"],
        flows: ["egress"],
        permission: "allow",
        key_exprs: ["from/xaa/rel-a/**"],
      },
    ],
    subjects: [
      { id: "sovereign-xab", cert_common_names: ["fed.xab.xaa.01"] },
    ],
    policies: [
      { rules: ["sovereign-xab-r"], subjects: ["sovereign-xab"] },
    ],
  },
}
"#;

    const PEERINGS: &str = "zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n";

    /// The rules a slot-pool core will load come from the role's dry run with
    /// the staged peerings: a staged list the group already declares changes
    /// nothing and is admitted as such; a staged list that differs must
    /// change this partner's entries, and a dry run that changes none is
    /// refused.
    #[cfg(unix)]
    #[test]
    fn the_rules_a_slot_pool_core_loads_are_read_from_the_dry_run_with_the_staged_peerings() {
        slot_pool_core_vars();
        let run = |staged: &str, declared: &str| {
            let d = fake_core(&[(CFG, LIVE.as_bytes().to_vec())]);
            std::fs::write(
                d.path().join("dry-run.txt"),
                "PLAY [core_router] ****\n\nTASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\nok: [zagros-core]\n\nPLAY RECAP ****\n",
            )
            .unwrap();
            let repo = d.path().join("repo");
            let declared_at = super::super::admit_role::peerings_file(&repo, "core_router");
            std::fs::create_dir_all(declared_at.parent().unwrap()).unwrap();
            std::fs::write(&declared_at, declared).unwrap();
            let plan = vec![
                (
                    "their-ca.pem".to_string(),
                    b"x: 1\n".to_vec(),
                    PathBuf::from("/w/their-ca.pem"),
                ),
                (
                    "peerings.yml".to_string(),
                    staged.as_bytes().to_vec(),
                    declared_at.clone(),
                ),
            ];
            role_rules(
                &repo,
                &role(),
                "xab",
                &plan,
                &d.path().join("work/admission"),
            )
            .map(|r| {
                (
                    r.cfg,
                    r.list_changes,
                    r.changes.partner_changed,
                    r.cns.len(),
                )
            })
            .map_err(why)
        };
        assert_eq!(run(PEERINGS, PEERINGS), Ok((CFG.to_string(), false, 0, 1)));
        // An empty list written either way is no change.
        let (empty, none) = (
            "zenoh_sovereign_peerings: []\n",
            "zenoh_sovereign_peerings:\n",
        );
        assert_eq!(run(none, empty), Ok((CFG.to_string(), false, 0, 0)));
        let e = run(PEERINGS, empty).unwrap_err();
        assert!(
            e.contains("GB-195") && e.contains("changes none of xab's entries"),
            "{e}"
        );
        no_machine();
    }
}
