//! Mesh DNS and LAN DNS for a joining site.

use super::*;

/// The mesh DNS zone file a site serves: the `ops/dns/<dir>/mesh-hosts` whose
/// records carry `zone`, as ops/dns/generate-mesh-hosts.py finds it. Returns
/// the directory name and the first name the file answers.
fn zone_file(repo: &Path, zone: &str) -> Option<(String, String)> {
    let mut dirs: Vec<_> = std::fs::read_dir(repo.join("ops/dns"))
        .ok()?
        .flatten()
        .map(|e| e.path())
        .collect();
    dirs.sort();
    dirs.into_iter().find_map(|d| {
        let text = std::fs::read_to_string(d.join("mesh-hosts")).ok()?;
        let name = text
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .filter_map(|l| l.split_whitespace().last())
            .find(|n| n.ends_with(zone))?
            .to_string();
        Some((d.file_name()?.to_string_lossy().into_owned(), name))
    })
}

/// What a joining site's mesh DNS step runs with, derived from the
/// checkout: the zone, its file's directory and a name it answers (the play's
/// smoke test), the site's nameserver group, the founder's management API and
/// the variable holding its token, and the founder's core group, whose first
/// host is the second replica. `goatbuilder inputs join-node` lists the same.
#[derive(Debug, Clone)]
pub(crate) struct MeshDns {
    pub zone: String,
    pub dir: String,
    pub first_name: String,
    pub group_name: String,
    pub api: String,
    pub token: String,
    pub peer_group: String,
}

pub(crate) fn mesh_dns_values(
    repo: &Path,
    gv: &Path,
    site: &str,
    founder: &str,
) -> Result<MeshDns> {
    let founder_us = founder.replace('-', "_");
    let founder_gv = repo
        .join("ops/ansible/group_vars")
        .join(format!("{founder_us}_hosts"))
        .join("vars.yml");
    let founder_zone = gv_first(&founder_gv, "site_dns_zone");
    let zone = Some(gv_first(gv, "site_dns_zone"))
        .filter(|z| !z.is_empty())
        .unwrap_or_else(|| founder_zone.clone());
    if zone.is_empty() {
        return Err(goat_errors::coded("GB-280", format!("{site} has no mesh DNS zone to serve: neither group_vars/{}_hosts nor group_vars/{founder_us}_hosts declares site_dns_zone. Declare it, then generate the zone: python3 ops/dns/generate-mesh-hosts.py", site.replace('-', "_"))).into());
    }
    let Some((dir, first_name)) = zone_file(repo, &zone) else {
        return Err(goat_errors::coded("GB-280", format!("{site} has no mesh DNS zone to serve: no ops/dns/*/mesh-hosts carries {zone}. Generate it from the goatnet's registry (python3 ops/dns/generate-mesh-hosts.py, or --init <site_id> for a zone that has none yet) and commit it; without it the site, cut off from {founder}, resolves none of the goatnet's names")).into());
    };
    // The founder's management, as the founder's own group_vars name it: the
    // name it declares for it (public_mgmt_fqdn), which on a LAN goatlite is
    // netbird.<zone>, not the zone; else its zone (a site whose management is
    // fronted at the zone's apex). The joining site's zone is never taken.
    let founder_group = format!("{founder_us}_hosts");
    let plain = |k: &str| {
        group_value(repo, &founder_group, k)
            .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
            .filter(|v| !v.is_empty() && !v.contains("{{"))
    };
    let Some(api_zone) = plain("public_mgmt_fqdn").or_else(|| plain("site_dns_zone")) else {
        return Err(goat_errors::coded("GB-497", format!("{site}'s mesh DNS step registers its nameserver group through {founder}'s management API, and group_vars/{founder_group} names that management neither by public_mgmt_fqdn nor by site_dns_zone. Declare one there (public_mgmt_fqdn: the name {founder}'s management answers at), then run again")).into());
    };
    Ok(MeshDns {
        zone,
        dir,
        first_name,
        group_name: format!("{site}-mesh-dns"),
        api: format!("https://{api_zone}/api"),
        token: format!("{}_NB_API_TOKEN", founder_us.to_uppercase()),
        peer_group: format!("{founder_us}_hosts"),
    })
}

/// What the founder's management API token is for, as the gate before the
/// mesh DNS step says it (join-node and standup alike).
pub(crate) const MESH_DNS_TOKEN_FOR: &str = "the mesh DNS step registers this site's nameserver group through the founder's management API with it";

/// The gate before the mesh DNS step: the founder's API token resolves
/// through the injector, else GB-281 names the variable (never its value).
pub(crate) fn mesh_dns_token_gate(r: &str, token: &str) -> String {
    api_token_gate(r, "GB-281", token, MESH_DNS_TOKEN_FOR)
}

