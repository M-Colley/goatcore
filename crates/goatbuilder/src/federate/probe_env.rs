//! Our own probe launcher for phase 14 in a bilateral session
//! (docs/design/federation-acceptance.md §2.4, §6.4).
//!
//! In a session each side starts its own three probe sessions (our agreed
//! name, a name nobody agreed, the partner's core's name, each from our CA)
//! against the partner's edge, and the partner judges them on its own edge's
//! trace. acceptance.sh starts them through `FED_PROBE_LAUNCHER_OURS`; without
//! it the partner's refusal rows stay BLOCKED and the combined verdict stays
//! open. So when the run is a session and the operator gave no launcher and no
//! probe of their own, the run gives acceptance.sh
//! `ops/federation/standup/probe-identities.sh` and the values it and
//! `probe-launcher.sh` read, each from what this deployment already holds. A
//! value the operator set wins. A value that cannot be derived stops phase 14
//! before acceptance.sh starts, with GB-623 naming it and where it is read.
//! Outside a session nothing here applies: acceptance.sh refuses an own
//! launcher there.

use std::path::Path;

use crate::config::Peering;

/// The first of the three probes' REST ports on our edge host (agreed +0,
/// forged +1, impersonate +2), when the operator sets no FED_PL_PORT.
pub const DEFAULT_REST_PORT: &str = "8600";

