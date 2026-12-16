//! Running the plan: drawing it, recording its events and executing each phase.

use super::*;

/// The run's graph, drawn before its first step
/// (docs/design/goatbuilder-run-graph.md): join-node's graph
/// (ops/goatbuilder/join-node-dag.yaml) is a chain of its phases until its
/// edges are proved, so both modes draw the same spine. The main stages are
/// one node per phase, named by its first step; the detailed view is every
/// step under its phase.
fn draw(phases: &[Phase], o: &Options, cs: crate::rungraph::Charset) -> Vec<String> {
    use crate::rungraph::{count, render, short_name, Row};
    use crate::standup::GraphView;
    let mode = if o.parallel {
        "max-speed"
    } else {
        "sequential"
    };
    let view = match o.graph {
        GraphView::Main => "main stages",
        GraphView::Detailed => "detailed",
    };
    let mut by: Vec<(u32, Vec<&Phase>)> = Vec::new();
    for p in phases.iter().filter(|p| p.n >= o.from && p.n <= o.to) {
        match by.last_mut() {
            Some((n, v)) if *n == p.n => v.push(p),
            _ => by.push((p.n, vec![p])),
        }
    }
    let mut rows: Vec<Row> = Vec::new();
    if o.parallel {
        rows.push(Row::Note(
            "    (a chain: max-speed runs the order sequential does)".to_string(),
        ));
    }
    for (n, v) in &by {
        let head = format!("{n:>2}  {}{}", short_name(&v[0].label), count(v.len(), 0));
        match o.graph {
            GraphView::Main => rows.push(Row::Node(head)),
            GraphView::Detailed => {
                rows.push(Row::Head(head));
                rows.extend(v.iter().map(|p| Row::Node(format!("    {}", p.label))));
            }
        }
    }
    render(
        &format!("graph: join-node {}, mode {mode}, {view}", o.node),
        &rows,
        cs,
    )
}

/// The `--progress json` `graph` event's fields: one node per phase in range,
/// with the id `ops/goatbuilder/join-node-dag.yaml` gives it (`phase-<n>`) and its
/// first step's label, and the chain of phases as edges, in both modes.
fn graph_event(phases: &[Phase], o: &Options) -> serde_json::Value {
    let mut nodes: Vec<serde_json::Value> = Vec::new();
    let mut ids: Vec<String> = Vec::new();
    for p in phases.iter().filter(|p| p.n >= o.from && p.n <= o.to) {
        let id = format!("phase-{}", p.n);
        if ids.last() != Some(&id) {
            nodes.push(serde_json::json!({"id": id, "phase": p.n, "label": p.label, "leg": null, "serial": null}));
            ids.push(id);
        }
    }
    let edges: Vec<[String; 2]> = ids
        .windows(2)
        .map(|w| [w[0].clone(), w[1].clone()])
        .collect();
    serde_json::json!({"mode": if o.parallel { "max-speed" } else { "sequential" }, "nodes": nodes, "edges": edges})
}

/// The plan and the run, once the environment, site and class are known.
/// A phase's command line, as join-node starts it: with the trunk the run's
/// fresh-source check pinned, so every play's preflight is judged against that
/// one commit (a merge landing mid-run cannot stop it half way, and a checkout
/// at this build's release tag is judged against the tag at every play).
fn phase_bash(repo: &Path, cmd: &str, trunk: Option<&str>) -> Cmd {
    let mut bash = Cmd::new("bash");
    bash.args(["-euo", "pipefail", "-c", cmd]).current_dir(repo);
    if let Some(t) = trunk {
        bash.env(crate::fresh::TRUNK_ENV, t);
    }
    bash
}