/// A gate on a management API token: it resolves through the injector, else
/// `code` names the variable and what it is for, never its value.
pub(super) fn api_token_gate(r: &str, code: &str, token: &str, what: &str) -> String {
    format!(
        "'{r}/ops/scripts/with-secrets' '{r}/ops/scripts/require-secret.sh' {code} {} {}",
        sh_word(token),
        sh_quote(what)
    )
}

/// The zone a founder serves with its LAN DNS (lan-coredns), as
/// lan-coredns-deploy.yml reads it: the founder's group declares
/// `lan_coredns_enabled: true`, and `ops/dns/<site_id>/<lan_dns_zone>.hosts` is
/// in the checkout. Its zone and that file's path, relative to the checkout.
struct LanZone {
    zone: String,
    rel: String,
}

fn founder_lan_zone(repo: &Path, founder: &str, founder_group: &str) -> Option<LanZone> {
    let says = |k: &str| {
        crate::federate::preflight::group_var(repo, founder_group, k)
            .or_else(|| crate::federate::preflight::group_var(repo, "all", k))
    };
    if says("lan_coredns_enabled").as_deref() != Some("true") {
        return None;
    }
    let id = says("site_id").unwrap_or_else(|| founder.to_string());
    let zone = says("lan_dns_zone").unwrap_or_else(|| format!("{id}.lan"));
    let rel = format!("ops/dns/{id}/{zone}.hosts");
    repo.join(&rel).is_file().then_some(LanZone { zone, rel })
}

/// A hosts file's lines as (address, name) pairs, comments dropped.
fn hosts_pairs(text: &str) -> Vec<(String, String)> {
    text.lines()
        .map(|l| {
            l.split('#')
                .next()
                .unwrap_or("")
                .split_whitespace()
                .collect::<Vec<_>>()
        })
        .filter(|f| f.len() > 1)
        .flat_map(|f| {
            f[1..]
                .iter()
                .map(|n| (f[0].to_string(), n.to_string()))
                .collect::<Vec<_>>()
        })
        .collect()
}

/// Phase 13's DNS step for a joiner of a goatnet whose founder serves its zone
/// with LAN DNS (a goatlite on one LAN): there is no mesh zone to replicate,
/// and every peer resolves the zone through the founder's LAN DNS (its
/// account-init nameserver group). The joiner's names resolve there only if
/// the founder's zone file carries them, so a joiner whose own LAN zone has a
/// name of the zone that the founder's file lacks, or has at another address,
/// is refused when the plan is made (GB-615), naming each line; otherwise the
/// founder's LAN DNS is run again, so it serves the file as committed. A
/// joiner with no LAN zone of its own gets a SKIP line.
fn lan_dns_at_founder(cx: &Converge, ev: &mut Vec<Phase>, lan: &LanZone) -> Result<()> {
    let Converge {
        repo,
        r,
        site_group,
        founder_site: founder,
        founder_group,
        pre,
        inv,
        ..
    } = *cx;
    let site = cx.o.site;
    let says = |k: &str| {
        crate::federate::preflight::group_var(repo, site_group, k)
            .or_else(|| crate::federate::preflight::group_var(repo, "all", k))
    };
    let id = says("site_id").unwrap_or_else(|| site.to_string());
    let own_rel = format!(
        "ops/dns/{id}/{}.hosts",
        says("lan_dns_zone").unwrap_or_else(|| format!("{id}.lan"))
    );
    let own = (says("lan_coredns_enabled").as_deref() == Some("true"))
        .then(|| std::fs::read_to_string(repo.join(&own_rel)).ok())
        .flatten();
    let Some(own) = own else {
        let why = format!("[mesh DNS] {founder} serves the goatnet's zone {} with its LAN DNS ({}), not a mesh zone, so there is no replica to run; {site} serves no LAN zone of its own, so its names, oauth2.{id}.{} among them, resolve only once they are added to that file by hand", lan.zone, lan.rel, lan.zone);
        ev.push(p13(
            "SKIP",
            &why,
            format!("echo {}", sh_quote(&format!(">> {why}"))),
        ));
        return Ok(());
    };
    let founders = hosts_pairs(&std::fs::read_to_string(repo.join(&lan.rel)).unwrap_or_default());
    let suffix = format!(".{}", lan.zone);
    let missing: Vec<String> = hosts_pairs(&own)
        .into_iter()
        .filter(|(_, n)| n.ends_with(&suffix))
        .filter(|(a, n)| !founders.iter().any(|(fa, fname)| fname == n && fa == a))
        .map(|(a, n)| {
            let now = founders
                .iter()
                .find(|(_, fname)| *fname == n)
                .map(|(fa, _)| format!(" (it has {n} at {fa})"))
                .unwrap_or_default();
            format!("{a}    {n}{now}")
        })
        .collect();
    if !missing.is_empty() {
        return Err(goat_errors::coded("GB-615", format!("{founder} serves the goatnet's zone {} with its LAN DNS, and every peer resolves the zone there; {} lacks names {site} serves in {own_rel}, so no peer would resolve them. Add these lines to {}, then run join-node again. Nothing was changed:\n  {}", lan.zone, lan.rel, lan.rel, missing.join("\n  "))).into());
    }
    let label = format!("[mesh DNS] {founder}'s LAN DNS serves {site}'s names: {founder} serves the goatnet's zone {} with its LAN DNS ({}), which carries every name of {own_rel}; run again at {founder}, so every peer that resolves the zone finds {site}'s names. There is no mesh zone to replicate at {site}", lan.zone, lan.rel);
    ev.push(p13(
        "A",
        &label,
        format!(
            "cd '{r}/ops/ansible' && {pre} {inv} lan-coredns-deploy.yml -e target={founder_group}"
        ),
    ));
    Ok(())
}

