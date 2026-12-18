//! The site inputs a run reads, and the rows that report them.

use super::*;

/// Every input a standup of `site` will reach, from one static scan
/// (ops/scripts/standup-required-inputs.py, the same check goat-standup.sh runs as a
/// phase-0 gate): one FAIL row per missing input or unset secret, all at once.
/// A joining site's machines are join-node's (standup refuses it, GB-611), so
/// there the scan reads join-node's plan for the site's first core instead.
pub fn site_inputs(repo: &Path, site: &str) -> Vec<Check> {
    let script = repo.join("ops/scripts/standup-required-inputs.py");
    let mut cmd = Cmd::new("python3");
    cmd.arg(&script).arg(site).arg("--json").current_dir(repo);
    // Kept until the scan has read it; removed when dropped.
    let mut _plan_file = None;
    if crate::joinnode::site_is_joiner(repo, site) {
        let group = format!("{}_hosts", site.replace('-', "_"));
        let Some(node) = crate::standup::inventory_hosts(repo, &[&group], false)
            .into_iter()
            .next()
        else {
            return vec![refused("inputs", format!("{site} joins a goatnet, so the input scan reads join-node's plan for its first core, the first host of {group}, and the inventory names no host of {group}"), &format!("declare the site's first core under [{group}] in ops/ansible/inventory/mgmt-hosts.ini, then run this again"))];
        };
        let text = match crate::joinnode::first_core_plan_text(repo, site, &node) {
            Ok(t) => t,
            Err(e) => return vec![refused("inputs", format!("{site} joins a goatnet, so the input scan reads join-node's plan for its first core, and join-node refuses it: {e:#}"), "fix what join-node names, then run this again")],
        };
        let file = match plan_file(site, &text) {
            Ok(f) => f,
            Err(e) => {
                return vec![refused(
                    "inputs",
                    format!(
                        "cannot write join-node's plan for {site} to a private temporary file: {e}"
                    ),
                    "free space in the temporary directory, then run this again",
                )]
            }
        };
        cmd.arg("--plan-file").arg(file.path());
        _plan_file = Some(file);
    }
    let out = cmd.output();
    let out = match out {
        Ok(o) => o,
        Err(e) => {
            return vec![refused(
                "inputs",
                format!("cannot run {}: {e}", rel(repo, &script)),
                "install python3 with PyYAML",
            )]
        }
    };
    let v: serde_json::Value = match serde_json::from_slice(&out.stdout) {
        Ok(v) => v,
        Err(_) => {
            let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
            return vec![refused(
                "inputs",
                format!("the input scan for {site} produced no result: {err}"),
                "run ops/scripts/standup-required-inputs.py <site> to see why",
            )];
        }
    };
    site_input_rows(site, &v)
}

/// A plan written for the input scan to read, removed when dropped.
/// join-node's plan, where the input scan reads it: a file created exclusively,
/// this user only (crate::scratch), removed with the handle.
fn plan_file(site: &str, text: &str) -> std::io::Result<tempfile::NamedTempFile> {
    let f = crate::scratch::private_file(&format!("goatbuilder-join-node-plan-{site}-"), ".txt")?;
    crate::scratch::rewrite(&f, text)?;
    Ok(f)
}

