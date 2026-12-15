//! `goatbuilder obs-targets`: a site's `obs_scrape_targets`, written from the
//! management-LAN addresses its inventory declares for the site's core
//! machines (ADR 1326 decision 8, "Scrapes and logs").
//!
//! The file it writes, `group_vars/<obs group>/scrape-targets.yml`, is the one
//! place the obs group declares `obs_scrape_targets`: another file of that
//! group setting it is refused, since Ansible would keep whichever it read
//! last. `--check` renders and compares; `--dry-run` shows the file.
//!
//! standup and join-node do not run it yet; they will once exporter TLS on
//! the LAN is built (docs/design/node-topologies-and-replication-mechanisms.md).

use crate::{Check, Report, EXIT_REFUSED};
use anyhow::Result;
use std::net::Ipv4Addr;
use std::path::{Path, PathBuf};

/// The file's name inside the obs group's group_vars directory.
pub(crate) const FILE_NAME: &str = "scrape-targets.yml";
/// The inventory a site's machines are declared in at their LAN addresses;
/// `inventory/mgmt-hosts-mesh.ini` holds the mesh addresses join-node records.
const LAN_INVENTORY: &str = "inventory/mgmt-hosts.ini";
/// node_exporter's port where the core group sets no `node_exporter_port`
/// (the node-exporter role's default).
const NODE_EXPORTER_PORT: &str = "9100";
const VAR: &str = "obs_scrape_targets";

/// One scrape target.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Target {
    pub name: String,
    pub addr: String,
}

/// Where the inputs and the output live for one site.
pub(crate) struct Site {
    pub site: String,
    /// Relative to ops/ansible.
    pub inventory: String,
    pub core_group: String,
    pub obs_group: String,
}

fn row(name: &str, ok: bool, detail: String, fix: Option<String>) -> Check {
    Check {
        name: name.to_string(),
        ok,
        detail,
        fix,
    }
}

/// An address on the site's management LAN: an IPv4 address that is not in
/// the mesh's range (the RFC 6598 shared address space), not loopback and not unspecified.
fn lan_address(v: &str) -> Result<Ipv4Addr, String> {
    let ip: Ipv4Addr = v
        .parse()
        .map_err(|_| format!("'{v}' is not an IPv4 address"))?;
    let o = ip.octets();
    if o[0] == 100 && (o[1] & 0xc0) == 64 {
        return Err(format!("{v} is a mesh address, not a LAN address"));
    }
    if ip.is_loopback() || ip.is_unspecified() {
        return Err(format!("{v} is not an address another machine can reach"));
    }
    Ok(ip)
}

/// The site's scrape targets from the inventory, or every reason one host
/// gives none. `port_of` reads a host's `node_exporter_port`.
pub(crate) fn targets(
    repo: &Path,
    s: &Site,
    port_of: &dyn Fn(&str) -> Option<String>,
) -> Result<Vec<Target>, Vec<String>> {
    let inv = repo.join("ops/ansible").join(&s.inventory);
    let hosts = crate::targets::ini_hosts(&inv, &s.core_group);
    if hosts.is_empty() {
        return Err(vec![format!(
            "{} declares no machine under [{}], so there is nothing to scrape",
            s.inventory, s.core_group
        )]);
    }
    let mut out = Vec::new();
    let mut why = Vec::new();
    for (node, addr) in hosts {
        match addr.as_deref().map(lan_address) {
            None => why.push(format!(
                "{node} under [{}] in {} has no ansible_host=",
                s.core_group, s.inventory
            )),
            Some(Err(e)) => why.push(format!(
                "{node} under [{}] in {}: {e}",
                s.core_group, s.inventory
            )),
            Some(Ok(ip)) => {
                let port = port_of(&node).unwrap_or_else(|| NODE_EXPORTER_PORT.to_string());
                match port.parse::<u16>() {
                    Ok(p) if p > 0 => out.push(Target {
                        name: node,
                        addr: format!("{ip}:{p}"),
                    }),
                    _ => why.push(format!(
                        "{node}: node_exporter_port is '{port}', not a port number"
                    )),
                }
            }
        }
    }
    if why.is_empty() {
        Ok(out)
    } else {
        Err(why)
    }
}