/// Phase 13's mesh DNS step for a joiner's core node (gate row I3, ADR 1235).
/// A site cut off from its founder still resolves the goatnet's names only if
/// it runs a resolver of its own. goat-coredns.yml puts a CoreDNS replica of
/// the goatnet's zone on the node, and registers the site's own nameserver
/// group, `<site>-mesh-dns`, which lists this replica first and the founder's
/// second. A gate before it refuses an unset or unresolved API token
/// (GB-281); a site with no zone file to serve is refused when the plan is
/// made (GB-280).
///
/// NetBird assigns a created nameserver group's id, so on a goatnet with a hub
/// (`goatnet_hub_site`) only the hub creates one (class 5, GB-560). There the
/// node's run writes no NetBird object (`mesh_dns_register_group=false`), and
/// the group is written by the play's NetBird part (`--tags
/// netbird-nameserver`) run on the hub's group, through the hub's management,
/// with the joiner's servers and names given to it: the play's class-5 check
/// then judges the hub, as the `*-at-hub` steps are judged. With no hub named,
/// or one that no `<site_id>_hosts` group is, the node's run writes the group
/// through the founder's management.
pub(super) fn mesh_dns(cx: &Converge, ev: &mut Vec<Phase>) -> Result<()> {
    let Converge {
        repo,
        gv,
        site_group,
        founder_site: founder,
        founder_group,
        pre,
        inv,
        ..
    } = *cx;
    let (site, node) = (cx.o.site, cx.o.node);
    let r = repo.display().to_string();
    let m = match mesh_dns_values(repo, gv, site, founder) {
        Ok(m) => m,
        Err(e)
            if e.downcast_ref::<goat_errors::Coded>()
                .is_some_and(|c| c.code == "GB-280") =>
        {
            // The zone mesh DNS looked for: the site's site_dns_zone, else the founder's.
            let wanted = [
                gv_first(gv, "site_dns_zone"),
                group_value(repo, founder_group, "site_dns_zone")
                    .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
                    .unwrap_or_default(),
            ]
            .into_iter()
            .find(|z| !z.is_empty());
            let Some(lan) = founder_lan_zone(repo, founder, founder_group)
                .filter(|l| wanted.as_deref() == Some(l.zone.as_str()))
            else {
                return Err(e);
            };
            return lan_dns_at_founder(cx, ev, &lan);
        }
        Err(e) => return Err(e),
    };
    let MeshDns {
        zone,
        dir,
        first_name,
        group_name,
        api,
        token,
        peer_group,
    } = &m;
    let p = |kind: &'static str, label: String, cmd: String| Phase {
        n: 13,
        kind,
        label,
        cmd,
        writes: Vec::new(),
    };
    let replica = format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml -l {node} -e mesh_dns_zone_dir_name={} -e mesh_coredns_smoke_test_name={}", sh_word(dir), sh_word(first_name));
    // The hub as the play's class-5 check reads it: the site's own
    // goatnet_hub_site, else group_vars/all's.
    let Some((hub, hub_group)) = declared_hub(repo, site_group) else {
        // The token is resolved through the injector, as the play reads it; its
        // value is never printed or put on a command line.
        ev.push(p("GATE", format!("[mesh DNS] the founder's management API token ({token}) resolves, before anything registers the site's nameserver group"), mesh_dns_token_gate(&r, token)));
        ev.push(p("A", format!("[mesh DNS] a replica of the goatnet's zone ({zone}, ops/dns/{dir}/mesh-hosts) on the node, and the site's own nameserver group {group_name}, this replica first and {founder}'s second, written through {founder}'s management: a site cut off from {founder} still resolves the goatnet's names"), format!("{replica} -e netbird_nameserver_group_name={} -e netbird_api={} -e netbird_api_token_envvar={} -e mesh_dns_peer_replica_group={}", sh_word(group_name), sh_word(api), sh_word(token), sh_word(peer_group))));
        return Ok(());
    };
    let h = mesh_dns_at_hub(repo, site, site_group, founder_group, &m, &hub, &hub_group)?;
    ev.push(p("GATE", format!("[mesh DNS] the hub's management API token ({}) resolves, before the node changes; the play asserts it on every run", h.token), mesh_dns_token_gate(&r, &h.token)));
    ev.push(p("A", format!("[mesh DNS] a replica of the goatnet's zone ({zone}, ops/dns/{dir}/mesh-hosts) on the node; it writes no NetBird object: the site's nameserver group is written at the goatnet's hub, next"), format!("{replica} -e netbird_api_token_envvar={} -e mesh_dns_register_group=false", sh_word(&h.token))));
    ev.push(p("A", format!("[mesh DNS] the site's own nameserver group {group_name}, {node}'s replica first and {founder}'s second, written at the goatnet's hub ({hub}, {hub_group}; goat-coredns.yml's NetBird part, whose class-5 check judges the hub): a site cut off from {founder} still resolves the goatnet's names"), mesh_dns_hub_cmd(&r, pre, inv, &m, &h, node, &format!("\\\"{node}\\\""))));
    Ok(())
}

