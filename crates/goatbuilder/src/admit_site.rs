//! `goatbuilder admit-site <env> --site <site> --reason TEXT --expires TIME
//! --ack NAME`: at the goatnet's hub, the admit_site directive that lets a
//! site other than the hub join (ADR 1205 D9, ADR 1309).
//!
//! The verb names the hub from the site's own group_vars (`goatnet_hub_site`,
//! else group_vars/all's), finds the inventory group that is the hub's Spock
//! node, and runs `ops/ansible/admit-site.yml` there: one INSERT into
//! goat_hub_directives in the hub's netbird database, with the values given
//! to psql as variables. Every site's spock-hub-directives timer then applies
//! it; join-node's phase 0 and spock-mesh-peering's join check read it back
//! through goat_hub_authorized (GB-646).
//!
//! Refused before anything runs: an undeclared environment or site
//! (GB-241, GB-247), an empty reason, an expiry that is not an RFC 3339 time
//! with its offset or is not ahead of now, no actor (GB-018), and a site that
//! is the hub or names no hub that an inventory group is (GB-646).

use std::path::Path;

use anyhow::Result;

use crate::config;
use crate::standup::{sh_quote, sh_word};
use crate::{Check, Report, EXIT_REFUSED};

pub struct Options<'a> {
    pub env: &'a str,
    pub site: &'a str,
    pub reason: &'a str,
    pub expires: &'a str,
    pub ack: &'a str,
    pub via: &'a str,
    pub dry_run: bool,
}

/// What the verb decided: the admitted site's node, the hub and its group,
/// and the command that writes the directive.
#[derive(Debug)]
pub struct Plan {
    pub node: String,
    pub hub: String,
    pub hub_group: String,
    pub cmd: String,
}

fn row(name: &str, ok: bool, detail: String) -> Check {
    Check {
        name: name.to_string(),
        ok,
        detail,
        fix: None,
    }
}

/// The values the play takes, refused when they cannot make a directive the
/// hub's ledger accepts (goat_hub_admit_problem reads them the same way).
fn check_values(o: &Options, now: chrono::DateTime<chrono::Utc>) -> Result<()> {
    let bad = |what: String| -> anyhow::Error { goat_errors::coded("GB-018", what).into() };
    if o.reason.trim().is_empty() {
        return Err(bad(
            "admit-site needs --reason: why the site is admitted, recorded with the directive"
                .into(),
        ));
    }
    // Ansible templates an extra var's value when the play reads it.
    if ["{{", "{%", "{#"].iter().any(|t| o.reason.contains(t)) {
        return Err(bad(
            "--reason may not hold {{, {% or {#: the play would read it as a template".into(),
        ));
    }
    let Ok(t) = chrono::DateTime::parse_from_rfc3339(o.expires.trim()) else {
        return Err(bad(format!(
            "--expires {}: give a time with its offset, e.g. 2026-12-15T00:00:00+00:00",
            sh_word(o.expires)
        )));
    };
    if t <= now {
        return Err(bad(format!(
            "--expires {}: that time has passed; give one ahead of now",
            o.expires.trim()
        )));
    }
    if o.ack.trim().is_empty() {
        return Err(bad(
            "admit-site needs --ack NAME: who issues the directive, recorded as its actor (C4)"
                .into(),
        ));
    }
    if ["{{", "{%", "{#"].iter().any(|t| o.ack.contains(t)) {
        return Err(bad(
            "--ack may not hold {{, {% or {#: the play would read it as a template".into(),
        ));
    }
    Ok(())
}