/// What the run gives phase 14: values to set, and the required ones nothing
/// gives, each with where it is read from.
#[derive(Debug, Default, PartialEq)]
pub struct Derived {
    pub set: Vec<(&'static str, String)>,
    pub missing: Vec<(&'static str, String)>,
}

/// A session both sides take part in: derived (`federate test --bilateral`,
/// FED_ACCEPTANCE_ATTEMPT) or from a manifest (FED_ACCEPTANCE_SESSION).
pub fn in_session(env: &dyn Fn(&str) -> Option<String>) -> bool {
    ["FED_ACCEPTANCE_ATTEMPT", "FED_ACCEPTANCE_SESSION"]
        .iter()
        .any(|k| env(k).is_some_and(|v| !v.is_empty()))
}

/// Whether the run gives phase 14 our own launcher: a session, and the operator
/// gave no launcher (a drill's or our own) and no probe directly.
pub fn wanted(env: &dyn Fn(&str) -> Option<String>) -> bool {
    in_session(env)
        && [
            "FED_PROBE_LAUNCHER",
            "FED_PROBE_LAUNCHER_OURS",
            "FED_PROBE_THEIRS_REST",
        ]
        .iter()
        .all(|k| env(k).is_none_or(|v| v.is_empty()))
}

/// Every value our own launcher needs, as this deployment gives it. `us` is our
/// sovereign id when known. `env` is the run's environment: a value set there
/// is neither derived nor missing.
pub fn derive(
    repo: &Path,
    peering: &Peering,
    work: &str,
    edge_group: &str,
    us: Option<&str>,
    env: &dyn Fn(&str) -> Option<String>,
) -> Derived {
    let mut d = Derived::default();
    let given = |k: &str| env(k).is_some_and(|v| !v.is_empty());
    let put = |d: &mut Derived, k: &'static str, v: Option<String>, from: String| {
        if given(k) {
            return;
        }
        match v {
            Some(v) => d.set.push((k, v)),
            None => d.missing.push((k, from)),
        }
    };
    let paths = super::run::Paths::new(work);
    let file = |p: &Path| p.is_file().then(|| p.display().to_string());
    let gv = |k: &str| super::preflight::group_var(repo, edge_group, k);

    put(
        &mut d,
        "FED_PROBE_LAUNCHER_OURS",
        Some(
            repo.join("ops/federation/standup/probe-identities.sh")
                .display()
                .to_string(),
        ),
        String::new(),
    );
    put(
        &mut d,
        "FED_PROBE_AGREEMENT",
        file(&paths.agreement),
        format!("{} (phase 6 writes it)", paths.agreement.display()),
    );
    if let Some(us) = us.filter(|u| !u.is_empty()) {
        put(&mut d, "FED_PROBE_AS", Some(us.to_string()), String::new());
    }
    let pki_ok = paths.pki.join("peering-outward.pem").is_file()
        && paths.pki.join("peering-outward-key.pem").is_file();
    put(
        &mut d,
        "FED_PROBE_PKI",
        pki_ok.then(|| paths.pki.display().to_string()),
        format!(
            "{} holding peering-outward.pem and peering-outward-key.pem (phase 8 mints them)",
            paths.pki.display()
        ),
    );
    put(
        &mut d,
        "FED_PROBE_FAR_CA",
        file(&paths.their_ca),
        format!(
            "{} (the partner's CA certificate, placed at phase 9)",
            paths.their_ca.display()
        ),
    );
    // Our CA's issued-certificates record, beside our CA state as the CA
    // rotation record is; it need not exist yet, its folder must.
    let (record, record_from) = match gv("goat_federation_probe_issued_record") {
        Some(r) => (
            Some(r),
            format!("group_vars/{edge_group}: goat_federation_probe_issued_record"),
        ),
        None => {
            let dir = Path::new(&crate::settings::state_dir_abs(repo))
                .join(format!("{}-ca", peering.site));
            (
                dir.is_dir().then(|| dir.join("issued-leaves.jsonl").display().to_string()),
                format!("group_vars/{edge_group}: goat_federation_probe_issued_record, else {}/issued-leaves.jsonl (that folder, our CA's state, does not exist)", dir.display()),
            )
        }
    };
    put(&mut d, "FED_PROBE_ISSUED_RECORD", record, record_from);
    // The partner's core's name crosses in neither the package nor the
    // agreement, and is never guessed: the impersonation probe bears it.
    put(
        &mut d,
        "FED_PROBE_PARTNER_CORE_CN",
        gv("goat_federation_partner_core_cn"),
        format!(
            "group_vars/{edge_group}: goat_federation_partner_core_cn: the partner's core certificate CN, their FED_CORE_CN, which their `goatbuilder federate <us> --dry-run` lists"
        ),
    );
    put(
        &mut d,
        "FED_CORE_CN",
        None,
        "phase 1's derived FED_CORE_CN (our core's name)".to_string(),
    );

    // Our edge host, as the peering's plays reach it.
    let edge = match &peering.hosts {
        Some(h) => Some((h.edge.clone(), h.user.clone())),
        None => super::preflight::group_host(repo, edge_group),
    };
    let edge_from = format!("peerings[].hosts.edge (with hosts.user, else deploy.ssh_user) in goatbuilder.yaml; else the one host of inventory group [{edge_group}] (ansible_host, ansible_user)");
    let plain = |s: &str| {
        !s.is_empty()
            && s.chars()
                .all(|c| c.is_ascii_alphanumeric() || "._-:".contains(c))
    };
    let ssh = edge.as_ref().and_then(|(host, user)| {
        let user = user.clone().or_else(|| crate::settings::ssh_user(repo))?;
        (plain(host) && plain(&user) && !user.contains(':')).then(|| format!("{user}@{host}"))
    });
    if !given("FED_PL_LOCAL") {
        put(&mut d, "FED_PL_SSH", ssh, edge_from.clone());
    }
    let rest_ip = gv("goat_federation_probe_rest_ip").or_else(|| {
        edge.as_ref()
            .and_then(|(host, _)| host.parse::<std::net::Ipv4Addr>().ok())
            .filter(|a| !a.is_unspecified())
            .map(|a| a.to_string())
    });
    put(
        &mut d,
        "FED_PL_REST_IP",
        rest_ip,
        format!("group_vars/{edge_group}: goat_federation_probe_rest_ip, else our edge host's address when it is an IPv4 address ({edge_from})"),
    );
    put(&mut d, "FED_PL_FAR_IP", far_link_ip(&paths.applied, edge_group), format!(
        "goat_peering_remote_link_ip in {}/ops/ansible/group_vars/{edge_group}/ (phase 9 renders it)",
        paths.applied.display()
    ));
    put(
        &mut d,
        "FED_PL_PORT",
        Some(DEFAULT_REST_PORT.to_string()),
        String::new(),
    );
    if !given("FED_PL_PINS") {
        let org = play_ghcr_org(repo, edge_group, env);
        put(&mut d, "FED_PL_IMAGE", edge_image(repo, edge_group, org.as_deref()), format!(
            "goat_zenoh_edge_image in group_vars/{edge_group} (goatbuilder federate allocate renders it), pinned by digest, \
             its {{{{ ghcr_org }}}} filled as the edge play fills it: ghcr_org in group_vars/{edge_group}, else in group_vars/all \
             (GHCR_ORG, else that file's default)"
        ));
    }
    d
}

/// The partner's link address phase 9 rendered for this peering, in its own
/// working directory (`federation-<partner>*.yml`).
fn far_link_ip(applied: &Path, edge_group: &str) -> Option<String> {
    let dir = applied.join("ops/ansible/group_vars").join(edge_group);
    let mut files: Vec<(String, String)> = std::fs::read_dir(&dir)
        .ok()?
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| {
            p.file_name().and_then(|n| n.to_str()).is_some_and(|n| {
                n.starts_with("federation-") && (n.ends_with(".yml") || n.ends_with(".yaml"))
            })
        })
        .map(|p| {
            (
                p.display().to_string(),
                std::fs::read_to_string(&p).unwrap_or_default(),
            )
        })
        .collect();
    files.sort();
    super::handoff::rendered_link(&files)
        .ok()
        .map(|(_, remote)| remote)
}