/// Where a joining site's nameserver group is written when the goatnet names
/// a hub (class 5, GB-560): the hub's group, its management and that
/// management's token variable, and the site's handset switch.
#[derive(Debug, Clone)]
pub(crate) struct MeshDnsHub {
    /// The joining site the group serves: its description names it, not the hub.
    pub site: String,
    pub group: String,
    pub api: String,
    pub token: String,
    pub handset: String,
}

/// The hub's management, named as the founder's is (mesh_dns_values): the
/// founder's own when the hub is the founder's group. The site's handset
/// group (ADR 1175), under the site's own names, when the site turns it on;
/// never the hub's.
pub(crate) fn mesh_dns_at_hub(
    repo: &Path,
    site: &str,
    site_group: &str,
    founder_group: &str,
    m: &MeshDns,
    hub: &str,
    hub_group: &str,
) -> Result<MeshDnsHub> {
    let (api, token) = if hub_group == founder_group {
        (m.api.clone(), m.token.clone())
    } else {
        let plain = |k: &str| {
            group_value(repo, hub_group, k)
                .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
                .filter(|v| !v.is_empty() && !v.contains("{{"))
        };
        let Some(api_zone) = plain("public_mgmt_fqdn").or_else(|| plain("site_dns_zone")) else {
            return Err(goat_errors::coded("GB-497", format!("{site}'s nameserver group is written through the goatnet's hub's management ({hub}), and group_vars/{hub_group} names that management neither by public_mgmt_fqdn nor by site_dns_zone. Declare one there, then run again")).into());
        };
        (
            format!("https://{api_zone}/api"),
            format!(
                "{}_NB_API_TOKEN",
                hub_group.trim_end_matches("_hosts").to_uppercase()
            ),
        )
    };
    let own = crate::ansible_yaml::group_vars(repo, site_group)
        .ok()
        .unwrap_or_default();
    let all = crate::ansible_yaml::group_vars(repo, "all")
        .ok()
        .unwrap_or_default();
    let handset = if own
        .get("handset_dns_enabled")
        .or_else(|| all.get("handset_dns_enabled"))
        .is_some_and(ansible_bool)
    {
        let prefix = own
            .get("netbird_site_prefix")
            .and_then(|v| v.as_str())
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty() && !v.contains("{{"))
            .unwrap_or_else(|| site.to_uppercase());
        format!("-e handset_dns_enabled=true -e handset_dns_group_name={} -e handset_dns_group_member={}", sh_word(&format!("{site}-handset-dns")), sh_word(&format!("{prefix}-HANDSET")))
    } else {
        "-e handset_dns_enabled=false".to_string()
    };
    Ok(MeshDnsHub {
        site: site.to_string(),
        group: hub_group.to_string(),
        api,
        token,
        handset,
    })
}

/// The hub's run of goat-coredns.yml's NetBird part for a joining site's
/// nameserver group: limited to the hub's group, so the play's class-5 check
/// judges the hub, with the site's servers (`host`, and `index`, the Jinja
/// key of its first replica in hostvars) first and the founder's second.
pub(crate) fn mesh_dns_hub_cmd(
    r: &str,
    pre: &str,
    inv: &str,
    m: &MeshDns,
    h: &MeshDnsHub,
    host: &str,
    index: &str,
) -> String {
    let peer = &m.peer_group;
    // JSON, so Ansible takes it as the list the play's own default builds;
    // its templates are resolved against the run's inventory.
    let servers = format!(
        r#"{{"mesh_dns_servers": [{{"host": "{host}", "mesh_ip": "{{{{ hostvars[{index}].mesh_ip_a }}}}"}}, {{"host": "{{{{ groups[\"{peer}\"][0] }}}}", "mesh_ip": "{{{{ hostvars[groups[\"{peer}\"][0]].mesh_ip_a }}}}"}}]}}"#
    );
    format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml -l {} --tags netbird-nameserver -e netbird_nameserver_group_name={} -e mesh_dns_group_site={} -e netbird_nameserver_domain={} -e netbird_api={} -e netbird_api_token_envvar={} {} -e {}", h.group, sh_word(&m.group_name), sh_word(&h.site), sh_word(&m.zone), sh_word(&h.api), sh_word(&h.token), h.handset, sh_quote(&servers))
}

