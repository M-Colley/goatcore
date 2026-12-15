//! The stand-up plan: every phase, in order, for a site.

use super::*;

/// The postures phase 11's mint can store the bootstrap token under and read
/// it back from (ops/scripts/standup-bootstrap-token.py, ADR 1274).
const PHASE11_STORES: &[&str] = &["env-file", "sops", "git-crypt", "1password"];

/// Whether phase 11 is the run's own step: the site is declared a founder
/// ([`declares_founder`]; unset is not enough, the step itself refuses it,
/// GB-435) and the posture keeps a store copy (GB-436 otherwise).
pub(super) fn phase11_mints(founder: bool, store: &str) -> bool {
    founder && PHASE11_STORES.contains(&store)
}

/// The management API's name (public_mgmt_fqdn). A goatlite whose group_vars phase 1
/// has not rendered yet gets the name the render writes, netbird.<zone>, the zone being
/// lite.internet.zone when it is grown to the internet, else lite.zone or <name>.lan
/// (ops/scripts/goatlite-render.py): the plan is made before phase 1, and phase 12 in
/// the same run reaches the API at this name.
pub(super) fn mgmt_fqdn(gv: &Path, lite: Option<&config::Lite>) -> String {
    match lite {
        Some(l) if !gv.is_file() => {
            let zone = match &l.internet {
                Some(i) => i.zone.clone(),
                None => l
                    .zone
                    .clone()
                    .filter(|z| !z.trim().is_empty())
                    .unwrap_or_else(|| format!("{}.lan", l.name)),
            };
            format!(
                "netbird.{}",
                zone.trim().to_lowercase().trim_end_matches('.')
            )
        }
        _ => gv_first(gv, "public_mgmt_fqdn"),
    }
}

/// Whether the site is declared a founder: its group_vars say
/// `goatnet_founder: true`, or it is a goatlite whose group_vars phase 1 has not
/// rendered yet. The render writes `goatnet_founder: true` for every goatlite
/// (ops/scripts/goatlite-render.py), so the plan made before phase 1 is the plan
/// the run carries out.
pub(super) fn declares_founder(gv: &Path, lite: bool) -> bool {
    gv_matches(gv, "goatnet_founder", "true") || (lite && !gv.is_file())
}

/// Phase 11's /etc/hosts step: the four names a dashboard sign-in resolves
/// under `<site>.<zone>` (the dashboard, the management API, Hydra as the
/// dashboard's AUTH_AUTHORITY, Kratos), on one line at the first host's mesh
/// address, which phase 8 records as mesh_ip_a. A site that declares no
/// site_dns_zone is told where it goes. ops/scripts/goat-standup.sh and
/// ops/scripts/standup-bootstrap-token.py print the same words.
fn dashboard_hosts_step(site: &str, group: &str, zone: &str) -> String {
    let names = dashboard_host_names(site, zone);
    format!("pin the four dashboard hosts in /etc/hosts as one line at the first host's mesh address (mesh_ip_a in group_vars/{group}/vars.yml): '<mesh_ip_a> {names}'")
}

/// The four names a dashboard sign-in resolves, space-separated: the
/// dashboard, the management API, Hydra (the dashboard's AUTH_AUTHORITY,
/// `https://oauth2.<site_id>.<site_dns_zone>/`) and Kratos, each under
/// `<site>.<zone>`; `<site_dns_zone>` where the site declares none.
/// join-node's sign-in step at a joining site prints the same names.
pub(crate) fn dashboard_host_names(site: &str, zone: &str) -> String {
    let z = if zone.is_empty() {
        "<site_dns_zone>"
    } else {
        zone
    };
    ["dashboard", "mgmt", "oauth2", "auth"]
        .map(|n| format!("{n}.{site}.{z}"))
        .join(" ")
}

/// Phase 11 on a joining site while the founder's token is not available: the
/// person stores the founder's token, never a first login or a mint here.
fn joiner_phase11_cmd(founder_token: &str, upper: &str, resume: &str) -> String {
    format!("a joining site takes the founder's bootstrap NetBird token (ADR 1274): NetBird's users and tokens replicate from the founder, so this site never logs in first and never mints one. Store {founder_token} under the declared secrets posture (goatbuilder secrets hint {founder_token} says where); the founder site's standup made it in its phase 11. Each later phase of this run reads it as {upper}_NB_API_TOKEN, in its own environment only. THEN resume: {resume} --from 12")
}

/// Phase 11 on a founder whose posture keeps a store copy (ADR 1274): the
/// bootstrap NetBird identity minted, stored, read back, then switched on, and
/// its token checked through the API.
fn phase11_mint_rows(
    r: &str,
    site: &str,
    g: &str,
    profile: &str,
    resume: &str,
    owner: &str,
) -> [Phase; 2] {
    [
        Phase { n: 11, kind: "T", label: "the bootstrap NetBird identity: made with the management image's own service-user commands, its token stored under the declared posture and read back before it is switched on (ADR 1274)".into(), cmd: format!("python3 '{r}/ops/scripts/standup-bootstrap-token.py' {site} --group {g} --profile {profile} --resume {} --owner {}", sh_quote(&format!("{resume} --from 12")), phase11_owner_word(owner)), stop_after: false },
        Phase { n: 11, kind: "GATE", label: "the bootstrap NetBird token authenticates as its service user".into(), cmd: format!("python3 '{r}/ops/scripts/netbird-service-identities.py' {site} --group {g} --live --only netbird-infra"), stop_after: false },
    ]
}

fn or_q(s: &str) -> &str {
    if s.is_empty() {
        "?"
    } else {
        s
    }
}

/// The plan, in the script's order. `resume` is how the operator re-enters
/// this verb (printed in the manual steps' instructions).
/// The playbook a phase runs for `site`: the site's own `<site>-<suffix>` when
/// it keeps one under ops/ansible, else the generic `site-<suffix>`.
/// The check that runs right before a site's own copy of a generic play,
/// as (label, command): that the copy was derived from the generic play as it
/// is now (`# derived-from: site-<suffix> sha256:<hex>`), or imports it
/// (ops/scripts/check-site-play-current.py, GB-362). None when the site keeps
/// no copy, so a site that runs the generic play gets no extra step.
pub(crate) fn site_play_gate(
    repo: &Path,
    r: &str,
    site: &str,
    suffix: &str,
) -> Option<(String, String)> {
    let own = format!("{site}-{suffix}");
    if !repo.join("ops/ansible").join(&own).is_file() {
        return None;
    }
    Some((
        format!("ops/ansible/{own} was derived from the current site-{suffix} (GB-362)"),
        format!(
            "python3 '{r}/ops/scripts/check-site-play-current.py' --repo '{r}' {site} {suffix}"
        ),
    ))
}

/// The site-bootstrap invocation for one site with site_id as a PLAY
/// variable: the site's own `<site>-bootstrap.yml` when it keeps one (it sets
/// site_id itself), else the generic wrapper `site-bootstrap-for.yml -e
/// bootstrap_site=<site>`. Never `site-bootstrap.yml -e site_id=<site>`: an
/// extra var sets site_id on every inventory host, so the Spock roles' walk
/// over the other sites' hostvars sees only this site and wires no peer.
pub(crate) fn bootstrap_play(repo: &Path, site: &str) -> String {
    let own = format!("{site}-bootstrap.yml");
    if repo.join("ops/ansible").join(&own).is_file() {
        own
    } else {
        format!("site-bootstrap-for.yml -e bootstrap_site={site}")
    }
}

pub(crate) fn site_play(repo: &Path, site: &str, suffix: &str) -> String {
    let own = format!("{site}-{suffix}");
    if repo.join("ops/ansible").join(&own).is_file() {
        own
    } else {
        format!("site-{suffix}")
    }
}

/// The site's group_vars declare where its hosts enrol: a `mesh_enrollment_url`
/// of https in any file of `group_vars/<group>/`, as mesh-enroll-host.yml reads it.
fn enrol_declared(repo: &Path, group: &str) -> bool {
    std::fs::read_dir(repo.join("ops/ansible/group_vars").join(group))
        .map(|d| {
            d.flatten().any(|e| {
                gv_value(&e.path(), "mesh_enrollment_url")
                    .is_some_and(|v| v.starts_with("https://"))
            })
        })
        .unwrap_or(false)
}