/// The file's text: a header naming its source, then the list.
pub(crate) fn render(s: &Site, targets: &[Target]) -> String {
    let mut t = format!(
        "# written by goatbuilder obs-targets from {} [{}], the core machines' LAN\n\
         # addresses (ADR 1326 decision 8). Do not edit: change the inventory, then run\n\
         # goatbuilder obs-targets --site {}; --check shows a difference.\n\
         {VAR}:\n",
        s.inventory, s.core_group, s.site
    );
    for x in targets {
        t.push_str(&format!(
            "  - {{name: {}, addr: \"{}\", job: node}}\n",
            x.name, x.addr
        ));
    }
    t
}

/// Files of the obs group, other than ours, that set `obs_scrape_targets`.
fn other_sources(repo: &Path, obs_group: &str) -> Vec<String> {
    let gv = repo.join("ops/ansible/group_vars");
    let mut files: Vec<PathBuf> = Vec::new();
    for ext in ["yml", "yaml"] {
        files.push(gv.join(format!("{obs_group}.{ext}")));
    }
    if let Ok(rd) = std::fs::read_dir(gv.join(obs_group)) {
        let mut found: Vec<PathBuf> = rd
            .flatten()
            .map(|e| e.path())
            .filter(|p| {
                p.file_name().and_then(|n| n.to_str()) != Some(FILE_NAME)
                    && matches!(p.extension().and_then(|e| e.to_str()), Some("yml" | "yaml"))
            })
            .collect();
        found.sort();
        files.extend(found);
    }
    files
        .into_iter()
        .filter(|p| {
            std::fs::read_to_string(p)
                .map(|t| {
                    t.lines()
                        .any(|l| l.trim_end().starts_with(&format!("{VAR}:")))
                })
                .unwrap_or(false)
        })
        .map(|p| {
            p.strip_prefix(repo.join("ops/ansible"))
                .unwrap_or(&p)
                .display()
                .to_string()
        })
        .collect()
}

/// Render, then write (or compare, or show) one site's file.
pub(crate) fn run_site(
    repo: &Path,
    s: &Site,
    check: bool,
    dry_run: bool,
    port_of: &dyn Fn(&str) -> Option<String>,
) -> Result<Report> {
    let verb = "obs-targets";
    let rel = format!("group_vars/{}/{FILE_NAME}", s.obs_group);
    let path = repo.join("ops/ansible").join(&rel);
    let inv = repo.join("ops/ansible").join(&s.inventory);
    if !crate::targets::ini_has_group(&inv, &s.obs_group) {
        return Ok(Report::new(
            verb,
            vec![row(
                "obs group",
                false,
                format!(
                    "GB-684: {} has no [{}] group, so the site declares no observability machine to scrape from. Nothing was written",
                    s.inventory, s.obs_group
                ),
                Some(format!(
                    "declare the obs machine under [{}] in {} (ops/goatbuilder/targets/obs.yaml)",
                    s.obs_group, s.inventory
                )),
            )],
            EXIT_REFUSED,
        ));
    }
    let others = other_sources(repo, &s.obs_group);
    if !others.is_empty() {
        return Ok(Report::new(
            verb,
            vec![row(
                "one source",
                false,
                format!(
                    "GB-684: {} already set{} {VAR}; with {rel} beside {} Ansible would keep whichever it reads last. Nothing was written",
                    others.join(", "),
                    if others.len() == 1 { "s" } else { "" },
                    if others.len() == 1 { "it" } else { "them" }
                ),
                Some(format!(
                    "remove {VAR} from {}, then run goatbuilder obs-targets --site {} again",
                    others.join(", "),
                    s.site
                )),
            )],
            EXIT_REFUSED,
        ));
    }
    let list = match targets(repo, s, port_of) {
        Ok(l) => l,
        Err(why) => {
            let rows = why
                .into_iter()
                .map(|w| {
                    row(
                        "LAN address",
                        false,
                        format!("GB-684: {w}. Nothing was written"),
                        Some(format!(
                            "declare each machine of [{}] in {} at its management-LAN address (ansible_host=<IPv4>); the mesh address belongs in inventory/mgmt-hosts-mesh.ini",
                            s.core_group, s.inventory
                        )),
                    )
                })
                .collect();
            return Ok(Report::new(verb, rows, EXIT_REFUSED));
        }
    };
    let text = render(s, &list);
    let mut rows: Vec<Check> = list
        .iter()
        .map(|t| {
            row(
                "target",
                true,
                format!("{} at {} (job node)", t.name, t.addr),
                None,
            )
        })
        .collect();
    let current = std::fs::read_to_string(&path).ok();
    if check {
        let same = current.as_deref() == Some(text.as_str());
        rows.push(row(
            "check",
            same,
            if same {
                format!("{rel} holds what the inventory gives")
            } else if current.is_none() {
                format!("GB-684: {rel} is not written")
            } else {
                format!("GB-684: {rel} differs from what the inventory gives")
            },
            (!same).then(|| format!("goatbuilder obs-targets --site {}", s.site)),
        ));
    } else if dry_run {
        rows.push(row("would write", true, format!("{rel}:\n{text}"), None));
    } else if current.as_deref() == Some(text.as_str()) {
        rows.push(row(
            "unchanged",
            true,
            format!("{rel} already holds this list"),
            None,
        ));
    } else {
        let io = |e: std::io::Error| {
            goat_errors::coded("GB-254", format!("cannot write {}: {e}", path.display()))
        };
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir).map_err(io)?;
        }
        let tmp = path.with_extension("yml.obs-targets-tmp");
        std::fs::write(&tmp, &text).map_err(io)?;
        std::fs::rename(&tmp, &path).map_err(io)?;
        rows.push(row("wrote", true, rel, None));
    }
    Ok(Report::new(verb, rows, EXIT_REFUSED))
}

