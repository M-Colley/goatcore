//! A component whose fleet-pins row declares `rollback_via: play` is rolled back
//! by its own deploy play, never by a container flip: each host's previous image
//! (the `prior_ref` of its newest ledger row) is deployed through the play with
//! `rollback_row_action=rollback`, so a rollback moves in the order the play
//! decides and is verified as a deploy is (postgres-spock: postgres-spock-deploy.yml,
//! standbys and primary in order, replication and limits checked per host).
//! `ops/scripts/rollback.sh` hands the same component to
//! `ops/scripts/deploy-component.sh --play-rollback`, which says the same words.

use std::collections::BTreeSet;
use std::path::Path;

use anyhow::Result;
use serde_json::Value;

use crate::push;
use crate::release_deploy::Mode;
use crate::{Check, Report, EXIT_NOT_CONVERGED, EXIT_REFUSED};

/// A play-rolled rollback that cannot settle on one earlier ref, or is asked for more than one step.
pub(crate) const CODE: &str = "GB-554";

pub(crate) struct Component {
    pub name: String,
}

/// `name` as the pins declare it, when its rollback is its deploy play.
pub(crate) fn component(repo: &Path, name: &str) -> Option<Component> {
    let table = crate::pins::load_table(&repo.join("ops/pins/fleet-pins.yaml")).ok()?;
    of(table.components.get(name)?, name)
}

fn of(spec: &Value, name: &str) -> Option<Component> {
    let s = |k: &str| {
        spec.get(k)
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string()
    };
    if s("rollback_via") != "play" || s("artifact_type") == "release" {
        return None;
    }
    Some(Component { name: name.into() })
}

fn row(detail: String) -> Check {
    Check {
        name: "rollback".into(),
        ok: true,
        detail,
        fix: None,
    }
}

fn bad_row(detail: String) -> Check {
    Check {
        name: "rollback".into(),
        ok: false,
        detail,
        fix: None,
    }
}

/// The play's extra vars, as one JSON value: the pin variable at the earlier
/// image, and the ledger told the row is a rollback.
fn rollback_vars(var: &str, image: &str) -> String {
    let mut m = serde_json::Map::new();
    m.insert(var.to_string(), Value::String(image.to_string()));
    m.insert(
        "rollback_row_action".into(),
        Value::String("rollback".into()),
    );
    Value::Object(m).to_string()
}

/// One host's newest ledger row, as read back by ansible `-o`.
struct Tail {
    host: String,
    line: String,
}

impl Tail {
    fn f(&self, k: &str) -> String {
        push::ledger_row_field(&self.line, k).unwrap_or_default()
    }
}

fn tails(text: &str) -> Vec<Tail> {
    text.lines()
        .filter(|l| !l.trim().is_empty())
        .map(|l| Tail {
            host: l.split_whitespace().next().unwrap_or("").to_string(),
            line: l.to_string(),
        })
        .collect()
}

/// The one ref a group goes back to: every host's newest row a `deploy`, all
/// naming the same non-empty `prior_ref`. Anything else is refused by name.
fn target(component: &str, group: &str, rows: &[Tail]) -> std::result::Result<String, String> {
    if rows.is_empty() {
        return Err(format!("{group}: no host answered with a ledger row, so there is no earlier {component} image to go back to"));
    }
    let mut priors = BTreeSet::new();
    for t in rows {
        let (action, prior) = (t.f("action"), t.f("prior_ref"));
        if action == "rollback" {
            return Err(format!(
                "{}: its newest {component} row is already a rollback (to {}); a second would go back to the image it left. Deploy the pin to go forward, or deploy the earlier pin you want",
                t.host,
                crate::inspect::short(&t.f("ref"))
            ));
        }
        if action != "deploy" && action != "pending" {
            return Err(format!(
                "{}: its newest {component} ledger row is not a deploy ({})",
                t.host,
                t.line.chars().take(140).collect::<String>()
            ));
        }
        if prior.is_empty() || prior == "null" {
            return Err(format!("{}: its newest {component} row names no prior_ref, so there is no earlier image recorded", t.host));
        }
        priors.insert(prior);
    }
    if priors.len() != 1 {
        let each: Vec<String> = rows
            .iter()
            .map(|t| format!("{} -> {}", t.host, crate::inspect::short(&t.f("prior_ref"))))
            .collect();
        return Err(format!("{group}: the hosts go back to different images ({}); a rollback moves a site to one. Deploy the earlier pin instead", each.join(", ")));
    }
    Ok(priors.into_iter().next().unwrap_or_default())
}

