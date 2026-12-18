//! The end-state model and the service ledgers the converge steps read.

use super::*;

/// The end-state model's script, relative to the checkout.
pub(super) const MODEL: &str = "ops/goatbuilder/endstate/endstate.py";

/// The end-state model's services at `site` (`endstate.py model <site>`),
/// or why the model could not be read: the script is not in the checkout,
/// would not start, failed, or printed no services.
pub(crate) fn model_services(
    repo: &Path,
    site: &str,
) -> std::result::Result<serde_json::Map<String, serde_json::Value>, String> {
    let shown = format!("{MODEL} model {site}");
    let script = repo.join(MODEL);
    if !script.is_file() {
        return Err(format!("{MODEL} is not in this checkout"));
    }
    let python = crate::endstate::python();
    let out = Cmd::new(&python)
        .arg(&script)
        .args(["model", site, "--root"])
        .arg(repo)
        .current_dir(repo)
        .output()
        .map_err(|e| format!("cannot run {python} for {shown}: {e}"))?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr);
        let last = err
            .lines()
            .rev()
            .find(|l| !l.trim().is_empty())
            .unwrap_or("")
            .trim();
        let how = out
            .status
            .code()
            .map_or("it was killed".to_string(), |c| format!("exit {c}"));
        return Err(format!(
            "{shown} failed ({how}){}",
            if last.is_empty() {
                String::new()
            } else {
                format!(": {last}")
            }
        ));
    }
    let model = serde_json::from_slice::<serde_json::Value>(&out.stdout)
        .map_err(|_| format!("{shown} printed no model"))?;
    match model.get("services").and_then(|s| s.as_object()) {
        Some(services) => Ok(services.clone()),
        None => Err(format!("{shown} printed no services")),
    }
}

/// The health publishers join-node deploys at a joining site's core node, in
/// the order it runs them, each with its play. The service names are the
/// end-state catalog's (ops/goatbuilder/endstate/catalog.yaml).
pub(super) const PUBLISHERS: [(&str, &str); 9] = [
    ("fabric-health", "fabric-health-deploy.yml"),
    ("mesh-health", "mesh-health-deploy.yml"),
    ("peer-health", "peer-health-deploy.yml"),
    ("node-net-health", "node-net-health-deploy.yml"),
    ("ntp-health-pub", "ntp-health-pub-deploy.yml"),
    ("presence-health", "presence-health-deploy.yml"),
    ("time-health", "time-health-deploy.yml"),
    ("consistency-health", "consistency-health-deploy.yml"),
    ("fabric-crawler", "fabric-crawler-deploy.yml"),
];

/// The site's own object store and audit writer join-node deploys at a
/// joining site's core node (gate row I3, #725), in the order it runs them:
/// the audit subscriber writes into MinIO. End-state catalog names.
pub(super) const SITE_STORAGE: [(&str, &str); 2] = [
    ("minio", "minio-bootstrap.yml"),
    ("audit-subscriber", "audit-subscriber-deploy.yml"),
];

