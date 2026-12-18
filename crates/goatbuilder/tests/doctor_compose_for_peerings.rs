//! `goatbuilder doctor --env <env>`: an environment that declares a peering
//! needs docker compose on the machine that runs goatbuilder, for federate's
//! phase 12 (GB-543). It runs `docker compose version` there and nothing else:
//! a stand-in `docker` first on PATH answers for it.

#[path = "common/coverage.rs"]
mod coverage;

use std::path::Path;
use std::process::Command;

fn write(root: &Path, rel: &str, text: &str) {
    let p = root.join(rel);
    std::fs::create_dir_all(p.parent().unwrap()).unwrap();
    std::fs::write(p, text).unwrap();
}

const CONFIG: &str = r#"schema: goatbuilder/v1
repo: {source: example-org/example-repo, image_namespace: ghcr.io/example-org}
components:
  netbird-mgmt: {declared_in: ops/pins/fleet-pins.yaml}
environments:
  - name: zagros
    converger: push-ansible
    sites:
      - name: alpha
        role: founder
        classes:
          core: {}
          edge: {}
  - name: pasture
    converger: push-ansible
PEERINGSpromotion:
  path:
    - {name: zagros, kind: rung, environment: zagros}
"#;

/// A checkout whose goatbuilder.yaml declares `peerings`, and a stand-in
/// `docker` that answers `docker compose version` with `compose`.
fn checkout(peerings: &str, compose: &str) -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    write(
        t.path(),
        "ops/goatbuilder/goatbuilder.yaml",
        &CONFIG.replace("PEERINGS", peerings),
    );
    write(t.path(), "bin/docker", &format!("#!/bin/sh\n{compose}\n"));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(
            t.path().join("bin/docker"),
            std::fs::Permissions::from_mode(0o755),
        )
        .unwrap();
    }
    t
}

fn rows(root: &Path, env: &str) -> Vec<serde_json::Value> {
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args([
            "-o",
            "json",
            "doctor",
            "-C",
            root.to_str().unwrap(),
            "--env",
            env,
        ])
        .env_clear()
        .envs(coverage::profile())
        .env(
            "PATH",
            format!(
                "{}:{}",
                root.join("bin").display(),
                std::env::var("PATH").unwrap_or_default()
            ),
        )
        .env("HOME", root.join("home"))
        .env("GOAT_DEPLOY_OFFLINE", "1")
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .output()
        .expect("run goatbuilder");
    let out = String::from_utf8_lossy(&o.stdout);
    let v: serde_json::Value = serde_json::from_str(&out)
        .unwrap_or_else(|e| panic!("{e}: {out}{}", String::from_utf8_lossy(&o.stderr)));
    v["checks"].as_array().unwrap().clone()
}

fn row<'a>(rows: &'a [serde_json::Value], name: &str) -> Option<&'a serde_json::Value> {
    rows.iter().find(|r| r["name"] == name)
}

const PEERING: &str =
    "peerings:\n  - {with: hello-ally, environment: zagros, site: alpha, edge_class: edge}\n";

#[cfg(unix)]
#[test]
fn a_peering_environment_with_compose_passes_the_row() {
    let t = checkout(PEERING, "echo 'Docker Compose version v2.29.1'");
    let r = rows(t.path(), "zagros");
    let c = row(&r, "env:zagros:docker-compose").unwrap_or_else(|| panic!("no compose row: {r:?}"));
    assert_eq!(c["ok"], true, "{c}");
    assert!(c["detail"].as_str().unwrap().contains("v2.29.1"), "{c}");
}

#[cfg(unix)]
#[test]
fn a_peering_environment_without_compose_is_refused_with_gb_543() {
    let t = checkout(
        PEERING,
        "echo \"docker: 'compose' is not a docker command.\" >&2; exit 1",
    );
    let r = rows(t.path(), "zagros");
    let c = row(&r, "env:zagros:docker-compose").unwrap_or_else(|| panic!("no compose row: {r:?}"));
    assert_eq!(c["ok"], false, "{c}");
    assert!(c["detail"].as_str().unwrap().starts_with("GB-543 "), "{c}");
}

#[cfg(unix)]
#[test]
fn an_environment_without_a_peering_has_no_compose_row() {
    let t = checkout(PEERING, "exit 1");
    let r = rows(t.path(), "pasture");
    assert!(row(&r, "env:pasture:docker-compose").is_none(), "{r:?}");
    let t = checkout("", "exit 1");
    let r = rows(t.path(), "zagros");
    assert!(row(&r, "env:zagros:docker-compose").is_none(), "{r:?}");
}
