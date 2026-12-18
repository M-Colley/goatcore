//! `goatbuilder migrate admin-stores` on one site: the real binary, the
//! checkout `deploy` succeeds in, and a play that answers for each step. No
//! host is touched.
//!
//! admin_stores.rs's own tests hold the order of the steps against a stand-in
//! for the whole host side. These hold the host side: the plays and the two
//! deploys it starts, the journal and the drill record a run leaves, and the
//! refusals made before any of them.

#[path = "common/deploy_world.rs"]
mod deploy_world;

use std::path::PathBuf;
use std::process::Output;

use deploy_world::{text, World, GROUP, PORTAL_REF};
use serde_json::Value;

const CONSOLE_REF: &str = "ghcr.io/example-org/goat-id-console:v1.4.0@sha256:5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e";
const RECORD: &str = "ops/drills/admin-stores-merge/record.json";
const LOCK: &str = "ops/scripts/goatnet-lock.py";
const STORES: &str = "ops/ansible/group_vars/dev_hosts/stores.yml";

/// The goatnet dev with its one site, also named dev, ready to migrate: the
/// portal and the ID console on its one host, the two values the site declares,
/// and a drill record.
fn world() -> World {
    let real = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let config =
        std::fs::read_to_string(real.join("ops/goatbuilder/fixtures/standup/goatbuilder.yaml"))
            .unwrap();
    assert!(config.contains("      - name: alpha\n"), "{config}");
    deploy_world::world(
        &[("portal", PORTAL_REF), ("id-admin-console", CONSOLE_REF)],
        &[
            (
                "ops/goatbuilder/goatbuilder.yaml",
                &config.replace("      - name: alpha\n", "      - name: dev\n"),
            ),
            (STORES, "admin_stores_shared_database: true\nadmin_stores_merge_offhost: \"192.0.2.20:/srv/dumps\"\n"),
            (RECORD, "{\"drill_goatnet\": \"dev\", \"verdict\": \"passed\"}\n"),
            // python3 runs it: the goatnet's lock is free.
            (LOCK, ""),
            // The console's deploy runs the site's Traefik play after its own.
            (
                "ops/ansible/lan-traefik-routes.yml",
                "- name: routes\n  hosts: \"{{ target }}\"\n  tasks: []\n",
            ),
        ],
    )
}

impl World {
    fn migrate(&self, extra: &[&str]) -> Output {
        let verb = ["migrate", "admin-stores", "dev", "--ack", "A Person"];
        self.run(&[&verb, extra].concat())
    }

    fn at(&self, p: &str) -> PathBuf {
        self.root.path().join(p)
    }

    /// The site's record in the journal.
    fn journal(&self) -> Value {
        let p = self.at("home/.goat/state/migrate-admin-stores-dev.json");
        let t = std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{}: {e}", p.display()));
        serde_json::from_str::<Value>(&t).unwrap()["sites"]["dev"].clone()
    }

    fn record(&self) -> Value {
        serde_json::from_str(&std::fs::read_to_string(self.repo.join(RECORD)).unwrap()).unwrap()
    }

    /// The plays that ran, in order: a migration step, or a play's file name.
    fn plays(&self) -> Vec<String> {
        self.calls()
            .lines()
            .filter(|l| l.contains("ansible-preflight.sh"))
            .map(|l| {
                let step = l.split("admin_stores_migrate_step=").nth(1);
                let file = l.split([' ', '/']).find(|w| w.ends_with(".yml"));
                let name = step.and_then(|s| s.split(' ').next()).or(file);
                name.unwrap_or(l).to_string()
            })
            .collect()
    }

    /// Refused with `code` and `why`, and nothing was asked of a host.
    fn refused_before_any_host(&self, o: &Output, code: &str, why: &str) {
        let t = text(o);
        assert!(!o.status.success(), "{t}");
        assert!(t.contains(code), "no {code} in:\n{t}");
        assert!(t.contains(why), "no \"{why}\" in:\n{t}");
        assert_eq!(self.plays(), Vec::<String>::new());
        assert!(!self
            .at("home/.goat/state/migrate-admin-stores-dev.json")
            .exists());
    }
}

const WHOLE_RUN: [&str; 9] = [
    "preflight",
    "backup",
    "stop",
    "merge",
    "portal-deploy.yml",
    "id-admin-console-deploy.yml",
    "lan-traefik-routes.yml",
    "health-portal",
    "health-console",
];