/// The LAN zone a joining site's lan-coredns serves, as lan-coredns-deploy.yml
/// reads it: `ops/dns/<site_id>/<lan_dns_zone, else <site_id>.lan>.hosts`,
/// carrying the name its smoke test asks, `mgmt-<site_id>-01.<zone>`. Absent,
/// or without that name, the play stops partway through phase 13, so the run
/// is refused before any phase (GB-520). The file must also resolve the site's
/// own sign-in name, `oauth2.<site_id>.<zone>`, to the node's address there
/// (GB-584). A site_id or zone given as a template is not resolved here; the
/// play stays the judge of those.
pub(super) fn lan_zone_file(
    repo: &Path,
    site: &str,
    site_group: &str,
    says: &dyn Fn(&str) -> Option<String>,
) -> Result<()> {
    let id = match says("site_id") {
        Some(id) => id,
        None if has_var(repo, site_group, "site_id") => return Ok(()),
        None => site.to_string(),
    };
    let zone = match crate::federate::preflight::group_var(repo, site_group, "lan_dns_zone")
        .or_else(|| crate::federate::preflight::group_var(repo, "all", "lan_dns_zone"))
    {
        Some(z) => z,
        None if has_var(repo, site_group, "lan_dns_zone") => return Ok(()),
        None => format!("{id}.lan"),
    };
    let rel = format!("ops/dns/{id}/{zone}.hosts");
    let name = format!("mgmt-{id}-01.{zone}");
    let fix = format!("Write it in hosts-file form (address, then names), with {name} at the node's LAN address (lan_bind_ip), or turn lan_coredns_enabled off in group_vars/{site_group}/ (or declare lan-coredns absent at {site} in ops/pins/fleet-pins.yaml) with its reason");
    let Ok(text) = std::fs::read_to_string(repo.join(&rel)) else {
        return Err(goat_errors::coded("GB-520", format!("{site} declares its LAN DNS (lan-coredns), and {rel}, the zone lan-coredns-deploy.yml serves, is not in this checkout. {fix}")).into());
    };
    let lines: Vec<Vec<&str>> = text
        .lines()
        .map(|l| {
            l.split('#')
                .next()
                .unwrap_or("")
                .split_whitespace()
                .collect()
        })
        .filter(|f: &Vec<&str>| f.len() > 1)
        .collect();
    let at = |n: &str| lines.iter().find(|f| f[1..].contains(&n)).map(|f| f[0]);
    let Some(addr) = at(&name) else {
        return Err(goat_errors::coded("GB-520", format!("{site} declares its LAN DNS (lan-coredns), and {rel} carries no {name}, the name the play's smoke test asks. {fix}")).into());
    };
    // The site serves its identity pages under its own name, where its dashboard
    // and every fence sign in (AUTH_AUTHORITY https://oauth2.<site_id>.<zone>/).
    let issuer = format!("oauth2.{id}.{zone}");
    if at(&issuer) != Some(addr) {
        let now = at(&issuer)
            .map(|a| format!(" (it has it at {a})"))
            .unwrap_or_default();
        return Err(goat_errors::coded("GB-584", format!("{site} declares its LAN DNS (lan-coredns), and {rel} does not resolve {issuer}, the site's own sign-in name, to the node's address {addr}{now}: its dashboard and fences would send every sign-in to a name nothing answers. Add the line `{addr}    {issuer}` to {rel}, then run join-node again. Nothing was changed")).into());
    }
    Ok(())
}

/// Whether a group's vars, or all's, set `key` at all, resolved or not (a template).
fn has_var(repo: &Path, group: &str, key: &str) -> bool {
    [group, "all"]
        .iter()
        .flat_map(|g| crate::federate::preflight::group_files(repo, g))
        .any(|f| {
            std::fs::read_to_string(f)
                .ok()
                .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
                .is_some_and(|d| d.get(key).is_some())
        })
}

/// The site services join-node deploys at a joining site's core node that
/// write no identity client and need nothing only the founder or the hub
/// has (gate row I3), in the order it runs them: the LAN DNS first of the
/// three. End-state catalog names.
pub(super) const SITE_SERVICES: [(&str, &str); 3] = [
    ("lan-coredns", "lan-coredns-deploy.yml"),
    ("goat-docs", "goat-docs-deploy.yml"),
    ("goat-logship", "goat-logship-deploy.yml"),
];

/// The secrets ledger entry of a `SITE_SERVICES` service: its name.
pub(super) fn site_service_ledger(name: &str) -> &'static str {
    match name {
        "lan-coredns" => "lan-coredns",
        "goat-docs" => "goat-docs",
        _ => "goat-logship",
    }
}