/// `rollback`, `--list` and `--status` of a play-rolled component on one goatnet.
pub(crate) fn rollback(
    repo: &Path,
    c: &Component,
    site: Option<&str>,
    mode: Mode,
) -> Result<Report> {
    if let Mode::Roll { n, .. } = mode {
        if !(1..=7).contains(&n) {
            return Err(goat_errors::coded("GB-246", format!("N must be 1..7 (got: {n})")).into());
        }
        if n != 1 {
            return Err(goat_errors::coded(
                CODE,
                format!("{} rolls back through its deploy play to each host's previous image, 1 step, not {n}. Deploy the earlier pin instead", c.name),
            )
            .into());
        }
    }
    let goatnet = crate::release_deploy::one_goatnet(repo, &c.name, site)?;
    let name = goatnet.replace('_', "-");
    let dry_run = matches!(mode, Mode::Roll { dry_run: true, .. });
    let mut checks = Vec::new();
    let r = push::resolve(repo, &c.name, &goatnet, None)?;
    if matches!(mode, Mode::Roll { .. }) {
        crate::converger::refuse_pull_agent(repo, &goatnet)?;
    }
    let mut trunk = String::new();
    if matches!(mode, Mode::Roll { dry_run: false, .. }) {
        let f = crate::fresh::check(repo)?;
        let refused = f.refused();
        trunk = f.trunk.clone();
        checks.push(f.check);
        if refused {
            return Ok(Report::new("rollback", checks, EXIT_REFUSED));
        }
    }
    let t = push::transport(repo, &name, &r.members, dry_run)?;
    let inv = push::inventory_args(&t);
    let play = r
        .play
        .file_name()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();

    if mode == Mode::List || mode == Mode::Status {
        checks.push(row(format!(
            "{} on {name}: each host's newest ledger row (/var/lib/goat/{}/deploy-history.jsonl); a rollback deploys its prior_ref through {play}",
            c.name, r.ledger
        )));
        for g in &r.members {
            let (text, status) = push::read_tails_status(repo, &inv, g, &r.ledger)?;
            for tl in tails(&text) {
                if tl.line.contains("NO_LEDGER") {
                    checks.push(row(format!("{}: no {} ledger", tl.host, c.name)));
                    continue;
                }
                checks.push(row(if mode == Mode::Status {
                    format!(
                        "{}: runs {} ({} {})",
                        tl.host,
                        crate::inspect::short(&tl.f("ref")),
                        tl.f("action"),
                        tl.f("ts")
                    )
                } else {
                    format!(
                        "{}: {} {} {} (prior {})",
                        tl.host,
                        tl.f("ts"),
                        tl.f("action"),
                        crate::inspect::short(&tl.f("ref")),
                        crate::inspect::short(&tl.f("prior_ref"))
                    )
                }));
            }
            if let Some(code) = status {
                checks.push(bad_row(format!("{g}: ledger read FAILED (exit {code})")));
            }
        }
        return Ok(Report::new("rollback", checks, EXIT_REFUSED));
    }

    checks.push(row(format!("rolling {} on {name} back to each host's previous image, through {play} (its order and its verification)", c.name)));
    checks.push(row(format!(
        "groups [{}] via {}",
        r.members.join(" "),
        t.detail
    )));
    let mut bad = false;
    let mut moved = 0usize;
    for g in &r.members {
        if push::want(repo, g, &r.var).is_none() {
            checks.push(row(format!("{g}: no {} in its pins.yml — {} was never deployed here, nothing rolled back, skipping", r.var, c.name)));
            continue;
        }
        if dry_run {
            let extra = vec![rollback_vars(&r.var, "<prior_ref>")];
            let args = push::deploy_args(repo, &inv, &r.play, &r.target_flag, g, None, &extra);
            let cmd = push::ansible_cmd(repo, "preflight", &args);
            checks.push(row(format!("{g}: DRY: would read /var/lib/goat/{}/deploy-history.jsonl on {g}, take the one prior_ref its hosts name, and run", r.ledger)));
            checks.push(row(format!("{g}: DRY: {}", cmd.line_from(repo))));
            continue;
        }
        let (before, before_status) = push::read_tails_status(repo, &inv, g, &r.ledger)?;
        if let Some(code) = before_status {
            return Err(goat_errors::coded(CODE, format!("{g}: the ledgers could not be read (exit {code}), so the earlier image is not known; nothing moved")).into());
        }
        let want = match target(&c.name, g, &tails(&before)) {
            Ok(w) => w,
            Err(why) => {
                return Err(goat_errors::coded(CODE, format!("{why}; nothing moved")).into())
            }
        };
        checks.push(row(format!(
            "{g}: back to {}",
            crate::inspect::short(&want)
        )));
        let extra = vec![rollback_vars(&r.var, &want)];
        let args = push::deploy_args(repo, &inv, &r.play, &r.target_flag, g, None, &extra);
        let mut cmd = push::ansible_cmd(repo, "preflight", &args);
        crate::registry_token::apply(repo, &mut cmd);
        crate::runner::phase(&format!("rollback:{g}"), &format!("{play} on {g}"), "");
        if !trunk.is_empty() {
            cmd.env(crate::fresh::TRUNK_ENV, &trunk);
        }
        // The ladder judges what is deployed; this goes back to what ran before.
        cmd.env(crate::ladder::CHECKED_ENV, "1");
        let out = cmd.output().map_err(|e| {
            goat_errors::coded(
                "GB-320",
                format!("could not start ansible-preflight.sh: {e}"),
            )
        })?;
        let text = format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        let recap: Vec<&str> = text
            .lines()
            .skip_while(|l| !l.contains("PLAY RECAP"))
            .skip(1)
            .take(8)
            .filter(|l| l.contains("ok="))
            .collect();
        for l in &recap {
            checks.push(row(format!("{g}: {}", l.trim())));
        }
        if !out.status.success() || recap.is_empty() {
            bad = true;
            let fatal: Vec<String> = text
                .lines()
                .filter(|l| l.contains("fatal:") || l.contains("REFUSE"))
                .take(3)
                .map(|l| l.chars().take(300).collect())
                .collect();
            checks.push(bad_row(format!(
                "{g}: rollback FAILED: {}",
                fatal.join(" | ")
            )));
        }
        let (rows, status) = push::read_tails_status(repo, &inv, g, &r.ledger)?;
        let (expected, _) = push::expected_hosts(repo, &t, g, &r.write_role).unwrap_or_default();
        let mut answered = BTreeSet::new();
        for tl in tails(&rows) {
            answered.insert(tl.host.clone());
            if tl.f("action") == "rollback"
                && tl.f("ref") == want
                && !before.lines().any(|b| b == tl.line)
            {
                moved += 1;
                checks.push(row(format!(
                    "{}: rolled back: {} -> {}",
                    tl.host,
                    crate::inspect::short(&tl.f("prior_ref")),
                    crate::inspect::short(&tl.f("ref"))
                )));
            } else {
                bad = true;
                let tail: String = tl
                    .line
                    .split_once(">>")
                    .map(|x| x.1)
                    .unwrap_or(&tl.line)
                    .trim()
                    .chars()
                    .take(140)
                    .collect();
                checks.push(bad_row(format!(
                    "{}: NOT rolled back — ledger tail: {tail}",
                    tl.host
                )));
            }
        }
        if let Some(code) = status {
            bad = true;
            checks.push(bad_row(format!("{g}: ledger read FAILED (exit {code})")));
        }
        for h in expected.iter().filter(|h| !answered.contains(*h)) {
            bad = true;
            checks.push(bad_row(format!(
                "{h}: NOT rolled back — no ledger row came back from this host"
            )));
        }
    }
    if !dry_run && moved == 0 && !bad {
        bad = true;
        checks.push(bad_row(format!(
            "{} on {goatnet}: nothing was rolled back — no group had a host",
            c.name
        )));
    }
    let verdict = match (dry_run, bad) {
        (true, _) => format!("{} on {goatnet}: DRY: nothing was read or changed", c.name),
        (false, true) => format!("{} on {goatnet}: NOT rolled back everywhere (see above)", c.name),
        (false, false) => format!("{} on {goatnet}: every host is on the image before, verified by {play}; the pin still names the one it left", c.name),
    };
    checks.push(if bad { bad_row(verdict) } else { row(verdict) });
    Ok(Report::new("rollback", checks, EXIT_NOT_CONVERGED))
}