#[test]
fn a_site_that_moves_ran_every_play_in_order_and_is_done_in_the_journal() {
    let w = world();
    let o = w.migrate(&["--yes"]);
    let t = text(&o);
    assert_eq!(o.status.code(), Some(0), "{t}\n{}", w.calls());
    assert_eq!(w.plays(), WHOLE_RUN, "{}", w.calls());
    // Each step is told the site's group and the services it runs.
    for l in w.calls().lines().filter(|l| l.contains("migrate_step=")) {
        assert!(
            l.contains(&format!("target={GROUP}"))
                && l.contains("admin_stores_migrate_services=portal,console"),
            "{l}"
        );
        assert!(!l.contains("drill_goatnet"), "{l}");
    }
    let j = w.journal();
    assert_eq!(j["done"], true, "{j}");
    for svc in ["portal", "console"] {
        let down = j["healthy_at"][svc].as_i64().unwrap() - j["stopped_at"].as_i64().unwrap();
        assert_eq!(j["downtime_seconds"][svc], down, "{j}");
        assert!(t.contains(&format!("down {down} s")), "{t}");
    }
    // Only the drill writes into the drill record.
    assert_eq!(w.record().get("downtime"), None);

    let again = w.migrate(&["--yes"]);
    let t = text(&again);
    assert_eq!(again.status.code(), Some(0), "{t}");
    assert!(
        t.contains("dev: finished in an earlier run; skipped"),
        "{t}"
    );
    assert_eq!(w.plays(), WHOLE_RUN, "a finished site ran again");
}

#[test]
fn the_drill_tells_each_play_its_goatnet_and_writes_the_downtime_into_the_record() {
    let w = world();
    let o = w.migrate(&["--yes", "--drill"]);
    assert_eq!(o.status.code(), Some(0), "{}", text(&o));
    for l in w.calls().lines().filter(|l| l.contains("migrate_step=")) {
        assert!(l.contains("admin_stores_migrate_drill_goatnet=dev"), "{l}");
    }
    let (r, j) = (w.record(), w.journal());
    assert_eq!(r["verdict"], "passed", "a key of the record was lost: {r}");
    for svc in ["portal", "console"] {
        assert_eq!(
            r["downtime"]["dev"][format!("{svc}_seconds")],
            j["downtime_seconds"][svc],
            "{r}"
        );
    }
}

#[test]
fn a_dry_run_prints_the_plays_and_the_deploys_and_starts_none() {
    let w = world();
    let o = w.migrate(&["--dry-run"]);
    let t = text(&o);
    assert_eq!(o.status.code(), Some(0), "{t}");
    for step in ["preflight", "backup", "stop", "merge", "health-portal"] {
        assert!(
            t.contains(&format!("admin_stores_migrate_step={step}")),
            "no {step} in:\n{t}"
        );
    }
    assert!(
        t.contains("goatbuilder deploy --env dev --component id-admin-console --group dev_hosts --ack A Person"),
        "{t}"
    );
    assert_eq!(w.plays(), Vec::<String>::new());
    assert!(!w
        .at("home/.goat/state/migrate-admin-stores-dev.json")
        .exists());
}

/// drive.sh's own words, as Ansible quotes them, are what the operator is left
/// with; the services are down, so nothing is deployed.
#[test]
fn a_merge_that_stops_prints_drives_rollback_and_deploys_nothing() {
    let w = world();
    w.stub(
        "fail-merge",
        "fatal: [dev-core-a]: FAILED! => {\"stdout_lines\": [\"drive: STOPPED at merge portal: row counts differ\", \"drive: rollback: drive.sh rollback-merge portal\"]}\n",
    );
    let o = w.migrate(&["--yes"]);
    let t = text(&o);
    assert!(!o.status.success(), "{t}");
    for want in [
        "GB-596",
        "dev stopped at step 4 (merge): STOPPED at merge portal: row counts differ",
        "drive: rollback: drive.sh rollback-merge portal",
    ] {
        assert!(t.contains(want), "no \"{want}\" in:\n{t}");
    }
    assert_eq!(w.plays(), WHOLE_RUN[..4]);
    let j = w.journal();
    assert_eq!(j["done"], false, "{j}");
    assert_eq!(j["steps"]["merge"]["ok"], false, "{j}");
    assert!(j["stopped_at"].is_i64(), "{j}");
}