/// The OIDC-gated surfaces join-node deploys at a joining site's core node
/// (gate row I3), in the order it runs them: the end-state name, the play,
/// the switch that leaves the play's client step to the hub (none for the
/// compliance proxy, whose play writes no client), and the variable the play
/// takes the client id from. Each one's client is written at the hub first
/// (`OIDC_HUB_PLAY`).
pub(super) const OIDC_SURFACES: [(&str, &str, &str, &str); 4] = [
    (
        "isitup",
        "isitup-deploy.yml",
        "isitup_oidc_client_at_hub",
        "isitup_oidc_client_id",
    ),
    (
        "consistency-console",
        "consistency-console-deploy.yml",
        "consistency_console_oidc_client_at_hub",
        "consistency_console_oauth2_proxy_client_id",
    ),
    (
        "relay-health",
        "relay-health-deploy.yml",
        "relay_health_oidc_client_at_hub",
        "relay_health_oauth2_proxy_oidc_client_id",
    ),
    (
        "compliance-proxy",
        "compliance-proxy-deploy.yml",
        "",
        "compliance_proxy_oidc_client_id",
    ),
];

/// The play that writes an OIDC-gated surface's client at the goatnet's hub.
pub(super) const OIDC_HUB_PLAY: &str = "site-oidc-client-at-hub.yml";

/// The id console's client at the hub (an admin surface, `ADMIN_SURFACES`):
/// its surface name in the hub play's table, the switch that leaves
/// id-admin-console-deploy.yml's client step to the hub, and the variable the
/// console's sign-in proxy takes the client id from.
pub(super) const ID_CONSOLE_AT_HUB: (&str, &str, &str) = (
    "id-console",
    "id_admin_console_oidc_client_at_hub",
    "id_admin_console_oauth2_proxy_oidc_client_id",
);

/// What compliance-proxy-deploy.yml reads from the environment by fixed name.
pub(super) const COMPLIANCE_PROXY_ENV: [&str; 6] = [
    "COMPLIANCE_PROXY_OIDC_CLIENT_SECRET",
    "COMPLIANCE_PROXY_COOKIE_SECRET",
    "COMPLIANCE_FUNCTION_URL_HOST",
    "COMPLIANCE_FUNCTION_URL_REGION",
    "COMPLIANCE_INVOKE_AWS_ACCESS_KEY_ID",
    "COMPLIANCE_INVOKE_AWS_SECRET_ACCESS_KEY",
];

/// An OIDC-gated surface's ledger name, as the end-state catalog gives it.
pub(super) fn oidc_ledger(name: &str) -> &'static str {
    match name {
        "isitup" => "isitup",
        "consistency-console" => "consistency-console",
        "relay-health" => "relay-health",
        _ => "compliance-proxy",
    }
}

/// The admin surfaces join-node deploys at a joining site's core node once the
/// goatnet opens a write class (gate rows I3, I4), in the order it runs them:
/// the portal and the id console before the onboard-runner, which works for
/// both. These three refuse a write whose class is not open, and their plays
/// are the ones the admin-write guard installs away from the admin writer.
/// End-state catalog names.
/// The play that seeds a joiner's replicated admin stores' database from the
/// founder (`admin_surfaces`).
pub(super) const ADMIN_DB_SEED_PLAY: &str = "site-seed-admin-stores-from-peer.yml";

pub(super) const ADMIN_SURFACES: [(&str, &str); 3] = [
    ("portal", "portal-deploy.yml"),
    ("id-admin-console", "id-admin-console-deploy.yml"),
    ("onboard-runner", "onboard-runner-deploy.yml"),
];

/// The admin surfaces whose plays provision a Postgres database as the
/// superuser, and so take `postgres_superuser_password`.
pub(super) const ADMIN_SURFACES_READING_PG: [&str; 2] = ["portal", "id-admin-console"];

/// An admin surface's ledger name, as the end-state catalog gives it.
pub(super) fn admin_ledger(name: &str) -> &'static str {
    match name {
        "portal" => "goat-zenoh-portal",
        "id-admin-console" => "id-admin-console",
        _ => "onboard-runner",
    }
}

/// The gate G3 record the admin-write guard reads (gate row I4), written by
/// `ops/ci/island-g3-record.py` and held current by CI.
const G3_RECORD: &str = "ops/ansible/files/island-write-class-g3.json";