/// The verb: the site's core and obs groups from their type files.
pub fn run(repo: &Path, site: &str, check: bool, dry_run: bool) -> Result<Report> {
    let types = crate::targets::load(repo)?;
    let (Some(core), Some(obs)) = (types.get("core"), types.get("obs")) else {
        return Err(goat_errors::coded(
            "GB-684",
            "the checkout's target types name no core or no obs type",
        )
        .into());
    };
    let s = Site {
        site: site.to_string(),
        inventory: core
            .inventory(site)
            .unwrap_or_else(|| LAN_INVENTORY.to_string()),
        core_group: core.group(site),
        obs_group: obs.group(site),
    };
    let port_of = |node: &str| {
        crate::targets::scalar_of(repo, core, site, node, "node_exporter_port")
            .ok()
            .flatten()
    };
    run_site(repo, &s, check, dry_run, &port_of)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn site() -> Site {
        Site {
            site: "zagros".into(),
            inventory: LAN_INVENTORY.into(),
            core_group: "zagros_hosts".into(),
            obs_group: "zagros_obs_hosts".into(),
        }
    }

    fn checkout(inv: &str) -> crate::testdir::Held<PathBuf> {
        let d = crate::testdir::path("goatbuilder-obs-targets-");
        std::fs::create_dir_all(d.join("ops/ansible/inventory")).unwrap();
        std::fs::write(d.join("ops/ansible").join(LAN_INVENTORY), inv).unwrap();
        d
    }

    const INV: &str = "[zagros_hosts]\ncore-a ansible_host=192.0.2.10 router_role=A\ncore-b ansible_host=192.0.2.11 # B\n\n[zagros_obs_hosts]\nobs-a ansible_host=192.0.2.20\n";

    fn none(_: &str) -> Option<String> {
        None
    }

    fn details(r: &Report) -> String {
        r.checks
            .iter()
            .map(|c| c.detail.clone())
            .collect::<Vec<_>>()
            .join("\n")
    }

    #[test]
    fn writes_each_core_machine_at_its_lan_address_and_check_then_passes() {
        let d = checkout(INV);
        let r = run_site(&d, &site(), false, false, &none).unwrap();
        assert!(r.ok, "{}", details(&r));
        let text = std::fs::read_to_string(
            d.join("ops/ansible/group_vars/zagros_obs_hosts")
                .join(FILE_NAME),
        )
        .unwrap();
        assert!(
            text.starts_with("# written by goatbuilder obs-targets"),
            "{text}"
        );
        assert!(text.ends_with(
            "obs_scrape_targets:\n  - {name: core-a, addr: \"192.0.2.10:9100\", job: node}\n  - {name: core-b, addr: \"192.0.2.11:9100\", job: node}\n"
        ), "{text}");
        let c = run_site(&d, &site(), true, false, &none).unwrap();
        assert!(c.ok, "{}", details(&c));
    }

    #[test]
    fn a_dry_run_and_a_check_write_nothing_and_check_fails_until_written() {
        let d = checkout(INV);
        let out = d
            .join("ops/ansible/group_vars/zagros_obs_hosts")
            .join(FILE_NAME);
        let r = run_site(&d, &site(), false, true, &none).unwrap();
        assert!(
            r.ok && details(&r).contains("192.0.2.11:9100"),
            "{}",
            details(&r)
        );
        let c = run_site(&d, &site(), true, false, &none).unwrap();
        assert!(
            !c.ok
                && details(&c).contains(
                    "GB-684: group_vars/zagros_obs_hosts/scrape-targets.yml is not written"
                ),
            "{}",
            details(&c)
        );
        assert!(!out.exists());
    }

    #[test]
    fn a_core_machine_declared_at_a_mesh_address_or_a_placeholder_is_refused() {
        let d = checkout("[zagros_hosts]\ncore-a ansible_host=100.127.0.10\ncore-b ansible_host=TBD_CORE_B\ncore-c\n\n[zagros_obs_hosts]\nobs-a\n");
        let r = run_site(&d, &site(), false, false, &none).unwrap();
        let t = details(&r);
        assert!(!r.ok && r.exit == EXIT_REFUSED, "{t}");
        assert!(t.contains("core-a under [zagros_hosts] in inventory/mgmt-hosts.ini: 100.127.0.10 is a mesh address"), "{t}");
        assert!(t.contains("'TBD_CORE_B' is not an IPv4 address"), "{t}");
        assert!(
            t.contains(
                "core-c under [zagros_hosts] in inventory/mgmt-hosts.ini has no ansible_host="
            ),
            "{t}"
        );
        assert!(!d.join("ops/ansible/group_vars/zagros_obs_hosts").exists());
    }

    #[test]
    fn another_file_of_the_obs_group_setting_the_list_is_refused() {
        let d = checkout(INV);
        let gv = d.join("ops/ansible/group_vars/zagros_obs_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(gv.join("vars.yml"), "has_obs_host: true\nobs_scrape_targets:\n  - {name: x, addr: \"192.0.2.9:9100\", job: node}\n").unwrap();
        let r = run_site(&d, &site(), false, false, &none).unwrap();
        assert!(
            !r.ok
                && details(&r).contains(
                    "GB-684: group_vars/zagros_obs_hosts/vars.yml already sets obs_scrape_targets"
                ),
            "{}",
            details(&r)
        );
        assert!(!gv.join(FILE_NAME).exists());
    }

    #[test]
    fn a_site_with_no_obs_group_or_no_core_machine_is_refused() {
        let d = checkout("[zagros_hosts]\ncore-a ansible_host=192.0.2.10\n");
        let r = run_site(&d, &site(), false, false, &none).unwrap();
        assert!(
            !r.ok && details(&r).contains("has no [zagros_obs_hosts] group"),
            "{}",
            details(&r)
        );
        let d = checkout("[zagros_hosts]\n\n[zagros_obs_hosts]\nobs-a\n");
        let r = run_site(&d, &site(), false, false, &none).unwrap();
        assert!(
            !r.ok && details(&r).contains("declares no machine under [zagros_hosts]"),
            "{}",
            details(&r)
        );
    }

    #[test]
    fn a_declared_exporter_port_is_used() {
        let d = checkout(INV);
        let port = |n: &str| (n == "core-b").then(|| "9101".to_string());
        let r = run_site(&d, &site(), false, true, &port).unwrap();
        let t = details(&r);
        assert!(
            t.contains("\"192.0.2.10:9100\"") && t.contains("\"192.0.2.11:9101\""),
            "{t}"
        );
    }

    #[test]
    fn an_exporter_port_that_is_not_a_number_is_refused() {
        let d = checkout(INV);
        let port = |n: &str| (n == "core-b").then(|| "{{ exporter_port }}".to_string());
        let r = run_site(&d, &site(), false, false, &port).unwrap();
        let t = details(&r);
        assert!(
            !r.ok && t.contains("core-b: node_exporter_port is '{{ exporter_port }}'"),
            "{t}"
        );
        assert!(!d.join("ops/ansible/group_vars/zagros_obs_hosts").exists());
    }

    #[test]
    fn the_verb_reads_the_groups_from_the_shipped_type_files() {
        let d = checkout(INV);
        let gv = d.join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(gv.join("vars.yml"), "node_exporter_port: 9102\n").unwrap();
        let r = run(&d, "zagros", false, true).unwrap();
        let t = details(&r);
        assert!(r.ok && t.contains("\"192.0.2.10:9102\""), "{t}");
    }
}
