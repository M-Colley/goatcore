//! `goatbuilder deploy` when it succeeds: the real binary, a stand-in checkout,
//! and a stubbed ansible that plays clean and answers with the ledger row the
//! play would write. No host is touched.
//!
//! Most deploy tests are refusals or dry runs; the C11 stand-ins accept exit 3,
//! because their recorder prints no play recap. These hold the success path to
//! what an operator reads: exit 0, the text and `-o json` naming what was
//! deployed where, the post-deploy verify reached and its verdict, and the run
//! record the run leaves.

#[path = "common/deploy_world.rs"]
mod deploy_world;

use std::process::Output;

use deploy_world::{text, World, GROUP, HOST, PORTAL_REF};

const DIGEST: &str = "sha256:3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c";

/// One component, portal, whose play writes a ledger row that names its
/// declared ref.
fn world() -> World {
    deploy_world::world(&[("portal", PORTAL_REF)], &[])
}

impl World {
    fn deploy(&self, extra: &[&str]) -> Output {
        let deploy = [
            "deploy",
            "--env",
            "dev",
            "--component",
            "portal",
            "--ack",
            "A Person",
            "--yes",
        ];
        self.run(&[extra, &deploy].concat())
    }

    /// Every run.json under the run's home.
    fn records(&self) -> Vec<serde_json::Value> {
        let runs = self.root.path().join("home/.goat/state/runs");
        let Ok(rd) = std::fs::read_dir(runs) else {
            return Vec::new();
        };
        let mut v: Vec<serde_json::Value> = rd
            .flatten()
            .filter_map(|e| std::fs::read_to_string(e.path().join("run.json")).ok())
            .map(|t| serde_json::from_str(&t).unwrap())
            .collect();
        v.sort_by_key(|r| r["id"].as_str().unwrap_or("").to_string());
        v
    }
}

/// A deploy whose play runs clean and whose host's ledger then names the
/// declared ref exits 0, and says so: the ref deployed, the group, the recap,
/// the host converged on the digest by this run, and the verdict.
#[test]
fn a_deploy_that_converges_exits_0_and_names_what_it_deployed() {
    let w = world();
    let out = w.deploy(&["-o", "table"]);
    let t = text(&out);
    assert_eq!(out.status.code(), Some(0), "{t}");
    // It ran the play on the group, then read the host's ledger.
    let calls = w.calls();
    // The transport phase reached the stand-in, not a netbird on this machine.
    assert!(
        calls.lines().any(|l| l == "netbird status"),
        "netbird status was not answered by the stand-in:\n{calls}"
    );
    assert!(
        calls.lines().any(|l| l.contains("ansible-preflight.sh")
            && l.contains("portal-deploy.yml")
            && l.contains(&format!("target={GROUP}"))),
        "no play on {GROUP}:\n{calls}"
    );
    assert!(
        calls
            .lines()
            .filter(|l| l.contains(" ansible ") && l.contains("deploy-history.jsonl"))
            .count()
            >= 2,
        "the ledger was not read before and after the play:\n{calls}"
    );
    for want in [
        format!("deploying {PORTAL_REF}"),
        format!("{HOST} : ok=3 changed=1 unreachable=0 failed=0"),
        format!("converged on {DIGEST}"),
        // The host had no ledger before the play, so this run wrote the row.
        "ledger row written by this run".to_string(),
        "portal on dev: every host's ledger names the declared ref".to_string(),
    ] {
        assert!(t.contains(&want), "the page does not say {want:?}:\n{t}");
    }
    // No command failed, the secrets posture probe included.
    assert!(!t.contains("NOT converged") && !t.contains("FAILED"), "{t}");
}

/// The same run under `-o json`: one report, exit 0, ok, every row ok, and rows
/// that name the deploy, the recap, the host's convergence and the verdict.
#[test]
fn a_deploy_that_converges_reports_it_in_json() {
    let w = world();
    let out = w.deploy(&["-o", "json"]);
    assert_eq!(out.status.code(), Some(0), "{}", text(&out));
    let v: serde_json::Value = serde_json::from_slice(&out.stdout)
        .unwrap_or_else(|e| panic!("stdout is not one JSON report: {e}\n{}", text(&out)));
    assert_eq!(v["verb"], "deploy", "{v}");
    assert_eq!(v["ok"], true, "{v}");
    assert_eq!(v["exit"], 0, "{v}");
    let rows = v["checks"].as_array().unwrap();
    assert!(rows.iter().all(|c| c["ok"] == true), "a row is not ok: {v}");
    let row = |name: &str| {
        rows.iter()
            .find(|c| c["name"] == name)
            .unwrap_or_else(|| panic!("no row {name}: {v}"))
    };
    assert!(row(&format!("dev/{GROUP}/deploy"))["detail"]
        .as_str()
        .unwrap()
        .contains(PORTAL_REF));
    assert!(row(&format!("dev/{GROUP}/recap"))["detail"]
        .as_str()
        .unwrap()
        .contains("failed=0"));
    let host = row(&format!("dev/{HOST}"))["detail"].as_str().unwrap();
    assert!(host.contains(&format!("converged on {DIGEST}")), "{host}");
    assert!(row("dev/portal")["detail"]
        .as_str()
        .unwrap()
        .contains("every host's ledger names the declared ref"));
}