/// The workflow whose `pull_request` paths filter names the files that decide
/// a partition harness run, and the script that writes [`G3_RECORD`]: with
/// those paths, the files the record's `measured_at` covers.
const G3_WORKFLOW: &str = ".github/workflows/partition-harness.yml";
const G3_SCRIPT: &str = "ops/ci/island-g3-record.py";

/// The `pull_request` paths filter of a workflow's text: `None` when it is not
/// YAML or has no such list of strings.
fn g3_filter(text: &str) -> Option<Vec<String>> {
    let v = crate::ansible_yaml::parse(text).ok()?;
    let paths = v
        .get("on")?
        .get("pull_request")?
        .get("paths")?
        .as_sequence()?;
    let out: Option<Vec<String>> = paths.iter().map(|p| p.as_str().map(String::from)).collect();
    out.filter(|o| !o.is_empty())
}

/// `Ok` when the files that decide a partition harness run are, in the working
/// tree of the checkout `repo`, the same as at `measured`, the commit the G3
/// record was measured at; otherwise why not, naming the changed files (the
/// first 10). The deciding files are those the workflow's paths filter names
/// at `measured` and in the checkout (both lists, so a filter shortened since
/// opens nothing), the workflow itself and the record's script. Committed,
/// staged and unstaged changes count, and so do untracked files that are not
/// ignored. The same rule as `ops/ansible/files/island-write-class-g3-unchanged.sh`.
pub(super) fn g3_unchanged(repo: &Path, measured: Option<&str>) -> std::result::Result<(), String> {
    let m = match measured {
        Some(m) if m.len() == 40 && m.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) => m,
        Some(m) => return Err(format!("the G3 record's measured_at '{m}' is not a 40-character commit id")),
        None => return Err("the G3 record names no measured commit (measured_at), so no class is shown to have passed for these files".to_string()),
    };
    let git = |args: &[&str]| -> std::result::Result<std::process::Output, String> {
        Cmd::new("git")
            .arg("--no-replace-objects")
            .arg("-C")
            .arg(repo)
            .args(args)
            .output()
            .map_err(|e| format!("git cannot run ({e}), so the files cannot be compared with the measured commit {m}"))
    };
    let prefix = git(&["rev-parse", "--show-prefix"])?;
    if !prefix.status.success() {
        return Err(format!("this checkout has no git history (.git), so its files cannot be compared with the measured commit {m}"));
    }
    if !String::from_utf8_lossy(&prefix.stdout).trim().is_empty() {
        return Err(format!("{} is not the top of a git checkout, so its files cannot be compared with the measured commit {m}", repo.display()));
    }
    if !git(&["cat-file", "-e", &format!("{m}^{{commit}}")])?
        .status
        .success()
    {
        return Err(format!("the measured commit {m} is not in this checkout's history (fetch it, or the record's commit is not this repository's)"));
    }
    let then = git(&["show", &format!("{m}:{G3_WORKFLOW}")])?;
    let mut paths = if then.status.success() {
        g3_filter(&String::from_utf8_lossy(&then.stdout))
    } else {
        None
    }
    .ok_or_else(|| format!("{G3_WORKFLOW} at the measured commit {m} has no pull_request paths filter this check can read"))?;
    match std::fs::read_to_string(repo.join(G3_WORKFLOW)) {
        Ok(t) => paths.extend(g3_filter(&t).ok_or_else(|| {
            format!("{G3_WORKFLOW} in this checkout has no pull_request paths filter this check can read")
        })?),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("{G3_WORKFLOW} in this checkout cannot be read: {e}")),
    }
    paths.extend([G3_WORKFLOW.to_string(), G3_SCRIPT.to_string()]);
    let mut specs: Vec<String> = paths.iter().map(|p| format!(":(glob){p}")).collect();
    specs.sort();
    specs.dedup();
    let listed = |args: &[&str], what: &str| -> std::result::Result<Vec<String>, String> {
        let mut a: Vec<&str> = args.to_vec();
        a.push("--");
        a.extend(specs.iter().map(String::as_str));
        let o = git(&a)?;
        if !o.status.success() {
            return Err(format!(
                "{what}: {}",
                String::from_utf8_lossy(&o.stderr).trim()
            ));
        }
        Ok(String::from_utf8_lossy(&o.stdout)
            .lines()
            .filter(|l| !l.is_empty())
            .map(String::from)
            .collect())
    };
    let mut changed = listed(
        &[
            "diff",
            "--name-only",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            m,
        ],
        &format!("the checkout cannot be compared with the measured commit {m}"),
    )?;
    changed.extend(listed(
        // Not --exclude-standard: an ignore rule of this machine alone
        // (.git/info/exclude, core.excludesFile) must not hide a new file.
        &["ls-files", "--others", "--exclude-per-directory=.gitignore"],
        "the checkout's untracked files cannot be listed",
    )?);
    changed.sort();
    changed.dedup();
    if changed.is_empty() {
        return Ok(());
    }
    let more = if changed.len() > 10 {
        format!(" and {} more", changed.len() - 10)
    } else {
        String::new()
    };
    Err(format!(
        "deciding files changed since the measured commit {m}: {}{more}",
        changed[..changed.len().min(10)].join(", ")
    ))
}