/// The environment and site are declared, as join-node requires them.
fn declared(repo: &Path, o: &Options) -> Result<()> {
    let cfg = config::load(&repo.join("ops/goatbuilder/goatbuilder.yaml"))?;
    let Some(env) = cfg.environments.iter().find(|e| e.name == o.env) else {
        return Err(goat_errors::coded(
            "GB-241",
            format!(
                "unknown environment \"{}\"; declared: {:?}",
                o.env,
                cfg.environments
                    .iter()
                    .map(|e| e.name.as_str())
                    .collect::<Vec<_>>()
            ),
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
    Ok(())
}

pub fn plan(repo: &Path, o: &Options, now: chrono::DateTime<chrono::Utc>) -> Result<Plan> {
    check_values(o, now)?;
    declared(repo, o)?;
    let site_us = o.site.replace('-', "_");
    let site_group = format!("{site_us}_hosts");
    let vars = repo
        .join("ops/ansible/group_vars")
        .join(&site_group)
        .join("vars.yml");
    if !vars.is_file() {
        return Err(goat_errors::coded("GB-247", format!("site '{}' has no group_vars/{site_group}/vars.yml, so its Spock node name cannot be read", o.site)).into());
    }
    let node = crate::joinnode::spock_node_name(&vars, &site_us);
    let plain = |g: &str| {
        crate::joinnode::group_value(repo, g, "goatnet_hub_site")
            .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
            .filter(|v| !v.is_empty() && !v.contains("{{"))
    };
    let Some(hub) = plain(&site_group).or_else(|| plain("all")) else {
        return Err(goat_errors::coded("GB-646", format!("{} names no hub (goatnet_hub_site in group_vars/{site_group}/ or group_vars/all): only a goatnet with a hub admits sites. Name the hub there, then run again", o.site)).into());
    };
    if hub == node {
        return Err(goat_errors::coded("GB-646", format!("{} is the goatnet's hub ({hub}): the hub needs no admission, it admits the other sites", o.site)).into());
    }
    let Some(hub_group) = crate::joinnode::hub_group(repo, &hub) else {
        return Err(goat_errors::coded("GB-646", format!("{} names the hub {hub}, and no one inventory group <site_id>_hosts is that Spock node, so the directive has nowhere to be written. Correct goatnet_hub_site or the hub site's group_vars, then run again", o.site)).into());
    };
    let r = repo.display().to_string();
    let aws = crate::settings::aws_profile(repo);
    let inv = crate::joinnode::inventories_of(o.via);
    let vars_json = serde_json::json!({
        "admit_site_group": hub_group,
        "admit_site_node": node,
        "admit_site_reason": o.reason.trim(),
        "admit_site_expires": o.expires.trim(),
        "admit_site_actor": o.ack.trim(),
    });
    let cmd = format!(
        "cd '{r}/ops/ansible' && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES ../scripts/with-aws {} -- ../scripts/ansible-preflight.sh {inv} admit-site.yml --limit {} -e {}",
        sh_word(&aws),
        sh_word(&hub_group),
        sh_quote(&vars_json.to_string()),
    );
    Ok(Plan {
        node,
        hub,
        hub_group,
        cmd,
    })
}

pub fn run(repo: &Path, o: &Options) -> Result<Report> {
    let p = plan(repo, o, chrono::Utc::now())?;
    let mut checks = vec![
        row(
            "admit",
            true,
            format!(
                "{} (node {}) admitted until {} at the hub {} ({}), by {}: {}",
                o.site,
                p.node,
                o.expires.trim(),
                p.hub,
                p.hub_group,
                o.ack.trim(),
                o.reason.trim()
            ),
        ),
        row("cmd", true, p.cmd.clone()),
    ];
    if o.dry_run {
        checks.push(row("note", true, "dry run: nothing was written".into()));
        return Ok(Report::new("admit-site", checks, EXIT_REFUSED));
    }
    let status = crate::runner::Cmd::new("bash")
        .args(["-euo", "pipefail", "-c", &p.cmd])
        .current_dir(repo)
        .status()
        .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
    if status.success() {
        checks.push(row("written", true, format!("the admit_site for {} is in the hub's ledger; each site's spock-hub-directives timer applies it within its interval (30 s by default). join-node reads it back in phase 0", p.node)));
    } else {
        checks.push(row("written", false, format!("admit-site.yml exited {} at {}: the play's message says why (GB-646 when the hub's ledger refused the body). Nothing else changed", status.code().unwrap_or(1), p.hub_group)));
    }
    Ok(Report::new("admit-site", checks, EXIT_REFUSED))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tree() -> tempfile::TempDir {
        let t = tempfile::tempdir().unwrap();
        let w = |p: &str, s: &str| {
            let f = t.path().join(p);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, s).unwrap();
        };
        w("ops/goatbuilder/goatbuilder.yaml", "schema: goatbuilder/v1\nrepo:\n  source: example-org/example-repo\n  image_namespace: ghcr.io/example-org\n  signing: intent-sign\ncomponents:\n  alpha:\n    image_workflow: alpha.yml\n    declared_in: ops/pins/fleet-pins.yaml\n    var: alpha_image\n    ledger: alpha-ledger\nenvironments:\n- name: zagros\n  converger: push-ansible\n  groups:\n  - zagros_hosts\npromotion:\n  path:\n  - name: prod\n    kind: rung\n    environment: zagros\nsecrets:\n  store: env-file\n");
        w(
            "ops/ansible/group_vars/zagros_hosts/vars.yml",
            "site_id: zagros\ngoatnet_hub_site: zagros\n",
        );
        w(
            "ops/ansible/group_vars/zagros_b_hosts/vars.yml",
            "site_id: zagros-b\ngoatnet_hub_site: zagros\n",
        );
        t
    }

    fn now() -> chrono::DateTime<chrono::Utc> {
        chrono::DateTime::parse_from_rfc3339("2026-12-08T00:00:00Z")
            .unwrap()
            .into()
    }

    fn opts<'a>(site: &'a str, reason: &'a str, expires: &'a str, ack: &'a str) -> Options<'a> {
        Options {
            env: "zagros",
            site,
            reason,
            expires,
            ack,
            via: "mesh",
            dry_run: true,
        }
    }

    fn code(r: Result<Plan>) -> String {
        r.unwrap_err()
            .downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.to_string())
            .unwrap_or_default()
    }

    #[test]
    fn a_joining_site_is_admitted_at_the_hubs_group_with_the_values_as_one_json_word() {
        let t = tree();
        let p = plan(
            t.path(),
            &opts("zagros-b", "lab join", "2026-12-15T00:00:00+00:00", "ops"),
            now(),
        )
        .unwrap();
        assert_eq!(
            (p.node.as_str(), p.hub.as_str(), p.hub_group.as_str()),
            ("zagros_b", "zagros", "zagros_hosts")
        );
        assert!(
            p.cmd.contains("admit-site.yml --limit zagros_hosts -e '{"),
            "{}",
            p.cmd
        );
        assert!(
            p.cmd.contains(r#""admit_site_node":"zagros_b""#)
                && p.cmd.contains(r#""admit_site_reason":"lab join""#),
            "{}",
            p.cmd
        );
        assert!(p.cmd.contains("ansible-preflight.sh -i inventory/mgmt-hosts.ini -i inventory/mgmt-hosts-mesh.ini "), "{}", p.cmd);
    }

    #[test]
    fn a_quote_in_the_reason_stays_inside_its_shell_word() {
        let t = tree();
        let p = plan(
            t.path(),
            &opts(
                "zagros-b",
                "it's for the drill",
                "2026-12-15T00:00:00Z",
                "ops",
            ),
            now(),
        )
        .unwrap();
        let out = std::process::Command::new("sh")
            .arg("-c")
            .arg(format!(
                "printf %s {}",
                p.cmd.rsplit(" -e ").next().unwrap()
            ))
            .output()
            .unwrap();
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(v["admit_site_reason"], "it's for the drill");
    }

    #[test]
    fn bad_values_are_refused_before_anything_runs() {
        let t = tree();
        for (reason, expires, ack) in [
            ("", "2026-12-15T00:00:00Z", "ops"),
            ("r", "2026-12-15T00:00:00", "ops"),
            ("r", "tomorrow", "ops"),
            ("r", "2026-12-01T00:00:00Z", "ops"),
            ("{{ lookup('env', 'X') }}", "2026-12-15T00:00:00Z", "ops"),
            ("r", "2026-12-15T00:00:00Z", " "),
            ("r", "2026-12-15T00:00:00Z", "{{ lookup('env', 'X') }}"),
            ("r", "2026-12-15T00:00:00Z", "ops {% raw %}"),
            ("r", "2026-12-15T00:00:00Z", "ops {# x #}"),
        ] {
            assert_eq!(
                code(plan(
                    t.path(),
                    &opts("zagros-b", reason, expires, ack),
                    now()
                )),
                "GB-018",
                "{reason:?} {expires:?} {ack:?}"
            );
        }
    }

    #[test]
    fn the_hub_itself_an_unnamed_hub_and_an_unknown_site_are_refused() {
        let t = tree();
        assert_eq!(
            code(plan(
                t.path(),
                &opts("zagros", "r", "2026-12-15T00:00:00Z", "ops"),
                now()
            )),
            "GB-646"
        );
        assert_eq!(
            code(plan(
                t.path(),
                &opts("zagros-c", "r", "2026-12-15T00:00:00Z", "ops"),
                now()
            )),
            "GB-247"
        );
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
            "site_id: zagros-b\n",
        )
        .unwrap();
        assert_eq!(
            code(plan(
                t.path(),
                &opts("zagros-b", "r", "2026-12-15T00:00:00Z", "ops"),
                now()
            )),
            "GB-646"
        );
        std::fs::write(
            t.path()
                .join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"),
            "site_id: zagros-b\ngoatnet_hub_site: elsewhere\n",
        )
        .unwrap();
        assert_eq!(
            code(plan(
                t.path(),
                &opts("zagros-b", "r", "2026-12-15T00:00:00Z", "ops"),
                now()
            )),
            "GB-646"
        );
    }

    #[test]
    fn an_undeclared_environment_is_refused() {
        let t = tree();
        let o = Options {
            env: "nowhere",
            ..opts("zagros-b", "r", "2026-12-15T00:00:00Z", "ops")
        };
        assert_eq!(code(plan(t.path(), &o, now())), "GB-241");
    }
}