#[test]
fn a_deploy_that_fails_stops_the_site_and_the_next_run_starts_at_that_step() {
    let w = world();
    w.stub("fail-id-admin-console-deploy.yml", "fatal: the console\n");
    let o = w.migrate(&["--yes"]);
    let t = text(&o);
    assert!(!o.status.success(), "{t}");
    assert!(
        t.contains("dev stopped at step 6 (deploy): deploy of the ID console failed"),
        "{t}"
    );
    assert_eq!(w.plays(), WHOLE_RUN[..6]);

    std::fs::remove_file(w.at("stub/fail-id-admin-console-deploy.yml")).unwrap();
    let o = w.migrate(&["--yes"]);
    let t = text(&o);
    assert_eq!(o.status.code(), Some(0), "{t}");
    assert!(t.contains("starting at step 6 (deploy)"), "{t}");
    assert_eq!(w.plays()[6..], WHOLE_RUN[4..]);
    assert_eq!(w.journal()["done"], true);
}

#[test]
fn a_service_that_does_not_answer_healthy_is_named() {
    let w = world();
    w.stub("fail-health-console", "fatal: status 502\n");
    let o = w.migrate(&["--yes"]);
    let t = text(&o);
    assert!(!o.status.success(), "{t}");
    assert!(
        t.contains("dev stopped at step 7 (health): the ID console did not answer healthy"),
        "{t}"
    );
    let j = w.journal();
    assert!(j["downtime_seconds"]["portal"].is_i64(), "{j}");
    assert_eq!(j["downtime_seconds"].get("console"), None, "{j}");
}

#[test]
fn what_the_tree_does_not_declare_is_refused_before_any_host() {
    let w = world();
    let o = w.run(&["migrate", "admin-stores", "dev"]);
    w.refused_before_any_host(&o, "GB-008", "pass --yes without a terminal");
    let o = w.run(&["migrate", "admin-stores", "west", "--yes"]);
    w.refused_before_any_host(&o, "GB-241", "unknown environment \"west\"");

    std::fs::write(w.repo.join(STORES), "admin_stores_shared_database: false\n").unwrap();
    let o = w.migrate(&["--yes"]);
    w.refused_before_any_host(
        &o,
        "GB-592",
        "does not set admin_stores_shared_database: true (it reads false)",
    );
    assert!(
        text(&o).contains("sets no plain admin_stores_merge_offhost"),
        "{}",
        text(&o)
    );
}

#[test]
fn a_run_without_a_drill_record_or_a_drill_elsewhere_is_refused() {
    let w = world();
    std::fs::write(w.repo.join(RECORD), "{\"drill_goatnet\": \"west\"}\n").unwrap();
    let o = w.migrate(&["--yes", "--drill"]);
    w.refused_before_any_host(&o, "GB-592", "names as drill_goatnet (west)");
    std::fs::remove_file(w.repo.join(RECORD)).unwrap();
    let o = w.migrate(&["--yes"]);
    w.refused_before_any_host(&o, "GB-592", "no drill record at");
}

#[test]
fn a_service_whose_deploy_would_be_refused_is_refused_before_the_stop() {
    let w = world();
    std::fs::remove_file(w.repo.join("ops/ansible/lan-traefik-routes.yml")).unwrap();
    let o = w.migrate(&["--yes"]);
    w.refused_before_any_host(
        &o,
        "GB-592",
        "dev: the ID console deploy (step 6) would be refused",
    );
}

#[test]
fn a_goatnet_that_declares_no_sites_or_whose_lock_is_held_is_refused() {
    let w = world();
    let held = "import sys\nsys.exit('held by another person')\n";
    std::fs::write(w.repo.join(LOCK), held).unwrap();
    let o = w.migrate(&["--yes"]);
    w.refused_before_any_host(&o, "goatbuilder lock take dev", "held by another person");

    let p = w.repo.join("ops/goatbuilder/goatbuilder.yaml");
    let t = std::fs::read_to_string(&p).unwrap();
    let (a, rest) = t.split_once("    sites:\n").unwrap();
    let (_, b) = rest.split_once("promotion:\n").unwrap();
    std::fs::write(&p, format!("{a}promotion:\n{b}")).unwrap();
    let o = w.migrate(&["--yes"]);
    w.refused_before_any_host(&o, "GB-592", "declares no sites");
}