pub(super) fn execute(repo: &Path, o: &Options) -> Result<Report> {
    if !VIAS.contains(&o.via) {
        return Err(goat_errors::coded("GB-242", format!("--via '{}' is not a transport; known: {} (mesh = this machine is on the goatnet's mesh; door = through its env door, docs/design/env-doors.md)", o.via, VIAS.join(", "))).into());
    }
    // A phone node and the USB transport go together: the VM has no address
    // another machine can reach until it is enrolled, and only a phone's VM
    // answers over the Android debug bridge.
    if on_phone(o.class) != (o.via == "usb") {
        return Err(goat_errors::coded("GB-242", format!("--class {} with --via {}: a phone node is reached over USB until it is enrolled, and --via usb reaches nothing else. Pass --class phone (or phone-peer) and --via usb together (docs/design/phone-node.md)", o.class, o.via)).into());
    }
    if o.via == "usb" && o.address.is_some() {
        return Err(goat_errors::coded("GB-242", "--address with --via usb: a phone node has no LAN address; the run finds its VM over the Android debug bridge. Leave --address out").into());
    }
    if o.class == "phone" {
        let gv = repo
            .join("ops/ansible/group_vars")
            .join(format!("{}_hosts", o.site.replace('-', "_")))
            .join("vars.yml");
        if !declares_joiner(&gv) {
            return Err(goat_errors::coded("GB-301", format!("--class phone at {}, which does not declare goatnet_founder: false: a phone node joins a goatnet. It takes no public ingress, so it is not the site other nodes enrol at (docs/design/phone-node.md)", o.site)).into());
        }
    }
    // A type reached at its declared address is reached there from phase 1 when --address is left out.
    let declared_at = || {
        targets::load(repo).ok().and_then(|t| {
            t.require(o.class)
                .ok()
                .filter(|t| t.reach == targets::Reach::Declared)
                .and_then(|t| t.declared_address(repo, o.site, o.node))
        })
    };
    // A target table that does not load, or an unknown --class, is plan()'s
    // error to report, not this one.
    let login_known = match targets::load(repo).ok().and_then(|t| {
        t.require(o.class)
            .ok()
            .map(|t| node_login(repo, t, o.site, o.node))
    }) {
        Some(login) => login.is_some(),
        None => true,
    };
    if !o.dry_run && !login_known {
        return Err(goat_errors::coded("GB-251", format!("this checkout declares no SSH user for a new machine ({}): set its ansible_user in the inventory, or deploy.ssh_user in ops/goatbuilder/goatbuilder.yaml; --dry-run plans without it", o.node)).into());
    }
    let phases = plan(repo, o)?;
    if !o.dry_run && o.address.is_none() && o.via != "usb" && declared_at().is_none() {
        if let Some(e) = address_refusal(&phases, o.from, o.to) {
            return Err(e);
        }
    }
    // Before any host: a play the type converges with, from another repository
    // or an overlay, that this tree was assembled without.
    if !o.dry_run {
        targets::unverified_refusal(repo)?;
    }
    if !o.dry_run && (o.from..=o.to).contains(&13) {
        if let Some(e) = missing_play(repo, o)? {
            return Err(e);
        }
        if let Some(e) = unacked_service(repo, o)? {
            return Err(e);
        }
    }
    // Before any host: a phase whose command reads a variable that is not set
    // would stop on bash's own `unbound variable`, partway through the node.
    if !o.dry_run {
        if let Some(e) =
            unset_variable_refusal(&phases, o.from, o.to, &|k: &str| std::env::var(k).ok())
        {
            return Err(e);
        }
        // Before any host: the phases' scripts run with the python3 on PATH
        // and need PyYAML (GB-610).
        let has_yaml = yaml_probe().output().is_ok_and(|o| o.status.success());
        if !has_yaml {
            let other = crate::endstate::python();
            if let Some(e) = python_refusal(
                &phases,
                o.from,
                o.to,
                false,
                (other != "python3").then_some(other.as_str()),
            ) {
                return Err(e);
            }
        }
    }
    // Before any host: the host baseline refuses an empty platform-admin
    // roster only after its upgrades (gate rows C1/C5).
    if !o.dry_run {
        let have = |k: &str| {
            std::env::var(k)
                .ok()
                .filter(|v| !v.trim().is_empty())
                .or_else(|| {
                    crate::secrets::available(repo, &[k.to_string()])
                        .contains(k)
                        .then(|| "held by the secrets posture".to_string())
                })
        };
        if let Some(e) = admin_roster_refusal(repo, &phases, o.from, o.to, &have) {
            return Err(e);
        }
    }
    // Every value the run uses, with its source (gate row F2): the run record
    // carries it, and a dry run prints it. A secret by its source only.
    // Listing reads the secrets posture; a dry run prints those probes too.
    let (listed, listing_probes) = crate::secrets::probes_of(|| {
        crate::inputs::joinnode::inputs(repo, o, &|k: &str| std::env::var(k).ok())
    });
    crate::inputs::record(&listed);
    let resume = format!(
        "goatbuilder join-node {} --site {} --node {} --class {}{}{}",
        o.env,
        o.site,
        o.node,
        o.class,
        o.address
            .map(|a| format!(" --address {a}"))
            .unwrap_or_default(),
        match o.via {
            "door" => " --via door",
            "usb" => " --via usb",
            _ => "",
        }
    );
    // Before any host: a secret a play reads through lookup("env") that would
    // reach it empty (gate rows I3/C5).
    if !o.dry_run {
        let get = |k: &str| std::env::var(k).ok();
        let posture = PostureProbe {
            store: &|| crate::secrets::store_declared(repo),
            resolved: std::env::var("GOAT_SECRETS_RESOLVED").is_ok_and(|v| !v.is_empty()),
            available: &|n: &[String]| crate::secrets::available(repo, n),
            hint: &|n: &[String]| crate::secrets::hint(repo, n),
        };
        if let Some(e) = secret_lookup_refusal(&phases, o.from, o.to, &get, &posture, &resume) {
            return Err(e);
        }
    }
    let mut checks = vec![row(
        "banner",
        format!(
            "join-node: site={}  node={}  class={}  via={}  {}",
            o.site,
            o.node,
            o.class,
            o.via,
            if o.dry_run {
                "(DRY RUN — nothing executes)"
            } else {
                ""
            }
        ),
    )];
    // What the machine declares for its type, as the run record keeps it: a
    // tap's mode, and "inline, fail-closed" when the link depends on it.
    if let Ok(t) = targets::load(repo) {
        if let Ok(ty) = t.require(o.class) {
            for (line, at) in t.declarations(repo, ty, o.site, o.node)? {
                checks.push(row("declared", format!("{}: {line} ({at})", o.node)));
            }
        }
    }
    if o.dry_run {
        // A real run starts the PyYAML probe (GB-610) before the listing's.
        checks.push(row("probe-ran", yaml_probe().line()));
        checks.extend(listing_probes.iter().map(|l| row("probe-ran", l.clone())));
    }
    checks.extend(
        draw(&phases, o, crate::rungraph::charset())
            .into_iter()
            .map(|l| row("graph", l)),
    );
    crate::progress::graph(graph_event(&phases, o));
    // This machine's NetBird client, where it would make every ssh to the node
    // open a bare connection first: a warning, the run goes on.
    checks.extend(operator_ssh_warning(
        o.node,
        &o.address.into_iter().collect::<Vec<_>>(),
    ));
    // Before any host, once: the fresh-source check (contract C3), when a phase
    // in range plays. Its trunk is pinned on every phase, as standup pins it.
    let mut trunk: Option<String> = None;
    if phases.iter().any(|ph| {
        ph.n >= o.from
            && ph.n <= o.to
            && ph.kind != "MANUAL"
            && ph.cmd.contains("ansible-preflight.sh")
    }) {
        if o.dry_run {
            checks
                .extend(crate::fresh::release_tag_probe(repo).map(|c| row("probe-ran", c.line())));
            checks.push(row("probe", crate::fresh::command(repo).line()));
        } else {
            let f = crate::fresh::check(repo)?;
            let refused = f.refused();
            if !f.trunk.is_empty() {
                trunk = Some(f.trunk.clone());
            }
            checks.push(f.check);
            if refused {
                return Ok(Report::new("join-node", checks, EXIT_REFUSED));
            }
        }
    }
    let mut exit = EXIT_OK;
    // Each executed step is a row in <state_dir>/join-node-<site>-<node>-timings.tsv,
    // with standup's columns, and the summary gets standup's timing line.
    let (state_dir, timing_file) = (
        crate::settings::state_dir_abs(repo),
        format!("join-node-{}-{}-timings.tsv", o.site, o.node),
    );
    let mut timings: Vec<(u32, String, u64)> = Vec::new();
    let run_started = std::time::Instant::now();
    if o.via == "door" {
        let open = door_open_cmd(repo, o.env);
        checks.push(row("door", format!("=== Before phase 1: open the env door to {} — every play below goes through it (mgmt-hosts.ini + doors-groupvars.ini, never the mesh inventory too) ===", o.env)));
        checks.push(row("cmd", open.clone()));
        if !o.dry_run {
            crate::runner::phase("door", &format!("open the env door to {}", o.env), "");
            let status = Cmd::new("bash")
                .args(["-euo", "pipefail", "-c", &open])
                .current_dir(repo)
                .status()
                .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
            if !status.success() {
                checks.push(Check {
                    name: "failed".into(),
                    ok: false,
                    detail: format!(
                        "!! the env door to {} did not open — no phase has run",
                        o.env
                    ),
                    fix: Some(format!(
                        "{open} --status says why; then re-run: {resume} --from {}",
                        o.from.max(1)
                    )),
                });
                let mut r = Report::new("join-node", checks, EXIT_REFUSED);
                r.exit = EXIT_REFUSED;
                r.ok = false;
                return Ok(r);
            }
        }
    }
    // The node's SSH configuration and inventory line, for the phases before
    // it has a mesh address. Nothing is written when none of them runs.
    if o.via == "usb" && o.from <= 11 {
        let setup = usb_setup_cmd(repo, o);
        checks.push(row("usb", format!("=== Before phase 1: write the SSH configuration and the inventory line that reach {} over the Android debug bridge (phases 1 to 11; from phase 12 it is reached at its mesh address) ===", o.node)));
        checks.push(row("cmd", setup.clone()));
        if !o.dry_run {
            crate::runner::phase(
                "usb",
                &format!("write the SSH configuration for {} over USB", o.node),
                "",
            );
            let status = Cmd::new("bash")
                .args(["-euo", "pipefail", "-c", &setup])
                .current_dir(repo)
                .status()
                .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
            if !status.success() {
                checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! the SSH configuration for {} could not be written — no phase has run", o.node), fix: Some(format!("check the state directory ({}) is writable; then re-run: {resume} --from {}", crate::settings::state_dir_abs(repo), o.from.max(1))) });
                let mut r = Report::new("join-node", checks, EXIT_REFUSED);
                r.exit = EXIT_REFUSED;
                r.ok = false;
                return Ok(r);
            }
        }
    }
    // The registry token's store probes: a real run starts them with its first
    // play (registry_token::apply), so a dry run prints them there.
    let mut token_probes = if o.dry_run {
        crate::registry_token::dry_run_probes(repo)
    } else {
        Vec::new()
    };
    for ph in &phases {
        if ph.n < o.from || ph.n > o.to {
            continue;
        }
        let plays = ph.kind != "MANUAL" && ph.cmd.contains("ansible-preflight.sh");
        if plays {
            checks.extend(token_probes.drain(..).map(|l| row("probe", l)));
        }
        checks.push(row(
            "phase",
            format!("=== Phase {} [{}] {} ===", ph.n, ph.kind, ph.label),
        ));
        checks.push(row("cmd", ph.cmd.clone()));
        if o.dry_run {
            continue;
        }
        if ph.kind == "MANUAL" {
            checks.push(row(
                "note",
                format!(
                    "^ OPERATOR STEP — do the above, then re-run with --from {}",
                    ph.n + 1
                ),
            ));
            break;
        }
        crate::runner::phase(&ph.n.to_string(), &ph.label, "");
        let before: Vec<Option<Vec<u8>>> = ph
            .writes
            .iter()
            .map(|f| std::fs::read(repo.join(f)).ok())
            .collect();
        let t0 = std::time::Instant::now();
        let mut bash = phase_bash(repo, &ph.cmd, trunk.as_deref());
        // A play's hosts pull with the registry read token minted for it.
        if plays {
            crate::registry_token::apply(repo, &mut bash);
        }
        // A phase that calls goatbuilder calls this one, on PATH or not.
        if let (None, Ok(exe)) = (std::env::var_os("GOATBUILDER_BIN"), std::env::current_exe()) {
            bash.env("GOATBUILDER_BIN", exe);
        }
        let status = bash
            .status()
            .map_err(|e| goat_errors::coded("GB-320", format!("could not start bash: {e}")))?;
        // Timed as standup times its phases (standup::record_timing).
        let (secs, rc_now) = (t0.elapsed().as_secs(), status.code().unwrap_or(1));
        checks.push(row(
            "time",
            format!("phase {} took {secs}s (exit {rc_now})", ph.n),
        ));
        timings.push((ph.n, ph.label.clone(), secs));
        let cause = if status.success() {
            "ok".to_string()
        } else {
            crate::explain_phase::cause(
                "join-node",
                &ph.n.to_string(),
                crate::explain_phase::runner_log(&ph.n.to_string()).as_deref(),
            )
        };
        crate::standup::record_timing(
            &state_dir,
            &timing_file,
            ph.n,
            &ph.label,
            secs,
            rc_now,
            &cause,
        );
        // Each checkout file the phase changed, in the summary and the run
        // record, so a person sees the checkout changed and commits it.
        for (f, was) in ph.writes.iter().zip(before) {
            if std::fs::read(repo.join(f)).ok() != was {
                checks.push(row("wrote", format!("wrote {f} — review it and commit it")));
                crate::runner::wrote(f);
            }
        }
        if !status.success() {
            let rc = status.code().unwrap_or(1);
            checks.push(Check { name: "failed".into(), ok: false, detail: format!("!! Phase {} (\"{}\") FAILED — exit {rc} (GB-332). No later phase has run; the node is left partway through phase {}. `--dry-run` prints this phase's command and the gate that proves it.", ph.n, ph.label, ph.n), fix: Some(format!("fix the cause, then resume — every phase is idempotent: {resume} --from {}", ph.n)) });
            // F5: the phase's output, as the runner kept it, matched against
            // the error catalog (explain_phase::interpreted), as standup does.
            let id = ph.n.to_string();
            checks.extend(crate::explain_phase::interpreted(
                "join-node",
                &id,
                crate::explain_phase::runner_log(&id).as_deref(),
            ));
            exit = EXIT_REFUSED;
            break;
        }
    }
    if !o.dry_run && !timings.is_empty() {
        checks.push(row(
            "timings",
            crate::standup::timing_summary(&timings, run_started.elapsed().as_secs()),
        ));
    }
    // The read-only dashboard's sign-in, once the run has deployed it (a
    // real run that got through phase 13) or would (a dry run through 13).
    if o.to >= 13 && (o.dry_run || (exit == EXIT_OK && timings.iter().any(|t| t.0 >= 13))) {
        checks.extend(dashboard_sign_in(repo, o, &phases).map(|s| row("sign-in", s)));
    }
    // What the site does not run yet, in the plan and in a real run's summary alike.
    checks.extend(not_run(repo, o, Some(&phases)));
    if o.dry_run {
        checks.extend(crate::inputs::rows(&listed));
        let (needs, answers) = if o.via == "usb" {
            (
                "takes no --address: the phone is found over USB",
                "the phone answers over USB",
            )
        } else {
            ("needs --address", "the node answers over SSH at --address")
        };
        checks.push(row("footer", format!("PLAN complete. Remove --dry-run to execute ({needs}). Phase 1 checks that {answers}, and the run goes on to phase 15 with no operator step; a node that does not answer stops the run at phase 1 with GB-314: resume with --from 1. docs/tutorials/02-first-federated-node.md walks through it.")));
    }
    let mut r = Report::new("join-node", checks, EXIT_REFUSED);
    r.exit = exit;
    r.ok = exit == EXIT_OK;
    Ok(r)
}