#[cfg(test)]
mod tests {
    use super::*;

    const A: &str = "x@sha256:aaaa";
    const B: &str = "x@sha256:bbbb";

    fn t(host: &str, action: &str, rf: &str, prior: &str) -> Tail {
        Tail {
            host: host.into(),
            line: format!("{host} | CHANGED | rc=0 | (stdout) {{\"ts\": \"2026-12-04T00:00:00Z\", \"ref\": \"{rf}\", \"prior_ref\": \"{prior}\", \"action\": \"{action}\"}}"),
        }
    }

    #[test]
    fn a_pair_on_one_deploy_goes_back_to_its_prior() {
        assert_eq!(
            target(
                "postgres-spock",
                "g",
                &[t("a", "deploy", B, A), t("b", "deploy", B, A)]
            )
            .unwrap(),
            A
        );
    }

    #[test]
    fn a_failed_move_still_goes_back_to_its_prior() {
        assert_eq!(
            target(
                "postgres-spock",
                "g",
                &[t("a", "pending", B, A), t("b", "deploy", B, A)]
            )
            .unwrap(),
            A
        );
    }

    #[test]
    fn hosts_that_would_go_back_to_different_images_are_refused() {
        let e = target(
            "postgres-spock",
            "g",
            &[t("a", "deploy", B, A), t("b", "deploy", A, B)],
        )
        .unwrap_err();
        assert!(e.contains("different images"), "{e}");
    }

