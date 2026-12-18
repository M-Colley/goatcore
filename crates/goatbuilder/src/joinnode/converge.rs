//! `Converge`: the steps that bring a joining site's services to their declared state.

use super::*;

/// What phase 13's built-in steps work with: the steps of a type file whose
/// logic is goatbuilder's own (targets::BUILTINS).
pub(super) struct Converge<'a> {
    pub(super) repo: &'a Path,
    pub(super) r: &'a str,
    pub(super) o: &'a Options<'a>,
    pub(super) gv: &'a Path,
    pub(super) site_group: &'a str,
    pub(super) group: &'a str,
    pub(super) upper: &'a str,
    pub(super) founder_site: &'a str,
    pub(super) founder_group: &'a str,
    pub(super) pre: &'a str,
    pub(super) inv: &'a str,
}

/// The label of a LAN site's front door step.
const FRONT_DOOR_LAN: &str = "[front door] the site's LAN TLS routes (lan-traefik-routes.yml, the internal-CA mgmt-identity leaf), limited to the node: a LAN site (no dashboard_cert_delivery_mode: acme) whose signal federation is declared off";

/// The label of the strict DNS step a deferred front door adds after lan-coredns.
const CONSOLE_DNS_AFTER_LAN_DNS: &str = "[site services] the identity console's name in the site's LAN DNS (lan-traefik-routes.yml --tags console-dns), limited to the node, now that lan-coredns is deployed: the front door left the question to this step";

/// GB-641 at a LAN joiner: the front door runs lan-traefik-routes.yml before
/// the site services deploy lan-coredns, so the play's question to the site's
/// LAN DNS for the identity console's name would meet nothing listening. No
/// run ends without the question asked strictly once:
///
/// - this run deploys lan-coredns after the front door: the front door leaves
///   the question (`-e lan_routes_check_console_dns=false`), and a strict run
///   asks it after lan-coredns. That is the console's own Traefik run where
///   this run plans one later; otherwise a step right after lan-coredns runs
///   the play's DNS tasks alone (`--tags console-dns`, with `true`). A core
///   node whose site places the console on another node gets that step.
/// - this run plans the console's own Traefik run after the front door and no
///   lan-coredns: the front door leaves the question to that run.
/// - otherwise the front door is the only run of the play, and it asks.
pub(super) fn defer_front_door_console_dns(ev: &mut Vec<Phase>, node: &str) {
    let Some(door) = ev
        .iter()
        .position(|p| p.n == 13 && p.label == FRONT_DOOR_LAN)
    else {
        return;
    };
    let tail = format!(" -l {node}");
    let Some(head) = ev[door].cmd.strip_suffix(&tail).map(str::to_string) else {
        return;
    };
    let strict = |p: &Phase| {
        p.n == 13
            && p.cmd.contains(" lan-traefik-routes.yml ")
            && p.cmd.contains(" -e lan_routes_check_console_dns=true ")
    };
    let lan_dns = ev[door..]
        .iter()
        .position(|p| {
            p.n == 13 && p.cmd.contains(" lan-coredns-deploy.yml ") && p.cmd.ends_with(&tail)
        })
        .map(|i| door + i);
    let by = match lan_dns {
        Some(at) => {
            if !ev[at..].iter().any(strict) {
                ev.insert(
                    at + 1,
                    p13(
                        "A",
                        CONSOLE_DNS_AFTER_LAN_DNS,
                        format!(
                            "{head} -e lan_routes_check_console_dns=true --tags console-dns{tail}"
                        ),
                    ),
                );
            }
            "a strict run of the play's DNS tasks after lan-coredns is deployed, later in this run"
        }
        None if ev[door..].iter().any(strict) => "the console's own Traefik run, later in this run",
        None => return,
    };
    let d = &mut ev[door];
    d.cmd = format!("{head} -e lan_routes_check_console_dns=false{tail}");
    d.label = format!(
        "{FRONT_DOOR_LAN}; the identity console's name is asked of the site's LAN DNS by {by}"
    );
}

/// One of phase 13's steps.
pub(super) fn p13(kind: &'static str, label: &str, cmd: String) -> Phase {
    Phase {
        n: 13,
        kind,
        label: label.to_string(),
        cmd,
        writes: Vec::new(),
    }
}

