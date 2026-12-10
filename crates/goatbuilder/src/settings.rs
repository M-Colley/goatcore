//! What a project declares about how it is deployed, read once and in one order
//! (docs/design/goatbuilder-portability.md): the environment variable a person
//! can set for one command, then `ops/goatbuilder/goatbuilder.yaml`, then a value
//! that names nobody's project.

use std::path::Path;

use crate::config;

fn declared(repo: &Path) -> Option<serde_json::Value> {
    config::load_value(&repo.join("ops/goatbuilder/goatbuilder.yaml")).ok()
}

fn deploy_field(v: &serde_json::Value, key: &str) -> Option<String> {
    let got = v
        .get("deploy")?
        .get(key)?
        .as_str()
        .filter(|s| !s.is_empty())
        .map(String::from);
    if got.is_some() {
        crate::progress::setting(&format!("deploy.{key}"), "ops/goatbuilder/goatbuilder.yaml");
    }
    got
}

/// The environment variable `k`, noted at debug when it is set (its name only).
fn env_noted(env: &dyn Fn(&str) -> Option<String>, k: &str) -> Option<String> {
    let got = env(k).filter(|s| !s.is_empty());
    if got.is_some() {
        crate::progress::setting(k, "the environment");
    }
    got
}

/// The AWS profile a run uses: `GOAT_AWS_PROFILE`, then `deploy.aws_profile`,
/// then `default`, the name the AWS tools themselves fall back to.
pub fn aws_profile(repo: &Path) -> String {
    aws_profile_with(repo, &|k| std::env::var(k).ok())
}

/// `aws_profile` with the environment read through `env`, so a test can pass its
/// own instead of changing the process's, which other tests read in parallel.
pub fn aws_profile_with(repo: &Path, env: &dyn Fn(&str) -> Option<String>) -> String {
    env_noted(env, "GOAT_AWS_PROFILE")
        .or_else(|| declared(repo).and_then(|v| deploy_field(&v, "aws_profile")))
        .unwrap_or_else(|| "default".to_string())
}

/// The account a new machine is first reached as: `deploy.ssh_user`, then the
/// goatlite `lite.ssh_user`. `None` when the project declares neither: a plan
/// prints a placeholder and a real run refuses, because no name is right for
/// every project's machines.
pub fn ssh_user(repo: &Path) -> Option<String> {
    let v = declared(repo)?;
    deploy_field(&v, "ssh_user").or_else(|| {
        v.get("lite")?
            .get("ssh_user")?
            .as_str()
            .filter(|s| !s.is_empty())
            .map(String::from)
    })
}

/// Where this machine keeps a project's local state (CA keys, run logs) as the
/// project declares it, `~` and all: `deploy.state_dir`, else `~/.goat/state`.
pub fn state_dir(repo: &Path) -> String {
    declared(repo)
        .and_then(|v| deploy_field(&v, "state_dir"))
        .unwrap_or_else(|| "~/.goat/state".to_string())
}

/// `deploy.cloud: none`: the project declares no cloud account, so no play may
/// ask for one. `goatbuilder grow` writes it for a goatlite on its LAN
/// (docs/design/goatlite-growth.md §6); undeclared, nothing changes.
pub fn declares_no_cloud(repo: &Path) -> bool {
    declared(repo)
        .and_then(|v| deploy_field(&v, "cloud"))
        .as_deref()
        == Some("none")
}

/// Whether goatbuilder's Ansible calls set `GOAT_AWS_MODE=none` for this
/// checkout: it needs no AWS and the person set no `GOAT_AWS_MODE` of their own
/// (an empty one is unset). `env` is read instead of the process's, so a test
/// can pass its own.
pub fn sets_aws_mode_none_with(repo: &Path, env: &dyn Fn(&str) -> Option<String>) -> bool {
    env("GOAT_AWS_MODE").filter(|s| !s.is_empty()).is_none() && needs_no_aws(repo)
}

/// No play of this checkout needs AWS: it declares `deploy.cloud: none`, or it
/// is a goatlite (`goatlite.yaml` with `preset: lite`) without a `lite.internet`
/// block, so its one box is reached on the LAN. `ops/scripts/with-aws` picks
/// aws-vault whenever aws-vault is installed (ADR 1204) unless `GOAT_AWS_MODE`
/// says otherwise, so every Ansible call goatbuilder makes for such a checkout
/// sets `GOAT_AWS_MODE=none`, as the standup's plays do.
pub fn needs_no_aws(repo: &Path) -> bool {
    if declares_no_cloud(repo) {
        return true;
    }
    config::load_value(&repo.join("goatlite.yaml"))
        .ok()
        .is_some_and(|v| {
            v.get("preset").and_then(|p| p.as_str()) == Some("lite")
                && v.get("lite")
                    .is_some_and(|l| l.get("internet").is_none_or(|i| i.is_null()))
        })
}