#[cfg(test)]
mod tests {
    use super::super::tests::*;
    use super::*;

    /// A phone node and the USB transport are taken together, a node on a USB
    /// cable takes no --address, and a phone node joins: a site that is not a
    /// joiner is refused (GB-301). Each is refused before any phase is planned.
    #[test]
    fn a_phone_node_is_refused_without_usb_with_an_address_or_at_a_founder() {
        let t = joiner_checkout();
        let refusal = |o: &Options| {
            execute(t.path(), o)
                .err()
                .map(|e| e.to_string())
                .unwrap_or_default()
        };
        assert!(
            refusal(&opts("zagros-b", "phone", "zagros")).contains("--class phone with --via mesh")
        );
        assert!(refusal(&Options {
            via: "usb",
            ..opts("zagros-b", "core", "zagros")
        })
        .contains("--class core with --via usb"));
        assert!(refusal(&Options {
            via: "usb",
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "phone", "zagros")
        })
        .contains("a phone node has no LAN address"));
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        let founder = refusal(&Options {
            via: "usb",
            ..opts("zagros", "phone", "zagros")
        });
        assert!(
            founder.contains("GB-301") || founder.contains("a phone node joins a goatnet"),
            "{founder}"
        );
    }

    /// A phone peer is taken with the USB transport and no --address, as a
    /// phone node is; unlike a phone node it is not a site's core, so a
    /// founder site is not refused for it (GB-301 is the full member's).
    #[test]
    fn a_phone_peer_is_refused_without_usb_or_with_an_address_and_not_at_a_founder() {
        let t = joiner_checkout();
        let refusal = |o: &Options| {
            execute(t.path(), o)
                .err()
                .map(|e| e.to_string())
                .unwrap_or_default()
        };
        assert!(refusal(&opts("zagros-b", "phone-peer", "zagros"))
            .contains("--class phone-peer with --via mesh"));
        assert!(refusal(&Options {
            via: "usb",
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "phone-peer", "zagros")
        })
        .contains("a phone node has no LAN address"));
        let gvf = t.path().join("ops/ansible/group_vars/zagros_hosts");
        std::fs::create_dir_all(&gvf).unwrap();
        std::fs::write(gvf.join("vars.yml"), "goatnet_founder: true\n").unwrap();
        let founder = refusal(&Options {
            via: "usb",
            ..opts("zagros", "phone-peer", "zagros")
        });
        assert!(!founder.contains("GB-301"), "{founder}");
    }

    /// A run without --address is refused with GB-242 only when a phase in
    /// its range reaches the node at its LAN address: phases 1 to 11, and
    /// phase 14 through the env door. From phase 12 on over the mesh the node
    /// is reached at its mesh address, so a resume there needs no --address.
    #[test]
    fn a_run_from_phase_12_over_the_mesh_is_not_asked_for_an_address() {
        let t = joiner_checkout();
        let code = |o: &Options| {
            execute(t.path(), o).err().and_then(|e| {
                e.downcast_ref::<goat_errors::Coded>()
                    .map(|c| (c.code.clone(), e.to_string()))
            })
        };
        let run = |from, via| Options {
            dry_run: false,
            from,
            to: 15,
            via,
            ..opts("zagros-b", "core", "zagros")
        };
        // No SSH user is declared, so a run that passes the address check
        // stops at GB-251, before any host.
        let (c, msg) = code(&run(12, "mesh")).expect("refused before any host");
        assert_eq!(
            c, "GB-251",
            "a resume from 12 over the mesh is not asked for --address: {msg}"
        );
        let gb = t.path().join("ops/goatbuilder");
        std::fs::create_dir_all(&gb).unwrap();
        std::fs::write(gb.join("goatbuilder.yaml"), "deploy:\n  ssh_user: ops\n").unwrap();
        let (c, msg) = code(&run(1, "mesh")).expect("phase 1 reaches the LAN address");
        assert_eq!(c, "GB-242", "{msg}");
        assert!(msg.contains("phase 1 ("), "{msg}");
        let (c, msg) =
            code(&run(12, "door")).expect("through the door phase 14 reaches the LAN address");
        assert_eq!(c, "GB-242", "{msg}");
        assert!(msg.contains("phase 14 ("), "{msg}");
    }

    /// GBI-26: a joining site's run that deploys its read-only NetBird
    /// dashboard ends with the sign-in step: the dashboard's address, the
    /// founder's login (no bootstrap password at a joiner), and the one
    /// /etc/hosts line with the four names a sign-in resolves under
    /// `<site_id>.<site_dns_zone>`, at the node's mesh address once phase 10
    /// has recorded it. A run that deploys no dashboard prints no such step.
    #[test]
    fn a_read_only_joiners_run_ends_with_the_dashboard_sign_in() {
        let t = joiner_checkout();
        let gvd = t.path().join("ops/ansible/group_vars");
        let gv = gvd.join("zagros_b_hosts/vars.yml");
        let base = format!(
            "{}site_id: zagros-b\nauth_audience: zagros-b-mgmt\ngoatnet_hub_site: zagros\n",
            std::fs::read_to_string(&gv).unwrap()
        );
        std::fs::write(gvd.join("zagros_hosts/vars.yml"), "site_id: zagros\n").unwrap();
        std::fs::write(
            gvd.join("zagros_hosts/hub.yml"),
            "goatnet_hub_site: zagros\n",
        )
        .unwrap();
        fake_model(
            t.path(),
            r#"{"netbird-dashboard": {"present": true, "class": "mgmt", "hosts": ["node-x"], "gap": null}}"#,
        );
        let o = opts("zagros-b", "core", "zagros");
        let sign_in = |o: &Options| {
            execute(t.path(), o)
                .unwrap()
                .checks
                .into_iter()
                .filter(|c| c.name == "sign-in")
                .map(|c| c.detail)
                .collect::<Vec<_>>()
        };
        let names = "dashboard.zagros-b.zagros.example.org mgmt.zagros-b.zagros.example.org oauth2.zagros-b.zagros.example.org auth.zagros-b.zagros.example.org";

        // No dashboard at the site: no sign-in step.
        std::fs::write(&gv, &base).unwrap();
        assert!(sign_in(&o).is_empty(), "{:?}", sign_in(&o));

        // The read-only dashboard: before phase 10 records the node's mesh
        // address, the line says where it comes from.
        std::fs::write(&gv, format!("{base}netbird_dashboard_read_only: true\n")).unwrap();
        let rows = sign_in(&o);
        assert_eq!(rows.len(), 1, "{rows:?}");
        assert!(
            rows[0].contains(
                "https://dashboard.zagros-b.zagros.example.org/ with the login you use at zagros"
            ),
            "{}",
            rows[0]
        );
        assert!(
            rows[0].contains("no bootstrap password") && !rows[0].contains(".bootstrap-passwords"),
            "{}",
            rows[0]
        );
        assert!(rows[0].contains(&format!("'<node-x's mesh address, which phase 10 records in ops/ansible/inventory/mgmt-hosts-mesh.ini> {names}'")), "{}", rows[0]);

        // Once the mesh inventory gives the node its address, the line carries it.
        std::fs::write(
            t.path().join("ops/ansible/inventory/mgmt-hosts-mesh.ini"),
            "[zagros_b_hosts]\nnode-x ansible_host=100.64.0.7\n",
        )
        .unwrap();
        let rows = sign_in(&o);
        assert!(
            rows[0].ends_with(&format!("'100.64.0.7 {names}'")),
            "{}",
            rows[0]
        );

        // A plan that stops before phase 13 deploys nothing, so says nothing.
        assert!(sign_in(&Options {
            to: 12,
            ..opts("zagros-b", "core", "zagros")
        })
        .is_empty());
    }

    /// `--via door` gives every play the base inventory and the door override,
    /// never the mesh override too, and the plan opens with the door step.
    /// Under `--progress json` join-node's graph is one event: a node per phase
    /// with join-node-dag.yaml's id, the first step's label, and the chain of
    /// phases as edges in both modes.
    #[test]
    fn join_node_graph_event_is_its_chain_of_phases() {
        use crate::standup::GraphView;
        let ph = |n: u32, label: &str| Phase {
            n,
            kind: "A",
            label: label.into(),
            cmd: "true".into(),
            writes: Vec::new(),
        };
        let phases = vec![
            ph(1, "the node answers"),
            ph(2, "seed the SSH key"),
            ph(2, "the key works"),
            ph(13, "the type's plays"),
        ];
        for parallel in [false, true] {
            let g = graph_event(
                &phases,
                &Options {
                    parallel,
                    graph: GraphView::Main,
                    ..opts("zagros", "core", "zagros")
                },
            );
            assert_eq!(g["mode"], if parallel { "max-speed" } else { "sequential" });
            let ids: Vec<&str> = g["nodes"]
                .as_array()
                .unwrap()
                .iter()
                .map(|n| n["id"].as_str().unwrap())
                .collect();
            assert_eq!(ids, ["phase-1", "phase-2", "phase-13"]);
            assert_eq!(g["nodes"][1]["label"], "seed the SSH key");
            assert_eq!(
                g["edges"],
                serde_json::json!([["phase-1", "phase-2"], ["phase-2", "phase-13"]])
            );
        }
    }

    #[test]
    fn join_node_draws_its_chain_in_each_mode() {
        use crate::standup::GraphView;
        let ph = |n: u32, label: &str| Phase {
            n,
            kind: "A",
            label: label.into(),
            cmd: "true".into(),
            writes: Vec::new(),
        };
        let phases = vec![
            ph(1, "the node answers"),
            ph(2, "seed the SSH key"),
            ph(2, "the key works"),
            ph(13, "the type's plays"),
        ];
        let o = |parallel: bool, graph: GraphView| Options {
            parallel,
            graph,
            ..opts("zagros", "core", "zagros")
        };
        let a = crate::rungraph::Charset::Ascii;
        assert_eq!(
            draw(&phases, &o(false, GraphView::Main), a),
            [
                "graph: join-node node-x, mode sequential, main stages",
                "*   1  the node answers",
                "*   2  seed the SSH key (2 steps)",
                "*  13  the type's plays"
            ]
        );
        assert_eq!(
            draw(&phases, &o(true, GraphView::Main), a),
            [
                "graph: join-node node-x, mode max-speed, main stages",
                "       (a chain: max-speed runs the order sequential does)",
                "*   1  the node answers",
                "*   2  seed the SSH key (2 steps)",
                "*  13  the type's plays"
            ]
        );
        assert_eq!(
            draw(&phases, &o(false, GraphView::Detailed), a),
            [
                "graph: join-node node-x, mode sequential, detailed",
                "    1  the node answers",
                "*      the node answers",
                "|   2  seed the SSH key (2 steps)",
                "*      seed the SSH key",
                "*      the key works",
                "|  13  the type's plays",
                "*      the type's plays"
            ]
        );
    }

    /// join-node is judged by the fresh-source check once, before its first
    /// play, as standup is: a dry run names the check, and every phase runs
    /// with the trunk it pinned, so a checkout at this build's release tag is
    /// judged against the tag at every play too.
    #[test]
    fn join_node_runs_the_fresh_source_check_first_and_pins_its_trunk() {
        let t = joiner_checkout();
        let o = Options {
            address: Some("192.0.2.9"),
            ..opts("zagros-b", "core", "zagros")
        };
        let r = execute(t.path(), &o).unwrap();
        let probe = r
            .checks
            .iter()
            .position(|c| c.name == "probe" && c.detail.contains("fresh-source.sh --repo"));
        let first = r.checks.iter().position(|c| c.name == "phase");
        assert!(
            probe.is_some() && probe < first,
            "{:?}",
            r.checks
                .iter()
                .map(|c| format!("{} {}", c.name, c.detail))
                .collect::<Vec<_>>()
        );
        let c = phase_bash(
            t.path(),
            "true",
            Some("0123456789abcdef0123456789abcdef01234567"),
        );
        assert!(c.get_envs().any(|(k, v)| k == crate::fresh::TRUNK_ENV
            && v == Some(std::ffi::OsStr::new(
                "0123456789abcdef0123456789abcdef01234567"
            ))));
        let c = phase_bash(t.path(), "true", None);
        assert!(!c.get_envs().any(|(k, _)| k == crate::fresh::TRUNK_ENV));
    }

    /// A dry run prints the clock step in phase 3, after the config preflight
    /// and before phase 4 masks the apt timers, and runs nothing.
    #[test]
    fn a_dry_run_prints_the_clock_step_before_anything_on_the_node_changes() {
        let t = joiner_checkout();
        let r = execute(t.path(), &opts("zagros-b", "core", "zagros")).unwrap();
        let rows: Vec<&str> = r.checks.iter().map(|c| c.detail.as_str()).collect();
        let at = |needle: &str| {
            rows.iter()
                .position(|d| d.contains(needle))
                .unwrap_or_else(|| panic!("no row {needle}"))
        };
        assert!(
            at("standup-config-preflight.py") < at("join-node-clock-check.py")
                && at("join-node-clock-check.py") < at("=== Phase 4 ")
        );
        assert!(
            rows[at("join-node-clock-check.py") - 1]
                .starts_with("=== Phase 3 [GATE] the node's clock"),
            "{rows:?}"
        );
        assert!(
            rows.iter()
                .all(|d| !d.contains(">> clock:") && !d.contains("GB-297")),
            "a dry run reads no clock"
        );
    }
}