/// The post-deploy verify is reached and decides the outcome: the same clean
/// play, but a ledger row that names another digest, exits 3 and names the
/// host NOT converged on that row. A deploy that skipped verify would pass
/// this play.
#[test]
fn the_verify_after_the_play_decides_the_outcome() {
    let w = world();
    let row = std::fs::read_to_string(w.root.path().join("stub/row-portal")).unwrap();
    w.stub(
        "row-portal",
        &row.replace(
            DIGEST,
            "sha256:4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d",
        ),
    );
    let out = w.deploy(&["-o", "table"]);
    let t = text(&out);
    assert_eq!(out.status.code(), Some(3), "{t}");
    assert!(
        t.contains(&format!("{HOST} : ok=3")),
        "the play did not run: {t}"
    );
    // "ledger tail" is the verdict for a finished deploy row that names
    // another digest; a row naming the declared digest but not finished gets
    // other words. The digest itself is not on the page: the tail shown is
    // cut to 140 characters, which ends inside the ref.
    assert!(
        t.lines().any(|l| l.contains(&format!("dev/{HOST}"))
            && l.contains("NOT converged — ledger tail")
            && l.contains(r#""action": "deploy""#)),
        "the host's row is not the other-digest verdict: {t}"
    );
    assert!(
        !t.contains("every host's ledger names the declared ref"),
        "{t}"
    );
}

/// The run leaves one record: verb deploy, the command line it was given (the
/// component and the goatnet), exit 0, and its commands under their phases:
/// the play on the group's target under `deploy:<group>`, and the ledger read
/// under `verify:<group>`, which ran (it carries commands and no skip verdict).
#[test]
fn a_deploy_that_converges_leaves_its_run_record() {
    let w = world();
    let out = w.deploy(&["-o", "table"]);
    assert_eq!(out.status.code(), Some(0), "{}", text(&out));
    let recs = w.records();
    assert_eq!(recs.len(), 1, "{recs:?}");
    let r = &recs[0];
    assert_eq!(r["verb"], "deploy", "{r}");
    assert_eq!(r["exit"], 0, "{r}");
    let args: Vec<&str> = r["args"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|a| a.as_str())
        .collect();
    for (flag, val) in [("--component", "portal"), ("--env", "dev")] {
        assert!(
            args.windows(2).any(|p| p == [flag, val]),
            "the record's args do not name {flag} {val}: {args:?}"
        );
    }
    let cmds = r["commands"].as_array().unwrap();
    let play = cmds
        .iter()
        .find(|c| {
            c["command"]
                .as_str()
                .is_some_and(|l| l.contains("ansible-preflight.sh"))
        })
        .unwrap_or_else(|| panic!("no play in the record: {r}"));
    assert_eq!(play["phase"], format!("deploy:{GROUP}"), "{play}");
    assert_eq!(play["exit"], 0, "{play}");
    let line = play["command"].as_str().unwrap();
    assert!(
        line.contains("portal-deploy.yml") && line.contains(&format!("target={GROUP}")),
        "{line}"
    );
    let phases = r["phases"].as_array().unwrap();
    // Every phase exited cleanly, the secrets probe's transport phase included.
    let transport = phases
        .iter()
        .find(|p| p["id"] == "transport")
        .unwrap_or_else(|| panic!("no transport phase: {r}"));
    assert_eq!(transport["exit"], 0, "{transport}");
    let verify = phases
        .iter()
        .find(|p| p["id"] == format!("verify:{GROUP}"))
        .unwrap_or_else(|| panic!("no verify phase: {r}"));
    assert!(
        verify["commands"].as_u64().unwrap_or(0) > 0 && verify["verdict"].is_null(),
        "verify did not run: {verify}"
    );
    assert!(
        cmds.iter().any(|c| c["phase"] == format!("verify:{GROUP}")
            && c["command"]
                .as_str()
                .is_some_and(|l| l.contains("deploy-history.jsonl"))),
        "the verify phase did not read the ledger: {r}"
    );
}
