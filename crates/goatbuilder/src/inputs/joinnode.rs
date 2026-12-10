//! Every value `goatbuilder join-node <env> --site <site> --node <node>
//! --class <class>` uses, with its source: the command line, the groups and
//! inventories derived from the site, class and transport, what the site's
//! core group_vars declare (each at its line), the project's SSH user and AWS
//! profile, the values the phases fix, and the variables the phases read from
//! their environment when they run (credentials among them, by their source
//! only).
//!
//! The values are the ones `joinnode::plan` derives, by the same rules; the
//! test runs every class and both transports and finds every value of every
//! command line here.

use std::path::Path;

use super::standup::fixed;
use super::{push, yaml_key_line, Input, Source};
use crate::joinnode::{self, Options};

/// Reads the operator's environment.
pub type Env<'a> = &'a dyn Fn(&str) -> Option<String>;

fn set(env: Env, name: &str) -> Option<String> {
    env(name).filter(|v| !v.is_empty())
}

/// The inputs of a join-node run.
pub fn inputs(repo: &Path, o: &Options, env: Env) -> Vec<Input> {
    let mut v: Vec<Input> = Vec::new();
    let site = o.site;
    let site_us = site.replace('-', "_");
    let upper = site_us.to_uppercase();
    let r = repo.display().to_string();
    let site_rule = |what: &str| Source::derived(format!("the site '{site}'"), what.to_string());

    // The command line.
    v.push(Input::new(
        "environment",
        o.env,
        Source::arg("<environment>"),
    ));
    v.push(Input::new("site", site, Source::arg("--site")));
    v.push(Input::new("node", o.node, Source::arg("--node")));
    v.push(Input::new("class", o.class, Source::arg("--class")));
    v.push(Input::new(
        "via",
        o.via,
        Source::arg("--via (default mesh)"),
    ));
    v.push(Input::new(
        "repo",
        r.clone(),
        Source::arg("-C, else the current directory"),
    ));
    let usb = o.via == "usb";
    let phone = joinnode::on_phone(o.class);
    match o.address {
        Some(a) => v.push(Input::new("address", a, Source::arg("--address"))),
        // A node reached over USB has no LAN address, and the run takes none.
        None if usb => {}
        None => v.push(Input::unset(
            "address",
            "pass --address <the node's LAN address> (phase 1 says how to find it)",
        )),
    }
    // Where a `--via usb` run keeps the SSH configuration and the inventory
    // line it writes for the node, and the phone scripts' own base name.
    if usb || phone {
        let base = joinnode::usb_base(repo, site, o.node);
        let from = || "usb_base (above)".to_string();
        v.push(Input::new(
            "usb_base",
            base.clone(),
            Source::derived(
                "the project's state directory (deploy.state_dir, else ~/.goat/state)",
                "join-node-<site>-<node>-usb: what phone-node-ssh.sh writes for the node is named from it",
            ),
        ));
        v.push(Input::new(
            "usb_ssh_config",
            format!("{base}.ssh"),
            Source::derived(from(), "<usb_base>.ssh, the SSH configuration that reaches the node over the Android debug bridge"),
        ));
        v.push(Input::new(
            "inventory usb",
            format!("{base}.ini"),
            Source::derived(from(), "<usb_base>.ini, the node's inventory line for the phases before it has a mesh address"),
        ));
    }
    let pass_var = match o.pass_var {
        Some(p) => {
            v.push(Input::new("pass_var", p, Source::arg("--pass-var")));
            p.to_string()
        }
        None => {
            let p = format!("{upper}_NODE_PASS");
            // A phone node's phase 2 reads no password.
            if !phone {
                v.push(Input::new(
                    "pass_var",
                    p.clone(),
                    site_rule(
                        "<SITE>_NODE_PASS, the variable phase 2 reads the node's password from",
                    ),
                ));
            }
            p
        }
    };

    // The groups and inventories.
    let site_group = format!("{site_us}_hosts");
    let targets = crate::targets::load(repo).ok();
    let target = targets.as_ref().and_then(|t| t.get(o.class));
    let group = target.map(|t| t.group(site)).unwrap_or_default();
    v.push(Input::new(
        "site_group",
        site_group.clone(),
        site_rule("<site, - as _>_hosts, the group that carries the site's facts"),
    ));
    v.push(Input::new(
        "group",
        group.clone(),
        Source::derived(
            format!("the site '{site}' and the class '{}'", o.class),
            "<site>_hosts for core and phone, else <site>_<class>_hosts",
        ),
    ));
    for i in joinnode::inventories_of(o.via)
        .split_whitespace()
        .filter(|w| *w != "-i")
    {
        v.push(Input::new(
            format!("inventory {i}"),
            i,
            Source::derived(
                format!("--via {}", o.via),
                "the base inventory and exactly one transport override",
            ),
        ));
    }
    if let Some((t, template)) = target.and_then(|t| Some((t, t.inventory.as_deref()?))) {
        v.push(Input::new(
            "rescue_group",
            group.clone(),
            site_rule(
                &t.group_template()
                    .replace("{site_us}", "<site>")
                    .replace("{site}", "<site>"),
            ),
        ));
        v.push(Input::new(
            "rescue_inventory",
            t.inventory(site).unwrap_or_default(),
            site_rule(
                &template
                    .replace("{site_us}", "<site, - as _>")
                    .replace("{site}", "<site>"),
            ),
        ));
    }

    // The account the node is reached as, and the AWS profile: the node's own
    // ansible_user when the checkout declares one, else the project's SSH user.
    let project_user = crate::settings::ssh_user(repo);
    let login = target
        .and_then(|t| crate::joinnode::node_login(repo, t, site, o.node))
        .or_else(|| project_user.clone());
    match login {
        Some(u) => {
            // settings::ssh_user's order: deploy.ssh_user when it names a user,
            // else lite.ssh_user.
            let node_declared = target.and_then(|t| crate::joinnode::node_declared_login(repo, t, site, o.node)).is_some();
            let src = if node_declared {
                Source::derived(format!("{}'s ansible_user", o.node), "host_vars, its inventory line, its group_vars, then [<group>:vars], before deploy.ssh_user")
            } else {
                super::setting_line(repo, &["deploy", "ssh_user"])
                    .or_else(|| super::setting_line(repo, &["lite", "ssh_user"]))
                    .unwrap_or_else(|| Source::derived("settings::ssh_user", "the project's SSH user"))
            };
            v.push(Input::new("ssh_user", u.clone(), src));
            if usb {
                v.push(Input::new(
                    "ssh_target",
                    format!("{u}@{}", o.node),
                    Source::derived(
                        "ssh_user and node (above)",
                        "<ssh_user>@<node>, through usb_ssh_config",
                    ),
                ));
            } else if let Some(a) = o.address {
                v.push(Input::new(
                    "ssh_target",
                    format!("{u}@{a}"),
                    Source::derived("ssh_user and address (above)", "<ssh_user>@<address>"),
                ));
            }
        }
        None => v.push(Input::unset(
            "ssh_user",
            "set the node's ansible_user in the inventory, or deploy.ssh_user in ops/goatbuilder/goatbuilder.yaml",
        )),
    }
    let aws_src = super::aws_profile_source(repo, env);
    v.push(Input::new(
        "aws_profile",
        crate::settings::aws_profile(repo),
        aws_src,
    ));
    v.push(Input::new("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES", Source::default("set on every play, so Ansible's forked workers run on macOS; it changes nothing elsewhere")));

    // What the site's core group_vars declare.
    let gv_rel = format!("ops/ansible/group_vars/{site_group}/vars.yml");
    let gv_path = repo.join(&gv_rel);
    let text = std::fs::read_to_string(&gv_path).unwrap_or_default();
    let at = |key: &str| Source::file(gv_rel.clone(), yaml_key_line(&text, key), key);
    let doc: serde_yaml::Value = serde_yaml::from_str(&text).unwrap_or(serde_yaml::Value::Null);
    let plain = |key: &str| -> Option<String> {
        match doc.get(key)? {
            serde_yaml::Value::String(s) => Some(s.clone()),
            serde_yaml::Value::Bool(b) => Some(b.to_string()),
            serde_yaml::Value::Number(n) => Some(n.to_string()),
            _ => None,
        }
    };
    let joiner = plain("goatnet_founder").as_deref() == Some("false");
    if joiner {
        v.push(Input::new(
            "goatnet_founder",
            "false",
            at("goatnet_founder"),
        ));
    }
    let founder = plain("join_founder_site").unwrap_or_default();
    if !founder.is_empty() {
        let f = founder.as_str();
        v.push(Input::new("join_founder_site", f, at("join_founder_site")));
        let from = || "join_founder_site (above)".to_string();
        v.push(Input::new(
            "founder_group",
            format!("{}_hosts", f.replace('-', "_")),
            Source::derived(from(), "<founder, - as _>_hosts"),
        ));
        v.push(Input::new(
            "founder_relay_inventory",
            format!("inventory/hosts-{f}.ini"),
            Source::derived(from(), "inventory/hosts-<founder>.ini"),
        ));
        v.push(Input::new(
            "founder_relay_alias_inventory",
            format!("inventory/{f}-goat-relay-alias.ini"),
            Source::derived(from(), "inventory/<founder>-goat-relay-alias.ini"),
        ));
        v.push(Input::new(
            "founder_rathole_play",
            crate::standup::site_play(repo, f, "rathole-client.yml"),
            Source::derived(
                from(),
                "<founder>-rathole-client.yml when it keeps one, else site-rathole-client.yml",
            ),
        ));
    }
    // Phase 13's certificate steps for a joiner's core node.
    if joiner && (o.class == "core" || phone) {
        if let Ok(l) = joinnode::leaves(repo, site) {
            v.push(Input::new(
                "leaf_src_dir",
                l.out_dir,
                Source::derived(
                    format!("ops/enrollment/manifests/{site}-certs.yaml"),
                    "its out_dir, else <state dir>/<site>-leaves: where mint-site-certs.sh writes the site's leaves",
                ),
            ));
        }
    }
    // Phase 13's mesh DNS step for a joiner's core node (ADR 1235).
    if joiner && (o.class == "core" || phone) && !founder.is_empty() {
        if let Ok(m) = joinnode::mesh_dns_values(repo, &gv_path, site, &founder) {
            let zone_rule = || {
                Source::derived(
                format!("site_dns_zone {} (this site's, else the founder's)", m.zone),
                "the ops/dns/<dir>/mesh-hosts whose records carry the zone, as generate-mesh-hosts.py finds it",
            )
            };
            v.push(Input::new(
                "mesh_dns_zone_dir_name",
                m.dir.clone(),
                zone_rule(),
            ));
            v.push(Input::new(
                "mesh_coredns_smoke_test_name",
                m.first_name.clone(),
                zone_rule(),
            ));
            v.push(Input::new(
                "netbird_nameserver_group_name",
                m.group_name.clone(),
                site_rule("<site>-mesh-dns, the site's own nameserver group (ADR 1235)"),
            ));
            v.push(Input::new("netbird_api", m.api.clone(), Source::derived("public_mgmt_fqdn of the founder, else its site_dns_zone, in the founder's own group_vars", "https://<that name>/api, the founder's management: the one writer")));
            v.push(Input::new("mesh_dns_api_token_var", m.token.clone(), Source::derived("join_founder_site (above)", "<FOUNDER, - as _, upper>_NB_API_TOKEN, resolved through with-secrets in phase 13")));
            v.push(Input::new(
                "mesh_dns_peer_replica_group",
                m.peer_group.clone(),
                Source::derived(
                    "join_founder_site (above)",
                    "<founder, - as _>_hosts: its first host is the second replica",
                ),
            ));
        }
    }
    // Phase 13's agent-only SPIRE step, for a type that names it (ADR 1164).
    let names_agent = crate::targets::load(repo)
        .ok()
        .and_then(|t| {
            t.get(o.class).map(|t| {
                t.phases
                    .iter()
                    .any(|e| e.builtin.as_deref() == Some("site-spire-agent"))
            })
        })
        .unwrap_or(false);
    if names_agent {
        let site_group = format!("{}_hosts", site.replace('-', "_"));
        if let Ok(a) = joinnode::spire_agent_values(
            repo,
            site,
            &site_group,
            &founder,
            o.node,
            "a network-jump machine",
        ) {
            v.push(Input::new(
                "spire_agent_ca_holder",
                a.server.clone(),
                Source::derived(
                    format!("inventory/mgmt-hosts.ini [{site_group}]"),
                    "its one router_role A host, else its one host: the site's SPIRE server",
                ),
            ));
            v.push(Input::new("spire_agent_server_port", a.port.to_string(), Source::derived(format!("spire_server_host_port where Ansible reads it for the server (host_vars, inventory line, group_vars/{site_group}, all), else the spire role's default"), "the host port the site's SPIRE server publishes its attestation port on")));
            v.push(Input::new(
                "spire_agent_server_address",
                format!(
                    "{{{{ hostvars[\"{}\"].spire_server_bind_address }}}}",
                    a.server
                ),
                Source::derived(
                    "spire_agent_ca_holder (above)",
                    "the server's own spire_server_bind_address, which Ansible resolves for it",
                ),
            ));
            v.push(Input::new("spire_mesh_rule_api", format!("https://{}", a.api), Source::derived("public_mgmt_fqdn of the founder, else its site_dns_zone, in the founder's own group_vars", "https://<that name>, the founder's management, whose live NetBird policy the gate reads, verified against the founder's root (--ca-site)")));
            v.push(Input::new("spire_mesh_rule_token_var", a.token, Source::derived("join_founder_site, else this site", "<FOUNDER, - as _, upper>_NB_API_TOKEN, resolved through with-secrets in phase 13")));
            v.push(Input::new("spire_mesh_addresses_inventory", "inventory/mgmt-hosts-mesh.ini", Source::default("where phase 12 records each machine's mesh address; the gate reads every network-jump machine of the site and the server from it, whatever the run's transport")));
            v.push(Input::new("spire_agent_site_id", a.site_id.clone(), Source::derived(format!("site_id in group_vars/{site_group}, else the site"), "the site the CA holder's own site_id must be (an extra var that sets no host's site_id)")));
        }
    }
    if plain("intra_site_pair").as_deref() == Some("true") {
        v.push(Input::new("intra_site_pair", "true", at("intra_site_pair")));
    }
    match plain("site_enrollment_dns") {
        Some(d) => {
            v.push(Input::new(
                "site_enrollment_dns",
                d.clone(),
                at("site_enrollment_dns"),
            ));
            v.push(Input::new(
                "NETBIRD_MANAGEMENT_URL",
                format!("https://{d}"),
                Source::derived(
                    "site_enrollment_dns (above)",
                    "https://<site_enrollment_dns>",
                ),
            ));
        }
        None => v.push(Input::unset(
            "site_enrollment_dns",
            format!("declare site_enrollment_dns in {gv_rel}"),
        )),
    }
    v.push(Input::new(
        "mesh_ips_out",
        format!(
            "{}/join-node-{site}-{}-mesh-ips.json",
            crate::settings::state_dir_abs(repo),
            o.node
        ),
        Source::derived(
            "the project's state directory (deploy.state_dir, else ~/.goat/state)",
            "join-node-<site>-<node>-mesh-ips.json: phase 10 writes the node's mesh address there, and standup-mesh-record.py reads it",
        ),
    ));
    v.push(Input::new(
        "seed_play",
        crate::standup::site_play(repo, site, "seed-from-peer.yml"),
        site_rule("<site>-seed-from-peer.yml when it keeps one, else site-seed-from-peer.yml"),
    ));
    v.push(Input::new(
        "acceptance_values",
        format!("{r}/ops/validation/values-{site}.yaml"),
        site_rule("ops/validation/values-<site>.yaml, written by generate-values.py"),
    ));
    for i in fixed(site) {
        push(&mut v, i);
    }
    push(&mut v, Input::new("tags hub-directives", "hub-directives", Source::default("join-node phase 13 installs the hub-directive applier at the founder, site-bootstrap's play tagged hub-directives (ADR 1311)".to_string())));
    // Phase 13's seed check at a joiner (GB-367): once before Spock is wired,
    // once after.
    for (value, why) in [
        ("before", "phase 13 compares the joiner's seed tables with the founder's before pass 3 wires Spock"),
        ("after", "phase 13 compares them again once the subscriptions from the founder have caught up"),
    ] {
        push(&mut v, Input::new(format!("seed_check_phase {value}"), value, Source::default(why.to_string())));
    }
    // Phase 3's clock budget (join-node-clock-check.py reads it).
    let budget = "JOIN_NODE_CLOCK_BUDGET_MS";
    v.push(match set(env, budget) {
        Some(b) => Input::new(budget, b, Source::env(budget)),
        None => Input::new(budget, "250", Source::default(format!("phase 3's clock offset budget in ms, half the router's 500 ms limit; export {budget} (1 to 500) to change it"))),
    });

    // What the phases read from their environment.
    // A phone node's phase 2 prepares the VM over the Android debug bridge;
    // it reads no first-login password.
    let mut reads: Vec<(String, bool, &str)> = vec![
        (
            pass_var.clone(),
            true,
            "phase 2 (seed-ssh-key.sh), unless key auth already works",
        ),
        (
            format!("{upper}_PG_PASS"),
            true,
            if joiner {
                "phase 13 (core); minted in phase 3 when missing (join-site-secrets.py)"
            } else {
                "phase 13 (core)"
            },
        ),
        (
            format!("{upper}_NB_ENCKEY"),
            true,
            if joiner {
                "phase 13 (core); taken from the founder's in phase 3 (join-site-secrets.py)"
            } else {
                "phase 13 (core)"
            },
        ),
        (
            format!("{upper}_BKP_KEY"),
            true,
            if joiner {
                "phase 13 (core); minted in phase 3 when missing (join-site-secrets.py)"
            } else {
                "phase 13 (core)"
            },
        ),
        (
            "OWNER_EMAIL".to_string(),
            false,
            "phase 13 (core): the bootstrap administrator's address",
        ),
    ];
    // A phone node converges as a core joiner, so it runs the same step.
    if joiner && (o.class == "core" || phone) && !founder.is_empty() {
        reads.push((
            format!("{}_NB_API_TOKEN", founder.replace('-', "_").to_uppercase()),
            true,
            "phase 13 (a joiner's core node): the founder's management API token, which registers the site's mesh DNS nameserver group",
        ));
        reads.push((
            format!("{upper}_SPIRE_DB_PASS"),
            true,
            "phase 13 (a joiner's core node): the site's own SPIRE datastore role (ADR 1164); minted in phase 3 when missing (join-site-secrets.py)",
        ));
    }
    let reads: Vec<(String, bool, &str)> = reads.into_iter().skip(usize::from(phone)).collect();
    // Asked for these names only: the probe's answer is kept in the run record.
    let store = crate::secrets::available(
        repo,
        &reads.iter().map(|(n, _, _)| n.clone()).collect::<Vec<_>>(),
    );
    let store_name = if store.is_empty() {
        String::new()
    } else {
        crate::secrets::store(repo)
    };
    for (name, secret, when) in reads {
        let from_store = store.contains(&name).then(|| {
            Source::derived(
                format!("the declared secrets store ({store_name})"),
                "read into the phase's environment",
            )
        });
        // The hint is read only for a value nothing supplies: it is shown
        // only then, and asking the posture for it starts a process.
        let now = set(env, &name);
        let hint = if now.is_some() || from_store.is_some() {
            String::new()
        } else if secret {
            crate::secrets::hint(repo, std::slice::from_ref(&name))
        } else {
            format!("export {name}")
        };
        v.push(Input::reads_env(
            name.clone(),
            secret,
            now,
            from_store,
            format!("read by {when}; {hint}"),
        ));
    }
    v
}