fn site_input_rows(site: &str, v: &serde_json::Value) -> Vec<Check> {
    let list = |k: &str| {
        v.get(k)
            .and_then(|x| x.as_array())
            .cloned()
            .unwrap_or_default()
    };
    let s = |x: &serde_json::Value, k: &str| {
        x.get(k).and_then(|y| y.as_str()).unwrap_or("").to_string()
    };
    let by = |x: &serde_json::Value| {
        x.get("required_by")
            .and_then(|y| y.as_array())
            .map(|a| {
                a.iter()
                    .filter_map(|i| i.as_str())
                    .take(2)
                    .collect::<Vec<_>>()
                    .join(", ")
            })
            .unwrap_or_default()
    };
    let mut rows = Vec::new();
    for m in list("missing") {
        let (var, group) = (s(&m, "var"), s(&m, "group"));
        // Two kinds of input are not group variables: an environment variable a
        // phase's command line expands, and an inventory file a phase passes.
        let fix = match group.as_str() {
            "(environment)" => format!("export {var} before the run (a file under .envrc.local.d/, which direnv loads, does it), or put its reference in your secrets posture and run under it (ops/scripts/with-secrets <command>)"),
            "(inventory)" => format!("write ops/ansible/{var}, or run the step that generates it (a relay inventory: ops/ansible/inventory/generate-relays.sh <site>)"),
            _ => format!("set {var} in ops/ansible/group_vars/{group}/ (or the inventory)"),
        };
        rows.push(refused(
            &format!("input:{group}"),
            format!("{var} is required and not set: required by {}", by(&m)),
            &fix,
        ));
    }
    for m in list("secrets") {
        rows.push(refused(
            &format!("secret:{}", s(&m, "group")),
            format!("{} reads env {}, which the secrets posture does not supply: required by {}", s(&m, "var"), s(&m, "env"), by(&m)),
            &format!("put the reference for {} in your secrets posture and run under it (ops/scripts/with-secrets <command>)", s(&m, "env")),
        ));
    }
    for m in list("leaves") {
        rows.push(refused(
            &format!("leaf:{}", s(&m, "group")),
            format!(
                "GB-071 {} is not at {}: required by {}",
                s(&m, "leaf"),
                s(&m, "looked"),
                by(&m)
            ),
            &format!("mint it into the manifest out_dir: {}", s(&m, "mint")),
        ));
    }
    for m in list("conditional") {
        rows.push(ok(
            &format!("input:{}", s(&m, "group")),
            format!(
                "MAYBE {}: required under a condition the scan cannot evaluate ({})",
                s(&m, "var"),
                by(&m)
            ),
        ));
    }
    for m in list("skipped") {
        rows.push(ok(
            &format!("phase {}", s(&m, "phase")),
            format!(
                "{}: --limit {} selects no host of {}, so the play runs on nothing",
                s(&m, "play"),
                s(&m, "limit"),
                s(&m, "group")
            ),
        ));
    }
    // What this same run produces (standup-required-inputs.py), one row per producing
    // phase: not a gap, and the reader sees what the run will do about it.
    let produced = list("produced");
    let mut phases: Vec<(String, String)> = produced
        .iter()
        .map(|p| (s(p, "phase"), s(p, "step")))
        .collect();
    phases.dedup();
    let later: Vec<Check> = phases
        .iter()
        .map(|(phase, step)| {
            let names: Vec<String> = produced
                .iter()
                .filter(|p| s(p, "phase") == *phase)
                .map(|p| s(p, "name"))
                .collect();
            ok(
                &format!("later:phase {phase}"),
                format!(
                    "produced by phase {phase} of this run ({step}): {}",
                    names.join(", ")
                ),
            )
        })
        .collect();
    if rows.iter().all(|r| r.ok) {
        let n = v.get("checked").and_then(|x| x.as_u64()).unwrap_or(0);
        rows.insert(
            0,
            ok(
                &format!("inputs:{site}"),
                format!("{n} requirements checked across the standup's plays; none missing"),
            ),
        );
    }
    rows.extend(later);
    rows
}

