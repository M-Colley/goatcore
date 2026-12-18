//! A joining site's service leaves, read from its certificate manifest.

use super::*;

/// The services stage-service-leaves.yml stages a leaf for (its
/// `service_leaf_map`). A test holds this list in step with the play.
pub(super) const STAGED_SERVICES: [&str; 12] = [
    "fabric-health",
    "mesh-health",
    "presence-health",
    "time-health",
    "peer-health",
    "consistency-health",
    "consistency-rollup",
    "fabric-crawler",
    "goat-topology",
    "audit-subscriber",
    "node-net-health",
    "ntp-health-pub",
];

/// A joining site's leaves, from its manifest
/// (`ops/enrollment/manifests/<site>-certs.yaml`): where mint-site-certs.sh
/// writes them (the manifest's `out_dir`, else `<state dir>/<site>-leaves`),
/// and the service leaves it carries that the staging play knows, in the
/// manifest's order.
pub(crate) struct Leaves {
    pub(crate) out_dir: String,
    pub(crate) staged: Vec<String>,
}

pub(crate) fn leaves(repo: &Path, site: &str) -> Result<Leaves> {
    let rel = format!("ops/enrollment/manifests/{site}-certs.yaml");
    let Ok(text) = std::fs::read_to_string(repo.join(&rel)) else {
        return Err(goat_errors::coded("GB-286", format!("{site} has no leaf-cert manifest at {rel}: join-node mints the site's router and service leaves from it before the data router. Copy ops/enrollment/manifests/TEMPLATE-certs.yaml to {rel} and re-thread every value for {site} (its URI SANs name this goatnet)")).into());
    };
    let doc: serde_yaml::Value = serde_yaml::from_str(&text)
        .map_err(|e| goat_errors::coded("GB-286", format!("{rel} is not readable YAML: {e}")))?;
    let names: Vec<String> = doc
        .get("leaves")
        .and_then(|l| l.as_sequence())
        .map(|l| {
            l.iter()
                .filter_map(|x| x.get("name")?.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default();
    if !names.iter().any(|n| n == "router") {
        return Err(goat_errors::coded("GB-287", format!("{rel} has no router leaf: the data router's play (zenoh-deploy.yml) reads it. Add a leaf named router, as ops/enrollment/manifests/TEMPLATE-certs.yaml shows")).into());
    }
    let out_dir = doc
        .get("out_dir")
        .and_then(|v| v.as_str())
        .map(String::from)
        .unwrap_or_else(|| format!("{}/{site}-leaves", crate::settings::state_dir_abs(repo)));
    let staged = names
        .into_iter()
        .filter(|n| STAGED_SERVICES.contains(&n.as_str()))
        .collect();
    Ok(Leaves { out_dir, staged })
}

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;

    /// A health publisher join-node deploys runs with its own leaf, which
    /// phase 13 mints from the site's leaf manifest and stages onto the node.
    /// A publisher the model marks present whose leaf the manifest does not
    /// carry is refused when the plan is made (GB-364), naming the publisher
    /// and the manifest, not at staging or at deploy. A publisher marked absent
    /// needs no leaf.
    #[test]
    fn a_publisher_it_deploys_with_no_leaf_in_the_manifest_is_refused_at_plan_time() {
        let t = joiner_checkout();
        for play in ["fabric-health-deploy.yml", "mesh-health-deploy.yml"] {
            std::fs::write(t.path().join("ops/ansible").join(play), "---\n").unwrap();
        }
        // mesh-health present, and the manifest carries only fabric-health's leaf.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true}, "mesh-health": {"present": true}}"#,
        );
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-364"),
            "{e}"
        );
        let text = e.to_string();
        assert!(
            text.contains("mesh-health") && !text.contains("fabric-health,"),
            "names the publisher with no leaf: {text}"
        );
        assert!(
            text.contains("ops/enrollment/manifests/zagros-b-certs.yaml"),
            "names the manifest: {text}"
        );
        // Marked absent: no leaf needed.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true}, "mesh-health": {"present": false}}"#,
        );
        assert!(plan(t.path(), &opts("zagros-b", "core", "zagros")).is_ok());
        // The manifest gains the leaf: the plan is made, and stages it.
        fake_model(
            t.path(),
            r#"{"fabric-health": {"present": true}, "mesh-health": {"present": true}}"#,
        );
        std::fs::write(t.path().join("ops/enrollment/manifests/zagros-b-certs.yaml"), "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: mesh-health\n    cn: mesh-health\n").unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let stage = ph
            .iter()
            .find(|p| p.cmd.contains("stage-service-leaves.yml"))
            .expect("a staging step");
        assert!(
            stage
                .cmd
                .ends_with(r#"-e '{"leaf_only": ["fabric-health", "mesh-health"]}'"#),
            "{}",
            stage.cmd
        );
    }

    /// STAGED_SERVICES is stage-service-leaves.yml's service_leaf_map.
    #[test]
    fn the_staged_services_are_the_staging_plays() {
        let text =
            std::fs::read_to_string(repo().join("ops/ansible/stage-service-leaves.yml")).unwrap();
        let plays: Vec<serde_yaml::Value> = serde_yaml::from_str(&text).unwrap();
        let map = plays[0]["vars"]["service_leaf_map"].as_mapping().unwrap();
        let mut keys: Vec<&str> = map.keys().filter_map(|k| k.as_str()).collect();
        let mut ours = STAGED_SERVICES.to_vec();
        keys.sort_unstable();
        ours.sort_unstable();
        assert_eq!(keys, ours);
    }

    /// Gate row I3, the certificates: before the data router, a joiner's core
    /// node mints the site's leaves from its manifest and stages the service
    /// leaves the manifest carries onto the node. A site with no manifest is
    /// refused when the plan is made (GB-286), and so is a manifest with no
    /// router leaf, which the router's play reads (GB-287).
    #[test]
    fn a_joiners_core_node_mints_and_stages_its_leaves_before_the_router() {
        let t = joiner_checkout();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let at = |needle: &str| {
            ph.iter()
                .position(|p| p.cmd.contains(needle))
                .unwrap_or_else(|| panic!("no phase runs {needle}"))
        };
        let (mint, stage, router) = (
            at("mint-site-certs.sh"),
            at("stage-service-leaves.yml"),
            at("zenoh-deploy.yml"),
        );
        // Between the staged leaves and the router: only the site's own SPIRE
        // steps (its gates and server, and its federation or the line that says
        // why it is not federated).
        assert!(
            at("signal-federation-verify.yml") < mint && mint < stage && stage < router,
            "{mint} {stage} {router}"
        );
        assert!(
            ph[stage + 1..router]
                .iter()
                .all(|p| p.label.starts_with("[spire]"))
                && ph[stage + 3].cmd.contains("spire-deploy.yml"),
            "{:?}",
            ph[stage + 1..router]
                .iter()
                .map(|p| &p.label)
                .collect::<Vec<_>>()
        );
        assert_eq!(
            (ph[mint].n, ph[mint].kind, ph[stage].n, ph[stage].kind),
            (13, "T", 13, "A")
        );
        assert!(
            ph[mint]
                .cmd
                .ends_with("/ops/scripts/mint-site-certs.sh' zagros-b"),
            "{}",
            ph[mint].cmd
        );
        assert!(ph[stage].cmd.contains("stage-service-leaves.yml -e target=zagros_b_hosts -l node-x -e leaf_src_dir=/s/zagros-b-leaves "), "{}", ph[stage].cmd);
        assert!(
            ph[stage]
                .cmd
                .ends_with(r#"-e '{"leaf_only": ["fabric-health"]}'"#),
            "{}",
            ph[stage].cmd
        );
        // No router leaf in the manifest: refused at plan time.
        let m = t
            .path()
            .join("ops/enrollment/manifests/zagros-b-certs.yaml");
        std::fs::write(&m, "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n").unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-287"),
            "{e}"
        );
        // No manifest at all: refused at plan time.
        std::fs::remove_file(&m).unwrap();
        let e = plan(t.path(), &opts("zagros-b", "core", "zagros")).expect_err("refused");
        assert_eq!(
            e.downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str()),
            Some("GB-286"),
            "{e}"
        );
        assert!(
            e.to_string()
                .contains("ops/enrollment/manifests/zagros-b-certs.yaml"),
            "{e}"
        );
    }

    /// A site that declares its own audit-subscriber mints its leaf from the
    /// manifest like any other service leaf, so the staging step stages it
    /// too, into the directory the audit-subscriber role reads.
    #[test]
    fn a_manifests_audit_subscriber_leaf_is_staged() {
        let t = joiner_checkout();
        let m = t
            .path()
            .join("ops/enrollment/manifests/zagros-b-certs.yaml");
        std::fs::write(&m, "site_id: zagros-b\nout_dir: /s/zagros-b-leaves\nleaves:\n  - name: router\n    cn: goat-zenoh-router\n  - name: fabric-health\n    cn: fabric-health-trial-peer\n  - name: audit-subscriber\n    cn: audit-subscriber\n").unwrap();
        let ph = plan(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let stage = ph
            .iter()
            .find(|p| p.cmd.contains("stage-service-leaves.yml"))
            .expect("a staging step");
        assert!(
            stage
                .cmd
                .ends_with(r#"-e '{"leaf_only": ["fabric-health", "audit-subscriber"]}'"#),
            "{}",
            stage.cmd
        );
        assert!(stage.label.contains("audit-subscriber"), "{}", stage.label);
    }
}