/// Our edge's router image, as the edge play reads it, with the one template
/// a pin carries (`{{ ghcr_org }}`) filled; only a digest-pinned reference.
fn edge_image(repo: &Path, edge_group: &str, ghcr_org: Option<&str>) -> Option<String> {
    let mut found = None;
    for f in super::preflight::group_files(repo, edge_group) {
        let Ok(text) = std::fs::read_to_string(&f) else {
            continue;
        };
        let Ok(doc) = serde_yaml::from_str::<serde_yaml::Value>(&text) else {
            continue;
        };
        if let Some(s) = doc
            .get("goat_zenoh_edge_image")
            .and_then(|v| v.as_str())
            .filter(|s| !s.trim().is_empty())
        {
            found = Some(s.trim().to_string());
        }
    }
    let image = found?;
    let image = if image.contains("{{ ghcr_org }}") {
        image.replace("{{ ghcr_org }}", ghcr_org?)
    } else {
        image
    };
    digest_pinned(&image).then_some(image)
}

/// `ghcr_org` as the edge play has it, so the probes name the image the edge
/// runs: the edge group's own `ghcr_org`, else group_vars/all's, the later file
/// winning as Ansible merges them. A literal is itself; the one expression
/// form a vars file gives it, `{{ lookup('env', 'GHCR_ORG') or '<default>' }}`,
/// is that variable when set, else the default. Any other expression is not
/// guessed at. Not goatbuilder.yaml's `repo.image_namespace`: that names where
/// this project publishes its own images, which the edge play does not read.
fn play_ghcr_org(
    repo: &Path,
    edge_group: &str,
    env: &dyn Fn(&str) -> Option<String>,
) -> Option<String> {
    let mut files = super::preflight::group_files(repo, "all");
    files.extend(super::preflight::group_files(repo, edge_group));
    let mut found = None;
    for f in files {
        let Ok(text) = std::fs::read_to_string(&f) else {
            continue;
        };
        let Ok(doc) = serde_yaml::from_str::<serde_yaml::Value>(&text) else {
            continue;
        };
        if let Some(s) = doc.get("ghcr_org").and_then(|v| v.as_str()) {
            found = Some(s.trim().to_string());
        }
    }
    let value = found?;
    if !value.contains("{{") {
        return Some(value).filter(|v| !v.is_empty());
    }
    let re = regex::Regex::new(
        r#"^\{\{\s*lookup\(\s*['"]env['"]\s*,\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*\)\s*(?:or\s*['"]([^'"{}]*)['"]\s*)?\}\}$"#,
    )
    .expect("regex");
    let c = re.captures(&value)?;
    env(&c[1])
        .filter(|v| !v.is_empty())
        .or_else(|| c.get(2).map(|m| m.as_str().to_string()))
        .filter(|v| !v.is_empty())
}

/// `<name>@sha256:<64 hex>`, the form probe-launcher.sh accepts.
pub fn digest_pinned(image: &str) -> bool {
    let Some((name, digest)) = image.split_once("@sha256:") else {
        return false;
    };
    !name.is_empty()
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "./_:-".contains(c))
        && digest.len() == 64
        && digest
            .chars()
            .all(|c| c.is_ascii_digit() || ('a'..='f').contains(&c))
}