/// `deploy.owner`: the goatnet's first administrator, as `goatbuilder grow`
/// carries it from `lite.admin`. `None` when undeclared (the standup then reads
/// `$OWNER_EMAIL`, as before).
pub fn deploy_owner(repo: &Path) -> Option<String> {
    declared(repo).and_then(|v| deploy_field(&v, "owner"))
}

/// `deploy.cross_goatnet: false`: the project takes no part in the cross-goatnet
/// surfaces, so standup phase 14 does not reach other goatnets' boxes. Only an
/// explicit `false` counts; undeclared, phase 14 runs as before.
pub fn declares_no_cross_goatnet(repo: &Path) -> bool {
    declared(repo).and_then(|v| v.get("deploy")?.get("cross_goatnet")?.as_bool()) == Some(false)
}

/// `state_dir` with `~` expanded, for a path this process opens.
pub fn state_dir_abs(repo: &Path) -> String {
    expand(&state_dir(repo))
}

/// The append-only audit log the signing tools write (`cert-sign`,
/// `intent-sign`, `name-snapshot-sign`), as the project declares its state
/// directory, `~` and all: `ca-audit.jsonl` beside `state_dir`. Every call
/// names it with `--audit-log`, so the file does not depend on a default
/// built into the tool (`ops/scripts/project-setting.sh ca-audit-log` is the
/// same rule for the shell drivers).
pub fn ca_audit_log(repo: &Path) -> String {
    beside_state(&state_dir(repo))
}

fn beside_state(state: &str) -> String {
    match state.trim_end_matches('/').rsplit_once('/') {
        Some((parent, _)) => format!("{parent}/ca-audit.jsonl"),
        None => "./ca-audit.jsonl".to_string(),
    }
}

/// `p` with a leading `~/` as `$HOME`.
pub fn expand(p: &str) -> String {
    expand_under(p, &std::env::var("HOME").unwrap_or_default())
}

/// `p` with a leading `~/` as `home`, for a caller that resolves the home
/// directory itself.
pub fn expand_under(p: &str, home: &str) -> String {
    match p.strip_prefix("~/") {
        Some(rest) => format!("{home}/{rest}"),
        None => p.to_string(),
    }
}

/// The values a verb reads where it has no checkout path in hand, read once at
/// start from the checkout the run uses.
static GLOBAL: std::sync::OnceLock<(Option<String>, String)> = std::sync::OnceLock::new();

pub fn init(repo: &Path) {
    let _ = GLOBAL.set((ghcr_org(repo), state_dir(repo)));
}

/// `ghcr_org` for the checkout `init` read. `GHCR_ORG` still wins.
pub fn ghcr_org_global() -> Option<String> {
    #[cfg(test)]
    init(&Path::new(env!("CARGO_MANIFEST_DIR")).join("../.."));
    std::env::var("GHCR_ORG")
        .ok()
        .filter(|s| !s.is_empty())
        .or_else(|| GLOBAL.get().and_then(|g| g.0.clone()))
}

/// `state_dir_abs` for the checkout `init` read.
pub fn state_dir_abs_global() -> String {
    #[cfg(test)]
    init(&Path::new(env!("CARGO_MANIFEST_DIR")).join("../.."));
    expand(GLOBAL.get().map_or("~/.goat/state", |g| g.1.as_str()))
}

/// `ca_audit_log` with `~` expanded, for the checkout `init` read.
pub fn ca_audit_log_abs_global() -> String {
    beside_state(&state_dir_abs_global())
}

/// The registry namespace images are published under (`repo.image_namespace`).
pub fn image_namespace(repo: &Path) -> String {
    declared(repo)
        .and_then(|v| {
            v.get("repo")?
                .get("image_namespace")?
                .as_str()
                .map(String::from)
        })
        .unwrap_or_else(|| "<repo.image_namespace>".to_string())
}

/// The declared AWS profile alone, for a caller that resolves the environment itself.
pub fn declared_aws_profile(repo: &Path) -> Option<String> {
    declared(repo).and_then(|v| deploy_field(&v, "aws_profile"))
}

/// The organisation in a `ghcr.io/<org>` image namespace: `GHCR_ORG`, then
/// `repo.image_namespace`. `None` for another registry, whose references have
/// no `{{ ghcr_org }}` form to write.
pub fn ghcr_org(repo: &Path) -> Option<String> {
    ghcr_org_with(repo, &|k| std::env::var(k).ok())
}