/// GB-475 unless every class in `island_write_classes`, as declared in `at`
/// (a vars file, repo-relative), is recorded as passed in [`G3_RECORD`] and
/// the record covers this checkout's files ([`g3_unchanged`]): the
/// admin-write guard refuses the admin surfaces otherwise. Only a value of
/// exactly `true` passes a class; no record passes none.
pub(super) fn g3_passed(repo: &Path, at: &str) -> Result<()> {
    let listed: Vec<String> = crate::ansible_yaml::read(repo, at)
        .map_err(|e| {
            goat_errors::coded(
                "GB-475",
                format!("{e}: island_write_classes cannot be read there"),
            )
        })?
        .and_then(|v| {
            v.get("island_write_classes")
                .and_then(|l| l.as_sequence())
                .cloned()
        })
        .unwrap_or_default()
        .iter()
        .map(|c| match c {
            serde_yaml::Value::Number(n) => n.to_string(),
            serde_yaml::Value::String(s) => s.trim().to_string(),
            other => format!("{other:?}"),
        })
        .collect();
    let record = crate::ansible_yaml::read(repo, G3_RECORD).ok().flatten();
    let passed = |c: &str| {
        record
            .as_ref()
            .and_then(|r| r.get("passed"))
            .and_then(|p| p.get(c))
            == Some(&serde_yaml::Value::Bool(true))
    };
    let mut held: Vec<&str> = listed
        .iter()
        .map(String::as_str)
        .filter(|c| !passed(c))
        .collect();
    held.sort_unstable();
    held.dedup();
    if held.is_empty() {
        if listed.is_empty() {
            return Ok(());
        }
        let measured = record
            .as_ref()
            .and_then(|r| r.get("measured_at"))
            .and_then(|v| v.as_str());
        return g3_unchanged(repo, measured).map_err(|why| -> anyhow::Error { goat_errors::coded("GB-475", format!("island_write_classes ({at}) lists {}, and the gate G3 record ({G3_RECORD}) does not cover the files of this checkout: {why}. The admin-write guard refuses every admin surface while it does: a class opens only where the files that decide a partition harness run are the same as at the record's measured_at. Deploy from that commit, or wait for a record measured at this one, or remove the class from island_write_classes. Nothing on the node was changed", listed.join(", "))).into() });
    }
    let why = if record.is_none() {
        format!(
            "there is no gate G3 record at {G3_RECORD}, so no class can be shown to have passed"
        )
    } else {
        format!(
            "gate G3 has not passed for class {} ({G3_RECORD})",
            held.join(", class ")
        )
    };
    Err(goat_errors::coded("GB-475", format!("island_write_classes ({at}) lists {}, and {why}: the admin-write guard refuses every admin surface while it does. A class opens only when every write path in it has a measured verdict and none of its partition-harness scenarios is pending or failing; `python3 ops/ci/island-g3-record.py --explain` lists what holds each class back. Remove the class from island_write_classes. Nothing on the node was changed", listed.join(", "))).into())
}