pub(super) fn plan(repo: &Path, s: &Site, o: &Options, resume: &str) -> Vec<Event> {
    let r = &s.repo;
    let g = &s.group;
    let site = &s.site;
    let u = &s.upper;
    let oe = &s.owner_email;
    let pre = &s.ansible_pre;
    let inv = s.inv;
    let og = &s.obs_group;
    let p = |n: u32, kind: &'static str, label: String, cmd: String| {
        Event::Phase(Phase {
            n,
            kind,
            label,
            cmd,
            stop_after: false,
        })
    };
    // The founder-limited plays: the limit, and the check each runs first (GB-355).
    let fc = founder_check(g, site);
    let lim = FOUNDER_LIMIT;

    let rh = format!("{}_relay_health", site.replace('-', "_"));
    let obs_values = Values {
        site: site.clone(),
        group: og.clone(),
        founder: String::new(),
        kept: None,
    };
    let [leg_o1, leg_o2, leg_o3] = s
        .obs_legs
        .each_ref()
        .map(|plays| obs_values.command(plays, r, pre, inv, ""));
    // --bundle: the bundle's package mirror is each host's first apt source from
    // before the first package is installed (phase 2) until the run's last phase
    // removes it (docs/design/site-bundle.md section 5).
    let sources = |grp: &str| {
        o.bundle.map(|b| format!("{pre} {inv} standup-bundle-sources.yml -e target={grp} -e standup_bundle={} && ", sh_word(&b.display().to_string()))).unwrap_or_default()
    };
    let unsources = |grp: &str| {
        format!(
            "{pre} {inv} standup-bundle-sources.yml -e target={grp} -e standup_bundle_state=absent"
        )
    };
    let leg_o1 = if o.bundle.is_some() {
        format!("cd '{r}/ops/ansible' && {}{leg_o1}", sources(og))
    } else {
        leg_o1
    };
    let bundle_removed = |n: u32, grps: &[&String]| {
        p(n, "A", "the site bundle's package source removed from the hosts (each host's own apt sources, as before the run)".into(), format!("cd '{r}/ops/ansible' && {}", grps.iter().map(|grp| unsources(grp)).collect::<Vec<_>>().join(" && ")))
    };
    // The stack publishes on the host's mesh address (roles/obs-host), and
    // phase 8 enrols the site's core group only: on an internet site the stack
    // leg enrols the obs hosts first, where their group declares
    // mesh_enrollment_url, and phase 12 puts their peers in the INFRA group.
    let obs_declares =
        format!("grep -qsE '^[[:space:]]*mesh_enrollment_url:' group_vars/{og}/*.yml");
    let leg_o3 = if s.profile == "internet" {
        format!("cd '{r}/ops/ansible' && if {obs_declares}; then {pre} {inv} mesh-enroll-host.yml -e target={og} -e mesh_enroll_mint_group={g} -e mesh_ips_out={}; else echo 'group_vars/{og} declares no mesh_enrollment_url — the obs hosts are not enrolled on the mesh'; fi && {leg_o3}", sh_quote(&format!("{}/standup-{site}-obs-mesh-ips.json", s.state_dir)))
    } else {
        leg_o3
    };

    // The goatnet's mutation lock (ADR 1294): another holder's unexpired lock on
    // a goatnet this site's group belongs to stops the run here, before anything
    // changes; so does a lock that cannot be read.
    let lock_gate =
        format!("python3 '{r}/ops/scripts/goatnet-lock.py' --repo '{r}' check-groups {g}");
    let mut ev = Vec::new();
    if o.obs_only {
        ev.push(p(
            1,
            "GATE",
            "the goatnet's mutation lock is free or yours (ADR 1294)".into(),
            lock_gate.clone(),
        ));
        ev.push(p(
            2,
            "A",
            "[obs] observability host: baseline + LUKS".into(),
            leg_o1,
        ));
        ev.push(p(
            2,
            "A",
            "[obs] observability host: utility (Forgejo)".into(),
            leg_o2,
        ));
        ev.push(p(
            9,
            "A",
            "[obs] observability host: stack (Prometheus/Alertmanager/Grafana)".into(),
            leg_o3,
        ));
        if o.bundle.is_some() {
            ev.push(bundle_removed(9, &[og]));
        }
        return ev;
    }

    let obs_arg = if s.obs {
        format!("--obs {og}")
    } else {
        String::new()
    };
    if s.lite {
        // goatlite (ADR 1213 D3): the preset derives the file set the engines read
        // — inventory group, group_vars, cert manifest, pins row, door entry — into
        // the checkout FIRST, then the unchanged phases run over it.
        ev.push(p(1, "GATE", "goatlite: render the config surface from goatlite.yaml (idempotent; an edited file is reported, never overwritten)".into(), format!("python3 '{r}/ops/scripts/goatlite-render.py' --site {site}")));
        // Then the env-file store every later phase reads, created here rather than by
        // hand: it needs the rendered groups, and the phases after it load it (LP-007).
        // standup-phase-run runs these two lines without loading the store.
        ev.push(p(1, "GATE", "goatlite: create the local secrets store (strong random values; a value already there is kept)".into(), format!("python3 '{r}/ops/secrets/posture.py' init --if-env-file --env {site}")));
    }
    // goatlite is one box, one operator and no outside account: there is no
    // second holder to keep out, and its first run may not grow (goatlite-growth.md §1).
    if !s.lite {
        ev.push(p(
            1,
            "GATE",
            "the goatnet's mutation lock is free or yours (ADR 1294)".into(),
            lock_gate.clone(),
        ));
    }
    ev.push(p(
        1,
        "GATE",
        "config preflight (fail-closed)".into(),
        format!("python3 '{r}/ops/scripts/standup-config-preflight.py' {g} {obs_arg}"),
    ));
    // Up to the manual step only: phase 11 issues the service token phase 12
    // reads, so scanning all fourteen phases here refused every first run.
    ev.push(p(1, "GATE", "every input the phases before the manual step will reach is set (one static scan of the plays; changes nothing)".into(), format!("python3 '{r}/ops/scripts/standup-required-inputs.py' {site} --profile {} --to 11", s.profile)));
    ev.push(p(
        1,
        "GATE",
        format!(
            "the NetBird ACL for {} is declared, with no Default All->All (ADR 1185)",
            or_q(&s.acl_site)
        ),
        format!(
            "python3 '{r}/ops/scripts/netbird-policy-posture.py' {} --declared",
            sh_quote(&s.acl_site)
        ),
    ));
    // Every binary a later phase would compile on this machine, built here
    // with its time printed: a stand-up does not compile inside a phase.
    // A goatlite's first run has a step budget of its own and keeps its plays'
    // build-if-absent tasks; it gains no step here.
    if !s.lite {
        ev.push(p(1, "GATE", "controller builds: every binary a later phase would compile is built here, each timed (a current one costs nothing)".into(), format!("'{r}/ops/scripts/controller-builds.sh'")));
    }
    ev.push(p(
        1,
        "GATE",
        "establish the env-door (off-profile transport)".into(),
        format!("python3 '{r}/ops/scripts/generate-door-inventory.py' {site}"),
    ));
    let obs_grp = if s.obs { og.as_str() } else { "" };
    // What the preflight is told about this run: phase 2 still ahead (its sysctls,
    // presync and container engine are then "set by phase 2", not failures), and
    // the site's own disk-encryption declaration (goatlite's VM shape declares
    // luks_volumes_mgmt_host: [] — an unencrypted root is then the declared
    // exclusion). goat-standup.sh computes the same two from the same facts.
    let pending = if o.from <= 2 {
        " --baseline-pending"
    } else {
        ""
    };
    ev.push(p(1, "GATE", "host preflight (measure the targets; changes nothing)".into(), format!(
        "hosts=$(python3 '{r}/ops/scripts/inventory-hosts.py' {g} {obs_grp});    enc=$(grep -qE '^luks_volumes_mgmt_host:[[:space:]]*\\[\\]' '{r}/ops/ansible/group_vars/{g}/vars.yml' 2>/dev/null && echo '--disk-encryption declared-off');    if [ -z \"$hosts\" ]; then echo '    no hosts in inventory for {g} yet — nothing to measure (normal before phase 1)';    else python3 '{r}/ops/scripts/standup-host-preflight.py' $hosts $enc{pending}         --inventory '{r}/ops/ansible/inventory/mgmt-hosts.ini'         --inventory '{r}/ops/ansible/inventory/mgmt-hosts-mesh.ini'; fi")));
    // Each host is encrypted before the baseline installs Docker, so Docker's
    // data-root is created on the mounted encrypted LV: apt reaches the site
    // cache first (the baseline's own role, as a play of its own), then Tang
    // (each LUKS volume binds to its siblings' Tang), LUKS, and the baseline;
    // then LUKS again, because the baseline reboots a host whose upgrade asks
    // for it, which locks a volume that does not unlock at boot (passphrase or
    // FIDO2), and only the LUKS play reopens and mounts it.
    // A goatlite has no obs host, so no site cache, and its first run may not
    // grow (gate row G2): it skips the cache step.
    let cache = if s.lite {
        String::new()
    } else {
        format!("{pre} {inv} site-cache-client.yml -e target={g} && ")
    };
    ev.push(p(2, "A", "host baseline + LUKS (this site's nodes only)".into(), format!("cd '{r}/ops/ansible' && {}{cache}{pre} {inv} tang-server.yml -e target={g} && {pre} {inv} mgmt-host-luks.yml -e target={g} -e site_id={site} && {pre} {inv} mgmt-host-baseline.yml -e target={g} -e site_id={site} && {pre} {inv} mgmt-host-luks.yml -e target={g} -e site_id={site}", sources(g))));
    // A run that stops before a leg's phase starts no leg: `--to 1` runs the
    // gates and changes no host. A leg is joined only by a run that reaches
    // the phase that needs it.
    if s.obs && o.to >= 2 {
        ev.push(Event::LegStart {
            leg: "host",
            label: "observability host: baseline + LUKS, then utility (Forgejo)".into(),
            cmd: format!("{leg_o1} && {leg_o2}"),
            log: format!("{}/standup-{site}-obs-host.log", s.state_dir),
        });
    }
    // Every pinned image, pulled on the box in parallel with phases 3 and 4 and
    // joined before phase 5 (goatlite.md §11 measure 2). Only when phase 5 is in
    // range: a resume past it pulls inside its plays, as before.
    let pull = o.from <= 5 && o.to >= 5;
    if pull {
        ev.push(Event::PullStart {
            label: format!("every pinned image for {g}, pulled on its hosts in parallel (joined before phase 5)"),
            cmd: format!("cd '{r}/ops/ansible' && {pre} {inv} standup-image-pull.yml -e target={g}{}", o.bundle.map(|b| format!(" -e standup_bundle={}", sh_word(&b.display().to_string()))).unwrap_or_default()),
            log: format!("{}/standup-{site}-images.log", s.state_dir),
        });
    }
    // A joiner takes the values every site shares from its founder, with
    // join-node's step; minting its own would split the goatnet's NetBird
    // datastore key, replicator, Kratos cipher and Ory network id.
    match s.joiner_founder() {
        Some(founder) => {
            let (label, cmd) = crate::joinnode::joiner_site_secrets_step(r, site, founder);
            ev.push(p(3, "T", label, cmd));
        }
        None => ev.push(p(
            3,
            "T",
            "generate per-instance secrets".into(),
            format!("'{r}/ops/scripts/newsite-secrets.sh' {site}"),
        )),
    }
    // goatlite (goatlite.md §5 row 5): no CA root is handed out of band; phase 4
    // mints one when the manifest's root does not exist, then the leaves. A
    // joiner's leaves are signed by its founder's CA, so it never asks for one
    // (GB-588; mint-site-certs.sh refuses it too).
    let mint_ca = if s.lite && !s.joiner {
        " --mint-ca-if-missing"
    } else {
        ""
    };
    ev.push(p(
        4,
        "T",
        "mint leaf certs".into(),
        format!("'{r}/ops/scripts/mint-site-certs.sh' {site}{mint_ca}"),
    ));
    let state = crate::settings::state_dir(repo);
    let ca_key = sh_word(&format!("{state}/{site}-ca/ca.key.age"));
    let no_key = sh_quote(&format!("name_snapshot: no {state}/{site}-ca/ca.key.age — generate ran, SIGN manually with ops/enrollment/cmd/name-snapshot-sign"));
    let audit = sh_word(&crate::settings::ca_audit_log(repo));
    ev.push(p(4, "T", "name-fallback snapshot (generate + sign)".into(), format!(
        "if grep -qE 'name_snapshot_enabled:[[:space:]]*true' '{r}/ops/ansible/group_vars/{g}/vars.yml' 2>/dev/null; then      python3 '{r}/ops/dns/generate-mesh-hosts.py';      if [ -f {ca_key} ]; then        ( cd '{r}/ops/enrollment' && GOFIPS140=v1.0.0-c2097c7c go run ./cmd/name-snapshot-sign --snapshot '{r}/ops/dns/{site}/name-snapshot.json' --root-key {ca_key} --age-identity ~/.config/age/keys.txt --audit-log {audit} );      else echo {no_key}; fi;    else echo 'name_snapshot_enabled not true for {g} — skipping (ADR 1082)'; fi")));

    let owner_arg = owner_word(oe);
    let ev_secrets = format!("-e bootstrap_owner_email={owner_arg} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}' -e 'netbird_encryption_key={{{{ lookup(\"env\", \"{u}_NB_ENCKEY\") }}}}' -e 'pgbackrest_cipher_pass={{{{ lookup(\"env\", \"{u}_BKP_KEY\") }}}}'");
    // A joiner's bootstrap carries site_id as a play variable (bootstrap_play):
    // as an extra var it would reach every host and the Spock roles would find
    // no peer. A founder keeps the plain form.
    let (sb, ev_bootstrap) = if s.joiner {
        (bootstrap_play(repo, site), ev_secrets.clone())
    } else {
        (
            "site-bootstrap.yml".to_string(),
            format!("-e site_id={site} {ev_secrets}"),
        )
    };
    let ev_p1 = if s.joiner {
        if s.intra_pair {
            format!("{ev_bootstrap} -e participates_in_spock=false")
        } else {
            format!("{ev_bootstrap} -e participates_in_spock=false -e has_durable_independent_state=true")
        }
    } else {
        ev_bootstrap.clone()
    };
    if pull {
        ev.push(Event::PullJoin { at: 5 });
    }
    // Phase 5 runs site-bootstrap's `stack` plays only. The account seed waits
    // for the netbird schema, which management-a writes only once it can reach
    // Hydra, so the seed and every play after it run in phase 6, after
    // ory-deploy. Any refusal here is a real one and fails the phase.
    ev.push(p(5, "A", "mgmt-stack (site-bootstrap up to the account seed; the seed needs Ory and runs in phase 6)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} {sb} {ev_p1} --skip-tags after-ory")));
    let internet = s.profile == "internet";
    if internet {
        // site-rathole-client.yml is the generic play; a site that keeps its
        // own <site>-rathole-client.yml gets that one instead.
        let rathole_play = site_play(repo, site, "rathole-client.yml");
        if s.joiner {
            // A joiner owns no relays: it shares its founder's fleet (ADR 1085),
            // so it connects to them from the founder's relay inventory.
            let jfs = &s.join_founder_site;
            ev.push(p(5, "T", format!("[joiner] generate the founder's ({}) relay inventory from terraform", or_q(jfs)), format!("{{ [ -n {q} ] || {{ echo 'joiner: join_founder_site not set in group_vars/{g}/vars.yml'; exit 1; }}; }} && '{r}/ops/ansible/inventory/generate-relays.sh' {w} {tf}", q = sh_quote(jfs), w = sh_word(jfs), tf = sh_word(&format!("terraform-{jfs}")))));
            ev.push(p(5, "A", format!("[joiner] relay-connect to the founder's ({}) relays (rathole-client, {rathole_play})", or_q(jfs)), format!("cd '{r}/ops/ansible' && {pre} -i {} {inv} {rathole_play} -e rathole_client_target={g}", sh_word(&format!("inventory/hosts-{jfs}.ini")))));
        } else {
            // The relay inventory first: phase 5's relay connection and phase 7's
            // relay tier both pass ansible the file this writes.
            ev.push(p(
                5,
                "T",
                "[internet] generate relay inventory from terraform".into(),
                format!("'{r}/ops/ansible/inventory/generate-relays.sh' {site} terraform-{site}"),
            ));
            ev.push(p(5, "A", format!("[internet] relay-connect (rathole-client, {rathole_play})"), format!("cd '{r}/ops/ansible' && {pre} -i inventory/hosts-{site}.ini {inv} {rathole_play} -e rathole_client_target={g}")));
        }
    }
    ev.push(p(6, "A", "ory (kratos/hydra/ui)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} ory-deploy.yml --limit {g} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}'")));
    let jfs = &s.join_founder_site;
    let jfg = &s.join_founder_group;
    // The founder a joiner joins, as one shell word each place it is used.
    let (jfs_q, jfg_q) = (sh_quote(jfs), sh_quote(jfg));
    if s.joiner {
        // site-seed-from-peer.yml is the generic play; a site that keeps its
        // own <site>-seed-from-peer.yml gets that one instead.
        let seed_play = site_play(repo, site, "seed-from-peer.yml");
        if let Some((label, cmd)) = site_play_gate(repo, r, site, "seed-from-peer.yml") {
            ev.push(p(6, "GATE", label, cmd));
        }
        ev.push(p(6, "A", format!("[joiner] seed-from-peer (pass 2 — data-only copy from founder {}; guarded)", or_q(jfs)), format!("cd '{r}/ops/ansible' && {{ [ -n {jfs_q} ] || {{ echo 'joiner: group_vars/{g}/vars.yml must set join_founder_site (the founder site-id to seed from)'; exit 1; }}; }} && {pre} {inv} {seed_play} -e site_id={site}")));
    }
    // The rest of site-bootstrap, now that Ory is up: the seed's schema wait is
    // bounded (netbird_schema_wait_seconds) and names its cause. A joiner's
    // pass 3 turns Spock on, which only the after-ory plays read, so it skips
    // the stack plays as a founder does (no_stack_play_reads_what_a_joiners_pass_3_changes).
    if s.joiner {
        // Ory (Phase 7D) is staged across both sides: see join-node phase 13.
        ev.push(p(6, "A", "[joiner] re-run site-bootstrap with Spock on (pass 3; Ory node + repset only; prints + saves the setup key)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} {sb} {ev_bootstrap} -e ory_spock_wire_subscriptions=false --skip-tags stack")));
    } else {
        ev.push(p(6, "A", "the rest of site-bootstrap: wait for the netbird schema, seed the account, print + save the setup key".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} {sb} {ev_bootstrap} --skip-tags stack")));
    }
    if s.joiner {
        ev.push(p(6, "A", format!("[joiner] founder-side mirror (spock-mesh-wire on {}, peer={site} only — both-direction subscriptions)", or_q(jfg)), format!("cd '{r}/ops/ansible' && {{ [ -n {jfg_q} ] || {{ echo 'joiner: join_founder_site not set in group_vars/{g}/vars.yml'; exit 1; }}; }} && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false}}'", sh_word(jfg))));
        // Island mode: every other peer the joiner names gets the same mirror,
        // since the joiner's wiring next asserts each one's reverse subscription.
        for peer in &s.spock_peers {
            let pg = format!("{}_hosts", peer.replace('-', "_"));
            ev.push(p(6, "A", format!("[joiner] peer-side mirror (spock-mesh-wire on {pg}, peer={site} only — both-direction subscriptions; inter_site_spock_peers in group_vars/{g}/vars.yml names it)"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {} -e '{{\"inter_site_spock_peers\":[\"{site}\"],\"ory_spock_reconcile_history\":false,\"spock_peer_owed_if_down\":true}}'", sh_word(&pg))));
        }
        ev.push(p(6, "A", "[joiner] the joiner's Spock wiring again, now that the founder's half exists (Ory subscription + history reconcile)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-mesh-wire.yml --limit {g}")));
        // Drift-watch at each site wired here, each reading itself and every
        // peer site its own group_vars wire: the count SpockCeilingRefused
        // alerts on (ADR 1205 D10). As join-node phase 13.
        // A peer besides the founder that does not answer ends as owed, as its
        // mirror does (spock_peer_owed_if_down).
        let mut watched = vec![(jfg.to_string(), "")];
        watched.extend(s.spock_peers.iter().map(|p| {
            (
                format!("{}_hosts", p.replace('-', "_")),
                " -e spock_peer_owed_if_down=true",
            )
        }));
        watched.push((g.to_string(), ""));
        for (w, owed) in &watched {
            ev.push(p(6, "A", format!("[joiner] drift-watch on {w}, reading its own site and every peer site it wires (spock-drift-watch.yml)"), format!("cd '{r}/ops/ansible' && {pre} {inv} spock-drift-watch.yml --limit {}{owed}", sh_word(w))));
        }
    }
    if internet {
        // A joiner's certificate is under its founder's zone: the token is the
        // one its own group_vars declare as cloudflare_api_token, which
        // traefik-acme.yml reads when no -e names another.
        // An Azure DNS site's play reads the service principal from the
        // group's own env lookups, so the command passes no credential; the
        // `test -n` lets standup-phase-run name an empty client secret.
        if s.acme_dns_provider == "azure" {
            let need = if s.joiner {
                String::new()
            } else {
                format!("test -n \"$(printenv AZURE_DNS_CLIENT_SECRET_{u})\" && ")
            };
            ev.push(p(
                7,
                "A",
                "[internet] public TLS certificate (traefik-acme)".into(),
                format!("cd '{r}/ops/ansible' && {need}{pre} {inv} traefik-acme.yml -e target={g}"),
            ));
        } else {
            let cf = if s.joiner {
                String::new()
            } else {
                format!(
                    " -e 'cf_api_token={{{{ lookup(\"env\", \"CLOUDFLARE_API_TOKEN_{u}\") }}}}'"
                )
            };
            ev.push(p(
                7,
                "A",
                "[internet] public TLS certificate (traefik-acme)".into(),
                format!("cd '{r}/ops/ansible' && {pre} {inv} traefik-acme.yml -e target={g}{cf}"),
            ));
        }
    }
    if internet && !s.joiner {
        // The relay's renewal proof (a full ACME round trip, minutes) runs
        // beside phases 8 to 12 when the run reaches acceptance, which joins
        // it; a run that stops earlier keeps it inside the relay tier. A
        // resume from 8 to 12 proves it again from its first step: a run that
        // stopped in those phases took its proof with it.
        let renewal = o.from <= 12 && o.to >= 13;
        let later = if renewal && in_range(7, o) {
            " -e relay_renewal_proof_later=true"
        } else {
            ""
        };
        // The relay tier is goat-relay (goat-relay-colocated.yml: the goat-relay
        // data plane with its certbot deploy hook, coturn STUN, then rathole) on
        // the hosts of the relay inventory, through the alias that names them
        // goat_relay_hosts (ops/scripts/standup-relay-alias.sh: kept when the
        // overlay has one, refused over a goat_relay_hosts group the relay
        // inventory declares itself, written otherwise).
        let alias = sh_word(&format!("inventory/{site}-goat-relay-alias.ini"));
        let hosts = sh_word(&format!("inventory/hosts-{site}.ini"));
        ev.push(p(7, "T", format!("[internet] the relay hosts as goat_relay_hosts (inventory/{site}-goat-relay-alias.ini, kept when it exists)"), format!("'{r}/ops/scripts/standup-relay-alias.sh' {site}")));
        ev.push(p(7, "A", "[internet] relay tier (goat-relay + coturn + rathole + TLS renewal)".into(), format!("cd '{r}/ops/ansible' && {pre} -i {hosts} -i {alias} goat-relay-colocated.yml --skip-tags archive_load -e target=goat_relay_hosts -e deploy_coturn=true -e goat_relay_le_http01=true -e 'relay_secret={{{{ lookup(\"env\", \"{u}_RELAY_SECRET\") }}}}' -e 'cloudflare_api_token={{{{ lookup(\"env\", \"CLOUDFLARE_API_TOKEN_{u}\") }}}}'{later}")));
        if renewal {
            ev.push(Event::RenewalStart {
                label: "the relay's unattended TLS renewal proven (certbot --dry-run), beside the phases up to 12 (joined before phase 13)".into(),
                cmd: format!("cd '{r}/ops/ansible' && {pre} -i inventory/hosts-{site}.ini relay-renewal-proof.yml -e goat_relay_le_http01=true -e 'nb_relay_auth_secret={{{{ lookup(\"env\", \"{u}_RELAY_SECRET\") }}}}'"),
                log: format!("{}/standup-{site}-relay-renewal.log", s.state_dir),
            });
        }
    }
    if internet {
        if s.joiner {
            // The founder's relay inventory again: phase 5 wrote it, but a run
            // resumed from phase 6 or 7 on a fresh checkout does not hold it.
            ev.push(p(7, "T", format!("[joiner] generate the founder's ({}) relay inventory from terraform", or_q(jfs)), format!("{{ [ -n {jfs_q} ] || {{ echo 'joiner: join_founder_site not set in group_vars/{g}/vars.yml'; exit 1; }}; }} && '{r}/ops/ansible/inventory/generate-relays.sh' {w} {tf}", w = sh_word(jfs), tf = sh_word(&format!("terraform-{jfs}")))));
            ev.push(p(7, "A", format!("[joiner] wire {site} into the founder ({}) relay ingress + re-render", or_q(jfs)), format!("cd '{r}/ops/ansible' && {{ [ -n {jfs_q} ] || {{ echo 'joiner: join_founder_site not set in group_vars/{g}/vars.yml'; exit 1; }}; }} && {{ ls {hosts} >/dev/null 2>&1 || {{ echo {missing}; exit 1; }}; }} && {pre} -i {hosts} -i {alias} {inv} relay-ingress-add-site.yml -e target=goat_relay_hosts -e {founder} -e join_site={site}",
                hosts = sh_word(&format!("inventory/hosts-{jfs}.ini")),
                missing = sh_quote(&format!("founder relay inventory inventory/hosts-{jfs}.ini missing — generate it first: inventory/generate-relays.sh {jfs} terraform-{jfs}")),
                alias = sh_word(&format!("inventory/{jfs}-goat-relay-alias.ini")),
                founder = sh_word(&format!("founder_site={jfs}")))));
        }
        // Phase 8, scripted (goatbuilder-speed.md): enrol with a single-use key
        // against the declared mesh_enrollment_url, then record the mesh IPs and
        // re-mint the router pair. A host already enrolled mints nothing.
        let mesh_ips = format!("{}/standup-{site}-mesh-ips.json", s.state_dir);
        ev.push(p(8, "A", "[internet] mesh-enroll the hosts (a single-use key each, the declared enrolment URL)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} mesh-enroll-host.yml -e target={g} -e mesh_ips_out={}", sh_quote(&mesh_ips))));
        ev.push(p(8, "T", "[internet] record the mesh IPs (group_vars, mesh inventory, cert manifest) and re-mint the router cert".into(), format!("python3 '{r}/ops/scripts/standup-mesh-record.py' {site} --ips {}", sh_quote(&mesh_ips))));
        if !s.joiner {
            // The goatnet's own relay-health box (ADR 1058): a new goatnet's box
            // cannot enrol before the goatnet exists, so a founder enrols it here
            // and records its mesh address.
            let rh_ips = sh_quote(&format!(
                "{}/standup-{site}-relay-health-mesh-ips.json",
                s.state_dir
            ));
            ev.push(p(8, "A", "[internet] mesh-enroll the goatnet's relay-health box (only where the goatnet declares one)".into(), format!("cd '{r}/ops/ansible' && if [ -f inventory/{site}-relay-health.ini ]; then {pre} {inv} -i inventory/{site}-relay-health.ini mesh-enroll-host.yml -e target={rh} -e mesh_enroll_mint_group={g} -e mesh_ips_out={rh_ips} ; else echo 'no inventory/{site}-relay-health.ini — this goatnet declares no relay-health box; skipping'; fi")));
            ev.push(p(8, "T", "[internet] record the relay-health box's mesh address (its inventory line, relay_health_mesh_ip)".into(), format!("if [ -f '{r}/ops/ansible/inventory/{site}-relay-health.ini' ]; then python3 '{r}/ops/scripts/standup-relay-health-record.py' {site} --ips {rh_ips} ; else echo 'no relay-health box declared; nothing to record'; fi")));
        }
    }
    // A joiner turns signal federation on here, after its Spock wiring (phase 6)
    // and its mesh enrolment (phase 8), with join-node phase 13's own rows
    // (signal-federation-pair.md): the gate first, the delivery proof last.
    if s.joiner {
        let gv = repo.join("ops/ansible/group_vars").join(g).join("vars.yml");
        let (rows, _) = crate::joinnode::signal_federation_rows(repo, r, &gv, site, jfs, pre, inv);
        ev.extend(
            rows.into_iter()
                .map(|(kind, label, cmd)| p(9, kind, label, cmd)),
        );
    }
    // The portal comes in phase 12, so a fresh site has no slot fragment here.
    // The play then renders without one only when no holder can be cut off
    // (ops/ansible/tasks/zenoh-slot-fragment-first-render.yml); otherwise the
    // role's refusal stands.
    ev.push(p(9, "A", "zenoh router".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} zenoh-deploy.yml -e target={g} -e zenoh_slot_fragment_bootstrap_if_unassigned=true")));
    let spire_label = if s.joiner {
        "SPIRE server on this site (workload identity)"
    } else {
        "SPIRE server on this site, the founder (workload identity)"
    };
    ev.push(p(9, "A", spire_label.into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} spire-deploy.yml -e target={g} -l {lim} -e spire_enabled=true -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}'")));
    if s.obs && o.to >= 9 {
        ev.push(Event::LegStart { leg: "stack", label: "observability host: stack (Prometheus/Alertmanager/Grafana) — needs obs_scrape_targets".into(), cmd: leg_o3, log: format!("{}/standup-{site}-obs-stack.log", s.state_dir) });
    }
    if !internet {
        ev.push(p(10, "A", "[lan] LAN service surface (dashboard + DNS + TLS routes + STUN)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} site-services.yml --tags lan-dns,traefik,stun -e target={g} -e site_id={site} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}' -e 'netbird_encryption_key={{{{ lookup(\"env\", \"{u}_NB_ENCKEY\") }}}}'")));
        ev.push(p(10, "A", "[lan] TLS routes for the mgmt stack (file certs)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} lan-traefik-routes.yml -e target={g} -e site_id={site}")));
        ev.push(p(10, "A", "[lan] dashboard".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} dashboard-deploy.yml -e site_id={site}")));
        // The dashboard's fences (dashboard-fence-deploy.yml), only where the
        // site's group_vars turn one on: Traefik already sends the dashboard
        // through the everyday fence when dashboard_oauth2_proxy_enabled is
        // set, and a site without either switch (a goatlite) gets no step.
        if s.fenced {
            ev.push(p(10, "A", "[lan] fences in front of the dashboard (each only where its switch is on: dashboard_oauth2_proxy_enabled, netbird_dashboard_split_enabled)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} dashboard-fence-deploy.yml -e target={g}")));
        }
        // Phase 11 on a LAN site (goatlite.md §5 row 6): on a declared founder
        // whose posture keeps a store copy, the run makes the bootstrap identity
        // itself (ADR 1274). Elsewhere, the same first login and bootstrap token
        // the internet branch pauses for, printed only while the token is not
        // yet available under the declared posture.
        if s.phase11_mint {
            ev.extend(phase11_mint_rows(r, site, g, &s.profile, resume, oe).map(Event::Phase));
        } else if !s.nb_token_available {
            if let Some(f) = s.founder_var("NB_API_TOKEN") {
                ev.push(p(
                    11,
                    "MANUAL",
                    "[joiner] the founder's bootstrap NetBird token".into(),
                    joiner_phase11_cmd(&f, &s.upper, resume),
                ));
            } else {
                ev.push(p(11, "MANUAL", "[lan] first login, admin-promote, the bootstrap NetBird token".into(), format!("handbook §'Phase 11' has the exact block; on a LAN site the dashboard is the dashboard.* name under this site's zone (site_dns_zone in group_vars/{g}/vars.yml), resolved by the host's LAN CoreDNS: point the laptop's DNS at the host or pin the names in /etc/hosts. Read the one-time password from /opt/mgmt-host/.bootstrap-passwords/{oe}.txt on the host, log in; re-run the phase-10 LAN service line ONCE (promotes you to admin — the UI 403s until then); create service user svc-{site}-netbird-infra (Team > Service Users, role admin), create its token, and store it as {u}_NB_API_TOKEN under the declared secrets posture (goatbuilder secrets hint {u}_NB_API_TOKEN says where). THEN resume: {resume} --from 12")));
            }
        }
    } else {
        ev.push(p(10, "A", "[internet] dashboard".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} dashboard-deploy.yml -e site_id={site}")));
        let oidc_play = site_play(repo, site, "oidc-clients.yml");
        ev.push(p(
            10,
            "A",
            format!("[internet] register OIDC clients ({oidc_play})"),
            format!("cd '{r}/ops/ansible' && {pre} {inv} {oidc_play} -e target={g}"),
        ));
        if s.fenced {
            ev.push(p(10, "A", "[internet] fences in front of the dashboard (each only where its switch is on: dashboard_oauth2_proxy_enabled, netbird_dashboard_split_enabled)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} dashboard-fence-deploy.yml -e target={g}")));
        }
        if s.phase11_mint {
            ev.extend(phase11_mint_rows(r, site, g, &s.profile, resume, oe).map(Event::Phase));
        } else if let Some(f) = s.founder_var("NB_API_TOKEN") {
            // A joining internet site takes the founder's token too (ADR 1274).
            if !s.nb_token_available {
                ev.push(p(
                    11,
                    "MANUAL",
                    "[joiner] the founder's bootstrap NetBird token".into(),
                    joiner_phase11_cmd(&f, &s.upper, resume),
                ));
            }
        } else {
            ev.push(p(11, "MANUAL", "[internet] first login, admin-promote, the bootstrap NetBird token".into(), format!("handbook §'Phase 11' has the exact block. In short: enroll YOUR laptop (netbird up), {}, read the one-time password from /opt/mgmt-host/.bootstrap-passwords/{oe}.txt, log in; re-run the phase-10 dashboard-deploy line ONCE (promotes you to admin — the UI 403s until then); create service user svc-{site}-netbird-infra (Team > Service Users, role admin), create its token, add 'export {u}_NB_API_TOKEN=<token>' to .envrc.local.d/30-site-services.envrc and store it in 1Password as {site}-netbird / api_token. THEN resume: {resume} --from 12", dashboard_hosts_step(site, g, &s.site_dns_zone))));
        }
    }
    let fqdn = &s.mgmt_fqdn;
    if !s.joiner {
        // One ansible-playbook run of the two plays, in order: groups, then the
        // cutover in enforce mode, which creates every declared policy before it
        // applies the Default-policy action (goatlite.md §11 measure 3).
        // This play runs on this machine, not through ansible-preflight, so the
        // goatnet lock is checked in front of it (ADR 1294); a goatlite has none.
        let lock_first = if s.lite {
            String::new()
        } else {
            format!("{lock_gate} && ")
        };
        ev.push(p(12, "A", "declared NetBird ACL: groups, then policies, then enforce (one play run)".into(), format!("{lock_first}cd '{r}/ops/ansible' && ansible-playbook -i localhost, --connection local netbird-acl-bootstrap.yml netbird-acl-cutover.yml -e target_site={site} -e mode=enforce -e confirm_cutover=YES -e netbird_mgmt_url={}", sh_word(&format!("https://{fqdn}")))));
    }
    // join-node phase 10 mints a new node's key with the groups the founder's own
    // peer holds, and the ACL step makes the groups with no peers: the site's
    // own hosts go in its INFRA group here. A LAN site has no phase 8, so its
    // hosts are enrolled first. Both only where the site declares where its
    // hosts enrol (mesh_enrollment_url); a goatlite declares none.
    if !s.joiner && enrol_declared(repo, g) {
        if !internet {
            let mesh_ips = format!("{}/standup-{site}-mesh-ips.json", s.state_dir);
            ev.push(p(12, "A", "[lan] enrol the site's own hosts on its mesh (a single-use key each; a LAN site has no phase 8)".into(), format!("cd '{r}/ops/ansible' && {pre} {inv} mesh-enroll-host.yml -e target={g} -e mesh_ips_out={}", sh_quote(&mesh_ips))));
        }
        ev.push(p(12, "A", "the site's own hosts' peers in its INFRA group (join-node mints a new node's key with the founder peer's groups)".into(), format!("cd '{r}/ops/ansible' && {pre} -i localhost, {inv} netbird-infra-peers.yml -e target_site={site} -e site_group={g} -e netbird_mgmt_url={url}{obs_infra}{rh_infra}", url = sh_word(&format!("https://{fqdn}")), obs_infra = if s.obs && s.profile == "internet" { format!(" && if {obs_declares}; then {pre} -i localhost, {inv} netbird-infra-peers.yml -e target_site={site} -e site_group={og} -e netbird_mgmt_url={}; fi", sh_word(&format!("https://{fqdn}"))) } else { String::new() }, rh_infra = if s.profile == "internet" && !s.joiner { format!(" && if [ -f inventory/{site}-relay-health.ini ]; then {pre} -i localhost, {inv} -i inventory/{site}-relay-health.ini netbird-infra-peers.yml -e target_site={site} -e site_group={rh} -e netbird_mgmt_url={}; fi", sh_word(&format!("https://{fqdn}"))) } else { String::new() })));
    }
    let acl_upper = s.acl_site.replace('-', "_").to_uppercase();
    ev.push(p(
        12,
        "GATE",
        format!(
            "the live NetBird account holds only the declared ACL for {}, and no All-group rule",
            s.acl_site
        ),
        format!(
            "python3 '{r}/ops/scripts/netbird-policy-posture.py' {} --url {} --token-env {}",
            sh_quote(&s.acl_site),
            sh_word(&format!("https://{fqdn}")),
            sh_word(&format!("{acl_upper}_NB_API_TOKEN"))
        ),
    ));
    ev.push(p(
        12,
        "T",
        "mint the NetBird service identities this goatnet needs (creates only what is missing)"
            .into(),
        format!(
            "python3 '{r}/ops/scripts/netbird-service-identities.py' {site} --group {g} --mint"
        ),
    ));
    ev.push(p(
        12,
        "GATE",
        "every required NetBird service identity is present and verified".into(),
        format!(
            "python3 '{r}/ops/scripts/netbird-service-identities.py' {site} --group {g} --live"
        ),
    ));
    // With phase 11 automated nobody signs in during the standup: a person in
    // the Ory admin group who signs in afterwards (a goatlite's admin is) is
    // promoted by the existing reconcile timer (ADR 1274), installed here.
    if s.phase11_mint {
        ev.push(p(12, "A", "the dashboard's admin reconcile: a person in the Ory admin group (PLATFORM-ADMIN) who signs in becomes a NetBird admin (the netbird-admin-reconcile timer, installed and run once; ADR 1274)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} -l {lim} netbird-admin-reconcile.yml -e target={g}")));
    }
    // The founder alone holds the NetBird store the play writes: a node join-node
    // added to the site's own group has no postgres-a, and the play failed there.
    if !s.joiner {
        ev.push(p(12, "A", "netbird account baseline (mesh-DNS nameserver group; no policy)".into(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} goat-netbird-account-init.yml --limit {lim}")));
    }
    if internet {
        match (&s.mesh_dns, &s.mesh_dns_hub) {
            // A joining site's replica of the goatnet's zone, as its own
            // nameserver group, written through the founder's management.
            // On a goatnet that names a hub, only the hub creates a nameserver
            // group (class 5, GB-560): the site's run deploys the replica and
            // writes no NetBird object, and the group is written by the play's
            // NetBird part run on the hub's group, as join-node does.
            (Some(m), Some((hub, h))) => {
                ev.push(p(12, "GATE", format!("[internet, joiner] the hub's management API token ({}) resolves, before the site changes; the play asserts it on every run", h.token), crate::joinnode::mesh_dns_token_gate(r, &h.token)));
                ev.push(p(12, "A", format!("[internet, joiner] mesh CoreDNS: a replica of the goatnet's zone ({}, ops/dns/{}/mesh-hosts); it writes no NetBird object: the site's nameserver group is written at the goatnet's hub, next", m.zone, m.dir), format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml --limit {g} -e mesh_dns_zone_dir_name={} -e mesh_coredns_smoke_test_name={} -e netbird_api_token_envvar={} -e mesh_dns_register_group=false", sh_word(&m.dir), sh_word(&m.first_name), sh_word(&h.token))));
                ev.push(p(12, "A", format!("[internet, joiner] the site's own nameserver group {}, its replica first and {jfs}'s second, written at the goatnet's hub ({hub}, {}; goat-coredns.yml's NetBird part, whose class-5 check judges the hub)", m.group_name, h.group), crate::joinnode::mesh_dns_hub_cmd(r, pre, inv, m, h, &format!("{{{{ groups[\\\"{g}\\\"][0] }}}}"), &format!("groups[\\\"{g}\\\"][0]"))));
            }
            (Some(m), None) => {
                ev.push(p(12, "GATE", format!("[internet, joiner] the founder's management API token ({}) resolves, before anything registers the site's nameserver group", m.token), crate::joinnode::mesh_dns_token_gate(r, &m.token)));
                ev.push(p(12, "A", format!("[internet, joiner] mesh CoreDNS: a replica of the goatnet's zone ({}, ops/dns/{}/mesh-hosts), as the site's own nameserver group {}, this replica first and {jfs}'s second, written through {jfs}'s management (ADR 1235)", m.zone, m.dir, m.group_name), format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml --limit {g} -e mesh_dns_zone_dir_name={} -e mesh_coredns_smoke_test_name={} -e netbird_nameserver_group_name={} -e netbird_api={} -e netbird_api_token_envvar={} -e mesh_dns_peer_replica_group={}", sh_word(&m.dir), sh_word(&m.first_name), sh_word(&m.group_name), sh_word(&m.api), sh_word(&m.token), sh_word(&m.peer_group))));
            }
            (None, _) => ev.push(p(12, "A", "[internet] mesh CoreDNS (only if this site has a mesh zone)".into(), format!("cd '{r}' && python3 ops/dns/generate-mesh-hosts.py && {{ if [ -f ops/dns/{site}/mesh-hosts ]; then cd ops/ansible && {pre} {inv} goat-coredns.yml --limit {g}; else echo '    no ops/dns/{site}/mesh-hosts — this site declares no mesh zone; skipping mesh CoreDNS'; fi; }}"))),
        }
    }
    // A goatlite that names its mesh address (lite.mesh_ip, docs/design/lan-front-door.md):
    // goatlite-render.py writes ops/dns/<site>/mesh-hosts, and goat-coredns.yml serves it
    // on mesh_ip_a:5353 and creates or updates the site's nameserver group to point there.
    // The zone is the render's, not the service registry's, and the box resolves its
    // zone from its hosts file, so the registry check and the resolved route stay off.
    if !internet && !s.joiner && s.lite_mesh_ip {
        ev.push(p(12, "A", format!("[lan] mesh CoreDNS from ops/dns/{site}/mesh-hosts (a goatlite that names lite.mesh_ip), and the site's nameserver group pointed at it"), format!("cd '{r}/ops/ansible' && {pre} {inv} goat-coredns.yml --limit {g} -e skip_zone_registry_check=true -e mesh_coredns_host_zone_route_enabled=false")));
    }
    // The admin surfaces through the pins, as phase 14 plans a type's services:
    // a component the site's member of a fleet-pins.yaml goatnet declares absent
    // runs no play here. A goatlite's sidecar marks a component with no fleet
    // value absent while its group_vars pin the image, so it is not read here.
    let pins = crate::pins::load_table(&repo.join("ops/pins/fleet-pins.yaml")).ok();
    let absent = |c: &str| {
        pins.as_ref()
            .and_then(|t| crate::pins::declared_absent(t, c, g).filter(|gn| !t.lite.contains(gn)))
            .map(|_| format!("SKIPPED — ops/pins/fleet-pins.yaml declares {c} absent on {g}"))
    };
    let portal_absent = absent("portal");
    let row12 = |ev: &mut Vec<Event>, label: &str, skip: Option<String>, cmd: String| match skip {
        Some(why) => {
            if in_range(12, o) {
                ev.push(Event::Skip {
                    n: 12,
                    kind: "A",
                    label: label.to_string(),
                    lines: vec![why],
                });
            }
        }
        None => ev.push(p(12, "A", label.to_string(), cmd)),
    };
    row12(&mut ev, "portal (registry, certificate minting, grant rows)", portal_absent.clone(), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} portal-deploy.yml -e target={g} -l {lim} -e 'postgres_superuser_password={{{{ lookup(\"env\", \"{u}_PG_PASS\") }}}}'"));
    if s.obs && o.to >= 12 {
        ev.push(Event::LegJoin {
            leg: "host",
            at: 12,
        });
    }
    // The bot lives on the goatnet's Forgejo, which goatcore does not deploy: a
    // goatnet that declares no pub/sub state forge skips the mint and goes on.
    let forge = repo
        .join(format!("ops/ansible/group_vars/{g}/pubsub-state.yml"))
        .is_file();
    if s.obs && !forge && in_range(12, o) {
        ev.push(Event::Skip { n: 12, kind: "T", label: "mint the pubsub-state mirror bot on the obs host's Forgejo (once; skipped when FORGEJO_PUBSUB_TOKEN is set)".into(), lines: vec![
            format!("SKIPPED — no group_vars/{g}/pubsub-state.yml: this goatnet declares no Forgejo for the pub/sub state mirror"),
            "goatcore ships no Forgejo role; to turn the mirror on, run a Forgejo for this goatnet and declare it (ops/ansible/roles/pubsub-state-repo/README.md)".into()] });
    }
    if s.obs && forge {
        let obs_ssh = sh_quote(
            &inventory_hosts(repo, &[og], true)
                .into_iter()
                .next()
                .unwrap_or_default(),
        );
        ev.push(Event::Phase(Phase { n: 12, kind: "T", label: "mint the pubsub-state mirror bot on the obs host's Forgejo (once; skipped when FORGEJO_PUBSUB_TOKEN is set)".into(), cmd: format!("if [ -n \"${{FORGEJO_PUBSUB_TOKEN:-}}\" ]; then echo '    FORGEJO_PUBSUB_TOKEN already set — bot minted; skipping';    else '{r}/ops/scripts/forgejo-mint-pubsub-bot.sh' {obs_ssh}      && eval \"$('{r}/ops/scripts/envrc-var.sh' FORGEJO_PUBSUB_TOKEN)\"      && '{r}/ops/scripts/standup-keep-secret' FORGEJO_PUBSUB_TOKEN      && echo '    token loaded from the operator envrc; the run continues'; fi"), stop_after: true }));
    }
    ev.push(p(12, "GATE", "every input the phases after the manual step will reach is set (the NetBird service token phase 11 issues)".into(), format!("python3 '{r}/ops/scripts/standup-required-inputs.py' {site} --profile {} --from 12", s.profile)));
    ev.push(p(12, "A", "pubsub-state Repl mirror (Block 86)".into(), format!("cd '{r}/ops/ansible' && if ls group_vars/{g}/pubsub-state.yml >/dev/null 2>&1; then {pre} {inv} pubsub-state-mirror-deploy.yml -e target={g}; else echo 'no group_vars/{g}/pubsub-state.yml — the pub/sub state mirror is not configured for this goatnet; skipping. It needs a Forgejo you run for this goatnet (goatcore ships no Forgejo role): see ops/ansible/roles/pubsub-state-repo/README.md, then re-run --from 12'; fi")));
    row12(&mut ev, "onboarding intake front desk (public, ADR 1062 stage 1)", portal_absent.map(|w| format!("{w}, and the intake forwards to that portal")), format!("cd '{r}/ops/ansible' && {pre} {inv} onboard-intake-deploy.yml -e target={g} -e site_id={site}"));
    row12(&mut ev, "onboard-runner (auto-mint on approval, ADR 1062 stage 3)", absent("onboard-runner"), format!("cd '{r}/ops/ansible' && {pre} {inv} onboard-runner-deploy.yml -e target={g} -e site_id={site}"));
    row12(&mut ev, "grant-keyd (encryption key distribution)", absent("grant-keyd"), format!("cd '{r}/ops/ansible' && {fc} && {pre} {inv} grant-keyd-deploy.yml -e target={g} -l {lim}"));
    // The site services site-services.yml imports that no earlier phase runs,
    // as goat-standup.sh: each only when a file of the site's group_vars sets its flag, on
    // the founder mgmt host, and a failed play fails the step. Not on a
    // goatlite: its first run does not grow (goatlite-growth.md §8).
    if !s.lite {
        row12(&mut ev, "id-admin console (single-homed admin surface; opt-in via id_admin_console_enabled)", absent("id-admin-console"), format!("cd '{r}/ops/ansible' && if grep -qE '^[[:space:]]*id_admin_console_enabled:[[:space:]]*.?(true|True|TRUE|yes|Yes|YES|on|On|ON|1).?[[:space:]]*(#.*)?$' group_vars/{g}/*.yml 2>/dev/null; then {fc} && {pre} {inv} id-admin-console-deploy.yml -e target={g} -l {lim}; else echo 'id_admin_console_enabled not true for {g} — console not requested, skipping'; fi"));
        row12(&mut ev, "isitup status page (opt-in via isitup_enabled)", absent("isitup"), format!("cd '{r}/ops/ansible' && if grep -qE '^[[:space:]]*isitup_enabled:[[:space:]]*.?(true|True|TRUE|yes|Yes|YES|on|On|ON|1).?[[:space:]]*(#.*)?$' group_vars/{g}/*.yml 2>/dev/null; then {fc} && {pre} {inv} isitup-deploy.yml -e target={g} -l {lim}; else echo 'isitup_enabled not true for {g} — status page not requested, skipping'; fi"));
    }
    ev.push(p(12, "A", "notional pub/sub (synthetic vendors — opt-in via synth_vendors_enabled)".into(), format!("cd '{r}/ops/ansible' && {{ [ ! -e group_vars/{g}/synth-vendors.yml ] || [ -r group_vars/{g}/synth-vendors.yml ] || {{ echo 'cannot read group_vars/{g}/synth-vendors.yml' >&2; false; }}; }} && if grep -qE '^[[:space:]]*synth_vendors_enabled:[[:space:]]*.?(true|True|TRUE|yes|Yes|YES|on|On|ON|1).?[[:space:]]*(#.*)?$' group_vars/{g}/synth-vendors.yml 2>/dev/null && grep -qsE '^[[:space:]]*portal_identity_model:[[:space:]]*.?per-uuid-slot-pool.?[[:space:]]*(#.*)?$' group_vars/{g}/*.yml; then {pre} {inv} zenoh-synth-vendors-slot-pool-deploy.yml -e target={g}; else echo 'synth_vendors_enabled not true for {g}, or its portal_identity_model is not per-uuid-slot-pool (the slot-pool synth play onboards into a slot pool only, and a per-vendor goatnet runs its synth path by hand) — skipping'; fi")));
    if internet && !s.joiner {
        ev.push(p(12, "A", "[internet] dead-man watcher on the goatnet's relay-health box (only where its group declares deadman_watch_enabled)".into(), format!("cd '{r}/ops/ansible' && if [ -f inventory/{site}-relay-health.ini ]; then {pre} -i inventory/{site}-relay-health.ini deadman-watch-deploy.yml -e target={rh}; else echo 'no inventory/{site}-relay-health.ini — this goatnet declares no relay-health box; skipping'; fi")));
    }
    if !s.lite || o.check {
        ev.push(p(12, "T", "the acceptance probe identity on the first management machine (only where the goatnet declares assay_probe_enabled)".into(), assay_probe_identity_cmd(r, site, g)));
    }
    if s.obs && o.to >= 13 {
        ev.push(Event::LegJoin {
            leg: "stack",
            at: 13,
        });
    }
    if ev.iter().any(|e| matches!(e, Event::RenewalStart { .. })) {
        ev.push(Event::RenewalJoin { at: 13 });
    }
    // The site's declared end state (ADR 1206) goes with the values: a row whose
    // `requires` names only services the site declares absent reads N/A, so a
    // one-box goatnet is graded against what it declares, not against the fleet.
    let sd = &s.state_dir;
    // On a goatlite the acceptance phase is off by default (goatlite.md §11
    // measure 4): `--check` runs it here, `goatbuilder assay <site>` at any time.
    let acceptance = "acceptance suite (values derived from config; all applicable rows green)";
    if s.lite && !o.check {
        if in_range(13, o) {
            ev.push(Event::Skip { n: 13, kind: "GATE", label: acceptance.into(), lines: vec![
                "SKIPPED — goatlite (ADR 1213): the acceptance phase is off by default; --check runs it in the standup".into(),
                format!("run it on its own at any time: goatbuilder assay {site}")] });
        }
    } else {
        ev.push(p(
            13,
            "GATE",
            acceptance.into(),
            crate::assay::phase13(Path::new(r), site, sd).phase_line(),
        ));
    }

    // Phase 14 — the two rescue classes (ADR 1183): declared-but-not-inventoried is a
    // real state and prints its reason outside the phase gate, as the script does.
    let gv = repo.join("ops/ansible/group_vars").join(g).join("vars.yml");
    for (t, keys) in s.targets.phase_14() {
        let values = Values::new(t, site, &s.join_founder_site).sourced(repo, t);
        let rgroup = &values.group;
        let flag = &keys.declared_by;
        // The label of the first entry for this kind of site; a type with none
        // for it says so, rather than building nothing in silence.
        let applying: Vec<_> = t.phases.iter().filter(|e| e.applies(s.joiner)).collect();
        let label = applying
            .iter()
            .copied()
            .chain(t.phases.iter())
            .find(|e| e.label.is_some())
            .map(|e| e.text(&values))
            .unwrap_or_default();
        let declared = gv_value(&gv, flag).unwrap_or_default();
        if declared != "True" && declared != "true" {
            let why = keys
                .absent_reason
                .as_ref()
                .and_then(|k| gv_value(&gv, k))
                .filter(|w| !w.is_empty())
                .unwrap_or_else(|| {
                    "(none recorded — the phase-1 config gate refuses this; ADR 1183)".to_string()
                });
            ev.push(Event::Skip {
                n: 14,
                kind: "A",
                label,
                lines: vec![
                    format!("SKIPPED — {flag} is not true in group_vars/{g}/vars.yml"),
                    format!("declared reason: {why}"),
                ],
            });
            continue;
        }
        if inventory_hosts(repo, &[rgroup], false).is_empty() {
            ev.push(Event::Skip { n: 14, kind: "A", label, lines: vec![format!("SKIPPED — {flag}: true but no host in inventory group [{rgroup}] yet."), "Declared and not yet built is a real state; add the host when the box arrives.".to_string()] });
            continue;
        }
        // The type's own inventory after the base and before the transport's
        // override, as join-node passes it: the override is loaded last, so the
        // machine is reached by it (and its family read in that order).
        let typed = t.inventory_arg(repo, site);
        let inv_type = match inv.strip_suffix(" -i inventory/mgmt-hosts-mesh.ini") {
            Some(base) => format!("{base}{typed} -i inventory/mgmt-hosts-mesh.ini"),
            None => format!("{inv} {}", typed.trim_start()),
        };
        if applying.is_empty() {
            let kind = if s.joiner { "joiner" } else { "founder" };
            ev.push(Event::Skip { n: 14, kind: "A", label, lines: vec![format!("SKIPPED — no phase entry of the type {} is for a {kind} site (each names the other with when:)", t.name)] });
            continue;
        }
        for e in applying {
            if let Some(b) = &e.builtin {
                // A built-in standup may name is join-node's alone.
                ev.push(Event::Skip { n: 14, kind: "A", label: format!("[{}] the built-in step {b}", t.name), lines: vec![format!("SKIPPED — join-node runs {b} when it finishes the machine; standup builds the type's plays only")] });
                continue;
            }
            match &e.skip {
                Some(reason) => ev.push(Event::Skip {
                    n: 14,
                    kind: "A",
                    label: e.text(&values),
                    lines: vec![format!("SKIPPED — {}", values.render(reason))],
                }),
                None => ev.push(p(
                    14,
                    "A",
                    e.text(&values),
                    values.command(&e.plays, r, pre, &inv_type, ""),
                )),
            }
        }
        // The services its type lists, through deploy itself, on the type's
        // machines at this site (check_targets refused any it cannot have).
        for c in &t.services {
            let label = format!("[{}] service {c}", t.name);
            match crate::services::on(repo, &t.name, c, o.env, rgroup) {
                Ok(crate::services::Service::Absent) => ev.push(Event::Skip {
                    n: 14,
                    kind: "A",
                    label,
                    lines: vec![format!(
                        "SKIPPED — ops/pins/fleet-pins.yaml declares {c} absent on {rgroup}"
                    )],
                }),
                Ok(crate::services::Service::Pinned(pin)) => {
                    let (cmd, unacked) = crate::services::deploy_command(
                        repo,
                        r,
                        "standup",
                        c,
                        &crate::services::Onto {
                            goatnet: o.env,
                            group: rgroup,
                            node: None,
                        },
                        o.ack,
                    );
                    let note = if unacked.is_some() {
                        " (its rollout needs --ack: a run refuses before phase 1 without it)"
                    } else {
                        ""
                    };
                    ev.push(p(14, "A", format!("{label}: {pin}, deployed to {rgroup} and read back from its ledger{note}"), cmd));
                }
                Err(e) => ev.push(Event::Skip {
                    n: 14,
                    kind: "A",
                    label,
                    lines: vec![format!("SKIPPED — {e:#}")],
                }),
            }
        }
    }
    if s.lite {
        // A stand-up deploys the relay-health role on this goatnet's own box
        // and no other (--only): a stand-up of one goatnet changes no other.
        // A goatlite has no relay-health box (ADR 1213) and skips.
        ev.push(Event::Skip { n: 14, kind: "A", label: "join the cross-goatnet surfaces (this goatnet's own relay-health box)".into(), lines: vec![
            "SKIPPED — goatlite (ADR 1213): one box on its own LAN; it has no relay-health box".into(),
            "declared reason: cross-env.yaml carries this goatnet as relay_health absent; the overviews pick its roster row up on their next deploy".into()] });
    } else if crate::settings::declares_no_cross_goatnet(repo) {
        // A goatlite grown into a full config keeps to its own boxes: grow writes
        // deploy.cross_goatnet: false (goatlite-growth.md §6).
        ev.push(Event::Skip { n: 14, kind: "A", label: "join the cross-goatnet surfaces (this goatnet's own relay-health box)".into(), lines: vec![
            "SKIPPED — declared: deploy.cross_goatnet: false; this goatnet joins no cross-goatnet surface".into()] });
    } else if s.joiner {
        // The relay-health box is the goatnet's, built with its founder; a
        // joining site has none of its own and no entry in cross-env.yaml.
        ev.push(Event::Skip { n: 14, kind: "A", label: "join the cross-goatnet surfaces (this goatnet's own relay-health box)".into(), lines: vec![
            format!("SKIPPED — a joining site: the relay-health box is the goatnet's, stood up with its founder {}; cross-env.yaml names the goatnet, not this site", or_q(&s.join_founder_site))] });
    } else {
        ev.push(p(
            14,
            "A",
            "join the cross-goatnet surfaces (this goatnet's own relay-health box)".into(),
            format!("'{r}/ops/goatnets/cross-env-apply.sh' --require {site} --only {site}"),
        ));
    }
    if o.bundle.is_some() {
        ev.push(bundle_removed(
            14,
            &if s.obs { vec![g, og] } else { vec![g] },
        ));
    }
    ev
}

/// The acceptance probe identity, and with it the goat CLI, on the site's first
/// management machine, where the acceptance rows run `goat` when the site's
/// group declares assay_probe_enabled (`ops/scripts/create-assay-probe-identity.sh`);
/// a group that does not declare it skips the step. Standup's phase 12 and
/// join-node's phase 14 run it.
pub(crate) fn assay_probe_identity_cmd(r: &str, site: &str, g: &str) -> String {
    format!("if grep -qE '^[[:space:]]*assay_probe_enabled:[[:space:]]*.?(true|True|TRUE|yes|Yes|YES|on|On|ON|1).?[[:space:]]*(#.*)?$' '{r}/ops/ansible/group_vars/{g}/vars.yml' 2>/dev/null; then '{r}/ops/scripts/create-assay-probe-identity.sh' {site} --from-config; else echo 'assay_probe_enabled not true for {g} — no probe identity requested, skipping'; fi")
}

/// Every command the plan runs, in order: each phase that is not a manual
/// step (whose text is instructions for a person), each leg and the image
/// pull. What `goatbuilder inputs standup` must give a source for.
#[cfg(test)]
pub(crate) fn plan_commands(repo: &Path, s: &Site, o: &Options) -> Vec<String> {
    plan(repo, s, o, "goatbuilder standup")
        .into_iter()
        .filter_map(|e| match e {
            Event::Phase(p) if p.kind != "MANUAL" && in_range(p.n, o) => Some(p.cmd),
            Event::LegStart { cmd, .. }
            | Event::PullStart { cmd, .. }
            | Event::RenewalStart { cmd, .. } => Some(cmd),
            _ => None,
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;
    use std::process::Command;

    /// The module's source: standup.rs and every file under standup/.
    fn standup_source() -> String {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut files = vec![dir.join("standup.rs")];
        files.extend(
            std::fs::read_dir(dir.join("standup"))
                .unwrap()
                .map(|e| e.unwrap().path()),
        );
        files
            .iter()
            .map(|f| std::fs::read_to_string(f).unwrap())
            .collect()
    }

    /// With a site bundle, its package mirror is each host's first apt source
    /// before the first package is installed (phase 2, ahead of the site cache,
    /// the core hosts' baseline and the obs hosts'), and the run's last step
    /// removes it from every host it was added to (docs/design/site-bundle.md
    /// section 5). With no bundle, neither step is in the plan.
    #[test]
    fn a_bundles_package_mirror_is_listed_before_phase_2_and_removed_last() {
        let b = Path::new("/bundles/site-bundle-zagros");
        let with = |bundle: Option<&'static Path>, obs_only: bool| Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle,
            check: false,
        };
        let src = |grp: &str| {
            format!("standup-bundle-sources.yml -e target={grp} -e standup_bundle=/bundles/site-bundle-zagros && ")
        };
        let gone = |grp: &str| {
            format!("standup-bundle-sources.yml -e target={grp} -e standup_bundle_state=absent")
        };
        for joiner in [true, false] {
            let site = test_site(joiner);
            let phases: Vec<Phase> = plan(&repo_root(), &site, &with(Some(b), false), "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p),
                    _ => None,
                })
                .collect();
            let two = phases
                .iter()
                .find(|p| p.n == 2 && p.label.starts_with("host baseline"))
                .expect("phase 2");
            let at = two.cmd.find(&src(&site.group)).unwrap_or_else(|| {
                panic!("joiner={joiner}: no bundle source in phase 2: {}", two.cmd)
            });
            for later in ["tang-server.yml", "mgmt-host-baseline.yml"] {
                assert!(
                    two.cmd.find(later).is_some_and(|i| i > at),
                    "joiner={joiner}: {later} before the bundle source: {}",
                    two.cmd
                );
            }
            if let Some(cache) = two.cmd.find("site-cache-client.yml") {
                assert!(
                    cache > at,
                    "joiner={joiner}: the site cache before the bundle source: {}",
                    two.cmd
                );
            }
            let obs = phases
                .iter()
                .find(|p| p.label == "[obs] observability host: baseline + LUKS")
                .map(|p| p.cmd.clone());
            let leg = plan(&repo_root(), &site, &with(Some(b), false), "RESUME")
                .into_iter()
                .find_map(|e| match e {
                    Event::LegStart {
                        leg: "host", cmd, ..
                    } => Some(cmd),
                    _ => None,
                });
            if let Some(cmd) = obs.or(leg) {
                assert!(cmd.contains(&src(&site.obs_group)), "joiner={joiner}: the obs hosts' baseline runs without the bundle source: {cmd}");
            }
            let last = phases.last().unwrap();
            assert_eq!(last.n, 14, "joiner={joiner}");
            assert!(
                last.cmd.contains(&gone(&site.group)),
                "joiner={joiner}: {}",
                last.cmd
            );
            assert_eq!(
                last.cmd.contains(&gone(&site.obs_group)),
                site.obs,
                "joiner={joiner}: {}",
                last.cmd
            );
            let none: Vec<String> = plan(&repo_root(), &site, &with(None, false), "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p.cmd),
                    Event::LegStart { cmd, .. } => Some(cmd),
                    _ => None,
                })
                .filter(|c| c.contains("standup-bundle-sources.yml"))
                .collect();
            assert!(
                none.is_empty(),
                "joiner={joiner}: a run with no bundle lists its source: {none:?}"
            );
            let obs_only: Vec<Phase> = plan(&repo_root(), &site, &with(Some(b), true), "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p),
                    _ => None,
                })
                .collect();
            // The goatnet lock gate comes first (ADR 1294); the obs leg's first step lists the source.
            let first_obs = obs_only
                .iter()
                .find(|p| p.label.starts_with("[obs]"))
                .expect("an obs step");
            assert!(
                first_obs.cmd.contains(&src(&site.obs_group)),
                "joiner={joiner}: {}",
                first_obs.cmd
            );
            assert!(
                obs_only
                    .last()
                    .unwrap()
                    .cmd
                    .contains(&gone(&site.obs_group)),
                "joiner={joiner}"
            );
        }
    }

    /// Phase 2 encrypts each host before the baseline installs Docker, so
    /// Docker's data-root is created on the mounted encrypted LV: apt reaches the
    /// site cache first, then Tang, LUKS, and the baseline (#1823). The label,
    /// which the teardown declarations key on, is unchanged.
    #[test]
    fn phase_2_encrypts_before_the_baseline_installs_docker() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for joiner in [true, false] {
            let p2 = plan(&repo_root(), &test_site(joiner), &o, "RESUME")
                .into_iter()
                .find_map(|e| match e {
                    Event::Phase(p) if p.n == 2 && p.kind == "A" => Some(p),
                    _ => None,
                })
                .expect("phase 2 applies");
            assert_eq!(p2.label, "host baseline + LUKS (this site's nodes only)");
            // LUKS runs again after the baseline: the baseline's reboot locks a
            // volume that does not unlock at boot (passphrase, FIDO2), and only
            // the LUKS play reopens and mounts it.
            let plays: Vec<&str> = p2
                .cmd
                .split(" && ")
                .filter_map(|s| s.split_whitespace().find(|w| w.ends_with(".yml")))
                .collect();
            assert_eq!(
                plays,
                [
                    "site-cache-client.yml",
                    "tang-server.yml",
                    "mgmt-host-luks.yml",
                    "mgmt-host-baseline.yml",
                    "mgmt-host-luks.yml"
                ],
                "{}",
                p2.cmd
            );
        }
    }

    /// Phase 8 is two scripted steps on an internet site, the play's IP file
    /// handed to the recorder, and no step of the run is manual but phase 11.
    #[test]
    fn phase_8_enrols_and_records_with_no_pause() {
        // The fixture site, not a real goatnet's config, so the test holds in any
        // checkout (a goatcore tree carries no goatnet).
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(false);
        s.profile = "internet".into();
        let ev = plan(&repo_root(), &s, &o, "RESUME");
        let p8: Vec<&Phase> = ev
            .iter()
            .filter_map(|e| {
                if let Event::Phase(p) = e {
                    Some(p)
                } else {
                    None
                }
            })
            .filter(|p| p.n == 8)
            .collect();
        assert_eq!(
            p8.iter().map(|p| p.kind).collect::<Vec<_>>(),
            vec!["A", "T", "A", "T"]
        );
        // The founder's relay-health box: enrolled with a key minted on the first host, then recorded.
        let rh_ips = format!("{}/standup-zagros-relay-health-mesh-ips.json", s.state_dir);
        assert!(p8[2].cmd.contains(&format!("-i inventory/zagros-relay-health.ini mesh-enroll-host.yml -e target=zagros_relay_health -e mesh_enroll_mint_group=zagros_hosts -e mesh_ips_out='{rh_ips}'")), "{}", p8[2].cmd);
        assert!(
            p8[3].cmd.contains(&format!(
                "standup-relay-health-record.py' zagros --ips '{rh_ips}'"
            )),
            "{}",
            p8[3].cmd
        );
        let ips = format!("{}/standup-zagros-mesh-ips.json", s.state_dir);
        assert!(
            p8[0].cmd.contains(&format!(
                "mesh-enroll-host.yml -e target=zagros_hosts -e mesh_ips_out='{ips}'"
            )),
            "{}",
            p8[0].cmd
        );
        assert!(
            p8[1]
                .cmd
                .ends_with(&format!("standup-mesh-record.py' zagros --ips '{ips}'")),
            "{}",
            p8[1].cmd
        );
        let manual: Vec<u32> = ev
            .iter()
            .filter_map(|e| {
                if let Event::Phase(p) = e {
                    Some(p)
                } else {
                    None
                }
            })
            .filter(|p| p.kind == "MANUAL")
            .map(|p| p.n)
            .collect();
        assert_eq!(manual, vec![11]);
    }

    /// `--to` bounds the observability legs as it bounds the phases: a run of the
    /// gates alone starts no leg, a run that ends before phase 9 starts no stack
    /// leg, and a leg is joined only by a run that reaches the phase needing it.
    #[test]
    fn a_run_that_stops_early_starts_no_observability_leg_past_its_end() {
        let mut s = test_site(false);
        s.obs = true;
        let legs = |to: u32| -> Vec<String> {
            let o = Options {
                ack: "",
                env: "e",
                site: "zagros",
                profile: None,
                from: 1,
                to,
                skip_obs: false,
                obs_only: false,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            plan(&repo_root(), &s, &o, "resume")
                .iter()
                .filter_map(|e| match e {
                    Event::LegStart { leg, .. } => Some(format!("start {leg}")),
                    Event::LegJoin { leg, .. } => Some(format!("join {leg}")),
                    _ => None,
                })
                .collect()
        };
        assert!(legs(1).is_empty(), "{:?}", legs(1));
        assert_eq!(legs(8), ["start host"]);
        assert_eq!(legs(11), ["start host", "start stack"]);
        assert_eq!(
            legs(14),
            ["start host", "start stack", "join host", "join stack"]
        );
    }

    /// Phase 12 plans the portal, its public intake, onboard-runner and
    /// grant-keyd through the pins, as phase 14 plans a type's services: a
    /// component ops/pins/fleet-pins.yaml declares absent for the site's group
    /// is a SKIPPED line naming the deviation, and runs no play.
    #[test]
    fn phase_12_skips_the_admin_surfaces_the_pins_declare_absent() {
        let o = Options {
            ack: "",
            env: "zagros",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let tree = tempfile::tempdir().unwrap();
        let pins = tree.path().join("ops/pins");
        std::fs::create_dir_all(&pins).unwrap();
        let comp = |name: &str, var: &str| {
            format!("  {name}:\n    var: {var}\n    fleet: \"x@sha256:1\"\n    deviations:\n      zagros_hosts:\n        absent: true\n        reason: this site runs no admin surfaces\n")
        };
        std::fs::write(pins.join("fleet-pins.yaml"), format!("goatnets:\n  zagros:\n    members: [alpha_hosts, zagros_hosts]\ncomponents:\n{}{}{}", comp("portal", "portal_image"), comp("onboard-runner", "onboard_runner_image"), comp("grant-keyd", "grant_keyd_image"))).unwrap();
        let plays = [
            "portal-deploy.yml",
            "onboard-intake-deploy.yml",
            "onboard-runner-deploy.yml",
            "grant-keyd-deploy.yml",
        ];
        let ev = plan(tree.path(), &test_site(false), &o, "RESUME");
        let ran = |ev: &[Event], play: &str| {
            ev.iter()
                .any(|e| matches!(e, Event::Phase(p) if p.cmd.contains(play)))
        };
        for play in plays {
            assert!(
                !ran(&ev, play),
                "{play} is not planned at a site whose pins declare it absent"
            );
        }
        let skip = |label: &str| {
            ev.iter().find_map(|e| match e {
                Event::Skip {
                    n: 12,
                    label: l,
                    lines,
                    ..
                } if l.starts_with(label) => Some(lines.join(" ")),
                _ => None,
            })
        };
        assert_eq!(
            skip("portal (registry").as_deref(),
            Some("SKIPPED — ops/pins/fleet-pins.yaml declares portal absent on zagros_hosts")
        );
        assert_eq!(skip("onboarding intake").as_deref(), Some("SKIPPED — ops/pins/fleet-pins.yaml declares portal absent on zagros_hosts, and the intake forwards to that portal"));
        assert_eq!(
            skip("onboard-runner").as_deref(),
            Some(
                "SKIPPED — ops/pins/fleet-pins.yaml declares onboard-runner absent on zagros_hosts"
            )
        );
        assert_eq!(
            skip("grant-keyd").as_deref(),
            Some("SKIPPED — ops/pins/fleet-pins.yaml declares grant-keyd absent on zagros_hosts")
        );
        // A member of the same goatnet that declares nothing absent keeps every row.
        let mut other = test_site(false);
        other.group = "alpha_hosts".into();
        let oev = plan(tree.path(), &other, &o, "RESUME");
        for play in plays {
            assert!(ran(&oev, play), "{play} at a site that runs it");
        }
        // A goatlite's sidecar (ops/pins/lite-pins.yaml, rendered) marks a
        // component with no fleet value absent although its group_vars pin the
        // image and phase 12 deploys it: that is not a deviation the site
        // declared, so the row stays.
        std::fs::write(pins.join("lite-pins.yaml"), "goatnets:\n  meadow:\n    members: [meadow_hosts]\ncomponents:\n  grant-keyd:\n    deviations:\n      meadow:\n        absent: true\n").unwrap();
        let mut lite = test_site(false);
        lite.group = "meadow_hosts".into();
        assert!(
            ran(
                &plan(tree.path(), &lite, &o, "RESUME"),
                "grant-keyd-deploy.yml"
            ),
            "grant-keyd at a goatlite"
        );
    }

    /// A joining internet site shares its founder's relay fleet (ADR 1085): it
    /// connects to the founder's relays from the founder's relay inventory,
    /// takes its certificate on the token its own group_vars declare (the
    /// founder's zone token), and plans no relay tier, no relay renewal proof
    /// and no relay inventory of its own. A founder keeps all of them.
    #[test]
    fn a_joining_internet_site_uses_its_founders_relays_and_plans_none_of_its_own() {
        let o = dry_run_options(1, 14);
        let mut j = test_site(true);
        j.profile = "internet".into();
        j.mesh_dns = Some(test_mesh_dns());
        let lines = phase_lines(&j, &o);
        assert!(
            !lines
                .iter()
                .any(|l| l.2.contains("hosts-zagros.ini") || l.2.contains("terraform-zagros")),
            "a joiner's plan reads a relay inventory of its own"
        );
        assert!(
            !lines
                .iter()
                .any(|l| l.2.contains("CLOUDFLARE_API_TOKEN_ZAGROS")),
            "a joiner's plan reads a Cloudflare token of its own"
        );
        assert!(
            !lines.iter().any(|l| l.1.contains("relay tier")),
            "a joiner's plan deploys relays"
        );
        assert!(
            !plan(&repo_root(), &j, &o, "RESUME")
                .iter()
                .any(|e| matches!(e, Event::RenewalStart { .. } | Event::RenewalJoin { .. })),
            "a joiner proves a relay renewal it does not own"
        );
        let gen = lines
            .iter()
            .position(|l| {
                l.0 == 5
                    && l.2.ends_with(
                        "ops/ansible/inventory/generate-relays.sh' alpha terraform-alpha",
                    )
            })
            .expect("phase 5 generates the founder's relay inventory");
        let connect = lines
            .iter()
            .position(|l| l.0 == 5 && l.1.contains("relay-connect"))
            .expect("phase 5 relay-connect");
        assert!(
            gen < connect,
            "the founder's relay inventory comes before the relay connection"
        );
        assert!(
            lines[connect].2.contains(" -i inventory/hosts-alpha.ini ")
                && lines[connect]
                    .2
                    .contains("-e rathole_client_target=zagros_hosts"),
            "{}",
            lines[connect].2
        );
        let tls_row = lines
            .iter()
            .find(|l| l.0 == 7 && l.1.contains("public TLS certificate"))
            .expect("phase 7 TLS row");
        assert!(
            tls_row
                .2
                .ends_with("traefik-acme.yml -e target=zagros_hosts"),
            "the TLS row passes no token of the joiner's own"
        );
        assert!(
            lines
                .iter()
                .any(|l| l.0 == 7 && l.2.contains("relay-ingress-add-site.yml")),
            "the joiner is still wired into the founder's relay ingress"
        );
        // A founder keeps its own relays.
        let mut f = test_site(false);
        f.profile = "internet".into();
        let fl = phase_lines(&f, &o);
        assert!(fl
            .iter()
            .any(|l| l.0 == 5 && l.2.ends_with("generate-relays.sh' zagros terraform-zagros")));
        assert!(fl.iter().any(|l| l.0 == 5
            && l.1.contains("relay-connect")
            && l.2.contains("-i inventory/hosts-zagros.ini")));
        assert!(fl.iter().any(|l| l.0 == 7
            && l.1.contains("public TLS certificate")
            && l.2.contains("CLOUDFLARE_API_TOKEN_ZAGROS")));
        assert!(fl.iter().any(|l| l.0 == 7 && l.1.contains("relay tier")));
    }

    /// A joiner's pass 2 runs the generic site-seed-from-peer.yml when the site
    /// keeps no <site>-seed-from-peer.yml of its own, and the site's own play
    /// when it does.
    /// A site's own copy of the seed play is checked against the generic play
    /// it was derived from, right before phase 6 runs it (GB-362,
    /// ops/scripts/check-site-play-current.py). A site that keeps no copy gets
    /// no such step, so its plan is unchanged.
    #[test]
    fn a_site_copy_of_the_seed_play_is_checked_before_it_runs() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let none = phase_lines(&test_site(true), &o);
        assert!(
            !none
                .iter()
                .any(|l| l.2.contains("check-site-play-current.py")),
            "no copy, no check"
        );
        let t = crate::testdir::path("gb-site-play-gate-");
        std::fs::create_dir_all(t.join("ops/ansible")).unwrap();
        std::fs::write(t.join("ops/ansible/zagros-seed-from-peer.yml"), "---\n").unwrap();
        let phases: Vec<Phase> = plan(&t, &test_site(true), &o, "RESUME")
            .into_iter()
            .filter_map(|e| match e {
                Event::Phase(p) => Some(p),
                _ => None,
            })
            .collect();
        let _ = std::fs::remove_dir_all(&t);
        let gate = phases
            .iter()
            .position(|p| p.cmd.contains("check-site-play-current.py"))
            .expect("a check of the site's copy");
        let seed = phases
            .iter()
            .position(|p| p.label.starts_with("[joiner] seed-from-peer"))
            .unwrap();
        assert_eq!(gate + 1, seed, "the check runs right before the seed");
        assert_eq!((phases[gate].n, phases[gate].kind), (6, "GATE"));
        assert!(
            phases[gate]
                .cmd
                .ends_with("check-site-play-current.py' --repo '/r' zagros seed-from-peer.yml"),
            "{}",
            phases[gate].cmd
        );
        assert!(
            phases[seed].cmd.contains(" zagros-seed-from-peer.yml "),
            "{}",
            phases[seed].cmd
        );
    }

    #[test]
    fn joiner_seed_falls_back_to_the_generic_play() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let j = phase_lines(&test_site(true), &o);
        let seed: Vec<&(u32, String, String)> = j
            .iter()
            .filter(|l| l.1.starts_with("[joiner] seed-from-peer"))
            .collect();
        assert_eq!(seed.len(), 1, "{seed:?}");
        assert_eq!(seed[0].0, 6);
        assert!(
            seed[0]
                .2
                .contains(" site-seed-from-peer.yml -e site_id=zagros"),
            "{}",
            seed[0].2
        );
        assert!(
            !seed[0].2.contains("missing "),
            "no refusal for an absent per-site play: {}",
            seed[0].2
        );
        let f = phase_lines(&test_site(false), &o);
        assert!(
            !f.iter().any(|l| l.2.contains("seed-from-peer")),
            "a founder never seeds"
        );
        let t = crate::testdir::path("gb-seed-play-");
        std::fs::create_dir_all(t.join("ops/ansible")).unwrap();
        assert_eq!(
            site_play(&t, "zagros", "seed-from-peer.yml"),
            "site-seed-from-peer.yml"
        );
        std::fs::write(t.join("ops/ansible/zagros-seed-from-peer.yml"), "---\n").unwrap();
        assert_eq!(
            site_play(&t, "zagros", "seed-from-peer.yml"),
            "zagros-seed-from-peer.yml"
        );
        assert_eq!(
            bootstrap_play(&t, "zagros"),
            "site-bootstrap-for.yml -e bootstrap_site=zagros"
        );
        std::fs::write(t.join("ops/ansible/zagros-bootstrap.yml"), "---\n").unwrap();
        assert_eq!(bootstrap_play(&t, "zagros"), "zagros-bootstrap.yml");
        let _ = std::fs::remove_dir_all(&t);
    }

    /// A joiner's standup turns signal federation on as join-node phase 13
    /// does (signal-federation-pair.md): the same rows, built by the same
    /// function, in phase 9 before the data router, with the gate first and
    /// the delivery proof last. A founder runs none. A joiner that declares
    /// it off gets the gate and a SKIP line, and no transport step.
    #[test]
    fn a_joiners_standup_turns_signal_federation_on_before_its_router() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let s = test_site(true);
        let j = phase_lines(&s, &o);
        let fed: Vec<&(u32, String, String)> = j
            .iter()
            .filter(|l| l.1.starts_with("[signal federation]"))
            .collect();
        let gv = repo_root().join("ops/ansible/group_vars/zagros_hosts/vars.yml");
        let (want, on) = crate::joinnode::signal_federation_rows(
            &repo_root(),
            "/r",
            &gv,
            "zagros",
            "alpha",
            "PRE",
            "INV",
        );
        assert!(on);
        assert_eq!(
            fed.iter()
                .map(|l| (l.1.clone(), l.2.clone()))
                .collect::<Vec<_>>(),
            want.iter()
                .map(|(_, l, c)| (l.clone(), c.clone()))
                .collect::<Vec<_>>(),
            "the rows are join-node's, unchanged"
        );
        assert!(fed.iter().all(|l| l.0 == 9), "{fed:?}");
        assert!(
            fed[0].2.contains(
                "signal-federation-check.py' zagros --peer alpha --resolve --require-env"
            ),
            "{}",
            fed[0].2
        );
        assert!(fed.last().unwrap().2.contains("signal-federation-verify.yml -e federation_site=zagros -e federation_peer_site=alpha"), "{}", fed.last().unwrap().2);
        let at = |needle: &str| j.iter().position(|l| l.2.contains(needle)).unwrap();
        assert!(
            at("signal-federation-verify.yml") < at("zenoh-deploy.yml"),
            "before the data router"
        );
        assert!(
            at("spock-mesh-wire.yml --limit zagros_hosts") < at("signal-federation-check.py"),
            "after the joiner's second Spock wiring"
        );
        // A founder runs no federation step of a joiner's.
        assert!(!phase_lines(&test_site(false), &o)
            .iter()
            .any(|l| l.2.contains("signal-federation")));
        // Declared off: the gate, then a SKIP line, and nothing converges.
        let tree = tempfile::tempdir().unwrap();
        let gvd = tree.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvd).unwrap();
        std::fs::write(gvd.join("vars.yml"), "goatnet_founder: false\njoin_founder_site: alpha\nsignal_federation_absent_reason: one node holds every peer\n").unwrap();
        let off: Vec<(u32, &'static str, String)> = plan(tree.path(), &s, &o, "RESUME")
            .into_iter()
            .filter_map(|e| match e {
                Event::Phase(p) if p.label.starts_with("[signal federation]") => {
                    Some((p.n, p.kind, p.cmd))
                }
                _ => None,
            })
            .collect();
        assert_eq!(
            off.iter().map(|l| l.1).collect::<Vec<_>>(),
            vec!["GATE", "SKIP"],
            "{off:?}"
        );
        assert!(!off
            .iter()
            .any(|l| l.2.contains("signal-federation-transport.yml")));
    }

    /// goatcore deploys no Forgejo: an obs host on a goatnet that declares no
    /// pub/sub state forge gets the bot mint as a SKIPPED line, not a step that
    /// stops the run; a goatnet that declares one gets the mint, stop and all.
    #[test]
    fn the_forgejo_bot_mint_skips_when_no_forge_is_declared() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(false);
        s.obs = true;
        s.obs_group = "zagros_obs_hosts".into();
        let tree = tempfile::tempdir().unwrap();
        let mint = |ev: &[Event]| -> (bool, bool) {
            let skip = ev.iter().any(|e| matches!(e, Event::Skip { n: 12, label, .. } if label.starts_with("mint the pubsub-state mirror bot")));
            let step = ev.iter().any(|e| matches!(e, Event::Phase(p) if p.n == 12 && p.stop_after && p.label.starts_with("mint the pubsub-state mirror bot")));
            (skip, step)
        };
        assert_eq!(mint(&plan(tree.path(), &s, &o, "RESUME")), (true, false));
        let gv = tree.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(gv.join("pubsub-state.yml"), "---\n").unwrap();
        assert_eq!(mint(&plan(tree.path(), &s, &o, "RESUME")), (false, true));
    }

    /// The image pull starts after phase 2 and is joined before phase 5, and only
    /// when phase 5 is in the run's range.
    #[test]
    fn the_image_pull_runs_between_phase_2_and_phase_5() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let at = |ev: &[Event]| -> Vec<String> {
            ev.iter()
                .map(|e| match e {
                    Event::Phase(p) => format!("{}", p.n),
                    Event::PullStart { .. } => "pull".into(),
                    Event::PullJoin { at } => format!("join{at}"),
                    _ => "other".into(),
                })
                .collect()
        };
        let ev = plan(&repo_root(), &test_site(false), &o, "RESUME");
        let seq = at(&ev);
        let start = seq.iter().position(|x| x == "pull").unwrap();
        let join = seq.iter().position(|x| x == "join5").unwrap();
        assert_eq!(seq[start - 1], "2", "{seq:?}");
        assert_eq!(seq[join + 1], "5", "{seq:?}");
        assert!(
            seq[start + 1..join].iter().all(|x| x == "3" || x == "4"),
            "{seq:?}"
        );
        let Event::PullStart { cmd, log, .. } = &ev
            .iter()
            .find(|e| matches!(e, Event::PullStart { .. }))
            .unwrap()
        else {
            unreachable!()
        };
        assert!(
            cmd.ends_with("standup-image-pull.yml -e target=zagros_hosts"),
            "{cmd}"
        );
        assert_eq!(log, "/s/standup-zagros-images.log");
        for (from, to) in [(6, 14), (1, 4)] {
            let seq = at(&plan(
                &repo_root(),
                &test_site(false),
                &Options { from, to, ..o },
                "RESUME",
            ));
            assert!(
                !seq.iter().any(|x| x == "pull" || x == "join5"),
                "--from {from} --to {to}: {seq:?}"
            );
        }
    }

    /// The relay's unattended-renewal proof (`certbot renew --dry-run`, a full
    /// ACME round trip) runs beside phases 8 to 12 on an internet site: phase
    /// 7's relay tier is told to leave it, it starts right after that step
    /// (relay-renewal-proof.yml, the same inventory), and it is joined before
    /// phase 13, so its result still holds the run before acceptance. A run
    /// that does not reach phase 13 keeps the proof inside the relay tier.
    /// The script runs the same rows.
    #[test]
    fn the_relay_renewal_proof_runs_beside_phases_8_to_12_and_joins_before_13() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: true,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(false);
        s.profile = "internet".into();
        let tag = |e: &Event| -> String {
            let d = format!("{e:?}");
            match e {
                Event::Phase(p) if p.label.starts_with("[internet] relay tier") => "relay".into(),
                Event::Phase(p) => format!("{}", p.n),
                _ if d.contains("relay-renewal-proof.yml") => "renewal".into(),
                _ if d.starts_with("RenewalJoin") => "join".into(),
                _ => "other".into(),
            }
        };
        let ev = plan(&repo_root(), &s, &o, "RESUME");
        let seq: Vec<String> = ev.iter().map(tag).collect();
        let relay = seq
            .iter()
            .position(|x| x == "relay")
            .unwrap_or_else(|| panic!("{seq:?}"));
        let start = seq
            .iter()
            .position(|x| x == "renewal")
            .unwrap_or_else(|| panic!("no renewal proof beside the phases: {seq:?}"));
        let join = seq
            .iter()
            .position(|x| x == "join")
            .unwrap_or_else(|| panic!("the renewal proof is never joined: {seq:?}"));
        assert_eq!(start, relay + 1, "{seq:?}");
        assert_eq!(
            seq[join + 1..]
                .iter()
                .find(|x| x.parse::<u32>().is_ok())
                .map(String::as_str),
            Some("13"),
            "joined before phase 13: {seq:?}"
        );
        assert!(
            seq[start + 1..join]
                .iter()
                .all(|x| x.parse::<u32>().is_ok_and(|n| (7..=12).contains(&n)) || x == "other"),
            "{seq:?}"
        );
        let relay_cmd = match &ev[relay] {
            Event::Phase(p) => p.cmd.clone(),
            _ => unreachable!(),
        };
        assert!(
            relay_cmd.contains("goat-relay-colocated.yml")
                && relay_cmd.contains("-e relay_renewal_proof_later=true"),
            "{relay_cmd}"
        );
        let proof = format!("{:?}", ev[start]);
        assert!(proof.contains("-i inventory/hosts-zagros.ini relay-renewal-proof.yml -e goat_relay_le_http01=true"), "the proof covers an HTTP-01 relay too: {proof}");
        assert!(
            proof.contains("/s/standup-zagros-relay-renewal.log"),
            "{proof}"
        );

        // A run that stops before acceptance proves renewal inside the relay tier, as before.
        let short = plan(&repo_root(), &s, &Options { to: 12, ..o }, "RESUME");
        assert!(
            !short.iter().any(|e| {
                let t = tag(e);
                t == "renewal" || t == "join"
            }),
            "--to 12"
        );
        let relay_short = short
            .iter()
            .find_map(|e| match e {
                Event::Phase(p) if p.label.starts_with("[internet] relay tier") => {
                    Some(p.cmd.clone())
                }
                _ => None,
            })
            .unwrap();
        assert!(
            !relay_short.contains("relay_renewal_proof_later"),
            "{relay_short}"
        );
        // A resume past phase 7 that reaches acceptance proves renewal again, from
        // its first step: a run stopped in phases 8 to 12 took its proof with it.
        for from in [8, 9, 12] {
            let seq: Vec<String> = plan(&repo_root(), &s, &Options { from, ..o }, "RESUME")
                .iter()
                .map(tag)
                .collect();
            assert!(
                seq.contains(&"renewal".to_string()) && seq.contains(&"join".to_string()),
                "--from {from}: {seq:?}"
            );
        }
        let at13: Vec<String> = plan(&repo_root(), &s, &Options { from: 13, ..o }, "RESUME")
            .iter()
            .map(tag)
            .collect();
        assert!(
            !at13.iter().any(|x| x == "renewal" || x == "join"),
            "--from 13 runs acceptance alone: {at13:?}"
        );
        // A LAN site has no relay tier and no proof.
        let lan = plan(&repo_root(), &test_site(false), &o, "RESUME");
        assert!(!lan.iter().any(|e| tag(e) == "renewal"));

        // The plays: the relay tier skips the dry-run when told to; the proof play runs it.
        let relay_play =
            std::fs::read_to_string(repo_root().join("ops/ansible/goat-relay-deploy.yml")).unwrap();
        let task = relay_play
            .split("- name: LE — prove unattended renewal actually works (certbot --dry-run)")
            .nth(1)
            .unwrap()
            .split("- name:")
            .next()
            .unwrap();
        assert!(
            task.contains("not (relay_renewal_proof_later | default(false) | bool)"),
            "{task}"
        );
        assert!(
            task.contains("- goat_relay_le_mode | length > 0"),
            "the inline dry run covers HTTP-01 too: {task}"
        );
        let proof_play =
            std::fs::read_to_string(repo_root().join("ops/ansible/relay-renewal-proof.yml"))
                .unwrap();
        assert!(
            proof_play.contains("hosts: relay_servers")
                && proof_play
                    .contains("[certbot, renew, --dry-run, --non-interactive, --cert-name"),
            "{proof_play}"
        ); // oss-allow: shared relay inventory group name, as main relay-server.yml:31

        // The script avenue: the same start after the relay tier and the same join.
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        assert!(
            sh.contains("relay-renewal-proof.yml -e goat_relay_le_http01=true")
                && sh.contains("relay_renewal_proof_later=true")
                && sh.contains("renewal_join 13"),
            "the script runs the same rows"
        );
    }

    /// Phase 7 deploys the relay tier through goat-relay
    /// (goat-relay-colocated.yml), never the NetBird relay play
    /// relay-server.yml, which installs no certbot deploy hook: its relay kept
    /// serving the certificate it started with after certbot renewed the file,
    /// and every relay failed when that certificate expired. The hosts are the
    /// relay inventory's, named goat_relay_hosts by the site's alias, which
    /// the step before writes when the overlay has none, keeps when it has
    /// one, and refuses to write over a goat_relay_hosts group the inventory
    /// declares itself. The script avenue runs the same commands.
    #[test]
    fn phase_7_deploys_the_relay_through_goat_relay() {
        let o = Options {
            ack: "",
            env: "e",
            site: "zagros",
            profile: None,
            from: 7,
            to: 7,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let mut s = test_site(false);
        s.profile = "internet".into();
        let ev = plan(&repo_root(), &s, &o, "RESUME");
        let rows: Vec<&Phase> = ev
            .iter()
            .filter_map(|e| match e {
                Event::Phase(p) if p.n == 7 => Some(p),
                _ => None,
            })
            .collect();
        let i = rows
            .iter()
            .position(|p| p.label.starts_with("[internet] relay tier"))
            .unwrap_or_else(|| panic!("{rows:?}"));
        let relay = &rows[i].cmd;
        assert!(!relay.contains("relay-server.yml"), "{relay}");
        for want in [
            "-i inventory/hosts-zagros.ini -i inventory/zagros-goat-relay-alias.ini goat-relay-colocated.yml",
            "--skip-tags archive_load -e target=goat_relay_hosts -e deploy_coturn=true",
            // A relay with no DNS-01 declared takes its certificate by HTTP-01,
            // as relay-server.yml issued it, never the self-signed one clients reject.
            "-e goat_relay_le_http01=true",
            "-e 'relay_secret={{ lookup(\"env\", \"ZAGROS_RELAY_SECRET\") }}'",
            "-e 'cloudflare_api_token={{ lookup(\"env\", \"CLOUDFLARE_API_TOKEN_ZAGROS\") }}'",
        ] {
            assert!(relay.contains(want), "{want}: {relay}");
        }
        let alias = rows[i - 1];
        assert!(
            alias.kind == "T"
                && alias
                    .label
                    .contains("inventory/zagros-goat-relay-alias.ini"),
            "{alias:?}"
        );

        assert!(
            alias
                .cmd
                .ends_with("/ops/scripts/standup-relay-alias.sh' zagros"),
            "{}",
            alias.cmd
        );

        // The alias script, run in a scratch tree: written, kept, refused. The
        // relay inventory's group is the one relay-server.yml targets.
        let d = tempfile::tempdir().unwrap();
        let group =
            std::fs::read_to_string(repo_root().join("ops/ansible/relay-renewal-proof.yml"))
                .unwrap()
                .lines()
                .find_map(|l| {
                    l.trim()
                        .strip_prefix("hosts: ")
                        .map(|g| g.split_whitespace().next().unwrap().to_string())
                })
                .unwrap();
        std::fs::create_dir_all(d.path().join("ops/scripts")).unwrap();
        std::fs::create_dir_all(d.path().join("ops/ansible/inventory")).unwrap();
        std::fs::copy(
            repo_root().join("ops/scripts/standup-relay-alias.sh"),
            d.path().join("ops/scripts/standup-relay-alias.sh"),
        )
        .unwrap();
        let run = || {
            crate::runner::Cmd::new("bash")
                .args([
                    d.path()
                        .join("ops/scripts/standup-relay-alias.sh")
                        .to_str()
                        .unwrap(),
                    "zagros",
                ])
                .output()
                .unwrap()
        };
        let inv = d.path().join("ops/ansible/inventory");
        std::fs::write(
            inv.join("hosts-zagros.ini"),
            format!("[{group}]\nrelay-a ansible_host=192.0.2.7\n"),
        )
        .unwrap();
        let out = run();
        assert!(out.status.success(), "{out:?}");
        let written = inv.join("zagros-goat-relay-alias.ini");
        assert_eq!(
            std::fs::read_to_string(&written).unwrap(),
            format!("[goat_relay_hosts:children]\n{group}\n")
        );
        std::fs::write(&written, "[goat_relay_hosts:children]\n# kept\n").unwrap();
        assert!(run().status.success());
        assert!(
            std::fs::read_to_string(&written)
                .unwrap()
                .ends_with("# kept\n"),
            "an overlay's own alias is kept"
        );
        std::fs::remove_file(&written).unwrap();
        std::fs::write(
            inv.join("hosts-zagros.ini"),
            format!("[{group}]\nrelay-a\n[goat_relay_hosts]\ngoat-relay-a\n"),
        )
        .unwrap();
        let out = run();
        assert!(!out.status.success() && !written.exists(), "{out:?}");
        assert!(
            String::from_utf8_lossy(&out.stderr)
                .contains("declares its own [goat_relay_hosts] group"),
            "{out:?}"
        );

        // The script avenue: the same two commands, the legacy play gone.
        let sh = std::fs::read_to_string(repo_root().join("ops/scripts/goat-standup.sh")).unwrap();
        assert!(sh.contains("goat-relay-colocated.yml --skip-tags archive_load -e target=goat_relay_hosts -e deploy_coturn=true -e goat_relay_le_http01=true"), "the script runs goat-relay");
        assert!(
            sh.contains("/ops/scripts/standup-relay-alias.sh' $SITE"),
            "the script writes the alias with the same script"
        );
        assert!(
            !sh.lines()
                .any(|l| !l.trim_start().starts_with('#') && l.contains("relay-server.yml")),
            "the script runs no relay-server.yml"
        );
    }

    /// The site shapes the plan branches on: a LAN and an internet founder, each
    /// with an obs host; a LAN and an internet joiner; a goatlite; and an
    /// obs-only run.
    /// ADR 1274: phase 11 is the run's own step only on a site that declares
    /// goatnet_founder: true, under a posture that keeps a store copy; there it
    /// mints, checks the token, and installs the admin reconcile, with no
    /// MANUAL step. Everywhere else the person's step stays.
    #[test]
    fn phase_11_mints_only_on_a_declared_founder_with_a_store_copy() {
        let t = tempfile::tempdir().unwrap();
        let gv = t.path().join("vars.yml");
        for (text, store, want) in [
            ("goatnet_founder: true\n", "env-file", true),
            ("goatnet_founder: true\n", "sops", true),
            ("goatnet_founder: true\n", "git-crypt", true),
            ("goatnet_founder: true\n", "1password", true),
            ("goatnet_founder: true\n", "openbao", false),
            ("goatnet_founder: true\n", "vaultwarden", false),
            ("goatnet_founder: true\n", "custom", false),
            ("goatnet_founder: true\n", "env", false),
            ("site_id: zagros\n", "env-file", false),
            ("goatnet_founder: false\n", "env-file", false),
        ] {
            std::fs::write(&gv, text).unwrap();
            assert_eq!(
                phase11_mints(declares_founder(&gv, false), store),
                want,
                "{text:?} under {store}"
            );
            // A goatlite whose group_vars exist reads them like any site.
            assert_eq!(
                phase11_mints(declares_founder(&gv, true), store),
                want,
                "lite: {text:?} under {store}"
            );
        }
        // A goatlite before phase 1 renders its group_vars: the render declares it
        // the founder, so the plan made before phase 1 mints under a store copy.
        let unrendered = t.path().join("absent/vars.yml");
        assert!(
            declares_founder(&unrendered, true),
            "a goatlite's render writes goatnet_founder: true"
        );
        assert!(
            !declares_founder(&unrendered, false),
            "a site that is not lite has no founder declaration until one is written"
        );
        assert!(phase11_mints(
            declares_founder(&unrendered, true),
            "env-file"
        ));
        assert!(!phase11_mints(
            declares_founder(&unrendered, true),
            "openbao"
        ));
        let o = Options {
            ack: "",
            env: "dev",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: false,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for profile in ["lan", "internet"] {
            let mut s = test_site(false);
            s.profile = profile.into();
            s.phase11_mint = true;
            let ph: Vec<Phase> = plan(&repo_root(), &s, &o, "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p),
                    _ => None,
                })
                .collect();
            let p11: Vec<&Phase> = ph.iter().filter(|p| p.n == 11).collect();
            assert_eq!(
                p11.iter().map(|p| p.kind).collect::<Vec<_>>(),
                ["T", "GATE"],
                "{profile}"
            );
            assert!(p11[0].cmd.contains(&format!("ops/scripts/standup-bootstrap-token.py' zagros --group zagros_hosts --profile {profile} --resume 'RESUME --from 12' --owner ")), "{}", p11[0].cmd);
            assert!(p11[1].cmd.contains("netbird-service-identities.py' zagros --group zagros_hosts --live --only netbird-infra"), "{}", p11[1].cmd);
            assert!(
                ph.iter().any(|p| p.n == 12
                    && p.kind == "A"
                    && p.cmd
                        .contains("netbird-admin-reconcile.yml -e target=zagros_hosts")),
                "{profile}"
            );
            s.phase11_mint = false;
            let ph: Vec<Phase> = plan(&repo_root(), &s, &o, "RESUME")
                .into_iter()
                .filter_map(|e| match e {
                    Event::Phase(p) => Some(p),
                    _ => None,
                })
                .collect();
            assert!(
                ph.iter().any(|p| p.n == 11 && p.kind == "MANUAL"),
                "{profile}: the person's step stays"
            );
            assert!(
                !ph.iter()
                    .any(|p| p.cmd.contains("standup-bootstrap-token.py")
                        || p.cmd.contains("netbird-admin-reconcile.yml")),
                "{profile}"
            );
        }
    }

    fn catalog_shapes() -> Vec<(&'static str, Site, bool)> {
        let obs = |mut s: Site| {
            s.obs = true;
            s.obs_group = "zagros_obs_hosts".into();
            s
        };
        // A joining internet site always has mesh DNS values: read_site
        // derives them, or refuses the site (GB-280).
        // A declared founder under a posture that keeps a store copy
        // (ADR 1274): phase 11 is the run's own step.
        let minted = |mut s: Site| {
            s.phase11_mint = true;
            s
        };
        let internet = |mut s: Site| {
            s.profile = "internet".into();
            if s.joiner {
                s.mesh_dns = Some(test_mesh_dns());
            }
            s
        };
        vec![
            ("lan founder", obs(test_site(false)), false),
            ("internet founder", obs(internet(test_site(false))), false),
            ("lan joiner", test_site(true), false),
            ("internet joiner", internet(test_site(true)), false),
            ("goatlite", lan_site(true, false), false),
            ("obs only", obs(test_site(false)), true),
            (
                "lan founder, phase 11 minted",
                minted(test_site(false)),
                false,
            ),
            (
                "internet founder, phase 11 minted",
                minted(internet(test_site(false))),
                false,
            ),
            (
                "goatlite, phase 11 minted",
                minted(lan_site(true, false)),
                false,
            ),
        ]
    }

    /// Standup passes secrets through the environment, not the command line:
    /// for every site shape the plan branches on (a goatlite included), no
    /// planned line expands a secret-class variable's value into a command's
    /// arguments (crate::argv_secrets), and the plays read the Postgres password
    /// themselves.
    #[test]
    fn no_site_shape_puts_a_secret_value_on_a_command_line() {
        let spec = crate::argv_secrets::spec_suffixes(
            &std::fs::read_to_string(repo_root().join("ops/scripts/newsite-secrets.sh")).unwrap(),
        );
        for (shape, s, obs_only) in catalog_shapes() {
            let o = Options {
                ack: "",
                env: "dev",
                site: "zagros",
                profile: None,
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            let ev = plan(&repo_root(), &s, &o, "RESUME");
            let mut lines: Vec<&str> = Vec::new();
            for e in &ev {
                match e {
                    Event::Phase(p) => lines.push(&p.cmd),
                    Event::LegStart { cmd, .. } | Event::PullStart { cmd, .. } => lines.push(cmd),
                    _ => {}
                }
            }
            for l in &lines {
                let on = crate::argv_secrets::secret_values_on_argv(l, &spec);
                assert!(on.is_empty(), "{shape}: {on:?} on the command line of: {l}");
            }
            if !obs_only {
                let pg = format!("lookup(\"env\", \"{}_PG_PASS\")", s.upper);
                assert!(
                    lines.iter().any(|l| l.contains(&pg)),
                    "{shape}: a play reads {pg}"
                );
            }
        }
    }

    /// A planned step's catalog key, as its dry-run banner names it: a phase by
    /// its number, every other step by the words of its banner
    /// (tests/legibility.rs, `step_id`, reads the printed banners the same way).
    fn catalog_key(e: &Event) -> Option<String> {
        Some(match e {
            Event::Phase(p) => p.n.to_string(),
            Event::Skip { n, .. } => n.to_string(),
            Event::LegStart { leg, .. } => format!("observability-leg-{leg}"),
            Event::LegJoin { leg, at } => format!("join-observability-leg-{leg}-before-phase-{at}"),
            Event::PullStart { .. } => "image-pull".to_string(),
            Event::PullJoin { at } => format!("join-the-image-pull-before-phase-{at}"),
            Event::RenewalStart { .. } => "relay-renewal-proof".to_string(),
            Event::RenewalJoin { at } => format!("join-the-relay-renewal-proof-before-phase-{at}"),
        })
    }

    /// The scripts and plays an entry's `runs` names: each comma-separated part's
    /// first word, by its file name.
    fn runs_names(runs: &str) -> Vec<String> {
        runs.split(", ")
            .filter_map(|part| part.split_whitespace().next())
            .filter(|w| {
                w.contains('/') || w.ends_with(".yml") || w.ends_with(".py") || w.ends_with(".sh")
            })
            .map(|w| w.rsplit('/').next().unwrap_or(w).to_string())
            .collect()
    }

    /// The scripts and plays a planned command runs: every `*.yml`, `*.py` and
    /// `*.sh` word it names, by file name, except the group_vars files a step
    /// only reads (`group_vars/<g>/pubsub-state.yml`).
    fn command_runs(cmd: &str) -> std::collections::BTreeSet<String> {
        let re = regex::Regex::new(r"[A-Za-z0-9_./-]+\.(?:yml|py|sh)\b").unwrap();
        re.find_iter(cmd)
            .map(|m| m.as_str())
            .filter(|w| !w.contains("group_vars/"))
            .map(|w| w.rsplit('/').next().unwrap_or(w).to_string())
            .collect()
    }

    /// The phase catalog (ops/phases/catalog.yaml) describes standup as its plan
    /// is: every step any site shape plans has an entry, and every entry is a step
    /// some shape plans; a phase's `kind` is the kinds of its steps; and its
    /// `runs` names exactly the scripts and plays its steps run (each one in a
    /// planned command, or, for a step only a declared node plans, named by this
    /// file).
    #[test]
    /// The phase catalog describes teardown's steps (gate row F4): teardown
    /// walks the standup's applied phases in reverse, a phase for each [A]
    /// step and an observability leg as the phase it starts with (host 2,
    /// stack 9), as `teardown` selects them. For every site shape, the
    /// catalog's teardown entries are exactly those phase numbers, and each
    /// entry's `runs` names only plays teardown starts.
    fn the_phase_catalog_describes_teardowns_steps() {
        let mut walked: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
        for (_, s, obs_only) in catalog_shapes() {
            let o = Options {
                ack: "",
                env: "dev",
                site: "zagros",
                profile: None,
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            for e in plan(&repo_root(), &s, &o, "RESUME") {
                match e {
                    Event::Phase(p) if p.kind == "A" => {
                        walked.insert(p.n.to_string());
                    }
                    Event::LegStart { leg, .. } => {
                        walked.insert(if leg == "stack" { "9" } else { "2" }.to_string());
                    }
                    _ => {}
                }
            }
        }
        let entries = goat_errors::phases::phases().of("teardown");
        let keys: std::collections::BTreeSet<String> =
            entries.iter().map(|e| e.phase.to_string()).collect();
        assert_eq!(
            keys, walked,
            "the catalog's teardown entries are the phases teardown walks"
        );
        let decls =
            std::fs::read_to_string(repo_root().join("ops/goatbuilder/teardown.yaml")).unwrap();
        let code = [standup_source().as_str(), decls.as_str()].concat();
        for e in &entries {
            for w in e.runs.split([',', ';', ' ']).filter(|w| w.contains('/')) {
                let name = w.trim_matches(|c: char| {
                    !c.is_ascii_alphanumeric() && c != '.' && c != '-' && c != '_' && c != '/'
                });
                let name = name.rsplit('/').next().unwrap_or(name);
                assert!(
                    code.contains(name),
                    "teardown phase {}: `runs` names {w}, which teardown does not start",
                    e.phase
                );
            }
        }
    }

    #[test]
    fn the_phase_catalog_describes_standups_plan() {
        let cat = goat_errors::phases::phases();
        let entries = cat.of("standup");
        let mut planned: BTreeMap<String, (std::collections::BTreeSet<String>, Vec<String>)> =
            BTreeMap::new();
        for (_, s, obs_only) in catalog_shapes() {
            let o = Options {
                ack: "",
                env: "dev",
                site: "zagros",
                profile: None,
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            for e in plan(&repo_root(), &s, &o, "RESUME") {
                let key = catalog_key(&e).unwrap();
                let slot = planned.entry(key).or_default();
                match &e {
                    Event::Phase(p) => {
                        slot.0.insert(p.kind.to_string());
                        if p.kind != "MANUAL" {
                            slot.1.push(p.cmd.clone());
                        }
                    }
                    Event::Skip { kind, .. } => {
                        slot.0.insert(kind.to_string());
                    }
                    Event::LegStart { cmd, .. }
                    | Event::PullStart { cmd, .. }
                    | Event::RenewalStart { cmd, .. } => slot.1.push(cmd.clone()),
                    Event::LegJoin { .. } | Event::PullJoin { .. } | Event::RenewalJoin { .. } => {}
                }
            }
        }
        let keys: std::collections::BTreeSet<String> =
            entries.iter().map(|e| e.phase.to_string()).collect();
        let want: std::collections::BTreeSet<String> = planned.keys().cloned().collect();
        assert_eq!(
            keys, want,
            "the catalog's standup entries are the steps the plan can hold"
        );
        // A play is named here, or by a type phase 14 builds.
        let types = no_files().0;
        let typed: String = types
            .phase_14()
            .flat_map(|(t, _)| &t.phases)
            .flat_map(|e| &e.plays)
            .map(|p| format!("{} ", p.play))
            .collect();
        let source = format!("{}{typed}", standup_source());
        let mut wrong = Vec::new();
        for e in &entries {
            let key = e.phase.to_string();
            let (kinds, cmds) = &planned[&key];
            if e.phase.to_string().parse::<u32>().is_ok() {
                let said: std::collections::BTreeSet<String> =
                    e.kind.split(" + ").map(str::to_string).collect();
                if &said != kinds {
                    wrong.push(format!(
                        "phase {key}: kind `{}`, the plan's steps are {kinds:?}",
                        e.kind
                    ));
                }
            }
            let names = runs_names(&e.runs);
            for c in cmds {
                for n in command_runs(c) {
                    if !names.contains(&n) {
                        wrong.push(format!(
                            "phase {key}: a planned step runs {n}, which its `runs` does not name"
                        ));
                    }
                }
            }
            for n in &names {
                if !cmds.iter().any(|c| c.contains(n.as_str())) && !source.contains(n.as_str()) {
                    wrong.push(format!(
                        "phase {key}: `runs` names {n}, which no planned step runs"
                    ));
                }
            }
        }
        assert!(
            wrong.is_empty(),
            "the catalog does not match standup's plan:\n  {}",
            wrong.join("\n  ")
        );
    }

    /// goatlite (ADR 1213): the plan renders the config surface as the FIRST
    /// phase-1 gate, mints the CA when missing in phase 4, and pauses a LAN site
    /// at phase 11 for the bootstrap token — with these exact words, which the
    /// parity gate diffs against goat-standup.sh.
    #[test]
    fn a_goatlite_plan_renders_first_mints_the_ca_and_pauses_for_the_lan_token() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let ev = plan(
            Path::new("/r"),
            &lan_site(true, false),
            &o,
            "goatbuilder standup pasture --site pasture",
        );
        let ph = phases_of(&ev);
        assert_eq!((ph[0].n, ph[0].kind, ph[0].label.as_str()), (1, "GATE", "goatlite: render the config surface from goatlite.yaml (idempotent; an edited file is reported, never overwritten)"));
        assert_eq!(
            ph[0].cmd,
            "python3 '/r/ops/scripts/goatlite-render.py' --site pasture"
        );
        // LP-007: the env-file store is created by the run itself, after the render (it
        // needs the rendered groups) and before the first gate that loads it.
        assert_eq!(
            ph[1].cmd,
            "python3 '/r/ops/secrets/posture.py' init --if-env-file --env pasture"
        );
        assert_eq!(
            ph[2].label, "config preflight (fail-closed)",
            "the render and the store come before every other gate"
        );
        assert!(
            !ph.iter().any(|p| p.cmd.contains("goatnet-lock.py")),
            "a goatlite is one box and one operator: no lock gate"
        );
        let mint = ph.iter().find(|p| p.label == "mint leaf certs").unwrap();
        assert_eq!(
            (mint.n, mint.cmd.as_str()),
            (
                4,
                "'/r/ops/scripts/mint-site-certs.sh' pasture --mint-ca-if-missing"
            )
        );
        let login = ph
            .iter()
            .find(|p| p.n == 11)
            .expect("a LAN site without the token pauses at phase 11");
        assert_eq!(
            (login.kind, login.label.as_str()),
            (
                "MANUAL",
                "[lan] first login, admin-promote, the bootstrap NetBird token"
            )
        );
        assert_eq!(login.cmd, "handbook §'Phase 11' has the exact block; on a LAN site the dashboard is the dashboard.* name under this site's zone (site_dns_zone in group_vars/pasture_hosts/vars.yml), resolved by the host's LAN CoreDNS: point the laptop's DNS at the host or pin the names in /etc/hosts. Read the one-time password from /opt/mgmt-host/.bootstrap-passwords/a.learner@example.org.txt on the host, log in; re-run the phase-10 LAN service line ONCE (promotes you to admin — the UI 403s until then); create service user svc-pasture-netbird-infra (Team > Service Users, role admin), create its token, and store it as PASTURE_NB_API_TOKEN under the declared secrets posture (goatbuilder secrets hint PASTURE_NB_API_TOKEN says where). THEN resume: goatbuilder standup pasture --site pasture --from 12");
        // It sits where the internet branch pauses: after the phase-10 LAN surface, before phase 12.
        let i_surface = ph
            .iter()
            .position(|p| p.label.starts_with("[lan] LAN service surface"))
            .unwrap();
        let i_routes = ph
            .iter()
            .position(|p| p.label.starts_with("[lan] TLS routes"))
            .unwrap();
        let i10 = ph
            .iter()
            .position(|p| p.label == "[lan] dashboard")
            .unwrap();
        assert!(
            i_surface < i_routes && i_routes < i10,
            "the dashboard comes after DNS and its routes"
        );
        let i11 = ph.iter().position(|p| p.n == 11).unwrap();
        assert!(
            i11 == i10 + 1 && ph[i11 + 1].n == 12,
            "{:?}",
            ph.iter()
                .map(|p| (p.n, p.label.as_str()))
                .collect::<Vec<_>>()
        );
        let ns: Vec<u32> = ph.iter().map(|p| p.n).collect();
        assert!(
            ns.windows(2).all(|w| w[0] <= w[1]),
            "phases stay in order: {ns:?}"
        );
        assert!(
            !ph.iter().any(|p| p.label.starts_with("[internet]")),
            "a lite site is a LAN site"
        );
    }

    /// A joining site takes the founder's bootstrap NetBird token (ADR 1274: NetBird's
    /// users and tokens replicate from the founder, so a joiner never logs in first and
    /// never mints one). Its phase 11 asks for the founder's token only while that is
    /// not available, on either profile; a founder keeps its own phase 11.
    #[test]
    fn a_joining_site_takes_the_founders_netbird_token_and_never_logs_in_first() {
        let o = Options {
            ack: "",
            env: "zagros",
            site: "zagros",
            profile: None,
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        for profile in ["lan", "internet"] {
            let mut s = test_site(true);
            s.profile = profile.into();
            let ev = plan(Path::new("/r"), &s, &o, "RESUME");
            let p11: Vec<&Phase> = phases_of(&ev).into_iter().filter(|p| p.n == 11).collect();
            assert_eq!(p11.len(), 1, "{profile}: {p11:?}");
            assert_eq!(
                (p11[0].kind, p11[0].label.as_str()),
                ("MANUAL", "[joiner] the founder's bootstrap NetBird token"),
                "{profile}"
            );
            let cmd = &p11[0].cmd;
            assert!(
                cmd.contains("Store ALPHA_NB_API_TOKEN")
                    && cmd.ends_with("THEN resume: RESUME --from 12"),
                "{profile}: {cmd}"
            );
            assert!(
                !cmd.contains("first login")
                    && !cmd.contains("svc-")
                    && !cmd.contains("Store ZAGROS_NB_API_TOKEN"),
                "{profile}: never the founder's own steps: {cmd}"
            );
            s.nb_token_available = true;
            let ev = plan(Path::new("/r"), &s, &o, "RESUME");
            assert!(
                !phases_of(&ev).iter().any(|p| p.n == 11),
                "{profile}: the founder's token is available, so phase 11 has nothing to do"
            );
        }
        let ev = plan(Path::new("/r"), &test_site(false), &o, "RESUME");
        let founder: Vec<&Phase> = phases_of(&ev).into_iter().filter(|p| p.n == 11).collect();
        assert_eq!(founder.len(), 1);
        assert_eq!(
            founder[0].label,
            "[lan] first login, admin-promote, the bootstrap NetBird token"
        );
    }

    /// Values a site's group_vars and inventory declare (the founder a joiner
    /// joins and its group, the ACL site, the public management name, the obs
    /// host's SSH target) reach the phases' shell as one word each, as declared.
    #[test]
    fn group_vars_values_reach_the_phases_without_shell_interpolation() {
        let bad = "a$(x)`y`;z";
        let eval = |w: &str| {
            let out = Command::new("bash")
                .args(["-euo", "pipefail", "-c", &format!("printf '%s' {w}")])
                .output()
                .unwrap();
            assert!(out.status.success(), "the shell takes {w} as one word");
            String::from_utf8(out.stdout).unwrap()
        };
        let between = |c: &str, a: &str, b: &str| -> Option<String> {
            Some(c.split_once(a)?.1.split_once(b)?.0.to_string())
        };
        // A checkout with an obs host whose inventory entry carries the value too.
        let repo = crate::testdir::path("gb-gv-words-");
        for d in [
            "ops/scripts",
            "ops/ansible/inventory",
            "ops/ansible/group_vars/pasture_hosts",
        ] {
            std::fs::create_dir_all(repo.join(d)).unwrap();
        }
        let real =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/inventory-hosts.py");
        std::fs::copy(real, repo.join("ops/scripts/inventory-hosts.py")).unwrap();
        std::fs::write(
            repo.join("ops/ansible/inventory/mgmt-hosts.ini"),
            format!("[pasture_obs_hosts]\nobs-1 ansible_host=192.0.2.9 ansible_user={bad}\n"),
        )
        .unwrap();
        std::fs::write(repo.join("ops/ansible/inventory/mgmt-hosts-mesh.ini"), "").unwrap();
        std::fs::write(
            repo.join("ops/ansible/group_vars/pasture_hosts/pubsub-state.yml"),
            "pubsub_state_repo: x\n",
        )
        .unwrap();

        let mut seen = std::collections::BTreeSet::new();
        for (joiner, profile) in [(true, "internet"), (true, "lan"), (false, "lan")] {
            let mut site = lan_site(false, false);
            site.profile = profile.into();
            site.joiner = joiner;
            site.obs = true;
            site.mgmt_fqdn = bad.into();
            site.acl_site = bad.into();
            if joiner {
                site.join_founder_site = bad.into();
                site.join_founder_group = format!("{bad}_hosts");
            }
            let o = Options {
                ack: "",
                env: "pasture",
                site: "pasture",
                profile: Some(profile),
                from: 1,
                to: 14,
                skip_obs: false,
                obs_only: false,
                dry_run: true,
                parallel: false,
                graph: GraphView::Main,
                bundle: None,
                check: false,
            };
            for ph in phases_of(&plan(&repo, &site, &o, "R")) {
                let c = ph.cmd.as_str();
                let mut check = |name: &str, w: Option<String>, want: String| {
                    if let Some(w) = w {
                        assert_eq!(eval(&w), want, "{name} in {}", ph.label);
                        seen.insert(name.to_string());
                    }
                };
                check(
                    "acl --declared",
                    between(c, "netbird-policy-posture.py' ", " --declared"),
                    bad.into(),
                );
                check(
                    "acl --url",
                    between(c, "netbird-policy-posture.py' ", " --url"),
                    bad.into(),
                );
                check(
                    "--url",
                    between(c, " --url ", " --token-env"),
                    format!("https://{bad}"),
                );
                check(
                    "netbird_mgmt_url",
                    c.split_once("-e netbird_mgmt_url=")
                        .map(|x| x.1.to_string()),
                    format!("https://{bad}"),
                );
                check(
                    "--token-env",
                    c.split_once(" --token-env ").map(|x| x.1.to_string()),
                    format!("{}_NB_API_TOKEN", bad.replace('-', "_").to_uppercase()),
                );
                if joiner {
                    check(
                        "[ -n founder ]",
                        between(c, "{ [ -n ", " ] ||"),
                        if ph.label.contains("spock-mesh-wire") {
                            format!("{bad}_hosts")
                        } else {
                            bad.into()
                        },
                    );
                    check(
                        "--limit",
                        between(c, "spock-mesh-wire.yml --limit ", " -e "),
                        format!("{bad}_hosts"),
                    );
                    check(
                        "ls hosts",
                        between(c, "{ ls ", " >/dev/null"),
                        format!("inventory/hosts-{bad}.ini"),
                    );
                    // The two relay inventories are the two words before the site inventories.
                    let relay_words = c.contains("relay-ingress-add-site").then(|| {
                        c.split_once(" -i inventory/mgmt-hosts.ini")
                            .unwrap()
                            .0
                            .rsplitn(3, " -i ")
                            .map(String::from)
                            .collect::<Vec<_>>()
                    });
                    check(
                        "-i hosts",
                        relay_words.as_ref().map(|w| w[1].clone()),
                        format!("inventory/hosts-{bad}.ini"),
                    );
                    check(
                        "-i alias",
                        relay_words.as_ref().map(|w| w[0].clone()),
                        format!("inventory/{bad}-goat-relay-alias.ini"),
                    );
                    check(
                        "founder_site",
                        between(c, "-e target=goat_relay_hosts -e ", " -e join_site")
                            .filter(|_| c.contains("relay-ingress-add-site")),
                        format!("founder_site={bad}"),
                    );
                    check("relay echo", between(c, "2>&1 || { echo ", "; exit 1; }; } && ").filter(|w| w.contains("founder relay inventory")), format!("founder relay inventory inventory/hosts-{bad}.ini missing — generate it first: inventory/generate-relays.sh {bad} terraform-{bad}"));
                }
                check(
                    "obs ssh",
                    between(c, "forgejo-mint-pubsub-bot.sh' ", "      &&"),
                    format!("{bad}@192.0.2.9"),
                );
            }
        }
        let want = [
            "acl --declared",
            "acl --url",
            "--url",
            "--token-env",
            "netbird_mgmt_url",
            "[ -n founder ]",
            "--limit",
            "ls hosts",
            "-i hosts",
            "-i alias",
            "founder_site",
            "relay echo",
            "obs ssh",
        ];
        assert_eq!(
            seen,
            want.iter().map(|s| s.to_string()).collect(),
            "every value was found in a plan"
        );
    }

    /// Not lite: no render gate, phase 4 as before; a LAN site pauses at 11 only
    /// while the token is missing, and never when it is available.
    #[test]
    fn a_lan_site_that_is_not_lite_keeps_its_plan_and_pauses_only_without_the_token() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let ev = plan(Path::new("/r"), &lan_site(false, false), &o, "RESUME");
        let ph = phases_of(&ev);
        assert_eq!(
            ph[0].label, "the goatnet's mutation lock is free or yours (ADR 1294)",
            "the lock is checked before anything else"
        );
        assert_eq!(ph[1].label, "config preflight (fail-closed)");
        assert!(!ph.iter().any(|p| p.label.starts_with("goatlite:")));
        assert_eq!(
            ph.iter()
                .find(|p| p.label == "mint leaf certs")
                .unwrap()
                .cmd,
            "'/r/ops/scripts/mint-site-certs.sh' pasture"
        );
        assert!(ph
            .iter()
            .any(|p| p.n == 11 && p.kind == "MANUAL" && p.label.starts_with("[lan] first login")));
        let ev = plan(Path::new("/r"), &lan_site(false, true), &o, "RESUME");
        assert!(
            !phases_of(&ev).iter().any(|p| p.n == 11),
            "the token is available: no pause"
        );
        let ev = plan(Path::new("/r"), &lan_site(true, true), &o, "RESUME");
        assert!(
            !phases_of(&ev).iter().any(|p| p.n == 11),
            "lite with the token available: no pause either"
        );
    }

    /// On a goatlite the acceptance phase is off by default and says how to run
    /// it; `--check` puts it back; every other goatnet runs it always.
    #[test]
    fn a_goatlite_runs_acceptance_only_with_check() {
        let o = Options {
            ack: "",
            env: "pasture",
            site: "pasture",
            profile: Some("lan"),
            from: 1,
            to: 14,
            skip_obs: true,
            obs_only: false,
            dry_run: true,
            parallel: false,
            graph: GraphView::Main,
            bundle: None,
            check: false,
        };
        let gate = |ev: &[Event]| {
            phases_of(ev)
                .iter()
                .any(|p| p.n == 13 && p.cmd.contains("run-acceptance.py"))
        };
        let skip = |ev: &[Event]| {
            ev.iter().find_map(|e| match e {
                Event::Skip {
                    n: 13,
                    kind,
                    label,
                    lines,
                } => Some((*kind, label.clone(), lines.clone())),
                _ => None,
            })
        };
        let lite = plan(Path::new("/r"), &lan_site(true, true), &o, "RESUME");
        assert!(!gate(&lite), "off by default on a goatlite");
        let (kind, label, lines) = skip(&lite).expect("the skip is printed");
        assert_eq!(
            (kind, label.as_str()),
            (
                "GATE",
                "acceptance suite (values derived from config; all applicable rows green)"
            )
        );
        assert!(
            lines[0].contains("--check runs it")
                && lines[1] == "run it on its own at any time: goatbuilder assay pasture",
            "{lines:?}"
        );
        assert!(
            skip(&plan(
                Path::new("/r"),
                &lan_site(true, true),
                &Options {
                    from: 12,
                    to: 12,
                    ..o
                },
                "RESUME"
            ))
            .is_none(),
            "outside the range: nothing printed"
        );
        let checked = plan(
            Path::new("/r"),
            &lan_site(true, true),
            &Options { check: true, ..o },
            "RESUME",
        );
        assert!(
            gate(&checked) && skip(&checked).is_none(),
            "--check runs it"
        );
        let full = plan(Path::new("/r"), &lan_site(false, true), &o, "RESUME");
        assert!(
            gate(&full) && skip(&full).is_none(),
            "a goatnet that is not lite keeps phase 13"
        );
    }

    /// Before phase 1 renders a goatlite's group_vars, the management name is the
    /// one the render will write: netbird.<zone>, the zone lite.internet.zone,
    /// else lite.zone (lower case, no trailing dot), else <name>.lan. Once the
    /// group_vars exist, their public_mgmt_fqdn is the name.
    #[test]
    fn the_management_name_is_the_renders_until_group_vars_name_it() {
        let t = crate::testdir::path("gb-mgmt-fqdn-");
        let gv = t.join("vars.yml");
        let lite = |zone: Option<&str>, internet: Option<&str>| config::Lite {
            name: "pasture".into(),
            host: "192.0.2.50".into(),
            ssh_user: "ubuntu".into(),
            admin: "admin@example.org".into(),
            zone: zone.map(String::from),
            disk_encryption: None,
            data_disk: None,
            ssh_pubkey: None,
            internet: internet.map(|z| config::LiteInternet {
                zone: z.into(),
                aws_profile: None,
                cloudflare_token_ref: None,
            }),
            mesh_ip: None,
        };
        assert_eq!(
            mgmt_fqdn(&gv, Some(&lite(None, None))),
            "netbird.pasture.lan"
        );
        assert_eq!(
            mgmt_fqdn(&gv, Some(&lite(Some("Home.Example.ORG."), None))),
            "netbird.home.example.org"
        );
        assert_eq!(
            mgmt_fqdn(&gv, Some(&lite(Some("  "), None))),
            "netbird.pasture.lan",
            "a blank zone is no zone"
        );
        assert_eq!(
            mgmt_fqdn(
                &gv,
                Some(&lite(Some("home.example.org"), Some("pasture.example.org")))
            ),
            "netbird.pasture.example.org"
        );
        assert_eq!(
            mgmt_fqdn(&gv, None),
            "",
            "a site that is not lite and has no group_vars names none"
        );
        std::fs::write(&gv, "public_mgmt_fqdn: mgmt.pasture.example.org\n").unwrap();
        assert_eq!(
            mgmt_fqdn(&gv, Some(&lite(None, None))),
            "mgmt.pasture.example.org",
            "rendered group_vars name it"
        );
        assert_eq!(mgmt_fqdn(&gv, None), "mgmt.pasture.example.org");
    }
}