    #[test]
    fn a_second_rollback_is_refused() {
        let e = target("postgres-spock", "g", &[t("a", "rollback", A, B)]).unwrap_err();
        assert!(e.contains("already a rollback"), "{e}");
    }

    #[test]
    fn no_prior_and_no_rows_are_refused() {
        assert!(target("postgres-spock", "g", &[t("a", "deploy", B, "")])
            .unwrap_err()
            .contains("no prior_ref"));
        assert!(target("postgres-spock", "g", &[])
            .unwrap_err()
            .contains("no host answered"));
    }

    #[test]
    fn the_play_is_told_the_image_and_that_it_is_a_rollback() {
        let v: Value = serde_json::from_str(&rollback_vars("postgres_spock_image", A)).unwrap();
        assert_eq!(v["postgres_spock_image"], A);
        assert_eq!(v["rollback_row_action"], "rollback");
    }

    #[test]
    fn only_a_rollback_via_play_row_is_one() {
        let yes: Value = serde_json::from_str(r#"{"rollback_via": "play", "var": "v"}"#).unwrap();
        let no: Value = serde_json::from_str(r#"{"var": "v"}"#).unwrap();
        let release: Value =
            serde_json::from_str(r#"{"rollback_via": "play", "artifact_type": "release"}"#)
                .unwrap();
        assert!(of(&yes, "c").is_some());
        assert!(of(&no, "c").is_none());
        assert!(of(&release, "c").is_none());
    }
}