pub(super) fn rel(repo: &Path, p: &Path) -> String {
    p.strip_prefix(repo).unwrap_or(p).display().to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::Command;

    #[test]
    fn site_inputs_lists_every_missing_input_and_secret() {
        let v: serde_json::Value = serde_json::json!({
            "checked": 6,
            "missing": [{"group": "zagros_hosts", "var": "alpha_zone", "required_by": ["roles/alpha/tasks/main.yml"]},
                        {"group": "zagros_hosts", "var": "alpha_token", "required_by": ["roles/alpha/tasks/main.yml"]}],
            "secrets": [{"group": "zagros_hosts", "var": "alpha_secret_env", "env": "GALAXY_ALPHA_SECRET", "required_by": ["x"]}],
            "conditional": [], "skipped": []
        });
        let rows = site_input_rows("zagros", &v);
        assert_eq!(rows.iter().filter(|r| !r.ok).count(), 3);
        assert!(rows.iter().any(|r| r.detail.contains("alpha_zone")));
        assert!(rows
            .iter()
            .any(|r| r.detail.contains("GALAXY_ALPHA_SECRET")));
    }

    /// A joining site's machines are join-node's: standup refuses it (GB-611),
    /// so `doctor --site` scans join-node's plan for its first core instead of
    /// failing on an empty scan. The joiner's own missing inputs are still
    /// named, and a portal its pins declare absent is not asked for.
    #[test]
    fn site_inputs_at_a_joining_site_scan_its_join_node_plan() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let t = tempfile::tempdir().unwrap();
        let w = |rel: &str, body: &str| {
            let f = t.path().join(rel);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, body).unwrap();
        };
        let copy = |rel: &str| {
            let out = Command::new("cp")
                .arg("-R")
                .arg(repo.join(rel))
                .arg(t.path().join(rel))
                .status()
                .unwrap();
            assert!(out.success(), "copy {rel}");
        };
        std::fs::create_dir_all(t.path().join("ops/ansible")).unwrap();
        copy("ops/scripts");
        copy("ops/goatbuilder");
        // The scan reads the plays where its own checkout keeps them; the
        // site's values are this checkout's.
        for e in std::fs::read_dir(repo.join("ops/ansible"))
            .unwrap()
            .flatten()
        {
            let name = e.file_name();
            if name != "group_vars" && name != "inventory" {
                let rel = format!("ops/ansible/{}", name.to_string_lossy());
                copy(&rel);
            }
        }
        w("ops/goatbuilder/goatbuilder.yaml", "schema: goatbuilder/v1\npreset: full\nrepo:\n  source: example-org/goatnet-from-scratch\n  image_namespace: ghcr.io/example-org\ncomponents:\n  zenoh-router:\n    declared_in: declared/pins.yaml\nenvironments:\n  - name: zagros\n    converger: push-ansible\n    sites:\n      - name: alpha\n        role: founder\n        classes:\n          core: {}\n      - name: beta\n        role: joiner\n        joins: alpha\n        classes:\n          core: {}\npromotion:\n  path:\n    - name: zagros\n      kind: rung\n      environment: zagros\n");
        w("ops/ansible/group_vars/alpha_hosts/vars.yml", "goatnet_founder: true\nparticipates_in_spock: true\npublic_mgmt_fqdn: netbird.alpha.example\n");
        w("ops/ansible/group_vars/beta_hosts/vars.yml", "goatnet_founder: false\njoin_founder_site: alpha\nparticipates_in_spock: true\nsite_dns_zone: beta.example\nsite_enrollment_dns: netbird.alpha.example\nnetbird_version: \"0.75.1\"\nmesh_ip_a: \"192.0.2.20\"\n");
        // What join-node needs declared at a joiner that runs its own SPIRE
        // server (ADR 1164), and its key service a standby (GB-487).
        w("ops/ansible/group_vars/beta_hosts/spire.yml", "spire_server_bind_address: 192.0.2.20\ngoat_zenoh_extra_ca_paths: [\"/opt/spire/data/server/spire-ca.pem\"]\nspire_trust_sync_router_trust_file: \"/etc/beta-zenoh/tls/ca-root-cert.pem\"\nspire_trust_sync_restart_containers: [\"beta-zenoh-router\"]\n");
        w(
            "ops/ansible/group_vars/beta_hosts/grant_keyd.yml",
            "grant_keyd_standby: true\n",
        );
        w("ops/ansible/inventory/mgmt-hosts.ini", "[mgmt_hosts:children]\nalpha_hosts\nbeta_hosts\n[alpha_hosts]\nmgmt-alpha-01 ansible_host=192.0.2.10\n[beta_hosts]\nmgmt-beta-01 ansible_host=192.0.2.20\n");
        w("ops/enrollment/manifests/beta-certs.yaml", "site_id: beta\nout_dir: /s/beta-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n");
        w(
            "ops/dns/beta/mesh-hosts",
            "# beta mesh DNS\n100.127.0.2 isitup.beta.beta.example\n",
        );
        w("ops/pins/fleet-pins.yaml", "goatnets:\n  zagros:\n    members: [alpha_hosts, beta_hosts]\ncomponents:\n  portal:\n    var: portal_image\n    fleet: \"ghcr.io/example-org/goat-zenoh-portal@sha256:0\"\n    deviations:\n      beta_hosts:\n        absent: true\n        reason: this site runs no portal\n");
        let rows = site_inputs(t.path(), "beta");
        let all = rows
            .iter()
            .map(|r| format!("{} {} {}", r.ok, r.name, r.detail))
            .collect::<Vec<_>>()
            .join("\n");
        assert!(
            !all.contains("produced no result"),
            "the scan read a plan:\n{all}"
        );
        assert!(
            !all.contains("join-node refuses"),
            "join-node plans the joiner's first core:\n{all}"
        );
        // mgmt-host-baseline.yml, join-node's phase 5, needs it and the site sets none.
        assert!(
            rows.iter()
                .any(|r| !r.ok && r.detail.contains("admin_authorized_keys")),
            "the joiner's own gaps are named:\n{all}"
        );
        assert!(
            !all.contains("portal_cert_sign_ca_id"),
            "no portal key at a site whose pins declare the portal absent:\n{all}"
        );
        // A joiner the inventory names no machine of has no first core to plan.
        w("ops/ansible/inventory/mgmt-hosts.ini", "[mgmt_hosts:children]\nalpha_hosts\n[alpha_hosts]\nmgmt-alpha-01 ansible_host=192.0.2.10\n");
        let rows = site_inputs(t.path(), "beta");
        assert!(
            rows.len() == 1
                && !rows[0].ok
                && rows[0].detail.contains("names no host of beta_hosts"),
            "{:?}",
            rows.iter().map(|r| &r.detail).collect::<Vec<_>>()
        );
    }

    #[test]
    fn site_inputs_names_a_missing_leaf_and_its_mint_command() {
        let v = serde_json::json!({
            "checked": 4, "missing": [], "secrets": [], "conditional": [], "skipped": [],
            "leaves": [{"group": "zagros_hosts", "leaf": "zagros/router-cert.pem",
                        "looked": "/home/op/.goat/state/zagros-leaves/router-cert.pem",
                        "mint": "ops/scripts/mint-site-certs.sh zagros --only router", "required_by": ["roles/goat-zenoh"]}]
        });
        let rows = site_input_rows("zagros", &v);
        let bad: Vec<_> = rows.iter().filter(|r| !r.ok).collect();
        assert_eq!(bad.len(), 1);
        assert!(
            bad[0].detail.contains("GB-071")
                && bad[0].detail.contains("zagros-leaves/router-cert.pem")
        );
        assert!(bad[0]
            .fix
            .as_deref()
            .unwrap_or("")
            .contains("mint-site-certs.sh zagros --only router"));
    }

    #[test]
    fn site_inputs_name_a_real_home_for_an_environment_variable_and_an_inventory() {
        let v = serde_json::json!({
            "checked": 3, "secrets": [], "conditional": [], "skipped": [],
            "missing": [{"group": "(environment)", "var": "OWNER_EMAIL", "required_by": ["phase 5 (mgmt stack)"]},
                        {"group": "(inventory)", "var": "inventory/hosts-zagros.ini", "required_by": ["phase 5 (relays)"]},
                        {"group": "zagros_hosts", "var": "alpha_zone", "required_by": ["x"]}]
        });
        let rows = site_input_rows("zagros", &v);
        let fix = |needle: &str| {
            rows.iter()
                .find(|r| r.detail.contains(needle))
                .and_then(|r| r.fix.clone())
                .unwrap_or_default()
        };
        for f in [fix("OWNER_EMAIL"), fix("hosts-zagros.ini")] {
            assert!(
                !f.contains("group_vars/("),
                "a fix names a group_vars directory that is not a place: {f}"
            );
        }
        assert!(
            fix("OWNER_EMAIL").contains("export OWNER_EMAIL")
                && fix("OWNER_EMAIL").contains(".envrc.local.d/")
                && fix("OWNER_EMAIL").contains("ops/scripts/with-secrets")
        );
        assert!(
            fix("hosts-zagros.ini").contains("ops/ansible/inventory/hosts-zagros.ini")
                && fix("hosts-zagros.ini").contains("generate-relays.sh")
        );
        assert!(fix("alpha_zone").contains("ops/ansible/group_vars/zagros_hosts/"));
    }

    #[test]
    fn site_inputs_clean_site_is_one_ok_row() {
        let v = serde_json::json!({"checked": 91, "missing": [], "secrets": [], "conditional": [], "skipped": []});
        let rows = site_input_rows("zagros-dev", &v);
        assert_eq!(rows.len(), 1);
        assert!(rows[0].ok && rows[0].detail.contains("91 requirements"));
    }

    #[test]
    fn what_a_later_phase_produces_passes_with_its_phase_and_a_real_gap_still_refuses() {
        let later = serde_json::json!({"checked": 3, "produced": [
            {"group": "g", "kind": "secret", "name": "G_PG_PASS", "phase": "3", "step": "generate per-instance secrets"},
            {"group": "g", "kind": "leaf", "name": "g/router-cert.pem", "phase": "4", "step": "mint leaf certs"},
            {"group": "g", "kind": "secret", "name": "G_NB_API_TOKEN", "phase": "11", "step": "first login"}]});
        let rows = site_input_rows("g", &later);
        assert!(rows.iter().all(|r| r.ok), "{rows:?}");
        assert!(
            rows.iter()
                .any(|r| r.name == "later:phase 3" && r.detail.contains("G_PG_PASS")),
            "{rows:?}"
        );
        assert!(
            rows.iter()
                .any(|r| r.name == "later:phase 11" && r.detail.contains("G_NB_API_TOKEN")),
            "{rows:?}"
        );
        let gap = serde_json::json!({"checked": 3, "secrets": [{"group": "g", "var": "v", "env": "G_OTHER", "required_by": ["a play"]}],
            "produced": [{"group": "g", "kind": "secret", "name": "G_PG_PASS", "phase": "3", "step": "s"}]});
        assert!(site_input_rows("g", &gap)
            .iter()
            .any(|r| !r.ok && r.detail.contains("G_OTHER")));
    }
}

#[cfg(test)]
mod plan_file_tests {
    #[test]
    fn a_preexisting_entry_in_the_temp_dir_is_not_used() {
        let site = "scratch-test-doctor";
        let check = crate::scratch::tests::plant(&std::env::temp_dir().join(format!(
            "goatbuilder-join-node-plan-{site}-{}.txt",
            std::process::id()
        )));
        let f = super::plan_file(site, "plan").unwrap();
        assert_eq!(std::fs::read_to_string(f.path()).unwrap(), "plan");
        #[cfg(unix)]
        assert_eq!(crate::scratch::tests::mode(f.path()), 0o600);
        check();
    }
}