/// The goatnet's hub as a joining site's group_vars (or group_vars/all)
/// name it, a plain value, and the inventory group that is that Spock node.
pub(crate) fn declared_hub(repo: &Path, site_group: &str) -> Option<(String, String)> {
    let plain = |g: &str| {
        group_value(repo, g, "goatnet_hub_site")
            .and_then(|v| v.as_str().map(|t| t.trim().to_string()))
            .filter(|v| !v.is_empty() && !v.contains("{{"))
    };
    let hub = plain(site_group).or_else(|| plain("all"))?;
    let group = hub_group(repo, &hub)?;
    (group != site_group).then_some((hub, group))
}

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;

    /// A goatnet whose founder serves its zone with LAN DNS (a goatlite on one
    /// LAN) has no mesh zone, so a joiner's mesh DNS replica has nothing to
    /// serve, and GB-280 stopped the run. Peers resolve the zone through the
    /// founder's LAN DNS, so the joiner's names must be in the founder's zone
    /// file: the plan is refused (GB-615) naming each line the founder's file
    /// lacks, and with them, phase 13 reloads the founder's LAN DNS in place of
    /// a replica. A joiner with no LAN zone of its own gets a SKIP line; a
    /// founder that does not run LAN DNS is still refused with GB-280.
    #[test]
    fn a_joiner_of_a_lan_dns_goatnet_puts_its_names_in_the_founders_zone() {
        let t = joiner_checkout();
        let w = |p: &str, s: &str| {
            let f = t.path().join(p);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, s).unwrap();
        };
        std::fs::remove_file(t.path().join("ops/dns/zagros/mesh-hosts")).unwrap();
        w(
            "ops/ansible/group_vars/zagros_hosts/lan.yml",
            "site_id: zagros\nlan_coredns_enabled: true\nlan_dns_zone: zagros.example.org\n",
        );
        let founder =
            "192.0.2.10    mgmt-zagros-01.zagros.example.org isitup.zagros.zagros.example.org\n";
        w("ops/dns/zagros/zagros.example.org.hosts", founder);
        w(
            "ops/ansible/group_vars/zagros_b_hosts/lan.yml",
            "site_id: zagros-b\nlan_coredns_enabled: true\nlan_dns_zone: zagros.example.org\n",
        );
        w("ops/dns/zagros-b/zagros.example.org.hosts", &format!("{founder}192.0.2.20    mgmt-zagros-b-01.zagros.example.org oauth2.zagros-b.zagros.example.org\n"));
        let o = opts("zagros-b", "core", "zagros");
        let Err(e) = plan(t.path(), &o) else {
            panic!("a founder's zone without the joiner's names is refused")
        };
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-615"),
            "{e}"
        );
        let text = e.to_string();
        for want in [
            "ops/dns/zagros/zagros.example.org.hosts",
            "192.0.2.20    mgmt-zagros-b-01.zagros.example.org",
            "192.0.2.20    oauth2.zagros-b.zagros.example.org",
        ] {
            assert!(text.contains(want), "{want:?} in {text}");
        }
        assert!(
            !text.contains("isitup.zagros.zagros.example.org"),
            "a name the founder's file has is not asked for: {text}"
        );
        // With the joiner's names in the founder's file: the founder's LAN DNS
        // is reloaded in phase 13, and no mesh replica or token gate is planned.
        w("ops/dns/zagros/zagros.example.org.hosts", &format!("{founder}192.0.2.20    mgmt-zagros-b-01.zagros.example.org oauth2.zagros-b.zagros.example.org\n"));
        let ph = plan(t.path(), &o).unwrap();
        let lan = ph
            .iter()
            .find(|p| {
                p.cmd
                    .contains("lan-coredns-deploy.yml -e target=zagros_hosts")
            })
            .expect("the founder's LAN DNS is reloaded");
        assert_eq!((lan.n, lan.kind), (13, "A"), "{}", lan.label);
        assert!(
            lan.label
                .contains("ops/dns/zagros/zagros.example.org.hosts"),
            "{}",
            lan.label
        );
        assert!(
            ph.iter()
                .all(|p| !p.cmd.contains("goat-coredns.yml") && !p.cmd.contains("GB-281")),
            "no mesh replica on a LAN DNS goatnet"
        );
        // A joiner with no LAN zone of its own: a SKIP line says why.
        std::fs::remove_file(t.path().join("ops/dns/zagros-b/zagros.example.org.hosts")).unwrap();
        w(
            "ops/ansible/group_vars/zagros_b_hosts/lan.yml",
            "site_id: zagros-b\nlan_dns_zone: zagros.example.org\n",
        );
        let ph = plan(t.path(), &o).unwrap();
        assert!(
            ph.iter().any(|p| p.n == 13
                && p.kind == "SKIP"
                && p.label.contains("[mesh DNS]")
                && p.label.contains("LAN DNS")),
            "a SKIP line names the LAN DNS"
        );
        // A founder whose LAN zone is not the goatnet's zone: GB-280.
        w(
            "ops/ansible/group_vars/zagros_hosts/lan.yml",
            "site_id: zagros\nlan_coredns_enabled: true\nlan_dns_zone: zagros.lan\n",
        );
        w(
            "ops/dns/zagros/zagros.lan.hosts",
            "192.0.2.10    mgmt-zagros-01.zagros.lan\n",
        );
        let Err(e) = plan(t.path(), &o) else {
            panic!("another zone than the goatnet's")
        };
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-280"),
            "{e}"
        );
        // A founder that runs no LAN DNS still has no zone to serve: GB-280.
        w(
            "ops/ansible/group_vars/zagros_hosts/lan.yml",
            "site_id: zagros\nlan_dns_zone: zagros.example.org\n",
        );
        let Err(e) = plan(t.path(), &o) else {
            panic!("no zone to serve")
        };
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-280"),
            "{e}"
        );
    }

    /// Gate row I3: a joiner's core node runs its own mesh DNS replica in
    /// phase 13, after Ory and signal federation (ADR 1235). A gate first
    /// refuses an unset or unresolved founder API token (GB-281); the play
    /// then serves the goatnet's zone on the node, registers the site's own
    /// nameserver group through the founder's management, and lists the
    /// node's replica first and the founder's second. A site with no zone to
    /// serve is refused when the plan is made (GB-280). Other classes run no
    /// mesh DNS.
    #[test]
    fn a_joiner_core_node_runs_its_mesh_dns_replica_after_ory() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no phase runs {needle}"))
        };
        let (ory, fed, gate, dns) = (
            at("ory-deploy.yml"),
            at("signal-federation-check.py"),
            at("GB-281"),
            at("goat-coredns.yml"),
        );
        assert!(
            ory < fed && fed < gate && gate + 1 == dns,
            "{ory} {fed} {gate} {dns}"
        );
        assert_eq!(
            (ph[gate].n, ph[gate].kind, ph[dns].n, ph[dns].kind),
            (13, "GATE", 13, "A")
        );
        assert!(
            ph[gate].cmd.contains("with-secrets") && ph[gate].cmd.contains("ZAGROS_NB_API_TOKEN"),
            "{}",
            ph[gate].cmd
        );
        let c = &ph[dns].cmd;
        for want in [
            " -l node-x ",
            "-e mesh_dns_zone_dir_name=zagros ",
            "-e netbird_nameserver_group_name=zagros-b-mesh-dns ",
            "-e netbird_api=https://netbird.zagros.example.org/api ",
            "-e netbird_api_token_envvar=ZAGROS_NB_API_TOKEN ",
            "-e mesh_dns_peer_replica_group=zagros_hosts",
        ] {
            assert!(c.contains(want), "{want:?} in {c}");
        }
        // After mesh DNS, phase 13 holds only the single-host obs step.
        assert!(
            ph[dns + 1..]
                .iter()
                .all(|p| p.n > 13 || p.label.starts_with("[obs, single-host]")),
            "mesh DNS ends phase 13 but for the obs step"
        );
        // Other classes run no mesh DNS.
        assert!(plan(t.path(), &opts("zagros-b", "obs", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("goat-coredns.yml")));
        // No zone to serve: refused when the plan is made.
        std::fs::remove_file(t.path().join("ops/dns/zagros/mesh-hosts")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-280"),
            "{e}"
        );
        assert!(e.to_string().contains("zagros.example.org"), "{e}");
    }

    /// Class 5 (GB-560): NetBird assigns a nameserver group's id, so only the
    /// goatnet's hub creates one. With a hub named, the joiner's node gets the
    /// zone's replica and writes no NetBird object (mesh_dns_register_group
    /// false); the site's group is then written by goat-coredns.yml's NetBird
    /// part run on the hub's group, through the hub's management, listing the
    /// joiner's replica first and the founder's second, so the play's class-5
    /// check judges the hub. The hub's own handset group is never touched.
    #[test]
    fn a_joiners_mesh_dns_group_is_written_at_the_hub() {
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        std::fs::write(gvd.join("all.yml"), "goatnet_hub_site: zagros\n").unwrap();
        // Phase 13's goat-coredns.yml steps, as (label, command).
        let steps = || -> Vec<(String, String)> {
            plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .unwrap()
                .into_iter()
                .filter(|p| p.cmd.contains("goat-coredns.yml"))
                .map(|p| (p.label, p.cmd))
                .collect()
        };
        let dns = steps();
        assert_eq!(dns.len(), 2, "{dns:#?}");
        let (node, hub) = (&dns[0].1, &dns[1].1);
        // No step runs the play at the joiner with the group write on.
        for (_, c) in dns.iter().filter(|(_, c)| c.contains(" -l node-x ")) {
            assert!(c.contains("-e mesh_dns_register_group=false"), "{c}");
        }
        assert!(
            node.contains(" goat-coredns.yml -l node-x ")
                && node.contains("-e mesh_dns_register_group=false"),
            "{node}"
        );
        // The play asserts its API token before any task (whatever the switch),
        // so the node's run names the hub's token too, and its gate comes first.
        assert!(
            node.contains("-e netbird_api_token_envvar=ZAGROS_NB_API_TOKEN"),
            "{node}"
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .position(|p| p.kind == "GATE" && p.cmd.contains("GB-281"))
            .expect("the token gate");
        assert!(
            ph[gate + 1].cmd.contains("mesh_dns_register_group=false"),
            "the gate comes before the node's run: {}",
            ph[gate + 1].cmd
        );
        assert!(!node.contains("netbird-nameserver"), "{node}");
        for want in [
            " goat-coredns.yml -l zagros_hosts --tags netbird-nameserver ",
            "-e netbird_nameserver_group_name=zagros-b-mesh-dns ",
            "-e mesh_dns_group_site=zagros-b ",
            "-e netbird_nameserver_domain=zagros.example.org ",
            "-e netbird_api=https://netbird.zagros.example.org/api ",
            "-e netbird_api_token_envvar=ZAGROS_NB_API_TOKEN ",
            "-e handset_dns_enabled=false",
            r#"'{"mesh_dns_servers": [{"host": "node-x", "mesh_ip": "{{ hostvars[\"node-x\"].mesh_ip_a }}"}, {"host": "{{ groups[\"zagros_hosts\"][0] }}", "mesh_ip": "{{ hostvars[groups[\"zagros_hosts\"][0]].mesh_ip_a }}"}]}'"#,
        ] {
            assert!(hub.contains(want), "{want:?} in {hub}");
        }
        assert!(!hub.contains("mesh_dns_register_group=false"), "{hub}");
        assert!(dns[1].0.contains("hub (zagros"), "{}", dns[1].0);
        // The joiner's own handset group, when it turns handset DNS on, is
        // written at the hub under the joiner's names.
        std::fs::write(
            gvd.join("zagros_b_hosts/handset.yml"),
            "handset_dns_enabled: true\n",
        )
        .unwrap();
        let hub = steps()[1].1.clone();
        for want in [
            "-e handset_dns_enabled=true ",
            "-e handset_dns_group_name=zagros-b-handset-dns ",
            "-e handset_dns_group_member=ZAGROS-B-HANDSET",
        ] {
            assert!(hub.contains(want), "{want:?} in {hub}");
        }
        // No hub named: one step at the node, as before (one site: class 5
        // has nothing to decide).
        std::fs::remove_file(gvd.join("all.yml")).unwrap();
        let dns = steps();
        assert_eq!(dns.len(), 1);
        assert!(
            dns[0].1.contains(" -l node-x ") && !dns[0].1.contains("mesh_dns_register_group"),
            "{}",
            dns[0].1
        );
    }

    /// GB-641 and the order of phase 13: a LAN joiner's front door runs
    /// lan-traefik-routes.yml before the site services deploy lan-coredns.
    /// When the run plans the console's own Traefik run (after lan-coredns),
    /// the front door leaves the DNS check to it, and that run passes the
    /// check on explicitly; when it plans none, the front door checks.
    #[test]
    fn a_lan_joiners_console_dns_is_checked_only_after_its_lan_dns_is_deployed() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "id-admin-console-deploy.yml",
            "onboard-runner-deploy.yml",
            "lan-traefik-routes.yml",
            "lan-coredns-deploy.yml",
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("id-admin-console-deploy.yml"),
            "---\n# id_admin_console_kratos_admin_token\n",
        )
        .unwrap();
        std::fs::write(a.join("group_vars/zagros_b_hosts/island.yml"), "island_write_classes: [1]\ngoatnet_hub_site: zagros\nid_admin_console_kratos_admin_token: \"{{ lookup('env', 'ZAGROS_B_KRATOS_ADMIN_TOKEN') }}\"\n").unwrap();
        let gv = a.join("group_vars/zagros_b_hosts/vars.yml");
        let base = std::fs::read_to_string(&gv).unwrap();
        std::fs::write(
            &gv,
            format!("{base}signal_federation_absent_reason: one node holds every peer\n"),
        )
        .unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        std::fs::create_dir_all(t.path().join("ops/dns/zagros-b")).unwrap();
        std::fs::write(t.path().join("ops/dns/zagros-b/zagros-b.lan.hosts"), "192.0.2.20    mgmt-zagros-b-01.zagros-b.lan oauth2.zagros-b.zagros-b.lan admin.auth.zagros-b.zagros-b.lan\n").unwrap();
        g3_record(t.path(), &["1"]);
        fake_model(
            t.path(),
            r#"{"lan-coredns": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let cmds: Vec<&String> = ph.iter().map(|p| &p.cmd).collect();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.n == 13 && p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no step runs {needle}: {cmds:#?}"))
        };
        let door = ph
            .iter()
            .position(|p| p.label.starts_with("[front door]"))
            .unwrap_or_else(|| panic!("no front door: {cmds:#?}"));
        let dns = at(" lan-coredns-deploy.yml -e target=zagros_b_hosts");
        let console = at(" id-admin-console-deploy.yml -e target=zagros_b_hosts -l node-x");
        let router = console + 1;
        // The front door comes before the LAN DNS, and does not ask it.
        assert!(
            door < dns,
            "the front door runs before lan-coredns: {cmds:#?}"
        );
        assert!(
            ph[door].cmd.contains(" lan-traefik-routes.yml ")
                && ph[door]
                    .cmd
                    .contains(" -e lan_routes_check_console_dns=false "),
            "{}",
            ph[door].cmd
        );
        // The console's router comes after the LAN DNS, and asks it strictly.
        assert!(
            dns < console,
            "lan-coredns runs before the console: {cmds:#?}"
        );
        assert!(ph[router].cmd.ends_with(" lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -e lan_routes_check_console_dns=true -l node-x"), "{}", ph[router].cmd);
        // Only the front door turns the check off.
        assert_eq!(
            cmds.iter()
                .filter(|c| c.contains("lan_routes_check_console_dns=false"))
                .count(),
            1,
            "{cmds:#?}"
        );
        // With the console on this node, no extra step: its own Traefik run asks.
        assert!(
            ph.iter().all(|p| !p
                .label
                .starts_with("[site services] the identity console's name")),
            "{cmds:#?}"
        );
        assert!(ph[door].label.ends_with("by a strict run of the play's DNS tasks after lan-coredns is deployed, later in this run"), "{}", ph[door].label);
        // The console placed on another node of the site, lan-coredns on this
        // one: the front door defers, and a strict run of the play's DNS tasks
        // follows lan-coredns, so the run still ends with the question asked.
        fake_model(
            t.path(),
            r#"{"lan-coredns": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-y"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let cmds: Vec<&String> = ph.iter().map(|p| &p.cmd).collect();
        let door = ph
            .iter()
            .position(|p| p.label.starts_with("[front door]"))
            .unwrap_or_else(|| panic!("no front door: {cmds:#?}"));
        let dns = ph
            .iter()
            .position(|p| {
                p.n == 13
                    && p.cmd
                        .contains(" lan-coredns-deploy.yml -e target=zagros_b_hosts")
            })
            .unwrap_or_else(|| panic!("no lan-coredns: {cmds:#?}"));
        assert!(ph[door].cmd.ends_with(" lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -e lan_routes_check_console_dns=false -l node-x"), "{}", ph[door].cmd);
        assert!(door < dns, "{cmds:#?}");
        let check = &ph[dns + 1];
        assert!(
            check
                .label
                .starts_with("[site services] the identity console's name in the site's LAN DNS"),
            "{}",
            check.label
        );
        assert!(check.cmd.ends_with(" lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -e lan_routes_check_console_dns=true --tags console-dns -l node-x"), "{}", check.cmd);
        assert!(
            cmds.iter()
                .all(|c| !c.contains("id-admin-console-deploy.yml")),
            "no console here: {cmds:#?}"
        );
        // No lan-coredns in this run and no console's Traefik run: the door asks.
        fake_model(
            t.path(),
            r#"{"id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-y"]}, "goat-docs": {"present": false, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let cmds: Vec<&String> = ph.iter().map(|p| &p.cmd).collect();
        let door = ph
            .iter()
            .position(|p| p.label.starts_with("[front door]"))
            .unwrap_or_else(|| panic!("no front door: {cmds:#?}"));
        assert!(
            ph[door].cmd.ends_with(
                " lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -l node-x"
            ),
            "{}",
            ph[door].cmd
        );
        assert!(
            cmds.iter()
                .all(|c| !c.contains("lan_routes_check_console_dns")),
            "{cmds:#?}"
        );
    }
}