/// `ghcr_org` with the environment read through `env` (see `aws_profile_with`).
pub fn ghcr_org_with(repo: &Path, env: &dyn Fn(&str) -> Option<String>) -> Option<String> {
    env_noted(env, "GHCR_ORG").or_else(|| {
        let v = declared(repo)?;
        v.get("repo")?
            .get("image_namespace")?
            .as_str()?
            .strip_prefix("ghcr.io/")
            .map(String::from)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn checkout(yaml: &str) -> tempfile::TempDir {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(t.path().join("ops/goatbuilder")).unwrap();
        std::fs::write(t.path().join("ops/goatbuilder/goatbuilder.yaml"), yaml).unwrap();
        t
    }

    #[test]
    fn the_ssh_user_is_what_the_project_declares_and_nothing_when_it_declares_none() {
        assert_eq!(
            ssh_user(checkout("deploy: {ssh_user: ops}\n").path()).as_deref(),
            Some("ops")
        );
        assert_eq!(
            ssh_user(checkout("lite: {ssh_user: pat}\n").path()).as_deref(),
            Some("pat")
        );
        assert_eq!(
            ssh_user(checkout("deploy: {ssh_user: ops}\nlite: {ssh_user: pat}\n").path())
                .as_deref(),
            Some("ops")
        );
        assert_eq!(ssh_user(checkout("repo: {source: a/b}\n").path()), None);
        assert_eq!(ssh_user(Path::new("/no/such/checkout")), None);
    }

    #[test]
    fn the_state_dir_is_declared_or_neutral() {
        assert_eq!(
            state_dir(checkout("deploy: {state_dir: ~/.acme/state}\n").path()),
            "~/.acme/state"
        );
        assert_eq!(
            state_dir(checkout("repo: {source: a/b}\n").path()),
            "~/.goat/state"
        );
        assert!(state_dir_abs(checkout("deploy: {state_dir: /srv/s}\n").path()) == "/srv/s");
    }

    #[test]
    fn the_audit_log_sits_beside_the_state_dir() {
        assert_eq!(
            ca_audit_log(checkout("deploy: {state_dir: ~/.acme/state}\n").path()),
            "~/.acme/ca-audit.jsonl"
        );
        assert_eq!(
            ca_audit_log(checkout("repo: {source: a/b}\n").path()),
            "~/.goat/ca-audit.jsonl"
        );
        assert_eq!(beside_state("/srv/s/"), "/srv/ca-audit.jsonl");
        assert_eq!(beside_state("state"), "./ca-audit.jsonl");
    }

    /// A LAN goatlite, or a project that declares no cloud, needs no AWS; a
    /// goatlite on the internet, or a project that declares nothing, may.
    #[test]
    fn a_lan_goatlite_or_a_project_without_cloud_needs_no_aws() {
        let lite = |yaml: &str| {
            let t = tempfile::tempdir().unwrap();
            std::fs::write(t.path().join("goatlite.yaml"), yaml).unwrap();
            t
        };
        assert!(needs_no_aws(
            lite("schema: goatbuilder/v1\npreset: lite\nlite: {name: pasture, host: 192.0.2.10}\n")
                .path()
        ));
        assert!(!needs_no_aws(
            lite("preset: lite\nlite: {name: pasture, internet: {domain: example.org}}\n").path()
        ));
        assert!(!needs_no_aws(
            lite("preset: full\nlite: {name: pasture}\n").path()
        ));
        assert!(needs_no_aws(checkout("deploy: {cloud: none}\n").path()));
        assert!(!needs_no_aws(
            checkout("deploy: {aws_profile: acme}\n").path()
        ));
        assert!(!needs_no_aws(Path::new("/no/such/checkout")));
        // The person's own GOAT_AWS_MODE is kept; an empty one is unset.
        let t = checkout("deploy: {cloud: none}\n");
        assert!(sets_aws_mode_none_with(t.path(), &|_| None));
        assert!(sets_aws_mode_none_with(t.path(), &|_| Some(String::new())));
        assert!(!sets_aws_mode_none_with(t.path(), &|_| Some(
            "aws-vault".to_string()
        )));
        assert!(!sets_aws_mode_none_with(
            checkout("repo: {source: a/b}\n").path(),
            &|_| None
        ));
    }

    // The environment is passed in, never set: other tests read the process's in parallel.
    #[test]
    fn the_environment_wins_then_the_declaration_then_a_neutral_name() {
        let t =
            checkout("repo: {image_namespace: ghcr.io/acme}\ndeploy: {aws_profile: acme-prod}\n");
        let other = checkout("repo: {image_namespace: registry.example.org/acme}\n");
        let none = |_: &str| None;
        assert_eq!(aws_profile_with(t.path(), &none), "acme-prod");
        assert_eq!(aws_profile_with(other.path(), &none), "default");
        assert_eq!(ghcr_org_with(t.path(), &none).as_deref(), Some("acme"));
        assert_eq!(ghcr_org_with(other.path(), &none), None);
        let set = |k: &str| match k {
            "GOAT_AWS_PROFILE" => Some("just-this-once".to_string()),
            "GHCR_ORG" => Some("elsewhere".to_string()),
            _ => None,
        };
        assert_eq!(aws_profile_with(t.path(), &set), "just-this-once");
        assert_eq!(
            ghcr_org_with(other.path(), &set).as_deref(),
            Some("elsewhere")
        );
        let empty = |_: &str| Some(String::new());
        assert_eq!(
            aws_profile_with(t.path(), &empty),
            "acme-prod",
            "an empty variable is unset"
        );
    }
}