/// The health publishers a joining site declares (gate row I3): each one the
/// end-state model marks present at the site, never one marked absent or left
/// undecided. A present one whose play is not in the checkout is refused here
/// (GB-288). `Ok(Err(why))` is a model that could not be read.
pub(super) fn declared_publishers(
    repo: &Path,
    site: &str,
) -> Result<std::result::Result<Vec<(&'static str, &'static str)>, String>> {
    let services = match model_services(repo, site) {
        Ok(s) => s,
        Err(why) => return Ok(Err(why)),
    };
    let present: Vec<(&str, &str)> = PUBLISHERS
        .iter()
        .copied()
        .filter(|(name, _)| {
            services.get(*name).and_then(|s| s.get("present"))
                == Some(&serde_json::Value::Bool(true))
        })
        .collect();
    let missing: Vec<String> = present
        .iter()
        .filter(|(_, play)| !repo.join("ops/ansible").join(play).is_file())
        .map(|(name, play)| format!("{name} (ops/ansible/{play})"))
        .collect();
    if !missing.is_empty() {
        return Err(goat_errors::coded("GB-288", format!("the end-state model marks {} present at {site}, and this checkout has no play for {}: join-node deploys each health publisher the site declares. Bring the play into the checkout, or declare the publisher absent at {site} in ops/pins/fleet-pins.yaml with its reason", missing.join(", "), if missing.len() == 1 { "it" } else { "them" })).into());
    }
    Ok(Ok(present))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn site(vars: &str) -> tempfile::TempDir {
        let t = tempfile::tempdir().unwrap();
        let gv = t.path().join("ops/ansible/group_vars/zagros_b_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(gv.join("vars.yml"), vars).unwrap();
        t
    }

    fn zone(t: &tempfile::TempDir, rel: &str, text: &str) {
        let p = t.path().join(rel);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(p, text).unwrap();
    }

    fn code(r: Result<()>) -> (String, String) {
        let e = r.expect_err("refused");
        let c = e
            .downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.clone())
            .unwrap_or_default();
        (c, e.to_string())
    }

    /// GB-520 and GB-584: the LAN zone lan-coredns serves is
    /// ops/dns/<site_id>/<lan_dns_zone, else <site_id>.lan>.hosts; it must
    /// carry mgmt-<site_id>-01.<zone> and resolve oauth2.<site_id>.<zone> to
    /// the same address. Comments and one-word lines are not records.
    #[test]
    fn the_lan_zone_must_carry_the_smoke_test_name_and_the_sign_in_name() {
        let t = site("site_id: zb\n");
        let says = |k: &str| (k == "site_id").then(|| "zb".to_string());
        let check = || lan_zone_file(t.path(), "zagros-b", "zagros_b_hosts", &says);
        let (c, e) = code(check());
        assert_eq!(c, "GB-520", "{e}");
        assert!(e.contains("ops/dns/zb/zb.lan.hosts, the zone lan-coredns-deploy.yml serves, is not in this checkout"), "{e}");

        let rel = "ops/dns/zb/zb.lan.hosts";
        zone(
            &t,
            rel,
            "# 192.0.2.5 mgmt-zb-01.zb.lan\nmgmt-zb-01.zb.lan\n",
        );
        let (c, e) = code(check());
        assert_eq!(c, "GB-520", "{e}");
        assert!(
            e.contains("carries no mgmt-zb-01.zb.lan, the name the play's smoke test asks"),
            "{e}"
        );

        zone(&t, rel, "192.0.2.5 mgmt-zb-01.zb.lan\n");
        let (c, e) = code(check());
        assert_eq!(c, "GB-584", "{e}");
        assert!(e.contains("does not resolve oauth2.zb.zb.lan, the site's own sign-in name, to the node's address 192.0.2.5:"), "{e}");

        zone(
            &t,
            rel,
            "192.0.2.5 mgmt-zb-01.zb.lan\n192.0.2.6 oauth2.zb.zb.lan\n",
        );
        let (c, e) = code(check());
        assert_eq!(c, "GB-584", "{e}");
        assert!(e.contains("192.0.2.5 (it has it at 192.0.2.6)"), "{e}");

        zone(
            &t,
            rel,
            "192.0.2.5 mgmt-zb-01.zb.lan  oauth2.zb.zb.lan # the node\n",
        );
        check().expect("both names at the node's address");
    }

    /// The zone and the site id: a declared lan_dns_zone names the file; with
    /// no site_id the site's own name stands in; a site_id or zone that is a
    /// template is the play's to resolve, so nothing is judged here.
    #[test]
    fn the_lan_zone_file_follows_the_declared_zone_and_site_id() {
        let none = |_: &str| None;
        let t = site("lan_dns_zone: lan.zagros.example.org\n");
        let (_, e) = code(lan_zone_file(t.path(), "zagros-b", "zagros_b_hosts", &none));
        assert!(
            e.contains("ops/dns/zagros-b/lan.zagros.example.org.hosts"),
            "{e}"
        );
        let t = site("lan_coredns_enabled: true\n");
        let (_, e) = code(lan_zone_file(t.path(), "zagros-b", "zagros_b_hosts", &none));
        assert!(e.contains("ops/dns/zagros-b/zagros-b.lan.hosts"), "{e}");

        let t = site("site_id: \"{{ inventory_hostname }}\"\n");
        lan_zone_file(t.path(), "zagros-b", "zagros_b_hosts", &none).expect("a templated site_id");
        let says = |k: &str| (k == "site_id").then(|| "zb".to_string());
        let t = site("lan_dns_zone: \"{{ site_dns_zone }}\"\n");
        lan_zone_file(t.path(), "zagros-b", "zagros_b_hosts", &says).expect("a templated zone");
        assert!(has_var(t.path(), "zagros_b_hosts", "lan_dns_zone"));
        assert!(!has_var(t.path(), "zagros_b_hosts", "site_id"));
    }

    /// Each service's ledger entry is its end-state catalog name; the portal's
    /// is goat-zenoh-portal.
    #[test]
    fn each_service_names_its_ledger_entry() {
        let site: Vec<&str> = SITE_SERVICES
            .iter()
            .map(|(n, _)| site_service_ledger(n))
            .collect();
        assert_eq!(site, ["lan-coredns", "goat-docs", "goat-logship"]);
        let oidc: Vec<&str> = OIDC_SURFACES.iter().map(|(n, ..)| oidc_ledger(n)).collect();
        assert_eq!(
            oidc,
            [
                "isitup",
                "consistency-console",
                "relay-health",
                "compliance-proxy"
            ]
        );
        let admin: Vec<&str> = ADMIN_SURFACES
            .iter()
            .map(|(n, _)| admin_ledger(n))
            .collect();
        assert_eq!(
            admin,
            ["goat-zenoh-portal", "id-admin-console", "onboard-runner"]
        );
    }

    /// A model that fails is reported with its exit and the last line it
    /// wrote that is not blank.
    #[test]
    fn a_failed_model_names_its_exit_and_last_words() {
        let t = tempfile::tempdir().unwrap();
        let script = t.path().join(MODEL);
        std::fs::create_dir_all(script.parent().unwrap()).unwrap();
        std::fs::write(
            &script,
            "import sys\nsys.stderr.write('first\\nboom\\n\\n  \\n')\nsys.exit(3)\n",
        )
        .unwrap();
        let e = model_services(t.path(), "zagros-b").unwrap_err();
        assert_eq!(e, format!("{MODEL} model zagros-b failed (exit 3): boom"));
        std::fs::remove_file(&script).unwrap();
        assert_eq!(
            model_services(t.path(), "zagros-b").unwrap_err(),
            format!("{MODEL} is not in this checkout")
        );
    }
}