impl Converge<'_> {
    /// The steps a type file names `name`, in their order.
    pub(super) fn builtin(&self, name: &str, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            gv,
            site_group,
            founder_site,
            founder_group,
            upper,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        match name {
            "seed-and-replicate" => self.seed_and_replicate(ev)?,
            "signal-federation" => {
                signal_federation(ev, repo, gv, site, founder_site, pre, inv);
            }
            "site-leaves" => self.site_leaves(ev)?,
            // The site's key service in standby, when its pinned image knows it.
            "key-service" => key_service(ev, repo, site, site_group, node, pre, inv)?,
            // The site's own SPIRE server and agent (ADR 1164).
            "site-spire" => {
                site_spire(
                    ev,
                    repo,
                    site,
                    site_group,
                    founder_site,
                    founder_group,
                    node,
                    upper,
                    pre,
                    inv,
                )?;
                site_spire_federation(
                    ev,
                    repo,
                    site,
                    site_group,
                    founder_site,
                    founder_group,
                    node,
                    pre,
                    inv,
                )?;
            }
            // A network-jump machine's agent-only SPIRE node (ADR 1164).
            "site-spire-agent" => site_spire_agent(self, ev)?,
            "front-door" => self.front_door(ev),
            "health-publishers" => self.health_publishers(ev)?,
            // The site's own mesh DNS replica (ADR 1235).
            "mesh-dns" => mesh_dns(self, ev)?,
            // A single-host site's observability stack (gate row I3).
            "single-host-obs" => single_host_obs(self, ev)?,
            // A joining site's read-only NetBird dashboard (gate rows I3, I1).
            "read-only-dashboard" => read_only_dashboard(self, ev)?,
            "founder-bootstrap" => self.founder_bootstrap(ev),
            // A joining site's second core, its streaming standby (GBI-45).
            "joiner-standby" => self.joiner_standby(ev)?,
            // An obs node of a founder site runs the utility play, which is
            // not in a public clone: refused when the plan is made.
            "utility-play-present" => {
                if let Some(missing) = crate::standup::obs_play_missing(repo) {
                    return Err(goat_errors::coded("GB-248", missing).into());
                }
            }
            // The loader refuses a name that is not in targets::BUILTINS.
            other => {
                return Err(goat_errors::coded(
                    "GB-374",
                    format!("the built-in step '{other}' is not one join-node runs"),
                )
                .into())
            }
        }
        Ok(())
    }

    fn ev_secrets(&self) -> String {
        let upper = self.upper;
        format!("-e 'postgres_superuser_password={{{{ lookup(\"env\", \"{upper}_PG_PASS\") }}}}' -e 'netbird_encryption_key={{{{ lookup(\"env\", \"{upper}_NB_ENCKEY\") }}}}' -e 'pgbackrest_cipher_pass={{{{ lookup(\"env\", \"{upper}_BKP_KEY\") }}}}'")
    }

    /// A joiner's core node seeded from its founder and replicating both ways.
    fn seed_and_replicate(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            gv,
            group,
            upper,
            founder_site,
            founder_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let ev_secrets = self.ev_secrets();
        let intra_pair = gv_matches(gv, "intra_site_pair", "true");
        if founder_site.is_empty() {
            return Err(goat_errors::coded("GB-250", format!("group_vars/{group}/vars.yml declares goatnet_founder: false and no join_founder_site — a joiner must name the founder it seeds from")).into());
        }
        // site-seed-from-peer.yml is the generic play; a site that keeps its
        // own <site>-seed-from-peer.yml gets that one instead.
        let seed_play = crate::standup::site_play(repo, site, "seed-from-peer.yml");
        // A site's own copy of the seed play is checked against the generic
        // play it was derived from before phase 13 changes anything (GB-362).
        if let Some((label, cmd)) =
            crate::standup::site_play_gate(repo, r, site, "seed-from-peer.yml")
        {
            ev.push(p13("GATE", &label, cmd));
        }
        // The wiring below runs its Spock roles only where the host's own
        // variables declare replication (spock-mesh-wire.yml's `when:`), on the
        // node and on the founder alike; elsewhere it is a no-op that reports
        // done. A goatlite founder declares none (goatlite-growth.md section 5).
        // The management tables replicate only where spock_mesh_databases pulls
        // netbird_mgmt (ADR 1084 D1), and the seed and its checks compare exactly
        // those, so without it the sites drift. Both sides are asked before
        // anything changes (GB-417).
        ev.push(p13("GATE", &format!("[core, joiner] replication is declared on both sides: the node and {founder_group}'s A host each declare participates_in_spock, a topology, ory_spock_enabled and the netbird_mgmt replication set the seed compares (read-only; GB-417 names each missing value)"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-join-replication-declared.yml -e join_check_node={} -e join_check_site={site} -e join_check_founder_group={}", sh_word(node), sh_word(founder_group))));
        // site_id reaches the joiner's passes as a PLAY variable, never as
        // `-e site_id`: an extra var sets every host's site_id to this site,
        // and the Spock roles' inventory walk then finds no peer.
        self.require_bootstrap_env(ev);
        let bs = crate::standup::bootstrap_play(repo, site);
        let p1 = if intra_pair {
            format!("{ev_secrets} -e participates_in_spock=false")
        } else {
            format!(
                "{ev_secrets} -e participates_in_spock=false -e has_durable_independent_state=true"
            )
        };
        // Pass 1 runs site-bootstrap's `stack` plays only, as standup's
        // phase 5 does: the `after-ory` plays wait for the management
        // service, which waits for Hydra, which the next step deploys.
        // Pass 3 runs the after-ory plays once Ory is up: the stack plays
        // read nothing pass 3 changes, so running them again repeats pass 1.
        ev.push(p13("A", "[core, joiner] pass 1 — bootstrap without Spock, the stack plays only (AutoMigrate creates the schema once, on the empty DB; Postgres initialises with the founder's encoding; the after-ory plays wait for Ory, deployed next)", format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {bs} {p1} --skip-tags after-ory")));
        ev.push(p13("A", "[core, joiner] the service deploys the seed needs (kratos/hydra schemas): ory", format!("cd '{r}/ops/ansible' && {pre} {inv} ory-deploy.yml --limit {node} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{upper}_PG_PASS\") }}}}'")));
        ev.push(p13("A", &format!("[core, joiner] pass 2 — seed-from-peer: data-only copy from founder {founder_site} (fails loud if the account is populated)"), format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {seed_play} -e site_id={site}")));
        // Row 9: the seed carries the founder's data and the subscriptions
        // only later writes (synchronize_data false), so a founder write
        // between the two is never sent. Before Spock is wired, every seed
        // table must still equal the founder's (GB-367).
        ev.push(p13("GATE", "[core, joiner] the seed is still current: every seed table equals the founder's, before Spock is wired (row counts and checksums, read-only; GB-367 names each table that differs: re-seed)", format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} spock-seed-current-check.yml -e site_id={site} -e seed_check_phase=before")));
        // Ory (Phase 7D) subscribes each side only to a peer that already has
        // its ory_narrow node, and its history reconcile checks the reverse
        // subscription on the peer, so the three steps below are staged:
        // joiner node+repset, founder node+repset+subscription, joiner
        // subscription+reconcile (which copies history both ways).
        // A replicated admin stores' database is left out of this wiring: its
        // tables exist only once the admin surfaces are deployed, and the
        // schema floors refuse it before then. admin_surfaces seeds and wires it.
        let deferred = admin_database_replicated(gv);
        let (skip, skip_key, skip_note) = match &deferred {
            Some(db) => (
                format!(" -e '{{\"spock_mesh_skip_databases\":[\"{db}\"]}}'"),
                format!(",\"spock_mesh_skip_databases\":[\"{db}\"]"),
                format!(" ({db} left out: wired with the admin surfaces)"),
            ),
            None => (String::new(), String::new(), String::new()),
        };
        ev.push(p13("A", &format!("[core, joiner] pass 3 — bootstrap with Spock: netbird subscriptions on both sides, polled to replicating; Ory node + repset only{skip_note}"), format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {bs} {ev_secrets} -e ory_spock_wire_subscriptions=false{skip} --skip-tags stack")));
        ev.push(p13("A", &format!("[core, joiner] the founder-side mirror on {founder_group}, peer={site} only (the same change, not a follow-up): netbird + Ory node, repset, subscription{skip_note}"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false{skip_key}}}'", sh_word(founder_group))));
        // In island mode the joiner's wiring next checks the reverse
        // subscription on every peer its inter_site_spock_peers names, so each
        // peer besides the founder gets the same mirror first.
        for peer in crate::standup::spock_mirror_peers(gv, site, founder_site) {
            let pg = format!("{}_hosts", peer.replace('-', "_"));
            ev.push(p13("A", &format!("[core, joiner] the peer-side mirror on {pg}, peer={site} only (inter_site_spock_peers in group_vars/{group}/vars.yml names it): netbird + Ory node, repset, subscription{skip_note}"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false,\"spock_peer_owed_if_down\":true{skip_key}}}'", sh_word(&pg))));
        }
        // The founder carries out the hub's directives from here on: the hub
        // admits the next site (admit_site) and severs one (sever_site) through
        // the ledger the mirror just installed, and a site with no applier
        // never records either (ADR 1205, ADR 1311). Standup bootstraps the
        // founder before it declares replication, so its applier is installed
        // here; idempotent, and skipped where the founder declares no Spock or no hub.
        // The founder's name is a declared value: quoted, unlike the joiner's own.
        let fbs = {
            let own = format!("{founder_site}-bootstrap.yml");
            if repo.join("ops/ansible").join(&own).is_file() {
                sh_word(&own)
            } else {
                format!(
                    "site-bootstrap-for.yml -e {}",
                    sh_word(&format!("bootstrap_site={founder_site}"))
                )
            }
        };
        let token = self.require_founder_token(ev);
        ev.push(p13("A", &format!("[core, joiner] the hub-directive applier on {founder_group} (site-bootstrap, tag hub-directives): the founder applies the hub's admit_site and sever_site from now on"), format!("cd '{r}/ops/ansible' && {pre} {inv} {fbs}{token} --tags hub-directives")));
        ev.push(p13("A", &format!("[core, joiner] the joiner's Spock wiring again, now that the founder's half exists: Ory subscription + history reconcile{skip_note}"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {node}{skip}")));
        // And once the joiner's subscriptions from the founder have caught
        // up: a write made before they existed never arrives (GB-367).
        ev.push(p13("GATE", "[core, joiner] the seed reached the wire: once the subscriptions from the founder have caught up, every seed table equals the founder's (GB-367 names each table that differs)", format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} spock-seed-current-check.yml -e site_id={site} -e seed_check_phase=after")));
        // Drift-watch at every site this join wired, each reading itself and
        // every peer site its own group_vars wire (no peer override, unlike
        // the mirrors): the count of each site's goat_ceiling_refused that
        // SpockCeilingRefused alerts on (ADR 1205 D10).
        // A peer besides the founder that does not answer ends as owed, as its
        // mirror does (spock_peer_owed_if_down).
        let mut watched = vec![(founder_group.to_string(), "")];
        watched.extend(
            crate::standup::spock_mirror_peers(gv, site, founder_site)
                .iter()
                .map(|p| {
                    (
                        format!("{}_hosts", p.replace('-', "_")),
                        " -e spock_peer_owed_if_down=true",
                    )
                }),
        );
        watched.push((node.to_string(), ""));
        for (w, owed) in &watched {
            ev.push(p13("A", &format!("[core, joiner] drift-watch on {w}, reading its own site and every peer site it wires (spock-drift-watch.yml)"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-drift-watch.yml --limit {}{owed}", sh_word(w))));
        }
        Ok(())
    }

    /// The site's router and service leaves, minted and staged.
    fn site_leaves(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        // The site's router and service leaves (gate row I3), before the
        // router, whose play reads the router leaf.
        let l = leaves(repo, site)?;
        ev.push(p13("T", &format!("[certificates] mint the site's leaves from ops/enrollment/manifests/{site}-certs.yaml (idempotent: a leaf already minted is kept)"), format!("'{r}/ops/scripts/mint-site-certs.sh' {}", sh_word(site))));
        if !l.staged.is_empty() {
            let only = format!(
                "{{\"leaf_only\": [{}]}}",
                l.staged
                    .iter()
                    .map(|n| format!("\"{n}\""))
                    .collect::<Vec<_>>()
                    .join(", ")
            );
            ev.push(p13("A", &format!("[certificates] stage the service leaves the manifest carries onto the node ({})", l.staged.join(", ")), format!("cd '{r}/ops/ansible' && {pre} {inv} stage-service-leaves.yml -e target={site_group} -l {node} -e leaf_src_dir={} -e {}", sh_word(&l.out_dir), sh_quote(&only))));
        }
        Ok(())
    }

    /// The site's front door, when signal federation did not set it up.
    fn front_door(&self, ev: &mut Vec<Phase>) {
        let Converge {
            r,
            gv,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        // The site's front door (gate row I3). Signal federation sets it up
        // with the federation routers; a site that declares federation off
        // gets it here, for its profile: an internet site (ACME delivery,
        // as standup reads it) its public certificate and routes, a LAN
        // site its internal-CA routes, whose leaf is minted above.
        if !gv_first(gv, "signal_federation_absent_reason").is_empty() {
            if gv_matches(gv, "dashboard_cert_delivery_mode", "acme") {
                ev.push(p13("A", "[front door] the site's public certificate and routes (traefik-acme.yml, ACME DNS-01), limited to the node: an internet site (dashboard_cert_delivery_mode: acme) whose signal federation, which sets the door up otherwise, is declared off", format!("cd '{r}/ops/ansible' && {pre} {inv} traefik-acme.yml -e target={site_group} -l {node}")));
            } else {
                // Strict here; defer_front_door_console_dns hands the check to
                // the console's own Traefik run when this run plans one.
                ev.push(p13("A", FRONT_DOOR_LAN, format!("cd '{r}/ops/ansible' && {pre} {inv} lan-traefik-routes.yml -e target={site_group} -e site_id={site} -l {node}")));
            }
        }
    }

    /// The health publishers the site declares.
    fn health_publishers(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let l = leaves(repo, site)?;
        // The health publishers the site declares (gate row I3), on the
        // router, with the service leaves staged above.
        match declared_publishers(repo, site)? {
            Ok(pubs) if pubs.is_empty() => {
                let why = format!("[health publishers] none deployed: the end-state model marks no health publisher present at {site}");
                ev.push(p13(
                    "SKIP",
                    &why,
                    format!("echo {}", sh_quote(&format!(">> {why}"))),
                ));
            }
            Ok(pubs) => {
                // Every publisher reads the router's stack name (GB-361).
                let site_id = crate::federate::preflight::group_var(repo, site_group, "site_id")
                    .unwrap_or_else(|| site.to_string());
                let roles: Vec<&str> = pubs.iter().map(|(name, _)| *name).collect();
                crate::zenoh_stack::check(repo, site_group, &site_id, &roles)?;
                // Each publisher runs with its own leaf, minted from the
                // manifest and staged above: one the manifest does not
                // carry is refused now, not at staging or at deploy.
                let no_leaf: Vec<&str> = pubs
                    .iter()
                    .map(|(name, _)| *name)
                    .filter(|name| !l.staged.iter().any(|s| s == name))
                    .collect();
                if !no_leaf.is_empty() {
                    let (them, add) = if no_leaf.len() == 1 {
                        ("it", format!("a leaf named {}", no_leaf[0]))
                    } else {
                        ("them", "a leaf named for each of them".to_string())
                    };
                    return Err(goat_errors::coded("GB-364", format!("the end-state model marks {} present at {site}, and ops/enrollment/manifests/{site}-certs.yaml carries no leaf for {them}: join-node deploys each health publisher the site declares with the leaf it mints from that manifest. Add {add} to the manifest, as ops/enrollment/manifests/TEMPLATE-certs.yaml shows, or declare the publisher absent at {site} in ops/pins/fleet-pins.yaml with its reason", no_leaf.join(", "))).into());
                }
                for (name, play) in pubs {
                    ev.push(p13("A", &format!("[health publishers] {name} ({play}), limited to the node: the end-state model marks it present at {site}"), format!("cd '{r}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}")));
                }
            }
            Err(why) => {
                let label = format!("[health publishers] not deployed: the end-state model was not read ({why}), so which publishers {site} declares is not known; fix that and resume with --from 13");
                ev.push(p13(
                    "SKIP",
                    &label,
                    format!("echo {}", sh_quote(&format!(">> {label}"))),
                ));
            }
        }
        self.site_storage(ev, &l)?;
        self.site_services(ev)?;
        self.oidc_surfaces(ev)?;
        self.admin_surfaces(ev)
    }

    /// The site services a joining site declares that write no identity
    /// client (gate row I3): its LAN DNS, the docs surface and the log
    /// shipper (`SITE_SERVICES`), each
    /// only when the end-state model marks it present on this node, after the
    /// site's storage. Each credential their plays read is required in phase 3,
    /// before the node changes (GB-512). A model that was not read deploys
    /// none; the publishers' SKIP line already says why.
    fn site_services(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Ok(services) = model_services(repo, site) else {
            return Ok(());
        };
        let on = |s: &serde_json::Value| {
            s.get("hosts")
                .and_then(|h| h.as_array())
                .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(node)))
        };
        let placed = services.values().any(on);
        let here = |s: &serde_json::Value| {
            if placed {
                on(s)
            } else {
                s.get("class").and_then(|c| c.as_str()) == Some("mgmt")
            }
        };
        let present: Vec<(&str, &str)> = SITE_SERVICES
            .iter()
            .copied()
            .filter(|(name, _)| {
                services.get(*name).is_some_and(|s| {
                    s.get("present") == Some(&serde_json::Value::Bool(true))
                        && s.get("gap").is_none_or(serde_json::Value::is_null)
                        && here(s)
                })
            })
            .collect();
        if present.is_empty() {
            return Ok(());
        }
        let missing: Vec<String> = present
            .iter()
            .filter(|(_, play)| !repo.join("ops/ansible").join(play).is_file())
            .map(|(name, play)| format!("{name} (ops/ansible/{play})"))
            .collect();
        if !missing.is_empty() {
            return Err(goat_errors::coded("GB-463", format!("the end-state model marks {} present at {site}, and this checkout has no play for {}: join-node deploys each site service the site declares. Bring the play into the checkout, or declare the service absent at {site} in ops/pins/fleet-pins.yaml (or turn its switch off in group_vars/{site_group}/) with its reason", missing.join(", "), if missing.len() == 1 { "it" } else { "them" })).into());
        }
        // What the roles read only in one mode, by the site's declaration:
        // the release token only for a private release (goat-docs reads it
        // for nothing else), the log shipper's S3 ingest pair only when its
        // durable sink is s3 (the role reads them with a default, so the
        // scan of its words does not find them).
        let says = |key: &str| {
            crate::federate::preflight::group_var(repo, site_group, key)
                .or_else(|| crate::federate::preflight::group_var(repo, "all", key))
        };
        if present.iter().any(|(name, _)| *name == "lan-coredns") {
            lan_zone_file(repo, site, site_group, &says)?;
        }
        let private = says("goat_docs_release_private").is_some_and(|v| v == "true");
        let s3 = present.iter().any(|(name, _)| *name == "goat-logship")
            && says("logship_durable_sink_mode").is_some_and(|v| v == "s3");
        let adjust = |needed: &mut std::collections::BTreeSet<String>| {
            if !private {
                needed.retain(|env| !env.split('|').any(|a| a == "GOAT_CLI_RELEASE_TOKEN"));
            }
            if s3 {
                needed.extend([
                    "LOGSHIP_S3_ACCESS_KEY_ID".to_string(),
                    "LOGSHIP_S3_SECRET_ACCESS_KEY".to_string(),
                ]);
            }
        };
        self.require_credentials(
            ev,
            &present,
            &site_service_ledger,
            &adjust,
            ("GB-512", "the site's services", "[site services]"),
        )?;
        for (name, play) in present {
            ev.push(p13("A", &format!("[site services] {name} ({play}), limited to the node: the end-state model marks it present at {site}"), format!("cd '{r}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}")));
        }
        Ok(())
    }

    /// The site's OIDC-gated surfaces (gate row I3): isitup, the consistency
    /// console, relay-health and the compliance proxy (`OIDC_SURFACES`), each
    /// only when the end-state model marks it present on this node with no
    /// gap, after the site's services and before its admin surfaces. Each
    /// surface's OAuth2 client is a Hydra client, a write only the goatnet's
    /// hub makes (write inventory K15): it is
    /// written first at the hub's Hydra under `<surface>-<site_id>`
    /// (`site-oidc-client-at-hub.yml`, on the group whose Spock node name is
    /// `goatnet_hub_site`), then the surface's play runs on the node with its
    /// client at the hub and that id. The hub is [`goatnet_hub`]'s: every site
    /// group names the same hub, and join-node refuses an inventory that
    /// disagrees. The run is refused before any phase (GB-513) when no group
    /// names a hub, the inventory disagrees on it, or the checkout has no play
    /// for a surface.
    /// In phase 3, before the node changes, each credential the plays read is
    /// required by name (the compliance proxy's fixed names always), and the
    /// hub play's own checks run check only (GB-513). A model that was not
    /// read deploys none; the publishers' SKIP line already says why.
    fn oidc_surfaces(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Ok(services) = model_services(repo, site) else {
            return Ok(());
        };
        let on = |s: &serde_json::Value| {
            s.get("hosts")
                .and_then(|h| h.as_array())
                .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(node)))
        };
        let placed = services.values().any(on);
        let here = |s: &serde_json::Value| {
            if placed {
                on(s)
            } else {
                s.get("class").and_then(|c| c.as_str()) == Some("mgmt")
            }
        };
        let built = |s: &serde_json::Value| {
            s.get("present") == Some(&serde_json::Value::Bool(true))
                && s.get("gap").is_none_or(serde_json::Value::is_null)
                && here(s)
        };
        let surfaces: Vec<(&str, &str, &str, &str)> = OIDC_SURFACES
            .iter()
            .copied()
            .filter(|(name, ..)| services.get(*name).is_some_and(built))
            .collect();
        if surfaces.is_empty() {
            return Ok(());
        }
        let names = surfaces
            .iter()
            .map(|(name, ..)| *name)
            .collect::<Vec<_>>()
            .join(", ");
        let mut absent: Vec<String> = surfaces
            .iter()
            .filter(|(_, play, ..)| !repo.join("ops/ansible").join(play).is_file())
            .map(|(name, play, ..)| format!("{name} (ops/ansible/{play})"))
            .collect();
        if !repo.join("ops/ansible").join(OIDC_HUB_PLAY).is_file() {
            absent.push(format!(
                "the hub's client step (ops/ansible/{OIDC_HUB_PLAY})"
            ));
        }
        if !absent.is_empty() {
            return Err(goat_errors::coded("GB-513", format!("the end-state model marks {names} present at {site}, and this checkout has no play for {}: join-node deploys each OIDC-gated surface the site declares, its client written at the goatnet's hub. Bring the play into the checkout, or turn the surface's switch off in group_vars/{site_group}/ with its reason. Nothing on the node was changed", absent.join(", "))).into());
        }
        if targets::load(repo)?.get(self.o.class).is_none() {
            return Ok(());
        }
        let Some((hub, hub_at)) = goatnet_hub(self, &format!("the OAuth2 clients of {names}"))?
        else {
            return Err(goat_errors::coded("GB-513", format!("the end-state model marks {names} present at {site}, and each one's OAuth2 client is written at the goatnet's hub: {node} lacks the goatnet's hub (goatnet_hub_site, in group_vars/all or the founder's group). Declare it, or turn the surface's switch off in group_vars/{site_group}/ with its reason. Nothing on the node was changed")).into());
        };
        let present: Vec<(&str, &str)> = surfaces
            .iter()
            .map(|(name, play, ..)| (*name, *play))
            .collect();
        let compliance = present.iter().any(|(name, _)| *name == "compliance-proxy");
        let adjust = |needed: &mut std::collections::BTreeSet<String>| {
            // ansible-preflight.sh sets the deploy's source tree on every
            // play (the rollback ledger and isitup record it): not a credential.
            needed.retain(|env| env != "GOAT_DEPLOY_SOURCE_TREE");
            // compliance-proxy-deploy.yml reads these by fixed name in its
            // own vars, which the scan of the group_vars does not see.
            if compliance {
                needed.extend(COMPLIANCE_PROXY_ENV.iter().map(|e| e.to_string()));
            }
        };
        self.require_credentials(
            ev,
            &present,
            &oidc_ledger,
            &adjust,
            (
                "GB-513",
                "the site's OIDC-gated surfaces",
                "[OIDC surfaces]",
            ),
        )?;
        // The hub play's own checks, read-only, after the credential gates
        // and before the node changes: the surface, the redirect URI, the
        // secret, the hub and its one admin writer. The play ends before any
        // call to Hydra; only this invocation sets the switch true.
        let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
        for (i, (name, ..)) in surfaces.iter().enumerate() {
            ev.insert(
                at + i,
                self.oidc_hub_check(&hub, &hub_at, name, "[OIDC surfaces, hub checks]"),
            );
        }
        for (name, play, switch, id) in surfaces {
            ev.push(self.oidc_hub_write(&hub, &hub_at, name, "[OIDC surfaces]"));
            let switch = if switch.is_empty() {
                String::new()
            } else {
                format!(" -e {switch}=true")
            };
            ev.push(p13("A", &format!("[OIDC surfaces] {name} ({play}), limited to the node: the end-state model marks it present at {site}; it signs in with the client the hub holds, and the play writes none"), format!("cd '{r}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}{switch} -e '{id}={name}-{{{{ site_id }}}}'")));
        }
        Ok(())
    }

    /// The hub play's arguments for `surface`'s client of this site at the
    /// goatnet's hub (`hub`, the group `hub_at`), check only or the write.
    /// join-node passes the joining group's own `site_id` (the hub play
    /// refuses a host of the group that resolves another) and the hub it read.
    fn oidc_hub_args(&self, hub: &str, hub_at: &str, surface: &str, check_only: bool) -> String {
        let Converge {
            repo,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let site_id = crate::federate::preflight::group_var(repo, site_group, "site_id")
            .unwrap_or_else(|| self.o.site.to_string());
        format!(
            "{pre} {inv} {OIDC_HUB_PLAY} -e target={hub_at} -e joining_site_group={site_group} -e site_oidc_surface={surface} -e site_oidc_client_check_only={check_only} -e joining_site_id={} -e expected_goatnet_hub={}",
            sh_word(&site_id),
            sh_word(hub)
        )
    }

    /// Phase 3: the hub play's own checks for `surface`'s client, check only,
    /// before the node changes. A refusal stops the run (GB-513).
    fn oidc_hub_check(&self, hub: &str, hub_at: &str, surface: &str, tag: &str) -> Phase {
        let site = self.o.site;
        let refused = sh_quote(&format!("GB-513: the hub refused the checks for the {surface} client of {site} (above), or did not answer. Nothing on the node was changed"));
        Phase {
            n: 3,
            kind: "GATE",
            label: format!("{tag} {site}'s {surface} client, read-only, before the node changes ({OIDC_HUB_PLAY}, check only): the hub ({hub}, {hub_at}) answers and has one admin writer, the redirect URI is https on {site}'s own names, and the client secret is resolved. Nothing is written"),
            cmd: format!("cd '{}/ops/ansible' && {{ {} || {{ echo {refused}; exit 1; }}; }}", self.r, self.oidc_hub_args(hub, hub_at, surface, true)),
            writes: Vec::new(),
        }
    }

    /// Phase 13: `surface`'s client of this site, `<surface>-<site_id>`,
    /// written at the goatnet's hub.
    fn oidc_hub_write(&self, hub: &str, hub_at: &str, surface: &str, tag: &str) -> Phase {
        let site = self.o.site;
        p13("A", &format!("{tag} {site}'s {surface} OAuth2 client, {surface}-<site_id>, written at the goatnet's hub ({hub}, {hub_at}'s Hydra; {OIDC_HUB_PLAY})"), format!("cd '{}/ops/ansible' && {}", self.r, self.oidc_hub_args(hub, hub_at, surface, false)))
    }

    /// The site's own object store and audit writer (gate row I3, #725), after
    /// the health publishers: MinIO, then the audit subscriber, each only when
    /// the end-state model marks it present at the site. Each credential the
    /// two plays read is required in phase 3, before the node changes
    /// (GB-462). A model that was not read deploys neither; the publishers'
    /// SKIP line already says why.
    fn site_storage(&self, ev: &mut Vec<Phase>, l: &Leaves) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Ok(services) = model_services(repo, site) else {
            return Ok(());
        };
        // Present at the site, and placed on this node: the model's hosts name
        // it, or, when they name no node of this run, its class is the core
        // run's (as `unbuilt` reads a node the model does not place).
        let on = |s: &serde_json::Value| {
            s.get("hosts")
                .and_then(|h| h.as_array())
                .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(node)))
        };
        let placed = services.values().any(on);
        let here = |s: &serde_json::Value| {
            if placed {
                on(s)
            } else {
                s.get("class").and_then(|c| c.as_str()) == Some("mgmt")
            }
        };
        let present: Vec<(&str, &str)> = SITE_STORAGE
            .iter()
            .copied()
            .filter(|(name, _)| {
                services.get(*name).is_some_and(|s| {
                    s.get("present") == Some(&serde_json::Value::Bool(true)) && here(s)
                })
            })
            .collect();
        if present.is_empty() {
            return Ok(());
        }
        let missing: Vec<String> = present
            .iter()
            .filter(|(_, play)| !repo.join("ops/ansible").join(play).is_file())
            .map(|(name, play)| format!("{name} (ops/ansible/{play})"))
            .collect();
        if !missing.is_empty() {
            return Err(goat_errors::coded("GB-463", format!("the end-state model marks {} present at {site}, and this checkout has no play for {}: join-node deploys each site service the site declares. Bring the play into the checkout, or declare the service absent at {site} in ops/pins/fleet-pins.yaml (or turn its switch off in group_vars/{site_group}/) with its reason", missing.join(", "), if missing.len() == 1 { "it" } else { "them" })).into());
        }
        if present.iter().any(|(name, _)| *name == "audit-subscriber") {
            // The audit subscriber is a fabric client: it reads the router's
            // stack name (GB-361) and runs with its own leaf (GB-463 without one).
            let site_id = crate::federate::preflight::group_var(repo, site_group, "site_id")
                .unwrap_or_else(|| site.to_string());
            crate::zenoh_stack::check(repo, site_group, &site_id, &["audit-subscriber"])?;
            if !l.staged.iter().any(|s| s == "audit-subscriber") {
                return Err(goat_errors::coded("GB-463", format!("the end-state model marks audit-subscriber present at {site}, and ops/enrollment/manifests/{site}-certs.yaml carries no leaf for it: join-node deploys it with the leaf it mints from that manifest. Add a leaf named audit-subscriber to the manifest, as ops/enrollment/manifests/TEMPLATE-certs.yaml shows, or declare audit-subscriber absent at {site} in ops/pins/fleet-pins.yaml with its reason")).into());
            }
        }
        self.require_credentials(
            ev,
            &present,
            &|name| {
                if name == "minio" {
                    "minio"
                } else {
                    "audit-subscriber"
                }
            },
            &|_| {},
            ("GB-462", "the site's storage", "[site storage]"),
        )?;
        for (name, play) in present {
            ev.push(p13("A", &format!("[site storage] {name} ({play}), limited to the node: the end-state model marks it present at {site}"), format!("cd '{r}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}")));
        }
        Ok(())
    }

    /// The admin surfaces of a joining site (gate rows I3 and I4): the portal,
    /// the id console and the onboard-runner, each one
    /// the end-state model marks present at the site with no gap, which it
    /// does once the goatnet opens a write class (`island_write_classes`;
    /// design island-mode-multi-writer.md §9.2). Their plays' admin-write
    /// guard then installs them on a node that declares its site, and each
    /// surface away from the hub refuses every write whose class is not open.
    /// So the run refuses (GB-479) before any phase when the goatnet opens no
    /// class, the node declares no `goatnet_site` or the goatnet no
    /// `goatnet_hub_site`: the guard would skip or refuse the node, and the
    /// surface would not be built. Each credential their plays read is
    /// required in phase 3 (GB-480).
    ///
    /// The id console's OAuth2 client is a Hydra client, a write only the
    /// goatnet's hub makes (write inventory K15). As for the OIDC-gated
    /// surfaces, it is written first at the hub's Hydra under
    /// `id-console-<site_id>` (`site-oidc-client-at-hub.yml`), its checks run
    /// check only in phase 3, and the console's play then runs on the node
    /// with its client at the hub and that id (`ID_CONSOLE_AT_HUB`). The run
    /// is refused before any phase (GB-513) when the checkout has no hub play
    /// or the inventory disagrees on the hub.
    fn admin_surfaces(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            gv,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Ok(services) = model_services(repo, site) else {
            return Ok(());
        };
        let on = |s: &serde_json::Value| {
            s.get("hosts")
                .and_then(|h| h.as_array())
                .is_some_and(|h| h.iter().any(|n| n.as_str() == Some(node)))
        };
        let placed = services.values().any(on);
        let here = |s: &serde_json::Value| {
            if placed {
                on(s)
            } else {
                s.get("class").and_then(|c| c.as_str()) == Some("mgmt")
            }
        };
        let built = |s: &serde_json::Value| {
            s.get("present") == Some(&serde_json::Value::Bool(true))
                && s.get("gap").is_none_or(serde_json::Value::is_null)
                && here(s)
        };
        let present: Vec<(&str, &str)> = ADMIN_SURFACES
            .iter()
            .copied()
            .filter(|(name, _)| services.get(*name).is_some_and(built))
            .collect();
        if present.is_empty() {
            return Ok(());
        }
        let names = present
            .iter()
            .map(|(name, _)| *name)
            .collect::<Vec<_>>()
            .join(", ");
        let targets = targets::load(repo)?;
        let Some(t) = targets.get(self.o.class) else {
            return Ok(());
        };
        let listed = targets::list_entries(repo, t, site, node, "island_write_classes")?
            .filter(|(n, _)| *n > 0);
        let open = listed.is_some();
        let mut missing = Vec::new();
        if !open {
            missing.push("a write class open at every site (island_write_classes, in the goatnet's group_vars)".to_string());
        }
        if !targets::resolves(repo, t, site, node, "goatnet_site")? {
            missing.push(format!("the node's site name (goatnet_site, in host_vars/{node}: the Spock node name of {site})"));
        }
        if !targets::resolves(repo, t, site, node, "goatnet_hub_site")? {
            missing.push(
                "the goatnet's hub (goatnet_hub_site, in the goatnet's group_vars)".to_string(),
            );
        }
        if !missing.is_empty() {
            return Err(goat_errors::coded("GB-479", format!("the end-state model marks {names} present at {site}, and an admin surface is built at a joining site only where the admin-write guard installs it: {node} lacks {}. Declare {}, or declare the surface absent at {site} (its switch false in group_vars/{site_group}/, or a deviation in ops/pins/fleet-pins.yaml) with its reason. Nothing on the node was changed", missing.join("; "), if missing.len() == 1 { "it" } else { "them" })).into());
        }
        if let Some((_, at)) = &listed {
            g3_passed(repo, at)?;
        }
        // A replicated admin stores' database (seed-and-replicate left it out)
        // is seeded from the founder by its own play before it is wired.
        let deferred = admin_database_replicated(gv);
        let mut absent: Vec<String> = present
            .iter()
            .filter(|(_, play)| !repo.join("ops/ansible").join(play).is_file())
            .map(|(name, play)| format!("{name} (ops/ansible/{play})"))
            .collect();
        if let Some(db) = &deferred {
            if !repo.join("ops/ansible").join(ADMIN_DB_SEED_PLAY).is_file() {
                absent.push(format!(
                    "the seed of {db} from the founder (ops/ansible/{ADMIN_DB_SEED_PLAY})"
                ));
            }
        }
        if !absent.is_empty() {
            return Err(goat_errors::coded("GB-463", format!("the end-state model marks {} present at {site}, and this checkout has no play for {}: join-node deploys each site service the site declares. Bring the play into the checkout, or declare the service absent at {site} in ops/pins/fleet-pins.yaml (or turn its switch off in group_vars/{site_group}/) with its reason", absent.join(", "), if absent.len() == 1 { "it" } else { "them" })).into());
        }
        let (console_surface, console_switch, console_id) = ID_CONSOLE_AT_HUB;
        let console_hub = if present.iter().any(|(name, _)| *name == "id-admin-console") {
            if !repo.join("ops/ansible").join(OIDC_HUB_PLAY).is_file() {
                return Err(goat_errors::coded("GB-513", format!("the end-state model marks id-admin-console present at {site}, and its OAuth2 client is written at the goatnet's hub: this checkout has no hub client step (ops/ansible/{OIDC_HUB_PLAY}). Bring the play into the checkout, or turn the console's switch off in group_vars/{site_group}/ with its reason. Nothing on the node was changed")).into());
            }
            let Some(h) = goatnet_hub(self, "the id console's OAuth2 client")? else {
                return Err(goat_errors::coded("GB-513", format!("the end-state model marks id-admin-console present at {site}, and its OAuth2 client is written at the goatnet's hub: {node} lacks the goatnet's hub (goatnet_hub_site, in group_vars/all or the founder's group). Declare it, or turn the console's switch off in group_vars/{site_group}/ with its reason. Nothing on the node was changed")).into());
            };
            Some(h)
        } else {
            None
        };
        // The portal's and the console's stores provision their databases as
        // the Postgres superuser (goat-zenoh-portal-store, id-admin-console-store):
        // their plays take the site's password as the spire, ory and obs steps
        // do, and phase 3 requires it by name.
        let pg_env = format!("{}_PG_PASS", self.upper);
        let reads_pg = |name: &str| ADMIN_SURFACES_READING_PG.contains(&name);
        let any_pg = present.iter().any(|(name, _)| reads_pg(name));
        let adjust = |needed: &mut std::collections::BTreeSet<String>| {
            if any_pg {
                needed.insert(pg_env.clone());
            }
        };
        self.require_credentials(
            ev,
            &present,
            &admin_ledger,
            &adjust,
            ("GB-480", "the site's admin surfaces", "[admin surfaces]"),
        )?;
        if let Some((hub, hub_at)) = &console_hub {
            let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
            ev.insert(
                at,
                self.oidc_hub_check(hub, hub_at, console_surface, "[admin surfaces, hub checks]"),
            );
        }
        // With the admin stores' database replicated, the console comes first
        // (it makes its tables when it starts), then the portal's store alone
        // (the registry's schema), the seed of that database from the founder,
        // its Spock wiring on both sides, and then the portal and the runner.
        let mut ordered = present.clone();
        if deferred.is_some() {
            ordered.sort_by_key(|(name, _)| *name != "id-admin-console");
        }
        let mut seeded = deferred.is_none();
        for (name, play) in ordered {
            if !seeded && name != "id-admin-console" {
                self.seed_and_wire_admin_database(
                    ev,
                    deferred.as_deref().unwrap_or_default(),
                    present.iter().any(|(n, _)| *n == "portal"),
                    &pg_env,
                );
                seeded = true;
            }
            let pg = if reads_pg(name) {
                format!(" -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{pg_env}\") }}}}'")
            } else {
                String::new()
            };
            let mut client = String::new();
            if let (Some((hub, hub_at)), "id-admin-console") = (&console_hub, name) {
                ev.push(self.oidc_hub_write(hub, hub_at, console_surface, "[admin surfaces]"));
                client = format!(" -e {console_switch}=true -e '{console_id}={console_surface}-{{{{ site_id }}}}'");
            }
            let signs_in = if client.is_empty() {
                ""
            } else {
                "; it signs in with the client the hub holds, and the play writes none"
            };
            ev.push(p13("A", &format!("[admin surfaces] {name} ({play}), limited to the node: the goatnet opens a write class, and {node} declares its site; away from the hub it refuses every write whose class is not open{signs_in}"), format!("cd '{}/ops/ansible' && {pre} {inv} {play} -e target={site_group} -l {node}{client}{pg}", self.r)));
            // The console's Traefik router is rendered only by the site's
            // Traefik play (push::then_play): traefik-acme.yml at an internet
            // site, lan-traefik-routes.yml at a LAN site. It is re-applied after
            // the console's play, as `goatbuilder deploy` does, or the console's
            // name is served Traefik's default certificate.
            if name == crate::push::THEN_COMPONENT {
                let acme = gv_matches(gv, "dashboard_cert_delivery_mode", "acme");
                let then_play = crate::push::then_play(acme);
                // At a LAN site this run is the strict one: -e outranks every
                // inventory value, and the play refuses the key from a site file.
                let site_arg = if acme {
                    String::new()
                } else {
                    format!(" -e site_id={site} -e lan_routes_check_console_dns=true")
                };
                ev.push(p13("A", &format!("[admin surfaces] {name}'s Traefik router ({then_play}), limited to the node, after the console's play as id-admin-console-deploy.yml requires: the Traefik play renders the console's router (id_admin_console_enabled)"), format!("cd '{}/ops/ansible' && {pre} {inv} {then_play} -e target={site_group}{site_arg} -l {node}", self.r)));
            }
        }
        if !seeded {
            self.seed_and_wire_admin_database(
                ev,
                deferred.as_deref().unwrap_or_default(),
                false,
                &pg_env,
            );
        }
        Ok(())
    }

    /// A joiner's replicated admin stores' database `db`, once the id console
    /// has made its tables: the portal's store alone installs the registry's
    /// schema (`portal_store_only`, when the portal is built here), the seed
    /// play copies the founder's rows into the empty tables, and Spock wires
    /// `db` on the founder, on every other peer the site names, then on the
    /// node, as seed-and-replicate wires netbird (it left `db` out).
    fn seed_and_wire_admin_database(
        &self,
        ev: &mut Vec<Phase>,
        db: &str,
        portal: bool,
        pg_env: &str,
    ) {
        let Converge {
            r,
            gv,
            site_group,
            group,
            founder_site,
            founder_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        if portal {
            ev.push(p13("A", &format!("[admin surfaces] the portal's store alone (portal-deploy.yml, portal_store_only), limited to the node: the registry's schema in {db}, before {db} is seeded; the portal starts after the seed"), format!("cd '{r}/ops/ansible' && {pre} {inv} portal-deploy.yml -e target={site_group} -l {node} -e portal_store_only=true -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{pg_env}\") }}}}'")));
        }
        ev.push(p13("A", &format!("[admin surfaces] seed {db} from founder {founder_site}: data-only, the tables {db} replicates, into the node's empty tables (refuses a table that holds rows or a node already wired)"), format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {ADMIN_DB_SEED_PLAY} -e site_id={site}")));
        // A peer besides the founder that does not answer ends its mirror as
        // owed (spock_peer_owed_if_down); the founder's must run.
        let mirror = |g: &str, owed: &str| {
            format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false{owed}}}'", sh_word(g))
        };
        ev.push(p13("A", &format!("[admin surfaces] the founder-side mirror on {founder_group}, peer={site} only: {db} node, repsets, subscription, now that {site}'s {db} holds the founder's rows"), mirror(founder_group, "")));
        for peer in crate::standup::spock_mirror_peers(gv, site, founder_site) {
            let pg = format!("{}_hosts", peer.replace('-', "_"));
            ev.push(p13("A", &format!("[admin surfaces] the peer-side mirror on {pg}, peer={site} only (inter_site_spock_peers in group_vars/{group}/vars.yml names it): {db} node, repsets, subscription"), mirror(&pg, ",\"spock_peer_owed_if_down\":true")));
        }
        ev.push(p13("A", &format!("[admin surfaces] the joiner's Spock wiring with {db}: node, repsets and subscriptions, polled to replicating"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {node}")));
    }

    /// Each credential the plays of `present` read, required by name (never by
    /// value) through the declared secrets posture in phase 3, before phase 4
    /// changes the node: one gate per variable, refusing with `code`, the
    /// label tagged `tag` and the message naming `reader`; `adjust` edits the
    /// set first. A name that is not a variable name is refused before any
    /// command is built.
    fn require_credentials(
        &self,
        ev: &mut Vec<Phase>,
        present: &[(&str, &str)],
        ledger_of: &dyn Fn(&str) -> &'static str,
        adjust: &dyn Fn(&mut std::collections::BTreeSet<String>),
        (code, reader, tag): (&str, &str, &str),
    ) -> Result<()> {
        let Converge {
            repo,
            r,
            site_group,
            ..
        } = *self;
        let site = self.o.site;
        // Each credential the plays read, by name, never by value: required
        // through the declared secrets posture before phase 4 changes the node.
        let groups = vec!["all".to_string(), site_group.to_string()];
        let mut needed: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
        for (name, play) in present {
            let ledger = ledger_of(name);
            needed.extend(
                crate::doctor::secrets_needed(
                    repo,
                    &groups,
                    name,
                    ledger,
                    &repo.join("ops/ansible").join(play),
                )
                .into_values(),
            );
        }
        adjust(&mut needed);
        // Every name, each alternative too, is a plain environment variable
        // name before any command is built: the names come from parsing the
        // site's group_vars and the roles, and one with a quote, a space or a
        // `$(...)` would otherwise become shell.
        let plain = regex::Regex::new(r"^[A-Za-z_][A-Za-z0-9_]*$").expect("a valid pattern");
        for env in &needed {
            if let Some(bad) = env.split('|').find(|a| !plain.is_match(a)) {
                // The file that names it: one whose text holds it, else the
                // one that sets site_id, which roles compute names from.
                let in_group = |pred: &dyn Fn(&str) -> bool| {
                    groups.iter().find_map(|g| {
                        let dir = repo.join("ops/ansible/group_vars").join(g);
                        let mut files: Vec<std::path::PathBuf> = std::fs::read_dir(&dir)
                            .ok()?
                            .flatten()
                            .map(|e| e.path())
                            .collect();
                        files.sort();
                        files
                            .into_iter()
                            .find(|f| std::fs::read_to_string(f).is_ok_and(|t| pred(&t)))
                    })
                };
                let shown = |f: std::path::PathBuf| {
                    f.strip_prefix(repo).unwrap_or(&f).display().to_string()
                };
                let at = match in_group(&|t| t.contains(bad)) {
                    Some(f) => shown(f),
                    None => match in_group(&|t| t.lines().any(|l| l.starts_with("site_id:"))) {
                        Some(f) => format!(
                            "{} (its site_id, which the roles build the name from)",
                            shown(f)
                        ),
                        None => {
                            format!("the roles' defaults, or ops/ansible/group_vars/{site_group}/")
                        }
                    },
                };
                return Err(goat_errors::coded(code, format!("{at} names {bad:?} as the environment variable holding a credential {reader} reads, and that is not a variable name (letters, digits and underscores, not starting with a digit): join-node requires each such credential by name before the node changes, and builds no command from a name that is not one. Correct the name in {at}")).into());
            }
        }
        let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
        let names: Vec<&str> = present.iter().map(|(name, _)| *name).collect();
        let what = format!("read by {} at {site} (gate row I3)", names.join(" and "));
        for (i, env) in needed.iter().enumerate() {
            // `A|B`: either name serves; the first that holds a value is used.
            let alts: Vec<&str> = env.split('|').collect();
            let cmd = if alts.len() == 1 {
                format!("'{r}/ops/scripts/with-secrets' '{r}/ops/scripts/require-secret.sh' {code} {} {}", sh_word(env), sh_quote(&what))
            } else {
                let any = alts
                    .iter()
                    .map(|a| format!("[ -n \"${{{a}:-}}\" ]"))
                    .collect::<Vec<_>>()
                    .join(" || ");
                format!(
                    "'{r}/ops/scripts/with-secrets' bash -c {}",
                    sh_quote(&format!(
                        "{any} || '{r}/ops/scripts/require-secret.sh' {code} {} {}",
                        sh_word(alts[0]),
                        sh_quote(&what)
                    ))
                )
            };
            ev.insert(at + i, Phase { n: 3, kind: "GATE", label: format!("{tag} {env} resolves under the secrets posture, before the node changes: {what}"), cmd, writes: Vec::new() });
        }
        Ok(())
    }

    /// site-bootstrap.yml asserts every name in the site's `required_env_vars`,
    /// else its `mgmt_stack_profile`'s list, before any task; no task looks those
    /// names up, so no credential gate above finds them. Checked in phase 3,
    /// after the joiner's secrets step and before phase 4 changes the node, by
    /// the code standup's phase 1 reads the same list with
    /// (standup-required-inputs.py --env-gate). A site that declares neither
    /// key has no list to check.
    fn require_bootstrap_env(&self, ev: &mut Vec<Phase>) {
        let Converge {
            r, gv, site_group, ..
        } = *self;
        if !gv_matches(gv, "required_env_vars", "") && !gv_matches(gv, "mgmt_stack_profile", "") {
            return;
        }
        let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
        ev.insert(at, Phase { n: 3, kind: "GATE", label: format!("[site-bootstrap] every name its required env vars gate asserts (group_vars/{site_group} required_env_vars, else the profile's list) resolves under the secrets posture, before the node changes; phase 13 runs the play"), cmd: format!("'{r}/ops/scripts/with-secrets' python3 '{r}/ops/scripts/standup-required-inputs.py' {} --env-gate", sh_word(self.o.site)), writes: Vec::new() });
    }

    /// The hub-directive applier's run at the founder writes the founder's
    /// NetBird API token for the hub's netbird_push directives, and a run with
    /// no token leaves the founder without one (GB-575). So where the founder
    /// names a hub (the role runs only there), the token is required in phase
    /// 3, before the node changes (GB-695). The returned argument passes it to
    /// the play through lookup("env"), where GB-478 reads the name before any
    /// phase, a run resumed at phase 13 included. Empty when no hub is named.
    fn require_founder_token(&self, ev: &mut Vec<Phase>) -> String {
        let Converge {
            repo,
            r,
            founder_site,
            founder_group,
            ..
        } = *self;
        let names_a_hub = |g: &str| {
            group_value(repo, g, "goatnet_hub_site")
                .is_some_and(|v| !v.is_null() && v.as_str().is_none_or(|t| !t.trim().is_empty()))
        };
        if !names_a_hub(founder_group) && !names_a_hub("all") {
            return String::new();
        }
        let token = format!(
            "{}_NB_API_TOKEN",
            founder_site.replace('-', "_").to_uppercase()
        );
        let at = ev.iter().position(|x| x.n > 3).unwrap_or(ev.len());
        ev.insert(at, Phase { n: 3, kind: "GATE", label: format!("[hub directives] the founder's management API token ({token}) resolves, before the node changes: phase 13 runs the hub-directive applier on {founder_group}, which writes it there"), cmd: api_token_gate(r, "GB-695", &token, "the hub-directive applier on the founder pushes network maps through the founder's management API with it"), writes: Vec::new() });
        format!(" -e 'spock_hub_directives_netbird_token={{{{ lookup(\"env\", \"{token}\") }}}}'")
    }

    /// The founder site's core node. Standup builds the founder's first core,
    /// so a core joined here is a second one at the same site, and the only
    /// second core a site runs is its streaming standby (`intra_site_pair`).
    /// Without that declaration site-bootstrap skips the standby and the node
    /// comes up as a second primary: its own empty NetBird database, and a
    /// management service whose OIDC endpoint is a Hydra that runs only on the
    /// primary (`ory-deploy.yml`), so it restarts until the run gives up. The
    /// step is then a refusal (GB-440), and `plan` refuses the run at its
    /// first phase too, before the node changes.
    fn founder_bootstrap(&self, ev: &mut Vec<Phase>) {
        let Converge {
            r,
            gv,
            site_group,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        if !gv_matches(gv, "intra_site_pair", "true") {
            ev.push(p13("GATE", &format!("[core, founder site] refused: a core joined to {site} is its streaming standby, which the site does not declare (GB-440)"), format!("echo {} >&2; exit 1", sh_quote(&standby_refusal(site, site_group, node, false)))));
            return;
        }
        // A joiner's account arrives from the founder (seed-from-peer, then
        // Spock), and site-bootstrap mints an account, so needs an owner, only on
        // a founder (goatnet_founder): the owner is a founder's word alone, and an
        // unattended joiner run has no OWNER_EMAIL to set.
        let ev_secrets = self.ev_secrets();
        let ev_bootstrap =
            format!("-e site_id={site} -e bootstrap_owner_email=\"$OWNER_EMAIL\" {ev_secrets}");
        self.require_bootstrap_env(ev);
        ev.push(p13("A", "[core, founder site] site-bootstrap on the node (intra_site_pair: the A→B streaming standby is phase 6A of the play)", format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} site-bootstrap.yml {ev_bootstrap}")));
    }

    /// A joining site's second core, its streaming standby: router_role B
    /// beside the site's one A host, which join-node built first. The joiner
    /// steps build a site's primary (its seed, its Spock node, its own SPIRE
    /// server), so none runs here. The node takes a SPIRE agent attesting to
    /// the A host's server (one server per site, ADR 1164), the A host takes
    /// the primary side of the pair, and site-bootstrap on the node makes it a
    /// streaming copy of the A host (phase 6A), as at a founder's pair.
    ///
    /// The site must declare the pair (GB-645) and its Spock node's name
    /// (`spock_node_name`, GB-644): the roles name a pair's node `<site>_a`,
    /// so a site built with one core would see its live node renamed. A gate
    /// reads the A host's live node before anything changes.
    fn joiner_standby(&self, ev: &mut Vec<Phase>) -> Result<()> {
        let Converge {
            repo,
            r,
            gv,
            site_group,
            upper,
            founder_site,
            pre,
            inv,
            ..
        } = *self;
        let (site, node) = (self.o.site, self.o.node);
        let Some(primary) = standby_primary(repo, site_group, node) else {
            return Err(goat_errors::coded("GB-483", format!("{node} is not the second core of {site}: its router_role is not B, or {site_group} has no single router_role A host beside it in inventory/mgmt-hosts.ini")).into());
        };
        if !gv_matches(gv, "intra_site_pair", "true") {
            ev.push(p13("GATE", &format!("[core, joiner standby] refused: {node} is {site}'s streaming standby, which the site does not declare (GB-645)"), format!("echo {} >&2; exit 1", sh_quote(&standby_refusal(site, site_group, node, true)))));
            return Ok(());
        }
        let declared = gv_first(gv, "spock_node_name");
        if declared.is_empty() || declared.contains("{{") {
            let id = crate::federate::preflight::group_var(repo, site_group, "site_id")
                .unwrap_or_else(|| site.to_string())
                .replace('-', "_");
            return Err(goat_errors::coded("GB-644", format!("{site} declares intra_site_pair: true for its standby core {node}, and group_vars/{site_group}/vars.yml declares no spock_node_name. The roles name a pair's Spock node {id}_a and a single core's {id}, so a site whose A host {primary} was built with one core would see its live node renamed, orphaning every subscription to it. Declare spock_node_name: the name of the node {primary} runs ({id} when it was built as the site's only core, {id}_a when built as a pair), then run join-node again; a gate reads the live name on {primary} before anything changes")).into());
        }
        let founder_up = if founder_site.is_empty() {
            upper.to_string()
        } else {
            founder_site.replace('-', "_").to_uppercase()
        };
        let repl = format!("-e 'postgres_replicator_password={{{{ lookup(\"env\", \"{founder_up}_REPLICATOR_PASS\") or lookup(\"env\", \"{upper}_REPLICATOR_PASS\") }}}}'");
        let pair = |tag: &str| {
            format!("cd '{r}/ops/ansible' && {pre} {inv} joiner-standby-pair.yml -e target={site_group} -l {primary} --tags {tag}")
        };
        ev.push(p13("GATE", &format!("[core, joiner standby] {site}'s Spock node on {primary} is {declared}, the spock_node_name the site declares: the pair renames no live node (read-only; GB-644)"), pair("pair-node-name")));
        let a = spire_agent_values(
            repo,
            site,
            site_group,
            founder_site,
            node,
            "the standby core",
        )?;
        let path = if a.on_mesh {
            format!("{}'s mesh address", a.server)
        } else {
            format!("the LAN address {}", a.addr)
        };
        ev.push(spire_agent_step(
            r, pre, inv, site_group, node, site, &a.server, &path, a.port, &a.site_id,
        ));
        ev.push(p13("A", &format!("[core, joiner standby] the primary side of the pair on {primary} (joiner-standby-pair.yml, postgres-streaming-replication): the replicator role under the goatnet's one password, pg_hba admitting the standby's mesh_ip_b, the WAL retention caps"), format!("{} {repl}", pair("pair-primary"))));
        let bs = crate::standup::bootstrap_play(repo, site);
        ev.push(p13("A", &format!("[core, joiner standby] site-bootstrap on the node, without Spock: phase 6A makes it a streaming copy of {primary} (a base backup, then streaming); the joiner's account and Spock node stay {primary}'s"), format!("cd '{r}/ops/ansible' && {pre} {inv} -l {node} {bs} {} -e participates_in_spock=false {repl}", self.ev_secrets())));
        ev.push(p13("GATE", &format!("[core, joiner standby] {primary} sees a streaming standby in pg_stat_replication (read-only)"), pair("pair-verify")));
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;

    /// The joiner's bootstrap passes carry site_id as a play variable (the
    /// generic wrapper, or the site's own wrapper when it keeps one), never as
    /// `-e site_id`, which would reach every host and leave the Spock roles
    /// with no peer. Ory is staged across both sides in the order that lets
    /// each step pass: joiner node + repset, founder subscription, joiner
    /// subscription + reconcile.
    #[test]
    fn a_joiner_bootstraps_with_a_play_var_and_stages_ory() {
        let t = joiner_checkout();
        let o = opts("zagros-b", "core", "zagros");
        let ph = plan(t.path(), &o).unwrap();
        // The bootstrap passes and Ory's staging; the seed checks between them are tested on their own.
        let core: Vec<&Phase> = ph
            .iter()
            .filter(|p| {
                p.label.contains("[core, joiner]")
                    && !p.cmd.contains("spock-seed-current-check.yml")
                    && !p.cmd.contains("spock-join-replication-declared.yml")
                    && !p.cmd.contains("spock-drift-watch.yml")
            })
            .collect();
        assert_eq!(
            core.len(),
            7,
            "{:?}",
            core.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        // Once the seed has reached the wire: drift-watch at the founder, then
        // at the node, each without a peer override, so each reads every peer
        // site its own group_vars wire (ADR 1205 D10's alert counts each one).
        let after = ph
            .iter()
            .position(|p| p.cmd.contains("seed_check_phase=after"))
            .unwrap();
        let drift: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.cmd.contains("spock-drift-watch.yml"))
            .collect();
        assert_eq!(
            drift.len(),
            2,
            "{:?}",
            drift.iter().map(|p| &p.cmd).collect::<Vec<_>>()
        );
        assert!(
            drift[0]
                .cmd
                .ends_with("spock-drift-watch.yml --limit zagros_hosts"),
            "{}",
            drift[0].cmd
        );
        assert!(
            drift[1]
                .cmd
                .ends_with("spock-drift-watch.yml --limit node-x"),
            "{}",
            drift[1].cmd
        );
        assert!(drift
            .iter()
            .all(|p| !p.cmd.contains("inter_site_spock_peers") && p.kind == "A" && p.n == 13));
        assert!(
            ph[after + 1]
                .cmd
                .contains("spock-drift-watch.yml --limit zagros_hosts"),
            "{}",
            ph[after + 1].label
        );
        for i in [0, 3] {
            assert!(
                core[i]
                    .cmd
                    .contains("-l node-x site-bootstrap-for.yml -e bootstrap_site=zagros-b "),
                "{}",
                core[i].cmd
            );
            assert!(!core[i].cmd.contains("-e site_id="), "{}", core[i].cmd);
            assert!(
                core[i].cmd.contains("_PG_PASS\")"),
                "secrets still reach the play: {}",
                core[i].cmd
            );
            // A joiner mints no account: no bootstrap owner, so no OWNER_EMAIL to set.
            assert!(
                !core[i].cmd.contains("bootstrap_owner_email")
                    && !core[i].cmd.contains("OWNER_EMAIL"),
                "{}",
                core[i].cmd
            );
        }
        assert!(
            core[0].cmd.contains("-e participates_in_spock=false"),
            "{}",
            core[0].cmd
        );
        assert!(
            core[3]
                .cmd
                .contains("-e ory_spock_wire_subscriptions=false"),
            "{}",
            core[3].cmd
        );
        assert!(
            core[4]
                .cmd
                .contains("spock-mesh-wire.yml --limit zagros_hosts")
                && core[4]
                    .cmd
                    .contains("\"inter_site_spock_peers\":[\"zagros-b\"]")
                && core[4]
                    .cmd
                    .contains("\"ory_spock_reconcile_history\":false"),
            "{}",
            core[4].cmd
        );
        // The founder's hub-directive applier, after the founder-side mirror
        // installed the ledger (ADR 1311).
        assert!(
            core[5]
                .cmd
                .ends_with("site-bootstrap-for.yml -e bootstrap_site=zagros --tags hub-directives"),
            "{}",
            core[5].cmd
        );
        assert!(
            core[6].cmd.ends_with("spock-mesh-wire.yml --limit node-x"),
            "{}",
            core[6].cmd
        );
        assert!(!core[4].cmd.contains("-e site_id") && !core[6].cmd.contains("-e site_id"));

        // A site that keeps its own wrapper gets it.
        std::fs::write(t.path().join("ops/ansible/zagros-b-bootstrap.yml"), "---\n").unwrap();
        let ph = plan(t.path(), &o).unwrap();
        let core: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.label.contains("[core, joiner]") && p.kind != "GATE")
            .collect();
        assert!(
            core[0]
                .cmd
                .contains("-l node-x zagros-b-bootstrap.yml -e 'postgres_superuser_password="),
            "{}",
            core[0].cmd
        );
    }

    /// The hub-directive applier's run at the founder writes the founder's API
    /// token there, so a join without it must stop before anything changes:
    /// the gate is in phase 3, ahead of every phase that changes a host, with
    /// the hub at the founder and with the hub at another site; and the play
    /// takes the token through lookup("env"), so GB-478 names it before any
    /// phase, at `--from 13` too. A goatnet that names no hub runs no applier
    /// and needs no token for it.
    #[test]
    fn the_founders_token_is_required_before_the_hub_directive_applier_runs() {
        use std::collections::HashSet;
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        std::fs::create_dir_all(gvd.join("alpha_hosts")).unwrap();
        std::fs::write(
            gvd.join("alpha_hosts/vars.yml"),
            "site_id: alpha\npublic_mgmt_fqdn: netbird.alpha.example.org\n",
        )
        .unwrap();
        let planned = || plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let applier = |ph: &[Phase]| {
            ph.iter()
                .position(|p| p.cmd.ends_with(" --tags hub-directives"))
                .expect("the applier step")
        };
        let founder_gate = |p: &Phase| {
            p.n == 3
                && p.kind == "GATE"
                && p.cmd.contains("with-secrets' ")
                && p.cmd
                    .contains("require-secret.sh' GB-695 ZAGROS_NB_API_TOKEN ")
        };
        let lookup =
            r#"-e 'spock_hub_directives_netbird_token={{ lookup("env", "ZAGROS_NB_API_TOKEN") }}'"#;

        let ph = planned();
        assert!(!ph.iter().any(founder_gate), "no hub: no gate");
        assert!(!ph[applier(&ph)].cmd.contains("NB_API_TOKEN"), "no hub");

        for (hub, hub_token) in [
            ("zagros", "ZAGROS_NB_API_TOKEN"),
            ("alpha", "ALPHA_NB_API_TOKEN"),
        ] {
            std::fs::write(gvd.join("all.yml"), format!("goatnet_hub_site: {hub}\n")).unwrap();
            let ph = planned();
            let gates: Vec<usize> = (0..ph.len()).filter(|i| founder_gate(&ph[*i])).collect();
            let run = applier(&ph);
            assert_eq!(gates.len(), 1, "hub {hub}: {gates:?}");
            let first_change = ph.iter().position(|p| p.n > 3).unwrap();
            assert!(
                gates[0] < first_change && first_change < run && ph[run].n == 13,
                "hub {hub}: gate {}, phase 4 {first_change}, applier {run}",
                gates[0]
            );
            assert!(ph[run].cmd.contains(lookup), "hub {hub}: {}", ph[run].cmd);
            // The mesh DNS step's own gate, on the hub's token, stays in phase 13.
            assert!(
                ph[run..].iter().any(|p| p.n == 13
                    && p.kind == "GATE"
                    && p.cmd.contains(&format!("GB-281 {hub_token} "))),
                "hub {hub}"
            );

            // Every other name held: GB-478 refuses for the founder's token alone.
            let store = || Some("1password".to_string());
            let posture = PostureProbe {
                store: &store,
                resolved: false,
                available: &|_: &[String]| HashSet::new(),
                hint: &|_: &[String]| String::new(),
            };
            let but_token = |n: &str| (n != "ZAGROS_NB_API_TOKEN").then(|| "held".to_string());
            for from in [0, 13] {
                let e = secret_lookup_refusal(&ph, from, 99, &but_token, &posture, "goatbuilder")
                    .unwrap_or_else(|| panic!("hub {hub}, --from {from}: not refused"));
                assert!(
                    e.to_string()
                        .contains("passes ZAGROS_NB_API_TOKEN to its play"),
                    "hub {hub}, --from {from}: {e}"
                );
            }
            let all = |_: &str| Some("held".to_string());
            assert!(secret_lookup_refusal(&ph, 0, 99, &all, &posture, "goatbuilder").is_none());
        }
    }

    /// Phase 15 is standup's acceptance line: the end-state model into the
    /// state directory, the values, then the rows with `--endstate`.
    #[test]
    fn phase_15_derives_the_end_state_and_passes_it_to_the_rows() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let last = ph.last().unwrap();
        assert_eq!(last.n, 15);
        let model = format!(
            "{}/endstate-zagros-b.json",
            crate::settings::state_dir_abs(t.path())
        );
        assert!(
            last.cmd
                .contains(&format!("endstate.py' model zagros-b > '{model}' && ")),
            "{}",
            last.cmd
        );
        assert!(
            last.cmd
                .contains(&format!("--endstate '{model}' --all-eligible --by-layer")),
            "{}",
            last.cmd
        );
    }

    /// Pass 1 runs site-bootstrap's `stack` plays only: the `after-ory` plays
    /// end on the management service, which waits for Hydra, and Ory is the
    /// next step. Pass 3, after Ory, runs the `after-ory` plays only, as
    /// standup's joiner does: the stack plays read nothing pass 3 changes.
    #[test]
    fn pass_1_runs_the_stack_plays_only_and_pass_3_the_after_ory_plays() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let core: Vec<&Phase> = ph
            .iter()
            .filter(|p| {
                p.label.contains("[core, joiner]")
                    && !p.cmd.contains("spock-join-replication-declared.yml")
            })
            .collect();
        assert!(
            core[0].label.contains("pass 1") && core[0].cmd.ends_with(" --skip-tags after-ory"),
            "{}",
            core[0].cmd
        );
        assert!(
            core[1].cmd.contains("ory-deploy.yml"),
            "Ory follows pass 1: {}",
            core[1].cmd
        );
        assert!(
            core[4].label.contains("pass 3")
                && core[4]
                    .cmd
                    .ends_with(" -e ory_spock_wire_subscriptions=false --skip-tags stack"),
            "{}",
            core[4].cmd
        );
    }

    /// A stand-in for the end-state model: prints `services` (JSON) as the
    /// model's services, whatever site it is asked about.
    /// Every file under `dir`, recursively.
    fn walkdir_files(dir: &Path) -> Vec<std::path::PathBuf> {
        let mut out = Vec::new();
        let mut stack = vec![dir.to_path_buf()];
        while let Some(d) = stack.pop() {
            for e in std::fs::read_dir(&d).unwrap().flatten() {
                let p = e.path();
                if p.is_dir() {
                    stack.push(p);
                } else {
                    out.push(p);
                }
            }
        }
        out
    }

    /// Gate row I3, the health publishers: after the data router, a joiner's
    /// core node runs each health publisher the end-state model marks present
    /// at the site, in a fixed order, for the site's core group limited to the
    /// node; one marked absent or undecided does not run. A publisher marked
    /// present whose play is not in the checkout is refused at plan time
    /// (GB-288). With no model to read, the plan says so on a SKIP line.
    #[test]
    fn a_joiners_core_node_runs_the_publishers_the_model_marks_present() {
        let t = joiner_checkout();
        // No model: a SKIP line says the publishers are not deployed, and why.
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let skip = ph
            .iter()
            .find(|p| p.label.starts_with("[health publishers]"))
            .expect("a line for the publishers");
        assert_eq!(skip.kind, "SKIP");
        assert!(skip.label.contains("not read"), "{}", skip.label);
        // The model marks fabric-crawler and fabric-health present, mesh-health absent, time-health undecided.
        fake_model(
            t.path(),
            r#"{"fabric-crawler": {"present": true}, "fabric-health": {"present": true}, "mesh-health": {"present": false}, "time-health": {"present": null}}"#,
        );
        // Each present publisher's leaf is in the manifest (GB-364 otherwise).
        std::fs::write(t.path().join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: fabric-crawler\n    cn: fabric-crawler\n").unwrap();
        for play in ["fabric-health-deploy.yml", "fabric-crawler-deploy.yml"] {
            std::fs::write(t.path().join("ops/ansible").join(play), "---\n").unwrap();
        }
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let pubs: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.label.starts_with("[health publishers]"))
            .collect();
        assert_eq!(
            pubs.len(),
            2,
            "{:?}",
            pubs.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert!(
            pubs[0]
                .cmd
                .ends_with("fabric-health-deploy.yml -e target=zagros_b_hosts -l node-x"),
            "{}",
            pubs[0].cmd
        );
        assert!(
            pubs[1]
                .cmd
                .ends_with("fabric-crawler-deploy.yml -e target=zagros_b_hosts -l node-x"),
            "{}",
            pubs[1].cmd
        );
        assert!(pubs.iter().all(|p| p.n == 13 && p.kind == "A"));
        let router = ph
            .iter()
            .position(|p| p.cmd.contains("zenoh-deploy.yml"))
            .unwrap();
        assert!(
            ph.iter()
                .position(|p| p.cmd.contains("fabric-health-deploy.yml"))
                .unwrap()
                > router
        );
        // Present, and no play in the checkout: refused when the plan is made.
        std::fs::remove_file(t.path().join("ops/ansible/fabric-crawler-deploy.yml")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-288"),
            "{e}"
        );
        assert!(e.to_string().contains("fabric-crawler"), "{e}");
    }

    /// Gate row I3 (#725): a joining site that declares its own MinIO and
    /// audit subscriber gets both on its core node, in phase 13 after the
    /// health publishers, MinIO first, each limited to the node; neither is
    /// then named as a service no step builds. Each credential their plays
    /// read is required in phase 3, before the node changes (GB-462), by name.
    /// Not declared: nothing is added.
    #[test]
    fn a_joiners_core_node_deploys_its_declared_minio_then_audit_subscriber() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        std::fs::write(a.join("fabric-health-deploy.yml"), "---\n").unwrap();
        // The plays name the variables that read the credentials; the site's
        // group_vars say which environment variables hold them.
        std::fs::write(
            a.join("minio-bootstrap.yml"),
            "---\n# minio_root_user minio_root_password\n",
        )
        .unwrap();
        std::fs::write(
            a.join("audit-subscriber-deploy.yml"),
            "---\n# audit_subscriber_s3_access_key\n",
        )
        .unwrap();
        let gv = a.join("group_vars/zagros_b_hosts/storage.yml");
        std::fs::write(&gv, "minio_root_user: \"{{ lookup('env', 'ZAGROS_B_MINIO_ROOT_USER') }}\"\nminio_root_password: \"{{ lookup('env', 'ZAGROS_B_MINIO_ROOT_PASSWORD') }}\"\naudit_subscriber_s3_access_key: \"{{ lookup('env', 'ZAGROS_B_AUDIT_SUBSCRIBER_S3_ACCESS_KEY') }}\"\n").unwrap();
        std::fs::write(t.path().join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: audit-subscriber\n    cn: audit-subscriber\n").unwrap();
        // Declared at the site, but on another of its machines: not this run's.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "minio": {"present": true, "class": "mgmt", "hosts": ["node-y"]}, "audit-subscriber": {"present": true, "class": "mgmt", "hosts": ["node-y"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter().all(|p| !p.label.starts_with("[site storage]")),
            "{:#?}",
            ph.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        // Not declared: no storage step and no storage gate.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "minio": {"present": false, "class": "mgmt", "hosts": ["node-x"]}, "audit-subscriber": {"present": null, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter().all(|p| !p.label.starts_with("[site storage]")),
            "{:#?}",
            ph.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        // Declared: both, in order, after the publishers.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "minio": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "audit-subscriber": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |play: &str| {
            ph.iter()
                .position(|p| {
                    p.n == 13
                        && p.cmd
                            .ends_with(&format!("{play} -e target=zagros_b_hosts -l node-x"))
                })
                .unwrap_or_else(|| {
                    panic!(
                        "{play} not run: {:#?}",
                        ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                    )
                })
        };
        let (publisher, minio, audit) = (
            at("fabric-health-deploy.yml"),
            at("minio-bootstrap.yml"),
            at("audit-subscriber-deploy.yml"),
        );
        assert!(
            publisher < minio && minio < audit,
            "publishers, then MinIO, then the audit subscriber"
        );
        assert_eq!(ph[minio].kind, "A");
        assert!(
            ph[minio]
                .label
                .starts_with("[site storage] minio (minio-bootstrap.yml)"),
            "{}",
            ph[minio].label
        );
        // Each credential, by name, gated in phase 3 before any later phase.
        let gates: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.label.starts_with("[site storage]") && p.kind == "GATE")
            .collect();
        let first_later = ph.iter().position(|p| p.n > 3).unwrap();
        for env in [
            "ZAGROS_B_MINIO_ROOT_USER",
            "ZAGROS_B_MINIO_ROOT_PASSWORD",
            "ZAGROS_B_AUDIT_SUBSCRIBER_S3_ACCESS_KEY",
        ] {
            let g = gates
                .iter()
                .find(|g| g.cmd.contains(&format!("require-secret.sh' GB-462 {env} ")))
                .unwrap_or_else(|| {
                    panic!(
                        "no gate for {env}: {:#?}",
                        gates.iter().map(|g| &g.cmd).collect::<Vec<_>>()
                    )
                });
            assert_eq!(g.n, 3);
            assert!(g.cmd.contains("/ops/scripts/with-secrets' "), "{}", g.cmd);
            assert!(ph.iter().position(|p| std::ptr::eq(p, *g)).unwrap() < first_later);
        }
        // A name that is not a variable name is refused before any command is
        // built from it (GB-462), naming the file it came from: here the real
        // audit subscriber's role computes its S3 key's name from a site_id
        // that carries shell.
        let real = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible");
        std::fs::copy(
            real.join("audit-subscriber-deploy.yml"),
            a.join("audit-subscriber-deploy.yml"),
        )
        .unwrap();
        for role in ["audit-subscriber", "rollback-ledger"] {
            for f in walkdir_files(&real.join("roles").join(role)) {
                let dest = a
                    .join("roles")
                    .join(role)
                    .join(f.strip_prefix(real.join("roles").join(role)).unwrap());
                std::fs::create_dir_all(dest.parent().unwrap()).unwrap();
                std::fs::copy(&f, &dest).unwrap();
            }
        }
        std::fs::write(&gv, "site_id: \"zagros-b$(touch /tmp/pwned)\"\naudit_subscriber_s3_endpoint: \"http://127.0.0.1:9000\"\n").unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros"))
            .expect_err("a hostile name is refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-462"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("ops/ansible/group_vars/zagros_b_hosts/storage.yml"),
            "{e}"
        );
        std::fs::write(
            a.join("audit-subscriber-deploy.yml"),
            "---\n# audit_subscriber_s3_access_key\n",
        )
        .unwrap();
        std::fs::remove_dir_all(a.join("roles")).unwrap();
        std::fs::write(&gv, "minio_root_user: \"{{ lookup('env', 'ZAGROS_B_MINIO_ROOT_USER') }}\"\nminio_root_password: \"{{ lookup('env', 'ZAGROS_B_MINIO_ROOT_PASSWORD') }}\"\naudit_subscriber_s3_access_key: \"{{ lookup('env', 'ZAGROS_B_AUDIT_SUBSCRIBER_S3_ACCESS_KEY') }}\"\n").unwrap();
        // Built, so not named as a service no step builds.
        let rows = not_run_rows(t.path(), &opts("zagros-b", "core", "zagros"));
        assert!(
            !rows
                .iter()
                .any(|d| d.starts_with("minio ") || d.starts_with("audit-subscriber ")),
            "{rows:#?}"
        );
        // The audit subscriber with no leaf in the manifest: refused at plan time (GB-463).
        std::fs::write(t.path().join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n").unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-463"),
            "{e}"
        );
        assert!(e.to_string().contains("audit-subscriber"), "{e}");
        // Declared, and no play in the checkout: refused at plan time (GB-463).
        std::fs::remove_file(a.join("minio-bootstrap.yml")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-463"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("minio (ops/ansible/minio-bootstrap.yml)"),
            "{e}"
        );
    }

    #[test]
    fn a_joiners_core_node_runs_its_admin_surfaces_once_a_write_class_opens() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "id-admin-console-deploy.yml",
            "onboard-runner-deploy.yml",
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("id-admin-console-deploy.yml"),
            "---\n# id_admin_console_kratos_admin_token\n",
        )
        .unwrap();
        let gv = a.join("group_vars/zagros_b_hosts/island.yml");
        let island = "island_write_classes: [1]\ngoatnet_hub_site: zagros\nid_admin_console_kratos_admin_token: \"{{ lookup('env', 'ZAGROS_B_KRATOS_ADMIN_TOKEN') }}\"\n";
        std::fs::write(&gv, island).unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        g3_record(t.path(), &["1"]);
        let surfaces = r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#;
        // Still gaps in the model (no class open): no admin step.
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": {"row": "I1, I4", "why": "w"}}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": {"row": "I1, I4", "why": "w"}}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter().all(|p| !p.label.starts_with("[admin surfaces]")),
            "{:#?}",
            ph.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        // Present, with no gap: the three, in order, limited to the node.
        fake_model(t.path(), surfaces);
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |play: &str| {
            ph.iter()
                .position(|p| {
                    p.n == 13
                        && p.cmd
                            .contains(&format!(" {play} -e target=zagros_b_hosts -l node-x"))
                })
                .unwrap_or_else(|| {
                    panic!(
                        "{play} not run: {:#?}",
                        ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                    )
                })
        };
        let (portal, console, runner) = (
            at("portal-deploy.yml"),
            at("id-admin-console-deploy.yml"),
            at("onboard-runner-deploy.yml"),
        );
        // The portal's and the console's stores provision their databases as
        // the Postgres superuser: those two plays get the site's password, as
        // the spire, ory and obs steps do, and phase 3 requires it by name.
        let pg = "-e 'postgres_superuser_password={{ lookup(\"env\", \"ZAGROS_B_PG_PASS\") }}'";
        assert!(
            ph[portal].cmd.ends_with(pg) && ph[console].cmd.ends_with(pg),
            "{}\n{}",
            ph[portal].cmd,
            ph[console].cmd
        );
        assert!(
            !ph[runner].cmd.contains("postgres_superuser_password"),
            "the runner keeps no database: {}",
            ph[runner].cmd
        );
        let pg_gate = ph
            .iter()
            .find(|p| {
                p.kind == "GATE"
                    && p.cmd
                        .contains("require-secret.sh' GB-480 ZAGROS_B_PG_PASS ")
            })
            .unwrap_or_else(|| {
                panic!(
                    "no GB-480 gate for the Postgres password: {:#?}",
                    ph.iter()
                        .filter(|p| p.kind == "GATE")
                        .map(|p| &p.cmd)
                        .collect::<Vec<_>>()
                )
            });
        assert_eq!(pg_gate.n, 3);
        assert!(
            portal < console && console < runner,
            "portal, then the console, then the runner"
        );
        assert_eq!(ph[console].kind, "A");
        assert!(
            ph[console]
                .label
                .starts_with("[admin surfaces] id-admin-console (id-admin-console-deploy.yml)"),
            "{}",
            ph[console].label
        );
        // The console's client at the hub: checked in phase 3, written in
        // phase 13 between the portal and the console, which signs in with it.
        let hub_args = "site-oidc-client-at-hub.yml -e target=zagros_hosts -e joining_site_group=zagros_b_hosts -e site_oidc_surface=id-console";
        let hub_tail = "-e joining_site_id=zagros-b -e expected_goatnet_hub=zagros";
        let check = ph
            .iter()
            .position(|p| {
                p.cmd.contains(&format!(
                    "{hub_args} -e site_oidc_client_check_only=true {hub_tail}"
                ))
            })
            .unwrap_or_else(|| {
                panic!(
                    "no hub check: {:#?}",
                    ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                )
            });
        assert_eq!((ph[check].n, ph[check].kind), (3, "GATE"));
        assert!(
            ph[check].cmd.contains(
                "GB-513: the hub refused the checks for the id-console client of zagros-b"
            ),
            "{}",
            ph[check].cmd
        );
        let write = ph
            .iter()
            .position(|p| {
                p.cmd.contains(&format!(
                    "{hub_args} -e site_oidc_client_check_only=false {hub_tail}"
                ))
            })
            .unwrap_or_else(|| {
                panic!(
                    "no hub write: {:#?}",
                    ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                )
            });
        assert_eq!((ph[write].n, ph[write].kind), (13, "A"));
        assert!(
            portal < write && write + 1 == console,
            "the client is written at the hub just before the console's play"
        );
        assert!(ph[console].cmd.contains(" -e target=zagros_b_hosts -l node-x -e id_admin_console_oidc_client_at_hub=true -e 'id_admin_console_oauth2_proxy_oidc_client_id=id-console-{{ site_id }}' "), "{}", ph[console].cmd);
        for other in [portal, runner] {
            assert!(
                !ph[other].cmd.contains("oidc_client_at_hub")
                    && !ph[other].cmd.contains("site-oidc-client-at-hub.yml"),
                "{}",
                ph[other].cmd
            );
        }
        assert_eq!(
            ph.iter()
                .filter(|p| p.cmd.contains("site-oidc-client-at-hub.yml"))
                .count(),
            2,
            "one check and one write"
        );
        let g = ph
            .iter()
            .find(|p| {
                p.kind == "GATE"
                    && p.cmd
                        .contains("require-secret.sh' GB-480 ZAGROS_B_KRATOS_ADMIN_TOKEN ")
            })
            .unwrap_or_else(|| {
                panic!(
                    "no GB-480 gate: {:#?}",
                    ph.iter()
                        .filter(|p| p.kind == "GATE")
                        .map(|p| &p.cmd)
                        .collect::<Vec<_>>()
                )
            });
        assert_eq!(g.n, 3);
        assert!(
            g.label
                .starts_with("[admin surfaces] ZAGROS_B_KRATOS_ADMIN_TOKEN"),
            "{}",
            g.label
        );
        let rows = not_run_rows(t.path(), &opts("zagros-b", "core", "zagros"));
        assert!(
            !rows.iter().any(|d| d.starts_with("portal ")
                || d.starts_with("id-admin-console ")
                || d.starts_with("onboard-runner ")),
            "{rows:#?}"
        );
        // Each missing piece the guard needs: refused before any phase (GB-479).
        let refused = |why: &str| {
            let e = plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .err()
                .unwrap_or_else(|| panic!("{why}: not refused"));
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-479"),
                "{why}: {e}"
            );
            e.to_string()
        };
        std::fs::write(a.join("host_vars/node-x.yml"), "router_role: B\n").unwrap();
        assert!(refused("no site").contains("goatnet_site, in host_vars/node-x"));
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        std::fs::write(
            &gv,
            island.replace("island_write_classes: [1]", "island_write_classes: []"),
        )
        .unwrap();
        assert!(refused("no class").contains("island_write_classes"));
        std::fs::write(&gv, island.replace("goatnet_hub_site: zagros\n", "")).unwrap();
        assert!(refused("no hub").contains("goatnet_hub_site"));
        std::fs::write(&gv, island).unwrap();
        // No hub play in the checkout: GB-513, before any phase.
        std::fs::remove_file(a.join("site-oidc-client-at-hub.yml")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-513"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("ops/ansible/site-oidc-client-at-hub.yml"),
            "{e}"
        );
        // Without the id console, no hub play is needed and none runs.
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            !ph.iter()
                .any(|p| p.cmd.contains("site-oidc-client-at-hub.yml")),
            "{:#?}",
            ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
        );
        std::fs::write(a.join("site-oidc-client-at-hub.yml"), "---\n").unwrap();
        fake_model(t.path(), surfaces);
        // Declared, and no play in the checkout: GB-463.
        std::fs::remove_file(a.join("onboard-runner-deploy.yml")).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-463"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("onboard-runner (ops/ansible/onboard-runner-deploy.yml)"),
            "{e}"
        );
    }

    /// GBI-41: the console's Traefik router is rendered only by the site's
    /// Traefik play, so the console's play is followed at once by it, limited
    /// to the node: lan-traefik-routes.yml at a LAN site, traefik-acme.yml at
    /// an internet site (dashboard_cert_delivery_mode: acme).
    #[test]
    fn a_joiners_console_is_followed_by_its_sites_traefik_router() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "id-admin-console-deploy.yml",
            "onboard-runner-deploy.yml",
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("id-admin-console-deploy.yml"),
            "---\n# id_admin_console_kratos_admin_token\n",
        )
        .unwrap();
        std::fs::write(a.join("group_vars/zagros_b_hosts/island.yml"), "island_write_classes: [1]\ngoatnet_hub_site: zagros\nid_admin_console_kratos_admin_token: \"{{ lookup('env', 'ZAGROS_B_KRATOS_ADMIN_TOKEN') }}\"\n").unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        g3_record(t.path(), &["1"]);
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let console_at = |ph: &[Phase]| {
            ph.iter()
                .position(|p| {
                    p.n == 13
                        && p.cmd.contains(
                            " id-admin-console-deploy.yml -e target=zagros_b_hosts -l node-x",
                        )
                })
                .unwrap_or_else(|| {
                    panic!(
                        "the console's play is not run: {:#?}",
                        ph.iter().map(|p| &p.cmd).collect::<Vec<_>>()
                    )
                })
        };
        // A LAN site: lan-traefik-routes.yml, limited to the node, right after it.
        std::fs::write(a.join("lan-traefik-routes.yml"), "---\n").unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let console = console_at(&ph);
        let next = ph
            .get(console + 1)
            .unwrap_or_else(|| panic!("nothing after the console's play"));
        assert_eq!((next.n, next.kind), (13, "A"));
        assert!(next.cmd.ends_with(" lan-traefik-routes.yml -e target=zagros_b_hosts -e site_id=zagros-b -e lan_routes_check_console_dns=true -l node-x"), "{}", next.cmd);
        assert!(next.label.starts_with("[admin surfaces] id-admin-console's Traefik router (lan-traefik-routes.yml), limited to the node"), "{}", next.label);
        let acme_after: Vec<&String> = ph[console..]
            .iter()
            .map(|p| &p.cmd)
            .filter(|c| c.contains(" traefik-acme.yml "))
            .collect();
        assert!(
            acme_after.is_empty(),
            "a LAN site runs traefik-acme.yml after the console: {acme_after:#?}"
        );
        // An internet site: traefik-acme.yml, limited to the node, right after it.
        let vars = a.join("group_vars/zagros_b_hosts/vars.yml");
        let text = std::fs::read_to_string(&vars).unwrap();
        std::fs::write(&vars, format!("{text}dashboard_cert_delivery_mode: acme\n")).unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let console = console_at(&ph);
        let next = ph
            .get(console + 1)
            .unwrap_or_else(|| panic!("nothing after the console's play"));
        assert_eq!((next.n, next.kind), (13, "A"));
        assert!(
            next.cmd
                .ends_with(" traefik-acme.yml -e target=zagros_b_hosts -l node-x"),
            "{}",
            next.cmd
        );
        assert!(next.label.starts_with("[admin surfaces] id-admin-console's Traefik router (traefik-acme.yml), limited to the node"), "{}", next.label);
        let after: Vec<&Phase> = ph[console + 1..]
            .iter()
            .filter(|p| p.cmd.contains("traefik-acme.yml"))
            .collect();
        assert_eq!(
            after.len(),
            1,
            "one Traefik step after the console: {:#?}",
            after.iter().map(|p| &p.cmd).collect::<Vec<_>>()
        );
    }

    /// Gate row I4: a class is opened only once its gate G3 has passed. When
    /// island_write_classes lists a class the G3 record does not pass, or
    /// there is no record, the run is refused before any phase (GB-475),
    /// naming the class: the admin-write guard would refuse every admin
    /// surface at the node.
    #[test]
    fn a_listed_class_whose_g3_has_not_passed_is_refused_before_any_phase() {
        let t = joiner_checkout();
        let a = t.path().join("ops/ansible");
        console_hub_at_founder(t.path());
        for play in [
            "portal-deploy.yml",
            "id-admin-console-deploy.yml",
            "onboard-runner-deploy.yml",
        ] {
            std::fs::write(a.join(play), "---\n").unwrap();
        }
        std::fs::write(
            a.join("group_vars/zagros_b_hosts/island.yml"),
            "island_write_classes: [1, 3]\ngoatnet_hub_site: zagros\n",
        )
        .unwrap();
        std::fs::create_dir_all(a.join("host_vars")).unwrap();
        std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
        fake_model(
            t.path(),
            r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
        );
        let refused = |why: &str| {
            let e = plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .err()
                .unwrap_or_else(|| panic!("{why}: not refused"));
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-475"),
                "{why}: {e}"
            );
            e.to_string()
        };
        let e = refused("no record");
        assert!(
            e.contains("ops/ansible/files/island-write-class-g3.json"),
            "{e}"
        );
        g3_record(t.path(), &["1"]);
        let e = refused("class 3 not passed");
        assert!(e.contains("class 3") && !e.contains("class 1"), "{e}");
        assert!(
            e.contains("ops/ansible/group_vars/zagros_b_hosts/island.yml"),
            "names where the list is: {e}"
        );
        // A record whose value is not exactly true does not pass the class.
        std::fs::write(
            a.join("files/island-write-class-g3.json"),
            r#"{"passed": {"1": true, "3": "true"}}"#,
        )
        .unwrap();
        assert!(refused("a string").contains("class 3"));
        // A class listed twice, not side by side, is named once.
        std::fs::write(
            a.join("group_vars/zagros_b_hosts/island.yml"),
            "island_write_classes: [3, 2, 3]\ngoatnet_hub_site: zagros\n",
        )
        .unwrap();
        g3_record(t.path(), &["1"]);
        let e = refused("3 listed twice");
        assert!(
            e.contains("has not passed for class 2, class 3 (")
                && e.matches("class 3").count() == 1,
            "{e}"
        );
        std::fs::write(
            a.join("group_vars/zagros_b_hosts/island.yml"),
            "island_write_classes: [1, 3]\ngoatnet_hub_site: zagros\n",
        )
        .unwrap();
        g3_record(t.path(), &["1", "3"]);
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            ph.iter()
                .any(|p| p.label.starts_with("[admin surfaces] portal")),
            "{:#?}",
            ph.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
    }

    /// A class the G3 record passes opens only on the files the record was
    /// measured at: a file that decides a partition harness run changed in
    /// the checkout since measured_at (committed, not committed, a new
    /// untracked file, or under a path the checkout's filter no longer names)
    /// refuses the run before any phase (GB-475), naming the file. A record
    /// with no measured_at, and a checkout with no git history, open none.
    #[test]
    fn a_passed_class_opens_only_on_the_files_the_record_was_measured_at() {
        let setup = || {
            let t = joiner_checkout();
            let a = t.path().join("ops/ansible");
            console_hub_at_founder(t.path());
            for play in [
                "portal-deploy.yml",
                "id-admin-console-deploy.yml",
                "onboard-runner-deploy.yml",
            ] {
                std::fs::write(a.join(play), "---\n").unwrap();
            }
            std::fs::write(
                a.join("group_vars/zagros_b_hosts/island.yml"),
                "island_write_classes: [1]\ngoatnet_hub_site: zagros\n",
            )
            .unwrap();
            std::fs::create_dir_all(a.join("host_vars")).unwrap();
            std::fs::write(a.join("host_vars/node-x.yml"), "goatnet_site: zagros_b\n").unwrap();
            fake_model(
                t.path(),
                r#"{"portal": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "id-admin-console": {"present": true, "class": "mgmt", "hosts": ["node-x"]}, "onboard-runner": {"present": true, "class": "mgmt", "hosts": ["node-x"]}}"#,
            );
            g3_record(t.path(), &["1"]);
            t
        };
        let refused = |t: &tempfile::TempDir, why: &str| {
            let e = plan(t.path(), &opts("zagros-b", "core", "zagros"))
                .err()
                .unwrap_or_else(|| panic!("{why}: not refused"));
            assert_eq!(
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| c.code.as_str()),
                Some("GB-475"),
                "{why}: {e}"
            );
            e.to_string()
        };
        let t = setup();
        assert!(
            plan(t.path(), &opts("zagros-b", "core", "zagros")).is_ok(),
            "the files the record was measured at"
        );
        for (change, file) in G3_CHANGES {
            let t = setup();
            g3_change(t.path(), change);
            let e = refused(&t, change);
            assert!(
                e.contains("deciding files changed since the measured commit") && e.contains(file),
                "{change}: {e}"
            );
        }
        // No measured_at: the record covers no checkout.
        let t = setup();
        std::fs::write(
            t.path()
                .join("ops/ansible/files/island-write-class-g3.json"),
            r#"{"measured_at": null, "passed": {"1": true}}"#,
        )
        .unwrap();
        assert!(refused(&t, "no measured_at").contains("names no measured commit"));
        // No git history: nothing to compare with.
        let t = setup();
        std::fs::remove_dir_all(t.path().join(".git")).unwrap();
        // (A temporary directory inside another checkout is not its top.)
        let e = refused(&t, "no .git");
        assert!(
            e.contains("no git history") || e.contains("is not the top of a git checkout"),
            "{e}"
        );
    }

    /// Row 9: the seed carries the founder's data, and the subscriptions
    /// from the founder carry only later writes (synchronize_data false). A
    /// founder write after the seed and before the subscriptions exist is never
    /// sent, so a joiner's core node checks its seed tables against the
    /// founder's twice: before pass 3 wires Spock, and after the joiner's Spock
    /// wiring, once the new subscriptions have caught up. Each check is a
    /// phase-13 GATE, limited to the node. A founder site seeds nothing, so its
    /// plan has neither.
    #[test]
    fn a_joiners_seed_is_checked_current_before_and_after_spock_is_wired() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no phase runs {needle}"))
        };
        let (seed, before, pass3, again, after) = (
            at("site-seed-from-peer.yml"),
            at("spock-seed-current-check.yml -e site_id=zagros-b -e seed_check_phase=before"),
            ph.iter()
                .position(|p| p.label.contains("pass 3"))
                .expect("pass 3"),
            ph.iter()
                .position(|p| p.label.contains("Spock wiring again"))
                .expect("the wiring again"),
            at("spock-seed-current-check.yml -e site_id=zagros-b -e seed_check_phase=after"),
        );
        assert!(
            seed < before && before + 1 == pass3 && again + 1 == after,
            "{seed} {before} {pass3} {again} {after}"
        );
        for i in [before, after] {
            assert_eq!((ph[i].n, ph[i].kind), (13, "GATE"), "{}", ph[i].label);
            assert!(ph[i].cmd.contains(" -l node-x "), "{}", ph[i].cmd);
            assert!(ph[i].label.contains("GB-367"), "{}", ph[i].label);
        }
        // A founder seeds nothing.
        std::fs::write(t.path().join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"), "goatnet_founder: true\nsite_enrollment_dns: netbird.example.net\nsite_dns_zone: zagros.example.org\n").unwrap();
        assert!(plan(t.path(), &opts("zagros-b", "core", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("spock-seed-current-check.yml")));
    }

    /// Phase 13's wiring runs its Spock roles only where a host's own
    /// variables declare replication, so before it changes anything (before
    /// pass 1, after the check of a site's copy of the seed play) the node and
    /// its founder are asked (GB-417), read-only, with the node and the
    /// founder's group named as the play's own variables. A founder site wires nothing and is not asked.
    #[test]
    fn a_joiner_and_its_founder_are_asked_to_declare_replication_before_phase_13_changes_anything()
    {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .position(|p| p.cmd.contains("spock-join-replication-declared.yml"))
            .expect("a check that replication is declared");
        let pass1 = ph
            .iter()
            .position(|p| p.label.contains("pass 1"))
            .expect("pass 1");
        assert_eq!(
            gate,
            ph.iter().position(|p| p.n == 13).unwrap(),
            "phase 13's first step"
        );
        assert_eq!(gate + 1, pass1, "right before pass 1");
        assert_eq!((ph[gate].n, ph[gate].kind), (13, "GATE"));
        assert!(ph[gate].cmd.ends_with("spock-join-replication-declared.yml -e join_check_node=node-x -e join_check_site=zagros-b -e join_check_founder_group=zagros_hosts"), "{}", ph[gate].cmd);
        assert!(!ph[gate].cmd.contains("-e site_id"), "{}", ph[gate].cmd);
        assert!(ph[gate].label.contains("GB-417"), "{}", ph[gate].label);
        // After the check of a site's own copy of the seed play.
        std::fs::write(
            t.path().join("ops/ansible/zagros-b-seed-from-peer.yml"),
            "---\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let copy = ph
            .iter()
            .position(|p| p.cmd.contains("check-site-play-current.py"))
            .unwrap();
        assert_eq!(
            ph.iter()
                .position(|p| p.cmd.contains("spock-join-replication-declared.yml")),
            Some(copy + 1)
        );
        // A founder wires nothing.
        std::fs::write(t.path().join("ops/ansible/group_vars/zagros_b_hosts/vars.yml"), "goatnet_founder: true\nsite_enrollment_dns: netbird.example.net\nsite_dns_zone: zagros.example.org\n").unwrap();
        assert!(plan(t.path(), &opts("zagros-b", "core", "zagros"))
            .unwrap()
            .iter()
            .all(|p| !p.cmd.contains("spock-join-replication-declared.yml")));
    }

    /// The same gate holds both sides to the management tables' replication
    /// (ADR 1084 D1): spock_mesh_databases pulling netbird_mgmt, whose repset is
    /// the seed's own table list. The check reads that list from the file the
    /// seed play loads it from, so the two cannot name different tables, and
    /// the plan's line says what it asks.
    #[test]
    fn the_replication_gate_asks_for_the_management_tables_the_seed_compares() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .find(|p| p.cmd.contains("spock-join-replication-declared.yml"))
            .expect("the gate");
        assert!(gate.label.contains("netbird_mgmt"), "{}", gate.label);
        let defaults = "roles/spock-mesh-peering/defaults/main.yml";
        let seed: Vec<serde_yaml::Value> = serde_yaml::from_str(
            &std::fs::read_to_string(repo().join("ops/ansible/site-seed-from-peer.yml")).unwrap(),
        )
        .unwrap();
        assert!(
            seed[0]["vars_files"]
                .as_sequence()
                .unwrap()
                .iter()
                .any(|f| f.as_str() == Some(defaults)),
            "the seed reads its tables from {defaults}"
        );
        let check: Vec<serde_yaml::Value> = serde_yaml::from_str(
            &std::fs::read_to_string(
                repo().join("ops/ansible/spock-join-replication-declared.yml"),
            )
            .unwrap(),
        )
        .unwrap();
        let tables = check[0]["vars"]["spock_mesh_netbird_mgmt_tables"]
            .as_str()
            .expect("the check names the seed's table list");
        assert!(
            tables.contains(&format!("'/{defaults}'"))
                && tables.ends_with(".spock_mesh_netbird_mgmt_tables }}"),
            "{tables}"
        );
        // Only that variable: the whole file as play vars would set spock_mesh_databases above the hosts' own.
        assert!(check[0].get("vars_files").is_none());
    }

    /// A joining site that keeps its own copy of the seed play
    /// (`<site>-seed-from-peer.yml`) has it checked against the generic play
    /// it was derived from (GB-362, ops/scripts/check-site-play-current.py),
    /// as a phase-13 GATE before phase 13 changes anything. A site that keeps
    /// no copy gets no such step, so its plan is unchanged.
    #[test]
    fn a_joiners_copy_of_the_seed_play_is_checked_before_phase_13_changes_anything() {
        let t = joiner_checkout();
        let none = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        assert!(
            !none
                .iter()
                .any(|p| p.cmd.contains("check-site-play-current.py")),
            "no copy, no check"
        );
        std::fs::write(
            t.path().join("ops/ansible/zagros-b-seed-from-peer.yml"),
            "---\n",
        )
        .unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let gate = ph
            .iter()
            .position(|p| p.cmd.contains("check-site-play-current.py"))
            .expect("a check of the site's copy");
        let first13 = ph.iter().position(|p| p.n == 13).unwrap();
        assert_eq!(gate, first13, "the check is phase 13's first step");
        assert_eq!((ph[gate].n, ph[gate].kind), (13, "GATE"));
        assert!(
            ph[gate].cmd.ends_with(&format!(
                "check-site-play-current.py' --repo '{}' zagros-b seed-from-peer.yml",
                t.path().display()
            )),
            "{}",
            ph[gate].cmd
        );
        assert!(ph[gate].label.contains("GB-362"), "{}", ph[gate].label);
        assert!(
            ph.iter()
                .any(|p| p.cmd.contains(" zagros-b-seed-from-peer.yml")),
            "the seed runs the site's copy"
        );
    }

    /// A joiner's core node runs its own node_exporter in phase 13, for the site's
    /// core group, limited to the node, bound to its mesh address only (the play
    /// sets the role's listen address from mesh_ip_a when asked), so an
    /// observability machine scrapes it over the mesh and no LAN-wide listener
    /// opens. The plan never names a listen address itself.
    #[test]
    fn a_joiners_core_node_runs_its_own_exporter_on_its_mesh_address() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let ex: Vec<&Phase> = ph
            .iter()
            .filter(|p| p.cmd.contains("node-exporter-deploy.yml"))
            .collect();
        assert_eq!(
            ex.len(),
            1,
            "{:?}",
            ex.iter().map(|p| &p.label).collect::<Vec<_>>()
        );
        assert_eq!((ex[0].n, ex[0].kind), (13, "A"));
        assert!(ex[0].cmd.ends_with("node-exporter-deploy.yml -e target=zagros_b_hosts -e node_exporter_listen_on_mesh=true -l node-x"), "{}", ex[0].cmd);
        assert!(
            !ex[0].cmd.contains("node_exporter_listen_addr"),
            "{}",
            ex[0].cmd
        );
        assert!(ex[0].label.contains("mesh address only"), "{}", ex[0].label);
        let play = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../ops/ansible/node-exporter-deploy.yml"),
        )
        .unwrap();
        assert!(
            play.contains("node_exporter_listen_on_mesh | default(false) | bool")
                && play.contains("node_exporter_listen_addr: \"{{ mesh_ip_a }}\""),
            "the play binds the mesh address when asked"
        );
        let obs = plan(t.path(), &opts("zagros-b", "obs", "zagros"));
        assert!(
            obs.map(|ph| !ph
                .iter()
                .any(|p| p.cmd.contains("node-exporter-deploy.yml")))
                .unwrap_or(true),
            "the core type's step, not another type's"
        );
    }
}