/// Right before phase 14 runs (it reads the files phases 6 to 12 wrote): in a
/// session that wants it, put each derived value into this run's environment,
/// or return the refusal naming what is missing. `None`: phase 14 goes on.
pub fn before_phase_14(
    repo: &Path,
    peering: &Peering,
    work: &str,
    edge_group: &str,
    us: Option<&str>,
) -> Option<String> {
    let env = |k: &str| super::runenv::var(k).ok();
    if !wanted(&env) {
        return None;
    }
    let d = derive(repo, peering, work, edge_group, us, &env);
    if !d.missing.is_empty() {
        return Some(refusal(&d.missing));
    }
    for (k, v) in d.set {
        super::runenv::set(k, v);
    }
    None
}

/// GB-623: the values our own launcher needs that nothing gave, each with
/// where it is read. Phase 14 does not start.
pub fn refusal(missing: &[(&'static str, String)]) -> String {
    let mut s = String::from(
        "GB-623: this run is a bilateral session, and phase 14 would start with no probe launcher of our own, \
         so the partner's refusal rows would stay BLOCKED and the combined verdict open. \
         These values could not be derived; set each one (in the environment, or where it says):",
    );
    for (k, from) in missing {
        s.push_str(&format!("\n  {k}: {from}"));
    }
    s.push_str("\nA drill that owns both sides gives FED_PROBE_LAUNCHER instead (docs/design/federation-acceptance.md §2.4, §6.4).");
    s
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeMap;

    fn peering(hosts: Option<(&str, Option<&str>)>) -> Peering {
        let mut p: Peering =
            serde_yaml::from_str("with: xab\nenvironment: dev\nsite: alder\nedge_class: lan\n")
                .unwrap();
        p.hosts = hosts.map(|(edge, user)| crate::config::PeeringHosts {
            edge: edge.into(),
            core: edge.into(),
            user: user.map(String::from),
        });
        p
    }

    const IMAGE: &str = "ghcr.io/{{ ghcr_org }}/zenoh-pqc-fips@sha256:f8c8076245e2aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

    /// A repository and a work folder as they stand once phases 1 to 13 passed.
    fn standing(edge_vars: &str) -> (tempfile::TempDir, String) {
        let d = tempfile::tempdir().unwrap();
        let repo = d.path().join("repo");
        let gv = repo.join("ops/ansible/group_vars/xab_edge");
        std::fs::create_dir_all(&gv).unwrap();
        std::fs::write(
            gv.join("peering-deployment.yml"),
            format!("goat_zenoh_edge_image: \"{IMAGE}\"\n{edge_vars}"),
        )
        .unwrap();
        // The checkout's own group_vars/all.yml, whose ghcr_org the edge play reads.
        std::fs::copy(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible/group_vars/all.yml"),
            repo.join("ops/ansible/group_vars/all.yml"),
        )
        .unwrap();
        let work = d.path().join("work");
        let pki = work.join("pki");
        std::fs::create_dir_all(&pki).unwrap();
        for f in ["peering-outward.pem", "peering-outward-key.pem"] {
            std::fs::write(pki.join(f), "x").unwrap();
        }
        std::fs::write(work.join("agreement.json"), "{}").unwrap();
        std::fs::write(work.join("theirs-ca.pem"), "x").unwrap();
        let applied = work.join("applied/ops/ansible/group_vars/xab_edge");
        std::fs::create_dir_all(&applied).unwrap();
        std::fs::write(
            applied.join("federation-xab.yml"),
            "goat_peering_local_link_ip: \"169.254.10.0\"\ngoat_peering_remote_link_ip: \"169.254.10.1\"\n",
        )
        .unwrap();
        (d, work.display().to_string())
    }

    fn env(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
        let m: BTreeMap<String, String> = pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect();
        move |k: &str| m.get(k).cloned()
    }

    fn get<'a>(d: &'a Derived, k: &str) -> Option<&'a str> {
        d.set.iter().find(|(n, _)| *n == k).map(|(_, v)| v.as_str())
    }

    #[test]
    fn only_a_session_without_a_launcher_or_a_probe_of_the_operators_wants_our_own() {
        assert!(
            !wanted(&env(&[])),
            "outside a session acceptance.sh refuses an own launcher"
        );
        assert!(wanted(&env(&[("FED_ACCEPTANCE_ATTEMPT", "1")])));
        assert!(wanted(&env(&[(
            "FED_ACCEPTANCE_SESSION",
            "/w/session.json"
        )])));
        for k in [
            "FED_PROBE_LAUNCHER",
            "FED_PROBE_LAUNCHER_OURS",
            "FED_PROBE_THEIRS_REST",
        ] {
            assert!(
                !wanted(&env(&[("FED_ACCEPTANCE_ATTEMPT", "1"), (k, "x")])),
                "{k} given: the operator's"
            );
        }
    }

    #[test]
    fn a_standing_peering_gives_every_value_our_launcher_needs() {
        let (d, work) = standing("goat_federation_partner_core_cn: mgmt-birch-01\n");
        let repo = d.path().join("repo");
        let state = d.path().join("state");
        std::fs::create_dir_all(state.join("alder-ca")).unwrap();
        std::fs::create_dir_all(repo.join("ops/goatbuilder")).unwrap();
        std::fs::write(
            repo.join("ops/goatbuilder/goatbuilder.yaml"),
            format!("deploy:\n  state_dir: {}\n", state.display()),
        )
        .unwrap();
        let e = env(&[
            ("FED_CORE_CN", "mgmt-alder-01"),
            ("GHCR_ORG", "example-org"),
        ]);
        let got = derive(
            &repo,
            &peering(Some(("192.0.2.20", Some("ubuntu")))),
            &work,
            "xab_edge",
            Some("xaa"),
            &e,
        );
        assert_eq!(got.missing, vec![], "{got:?}");
        assert_eq!(
            get(&got, "FED_PROBE_LAUNCHER_OURS"),
            Some(
                repo.join("ops/federation/standup/probe-identities.sh")
                    .display()
                    .to_string()
                    .as_str()
            )
        );
        assert_eq!(
            get(&got, "FED_PROBE_AGREEMENT"),
            Some(format!("{work}/agreement.json").as_str())
        );
        assert_eq!(get(&got, "FED_PROBE_AS"), Some("xaa"));
        assert_eq!(
            get(&got, "FED_PROBE_PKI"),
            Some(format!("{work}/pki").as_str())
        );
        assert_eq!(
            get(&got, "FED_PROBE_FAR_CA"),
            Some(format!("{work}/theirs-ca.pem").as_str())
        );
        assert!(
            get(&got, "FED_PROBE_ISSUED_RECORD")
                .is_some_and(|r| r.ends_with("state/alder-ca/issued-leaves.jsonl")),
            "{got:?}"
        );
        assert_eq!(
            get(&got, "FED_PROBE_PARTNER_CORE_CN"),
            Some("mgmt-birch-01")
        );
        assert_eq!(get(&got, "FED_CORE_CN"), None, "phase 1 already set it");
        assert_eq!(get(&got, "FED_PL_SSH"), Some("ubuntu@192.0.2.20"));
        assert_eq!(get(&got, "FED_PL_REST_IP"), Some("192.0.2.20"));
        assert_eq!(get(&got, "FED_PL_FAR_IP"), Some("169.254.10.1"));
        assert_eq!(get(&got, "FED_PL_PORT"), Some(DEFAULT_REST_PORT));
        assert_eq!(
            get(&got, "FED_PL_IMAGE"),
            Some(IMAGE.replace("{{ ghcr_org }}", "example-org").as_str()),
            "the pin's ghcr_org is filled"
        );
    }

    #[test]
    fn a_value_the_operator_set_wins_and_is_not_derived() {
        let (d, work) = standing("");
        let repo = d.path().join("repo");
        let e = env(&[
            ("FED_CORE_CN", "c"),
            ("FED_PROBE_PARTNER_CORE_CN", "theirs"),
            ("FED_PROBE_ISSUED_RECORD", "/srv/ca/issued.jsonl"),
            ("FED_PL_LOCAL", "1"),
            ("FED_PL_REST_IP", "10.0.0.5"),
            ("FED_PL_PORT", "9100"),
            ("FED_PL_PINS", "/srv/pins.yml"),
        ]);
        let got = derive(
            &repo,
            &peering(Some(("edge.example", Some("ubuntu")))),
            &work,
            "xab_edge",
            None,
            &e,
        );
        assert_eq!(got.missing, vec![], "{got:?}");
        for k in [
            "FED_PROBE_PARTNER_CORE_CN",
            "FED_PROBE_ISSUED_RECORD",
            "FED_PL_SSH",
            "FED_PL_REST_IP",
            "FED_PL_PORT",
            "FED_PL_IMAGE",
            "FED_PROBE_AS",
        ] {
            assert_eq!(get(&got, k), None, "{k}: {got:?}");
        }
    }

    #[test]
    fn what_cannot_be_derived_is_missing_with_where_it_is_read() {
        let d = tempfile::tempdir().unwrap();
        let repo = d.path().join("repo");
        std::fs::create_dir_all(&repo).unwrap();
        let work = d.path().join("work").display().to_string();
        let got = derive(
            &repo,
            &peering(Some(("edge.example", Some("ubuntu")))),
            &work,
            "xab_edge",
            Some("xaa"),
            &env(&[]),
        );
        let names: Vec<&str> = got.missing.iter().map(|(k, _)| *k).collect();
        assert_eq!(
            names,
            vec![
                "FED_PROBE_AGREEMENT",
                "FED_PROBE_PKI",
                "FED_PROBE_FAR_CA",
                "FED_PROBE_ISSUED_RECORD",
                "FED_PROBE_PARTNER_CORE_CN",
                "FED_CORE_CN",
                "FED_PL_REST_IP",
                "FED_PL_FAR_IP",
                "FED_PL_IMAGE",
            ],
            "a host name gives the ssh target but no address to bind: {got:?}"
        );
        let cn = &got
            .missing
            .iter()
            .find(|(k, _)| *k == "FED_PROBE_PARTNER_CORE_CN")
            .unwrap()
            .1;
        assert!(
            cn.contains("goat_federation_partner_core_cn") && cn.contains("--dry-run"),
            "{cn}"
        );
        let refused = refusal(&got.missing);
        assert!(refused.starts_with("GB-623: "), "{refused}");
        assert!(
            refused.contains("\n  FED_PL_FAR_IP: goat_peering_remote_link_ip"),
            "{refused}"
        );
    }

    /// The image the probes name is the one the edge play pulled: its
    /// `{{ ghcr_org }}` is group_vars' ghcr_org (GHCR_ORG, else that file's
    /// default), never goatbuilder.yaml's `repo.image_namespace`, which a
    /// tutorial's fixture sets to a namespace that holds no such image.
    #[test]
    fn the_probes_image_is_the_one_the_edge_play_pulls_not_the_projects_namespace() {
        let (d, work) = standing("");
        let repo = d.path().join("repo");
        std::fs::create_dir_all(repo.join("ops/goatbuilder")).unwrap();
        std::fs::write(
            repo.join("ops/goatbuilder/goatbuilder.yaml"),
            "repo:\n  image_namespace: ghcr.io/example-org\n",
        )
        .unwrap();
        let image = |e: &dyn Fn(&str) -> Option<String>| {
            let got = derive(
                &repo,
                &peering(Some(("192.0.2.20", Some("ubuntu")))),
                &work,
                "xab_edge",
                Some("xaa"),
                e,
            );
            get(&got, "FED_PL_IMAGE").map(String::from)
        };
        assert_eq!(
            image(&env(&[])),
            Some(IMAGE.replace("{{ ghcr_org }}", "usareur-af")),
            "group_vars/all.yml's default, as the edge play has it"
        );
        assert_eq!(
            image(&env(&[("GHCR_ORG", "elsewhere")])),
            Some(IMAGE.replace("{{ ghcr_org }}", "elsewhere")),
            "GHCR_ORG wins, as it does for the edge play"
        );
        std::fs::write(
            repo.join("ops/ansible/group_vars/xab_edge/registry.yml"),
            "ghcr_org: site-mirror\n",
        )
        .unwrap();
        assert_eq!(
            image(&env(&[("GHCR_ORG", "elsewhere")])),
            Some(IMAGE.replace("{{ ghcr_org }}", "site-mirror")),
            "the edge group's own ghcr_org is what its play reads"
        );
        std::fs::write(
            repo.join("ops/ansible/group_vars/xab_edge/registry.yml"),
            "ghcr_org: \"{{ some_other | default('x') }}\"\n",
        )
        .unwrap();
        assert_eq!(
            image(&env(&[])),
            None,
            "an expression it cannot read is not guessed"
        );
    }

    #[test]
    fn only_a_digest_pinned_image_is_the_probes() {
        assert!(digest_pinned(&IMAGE.replace("{{ ghcr_org }}", "o")));
        assert!(!digest_pinned("ghcr.io/o/zenoh:1.0"));
        assert!(
            !digest_pinned(IMAGE),
            "a template left in is not a reference"
        );
        assert!(!digest_pinned("ghcr.io/o/zenoh@sha256:abc"));
    }
}