#[cfg(test)]
mod tests {
    use super::*;

    fn checkout(joiner: bool) -> crate::testdir::Held<std::path::PathBuf> {
        let root = crate::testdir::path("goatbuilder-inputs-join-");
        let gv = root.join("ops/ansible/group_vars/zagros_b_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        let mut vars =
            String::from("site_id: zagros-b\nsite_enrollment_dns: mesh.zagros.example.org\n");
        if joiner {
            // A joining site's key service is a standby it declares (GB-487).
            vars.push_str("goatnet_founder: false\njoin_founder_site: zagros-a\nsite_dns_zone: zagros.example.org\ngrant_keyd_standby: true\n");
        }
        std::fs::write(gv.join("vars.yml"), vars).unwrap();
        // The site's one host, and the LAN address its SPIRE server publishes
        // its attestation port on, for a network-jump machine (GB-490).
        std::fs::write(
            gv.join("spire.yml"),
            "spire_server_bind_address: 192.0.2.20\n",
        )
        .unwrap();
        // The founder names its management, whose API that machine's SPIRE
        // gate (GB-491) and a joiner's mesh DNS step (GB-497) read.
        for founder in ["zagros_hosts", "zagros_a_hosts", "zagros_b_hosts"] {
            let f = root.join("ops/ansible/group_vars").join(founder);
            std::fs::create_dir_all(&f).unwrap();
            std::fs::write(
                f.join("mgmt.yml"),
                "public_mgmt_fqdn: netbird.zagros.example.org\n",
            )
            .unwrap();
        }
        std::fs::create_dir_all(root.join("ops/ansible/inventory")).unwrap();
        std::fs::write(
            root.join("ops/ansible/inventory/mgmt-hosts.ini"),
            "[zagros_b_hosts]\nmgmt-zagros-b-01\n",
        )
        .unwrap();
        // The site's leaf-cert manifest, which a joiner's certificate steps read.
        std::fs::create_dir_all(root.join("ops/enrollment/manifests")).unwrap();
        std::fs::write(root.join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n").unwrap();
        // The goatnet's mesh zone, which a joiner's core node serves.
        std::fs::create_dir_all(root.join("ops/dns/zagros-a")).unwrap();
        std::fs::write(
            root.join("ops/dns/zagros-a/mesh-hosts"),
            "100.127.0.1 isitup.zagros-a.zagros.example.org\n",
        )
        .unwrap();
        std::fs::create_dir_all(root.join("ops/goatbuilder")).unwrap();
        std::fs::write(
            root.join("ops/goatbuilder/goatbuilder.yaml"),
            "schema: goatbuilder/v1\ndeploy:\n  ssh_user: operator\n",
        )
        .unwrap();
        // The obs plays the obs class needs in the tree.
        std::fs::write(root.join("ops/ansible/utility-host-bootstrap.yml"), "[]\n").unwrap();
        root
    }

    /// The SSH user is sourced to the line that gives it: an empty
    /// `deploy.ssh_user` gives nothing, so `lite.ssh_user`'s line is named.
    #[test]
    fn the_ssh_user_names_the_line_that_gives_it() {
        let d = tempfile::tempdir().unwrap();
        let cfg = d.path().join("ops/goatbuilder/goatbuilder.yaml");
        std::fs::create_dir_all(cfg.parent().unwrap()).unwrap();
        let none = |_: &str| None;
        let o = Options {
            ack: "",
            env: "zagros",
            site: "zagros-b",
            node: "mgmt-zagros-b-02",
            class: "mesh",
            address: None,
            pass_var: None,
            via: "mesh",
            from: 1,
            to: 15,
            parallel: false,
            graph: crate::standup::GraphView::Main,
            dry_run: true,
            bundle: None,
        };
        let src = |text: &str| {
            std::fs::write(&cfg, text).unwrap();
            inputs(d.path(), &o, &none)
                .into_iter()
                .find(|i| i.name == "ssh_user")
                .map(|i| (i.value().map(String::from), i.source))
                .unwrap()
        };
        let y = "ops/goatbuilder/goatbuilder.yaml";
        assert_eq!(
            src("schema: goatbuilder/v1\ndeploy:\n  ssh_user: \"\"\nlite:\n  ssh_user: op\n"),
            (Some("op".into()), Source::file(y, Some(5), "lite.ssh_user"))
        );
        assert_eq!(
            src("schema: goatbuilder/v1\ndeploy:\n  ssh_user: ops\nlite:\n  ssh_user: op\n"),
            (
                Some("ops".into()),
                Source::file(y, Some(3), "deploy.ssh_user")
            )
        );
        assert_eq!(
            src("schema: goatbuilder/v1\nlite:\n  ssh_user: op\n"),
            (Some("op".into()), Source::file(y, Some(3), "lite.ssh_user"))
        );
    }

    /// Check (b), for join-node, on the library: for every class, founder and
    /// joiner, mesh and door, every value of every command line has an entry in
    /// `inputs` with a source.
    #[test]
    fn every_value_in_a_join_node_command_has_a_sourced_input() {
        let env = |_: &str| None;
        for joiner in [false, true] {
            let repo = checkout(joiner);
            for class in crate::targets::load(&repo).unwrap().names() {
                for via in joinnode::VIAS {
                    let o = Options {
                        ack: "",
                        env: "zagros",
                        site: "zagros-b",
                        node: "mgmt-zagros-b-02",
                        class,
                        address: Some("192.0.2.30"),
                        pass_var: None,
                        via,
                        from: 1,
                        to: 15,
                        parallel: false,
                        graph: crate::standup::GraphView::Main,
                        dry_run: true,
                        bundle: None,
                    };
                    let inputs = inputs(&repo, &o, &env);
                    let mut missing = Vec::new();
                    for c in joinnode::plan_commands(&repo, &o).unwrap() {
                        for (from_env, val) in super::super::command_values(
                            &c,
                            &["--obs", "--peer", "--values", "--pass-var"],
                        ) {
                            let ok = inputs.iter().any(|i| {
                                i.sourced()
                                    && if from_env {
                                        i.name == val
                                    } else {
                                        i.value() == Some(val.as_str())
                                    }
                            });
                            if !ok {
                                missing.push(val);
                            }
                        }
                    }
                    missing.sort();
                    missing.dedup();
                    assert!(missing.is_empty(), "joiner={joiner} class={class} via={via}: values with no sourced input: {missing:?}");
                }
            }
        }
    }

    #[test]
    fn join_node_values_name_their_line_and_hold_no_credential() {
        let repo = checkout(true);
        let env = |k: &str| (k == "ZAGROS_B_NODE_PASS").then(|| "hunter2".to_string());
        let o = Options {
            ack: "",
            env: "zagros",
            site: "zagros-b",
            node: "mgmt-zagros-b-02",
            class: "core",
            address: Some("192.0.2.30"),
            pass_var: None,
            via: "mesh",
            from: 1,
            to: 15,
            parallel: false,
            graph: crate::standup::GraphView::Main,
            dry_run: true,
            bundle: None,
        };
        let inputs = inputs(&repo, &o, &env);
        let render = |n: &str| {
            inputs
                .iter()
                .find(|i| i.name == n)
                .map(|i| i.source.render())
                .unwrap_or_else(|| panic!("{n}"))
        };
        assert_eq!(
            render("join_founder_site"),
            "ops/ansible/group_vars/zagros_b_hosts/vars.yml:4 join_founder_site"
        );
        assert_eq!(
            render("site_enrollment_dns"),
            "ops/ansible/group_vars/zagros_b_hosts/vars.yml:2 site_enrollment_dns"
        );
        assert_eq!(
            render("ssh_user"),
            "ops/goatbuilder/goatbuilder.yaml:3 deploy.ssh_user"
        );
        assert_eq!(super::super::dangling(&inputs), Vec::<String>::new());
        // A value derived from two inputs follows both, each indented under it.
        let line = |n: &str| inputs.iter().find(|i| i.name == n).unwrap().line();
        assert_eq!(
            super::super::why(&inputs, "operator@192.0.2.30"),
            [
                line("ssh_target"),
                format!("  {}", line("ssh_user")),
                format!("  {}", line("address")),
            ]
        );
        assert_eq!(render("node"), "argument --node");
        let pass = inputs
            .iter()
            .find(|i| i.name == "ZAGROS_B_NODE_PASS")
            .unwrap();
        assert!(pass.secret && pass.value().is_none());
        assert!(!serde_json::to_string(&inputs).unwrap().contains("hunter2"));
    }
}
