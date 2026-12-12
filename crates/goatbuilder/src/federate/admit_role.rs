//! Phase 10's admission on a core deployed by the goat-zenoh role
//! (docs/design/goatbuilder.md, "Admission on a goat-zenoh role core").
//!
//! A core the goat-zenoh role deploys is already declared: an inventory group
//! of the site inventory whose group_vars configure the role, the play that
//! runs the role (the fleet pin of the component whose image variable those
//! group_vars set, `deploy_playbook:`), and the role's own `site_id`. This
//! finds that declaration, so admission restarts the core by running the
//! role's play on that group with `-e target=<group> -e site_id=<site_id>`
//! (`--check --diff` for the dry run), with no restart command typed for it.
//!
//! Used only when the deployment names no route of its own (FED_CORE_PLAY or
//! FED_CORE_RESTART stay overrides). Nothing found: admission asks for those
//! settings as before. Found but not resolvable (several groups, no
//! `site_id`, no play): refused with GB-236, naming what was looked for and
//! where.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

/// The goat-zenoh role's `zenoh_identity_model` for a core that renders its
/// whole access control from the role's template (no org fragment).
pub const SLOT_POOL: &str = "per-uuid-slot-pool";

/// The diff an `ansible-playbook --check --diff` run printed for the file
/// `path`: every block from its `--- before: <path>` line up to the task's
/// result line (`changed:`, `ok:`, `fatal:` ...), the next task or the next
/// diff, with trailing blank lines taken out and nothing else: every ansible
/// call admission makes runs with colour off ([`ANSIBLE_ENV`]), and a control
/// byte in a diff is refused ([`render_diff`]), never edited away. The lines a
/// hunk's `@@` header counts are the hunk's whatever they read like, and a
/// next diff starts only with Ansible's `--- before` / `+++ after` pair, so a
/// configuration line that reads like a header stays in. Ansible names
/// the rendered side by a temporary path that differs on every run, so its
/// `+++ after: <path>` line is kept as `+++ after` alone: the same inputs
/// give the same text. Empty when the run would not change the file.
pub fn file_diff(output: &str, path: &str) -> String {
    let start = format!("--- before: {path}");
    // Ansible's own lines start at the first column; a line of the diff
    // starts with ' ', '+', '-', '@' or '\\', so a configuration line that
    // reads like one ("ok: [", "TASK [") never ends the block.
    let ends = |l: &str| {
        [
            "changed: [",
            "ok: [",
            "fatal: [",
            "failed: [",
            "skipping: [",
        ]
        .iter()
        .any(|p| l.starts_with(p))
            || l.starts_with("TASK [")
            || l.starts_with("RUNNING HANDLER [")
            || l.starts_with("PLAY ")
            || l.starts_with("--- before")
    };
    let mut out = String::new();
    let mut block: Option<Vec<&str>> = None;
    let all: Vec<&str> = output.split('\n').collect();
    let kinds = line_kinds(&all);
    for (i, &line) in all.iter().enumerate() {
        if let Some(b) = block.as_mut() {
            if kinds[i] == LineKind::Hunk {
                b.push(line);
                continue;
            }
            // A new file's diff starts only with Ansible's header pair.
            if !(kinds[i] == LineKind::Header || (ends(line) && !line.starts_with("--- before"))) {
                b.push(if b.len() == 1 && line.starts_with("+++ after") {
                    "+++ after"
                } else {
                    line
                });
                continue;
            }
            while b.last().is_some_and(|l| l.trim().is_empty()) {
                b.pop();
            }
            for l in b.drain(..) {
                out.push_str(l);
                out.push('\n');
            }
            block = None;
        }
        if kinds[i] == LineKind::Header && line == start {
            block = Some(vec![line]);
        }
    }
    if let Some(mut b) = block {
        while b.last().is_some_and(|l| l.trim().is_empty()) {
            b.pop();
        }
        for l in b {
            out.push_str(l);
            out.push('\n');
        }
    }
    out
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum LineKind {
    /// A hunk's `@@` line, or one of the lines its header counts.
    Hunk,
    /// Ansible's `--- before: <path>` line, followed by `+++ after`.
    Header,
    Other,
}

/// What each line of a dry run's output is. The lines a hunk's `@@` header
/// counts are the hunk's whatever they read like (a removed configuration
/// line "-- before: x" next to an added "++ after: y" prints as a header
/// pair), so only a `--- before` / `+++ after` pair outside them starts a
/// file's diff.
fn line_kinds(all: &[&str]) -> Vec<LineKind> {
    let at = regex::Regex::new(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@").expect("regex");
    let mut owed = (0usize, 0usize);
    all.iter()
        .enumerate()
        .map(|(i, l)| {
            if owed != (0, 0) {
                match l.chars().next() {
                    Some('-') => owed.0 = owed.0.saturating_sub(1),
                    Some('+') => owed.1 = owed.1.saturating_sub(1),
                    Some('\\') => {}
                    _ => owed = (owed.0.saturating_sub(1), owed.1.saturating_sub(1)),
                }
                return LineKind::Hunk;
            }
            if let Some(c) = at.captures(l) {
                let n = |m: Option<regex::Match>| m.map_or(1, |m| m.as_str().parse().unwrap_or(0));
                owed = (n(c.get(1)), n(c.get(2)));
                return LineKind::Hunk;
            }
            if l.starts_with("--- before")
                && all.get(i + 1).is_some_and(|n| n.starts_with("+++ after"))
            {
                LineKind::Header
            } else {
                LineKind::Other
            }
        })
        .collect()
}

/// `ANSIBLE_MAX_DIFF_SIZE` for the core router's dry runs. Ansible prints no
/// diff for a file larger than 104448 bytes by default ("diff skipped"), and a
/// slot-pool core's configuration renders larger than that.
pub const MAX_DIFF_SIZE: &str = "16777216";

/// What every ansible call admission makes on the core runs under, so the
/// output read is the text Ansible renders in the form this module reads:
/// colour off (`ANSIBLE_NOCOLOR=1`, and `ANSIBLE_FORCE_COLOR=0`, since a
/// forced colour wins over `ANSIBLE_NOCOLOR` in ansible-core 2.20 and an
/// environment value overrides an ansible.cfg's `force_color`); the default
/// stdout callback, with skipped hosts shown (so a skipped render is seen),
/// no check-mode markers and no task arguments in banners; results as JSON;
/// verbosity 0. An ESC anywhere in the output is refused all the same
/// ([`render_diff`]): that refusal is what holds whatever the configuration.
pub const ANSIBLE_ENV: &str = "env -u ANSIBLE_VERBOSITY ANSIBLE_NOCOLOR=1 ANSIBLE_FORCE_COLOR=0 \
ANSIBLE_STDOUT_CALLBACK=default ANSIBLE_DISPLAY_SKIPPED_HOSTS=true ANSIBLE_CHECK_MODE_MARKERS=false \
ANSIBLE_DISPLAY_ARGS_TO_STDOUT=false ANSIBLE_CALLBACK_RESULT_FORMAT=json \
OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES";

/// The tag of the goat-zenoh tasks admission runs ([`ADMIT_TASKS`]): both
/// of its dry runs and its restart run `--tags zenoh-admit`, never the whole
/// role, so a task outside the subset (the CA bundle and trust roots, the
/// image, the orphaned-store record, the rollback ledger) never runs under
/// an admission. The compose file's render is in the subset, as a task that
/// must not change ([`TaskClass::Fixed`]): the restart reads it.
pub const ADMIT_TAG: &str = "zenoh-admit";

/// The play the subset is listed for: the fleet pins' deploy play for the
/// router. Admission refuses a core whose pins name another.
pub const ADMIT_PLAY: &str = "zenoh-deploy.yml";
/// A door's inventory: the door's group variables over the site's groups,
/// with no machine of its own ([`RoleCore::inventory_args`]).
const DOOR_INVENTORY: &str = "inventory/doors-groupvars.ini";

/// What a task of the subset may do to the core host.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskClass {
    /// Nothing: a fact, an assertion, a stat, a slurp, or a read that runs
    /// in check mode and never reports a change.
    Read,
    /// Render the core's configuration, which admission shows and binds.
    Render,
    /// Deliver the router leaf certificate or key admission places.
    Leaf,
    /// Render a file the restart uses that admission does not change (the
    /// compose file): it runs so the subset fails on what it cannot render,
    /// and any change it reports is refused.
    Fixed,
    /// Notify the restart, on admission's own run only
    /// ([`ADMIT_RESTART_VAR`]).
    Restart,
}

/// The extra variable admission's restart passes (`=true`), and only it:
/// the role's `Admission | restart the router on an admission's run` task
/// notifies the restart when it is set, so the router is recreated even when
/// the render and the leaf change nothing (a re-run after a failed restart).
pub const ADMIT_RESTART_VAR: &str = "goat_zenoh_admit_restart";

/// The extra variable that owes the router's restart (`=true`): the role's
/// restart handler writes the core's mark in /var/lib/goat/restart-owed
/// instead of recreating the router, and the last play of
/// peering-republisher.yml restarts it beside the edge and the republisher.
pub const RESTART_OWED_VAR: &str = "goat_zenoh_restart_owed";

/// The render task's name.
pub const RENDER_TASK: &str = "Render zenoh config.json5 directly (slot-pool mode)";

/// Every task that carries [`ADMIT_TAG`], as (role, name, class); the role is
/// empty for the play's own tasks. A unit test reads the role and the play
/// and fails on any tagged task not listed here, so a new one cannot join the
/// subset unexamined.
pub const ADMIT_TASKS: &[(&str, &str, TaskClass)] = &[
    (
        "",
        "Read the host's network facts afresh (the mesh interface may be minutes old)",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | edge-queryable lockdown carries its re-grants",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | the data router listens on its NetBird address",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | every fabric-wide read grant is a complete, reviewable line",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | no cross-tenant shape is the fabric-wide grant in disguise",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | no partner anchor holds the fabric-wide read",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | with several sovereign peerings, each reads its own sets only",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | a sovereign read narrowed to sets keeps its interest on the wire name",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | flatten the pre-cut partner slot ranges (ADR 1138)",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | no pre-cut partner slot holds the fabric-wide read",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | lazy storage — read the live slot set from the portal registry",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | lazy storage — refuse to render an anchor list that is not the live one",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Pre-flight | slot-pool salt must be non-empty in per-uuid-slot-pool mode",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Deliver the goatnet's router leaf cert to host",
        TaskClass::Leaf,
    ),
    (
        "goat-zenoh",
        "Deliver the goatnet's router leaf key to host",
        TaskClass::Leaf,
    ),
    (
        "goat-zenoh",
        "F-258 | resolve identity-model branch",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "GHSA-rr3p | read the portal's slot fragment",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "GHSA-rr3p | refuse to render slot subjects without the fragment",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "GHSA-rr3p | refuse an empty slot fragment",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "GHSA-rr3p | carry the fragment into the render",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "GHSA-rr3p | the fragment's digest matches its content and it declares every pool slot",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Lazy storage | discover active slot anchors (dirs holding rocksdb data)",
        TaskClass::Read,
    ),
    (
        "goat-zenoh",
        "Lazy storage | set zenoh_active_slot_anchors from discovery",
        TaskClass::Read,
    ),
    ("goat-zenoh", RENDER_TASK, TaskClass::Render),
    (
        "goat-zenoh",
        "Admission | restart the router on an admission's run",
        TaskClass::Restart,
    ),
    (
        "goat-zenoh",
        "Render zenoh docker-compose.yml",
        TaskClass::Fixed,
    ),
    (
        "goat-zenoh",
        "An owed restart refuses a changed compose file",
        TaskClass::Read,
    ),
];

/// The role's handlers the render and the leaf notify: they run whatever the
/// tags, after the subset, only on the restart (skipped in check mode).
pub const RESTART_HANDLERS: &[&str] = &[
    "Restart zenoh router",
    "Wait for zenoh router after restart",
    "Owe zenoh router restart",
];

/// Whether a task or handler (`role : name` banner) may report a change in
/// admission's runs: the render, the leaf, and the restart handlers.
fn change_allowed(role: &str, name: &str, handler: bool) -> bool {
    if handler {
        return role == "goat-zenoh" && RESTART_HANDLERS.contains(&name);
    }
    ADMIT_TASKS.iter().any(|(r, n, c)| {
        *r == role
            && *n == name
            && matches!(c, TaskClass::Render | TaskClass::Leaf | TaskClass::Restart)
    })
}

/// The diff of `path` from a slot-pool role core's dry run ([`file_diff`]),
/// read from the role's render task (its banner `goat-zenoh : <name>`,
/// whole). Refused, with the reason: an ESC anywhere in the output, and any
/// other control byte but tab in a diff it printed; a task or handler that
/// reports a change other than the render, the leaf ([`ADMIT_TASKS`]) and the
/// restart handlers ([`RESTART_HANDLERS`]); a diff
/// Ansible skipped ("diff skipped"), the render task skipped on the host, a
/// render that changes a file other than `path`, and a render that reports a
/// change but prints no diff of `path`.
pub fn render_diff(output: &str, path: &str) -> Result<String, String> {
    // The render task's own output: from its `TASK [` line to the next task.
    let mut render = false;
    let mut seen = false;
    let mut changed = false;
    let mut task = String::new();
    let mut allowed = false;
    let all: Vec<&str> = output.split('\n').collect();
    // Colour is off for every call; an escape anywhere means it is not, and
    // a coloured header or result line would not be read as one.
    if let Some(i) = all.iter().position(|l| l.contains('\u{1b}')) {
        return Err(format!(
            "the dry run's output holds the control character U+001B (an escape sequence) on its line {} ({}), though ansible runs with colour off; it cannot be read as printed",
            i + 1,
            all[i].escape_debug()
        ));
    }
    let kinds = line_kinds(&all);
    for (i, &l) in all.iter().enumerate() {
        let in_diff = kinds[i] != LineKind::Other || (i > 0 && kinds[i - 1] == LineKind::Header);
        if in_diff {
            if let Some(c) = l.chars().find(|c| c.is_control() && *c != '\t') {
                return Err(format!(
                    "the dry run's diff holds the control character U+{:04X} on its output line {} ({}), which the router reads as part of the text and a reader of the diff does not see",
                    c as u32,
                    i + 1,
                    l.escape_debug()
                ));
            }
        }
        if kinds[i] == LineKind::Hunk {
            continue;
        }
        if l.starts_with("TASK [") || l.starts_with("RUNNING HANDLER [") || l.starts_with("PLAY ") {
            // `TASK [<role> : <name>] ****`, read whole: the role and the name.
            let inner = l
                .split_once('[')
                .and_then(|(_, r)| r.rsplit_once(']'))
                .map(|(n, _)| n)
                .unwrap_or_default();
            task = (*inner).to_string();
            let (role, name) = inner.split_once(" : ").unwrap_or(("", inner));
            let handler = l.starts_with("RUNNING HANDLER [");
            allowed = !l.starts_with("PLAY ") && change_allowed(role, name, handler);
            render = l.starts_with("TASK [") && role == "goat-zenoh" && name == RENDER_TASK;
            seen |= render;
            continue;
        }
        if l.starts_with("changed: [") && !allowed {
            return Err(format!(
                "the role's dry run also changes '{task}' ({}), which the restart would apply and this admission neither shows nor places; only the render, the router leaf and the restart may change",
                l.trim_end(),
            ));
        }
        if !render {
            continue;
        } else if l.contains("diff skipped") {
            return Err(format!(
                "Ansible printed no diff of {path} ('{}'), so what the core would load cannot be shown",
                l.trim()
            ));
        } else if l.starts_with("skipping: [") {
            return Err(format!(
                "the role skipped rendering {path} on the core host ('{}'), so it would not load these rules",
                l.trim()
            ));
        } else if let Some(p) = l
            .strip_prefix("--- before: ")
            .filter(|_| kinds[i] == LineKind::Header)
        {
            if p.trim_end() != path {
                return Err(format!(
                    "the role's render changes {} where the core's configuration is {path}",
                    p.trim_end()
                ));
            }
        } else if l.starts_with("changed: [") {
            changed = true;
        }
    }
    if !seen {
        return Err(format!(
            "the role's dry run ran no task rendering {path} (\"Render zenoh config.json5\")"
        ));
    }
    let diff = file_diff(output, path);
    if changed && diff.is_empty() {
        return Err(format!(
            "the role's render of {path} reports a change but Ansible printed no diff of it"
        ));
    }
    Ok(diff)
}

/// The certificates of a PEM bundle, as (`sha256:<hex of the DER>`,
/// subject), in the bundle's order. Refused: a bundle that holds no
/// certificate, and a PEM block that is not one.
pub fn pem_certs(pem: &[u8]) -> Result<Vec<(String, String)>, String> {
    let mut out = Vec::new();
    for (i, p) in x509_parser::pem::Pem::iter_from_buffer(pem).enumerate() {
        let p = p.map_err(|e| format!("its PEM block {} does not parse ({e})", i + 1))?;
        if p.label != "CERTIFICATE" {
            return Err(format!(
                "its PEM block {} is a {}, not a certificate",
                i + 1,
                p.label
            ));
        }
        let c = p
            .parse_x509()
            .map_err(|e| format!("its certificate {} does not parse ({e})", i + 1))?;
        out.push((super::confirm::sha256(&p.contents), c.subject().to_string()));
    }
    if out.is_empty() {
        return Err("it holds no certificate".into());
    }
    Ok(out)
}

/// The CA bundle a rendered configuration makes the router load: its
/// `transport.link.tls.root_ca_certificate`. Refused: a render that names
/// none, and one that carries another root anywhere, as a key or inside a
/// string (an endpoint's `#root_ca_certificate_file=`, `_raw=` or
/// `_base64=` option, which Zenoh reads per endpoint); mTLS not exactly on,
/// globally or on an endpoint; and a listen or connect endpoint, in the list
/// or the per-mode form, that is not `tls/` or `quic/`.
pub fn rendered_root_ca(text: &str) -> Result<String, String> {
    use super::acl_entries::{Kind, Node};
    let root = super::acl_entries::parse(text)?;
    fn walk(n: &Node, path: &str) -> Result<(), String> {
        match &n.kind {
            Kind::Object(m) => {
                for (k, v) in m {
                    let p = format!("{path}.{k}");
                    if k.starts_with("root_ca_certificate")
                        && p != ".transport.link.tls.root_ca_certificate"
                    {
                        return Err(format!("the render sets {} ({}), a trust root besides the CA bundle admission binds", &p[1..], k));
                    }
                    walk(v, &p)?;
                }
            }
            Kind::Array(a) => {
                for v in a {
                    walk(v, path)?;
                }
            }
            Kind::Scalar(serde_json::Value::String(s)) => {
                if s.contains("enable_mtls") {
                    // An endpoint's options follow its '#', ';'-separated
                    // key=value pairs: enable_mtls must be one of them, once,
                    // and exactly true.
                    let opts: Vec<&str> = s
                        .split_once('#')
                        .map(|(_, o)| o.split(';').collect())
                        .unwrap_or_default();
                    let vals: Vec<&str> = opts
                        .iter()
                        .filter_map(|o| o.split_once('='))
                        .filter(|(k, _)| *k == "enable_mtls")
                        .map(|(_, v)| v)
                        .collect();
                    if s.matches("enable_mtls").count() != 1 || vals != ["true"] {
                        return Err(format!(
                            "the render's {} holds '{s}', whose enable_mtls option is not exactly one enable_mtls=true: mTLS off on that endpoint means its peers present no certificate, so no subject's CN matches",
                            &path[1..]
                        ));
                    }
                }
                for o in [
                    "root_ca_certificate_file",
                    "root_ca_certificate_raw",
                    "root_ca_certificate_base64",
                ] {
                    if s.contains(o) {
                        return Err(format!(
                            "the render's {} holds '{s}', whose {o} option gives Zenoh a trust root besides the CA bundle admission binds",
                            &path[1..]
                        ));
                    }
                }
            }
            Kind::Scalar(_) => {}
        }
        Ok(())
    }
    walk(&root, "")?;
    // Every link the router listens on or dials is TLS or QUIC: a tcp/,
    // ws/ or other endpoint carries no certificate.
    for k in ["listen", "connect"] {
        let Some(e) = root.get(k).and_then(|n| n.get("endpoints")) else {
            continue;
        };
        let mut eps: Vec<&Node> = Vec::new();
        match &e.kind {
            Kind::Array(a) => eps.extend(a),
            Kind::Object(m) => {
                for (mode, v) in m {
                    match &v.kind {
                        Kind::Array(a) => eps.extend(a),
                        _ => {
                            return Err(format!(
                                "the render's {k}.endpoints.{mode} is not a list of endpoints"
                            ))
                        }
                    }
                }
            }
            _ => {
                return Err(format!(
                    "the render's {k}.endpoints is neither a list nor a list per mode"
                ))
            }
        }
        for n in eps {
            let s = n.str().ok_or_else(|| {
                format!("the render's {k}.endpoints holds an endpoint that is not a string")
            })?;
            if !(s.starts_with("tls/") || s.starts_with("quic/")) {
                return Err(format!(
                    "the render's {k}.endpoints holds '{s}', which is not a tls/ or quic/ endpoint: its peers present no certificate, so no subject's CN matches"
                ));
            }
        }
    }
    let tls = root
        .get("transport")
        .and_then(|n| n.get("link"))
        .and_then(|n| n.get("tls"));
    let ca: String = tls
        .and_then(|n| n.get("root_ca_certificate"))
        .and_then(|n| n.str())
        .map(String::from)
        .ok_or("the render sets no transport.link.tls.root_ca_certificate, so the CA bundle the router loads is not known")?;
    if !matches!(
        tls.and_then(|n| n.get("enable_mtls")).map(|n| &n.kind),
        Some(Kind::Scalar(serde_json::Value::Bool(true)))
    ) {
        return Err("the render does not set transport.link.tls.enable_mtls: true, so the router's peers need present no certificate and no subject's CN matches".into());
    }
    Ok(ca)
}

/// The top-level keys the role's `templates/docker-compose.yml.j2` writes.
pub const COMPOSE_TOP_KEYS: [&str; 1] = ["services"];

/// The keys the template writes for its one service. Nothing else (an
/// `entrypoint`, `configs`, `secrets`, `env_file`, `volumes_from`,
/// `extends`) is accepted: each can change what the router runs or reads.
pub const COMPOSE_SERVICE_KEYS: [&str; 11] = [
    "command",
    "container_name",
    "deploy",
    "environment",
    "healthcheck",
    "image",
    "labels",
    "ports",
    "restart",
    "ulimits",
    "volumes",
];

/// The volume modes the template writes (a volume without one is
/// read-write).
pub const COMPOSE_VOLUME_MODES: [&str; 1] = ["ro"];

/// The router's command as the template writes it.
pub const COMPOSE_COMMAND: [&str; 2] = ["--config", "/etc/zenoh/config.json5"];

/// The environment variables the template sets.
pub const COMPOSE_ENVIRONMENT: [&str; 2] = ["RUST_LOG", "ZENOH_RUNTIME"];

/// The environment variables the template sets only under a condition,
/// after [`COMPOSE_ENVIRONMENT`] and in this order, each present or not:
/// `GOAT_ZENOH_KX_PQ_ONLY` when the role's `goat_zenoh_kx_pq_only` is on
/// (ADR 1305 decision 5 step 3), and `GOAT_ZENOH_ACL_RELOAD_FILE` when its
/// `goat_zenoh_acl_reload_signal` is on (the file a SIGHUP reloads the access
/// list from). Each value is the template's literal, which [`compose_shape`]
/// holds it to.
pub const COMPOSE_ENVIRONMENT_OPTIONAL: [&str; 2] =
    ["GOAT_ZENOH_KX_PQ_ONLY", "GOAT_ZENOH_ACL_RELOAD_FILE"];

/// The volumes of a compose file's one service, as (host source, container
/// target), once the file is shown to have the template's shape and no
/// more. Refused: a `$` anywhere (Compose interpolates it), a YAML anchor,
/// alias or merge key, a top-level key or a service key the template does
/// not write, a second service, a command other than the template's, an
/// environment other than its two keys (and its conditional one after them)
/// or a value holding a quote or a line break, a volume not written `source:target[:mode]` or with a relative
/// source, and two volumes with one target (Compose keeps the last).
pub fn compose_mounts(text: &str) -> Result<Vec<(String, String)>, String> {
    if text.contains('$') {
        return Err("it holds a '$', which Compose interpolates".into());
    }
    // A YAML tag (`!!binary`, `!!str`, Compose's `!reset` and `!override`,
    // `!<...>`, any `!name`) changes what Compose reads from what serde_yaml
    // gives: `!!binary` is decoded by Compose and then interpolated, `!reset`
    // drops the value. The role's template writes no '!', so any is refused.
    if let Some(l) = text.lines().find(|l| l.contains('!')) {
        return Err(format!(
            "it holds a '!', which starts a YAML tag Compose reads otherwise ({}); the role's template writes none",
            l.trim()
        ));
    }
    let d: serde_yaml::Value =
        serde_yaml::from_str(text).map_err(|e| format!("it is not YAML ({e})"))?;
    // A YAML escape (`\x24`, `\u0024`) gives a '$' the text does not show:
    // every parsed key and value is read for one too.
    fn dollar(v: &serde_yaml::Value) -> Option<String> {
        match v {
            serde_yaml::Value::String(s) if s.contains('$') => Some(s.clone()),
            serde_yaml::Value::Sequence(s) => s.iter().find_map(dollar),
            serde_yaml::Value::Mapping(m) => {
                m.iter().find_map(|(k, v)| dollar(k).or_else(|| dollar(v)))
            }
            serde_yaml::Value::Tagged(t) => dollar(&t.value),
            _ => None,
        }
    }
    fn nul(v: &serde_yaml::Value) -> bool {
        match v {
            serde_yaml::Value::String(s) => s.contains('\0'),
            serde_yaml::Value::Sequence(s) => s.iter().any(nul),
            serde_yaml::Value::Mapping(m) => m.iter().any(|(k, v)| nul(k) || nul(v)),
            serde_yaml::Value::Tagged(t) => nul(&t.value),
            _ => false,
        }
    }
    if let Some(s) = dollar(&d) {
        return Err(format!(
            "it holds '{s}', whose '$' (written as a YAML escape) Compose interpolates"
        ));
    }
    // A NUL, raw or as an escape, is read by serde_yaml and refused by
    // Compose at the restart.
    if text.contains('\0') || nul(&d) {
        return Err("it holds a NUL, which Compose refuses".into());
    }
    // serde_yaml applies anchors and aliases and keeps a merge key as a key,
    // while Compose applies the merge: the text is read for each, in block
    // and flow style, at every YAML line break, and for a directive.
    if let Some((what, l)) = yaml_indicator(text) {
        return Err(format!(
            "it uses {what} ({l}); the role's template writes none"
        ));
    }
    let m = d.as_mapping().ok_or("it is not a mapping")?;
    for k in m.keys() {
        let k = k.as_str().unwrap_or("?");
        if !COMPOSE_TOP_KEYS.contains(&k) {
            return Err(format!(
                "it sets the top-level key {k}, which the role's template does not write"
            ));
        }
    }
    let services = d
        .get("services")
        .and_then(|s| s.as_mapping())
        .ok_or("it names no services")?;
    let [(_, svc)] = services.iter().collect::<Vec<_>>()[..] else {
        return Err(format!("it names {} services, not one", services.len()));
    };
    let svc = svc.as_mapping().ok_or("its service is not a mapping")?;
    for k in svc.keys() {
        let k = k.as_str().unwrap_or("?");
        if !COMPOSE_SERVICE_KEYS.contains(&k) {
            return Err(format!(
                "its service sets {k}, which the role's template does not write"
            ));
        }
    }
    let get = |k: &str| svc.get(serde_yaml::Value::String(k.into()));
    let command: Option<Vec<&str>> = get("command")
        .and_then(|c| c.as_sequence())
        .and_then(|s| s.iter().map(|x| x.as_str()).collect());
    if command.as_deref() != Some(&COMPOSE_COMMAND[..]) {
        return Err(format!(
            "its command is not the template's {COMPOSE_COMMAND:?} ({})",
            serde_yaml::to_string(&get("command"))
                .unwrap_or_default()
                .trim()
        ));
    }
    let env = get("environment")
        .and_then(|e| e.as_mapping())
        .ok_or("its environment is not the template's mapping")?;
    let keys: Vec<&str> = env.keys().map(|k| k.as_str().unwrap_or("?")).collect();
    let with_optional: Vec<&str> = COMPOSE_ENVIRONMENT
        .iter()
        .chain(COMPOSE_ENVIRONMENT_OPTIONAL.iter())
        .copied()
        .collect();
    // The template's keys, then any of the conditional ones in their order.
    let in_order = keys.len() >= COMPOSE_ENVIRONMENT.len()
        && keys[..COMPOSE_ENVIRONMENT.len()] == COMPOSE_ENVIRONMENT
        && {
            let mut opt = COMPOSE_ENVIRONMENT_OPTIONAL.iter();
            keys[COMPOSE_ENVIRONMENT.len()..]
                .iter()
                .all(|k| opt.any(|o| o == k))
        };
    if !in_order {
        return Err(format!(
            "its environment sets {keys:?}, not the template's {COMPOSE_ENVIRONMENT:?} (then any of {COMPOSE_ENVIRONMENT_OPTIONAL:?}, in that order; all: {with_optional:?})"
        ));
    }
    for (k, v) in env {
        let v = v.as_str().ok_or_else(|| {
            format!(
                "its environment's {} is not a string",
                k.as_str().unwrap_or("?")
            )
        })?;
        if v.contains(['\n', '\r', '"', '\'']) {
            return Err(format!(
                "its environment's {} holds a quote or a line break",
                k.as_str().unwrap_or("?")
            ));
        }
    }
    let mut out: Vec<(String, String)> = Vec::new();
    for v in get("volumes")
        .and_then(|v| v.as_sequence())
        .cloned()
        .unwrap_or_default()
    {
        let s = v.as_str().ok_or_else(|| {
            format!(
                "a volume is not written source:target ({})",
                serde_yaml::to_string(&v).unwrap_or_default().trim()
            )
        })?;
        let fields: Vec<&str> = s.split(':').collect();
        match fields[..] {
            [_, _] | [_, _, _] => {}
            _ => {
                return Err(format!(
                    "the volume '{s}' is not written source:target[:ro]"
                ))
            }
        }
        if let Some(mode) = fields.get(2) {
            if !COMPOSE_VOLUME_MODES.contains(mode) {
                return Err(format!(
                    "the volume '{s}' has the mode '{mode}', and the role's template writes only {COMPOSE_VOLUME_MODES:?}"
                ));
            }
        }
        let mut f = fields.iter().copied();
        match (f.next(), f.next()) {
            (Some(a), Some(b)) if a.starts_with('/') && b.starts_with('/') => {
                // Compose cleans a path before it mounts it, so only a path
                // already in clean form is compared as written.
                for p in [a, b] {
                    if !clean_path(p) {
                        return Err(format!(
                            "the volume '{s}' names {p}, which is not in clean form (a '.' or '..' segment, '//', or a trailing '/'); Compose cleans it before mounting"
                        ));
                    }
                }
                if out.iter().any(|(_, t)| t == b) {
                    return Err(format!("two volumes target {b}; Compose mounts the last"));
                }
                out.push((a.to_string(), b.to_string()))
            }
            (Some(_), Some(_)) => {
                return Err(format!(
                    "the volume '{s}' has a source or target that is not an absolute path"
                ))
            }
            _ => return Err(format!("the volume '{s}' is not written source:target")),
        }
    }
    // A mount inside another's target replaces what the router reads there
    // (a file over the TLS folder's CA bundle).
    for (_, t) in &out {
        if let Some((_, o)) = out.iter().find(|(_, o)| t.starts_with(&format!("{o}/"))) {
            return Err(format!(
                "the volume at {t} is inside the volume at {o}, and replaces what the router reads there"
            ));
        }
    }
    compose_shape(&d)?;
    Ok(out)
}

/// The role's compose template, as this goatbuilder was built with it.
const COMPOSE_TEMPLATE: &str =
    include_str!("../../../../ops/ansible/roles/goat-zenoh/templates/docker-compose.yml.j2");

/// The form of each value the compose template fills, by the variable that
/// fills it: a pattern for the whole value, with no quote, line break, space
/// or `$`. A number has no leading zero (YAML 1.1 reads `017` as octal), a
/// log filter starts with a letter (so it is not a number or a date), an
/// address is a dotted IPv4 one, a port is at most 65535 and a path is
/// absolute and clean. A variable the template uses that is not here makes
/// every compose file fail the check.
fn compose_form(var: &str) -> Option<&'static str> {
    Some(match var {
        "zenoh_stack" => r"[A-Za-z0-9][A-Za-z0-9_.-]*",
        "zenoh_router_image" => r"[A-Za-z0-9][A-Za-z0-9._/:@-]*",
        "goat_zenoh_nofile" | "goat_zenoh_rx_worker_threads" => r"[1-9][0-9]{0,9}",
        "goat_zenoh_cpus" => r"(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,3})?",
        "goat_zenoh_memory" | "goat_zenoh_memory_reservation" => {
            r"[1-9][0-9]{0,12}[bkmgBKMG]?[bB]?"
        }
        "goat_zenoh_rust_log" => r"[A-Za-z][A-Za-z0-9_=,:.-]*",
        "goat_zenoh_listen_host" | "goat_zenoh_listen_lan_host" | "goat_zenoh_rest_host" => {
            r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}"
        }
        "goat_zenoh_listen_port" | "goat_zenoh_quic_port" | "goat_zenoh_rest_port" => {
            r"[1-9][0-9]{0,4}"
        }
        "goat_zenoh_config_path"
        | "goat_zenoh_config_dir"
        | "goat_zenoh_plugin_dir"
        | "goat_zenoh_tls_dir"
        | "goat_zenoh_storage_path" => r"/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*",
        _ => return None,
    })
}

/// Whether a value the template fills with `var` holds what its form
/// allows beyond the pattern: an address and a port in range, a clean path,
/// an image name with a letter in it.
fn compose_value_ok(var: &str, v: &str) -> bool {
    match var {
        "goat_zenoh_listen_host" | "goat_zenoh_listen_lan_host" | "goat_zenoh_rest_host" => {
            v.parse::<std::net::Ipv4Addr>().is_ok()
        }
        "goat_zenoh_listen_port" | "goat_zenoh_quic_port" | "goat_zenoh_rest_port" => {
            v.parse::<u16>().is_ok()
        }
        "goat_zenoh_config_path"
        | "goat_zenoh_config_dir"
        | "goat_zenoh_plugin_dir"
        | "goat_zenoh_tls_dir"
        | "goat_zenoh_storage_path" => clean_path(v),
        "zenoh_router_image" => v.chars().any(|c| c.is_ascii_alphabetic()),
        _ => true,
    }
}

/// A part of a value the template writes: its own text, or a variable's.
#[derive(Debug, Clone)]
enum Part {
    Text(String),
    Var(String),
}

/// The template's tree: a value it writes as it is, one it fills from
/// variables, a mapping whose entries may be conditional, or a list whose
/// items may be conditional (`{% if %}`).
#[derive(Debug, Clone)]
enum Shape {
    Lit(serde_yaml::Value),
    Fill(Vec<Part>, String),
    Map(Vec<(bool, Shape, Shape)>),
    Seq(Vec<(bool, Shape)>),
}

/// The private-use characters that stand in for a variable (around its
/// index) and mark a conditional list item while the template is read as
/// YAML.
const VAR_MARK: char = '\u{E000}';
const OPTIONAL_MARK: char = '\u{E001}';

/// The role's compose template read as a [`Shape`]: comment lines dropped,
/// each `{{ ... }}` a variable (named by its first word), each list item
/// between `{% if %}` and `{% endif %}` conditional, and each mapping entry
/// there conditional when it is written `NAME: "value"` with no variable.
/// Any other Jinja statement fails it.
fn compose_template_shape(tpl: &str) -> Result<Shape, String> {
    let mut vars: Vec<String> = Vec::new();
    let mut yaml = String::new();
    let mut cond = false;
    for l in tpl.lines() {
        let t = l.trim();
        if t.starts_with('#') {
            continue;
        }
        if t.starts_with("{% if ") && t.ends_with("%}") && !cond {
            cond = true;
            continue;
        }
        if t == "{% endif %}" && cond {
            cond = false;
            continue;
        }
        if t.contains("{%") || t.contains("{#") {
            return Err(format!(
                "the template holds '{t}', which this check does not read"
            ));
        }
        let mut line = String::new();
        let mut rest = l;
        while let Some(i) = rest.find("{{") {
            let j = rest[i..]
                .find("}}")
                .ok_or_else(|| format!("the template's '{t}' opens a value it does not close"))?;
            let inner = rest[i + 2..i + j].trim();
            let name: String = inner
                .chars()
                .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
                .collect();
            if compose_form(&name).is_none() {
                return Err(format!(
                    "the template fills a value with {name}, which this check has no form for"
                ));
            }
            line.push_str(&rest[..i]);
            line.push_str(&format!("{VAR_MARK}{}{VAR_MARK}", vars.len()));
            vars.push(name);
            rest = &rest[i + j + 2..];
        }
        line.push_str(rest);
        if cond {
            let item = line
                .split_once("- \"")
                .filter(|(lead, _)| lead.trim().is_empty());
            let entry = line.split_once(": \"").filter(|(name, _)| {
                let n = name.trim_start();
                name.len() > n.len()
                    && !line.contains(VAR_MARK)
                    && n.starts_with(|c: char| c.is_ascii_uppercase())
                    && n.chars()
                        .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
            });
            line = match (item, entry) {
                (Some((lead, item)), _) => format!("{lead}- \"{OPTIONAL_MARK}{item}"),
                (None, Some((name, value))) => {
                    let n = name.trim_start();
                    let lead = &name[..name.len() - n.len()];
                    format!("{lead}{OPTIONAL_MARK}{n}: \"{value}")
                }
                (None, None) => {
                    return Err(format!(
                        "the template's conditional line '{t}' is not a quoted list item or a NAME: \"value\" entry"
                    ))
                }
            };
        }
        yaml.push_str(&line);
        yaml.push('\n');
    }
    let v: serde_yaml::Value = serde_yaml::from_str(&yaml)
        .map_err(|e| format!("the template is not YAML once read ({e})"))?;
    fn shape(v: &serde_yaml::Value, vars: &[String]) -> Shape {
        match v {
            serde_yaml::Value::Mapping(m) => Shape::Map(
                m.iter()
                    .map(
                        |(k, v)| match k.as_str().and_then(|s| s.strip_prefix(OPTIONAL_MARK)) {
                            Some(rest) => (
                                true,
                                shape(&serde_yaml::Value::String(rest.into()), vars),
                                shape(v, vars),
                            ),
                            None => (false, shape(k, vars), shape(v, vars)),
                        },
                    )
                    .collect(),
            ),
            serde_yaml::Value::Sequence(s) => Shape::Seq(
                s.iter()
                    .map(
                        |x| match x.as_str().and_then(|s| s.strip_prefix(OPTIONAL_MARK)) {
                            Some(rest) => {
                                (true, shape(&serde_yaml::Value::String(rest.into()), vars))
                            }
                            None => (false, shape(x, vars)),
                        },
                    )
                    .collect(),
            ),
            serde_yaml::Value::String(s) if s.contains(VAR_MARK) => {
                let mut parts = Vec::new();
                let mut shown = String::new();
                for (i, p) in s.split(VAR_MARK).enumerate() {
                    if i % 2 == 0 {
                        if !p.is_empty() {
                            parts.push(Part::Text(p.to_string()));
                        }
                        shown.push_str(p);
                    } else {
                        let name = p
                            .parse::<usize>()
                            .ok()
                            .and_then(|i| vars.get(i))
                            .cloned()
                            .unwrap_or_default();
                        shown.push_str(&format!("{{{{ {name} }}}}"));
                        parts.push(Part::Var(name));
                    }
                }
                Shape::Fill(parts, shown)
            }
            other => Shape::Lit(other.clone()),
        }
    }
    Ok(shape(&v, &vars))
}

/// The values the variables took where the compose file was read so far.
type Bound = BTreeMap<String, String>;

/// Whether `v`, at `path`, is what the template writes there.
fn shape_matches(
    s: &Shape,
    v: &serde_yaml::Value,
    path: &str,
    b: &mut Bound,
) -> Result<(), String> {
    let show = |v: &serde_yaml::Value| {
        serde_yaml::to_string(v)
            .unwrap_or_default()
            .trim()
            .to_string()
    };
    match s {
        Shape::Lit(x) => {
            if x == v {
                Ok(())
            } else {
                Err(format!(
                    "its {path} is '{}', where the role's template writes '{}'",
                    show(v),
                    show(x)
                ))
            }
        }
        Shape::Fill(parts, shown) => {
            // A number the template writes unquoted is read as one; every
            // other filled value is a string.
            let numeric = matches!(&parts[..], [Part::Var(n)] if n == "goat_zenoh_nofile" || n == "goat_zenoh_rx_worker_threads");
            let text = match v {
                serde_yaml::Value::Number(n) if numeric && n.is_u64() => n.to_string(),
                serde_yaml::Value::String(t) if !numeric => t.clone(),
                _ => {
                    return Err(format!(
                        "its {path} is '{}', which is not the {} the role's template writes there ({shown})",
                        show(v),
                        if numeric { "number" } else { "string" }
                    ))
                }
            };
            if text.contains(['"', '\'', '\n', '\r']) {
                return Err(format!(
                    "its {path} holds a quote or a line break ('{}'), which no value the role's template fills may hold",
                    text.escape_debug()
                ));
            }
            let mut re = String::from("^");
            for p in parts {
                match p {
                    Part::Text(t) => re.push_str(&regex::escape(t)),
                    Part::Var(n) => re.push_str(&format!("({})", compose_form(n).unwrap_or("$^"))),
                }
            }
            re.push('$');
            let caps = regex::Regex::new(&re)
                .ok()
                .and_then(|r| r.captures(&text).map(|c| c.iter().skip(1).map(|m| m.map(|m| m.as_str().to_string())).collect::<Vec<_>>()))
                .ok_or_else(|| format!("its {path} is '{text}', which is not the form the role's template writes there ({shown})"))?;
            let names = parts.iter().filter_map(|p| match p {
                Part::Var(n) => Some(n),
                Part::Text(_) => None,
            });
            for (n, got) in names.zip(caps) {
                let got = got.unwrap_or_default();
                if !compose_value_ok(n, &got) {
                    return Err(format!("its {path} is '{text}', whose {n} '{got}' is not one the role's template may write ({shown})"));
                }
                match b.get(n) {
                    Some(was) if *was != got => {
                        return Err(format!(
                            "its {path} gives {n} as '{got}', where it is '{was}' elsewhere in the file; the role's template writes one value for it"
                        ))
                    }
                    _ => {
                        b.insert(n.clone(), got);
                    }
                }
            }
            Ok(())
        }
        Shape::Map(entries) => {
            let m = v.as_mapping().ok_or_else(|| {
                format!(
                    "its {path} is '{}', where the role's template writes a mapping",
                    show(v)
                )
            })?;
            let mut used = vec![false; entries.len()];
            for (k, val) in m {
                let ks = k.as_str().ok_or_else(|| {
                    format!("its {path} has a key that is not a string ('{}')", show(k))
                })?;
                let here = if path.is_empty() {
                    ks.to_string()
                } else {
                    format!("{path}.{ks}")
                };
                let lit = entries
                    .iter()
                    .position(|(_, sk, _)| matches!(sk, Shape::Lit(x) if x.as_str() == Some(ks)));
                let i = match lit {
                    Some(i) => Some(i),
                    None => entries.iter().enumerate().position(|(i, (_, sk, _))| {
                        !used[i]
                            && matches!(sk, Shape::Fill(..))
                            && shape_matches(sk, k, &here, &mut b.clone()).is_ok()
                    }),
                };
                let Some(i) = i.filter(|i| !used[*i]) else {
                    return Err(format!(
                        "its {} sets {ks}, which the role's template does not write",
                        if path.is_empty() { "top level" } else { path }
                    ));
                };
                used[i] = true;
                if matches!(entries[i].1, Shape::Fill(..)) {
                    shape_matches(&entries[i].1, k, &here, b)?;
                }
                shape_matches(&entries[i].2, val, &here, b)?;
            }
            if let Some(i) = (0..entries.len()).find(|i| !used[*i] && !entries[*i].0) {
                let k = match &entries[i].1 {
                    Shape::Lit(x) => show(x),
                    Shape::Fill(_, shown) => shown.clone(),
                    _ => "?".into(),
                };
                return Err(format!(
                    "its {} does not set {k}, which the role's template writes",
                    if path.is_empty() { "top level" } else { path }
                ));
            }
            Ok(())
        }
        Shape::Seq(items) => {
            let s = v.as_sequence().ok_or_else(|| {
                format!(
                    "its {path} is '{}', where the role's template writes a list",
                    show(v)
                )
            })?;
            let mut i = 0;
            for (optional, item) in items {
                let here = format!("{path}[{i}]");
                match s.get(i) {
                    Some(x) if *optional => {
                        let mut tried = b.clone();
                        if shape_matches(item, x, &here, &mut tried).is_ok() {
                            *b = tried;
                            i += 1;
                        }
                    }
                    Some(x) => {
                        shape_matches(item, x, &here, b)?;
                        i += 1;
                    }
                    None if *optional => {}
                    None => {
                        return Err(format!(
                            "its {path} has {} items, fewer than the role's template writes",
                            s.len()
                        ))
                    }
                }
            }
            if let Some(x) = s.get(i) {
                return Err(format!(
                    "its {path}[{i}] is '{}', an item the role's template does not write there",
                    show(x)
                ));
            }
            Ok(())
        }
    }
}

/// The compose file has the role template's tree: the same keys at every
/// depth, the same list items (a conditional one present or not), each
/// value the template writes as it is equal, and each value it fills in
/// its variable's form, with one value per variable across the file.
fn compose_shape(d: &serde_yaml::Value) -> Result<(), String> {
    let s = compose_template_shape(COMPOSE_TEMPLATE).map_err(|e| {
        format!("the role's compose template this goatbuilder was built with cannot be read ({e})")
    })?;
    shape_matches(&s, d, "", &mut Bound::new())
}

/// The first YAML construct in `text` that serde_yaml and another YAML
/// reader (Compose, Ansible's loader) may read apart, as (what, line): an
/// anchor or alias, an explicit key (`?`), a merge key (`<<`), in block or
/// flow style, or a directive (`%`). Every YAML line break counts (LF, CR,
/// NEL, LS, PS); quoted scalars, comments and block scalars' text are
/// skipped.
pub fn yaml_indicator(text: &str) -> Option<(&'static str, String)> {
    let (mut sq, mut dq) = (false, false);
    let mut block: Option<usize> = None;
    for l in text.split(['\n', '\r', '\u{85}', '\u{2028}', '\u{2029}']) {
        let indent = l.len() - l.trim_start_matches(' ').len();
        if let Some(b) = block {
            if l.trim().is_empty() || indent > b {
                continue;
            }
            block = None;
        }
        let cs: Vec<char> = l.chars().collect();
        let mut start = !sq && !dq;
        let mut i = 0;
        while i < cs.len() {
            let c = cs[i];
            if dq {
                match c {
                    '\\' => i += 1,
                    '"' => dq = false,
                    _ => {}
                }
                i += 1;
                continue;
            }
            if sq {
                if c == '\'' {
                    if cs.get(i + 1) == Some(&'\'') {
                        i += 1;
                    } else {
                        sq = false;
                    }
                }
                i += 1;
                continue;
            }
            let ends = |n: Option<&char>| n.is_none_or(|n| *n == ' ' || *n == '\t');
            match c {
                '%' if i == 0 => return Some(("a YAML directive", l.trim().to_string())),
                ' ' | '\t' => {}
                '#' if start || i == 0 || matches!(cs[i - 1], ' ' | '\t') => break,
                '"' if start => {
                    dq = true;
                    start = false;
                }
                '\'' if start => {
                    sq = true;
                    start = false;
                }
                '&' | '*' if start => {
                    return Some(("a YAML anchor or alias", l.trim().to_string()))
                }
                '?' if start && ends(cs.get(i + 1)) => {
                    return Some(("a YAML explicit key", l.trim().to_string()))
                }
                '<' if start && cs.get(i + 1) == Some(&'<') => {
                    let rest: String = cs[i + 2..].iter().collect();
                    if rest.trim_start().starts_with(':') {
                        return Some(("a YAML merge key", l.trim().to_string()));
                    }
                    start = false;
                }
                '-' if start && ends(cs.get(i + 1)) => {}
                '{' | '[' | ',' => start = true,
                ':' if ends(cs.get(i + 1)) => start = true,
                '|' | '>' if start => {
                    block = Some(indent);
                    break;
                }
                _ => start = false,
            }
            i += 1;
        }
    }
    None
}

/// Whether an absolute path is already in the form Compose cleans it to:
/// no '.' or '..' segment, no '//', and no trailing '/'.
fn clean_path(p: &str) -> bool {
    p.len() > 1
        && p.starts_with('/')
        && !p.ends_with('/')
        && p[1..]
            .split('/')
            .all(|s| !s.is_empty() && s != "." && s != "..")
}

/// Whether the role's wait for the router passed in a run's output: after
/// the handler's banner, past any `FAILED - RETRYING:` lines its polling
/// prints and any `[WARNING]:` line, the result is `ok: [<host>]`.
pub fn wait_passed(out: &str, host: &str) -> Result<(), String> {
    let banner = format!("RUNNING HANDLER [goat-zenoh : {}]", RESTART_HANDLERS[1]);
    let lines: Vec<&str> = out.lines().collect();
    let i = lines
        .iter()
        .position(|l| l.starts_with(&banner))
        .ok_or_else(|| {
            format!(
                "the run did not reach the handler '{}'",
                RESTART_HANDLERS[1]
            )
        })?;
    let result = lines[i + 1..].iter().map(|l| l.trim()).find(|l| {
        !l.is_empty() && !l.starts_with("FAILED - RETRYING:") && !l.starts_with("[WARNING]:")
    });
    match result {
        Some(l) if *l == format!("ok: [{host}]") => Ok(()),
        Some(l) => Err(format!(
            "the handler '{}' ended '{l}', not 'ok: [{host}]'",
            RESTART_HANDLERS[1]
        )),
        None => Err(format!(
            "the handler '{}' printed no result",
            RESTART_HANDLERS[1]
        )),
    }
}

/// The tasks outside the render, the leaf and the restart that reported a
/// change in a run's output (the restart's own run re-renders for real).
pub fn restart_changes(out: &str) -> Result<(), String> {
    let mut task: Option<(&str, bool)> = None;
    let mut bad = Vec::new();
    for l in out.lines() {
        if let Some(rest) = l
            .strip_prefix("TASK [")
            .or_else(|| l.strip_prefix("RUNNING HANDLER ["))
        {
            let name = rest
                .split_once("] ")
                .map_or(rest, |(n, _)| n)
                .trim_end_matches(']');
            let handler = l.starts_with("RUNNING HANDLER");
            let allowed = name
                .split_once(" : ")
                .is_some_and(|(role, n)| change_allowed(role, n, handler));
            task = Some((name, allowed));
        } else if l.starts_with("changed: [") {
            if let Some((name, false)) = task {
                bad.push(name.to_string());
            }
        }
    }
    if bad.is_empty() {
        Ok(())
    } else {
        bad.dedup();
        Err(bad.join(", "))
    }
}

/// The result an Ansible module call on one machine printed
/// (`<host> | SUCCESS => {...}`), as JSON.
pub fn module_result(out: &str) -> Result<serde_json::Value, String> {
    let body = out
        .lines()
        .position(|l| l.contains(" | SUCCESS => {"))
        .map(|i| {
            let mut ls: Vec<&str> = out.lines().skip(i).collect();
            ls[0] = &ls[0][ls[0].find(" | SUCCESS => ").unwrap_or(0) + " | SUCCESS => ".len()..];
            ls.join("\n")
        })
        .ok_or_else(|| format!("the module call did not succeed: {}", out.trim()))?;
    let mut de = serde_json::Deserializer::from_str(&body).into_iter::<serde_json::Value>();
    match de.next() {
        Some(Ok(v)) => Ok(v),
        _ => Err(format!("the module call printed no result: {}", out.trim())),
    }
}

/// Refused: `stat` (an `ansible.builtin.stat` result) of a path that is not
/// there or is a symbolic link.
pub fn not_a_link(stat: &serde_json::Value, path: &str) -> Result<(), String> {
    let s = stat
        .get("stat")
        .ok_or_else(|| format!("{path} could not be read on the core host"))?;
    if s.get("exists").and_then(|v| v.as_bool()) != Some(true) {
        return Err(format!("{path} is not on the core host"));
    }
    match s.get("islnk").and_then(|v| v.as_bool()) {
        Some(false) => Ok(()),
        Some(true) => Err(format!(
            "{path} on the core host is a symbolic link{}",
            s.get("lnk_source")
                .and_then(|v| v.as_str())
                .map(|t| format!(" (to {t})"))
                .unwrap_or_default()
        )),
        None => Err(format!(
            "whether {path} on the core host is a symbolic link is not known"
        )),
    }
}

/// Refused: `found` (an `ansible.builtin.find` result for links) that
/// matched any, or that cannot be read.
pub fn no_links_found(found: &serde_json::Value, dir: &str) -> Result<(), String> {
    let n = found
        .get("matched")
        .and_then(|v| v.as_u64())
        .ok_or_else(|| {
            format!("the symbolic links in {dir} on the core host could not be listed")
        })?;
    if n == 0 {
        return Ok(());
    }
    let paths: Vec<&str> = found
        .get("files")
        .and_then(|f| f.as_array())
        .map(|a| {
            a.iter()
                .filter_map(|f| f.get("path").and_then(|p| p.as_str()))
                .collect()
        })
        .unwrap_or_default();
    Err(format!(
        "{dir} on the core host holds {n} symbolic link(s) ({})",
        paths.join(", ")
    ))
}

/// A container's (Id, StartedAt, Running) from `docker inspect` as the
/// ansible command module prints it (`<host> | CHANGED | rc=0 >>`, then
/// docker's output).
pub fn docker_state(out: &str) -> Result<(String, String, bool), String> {
    let body = out
        .split_once(">>\n")
        .filter(|(h, _)| h.contains("rc=0"))
        .map(|(_, b)| b)
        .ok_or_else(|| format!("docker inspect did not succeed: {}", out.trim()))?;
    let v: serde_json::Value = serde_json::from_str(body.trim())
        .map_err(|e| format!("docker inspect printed no JSON ({e})"))?;
    let c = v.get(0).ok_or("docker inspect printed no container")?;
    let s = |p: &[&str]| -> Option<serde_json::Value> {
        let mut n = c;
        for k in p {
            n = n.get(k)?;
        }
        Some(n.clone())
    };
    Ok((
        s(&["Id"])
            .and_then(|v| v.as_str().map(String::from))
            .ok_or("docker inspect printed no Id")?,
        s(&["State", "StartedAt"])
            .and_then(|v| v.as_str().map(String::from))
            .unwrap_or_default(),
        s(&["State", "Running"])
            .and_then(|v| v.as_bool())
            .unwrap_or(false),
    ))
}

/// The core router as the goat-zenoh role's declarations give it.
#[derive(Debug, Clone, PartialEq)]
pub struct RoleCore {
    /// The inventory group the play targets.
    pub group: String,
    /// The inventory file that defines it, relative to `ops/ansible/`.
    pub inventory: String,
    /// The role's `site_id`.
    pub site_id: String,
    /// The play that runs the role, relative to `ops/ansible/`.
    pub play: String,
    /// How many machines the group holds.
    pub machines: usize,
}

/// Every top-level key the group's group_vars set: group_vars/<group>.yml,
/// .yaml, and each yml/yaml file in group_vars/<group>/.
fn group_keys(repo: &Path, group: &str) -> BTreeSet<String> {
    let gv = repo.join("ops/ansible/group_vars");
    let mut files = vec![
        gv.join(format!("{group}.yml")),
        gv.join(format!("{group}.yaml")),
    ];
    if let Ok(rd) = std::fs::read_dir(gv.join(group)) {
        files.extend(
            rd.filter_map(|e| e.ok().map(|e| e.path()))
                .filter(|p| p.extension().is_some_and(|x| x == "yml" || x == "yaml")),
        );
    }
    let mut keys = BTreeSet::new();
    for f in files {
        let Some(doc) = std::fs::read_to_string(&f)
            .ok()
            .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
        else {
            continue;
        };
        if let Some(m) = doc.as_mapping() {
            keys.extend(m.keys().filter_map(|k| k.as_str().map(String::from)));
        }
    }
    keys
}

/// The variables the goat-zenoh role defines (its defaults).
fn role_vars(repo: &Path) -> BTreeSet<String> {
    std::fs::read_to_string(repo.join("ops/ansible/roles/goat-zenoh/defaults/main.yml"))
        .ok()
        .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
        .and_then(|d| {
            d.as_mapping().map(|m| {
                m.keys()
                    .filter_map(|k| k.as_str().map(String::from))
                    .collect()
            })
        })
        .unwrap_or_default()
}

/// The deploy play of the fleet pin whose `var` the group sets, as
/// `goatbuilder deploy` finds it (push::find_play).
fn play_for(repo: &Path, keys: &BTreeSet<String>) -> Option<String> {
    let text = std::fs::read_to_string(repo.join("ops/pins/fleet-pins.yaml")).ok()?;
    let pins: serde_yaml::Value = serde_yaml::from_str(&text).ok()?;
    let ansible = repo.join("ops/ansible");
    let s =
        |v: Option<&serde_yaml::Value>| v.and_then(|x| x.as_str()).unwrap_or_default().to_string();
    let mut found: Vec<PathBuf> = Vec::new();
    for (name, comp) in pins.get("components")?.as_mapping()? {
        let var = s(comp.get("var"));
        if var.is_empty() || !keys.contains(&var) {
            continue;
        }
        let name = name.as_str().unwrap_or_default();
        let ledger = Some(s(comp.get("ledger_component")))
            .filter(|l| !l.is_empty())
            .unwrap_or_else(|| name.to_string());
        if let crate::push::Play::Found(p) =
            crate::push::find_play(&ansible, &s(comp.get("deploy_playbook")), &ledger, name)
        {
            if !found.contains(&p) {
                found.push(p);
            }
        }
    }
    match found.as_slice() {
        [one] => one
            .strip_prefix(&ansible)
            .ok()
            .map(|p| p.display().to_string()),
        _ => None,
    }
}

/// The addresses of the hosts of `group` in the peering inventories
/// (`ops/ansible/inventory/peering-*.ini`): the peering's own core.
fn peering_core_addresses(repo: &Path, group: &str) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    let Ok(rd) = std::fs::read_dir(repo.join("ops/ansible/inventory")) else {
        return out;
    };
    for f in rd.filter_map(|e| e.ok().map(|e| e.path())) {
        let name = f.file_name().and_then(|n| n.to_str()).unwrap_or_default();
        if !(name.starts_with("peering-") && name.ends_with(".ini")) {
            continue;
        }
        let text = std::fs::read_to_string(&f).unwrap_or_default();
        for (g, ms) in super::site_hosts::groups(&text) {
            if g == group {
                out.extend(ms.into_iter().map(|m| m.addr));
            }
        }
    }
    out
}

fn refuse(why: String) -> String {
    format!("our core router's goat-zenoh role declarations do not resolve (GB-236): {why}")
}

/// The goat-zenoh role core of this peering, from the site inventories and
/// their group_vars. `Ok(None)`: no group configures the role, so the
/// deployment's own settings are asked for. `Err`: found but not resolvable,
/// with what was looked for and where (GB-236). `core_group` is the
/// peering's core group, whose address picks one role group among several.
pub fn find(repo: &Path, core_group: &str) -> Result<Option<RoleCore>, String> {
    let role = role_vars(repo);
    if role.is_empty() {
        return Ok(None);
    }
    let looked = "the groups of ops/ansible/inventory/*.ini (not peering-*.ini) whose group_vars set a variable of roles/goat-zenoh/defaults/main.yml";
    // (group, inventory file, its machines' addresses, its group_vars keys)
    let mut cands: Vec<(String, String, BTreeSet<String>, BTreeSet<String>)> = Vec::new();
    for (file, text) in super::site_hosts::site_inventories(repo) {
        for (g, ms) in super::site_hosts::groups(&text) {
            if ms.is_empty() || cands.iter().any(|(c, ..)| *c == g) {
                continue;
            }
            let keys = group_keys(repo, &g);
            if keys.iter().any(|k| role.contains(k)) {
                let rel = file.trim_start_matches("ops/ansible/").to_string();
                cands.push((g, rel, ms.into_iter().map(|m| m.addr).collect(), keys));
            }
        }
    }
    if cands.len() > 1 {
        let all = cands
            .iter()
            .map(|(g, f, ..)| format!("[{g}] in {f}"))
            .collect::<Vec<_>>()
            .join(", ");
        let ours = peering_core_addresses(repo, core_group);
        cands.retain(|(_, _, addrs, _)| addrs.iter().any(|a| ours.contains(a)));
        if cands.len() != 1 {
            return Err(refuse(format!(
                "{all} configure the goat-zenoh role, and the address of the peering's core [{core_group}] in ops/ansible/inventory/peering-*.ini picks {} of them. Looked in {looked}",
                if cands.is_empty() { "none".to_string() } else { cands.len().to_string() }
            )));
        }
    }
    let Some((group, inventory, addrs, keys)) = cands.pop() else {
        return Ok(None);
    };
    let site_id = super::preflight::group_var(repo, &group, "site_id")
        .or_else(|| group.strip_suffix("_hosts").map(String::from))
        .filter(|s| {
            !s.is_empty()
                && s.chars()
                    .all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
        });
    let Some(site_id) = site_id else {
        return Err(refuse(format!(
            "[{group}] in {inventory} configures the role, but nothing gives its site_id: declare site_id in group_vars/{group}/ (the role's mandatory variable), or name the group <site>_hosts"
        )));
    };
    // A group's rendered pins.yml sets the image variable of every component
    // the goatnet runs, each with its own deploy play, so the core router's
    // play is first looked for among the variables the goat-zenoh role reads.
    let role_keys: BTreeSet<String> = keys.intersection(&role).cloned().collect();
    let Some(play) = play_for(repo, &role_keys).or_else(|| play_for(repo, &keys)) else {
        return Err(refuse(format!(
            "[{group}] in {inventory} configures the role, but no single fleet pin in ops/pins/fleet-pins.yaml whose var group_vars/{group}/ sets names a deploy play that exists (deploy_playbook:, else <ledger>-deploy.yml or <component>-deploy.yml)"
        )));
    };
    if play != ADMIT_PLAY {
        return Err(refuse(format!(
            "[{group}] in {inventory} configures the role, but the fleet pins deploy the core router with {play}, and admission's tagged subset is listed for {ADMIT_PLAY}"
        )));
    }
    Ok(Some(RoleCore {
        group,
        inventory,
        site_id,
        play,
        machines: addrs.len(),
    }))
}

/// A plain value of the goat-zenoh role's defaults.
/// Refused, with the reason: a value holding a Jinja statement or comment
/// (`{%`, `{#`), which Ansible would read otherwise; a path (a variable
/// named `*_path`, `*_paths` or `*_dir`, or a value starting with '/') not
/// in clean absolute form, the form [`compose_form`] gives paths; and any
/// other value holding whitespace, a control character, '=', a quote or a
/// backslash.
/// goat_leaf.py's `_HOME_LOOKUP`: the controller's home, as the play reads it.
fn home_lookup() -> regex::Regex {
    regex::Regex::new(r"\{\{\s*lookup\(\s*'env'\s*,\s*'HOME'\s*\)\s*\}\}").expect("regex")
}

fn plain_value(key: &str, v: &str) -> Result<(), String> {
    if v.contains("{%") || v.contains("{#") {
        return Err("holds a Jinja statement or comment ('{%' or '{#')".into());
    }
    let path = ["_path", "_paths", "_dir"].iter().any(|e| key.ends_with(e)) || v.starts_with('/');
    if path {
        let form = regex::Regex::new(r"^/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")
            .map(|r| r.is_match(v))
            .unwrap_or(false);
        if !form || !clean_path(v) {
            return Err("is not a clean absolute path ('/', then segments of A-Z, a-z, 0-9, '_', '.' and '-', with no '.' or '..' segment, no '//' and no trailing '/')".into());
        }
    } else if v
        .chars()
        .any(|c| c.is_whitespace() || c.is_control() || matches!(c, '=' | '"' | '\\'))
    {
        return Err("holds whitespace, a control character, '=', a quote or a backslash".into());
    }
    Ok(())
}

fn role_default(repo: &Path, k: &str) -> Option<String> {
    let t = std::fs::read_to_string(repo.join("ops/ansible/roles/goat-zenoh/defaults/main.yml"))
        .ok()?;
    let d: serde_yaml::Value = serde_yaml::from_str(&t).ok()?;
    d.get(k)?.as_str().map(String::from)
}

#[cfg(test)]
type HostVars = Result<serde_json::Map<String, serde_json::Value>, String>;

#[cfg(test)]
thread_local! {
    static TEST_HOST_VARS: std::cell::RefCell<Option<HostVars>> = const { std::cell::RefCell::new(None) };
}

/// The machine variables [`RoleCore::host_vars`] gives on this test thread
/// (`None`: as if the inventory could not be read).
#[cfg(test)]
pub fn set_test_host_vars(v: Option<HostVars>) {
    TEST_HOST_VARS.with(|t| *t.borrow_mut() = v);
}

#[cfg(test)]
thread_local! {
    static TEST_INVENTORY_LIST: std::cell::RefCell<Option<serde_json::Value>> = const { std::cell::RefCell::new(None) };
}

/// The `ansible-inventory --list` output [`RoleCore::inventory_hosts`] reads
/// on this test thread (`None`: as if the inventory could not be read).
#[cfg(test)]
pub fn set_test_inventory_list(v: Option<serde_json::Value>) {
    TEST_INVENTORY_LIST.with(|t| *t.borrow_mut() = v);
}

/// The machines of `group` in an `ansible-inventory --list` output: its own
/// hosts and, through its children, theirs, each once.
pub fn listed_hosts(list: &serde_json::Value, group: &str) -> Vec<String> {
    fn walk(list: &serde_json::Value, g: &str, seen: &mut Vec<String>, out: &mut Vec<String>) {
        if seen.iter().any(|s| s == g) {
            return;
        }
        seen.push(g.to_string());
        let strs = |k: &str| -> Vec<String> {
            list.get(g)
                .and_then(|v| v.get(k))
                .and_then(|v| v.as_array())
                .map(|a| {
                    a.iter()
                        .filter_map(|x| x.as_str().map(String::from))
                        .collect()
                })
                .unwrap_or_default()
        };
        for h in strs("hosts") {
            if !out.contains(&h) {
                out.push(h);
            }
        }
        for c in strs("children") {
            walk(list, &c, seen, out);
        }
    }
    let mut out = Vec::new();
    walk(list, group, &mut Vec::new(), &mut out);
    out
}

impl RoleCore {
    /// The role's play on the core group, from `ops/ansible`, as admission's
    /// dry run (`check`) or restart.
    pub fn play_cmd(&self, repo: &Path, check: bool) -> String {
        self.play_cmd_with(repo, check, None, false)
    }

    /// Admission's restart on a slot-pool core: the role's [`ADMIT_TAG`]
    /// subset, which renders the configuration, delivers the leaf and
    /// restarts the router, and nothing else.
    pub fn admit_restart_cmd(&self, repo: &Path) -> String {
        self.play_cmd_with(repo, false, None, true).replacen(
            "--tags ",
            &format!("-e {ADMIT_RESTART_VAR}=true --tags "),
            1,
        )
    }

    /// Admission's run when the run goes on through phase 12: the same subset
    /// as [`Self::admit_restart_cmd`], with the restart owed to phase 12's joint
    /// restart ([`RESTART_OWED_VAR`]).
    pub fn admit_owe_cmd(&self, repo: &Path) -> String {
        self.admit_restart_cmd(repo).replacen(
            "--tags ",
            &format!("-e {RESTART_OWED_VAR}=true --tags "),
            1,
        )
    }

    /// `docker inspect <container>` on the group's machine, through the
    /// command module ([`docker_state`] reads it).
    pub fn inspect_cmd(&self, repo: &Path, container: &str) -> String {
        self.module_cmd(
            repo,
            "ansible.builtin.command",
            serde_json::json!({"argv": ["docker", "inspect", container]}),
        )
    }

    /// The role's dry run (`--check --diff`) with the variables in `vars`
    /// given as extra variables (`-e @<vars>`), which override what the
    /// group's own files set: what the play would render once they are placed.
    /// Ansible's diff size limit is raised ([`MAX_DIFF_SIZE`]).
    pub fn check_cmd_with_vars(&self, repo: &Path, vars: &Path) -> String {
        format!(
            "export ANSIBLE_MAX_DIFF_SIZE={MAX_DIFF_SIZE} && {}",
            self.play_cmd_with(repo, true, Some(vars), true)
        )
    }

    /// The role's dry run with Ansible's diff size limit raised
    /// ([`MAX_DIFF_SIZE`]), so a large configuration's diff is printed.
    pub fn check_cmd_full_diff(&self, repo: &Path) -> String {
        format!(
            "export ANSIBLE_MAX_DIFF_SIZE={MAX_DIFF_SIZE} && {}",
            self.play_cmd_with(repo, true, None, true)
        )
    }

    fn play_cmd_with(&self, repo: &Path, check: bool, vars: Option<&Path>, admit: bool) -> String {
        let q = |s: &str| format!("'{}'", s.replace('\'', r"'\''"));
        format!(
            "cd {} && {ANSIBLE_ENV} ../scripts/with-aws {} -- ../scripts/ansible-preflight.sh {} -e target={} -e site_id={} {}{}{}{}",
            q(&repo.join("ops/ansible").display().to_string()),
            q(&crate::settings::aws_profile(repo)),
            self.inventory_args(repo),
            q(&self.group),
            q(&self.site_id),
            vars.map(|v| format!("-e {} ", q(&format!("@{}", v.display()))))
                .unwrap_or_default(),
            if admit { format!("--tags {} ", q(ADMIT_TAG)) } else { String::new() },
            q(&self.play),
            if check { " --check --diff" } else { "" }
        )
    }

    /// Whether the role runs this core in per-uuid-slot-pool mode
    /// ([`Self::mode`]).
    pub fn slot_pool(&self, repo: &Path) -> bool {
        self.mode(repo).0
    }

    /// Whether the role runs this core in per-uuid-slot-pool mode: on any of
    /// the group's machines, `zenoh_identity_model` as that machine resolves
    /// it ([`Self::host_vars`], else the role's default). Such a core keeps no
    /// org fragment: the role renders its whole access control from
    /// config.json5.j2, each partner's rules from `zenoh_sovereign_peerings`.
    /// A value that does not resolve to a plain one is not taken to be this
    /// mode. When the inventory cannot be read for a machine, the group's own
    /// files decide for it, and the second value says why, for the run to
    /// show.
    pub fn mode(&self, repo: &Path) -> (bool, Option<String>) {
        let is = |v: Result<String, String>| {
            v.is_ok_and(|v| v.trim().trim_matches(['"', '\'']) == SLOT_POOL)
        };
        let (hosts, listed) = self.hosts_listed(repo);
        let mut note = listed.err();
        let mut any = false;
        for h in &hosts {
            match self.host_vars(repo, h) {
                Ok(vars) => any |= is(self.value_in(repo, &vars, "zenoh_identity_model")),
                Err(e) => {
                    any |= is(self.role_value(repo, "zenoh_identity_model"));
                    note.get_or_insert(e);
                }
            }
        }
        if hosts.is_empty() {
            any = is(self.role_value(repo, "zenoh_identity_model"));
            note = Some(format!(
                "[{}] in {} lists no machine for ansible-inventory --host",
                self.group, self.inventory
            ));
        }
        (any, note.map(|e| format!("the core machine's variables could not be read ({e}); the group's own files and the role's defaults decide")))
    }

    /// The group's machines, by their inventory names, as Ansible lists them
    /// ([`Self::inventory_hosts`]: host ranges expanded, child groups'
    /// machines counted); none when the inventory cannot be listed. A count of
    /// machines reads [`Self::inventory_hosts`] itself, and refuses when it
    /// fails: the inventory file's own lines are never counted instead.
    pub fn hosts(&self, repo: &Path) -> Vec<String> {
        self.hosts_listed(repo).0
    }

    /// [`Self::hosts`], and whether Ansible listed them (`Err`: why not).
    pub fn hosts_listed(&self, repo: &Path) -> (Vec<String>, Result<(), String>) {
        match self.inventory_hosts(repo) {
            Ok(h) => (h, Ok(())),
            Err(e) => (Vec::new(), Err(e)),
        }
    }

    /// `ansible-inventory -i <inventory> --playbook-dir . <args>` from
    /// `ops/ansible`, through the same wrapper and environment as every other
    /// ansible call admission makes ([`ANSIBLE_ENV`], `with-aws`): its
    /// output, or why it failed.
    #[cfg(not(test))]
    fn inventory(&self, repo: &Path, args: &[&str]) -> Result<Vec<u8>, String> {
        let q = |s: &str| format!("'{}'", s.replace('\'', r"'\''"));
        let cmd = format!(
            "cd {} && {ANSIBLE_ENV} ../scripts/with-aws {} -- ansible-inventory {} --playbook-dir . {}",
            q(&repo.join("ops/ansible").display().to_string()),
            q(&crate::settings::aws_profile(repo)),
            self.inventory_args(repo),
            args.iter().map(|a| q(a)).collect::<Vec<_>>().join(" ")
        );
        let what = format!("ansible-inventory {}", args.join(" "));
        let out = crate::federate::runenv::command("bash")
            .args(["-c", &cmd])
            .current_dir(repo)
            .stderr(std::process::Stdio::null())
            .output()
            .map_err(|e| format!("{what} could not start: {e}"))?;
        if out.status.success() {
            Ok(out.stdout)
        } else {
            Err(format!("{what} exited {}", out.status.code().unwrap_or(1)))
        }
    }

    /// The group's machines as `ansible-inventory -i <inventory>
    /// --playbook-dir . --list` lists them, from `ops/ansible`. Unit tests give
    /// the list through [`set_test_inventory_list`] instead.
    pub fn inventory_hosts(&self, repo: &Path) -> Result<Vec<String>, String> {
        #[cfg(test)]
        let list: serde_json::Value = {
            let _ = repo;
            TEST_INVENTORY_LIST
                .with(|t| t.borrow().clone())
                .ok_or_else(|| "no inventory in a unit test".to_string())?
        };
        #[cfg(not(test))]
        let list: serde_json::Value = {
            let out = self.inventory(repo, &["--list"])?;
            serde_json::from_slice(&out)
                .map_err(|_| "ansible-inventory --list printed no JSON".to_string())?
        };
        Ok(listed_hosts(&list, &self.group))
    }

    /// The group's one machine, by its inventory name.
    pub fn host(&self, repo: &Path) -> Option<String> {
        match self.hosts(repo).as_slice() {
            [one] => Some(one.clone()),
            _ => None,
        }
    }

    /// A machine's variables as Ansible's inventory resolves them, from
    /// `ops/ansible`: `ansible-inventory -i <inventory> --playbook-dir .
    /// --host <machine>` (host_vars, the group_vars of every group it is in,
    /// `all`, and the inventory's own). Unit tests give them through
    /// [`set_test_host_vars`] instead.
    pub fn host_vars(
        &self,
        repo: &Path,
        host: &str,
    ) -> Result<serde_json::Map<String, serde_json::Value>, String> {
        #[cfg(test)]
        {
            let _ = (repo, host);
            TEST_HOST_VARS
                .with(|t| t.borrow().clone())
                .unwrap_or_else(|| Err("no inventory in a unit test".into()))
        }
        #[cfg(not(test))]
        {
            let out = self.inventory(repo, &["--host", host])?;
            serde_json::from_slice::<serde_json::Value>(&out)
                .ok()
                .and_then(|v| v.as_object().cloned())
                .ok_or_else(|| format!("ansible-inventory --host {host} printed no object"))
        }
    }

    /// A variable as the core machine resolves it: the inventory's value for
    /// it ([`Self::host_vars`]), else the role's default, with
    /// `{{ zenoh_stack }}` and `{{ site_id }}` put in (`site_id` is the one the
    /// play passes). Anything else templated is not guessed. When the group
    /// holds more than one machine, or the inventory cannot be read, the
    /// group's own files decide, as [`Self::role_value`] ([`Self::mode`] says
    /// so).
    pub fn resolved(&self, repo: &Path, key: &str) -> Result<String, String> {
        match self.host(repo).map(|h| self.host_vars(repo, &h)) {
            Some(Ok(vars)) => self.value_in(repo, &vars, key),
            _ => self.role_value(repo, key),
        }
    }

    /// [`Self::resolved`] from given machine variables.
    pub fn value_in(
        &self,
        repo: &Path,
        vars: &serde_json::Map<String, serde_json::Value>,
        key: &str,
    ) -> Result<String, String> {
        let get = |k: &str| -> Option<String> {
            match vars.get(k) {
                Some(serde_json::Value::String(s)) => Some(s.clone()),
                Some(serde_json::Value::Number(n)) => Some(n.to_string()),
                Some(serde_json::Value::Bool(b)) => Some(b.to_string()),
                Some(_) => Some("{{ not a plain value }}".into()),
                None => role_default(repo, k),
            }
        };
        let stack = get("zenoh_stack")
            .unwrap_or_default()
            .replace("{{ site_id }}", &self.site_id);
        let v = get(key)
            .unwrap_or_default()
            .replace("{{ zenoh_stack }}", &stack)
            .replace("{{ site_id }}", &self.site_id);
        if v.is_empty() || v.contains("{{") || v.contains('\'') {
            return Err(format!(
                "our core router's goat-zenoh role declarations do not resolve (GB-236): {key} for [{}] is not a plain value (the inventory's value for its machine, else roles/goat-zenoh/defaults/main.yml, with site_id {} and zenoh_stack put in): '{v}'",
                self.group, self.site_id
            ));
        }
        plain_value(key, &v).map_err(|why| {
            format!(
                "our core router's goat-zenoh role declarations do not resolve (GB-236): {key} for [{}] {why}: '{v}'",
                self.group
            )
        })?;
        Ok(v)
    }

    /// A list variable as the core machine resolves it: the inventory's
    /// value for it ([`Self::host_vars`]), else the role's default; each
    /// element a plain string. A templated element, or a value that is not a
    /// list, is not guessed.
    pub fn resolved_list(&self, repo: &Path, key: &str) -> Result<Vec<String>, String> {
        let not = |why: String| {
            format!(
                "our core router's goat-zenoh role declarations do not resolve (GB-236): {key} for [{}] {why}",
                self.group
            )
        };
        let host = self.host(repo).ok_or_else(|| {
            not("cannot be read: the group does not hold exactly one machine".into())
        })?;
        let vars = self
            .host_vars(repo, &host)
            .map_err(|e| not(format!("cannot be read ({e})")))?;
        let v = match vars.get(key) {
            Some(v) => v.clone(),
            None => {
                let t = std::fs::read_to_string(
                    repo.join("ops/ansible/roles/goat-zenoh/defaults/main.yml"),
                )
                .unwrap_or_default();
                let d: serde_yaml::Value = serde_yaml::from_str(&t).unwrap_or_default();
                match d.get(key) {
                    None => serde_json::Value::Array(Vec::new()),
                    Some(y) => {
                        serde_json::to_value(y).map_err(|e| not(format!("is not a list ({e})")))?
                    }
                }
            }
        };
        let serde_json::Value::Array(items) = v else {
            return Err(not(format!("is not a list: {v}")));
        };
        items
            .iter()
            .map(|i| match i.as_str() {
                Some(s) if !s.is_empty() && !s.contains("{{") && !s.contains('\'') => {
                    plain_value(key, s)
                        .map(|_| s.to_string())
                        .map_err(|why| not(format!("holds '{s}', which {why}")))
                }
                _ => Err(not(format!("holds {i}, which is not a plain path"))),
            })
            .collect()
    }

    /// Where the role reads a router leaf file on the core machine, as the
    /// inventory resolves it ([`Self::host_vars`]): its `var`
    /// (`zenoh_router_leaf_cert_path` or `_key_path`), else the role's
    /// default, `goat_leaf(<file>, goat_router_leaf_site, goat_controller_state_dir)`
    /// with the machine's values of those two (site_id for the site).
    pub fn leaf_path(&self, repo: &Path, var: &str, file: &str) -> Result<PathBuf, String> {
        let not = |why: String| {
            format!(
                "our core router's goat-zenoh role declarations do not resolve (GB-236): {var} for [{}] {why}",
                self.group
            )
        };
        let host = self.host(repo).ok_or_else(|| {
            not("cannot be read: the group does not hold exactly one machine".into())
        })?;
        let vars = self
            .host_vars(repo, &host)
            .map_err(|e| not(format!("cannot be read ({e})")))?;
        let plain = |k: &str| -> Result<Option<String>, String> {
            match vars.get(k) {
                None => Ok(None),
                Some(serde_json::Value::String(s)) => {
                    let s = s.replace("{{ site_id }}", &self.site_id);
                    // The state root's declared form, `{{ lookup('env', 'HOME') }}/...`,
                    // is rendered by goat_leaf itself (filter_plugins/goat_leaf.py,
                    // _HOME_LOOKUP): the same pattern becomes `~`, which it expands.
                    let s = match k {
                        "goat_controller_state_dir" => {
                            home_lookup().replace_all(&s, "~").into_owned()
                        }
                        _ => s,
                    };
                    if s.is_empty() || s.contains("{{") {
                        Err(not(format!(
                            "takes {k} = '{s}', which is not a plain value"
                        )))
                    } else {
                        Ok(Some(s))
                    }
                }
                Some(v) => Err(not(format!("takes {k} = {v}, which is not a plain value"))),
            }
        };
        if let Some(p) = plain(var)? {
            return Ok(PathBuf::from(p));
        }
        let site = plain("goat_router_leaf_site")?.unwrap_or_else(|| self.site_id.clone());
        let root = plain("goat_controller_state_dir")?;
        super::admit_leaf::goat_leaf(repo, file, &site, root.as_deref()).ok_or_else(|| {
            not(format!(
                "cannot be resolved: goat_leaf({file}, {site}) failed"
            ))
        })
    }

    /// A variable as the role resolves it for this group: the group's own
    /// plain value, else the role's default, with `{{ site_id }}` and
    /// `{{ zenoh_stack }}` put in. Anything else templated is not guessed.
    pub fn role_value(&self, repo: &Path, key: &str) -> Result<String, String> {
        let default = |k: &str| role_default(repo, k);
        // A value the group sets is its own, plain or not: a templated one is
        // not replaced by the role's default.
        let keys = group_keys(repo, &self.group);
        let own = |k: &str| match keys.contains(k) {
            true => Some(
                super::preflight::group_var(repo, &self.group, k)
                    .unwrap_or_else(|| "{{ templated }}".into()),
            ),
            false => default(k),
        };
        let stack = own("zenoh_stack")
            .unwrap_or_default()
            .replace("{{ site_id }}", &self.site_id);
        let v = own(key)
            .unwrap_or_default()
            .replace("{{ zenoh_stack }}", &stack)
            .replace("{{ site_id }}", &self.site_id);
        if v.is_empty() || v.contains("{{") || v.contains('\'') {
            return Err(format!(
                "our core router's goat-zenoh role declarations do not resolve (GB-236): {key} for [{}] is not a plain value (group_vars/{}/, else roles/goat-zenoh/defaults/main.yml, with site_id {} and zenoh_stack put in): '{v}'",
                self.group, self.group, self.site_id
            ));
        }
        plain_value(key, &v).map_err(|why| {
            format!(
                "our core router's goat-zenoh role declarations do not resolve (GB-236): {key} for [{}] {why}: '{v}'",
                self.group
            )
        })?;
        Ok(v)
    }

    /// The `-i` arguments of every ansible call admission makes. A door
    /// inventory (`inventory/doors-groupvars.ini`) holds only the door's group
    /// variables over the site's groups, so it is read after
    /// `inventory/mgmt-hosts.ini`, as every door play reads it (join-node,
    /// docs/design/env-doors.md): the core group's variables may name another
    /// machine of the goatnet by `hostvars`, such as a joining site's router in
    /// `goat_zenoh_connect_endpoints` (tutorial 2), and only mgmt-hosts.ini
    /// lists it.
    fn inventory_args(&self, repo: &Path) -> String {
        let q = |s: &str| format!("'{}'", s.replace('\'', r"'\''"));
        let base = "inventory/mgmt-hosts.ini";
        if self.inventory == DOOR_INVENTORY && repo.join("ops/ansible").join(base).is_file() {
            format!("-i {} -i {}", q(base), q(&self.inventory))
        } else {
            format!("-i {}", q(&self.inventory))
        }
    }

    /// One Ansible module call on the group's machine, as the play reaches
    /// it. Its arguments go as JSON, so no value can add or repeat a key (in
    /// Ansible's `key=value` form a later key wins).
    fn module_cmd(&self, repo: &Path, module: &str, args: serde_json::Value) -> String {
        let q = |s: &str| format!("'{}'", s.replace('\'', r"'\''"));
        format!(
            "cd {} && {ANSIBLE_ENV} ../scripts/with-aws {} -- ansible {} {} -b -m {} -a {}",
            q(&repo.join("ops/ansible").display().to_string()),
            q(&crate::settings::aws_profile(repo)),
            q(&self.group),
            self.inventory_args(repo),
            module,
            q(&args.to_string())
        )
    }

    /// Copy `remote` on the core router to `local` on this machine.
    pub fn fetch_cmd(&self, repo: &Path, remote: &str, local: &Path) -> String {
        self.module_cmd(
            repo,
            "ansible.builtin.fetch",
            serde_json::json!({"src": remote, "dest": local.display().to_string(), "flat": true}),
        )
    }

    /// What `remote` on the core router is, without following a symbolic
    /// link (`ansible.builtin.stat`, `follow=no`).
    pub fn stat_cmd(&self, repo: &Path, remote: &str) -> String {
        self.module_cmd(
            repo,
            "ansible.builtin.stat",
            serde_json::json!({"path": remote, "follow": false, "get_checksum": false, "get_mime": false, "get_attributes": false}),
        )
    }

    /// Every symbolic link in the folder `remote` on the core router, hidden
    /// ones and those in its subfolders included (`ansible.builtin.find`).
    pub fn links_cmd(&self, repo: &Path, remote: &str) -> String {
        self.module_cmd(
            repo,
            "ansible.builtin.find",
            serde_json::json!({"paths": remote, "file_type": "link", "hidden": true, "recurse": true, "follow": false}),
        )
    }

    /// Copy `local` from this machine to `remote` on the core router.
    pub fn place_cmd(&self, repo: &Path, local: &Path, remote: &str) -> String {
        self.module_cmd(
            repo,
            "ansible.builtin.copy",
            serde_json::json!({"src": local.display().to_string(), "dest": remote}),
        )
    }

    pub fn route(&self) -> String {
        format!(
            "the goat-zenoh role's play {} on [{}] in {} (site_id {})",
            self.play, self.group, self.inventory, self.site_id
        )
    }
}

/// The CN the partner's edge presents, from the subjects of the agreement's
/// access-control fragment (`cert_common_names`). The fragment also names our
/// own outbound republisher (`fed.<us>.<them>.republisher.01`,
/// `compose::republisher_cn`), which is not the partner; it is left out. When
/// the agreement names the partner's edge leaf (`parties[].peering_cn` of the
/// partner, `agreed`), that is the CN, and the fragment must name it as its
/// one partner subject. Without it, the fragment's one partner subject is.
/// Refused when the fragment names no partner subject, or several.
pub fn fragment_cn(fragment: &str, agreed: Option<&str>) -> Result<String, String> {
    let re = regex::Regex::new(r#"cert_common_names\s*:\s*\[([^\]]*)\]"#).expect("regex");
    let q = regex::Regex::new(r#""([^"]+)""#).expect("regex");
    let mut cns: Vec<String> = Vec::new();
    for c in re.captures_iter(fragment) {
        for n in q.captures_iter(&c[1]) {
            if !cns.contains(&n[1].to_string()) {
                cns.push(n[1].to_string());
            }
        }
    }
    let partner: Vec<&String> = cns
        .iter()
        .filter(|c| !c.contains(".republisher."))
        .collect();
    match (partner.as_slice(), agreed) {
        (_, Some(a)) if partner.len() == 1 && partner[0] == a => Ok(a.to_string()),
        (_, Some(a)) if partner.iter().any(|c| c.as_str() == a) => Err(format!(
            "the fragment names several partner subject CNs: {}",
            partner.iter().map(|c| c.as_str()).collect::<Vec<_>>().join(", ")
        )),
        (_, Some(a)) if !cns.is_empty() => Err(format!(
            "the fragment names no subject with the CN the agreement gives the partner's edge ({a}); it names {}",
            cns.join(", ")
        )),
        ([one], None) => Ok((*one).clone()),
        ([], _) => Err("the fragment names no partner subject CN (cert_common_names)".into()),
        (many, _) => Err(format!(
            "the fragment names several partner subject CNs: {}",
            many.iter().map(|c| c.as_str()).collect::<Vec<_>>().join(", ")
        )),
    }
}

/// The file admission writes the core's admission of the partner into, in
/// the goat-zenoh role's own declarations: `group_vars/<group>/peerings.yml`.
pub fn peerings_file(repo: &Path, group: &str) -> PathBuf {
    repo.join("ops/ansible/group_vars")
        .join(group)
        .join("peerings.yml")
}

/// Whether a value holds a Jinja marker (`{{`, `{%` or `{#`): Ansible would
/// render it, so its literal text is not what the role reads.
fn is_templated(v: &str) -> bool {
    ["{{", "{%", "{#"].iter().any(|m| v.contains(m))
}

/// This partner's `zenoh_sovereign_peerings` entry as the fragment `goat
/// federate apply` rendered from the agreement declares it: the partner's
/// edge CN, and the fields the goat-zenoh role renders the partner's read
/// rules and our outbound republisher's subject from (roles/goat-zenoh
/// defaults, "Sovereign peerings (ADR 1157 P2)"). A field the fragment does
/// not grant is `None`: the agreement offers the partner nothing to read, or
/// we republish nothing to it.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Entry {
    pub cn: String,
    /// `fed-r-<them>`: our wire names the partner may read.
    pub release_key_exprs: Option<Vec<String>>,
    /// `fed-r-interest-<them>`: where the partner's interest may reach.
    pub release_interest_key_exprs: Option<Vec<String>>,
    /// The CN of subject `fed-rp-<them>`, our outbound republisher.
    pub republisher_cn: Option<String>,
    /// `fed-rp-r-<them>`: the offered release sets the republisher reads.
    pub republisher_release_key_exprs: Option<Vec<String>>,
}

#[cfg(test)]
impl Entry {
    /// An entry that grants the partner nothing beyond writing its own namespace.
    pub fn cn(cn: &str) -> Self {
        Entry {
            cn: cn.to_string(),
            ..Default::default()
        }
    }
}

/// The fields of [`Entry`] admission owns, in the order it writes them.
const ENTRY_FIELDS: &[&str] = &[
    "release_key_exprs",
    "release_interest_key_exprs",
    "republisher_cn",
    "republisher_release_key_exprs",
];

/// This partner's [`Entry`] from the fragment: `cn` is the partner's edge CN
/// ([`fragment_cn`]); the rest is read from the fragment's rules and subjects
/// by the ids `goat federate apply` gives them (crates/goat-federation
/// render.rs). Refused when a key expression or CN would not render into the
/// role's template unchanged, and when the republisher's subject and its read
/// rule are not both there.
pub fn fragment_entry(fragment: &str, them: &str, cn: &str) -> Result<Entry, String> {
    let ids = regex::Regex::new(r#"(?s)\{\s*id\s*:\s*"([^"]+)"\s*,([^{}]*?)\}"#).expect("regex");
    let list = |field: &str, body: &str| -> Option<Vec<String>> {
        let re = regex::Regex::new(&format!(r#"{field}\s*:\s*\[([^\]]*)\]"#)).expect("regex");
        let q = regex::Regex::new(r#""([^"]*)""#).expect("regex");
        re.captures(body)
            .map(|c| q.captures_iter(&c[1]).map(|n| n[1].to_string()).collect())
    };
    let mut rules: std::collections::BTreeMap<String, Vec<String>> = Default::default();
    let mut subjects: std::collections::BTreeMap<String, Vec<String>> = Default::default();
    for c in ids.captures_iter(fragment) {
        if let Some(k) = list("key_exprs", &c[2]) {
            rules.insert(c[1].to_string(), k);
        } else if let Some(n) = list("cert_common_names", &c[2]) {
            subjects.insert(c[1].to_string(), n);
        }
    }
    let rule = |id: String| -> Result<Option<Vec<String>>, String> {
        match rules.get(&id) {
            None => Ok(None),
            Some(k) if k.is_empty() => Ok(None),
            Some(k) => match k.iter().find(|x| !super::acl_entries::valid_key_expr(x)) {
                Some(bad) => Err(format!(
                    "the fragment's rule {id} holds the key expression {bad:?}, which the role cannot render unchanged"
                )),
                None => Ok(Some(k.clone())),
            },
        }
    };
    let republisher_cn = match subjects.get(&format!("fed-rp-{them}")).map(Vec::as_slice) {
        None | Some([]) => None,
        Some([one]) if super::acl_entries::valid_cn(one) => Some(one.clone()),
        Some([one]) => {
            return Err(format!(
                "the fragment's subject fed-rp-{them} names the CN {one:?}, which the role cannot render unchanged"
            ))
        }
        Some(many) => {
            return Err(format!(
                "the fragment's subject fed-rp-{them} names several CNs: {}",
                many.join(", ")
            ))
        }
    };
    let entry = Entry {
        cn: cn.to_string(),
        release_key_exprs: rule(format!("fed-r-{them}"))?,
        release_interest_key_exprs: rule(format!("fed-r-interest-{them}"))?,
        republisher_cn,
        republisher_release_key_exprs: rule(format!("fed-rp-r-{them}"))?,
    };
    if entry.republisher_cn.is_some() != entry.republisher_release_key_exprs.is_some() {
        return Err(format!(
            "the fragment has {} of our republisher for {them} without {}: the role renders its subject and its rules together",
            if entry.republisher_cn.is_some() { format!("subject fed-rp-{them}") } else { format!("rule fed-rp-r-{them}") },
            if entry.republisher_cn.is_some() { format!("rule fed-rp-r-{them}") } else { format!("subject fed-rp-{them}") },
        ));
    }
    if entry.republisher_cn.is_some() && entry.release_key_exprs.is_none() {
        return Err(format!(
            "the fragment has our republisher for {them} but no rule fed-r-{them}: the republisher writes the wire names that rule releases"
        ));
    }
    Ok(entry)
}

/// `zenoh_sovereign_peerings` with this partner's entry merged into what
/// `group_vars/<group>/peerings.yml` holds: another partner's entry is kept
/// as it is. In this partner's entry, `cn` and the fields of [`Entry`] are
/// set from the agreement's fragment, a field the fragment does not grant is
/// removed (the agreement no longer offers it), and every other key is kept.
/// Refused (GB-237) when another of the group's files sets the variable,
/// because it would then have two owners, and when an entry's `sovereign` is
/// a template, which no literal id matches.
pub fn merge_peerings(
    repo: &Path,
    group: &str,
    them: &str,
    entry: &Entry,
) -> Result<String, String> {
    let cn = entry.cn.as_str();
    let file = peerings_file(repo, group);
    one_owner(repo, group, &file)?;
    // The text is kept: everything but the list's own block is written back as read.
    let original: Option<String> = std::fs::read_to_string(&file).ok();
    let doc: serde_yaml::Value = match &original {
        Some(t) => serde_yaml::from_str(t).map_err(|e| {
            format!(
                "{} is not YAML ({e}) (GB-237). Nothing was written",
                file.display()
            )
        })?,
        None => serde_yaml::Value::Null,
    };
    // A mapping of variables, or nothing yet.
    let top = match &doc {
        serde_yaml::Value::Null => serde_yaml::Mapping::new(),
        serde_yaml::Value::Mapping(m) => m.clone(),
        _ => {
            return Err(format!(
                "{} is not a mapping of variables (GB-237): it is the core router group's group_vars file, so write it as `variable: value` lines. Nothing was written",
                file.strip_prefix(repo).unwrap_or(&file).display()
            ))
        }
    };
    let shown = file
        .strip_prefix(repo)
        .unwrap_or(&file)
        .display()
        .to_string();
    // What the file holds is kept, so it must be read whole: a value that is
    // not a list (a template that renders one, a mapping, a scalar) would read
    // as empty, and the file written back would hold this partner alone.
    let mut list: Vec<serde_yaml::Value> = match doc.get("zenoh_sovereign_peerings") {
        None | Some(serde_yaml::Value::Null) => Vec::new(),
        Some(serde_yaml::Value::Sequence(l)) => l.clone(),
        Some(other) => {
            let what = match other {
                serde_yaml::Value::String(t) if is_templated(t) => format!("the template {t:?}"),
                serde_yaml::Value::Mapping(_) => "a mapping".to_string(),
                _ => "not a list".to_string(),
            };
            return Err(format!(
                "{shown} sets zenoh_sovereign_peerings to {what} (GB-237): admission keeps every other partner's entry and must read them, so write the variable as a literal list of entries (sovereign, cn). Nothing was written"
            ));
        }
    };
    // An entry is found by its literal `sovereign`. One that is not a mapping
    // with a literal sovereign id would never match, so this partner would be
    // appended a second time.
    for (i, e) in list.iter().enumerate() {
        let sovereign = e.get("sovereign").and_then(|v| v.as_str());
        let why = match (e.as_mapping(), sovereign) {
            (None, _) => Some("is not a mapping of sovereign and cn".to_string()),
            (Some(_), None) => Some("has no literal sovereign".to_string()),
            (Some(_), Some(t)) if is_templated(t) => {
                Some(format!("has the sovereign template {t:?}"))
            }
            _ => None,
        };
        if let Some(why) = why {
            return Err(format!(
                "{shown}: entry {} of zenoh_sovereign_peerings {why} (GB-237): admission finds a partner's entry by its literal sovereign id, so write that entry's sovereign as the partner's id. Nothing was written",
                i + 1
            ));
        }
    }
    let key = |k: &str| serde_yaml::Value::String(k.into());
    let strings = |l: &[String]| serde_yaml::Value::Sequence(l.iter().map(|k| key(k)).collect());
    let set = |m: &mut serde_yaml::Mapping| {
        m.insert(key("cn"), key(cn));
        for field in ENTRY_FIELDS {
            let v = match *field {
                "release_key_exprs" => entry.release_key_exprs.as_deref().map(strings),
                "release_interest_key_exprs" => {
                    entry.release_interest_key_exprs.as_deref().map(strings)
                }
                "republisher_cn" => entry.republisher_cn.as_deref().map(key),
                _ => entry.republisher_release_key_exprs.as_deref().map(strings),
            };
            match v {
                Some(v) => {
                    m.insert(key(field), v);
                }
                None => {
                    m.remove(key(field));
                }
            }
        }
    };
    match list
        .iter_mut()
        .find(|e| e.get("sovereign").and_then(|v| v.as_str()) == Some(them))
    {
        Some(e) => {
            if let Some(m) = e.as_mapping_mut() {
                set(m);
            }
        }
        None => {
            let mut m = serde_yaml::Mapping::new();
            m.insert(key("sovereign"), key(them));
            set(&mut m);
            list.push(serde_yaml::Value::Mapping(m));
        }
    }
    let mut block = serde_yaml::Mapping::new();
    block.insert(
        key("zenoh_sovereign_peerings"),
        serde_yaml::Value::Sequence(list.clone()),
    );
    let block =
        serde_yaml::to_string(&serde_yaml::Value::Mapping(block)).map_err(|e| e.to_string())?;
    let refuse = |why: String| format!("{shown}: {why} (GB-237). Nothing was written");
    let text = match &original {
        // A new file: admission's header, then the list.
        None => format!("{}{block}", PEERINGS_HEADER.join("")),
        Some(t) => replace_list_block(t, &block).map_err(refuse)?,
    };
    // The rewrite must read back as the file did, but for the list: every other
    // variable with its value, the list as merged. Anything else is refused.
    let back: serde_yaml::Value = serde_yaml::from_str(&text)
        .map_err(|e| refuse(format!("the rewritten file would not be YAML ({e})")))?;
    let back = back.as_mapping().cloned().unwrap_or_default();
    let mut want = top.clone();
    want.insert(
        key("zenoh_sovereign_peerings"),
        serde_yaml::Value::Sequence(list),
    );
    if back != want {
        return Err(refuse(
            "admission cannot rewrite the list here without changing another variable (an anchor or alias shared with the list, or a layout it cannot split); edit zenoh_sovereign_peerings into a plain block list".into(),
        ));
    }
    Ok(text)
}

/// Refused (GB-237) when a file of the group other than `file` sets
/// `zenoh_sovereign_peerings`: the variable would then have two owners.
fn one_owner(repo: &Path, group: &str, file: &Path) -> Result<(), String> {
    let gv = repo.join("ops/ansible/group_vars");
    let mut others: Vec<PathBuf> = vec![
        gv.join(format!("{group}.yml")),
        gv.join(format!("{group}.yaml")),
    ];
    if let Ok(rd) = std::fs::read_dir(gv.join(group)) {
        others.extend(rd.filter_map(|e| e.ok().map(|e| e.path())));
    }
    for f in others.iter().filter(|f| *f != file) {
        let set = std::fs::read_to_string(f)
            .ok()
            .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
            .is_some_and(|d| d.get("zenoh_sovereign_peerings").is_some());
        if set {
            return Err(format!(
                "zenoh_sovereign_peerings is set in {}, and admission writes it in {} (GB-237): move the entries into {} and remove the variable from the other file",
                f.strip_prefix(repo).unwrap_or(f).display(),
                file.strip_prefix(repo).unwrap_or(file).display(),
                file.strip_prefix(repo).unwrap_or(file).display()
            ));
        }
    }
    Ok(())
}

/// The file of the group's group_vars whose `zenoh_sovereign_peerings` lists
/// `them` (an entry whose `sovereign` is that id), if any: where the core
/// declares the partner, whoever wrote it.
pub fn declaring_file(repo: &Path, group: &str, them: &str) -> Option<PathBuf> {
    let gv = repo.join("ops/ansible/group_vars");
    let mut files: Vec<PathBuf> = vec![
        gv.join(format!("{group}.yml")),
        gv.join(format!("{group}.yaml")),
    ];
    if let Ok(rd) = std::fs::read_dir(gv.join(group)) {
        let mut more: Vec<PathBuf> = rd.filter_map(|e| e.ok().map(|e| e.path())).collect();
        more.sort();
        files.extend(more);
    }
    files.into_iter().find(|f| {
        std::fs::read_to_string(f)
            .ok()
            .and_then(|t| serde_yaml::from_str::<serde_yaml::Value>(&t).ok())
            .and_then(|d| d.get("zenoh_sovereign_peerings").cloned())
            .and_then(|l| l.as_sequence().cloned())
            .is_some_and(|l| {
                l.iter()
                    .any(|e| e.get("sovereign").and_then(|v| v.as_str()) == Some(them))
            })
    })
}

fn peering_list(text: &str) -> Vec<serde_yaml::Value> {
    serde_yaml::from_str::<serde_yaml::Value>(text)
        .ok()
        .and_then(|d| d.get("zenoh_sovereign_peerings").cloned())
        .and_then(|l| l.as_sequence().cloned())
        .unwrap_or_default()
}

/// `zenoh_sovereign_peerings` as `text` (a peerings.yml) holds it: each
/// entry's (sovereign, cn). Empty when the text sets none.
pub fn peerings_in(text: &str) -> Vec<(String, String)> {
    peering_list(text)
        .iter()
        .filter_map(|e| {
            Some((
                e.get("sovereign")?.as_str()?.to_string(),
                e.get("cn")
                    .and_then(|c| c.as_str())
                    .unwrap_or_default()
                    .to_string(),
            ))
        })
        .collect()
}

/// Every certificate CN `text`'s `zenoh_sovereign_peerings` gives a
/// sovereign (`cn` and `republisher_cn`), with that sovereign.
pub fn peering_cns(text: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for e in peering_list(text) {
        let Some(s) = e.get("sovereign").and_then(|v| v.as_str()) else {
            continue;
        };
        for k in ["cn", "republisher_cn"] {
            if let Some(cn) = e.get(k).and_then(|v| v.as_str()).filter(|c| !c.is_empty()) {
                out.push((cn.to_string(), s.to_string()));
            }
        }
    }
    out
}

/// Refused unless `them` and every entry of `text`'s
/// `zenoh_sovereign_peerings` hold a sovereign id of 2 to 16 of a-z, 0-9 and
/// '-', every `cn` and `republisher_cn` only A-Z, a-z, 0-9, '.' and '-', and
/// every key-expression list ([`super::acl_entries::KEY_EXPR_FIELDS`]) is a
/// list of key expressions without space, quote or backslash, which the
/// template renders raw between quotes:
/// the rules of a sovereign are found by its id and CN, so another shape
/// could not be told apart.
pub fn check_peerings(text: &str, them: &str) -> Result<(), String> {
    use super::acl_entries::{valid_cn, valid_key_expr, valid_sovereign, KEY_EXPR_FIELDS};
    if !valid_sovereign(them) {
        return Err(format!(
            "the partner id '{them}' is not 2 to 16 of a-z, 0-9 and '-'"
        ));
    }
    for e in peering_list(text) {
        let s = e.get("sovereign").and_then(|v| v.as_str()).unwrap_or("");
        if !valid_sovereign(s) {
            return Err(format!(
                "a zenoh_sovereign_peerings entry's sovereign '{s}' is not 2 to 16 of a-z, 0-9 and '-'"
            ));
        }
        for k in ["cn", "republisher_cn"] {
            if let Some(v) = e.get(k) {
                let cn = v.as_str().unwrap_or("");
                if !valid_cn(cn) {
                    return Err(format!(
                        "the {k} '{cn}' of sovereign {s} is not only A-Z, a-z, 0-9, '.' and '-'"
                    ));
                }
            }
        }
        for k in KEY_EXPR_FIELDS {
            let Some(v) = e.get(*k).filter(|v| !v.is_null()) else {
                continue;
            };
            let Some(list) = v.as_sequence() else {
                return Err(format!(
                    "the {k} of sovereign {s} is not a list of key expressions"
                ));
            };
            for x in list {
                let ke = x.as_str().unwrap_or("");
                if !valid_key_expr(ke) {
                    return Err(format!(
                        "the {k} of sovereign {s} holds {ke:?}, which is not a key expression of printable ASCII without space, quote or backslash"
                    ));
                }
            }
        }
    }
    Ok(())
}

/// The CN the group's files declare for `them` in `zenoh_sovereign_peerings`.
pub fn declared_cn(repo: &Path, group: &str, them: &str) -> Option<String> {
    let f = declaring_file(repo, group, them)?;
    peerings_in(&std::fs::read_to_string(f).ok()?)
        .into_iter()
        .find(|(s, _)| s == them)
        .map(|(_, cn)| cn)
        .filter(|cn| !cn.is_empty())
}

/// `group_vars/<group>/peerings.yml` without this partner's entry, for the
/// back-out (ADR 1234): every other line is kept byte for byte, as admission
/// keeps them, and the last partner leaves `zenoh_sovereign_peerings: []`.
/// `Ok(None)` when the file does not list the partner. Refused (GB-237) on
/// what admission refuses: another file of the group setting the variable, a
/// list that is not literal, an entry without a literal sovereign id, or a
/// layout the rewrite would change.
pub fn remove_peering(repo: &Path, group: &str, them: &str) -> Result<Option<String>, String> {
    let file = peerings_file(repo, group);
    let shown = file
        .strip_prefix(repo)
        .unwrap_or(&file)
        .display()
        .to_string();
    let refuse = |why: String| format!("{shown}: {why} (GB-237). Nothing was written");
    let Ok(original) = std::fs::read_to_string(&file) else {
        return Ok(None);
    };
    one_owner(repo, group, &file)?;
    let doc: serde_yaml::Value =
        serde_yaml::from_str(&original).map_err(|e| refuse(format!("it is not YAML ({e})")))?;
    let Some(top) = doc.as_mapping() else {
        return Ok(None);
    };
    let list = match top.get("zenoh_sovereign_peerings") {
        None | Some(serde_yaml::Value::Null) => return Ok(None),
        Some(serde_yaml::Value::Sequence(l)) => l.clone(),
        Some(_) => {
            return Err(refuse(
                "zenoh_sovereign_peerings is not a literal list of entries".into(),
            ))
        }
    };
    for (i, e) in list.iter().enumerate() {
        match e.get("sovereign").and_then(|v| v.as_str()) {
            Some(t) if !is_templated(t) => {}
            _ => {
                return Err(refuse(format!(
                    "entry {} of zenoh_sovereign_peerings has no literal sovereign id, so the back-out cannot tell whether it is {them}'s",
                    i + 1
                )))
            }
        }
    }
    let kept: Vec<serde_yaml::Value> = list
        .iter()
        .filter(|e| e.get("sovereign").and_then(|v| v.as_str()) != Some(them))
        .cloned()
        .collect();
    if kept.len() == list.len() {
        return Ok(None);
    }
    let key = |k: &str| serde_yaml::Value::String(k.into());
    let mut block = serde_yaml::Mapping::new();
    block.insert(
        key("zenoh_sovereign_peerings"),
        serde_yaml::Value::Sequence(kept.clone()),
    );
    let block =
        serde_yaml::to_string(&serde_yaml::Value::Mapping(block)).map_err(|e| e.to_string())?;
    let text = replace_list_block(&original, &block).map_err(refuse)?;
    let back: serde_yaml::Value = serde_yaml::from_str(&text)
        .map_err(|e| refuse(format!("the rewritten file would not be YAML ({e})")))?;
    let mut want = top.clone();
    want.insert(
        key("zenoh_sovereign_peerings"),
        serde_yaml::Value::Sequence(kept),
    );
    if back.as_mapping() != Some(&want) {
        return Err(refuse(
            "the back-out cannot take the entry out here without changing another variable (an anchor or alias shared with the list, or a layout it cannot split)".into(),
        ));
    }
    Ok(Some(text))
}

/// The comment admission writes at the top of a new peerings.yml.
const PEERINGS_HEADER: [&str; 2] = [
    "# Each partner this core admits (the goat-zenoh role's zenoh_sovereign_peerings),\n",
    "# written by phase 10's admission from the agreement's access-control fragment.\n",
];

/// `text` with its top-level `zenoh_sovereign_peerings` block replaced by `block`
/// and every other line kept byte for byte. A block-style file's variables start
/// at column 0: a variable's block is its key line and the lines after it that
/// are indented or are sequence items (`-` at column 0), up to the next key line.
/// Comment and blank lines after the block's last item belong to what follows.
/// No such variable yet: `block` is added after the last line. Refused (the
/// reason, without the code): a flow-style top level, the variable twice, or a
/// comment inside the block, which the rewrite could not keep.
fn replace_list_block(text: &str, block: &str) -> Result<String, String> {
    let lines: Vec<&str> = text.split_inclusive('\n').collect();
    let is_content = |l: &str| !l.trim().is_empty() && !l.starts_with('#');
    let is_key = |l: &str| {
        is_content(l)
            && !l.starts_with([' ', '\t', '-'])
            && !l.starts_with("---")
            && !l.starts_with("...")
    };
    if let Some(first) = lines
        .iter()
        .find(|l| is_content(l) && !l.starts_with("---"))
    {
        if first.trim_start().starts_with(['{', '[']) {
            return Err("its top level is flow style ({ ... }), which admission cannot split into variables; write it as one `variable: value` block per line".into());
        }
    }
    let is_list_key = |l: &str| {
        let k = l
            .split(':')
            .next()
            .unwrap_or("")
            .trim()
            .trim_matches(['"', '\'']);
        is_key(l) && l.contains(':') && k == "zenoh_sovereign_peerings"
    };
    let starts: Vec<usize> = (0..lines.len())
        .filter(|&i| is_list_key(lines[i]))
        .collect();
    match starts.as_slice() {
        [] => {
            let sep = if text.is_empty() || text.ends_with('\n') {
                ""
            } else {
                "\n"
            };
            Ok(format!("{text}{sep}{block}"))
        }
        [i0] => {
            // The block ends at the next key line or at a document marker (`---`, `...`).
            let is_marker = |l: &str| l.starts_with("---") || l.starts_with("...");
            let next = (i0 + 1..lines.len())
                .find(|&i| is_key(lines[i]) || is_marker(lines[i]))
                .unwrap_or(lines.len());
            // The block ends at its last content line; trailing comments and blank
            // lines stay with what follows.
            let end = (*i0..next)
                .rev()
                .find(|&i| is_content(lines[i]))
                .unwrap_or(*i0);
            if let Some(i) = (*i0..=end).find(|&i| lines[i].contains('#')) {
                return Err(format!(
                    "line {} is inside zenoh_sovereign_peerings and holds a '#', and admission rewrites that list and cannot keep a comment in it; move the comment above the list or out of the file",
                    i + 1
                ));
            }
            Ok(format!(
                "{}{block}{}",
                lines[..*i0].concat(),
                lines[end + 1..].concat()
            ))
        }
        _ => Err("zenoh_sovereign_peerings is set more than once in it; keep one".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn checkout(files: &[(&str, &str)]) -> tempfile::TempDir {
        let d = tempfile::tempdir().unwrap();
        let base: &[(&str, &str)] = &[
            ("ops/ansible/roles/goat-zenoh/defaults/main.yml", "zenoh_router_image: \"x\"\nzenoh_sovereign_peerings: []\n"),
            ("ops/ansible/zenoh-deploy.yml", "- hosts: \"{{ target | mandatory }}\"\n"),
            ("ops/pins/fleet-pins.yaml", "components:\n  zenoh-router:\n    var: zenoh_router_image\n    ledger_component: zagros-zenoh\n    deploy_playbook: zenoh-deploy.yml\n  other:\n    var: other_image\n"),
        ];
        for (rel, text) in base.iter().chain(files.iter()) {
            let f = d.path().join(rel);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, text).unwrap();
        }
        d
    }

    const INV: (&str, &str) = (
        "ops/ansible/inventory/core-router.ini",
        "[core_router]\nzagros-core ansible_host=192.0.2.10 ansible_user=goat\n",
    );
    const GV: (&str, &str) = (
        "ops/ansible/group_vars/core_router/zenoh.yml",
        "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: zagros\n",
    );

    #[test]
    fn the_back_out_takes_one_partner_out_and_keeps_every_other_line() {
        let f = "ops/ansible/group_vars/core_router/peerings.yml";
        let r = checkout(&[(
            f,
            "# kept\nzenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.zagros.01\n  extra: 1\n- sovereign: xac\n  cn: fed.xac.zagros.01\n\n# after\nzenoh_from_retention_days: 7\n",
        )]);
        assert_eq!(
            remove_peering(r.path(), "core_router", "xab").unwrap().unwrap(),
            "# kept\nzenoh_sovereign_peerings:\n- sovereign: xac\n  cn: fed.xac.zagros.01\n\n# after\nzenoh_from_retention_days: 7\n"
        );
        assert_eq!(
            remove_peering(r.path(), "core_router", "xad").unwrap(),
            None,
            "a partner not listed"
        );
        let r = checkout(&[(
            f,
            "zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.zagros.01\n",
        )]);
        assert_eq!(
            remove_peering(r.path(), "core_router", "xab")
                .unwrap()
                .unwrap(),
            "zenoh_sovereign_peerings: []\n"
        );
        assert_eq!(
            remove_peering(checkout(&[]).path(), "core_router", "xab").unwrap(),
            None,
            "no file"
        );
    }

    #[test]
    fn the_back_out_refuses_what_admission_refuses() {
        let f = "ops/ansible/group_vars/core_router/peerings.yml";
        for (files, why) in [
            (
                vec![
                    (f, "zenoh_sovereign_peerings:\n- sovereign: xab\n"),
                    (
                        "ops/ansible/group_vars/core_router/zenoh.yml",
                        "zenoh_sovereign_peerings: []\n",
                    ),
                ],
                "is set in",
            ),
            (
                vec![(f, "zenoh_sovereign_peerings: \"{{ others }}\"\n")],
                "not a literal list",
            ),
            (
                vec![(f, "zenoh_sovereign_peerings:\n- sovereign: \"{{ p }}\"\n")],
                "no literal sovereign",
            ),
        ] {
            let r = checkout(&files);
            let e = remove_peering(r.path(), "core_router", "xab").unwrap_err();
            assert!(e.contains(why) && e.contains("GB-237"), "{e}");
        }
    }

    #[test]
    fn the_role_core_comes_from_the_group_whose_vars_configure_the_role() {
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/inventory/zagros-site.ini",
                "[edge]\nzagros-edge ansible_host=192.0.2.20\n",
            ),
        ]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        assert_eq!(
            c,
            RoleCore {
                group: "core_router".into(),
                inventory: "inventory/core-router.ini".into(),
                site_id: "zagros".into(),
                play: "zenoh-deploy.yml".into(),
                machines: 1,
            }
        );
        let cmd = c.play_cmd(r.path(), true);
        assert!(cmd.contains("-i 'inventory/core-router.ini' -e target='core_router' -e site_id='zagros' 'zenoh-deploy.yml' --check --diff"), "{cmd}");
        assert!(!c.play_cmd(r.path(), false).contains("--check"));
    }

    /// A core configured through a door inventory, as a goatlite's is: every
    /// ansible call reads inventory/mgmt-hosts.ini first, so the core group's
    /// variables can name another machine of the goatnet by hostvars (a
    /// joining site's router, tutorial 2). With the door inventory alone that
    /// lookup failed and the dry run before approval stopped (GB-195).
    #[test]
    fn a_door_inventory_is_read_after_the_site_inventory() {
        let core = RoleCore {
            group: "zagros_hosts".into(),
            inventory: DOOR_INVENTORY.into(),
            site_id: "zagros".into(),
            play: ADMIT_PLAY.into(),
            machines: 1,
        };
        let r = checkout(&[("ops/ansible/inventory/mgmt-hosts.ini", "[zagros_hosts]\nmgmt-zagros-01 ansible_host=192.0.2.10\n[beta_hosts]\nbeta-core-1 ansible_host=192.0.2.11\n")]);
        let both = "-i 'inventory/mgmt-hosts.ini' -i 'inventory/doors-groupvars.ini' ";
        let play = core.play_cmd(r.path(), true);
        assert!(
            play.contains(&format!(
                "ansible-preflight.sh {both}-e target='zagros_hosts'"
            )),
            "{play}"
        );
        let fetch = core.fetch_cmd(r.path(), "/etc/x", Path::new("/w/x"));
        assert!(
            fetch.contains(&format!("ansible 'zagros_hosts' {both}-b ")),
            "{fetch}"
        );
        // No mgmt-hosts.ini in the checkout: the door inventory alone, as before.
        let bare = checkout(&[]);
        assert!(core
            .play_cmd(bare.path(), true)
            .contains("ansible-preflight.sh -i 'inventory/doors-groupvars.ini' -e "));
        // Any other inventory is read alone.
        let other = RoleCore {
            inventory: "inventory/core-router.ini".into(),
            ..core
        };
        assert!(other
            .play_cmd(r.path(), true)
            .contains("ansible-preflight.sh -i 'inventory/core-router.ini' -e "));
    }

    /// A core whose fleet pins deploy the router with another play is
    /// refused: the admission subset is listed for zenoh-deploy.yml.
    #[test]
    fn a_core_deployed_by_another_play_is_refused() {
        let r = checkout(&[
            INV,
            GV,
            ("ops/ansible/router-deploy.yml", "- hosts: \"{{ target | mandatory }}\"\n"),
            (
                "ops/pins/fleet-pins.yaml",
                "components:\n  zenoh-router:\n    var: zenoh_router_image\n    deploy_playbook: router-deploy.yml\n",
            ),
        ]);
        let e = find(r.path(), "xab_core").unwrap_err();
        assert!(
            e.contains("router-deploy.yml") && e.contains("zenoh-deploy.yml"),
            "{e}"
        );
    }

    #[test]
    fn the_org_fragment_path_is_the_roles_with_site_id_and_stack_put_in() {
        let role = ("ops/ansible/roles/goat-zenoh/defaults/main.yml", "zenoh_router_image: x\nzenoh_stack: \"{{ site_id }}-zenoh\"   # a comment\ngoat_zenoh_acl_org_path: \"/etc/{{ zenoh_stack }}/acl-org-fragment.json5\"\n");
        let r = checkout(&[INV, GV, role]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        assert_eq!(c.machines, 1);
        assert_eq!(
            c.role_value(r.path(), "goat_zenoh_acl_org_path").unwrap(),
            "/etc/zagros-zenoh/acl-org-fragment.json5"
        );
        let fetch = c.fetch_cmd(
            r.path(),
            "/etc/zagros-zenoh/acl-org-fragment.json5",
            Path::new("/w/fetched/org.json5"),
        );
        assert!(fetch.contains("ansible 'core_router' -i 'inventory/core-router.ini' -b -m ansible.builtin.fetch -a '{\"src\":\"/etc/zagros-zenoh/acl-org-fragment.json5\",\"dest\":\"/w/fetched/org.json5\",\"flat\":true}'"), "{fetch}");
        let place = c.place_cmd(
            r.path(),
            Path::new("/w/staged/org.json5"),
            "/etc/zagros-zenoh/acl-org-fragment.json5",
        );
        assert!(place.contains("-m ansible.builtin.copy -a '{\"src\":\"/w/staged/org.json5\",\"dest\":\"/etc/zagros-zenoh/acl-org-fragment.json5\"}'"), "{place}");
        // The group's own value wins; a template the role does not resolve here is refused.
        let gv = ("ops/ansible/group_vars/core_router/zenoh.yml", "zenoh_router_image: x\nsite_id: zagros\ngoat_zenoh_acl_org_path: /srv/zenoh/org.json5\nzenoh_stack: \"{{ other }}\"\n");
        let r = checkout(&[INV, gv, role]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        assert_eq!(
            c.role_value(r.path(), "goat_zenoh_acl_org_path").unwrap(),
            "/srv/zenoh/org.json5"
        );
        let r = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.yml",
                "zenoh_router_image: x\nsite_id: zagros\nzenoh_stack: \"{{ other }}\"\n",
            ),
            role,
        ]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        assert!(c
            .role_value(r.path(), "goat_zenoh_acl_org_path")
            .unwrap_err()
            .contains("(GB-236)"));
    }

    const FRAG: &str = "##ACL-ORG-REGION subjects\n      {\n        id: \"fed-xab\",\n        cert_common_names: [\"fed.xab.zagros.01\"],\n      },\n##ACL-ORG-REGION policies\n";

    /// The fragment apply renders names the partner's edge and our own
    /// outbound republisher. The CN admitted is the one the agreement gives
    /// the partner's edge, whatever the order of the subjects.
    #[test]
    fn the_partner_cn_is_the_agreed_one_beside_our_republisher() {
        let both = |first: &str, second: &str| {
            format!("##ACL-ORG-REGION subjects\n  {{ id: \"a\", cert_common_names: [\"{first}\"] }},\n  {{ id: \"b\", cert_common_names: [\"{second}\"] }},\n")
        };
        let (edge, ours) = ("fed.xab.xaa.01", "fed.xaa.xab.republisher.01");
        for f in [both(edge, ours), both(ours, edge)] {
            assert_eq!(fragment_cn(&f, Some(edge)).unwrap(), edge, "{f}");
            assert_eq!(fragment_cn(&f, None).unwrap(), edge, "{f}");
        }
        // Two partner candidates are still refused.
        let two = both(edge, "fed.xab.xaa.02");
        assert!(fragment_cn(&two, Some(edge))
            .unwrap_err()
            .contains("several partner"));
        assert!(fragment_cn(&two, None)
            .unwrap_err()
            .contains("several partner"));
        // A fragment without the agreed CN is refused, naming what it has.
        let other = both("fed.xac.xaa.01", ours);
        assert!(fragment_cn(&other, Some(edge))
            .unwrap_err()
            .contains("fed.xac.xaa.01"));
    }

    /// The whole entry, read from a fragment as `goat federate apply` renders
    /// it (tests/fixtures/backout-role-core/org-admitted.json5), merged into
    /// an entry holding only sovereign and cn, as phases 9 and 10 leave it.
    #[test]
    fn the_whole_entry_is_read_from_the_fragment() {
        let frag = include_str!("../../tests/fixtures/backout-role-core/org-admitted.json5");
        let e = fragment_entry(frag, "xab", "fed.xab.xaa.01").unwrap();
        let v = |l: &[&str]| Some(l.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        assert_eq!(
            e,
            Entry {
                cn: "fed.xab.xaa.01".into(),
                release_key_exprs: v(&["from/xaa/all/**", "from/xaa/xab/**"]),
                release_interest_key_exprs: v(&["from/xaa/**"]),
                republisher_cn: Some("fed.xaa.xab.republisher.01".into()),
                republisher_release_key_exprs: v(&["release/all/**", "release/xab/**"]),
            }
        );
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/group_vars/core_router/peerings.yml",
                "zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n",
            ),
        ]);
        let text = merge_peerings(r.path(), "core_router", "xab", &e).unwrap();
        let doc: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
        let got = &doc["zenoh_sovereign_peerings"][0];
        assert_eq!(got["release_key_exprs"][1], "from/xaa/xab/**", "{text}");
        assert_eq!(
            got["release_interest_key_exprs"][0], "from/xaa/**",
            "{text}"
        );
        assert_eq!(
            got["republisher_cn"], "fed.xaa.xab.republisher.01",
            "{text}"
        );
        assert_eq!(
            got["republisher_release_key_exprs"][0], "release/all/**",
            "{text}"
        );
        // A receive-only fragment grants nothing to read and no republisher.
        assert_eq!(
            fragment_entry(FRAG, "xab", "fed.xab.zagros.01").unwrap(),
            Entry::cn("fed.xab.zagros.01")
        );
        // The republisher's subject without its read rule is refused.
        let half = frag.replace("id: \"fed-rp-r-xab\"", "id: \"other\"");
        assert!(fragment_entry(&half, "xab", "fed.xab.xaa.01")
            .unwrap_err()
            .contains("without rule fed-rp-r-xab"));
        // A key expression the template cannot render unchanged is refused.
        let bad = frag.replace("\"from/xaa/xab/**\"", "\"from/xaa/x b/**\"");
        assert!(fragment_entry(&bad, "xab", "fed.xab.xaa.01")
            .unwrap_err()
            .contains("fed-r-xab"));
    }

    #[test]
    fn the_partner_entry_is_merged_from_the_fragments_subject() {
        assert_eq!(fragment_cn(FRAG, None).unwrap(), "fed.xab.zagros.01");
        assert_eq!(
            fragment_cn(FRAG, Some("fed.xab.zagros.01")).unwrap(),
            "fed.xab.zagros.01"
        );
        assert!(fragment_cn("no subjects", None).is_err());
        assert!(fragment_cn("cert_common_names: [\"a\", \"b\"]", None)
            .unwrap_err()
            .contains("several"));
        // A new file: this partner's entry alone.
        let r = checkout(&[INV, GV]);
        let text = merge_peerings(
            r.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap();
        let v: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
        assert_eq!(v["zenoh_sovereign_peerings"][0]["sovereign"], "xab");
        assert_eq!(v["zenoh_sovereign_peerings"][0]["cn"], "fed.xab.zagros.01");
        // Another partner kept, this partner's other keys kept, its CN replaced,
        // and a grant the fragment no longer makes taken out.
        let r = checkout(&[INV, GV, ("ops/ansible/group_vars/core_router/peerings.yml",
            "zenoh_sovereign_peerings:\n- sovereign: xac\n  cn: fed.xac.zagros.01\n- sovereign: xab\n  cn: old\n  note: kept\n  release_key_exprs: [from/zagros/REL-ALL/**]\n")]);
        let text = merge_peerings(
            r.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap();
        let v: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
        let l = v["zenoh_sovereign_peerings"].as_sequence().unwrap();
        assert_eq!(l.len(), 2);
        assert_eq!(l[0]["sovereign"], "xac");
        assert_eq!(
            (l[1]["cn"].as_str(), l[1]["note"].as_str()),
            (Some("fed.xab.zagros.01"), Some("kept"))
        );
        assert!(l[1].get("release_key_exprs").is_none(), "{text}");
        assert_eq!(
            merge_peerings(
                r.path(),
                "core_router",
                "xab",
                &Entry::cn("fed.xab.zagros.01")
            )
            .unwrap()
            .matches("sovereign: xab")
            .count(),
            1
        );
        // Set in another of the group's files: two owners, refused.
        let r = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.yml",
                "zenoh_router_image: x\nsite_id: zagros\nzenoh_sovereign_peerings: []\n",
            ),
        ]);
        assert!(
            merge_peerings(r.path(), "core_router", "xab", &Entry::cn("c"))
                .unwrap_err()
                .contains("(GB-237)")
        );
    }

    #[test]
    fn an_entry_whose_sovereign_is_templated_is_refused_not_appended_beside() {
        // The entry is found by its literal `sovereign`; a templated one would
        // never match, and a second entry for the same partner would be added.
        for templated in [
            "\"{{ partner_id }}\"",
            "\"{% if x %}xab{% endif %}\"",
            "\"xab{# the partner #}\"",
        ] {
            let r = checkout(&[
                INV,
                GV,
                (
                    "ops/ansible/group_vars/core_router/peerings.yml",
                    &format!("zenoh_sovereign_peerings:\n- sovereign: {templated}\n  cn: fed.xab.zagros.01\n"),
                ),
            ]);
            let e = merge_peerings(
                r.path(),
                "core_router",
                "xab",
                &Entry::cn("fed.xab.zagros.01"),
            )
            .unwrap_err();
            assert!(
                e.contains("(GB-237)") && e.contains("literal sovereign id"),
                "{templated}: {e}"
            );
        }
        // The whole list as a template, a mapping or a scalar: refused, not
        // read as empty (which would write this partner alone, dropping the rest).
        for (value, said) in [
            ("\"{{ partners | to_entries }}\"", "the template"),
            ("{xac: {cn: fed.xac.zagros.01}}", "a mapping"),
            ("7", "not a list"),
        ] {
            let r = checkout(&[
                INV,
                GV,
                (
                    "ops/ansible/group_vars/core_router/peerings.yml",
                    &format!("zenoh_sovereign_peerings: {value}\n"),
                ),
            ]);
            let before = std::fs::read_to_string(
                r.path()
                    .join("ops/ansible/group_vars/core_router/peerings.yml"),
            )
            .unwrap();
            let e = merge_peerings(
                r.path(),
                "core_router",
                "xab",
                &Entry::cn("fed.xab.zagros.01"),
            )
            .unwrap_err();
            assert!(
                e.contains("(GB-237)") && e.contains(said) && e.contains("Nothing was written"),
                "{value}: {e}"
            );
            assert_eq!(
                std::fs::read_to_string(
                    r.path()
                        .join("ops/ansible/group_vars/core_router/peerings.yml")
                )
                .unwrap(),
                before
            );
        }
        // Another partner's templated entry is named by its position, not as this partner.
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/group_vars/core_router/peerings.yml",
                "zenoh_sovereign_peerings:\n- sovereign: xac\n  cn: c\n- sovereign: \"{{ other }}\"\n  cn: d\n",
            ),
        ]);
        let e = merge_peerings(
            r.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap_err();
        assert!(
            e.contains("entry 2") && !e.contains("sovereign: xab"),
            "{e}"
        );
        // A literal entry is matched, as before.
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/group_vars/core_router/peerings.yml",
                "zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: old\n",
            ),
        ]);
        let text = merge_peerings(
            r.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap();
        assert_eq!(text.matches("sovereign: xab").count(), 1, "{text}");
    }

    #[test]
    fn no_group_configuring_the_role_finds_nothing() {
        let r = checkout(&[INV]);
        assert_eq!(find(r.path(), "xab_core").unwrap(), None);
    }

    #[test]
    fn site_id_from_a_site_hosts_group_name_else_refused() {
        let r = checkout(&[
            (
                "ops/ansible/inventory/mgmt.ini",
                "[zagros_hosts]\nh1 ansible_host=192.0.2.10\n",
            ),
            (
                "ops/ansible/group_vars/zagros_hosts/zenoh.yml",
                "zenoh_router_image: x\n",
            ),
        ]);
        assert_eq!(
            find(r.path(), "xab_core").unwrap().unwrap().site_id,
            "zagros"
        );
        let r = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.yml",
                "zenoh_router_image: x\n",
            ),
        ]);
        let e = find(r.path(), "xab_core").unwrap_err();
        assert!(
            e.contains("(GB-236)") && e.contains("declare site_id in group_vars/core_router/"),
            "{e}"
        );
    }

    #[test]
    fn several_role_groups_are_narrowed_by_the_peerings_core_address_or_refused() {
        let two = ("ops/ansible/inventory/core-router.ini", "[core_router]\nzagros-core ansible_host=192.0.2.10\n[spare_router]\nspare ansible_host=192.0.2.11\n");
        let gv2 = (
            "ops/ansible/group_vars/spare_router.yml",
            "zenoh_router_image: y\nsite_id: spare\n",
        );
        let r = checkout(&[two, GV, gv2]);
        let e = find(r.path(), "xab_core").unwrap_err();
        assert!(
            e.contains("(GB-236)")
                && e.contains("[core_router] in inventory/core-router.ini")
                && e.contains("[spare_router]"),
            "{e}"
        );
        let r = checkout(&[
            two,
            GV,
            gv2,
            (
                "ops/ansible/inventory/peering-xab_edge.ini",
                "[xab_core]\nzagros-core-xab ansible_host=192.0.2.10\n",
            ),
        ]);
        assert_eq!(
            find(r.path(), "xab_core").unwrap().unwrap().group,
            "core_router"
        );
    }

    /// A goatlite's group_vars carry a rendered pins.yml that sets every
    /// component's image variable, each with a deploy play of its own. The
    /// core router's play is the one whose variable the goat-zenoh role reads.
    #[test]
    fn the_play_is_the_role_variables_when_pins_yml_sets_every_image() {
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/pins/fleet-pins.yaml",
                "components:\n  zenoh-router:\n    var: zenoh_router_image\n    ledger_component: zagros-zenoh\n    deploy_playbook: zenoh-deploy.yml\n  portal:\n    var: portal_image\n    deploy_playbook: portal-deploy.yml\n",
            ),
            ("ops/ansible/portal-deploy.yml", "- hosts: \"{{ target | mandatory }}\"\n"),
            (
                "ops/ansible/group_vars/core_router/pins.yml",
                "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nportal_image: \"ghcr.io/example-org/portal@sha256:00\"\n",
            ),
        ]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        assert_eq!(c.play, "zenoh-deploy.yml");
    }

    #[test]
    fn no_deploy_play_for_the_groups_image_variable_is_refused() {
        let r = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.yml",
                "zenoh_sovereign_peerings: []\nsite_id: zagros\n",
            ),
        ]);
        let e = find(r.path(), "xab_core").unwrap_err();
        assert!(e.contains("(GB-236)") && e.contains("fleet pin"), "{e}");
    }

    /// peerings.yml may hold more than the list. Admission changes only
    /// `zenoh_sovereign_peerings`; every other key and value stays as it was.
    #[test]
    fn admission_keeps_every_other_key_in_peerings_yml() {
        let body = "zenoh_peering_note: kept\nzenoh_sovereign_peerings:\n- sovereign: xac\n  cn: fed.xac.zagros.01\nzenoh_peering_limits:\n  xac: {rate: 100, size: 4096}\n  nested:\n    deep: [1, 2]\n";
        let r = checkout(&[
            INV,
            GV,
            ("ops/ansible/group_vars/core_router/peerings.yml", body),
        ]);
        let text = merge_peerings(
            r.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap();
        let before: serde_yaml::Value = serde_yaml::from_str(body).unwrap();
        let after: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
        let (b, a) = (before.as_mapping().unwrap(), after.as_mapping().unwrap());
        assert_eq!(a.len(), b.len(), "no key added or dropped: {text}");
        for (k, v) in b {
            if k.as_str() == Some("zenoh_sovereign_peerings") {
                continue;
            }
            assert_eq!(a.get(k), Some(v), "{k:?} unchanged: {text}");
        }
        let l = after["zenoh_sovereign_peerings"].as_sequence().unwrap();
        assert_eq!(l.len(), 2, "{text}");
        assert_eq!(
            (l[0]["sovereign"].as_str(), l[1]["sovereign"].as_str()),
            (Some("xac"), Some("xab"))
        );
        // A second admission over admission's own output (its header comment included) works.
        let r2 = checkout(&[
            INV,
            GV,
            ("ops/ansible/group_vars/core_router/peerings.yml", &text),
        ]);
        let again = merge_peerings(
            r2.path(),
            "core_router",
            "xad",
            &Entry::cn("fed.xad.zagros.01"),
        )
        .unwrap();
        let v: serde_yaml::Value = serde_yaml::from_str(&again).unwrap();
        assert_eq!(
            v["zenoh_peering_limits"], before["zenoh_peering_limits"],
            "{again}"
        );
        assert_eq!(
            v["zenoh_sovereign_peerings"].as_sequence().unwrap().len(),
            3,
            "{again}"
        );
    }

    /// Admission replaces only the `zenoh_sovereign_peerings` block and keeps
    /// every other line of the file byte for byte: comments anywhere outside the
    /// list (leading, between variables, after a value, after an apostrophe in a
    /// plain scalar), blank lines, `---`, and values whose meaning depends on their
    /// exact text (`0644`, which YAML 1.1 and so Ansible read as the int 420).
    #[test]
    fn every_line_outside_the_list_is_kept_byte_for_byte() {
        let head = "# who to call: the platform team\n#\n---\nzenoh_peering_note: it's agreed  # remove after the review\nzenoh_mode: 0644\n\n# the limits below are per partner\nzenoh_peering_limits:\n  xac: {rate: 100}  # agreed 2026-11-01\n";
        let list = "zenoh_sovereign_peerings:\n- sovereign: xac\n  cn: fed.xac.zagros.01\n";
        let tail = "# end of the partners\nzenoh_peering_room: \"room #4\"\n";
        let body = format!("{head}{list}{tail}");
        let r = checkout(&[
            INV,
            GV,
            ("ops/ansible/group_vars/core_router/peerings.yml", &body),
        ]);
        let text = merge_peerings(
            r.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap();
        assert!(
            text.starts_with(head),
            "everything before the list, byte for byte:\n{text}"
        );
        assert!(
            text.ends_with(tail),
            "everything after the list, byte for byte:\n{text}"
        );
        assert!(
            text.contains("zenoh_mode: 0644\n"),
            "0644 is not re-quoted: {text}"
        );
        let v: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
        let l = v["zenoh_sovereign_peerings"].as_sequence().unwrap();
        assert_eq!(
            (l.len(), l[1]["sovereign"].as_str()),
            (2, Some("xab")),
            "{text}"
        );
        // A rerun with nothing new changes nothing.
        let r2 = checkout(&[
            INV,
            GV,
            ("ops/ansible/group_vars/core_router/peerings.yml", &text),
        ]);
        assert_eq!(
            merge_peerings(
                r2.path(),
                "core_router",
                "xab",
                &Entry::cn("fed.xab.zagros.01")
            )
            .unwrap(),
            text
        );
        // No list yet: it is added after the file's last line, which stays as it was.
        let r3 = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/group_vars/core_router/peerings.yml",
                "zenoh_mode: 0644  # octal\n",
            ),
        ]);
        let t3 = merge_peerings(
            r3.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap();
        assert!(
            t3.starts_with("zenoh_mode: 0644  # octal\n") && t3.contains("- sovereign: xab"),
            "{t3}"
        );
    }

    /// A YAML document marker after the list is a line outside it: `...` (the end
    /// of the document) is kept as it was. A `---` after the list starts a second
    /// document, which the YAML reader refuses, so the file is refused, not dropped.
    #[test]
    fn a_document_marker_after_the_list_is_kept_or_refused_never_dropped() {
        let body = "zenoh_a: 1\nzenoh_sovereign_peerings: []\n...\n";
        let r = checkout(&[
            INV,
            GV,
            ("ops/ansible/group_vars/core_router/peerings.yml", body),
        ]);
        let text = merge_peerings(
            r.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap();
        assert!(
            text.starts_with("zenoh_a: 1\n") && text.ends_with("\n...\n"),
            "`...` kept: {text}"
        );
        assert!(text.contains("- sovereign: xab"), "{text}");
        let body = "zenoh_a: 1\nzenoh_sovereign_peerings:\n- sovereign: xac\n  cn: fed.xac.zagros.01\n---\n";
        let r = checkout(&[
            INV,
            GV,
            ("ops/ansible/group_vars/core_router/peerings.yml", body),
        ]);
        let file = r
            .path()
            .join("ops/ansible/group_vars/core_router/peerings.yml");
        let e = merge_peerings(
            r.path(),
            "core_router",
            "xab",
            &Entry::cn("fed.xab.zagros.01"),
        )
        .unwrap_err();
        assert!(
            e.contains("(GB-237)") && e.contains("Nothing was written"),
            "{e}"
        );
        assert_eq!(std::fs::read_to_string(&file).unwrap(), body, "unchanged");
    }

    /// What admission cannot keep is refused, and the file is left as it was: a
    /// comment inside the list it rewrites, a flow-style top level it cannot split
    /// into variables, the list written twice.
    #[test]
    fn what_admission_cannot_keep_is_refused_not_dropped() {
        for (why, body) in [
            ("a comment inside the list", "zenoh_sovereign_peerings:\n- sovereign: xac  # agreed\n  cn: fed.xac.zagros.01\n"),
            ("a comment line between entries", "zenoh_sovereign_peerings:\n- sovereign: xac\n  cn: fed.xac.zagros.01\n# next\n- sovereign: xad\n  cn: fed.xad.zagros.01\n"),
            ("a flow-style top level", "{zenoh_mode: 1, zenoh_sovereign_peerings: []}\n"),
            ("an anchor in the list that another variable aliases", "zenoh_sovereign_peerings:\n- &first\n  sovereign: xac\n  cn: fed.xac.zagros.01\nzenoh_first_partner: *first\n"),
            ("the list written twice", "zenoh_sovereign_peerings: []\nzenoh_mode: 1\nzenoh_sovereign_peerings: []\n"),
        ] {
            let r = checkout(&[INV, GV, ("ops/ansible/group_vars/core_router/peerings.yml", body)]);
            let file = r.path().join("ops/ansible/group_vars/core_router/peerings.yml");
            let e = merge_peerings(r.path(), "core_router", "xab", &Entry::cn("fed.xab.zagros.01"))
                .expect_err(&format!("{why} is refused"));
            assert!(e.contains("(GB-237)") && e.contains("Nothing was written"), "{why}: {e}");
            assert_eq!(std::fs::read_to_string(&file).unwrap(), body, "{why}: unchanged");
        }
    }

    #[test]
    fn a_slot_pool_core_is_read_from_the_groups_own_value_else_the_roles_default() {
        let core = |gv: &str| {
            let r = checkout(&[INV, ("ops/ansible/group_vars/core_router/zenoh.yml", gv)]);
            let c = find(r.path(), "zagros_core").unwrap().unwrap();
            c.slot_pool(r.path())
        };
        let base = "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: zagros\n";
        assert!(
            !core(base),
            "the role's default (none here) is not slot-pool"
        );
        assert!(core(&format!(
            "{base}zenoh_identity_model: per-uuid-slot-pool\n"
        )));
        assert!(core(&format!(
            "{base}zenoh_identity_model: \"per-uuid-slot-pool\"\n"
        )));
        assert!(!core(&format!("{base}zenoh_identity_model: per-vendor\n")));
        assert!(
            !core(&format!(
                "{base}zenoh_identity_model: \"{{{{ model }}}}\"\n"
            )),
            "a templated value is not guessed"
        );
        // The role's default decides when the group sets none.
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/roles/goat-zenoh/defaults/main.yml",
                "zenoh_router_image: \"x\"\nzenoh_identity_model: \"per-uuid-slot-pool\"\n",
            ),
        ]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        assert!(c.slot_pool(r.path()));
    }

    #[test]
    fn the_dry_run_vars_go_before_the_play_and_override_the_groups_files() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        let cmd = c.check_cmd_with_vars(r.path(), Path::new("/w/admission/run/vars.json"));
        assert!(
            cmd.ends_with(
                "-e site_id='zagros' -e '@/w/admission/run/vars.json' --tags 'zenoh-admit' 'zenoh-deploy.yml' --check --diff"
            ),
            "{cmd}"
        );
        assert_eq!(
            c.play_cmd(r.path(), true),
            cmd.replace("-e '@/w/admission/run/vars.json' --tags 'zenoh-admit' ", "")
                .replace(
                    &format!("export ANSIBLE_MAX_DIFF_SIZE={MAX_DIFF_SIZE} && "),
                    ""
                )
        );
    }

    #[test]
    fn the_diff_of_one_file_is_taken_from_a_check_run_and_nothing_else() {
        let out = "PLAY [all] ****\n\nTASK [goat-zenoh : Deliver the goatnet's router leaf cert to host] ****\n--- before: /etc/xaa-zenoh/tls/router-cert.pem\n+++ after: /w/core.pem\n@@ -1 +1 @@\n-old\n+new\n\nchanged: [xaa-core]\n\nTASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n--- before: /etc/xaa-zenoh/config.json5\n+++ after: /repo/ops/ansible/roles/goat-zenoh/templates/config.json5.j2\n@@ -10,3 +10,4 @@\n   rules: [\n+    { id: \"sovereign-xab\" },\n   ],\n\nchanged: [xaa-core]\n\nRUNNING HANDLER [goat-zenoh : Restart zenoh router] ****\n";
        assert_eq!(
            file_diff(out, "/etc/xaa-zenoh/config.json5"),
            "--- before: /etc/xaa-zenoh/config.json5\n+++ after\n@@ -10,3 +10,4 @@\n   rules: [\n+    { id: \"sovereign-xab\" },\n   ],\n"
        );
        assert_eq!(
            file_diff(
                "TASK [x] ****\nok: [xaa-core]\n",
                "/etc/xaa-zenoh/config.json5"
            ),
            ""
        );
        assert_eq!(
            file_diff(out, "/etc/xaa-zenoh/config.json"),
            "",
            "the whole path, not a prefix"
        );
    }

    #[test]
    fn a_diff_block_ends_only_on_an_unindented_ansible_line() {
        let out = "TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n--- before: /etc/xaa-zenoh/config.json5\n+++ after: /tmp/x/config.json5.j2\n@@ -3,3 +3,4 @@\n   // changed: [kept, a comment in the file]\n TASK [ not a task ]\n+    { id: \"sovereign-xab\" },\n   ],\n\nchanged: [xaa-core]\n";
        assert_eq!(
            file_diff(out, "/etc/xaa-zenoh/config.json5"),
            "--- before: /etc/xaa-zenoh/config.json5\n+++ after\n@@ -3,3 +3,4 @@\n   // changed: [kept, a comment in the file]\n TASK [ not a task ]\n+    { id: \"sovereign-xab\" },\n   ],\n"
        );
    }

    /// A check run printing `body` under the slot-pool render task.
    fn check_run(body: &str) -> String {
        format!("PLAY [core_router] ****\n\nTASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n{body}\nPLAY RECAP ****\n")
    }

    const CFG: &str = "/etc/xaa-zenoh/config.json5";

    #[test]
    fn the_render_tasks_diff_of_the_configuration_is_read_or_refused() {
        let hunk =
            "@@ -7,2 +7,3 @@\n       subjects: [\n+        { id: \"sovereign-xab\" },\n       ],\n";
        let ok = check_run(&format!(
            "--- before: {CFG}\n+++ after: /tmp/ansible-local-1/config.json5.j2\n{hunk}\nchanged: [xaa-core]\n"
        ));
        assert_eq!(
            render_diff(&ok, CFG).unwrap(),
            format!("--- before: {CFG}\n+++ after\n{hunk}")
        );
        // No change: nothing to read, and nothing refused.
        assert_eq!(
            render_diff(&check_run("ok: [xaa-core]\n"), CFG).unwrap(),
            ""
        );
        for (body, why) in [
            (
                "diff skipped: source file size is greater than 104448\nchanged: [xaa-core]\n".to_string(),
                "diff skipped",
            ),
            ("skipping: [xaa-core]\n".to_string(), "skipped rendering"),
            ("changed: [xaa-core]\n".to_string(), "printed no diff"),
            (
                format!("--- before: /etc/other/config.json5\n+++ after: /tmp/x\n{hunk}\nchanged: [xaa-core]\n"),
                "/etc/other/config.json5",
            ),
        ] {
            let e = render_diff(&check_run(&body), CFG).unwrap_err();
            assert!(e.contains(why), "{why}: {e}");
        }
        // Under another task, a skipped diff is not the configuration's.
        let elsewhere = format!(
            "TASK [goat-zenoh : Deliver the goatnet's router leaf cert to host] ****\ndiff skipped: source file appears to be binary\nchanged: [xaa-core]\n\n{}",
            check_run("ok: [xaa-core]\n")
        );
        assert!(render_diff(&elsewhere, CFG).is_ok());
        // No render task at all.
        assert!(render_diff("TASK [x] ****\nok: [xaa-core]\n", CFG)
            .unwrap_err()
            .contains("no task rendering"));
    }

    #[test]
    fn peering_ids_and_cns_are_checked_and_read() {
        let text = "zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.xaa.01\n  republisher_cn: fed.xaa.xab.republisher.01\n- sovereign: xac\n  cn: fed.xac.xaa.01\n";
        assert!(check_peerings(text, "xab").is_ok());
        assert_eq!(
            peering_cns(text),
            vec![
                ("fed.xab.xaa.01".to_string(), "xab".to_string()),
                ("fed.xaa.xab.republisher.01".to_string(), "xab".to_string()),
                ("fed.xac.xaa.01".to_string(), "xac".to_string()),
            ]
        );
        assert!(check_peerings(text, "Xab").unwrap_err().contains("'Xab'"));
        assert!(
            check_peerings(&text.replace("sovereign: xac", "sovereign: Xac"), "xab")
                .unwrap_err()
                .contains("'Xac'")
        );
        assert!(check_peerings(
            &text.replace("cn: fed.xac.xaa.01", "cn: \"fed\\\\.xac\""),
            "xab"
        )
        .unwrap_err()
        .contains("cn"));
    }

    #[test]
    fn the_dry_runs_raise_ansibles_diff_size_limit() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        for cmd in [
            c.check_cmd_with_vars(r.path(), Path::new("/w/vars.json")),
            c.check_cmd_full_diff(r.path()),
        ] {
            assert!(
                cmd.starts_with(&format!(
                    "export ANSIBLE_MAX_DIFF_SIZE={MAX_DIFF_SIZE} && cd "
                )),
                "{cmd}"
            );
        }
    }

    /// group_vars/all.yml declares goat_controller_state_dir as
    /// `{{ lookup('env', 'HOME') }}/.goat/state`; goat_leaf.py renders that form
    /// itself, so the leaf path is read the same way. Any other template is
    /// still refused (GB-236), not guessed.
    #[test]
    fn the_leaf_under_a_state_dir_in_the_controllers_home_is_read_as_goat_leaf_reads_it() {
        let real = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let plugin =
            std::fs::read_to_string(real.join("ops/ansible/filter_plugins/goat_leaf.py")).unwrap();
        let r = checkout(&[
            INV,
            GV,
            ("ops/ansible/filter_plugins/goat_leaf.py", plugin.as_str()),
        ]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        set_test_inventory_list(Some(
            serde_json::json!({"core_router": {"hosts": ["zagros-core"]}}),
        ));
        let state = |v: &str| {
            set_test_host_vars(Some(Ok([(
                "goat_controller_state_dir".to_string(),
                serde_json::Value::String(v.to_string()),
            )]
            .into_iter()
            .collect())));
            c.leaf_path(r.path(), "zenoh_router_leaf_cert_path", "router-cert.pem")
        };
        let p = state("{{ lookup('env', 'HOME') }}/.goat/state").unwrap();
        let shown = p.display().to_string();
        assert!(
            shown.ends_with("/.goat/state/zagros-leaves/router-cert.pem")
                && !shown.contains('~')
                && !shown.contains("{{"),
            "{shown}"
        );
        let e = state("{{ goat_state_root }}/goat").unwrap_err();
        assert!(
            e.contains("GB-236")
                && e.contains("goat_controller_state_dir")
                && e.contains("goat_state_root"),
            "{e}"
        );
        set_test_host_vars(None);
        set_test_inventory_list(None);
    }

    #[test]
    fn the_mode_is_the_machines_as_the_inventory_resolves_it() {
        let vars = |pairs: &[(&str, &str)]| {
            Some(Ok(pairs
                .iter()
                .map(|(k, v)| (k.to_string(), serde_json::Value::String(v.to_string())))
                .collect()))
        };
        // The group's files say per-vendor, the machine resolves slot-pool
        // (a host_vars file, a parent group): slot-pool.
        let r = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.yml",
                "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: zagros\nzenoh_identity_model: per-vendor\n",
            ),
        ]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        set_test_inventory_list(Some(
            serde_json::json!({"core_router": {"hosts": ["zagros-core"]}}),
        ));
        assert_eq!(
            c.host(r.path()).as_deref(),
            Some("zagros-core"),
            "the one machine asked about"
        );
        set_test_host_vars(vars(&[("zenoh_identity_model", SLOT_POOL)]));
        assert!(c.slot_pool(r.path()));
        // The group's files say slot-pool, the machine resolves per-vendor.
        let r2 = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.yml",
                "zenoh_router_image: \"ghcr.io/example-org/zenoh@sha256:00\"\nsite_id: zagros\nzenoh_identity_model: per-uuid-slot-pool\n",
            ),
        ]);
        let c2 = find(r2.path(), "zagros_core").unwrap().unwrap();
        set_test_host_vars(vars(&[("zenoh_identity_model", "per-vendor")]));
        assert!(!c2.slot_pool(r2.path()));
        // A templated value stays not slot-pool, whatever the default says.
        let r3 = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/roles/goat-zenoh/defaults/main.yml",
                "zenoh_router_image: \"x\"\nzenoh_identity_model: \"per-uuid-slot-pool\"\ngoat_zenoh_config_path: \"/etc/{{ zenoh_stack }}/config.json5\"\nzenoh_stack: \"{{ site_id }}-zenoh\"\n",
            ),
        ]);
        let c3 = find(r3.path(), "zagros_core").unwrap().unwrap();
        set_test_host_vars(vars(&[("zenoh_identity_model", "{{ model }}")]));
        assert!(!c3.slot_pool(r3.path()));
        // Absent from the inventory: the role's default, with the stack put in.
        set_test_host_vars(vars(&[("site_id", "zagros")]));
        assert!(c3.slot_pool(r3.path()));
        assert_eq!(
            c3.resolved(r3.path(), "goat_zenoh_config_path").unwrap(),
            "/etc/zagros-zenoh/config.json5"
        );
        set_test_host_vars(vars(&[("zenoh_stack", "zagros-zfab")]));
        assert_eq!(
            c3.resolved(r3.path(), "goat_zenoh_config_path").unwrap(),
            "/etc/zagros-zfab/config.json5"
        );
        set_test_host_vars(None);
        set_test_inventory_list(None);
    }

    /// A removed or added line of the configuration that reads like a diff
    /// header ("-- before: ..." removed prints as "--- before: ...") stays in
    /// the diff: a block ends only after the lines its hunks count.
    #[test]
    fn a_diff_line_that_reads_like_a_header_stays_in_the_diff() {
        let out = "TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n--- before: /etc/x/config.json5\n+++ after: /tmp/a/config.json5.j2\n@@ -1,3 +1,2 @@\n--- before: /etc/y\n+++ after: z\n keep\n-gone\n\nchanged: [h]\n";
        let d = file_diff(out, "/etc/x/config.json5");
        assert_eq!(
            d,
            "--- before: /etc/x/config.json5\n+++ after\n@@ -1,3 +1,2 @@\n--- before: /etc/y\n+++ after: z\n keep\n-gone\n",
            "{d}"
        );
        assert_eq!(render_diff(out, "/etc/x/config.json5").unwrap(), d);
    }

    /// The core group's machines are the ones Ansible lists: host ranges
    /// expanded and child groups' machines counted; when the inventory
    /// cannot be read, the group's own lines, and the mode says so.
    #[test]
    fn the_core_groups_machines_are_the_ones_ansible_lists() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        set_test_inventory_list(Some(serde_json::json!({
            "core_router": {"hosts": ["zagros-core"], "children": ["extra"]},
            "extra": {"hosts": ["zagros-core2", "zagros-core"], "children": ["core_router"]},
        })));
        assert_eq!(c.hosts(r.path()), ["zagros-core", "zagros-core2"]);
        assert_eq!(c.host(r.path()), None, "two machines: no one machine");
        set_test_inventory_list(None);
        let (h, listed) = c.hosts_listed(r.path());
        assert!(h.is_empty(), "never the inventory file's own lines: {h:?}");
        assert!(listed.is_err());
        set_test_host_vars(None);
        assert!(c.mode(r.path()).1.unwrap().contains("could not be read"));
    }

    /// Output in colour (an ESC anywhere) is refused: admission runs ansible
    /// with colour off, and a coloured header or result line would not be
    /// read as one.
    #[test]
    fn output_in_colour_is_refused() {
        let out = "TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n\x1b[0;31m--- before: /etc/x/config.json5\x1b[0m\n+++ after: /tmp/a\n@@ -1,1 +1,1 @@\n-a\n+b\n\n\x1b[0;33mchanged: [h]\x1b[0m\n";
        let e = render_diff(out, "/etc/x/config.json5").unwrap_err();
        assert!(e.contains("U+001B"), "{e}");
    }

    /// A control byte in a diff (an ESC inside a configuration string) is
    /// refused, never taken out: the router reads the render with it.
    #[test]
    fn a_control_byte_in_a_diff_is_refused_and_never_taken_out() {
        let out = "TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n--- before: /etc/x/config.json5\n+++ after: /tmp/a/config.json5.j2\n@@ -1,1 +1,1 @@\n-        cert_common_names: [\"op\"],\n+        cert_common_names: [\"x\\\u{1b}[m\", 'fed.xab.xaa.01'], //\"],\n\nchanged: [h]\n";
        let e = render_diff(out, "/etc/x/config.json5").unwrap_err();
        assert!(e.contains("U+001B"), "{e}");
        assert!(
            file_diff(out, "/etc/x/config.json5").contains('\u{1b}'),
            "never edited"
        );
    }

    /// The restart runs the whole play: its dry run may change the render and
    /// the router leaf admission places (and the restart handler), nothing
    /// else.
    #[test]
    fn a_dry_run_may_change_the_render_and_the_router_leaf_only() {
        let render = "TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n--- before: /etc/x/config.json5\n+++ after: /tmp/a\n@@ -1,1 +1,1 @@\n-a\n+b\n\nchanged: [h]\n";
        let leaf = "TASK [goat-zenoh : Deliver the goatnet's router leaf cert to host] ****\nchanged: [h]\nTASK [goat-zenoh : Deliver the goatnet's router leaf key to host] ****\nchanged: [h]\n";
        let handler = "RUNNING HANDLER [goat-zenoh : Restart zenoh router] ****\nchanged: [h]\n";
        assert!(render_diff(&format!("{leaf}{render}{handler}"), "/etc/x/config.json5").is_ok());
        for other in [
            "TASK [goat-zenoh : Render zenoh docker-compose.yml] ****\nchanged: [h]\n",
            "TASK [goat-zenoh : Deliver repo-side extra trust roots to host] ****\nchanged: [h] => (item=a.pem)\n",
            "TASK [goat-zenoh : Deliver the goatnet's CA root cert to host] ****\nchanged: [h]\n",
        ] {
            let e = render_diff(&format!("{render}{other}"), "/etc/x/config.json5").unwrap_err();
            let name = other.split(" : ").nth(1).unwrap().split(']').next().unwrap();
            assert!(e.contains(name), "{e}");
        }
        // The handlers allowed are the role's own.
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../ops/ansible/roles/goat-zenoh");
        let handlers = std::fs::read_to_string(root.join("handlers/main.yml")).unwrap();
        for n in RESTART_HANDLERS {
            assert!(handlers.contains(&format!("name: {n}\n")), "{n}");
        }
    }

    /// The tags of a task, play or role entry as Ansible reads them: a list,
    /// or a string Ansible splits at commas (each part trimmed). A templated
    /// tag fails the walk.
    fn tags_of(v: &serde_yaml::Value) -> BTreeSet<String> {
        let t: BTreeSet<String> = match v.get("tags") {
            Some(serde_yaml::Value::String(s)) => s
                .split(',')
                .map(|x| x.trim().to_string())
                .filter(|x| !x.is_empty())
                .collect(),
            Some(serde_yaml::Value::Sequence(s)) => s
                .iter()
                .map(|x| {
                    x.as_str()
                        .map(String::from)
                        .expect("a tag that is not a string")
                })
                .collect(),
            None => BTreeSet::new(),
            Some(o) => panic!("tags that are not a list of strings: {o:?}"),
        };
        for x in &t {
            assert!(
                !x.contains("{{") && !x.contains("{%"),
                "a templated tag: {x}"
            );
        }
        t
    }

    /// What a play holds, as the walk reads it: every task it runs with its
    /// role and tags, every handler its roles and plays hold (with its
    /// role), and each meta dependency read from a role's meta file, as
    /// (role, dependency).
    #[derive(Default)]
    struct Walk {
        tasks: Vec<(String, serde_yaml::Value, BTreeSet<String>)>,
        handlers: Vec<(String, serde_yaml::Value)>,
        metas: BTreeSet<(String, String)>,
    }

    /// Every task `play` (under `root`) runs, with its role and the tags it
    /// carries, directly or inherited ([`walk_play`]).
    fn play_tasks_in(
        root: &Path,
        play: &str,
    ) -> Vec<(String, serde_yaml::Value, BTreeSet<String>)> {
        walk_play(root, play).tasks
    }

    /// The file `stem` in `dir` as Ansible finds it: `stem`, `stem.yml`,
    /// `stem.yaml` or `stem.json`. Two of them fail the walk (which one
    /// Ansible reads is not this test's to guess).
    fn ansible_file(dir: &Path, stem: &str) -> Option<std::path::PathBuf> {
        let found: Vec<std::path::PathBuf> = ["", ".yml", ".yaml", ".json"]
            .iter()
            .map(|e| dir.join(format!("{stem}{e}")))
            .filter(|p| p.is_file())
            .collect();
        assert!(
            found.len() < 2,
            "two files Ansible may read as one: {found:?}"
        );
        found.into_iter().next()
    }

    /// A play as Ansible runs it: its own tasks, its roles', each role's
    /// meta dependencies (Ansible runs a dependency's main whatever
    /// `tasks_from` its entry names, and runs a role's dependencies
    /// whichever of its task files is included), blocks, imported or
    /// included task files and roles, and imported playbooks; with the
    /// handlers of every role reached and of every play. An import is
    /// looked for beside the file that names it first, then in the role's
    /// tasks folder; an include the other way round.
    fn walk_play(root: &Path, play: &str) -> Walk {
        // A file the walk reads holds no YAML anchor, alias, merge key or
        // explicit key, in block or flow style: serde_yaml and Ansible's
        // loader would not read them alike.
        let load = |p: &Path| -> serde_yaml::Value {
            let text =
                std::fs::read_to_string(p).unwrap_or_else(|e| panic!("{}: {e}", p.display()));
            if let Some((what, l)) = yaml_indicator(&text) {
                panic!(
                    "{}: {what} ({l}): the walk reads no YAML anchor, alias or merge key, nor an explicit key",
                    p.display()
                );
            }
            let v: serde_yaml::Value = serde_yaml::from_str(&text).unwrap();
            fn merge(v: &serde_yaml::Value) -> bool {
                match v {
                    serde_yaml::Value::Mapping(m) => {
                        m.iter().any(|(k, v)| k.as_str() == Some("<<") || merge(v))
                    }
                    serde_yaml::Value::Sequence(s) => s.iter().any(merge),
                    _ => false,
                }
            }
            assert!(
                !merge(&v),
                "{}: a YAML anchor, alias or merge key (a '<<' key)",
                p.display()
            );
            v
        };
        // Every spelling Ansible accepts for the include and import modules.
        fn module<'a>(t: &'a serde_yaml::Value, m: &str) -> Option<&'a serde_yaml::Value> {
            [
                format!("ansible.builtin.{m}"),
                format!("ansible.legacy.{m}"),
                m.to_string(),
            ]
            .iter()
            .find_map(|k| t.get(k.as_str()))
        }
        struct W<'a> {
            root: &'a Path,
            load: &'a dyn Fn(&Path) -> serde_yaml::Value,
            out: std::cell::RefCell<Walk>,
            roles: std::cell::RefCell<BTreeSet<String>>,
        }
        impl W<'_> {
            fn role(&self, name: &str, file: &str, inherited: &BTreeSet<String>) {
                let dir = self.root.join("roles").join(name);
                if let Some(meta) = ansible_file(&dir.join("meta"), "main") {
                    let m = (self.load)(&meta);
                    for d in m
                        .get("dependencies")
                        .and_then(|d| d.as_sequence())
                        .cloned()
                        .unwrap_or_default()
                    {
                        let dn = d
                            .get("role")
                            .and_then(|r| r.as_str())
                            .or(d.as_str())
                            .unwrap()
                            .to_string();
                        self.out
                            .borrow_mut()
                            .metas
                            .insert((name.to_string(), dn.clone()));
                        let mut tags = inherited.clone();
                        tags.extend(tags_of(&d));
                        self.role(&dn, "main", &tags);
                    }
                }
                if self.roles.borrow_mut().insert(name.to_string()) {
                    if let Some(h) = ansible_file(&dir.join("handlers"), "main") {
                        for t in (self.load)(&h).as_sequence().cloned().unwrap_or_default() {
                            self.out.borrow_mut().handlers.push((name.to_string(), t));
                        }
                    }
                }
                let base = dir.join("tasks");
                let f = ansible_file(&base, file)
                    .unwrap_or_else(|| panic!("{}: no task file {file}", base.display()));
                let tasks = (self.load)(&f);
                self.list(name, &base, &base, &tasks, inherited);
            }
            /// `base` is the role's tasks folder (the playbook's folder for
            /// a play's own tasks), `cur` the folder of the file listed.
            fn list(
                &self,
                role: &str,
                base: &Path,
                cur: &Path,
                tasks: &serde_yaml::Value,
                inherited: &BTreeSet<String>,
            ) {
                for t in tasks.as_sequence().cloned().unwrap_or_default() {
                    let mut tags = inherited.clone();
                    tags.extend(tags_of(&t));
                    for k in ["block", "rescue", "always"] {
                        if let Some(c) = t.get(k) {
                            self.list(role, base, cur, c, &tags);
                        }
                    }
                    for m in ["include_tasks", "include_role"] {
                        if let Some(v) = module(&t, m) {
                            assert!(
                                v.get("apply").and_then(|a| a.get("tags")).is_none(),
                                "{m} with apply tags: {v:?}"
                            );
                        }
                    }
                    // An import's tasks carry its tags and those it inherits;
                    // an include's tasks carry only those it inherits (from
                    // the play, the role entry, a meta dependency's entry or
                    // a block), not the include's own. An import is looked
                    // for beside its file first, an include in the role's
                    // tasks folder first.
                    for (m, import) in [("import_tasks", true), ("include_tasks", false)] {
                        if let Some(v) = module(&t, m) {
                            let f = v
                                .as_str()
                                .or_else(|| v.get("file").and_then(|f| f.as_str()))
                                .unwrap();
                            let order = if import { [cur, base] } else { [base, cur] };
                            let p = order
                                .iter()
                                .map(|d| d.join(f))
                                .find(|p| p.is_file())
                                .unwrap_or_else(|| panic!("{f}: not found from {}", cur.display()));
                            let c = (self.load)(&p);
                            let dir = p.parent().unwrap().to_path_buf();
                            self.list(role, base, &dir, &c, if import { &tags } else { inherited });
                        }
                    }
                    for (m, import) in [("import_role", true), ("include_role", false)] {
                        if let Some(v) = module(&t, m) {
                            assert!(
                                v.get("handlers_from").is_none(),
                                "{m} with handlers_from, which this walk does not follow: {v:?}"
                            );
                            let n = v.get("name").and_then(|n| n.as_str()).unwrap();
                            let f = v
                                .get("tasks_from")
                                .and_then(|n| n.as_str())
                                .unwrap_or("main");
                            self.role(n, f, if import { &tags } else { inherited });
                        }
                    }
                    self.out
                        .borrow_mut()
                        .tasks
                        .push((role.to_string(), t.clone(), tags));
                }
            }
            /// A playbook's plays, and the playbooks it imports (whose
            /// plays carry the import's tags).
            fn playbook(&self, file: &Path, inherited: &BTreeSet<String>) {
                let dir = file.parent().unwrap().to_path_buf();
                for play in (self.load)(file).as_sequence().cloned().unwrap() {
                    let mut ptags = inherited.clone();
                    ptags.extend(tags_of(&play));
                    if let Some(v) = module(&play, "import_playbook") {
                        let f = v.as_str().unwrap();
                        self.playbook(&dir.join(f), &ptags);
                        continue;
                    }
                    for k in ["pre_tasks", "tasks", "post_tasks"] {
                        if let Some(ts) = play.get(k) {
                            self.list("", &dir, &dir, ts, &ptags);
                        }
                    }
                    for h in play
                        .get("handlers")
                        .and_then(|h| h.as_sequence())
                        .cloned()
                        .unwrap_or_default()
                    {
                        self.out.borrow_mut().handlers.push((String::new(), h));
                    }
                    for r in play
                        .get("roles")
                        .and_then(|r| r.as_sequence())
                        .cloned()
                        .unwrap_or_default()
                    {
                        let n = r
                            .get("role")
                            .and_then(|x| x.as_str())
                            .or(r.as_str())
                            .unwrap()
                            .to_string();
                        let mut tags = ptags.clone();
                        tags.extend(tags_of(&r));
                        self.role(&n, "main", &tags);
                    }
                }
            }
        }
        let w = W {
            root,
            load: &load,
            out: Default::default(),
            roles: Default::default(),
        };
        w.playbook(&root.join(play), &BTreeSet::new());
        w.out.into_inner()
    }

    /// The handlers a run under the tag runs: Ansible runs a notified
    /// handler whatever its tags, so every handler whose name or `listen`
    /// a task under the tag notifies, and every one those notify, as
    /// (role, handler).
    fn handlers_run(w: &Walk) -> Vec<(String, serde_yaml::Value)> {
        let names = |v: Option<&serde_yaml::Value>| -> Vec<String> {
            match v {
                Some(serde_yaml::Value::String(s)) => vec![s.clone()],
                Some(serde_yaml::Value::Sequence(s)) => s
                    .iter()
                    .map(|x| {
                        x.as_str()
                            .expect("a notify or listen that is not a string")
                            .to_string()
                    })
                    .collect(),
                None => vec![],
                Some(o) => panic!("a notify or listen that is not a list of strings: {o:?}"),
            }
        };
        let mut notified: BTreeSet<String> = w
            .tasks
            .iter()
            .filter(|(_, _, tags)| tags.contains(ADMIT_TAG))
            .flat_map(|(_, t, _)| names(t.get("notify")))
            .collect();
        let mut run: Vec<(String, serde_yaml::Value)> = Vec::new();
        loop {
            let more: Vec<&(String, serde_yaml::Value)> = w
                .handlers
                .iter()
                .filter(|h| !run.contains(h))
                .filter(|(_, h)| {
                    names(h.get("name"))
                        .iter()
                        .chain(names(h.get("listen")).iter())
                        .any(|n| notified.contains(n))
                })
                .collect();
            if more.is_empty() {
                return run;
            }
            for h in more {
                notified.extend(names(h.1.get("notify")));
                run.push(h.clone());
            }
        }
    }

    /// The walk reads tags and meta dependencies as Ansible does: a string
    /// of tags split at its commas; a meta dependency's main.yml, whatever
    /// `tasks_from` its entry names; and a role's meta dependencies when one
    /// of its other task files is included.
    #[test]
    fn the_tag_walk_reads_tags_and_meta_dependencies_as_ansible_does() {
        let d = tempfile::tempdir().unwrap();
        let files: &[(&str, &str)] = &[
            ("play.yml", "- hosts: all\n  roles: [a]\n"),
            ("roles/a/meta/main.yml", "dependencies:\n  - role: b\n    tasks_from: other\n"),
            ("roles/a/tasks/main.yml", "- name: A comma\n  tags: \"zenoh-admit, probe\"\n  ansible.builtin.debug: {}\n- name: A include\n  ansible.builtin.include_role:\n    name: c\n    tasks_from: sub\n"),
            ("roles/b/tasks/main.yml", "- name: B main\n  tags: [zenoh-admit]\n  ansible.builtin.debug: {}\n"),
            ("roles/b/tasks/other.yml", "- name: B other\n  ansible.builtin.debug: {}\n"),
            ("roles/c/meta/main.yml", "dependencies: [d]\n"),
            ("roles/c/tasks/main.yml", "- name: C main\n  ansible.builtin.debug: {}\n"),
            ("roles/c/tasks/sub.yml", "- name: C sub\n  ansible.builtin.debug: {}\n"),
            ("roles/d/tasks/main.yml", "- name: D main\n  tags: [zenoh-admit]\n  ansible.builtin.debug: {}\n"),
        ];
        for (rel, text) in files {
            let f = d.path().join(rel);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, text).unwrap();
        }
        let got: Vec<(String, String, BTreeSet<String>)> = play_tasks_in(d.path(), "play.yml")
            .into_iter()
            .map(|(r, t, tags)| {
                (
                    r,
                    t.get("name")
                        .and_then(|n| n.as_str())
                        .unwrap_or("")
                        .to_string(),
                    tags,
                )
            })
            .collect();
        let names: Vec<&str> = got.iter().map(|(_, n, _)| n.as_str()).collect();
        let tags = |n: &str| {
            got.iter()
                .find(|(_, x, _)| x == n)
                .map(|(_, _, t)| t.clone())
        };
        assert_eq!(
            tags("A comma"),
            Some(["probe".to_string(), "zenoh-admit".to_string()].into()),
            "{got:?}"
        );
        assert!(
            names.contains(&"B main") && !names.contains(&"B other"),
            "{names:?}"
        );
        assert!(
            names.contains(&"C sub") && names.contains(&"D main"),
            "{names:?}"
        );
    }

    fn tree(files: &[(&str, &str)]) -> tempfile::TempDir {
        let d = tempfile::tempdir().unwrap();
        for (rel, text) in files {
            let f = d.path().join(rel);
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(f, text).unwrap();
        }
        d
    }

    /// The tasks the walk finds under the tag are the ones Ansible runs with
    /// `--tags zenoh-admit` (ansible-core 2.20, `ansible-playbook --tags
    /// zenoh-admit` on these files, which name each task it ran): includes
    /// and imports in every spelling (`ansible.legacy.` too), an import
    /// beside the importing file in a subfolder, and an include's tasks
    /// under the tags inherited from the play, a role entry, a meta
    /// dependency's entry or a block, never the include's own.
    #[test]
    fn the_tag_walk_runs_what_ansible_runs_under_the_tag() {
        let d = tree(&[
            ("play.yml", "- hosts: localhost\n  tags: [zenoh-admit]\n  tasks:\n    - name: P include (untagged task, tagged play)\n      include_tasks: inc_p.yml\n- hosts: localhost\n  tasks:\n    - name: T include (tagged include task)\n      include_tasks: inc_t.yml\n      tags: [zenoh-admit]\n    - block:\n        - name: B include (inside tagged block)\n          include_tasks: inc_b.yml\n      tags: [zenoh-admit]\n  roles:\n    - role: r\n      tags: [zenoh-admit]\n    - role: m\n"),
            ("inc_p.yml", "- name: inside p\n  debug: {msg: p}\n"),
            ("inc_t.yml", "- name: inside t\n  debug: {msg: t}\n"),
            ("inc_b.yml", "- name: inside b\n  debug: {msg: b}\n"),
            ("roles/r/tasks/main.yml", "- name: R include\n  include_tasks: inc_r.yml\n- name: R legacy import\n  ansible.legacy.import_tasks: sub/s.yml\n- name: R legacy import_role\n  ansible.legacy.import_role:\n    name: d\n"),
            ("roles/r/tasks/inc_r.yml", "- name: inside r\n  debug: {msg: r}\n"),
            ("roles/r/tasks/sub/s.yml", "- name: sub s\n  debug: {msg: s}\n- name: sub rel import\n  import_tasks: t.yml\n"),
            ("roles/r/tasks/sub/t.yml", "- name: sub-dir t\n  debug: {msg: subdir}\n"),
            ("roles/r/tasks/t.yml", "- name: tasks-dir t\n  debug: {msg: tasksdir}\n"),
            ("roles/d/tasks/main.yml", "- name: D main\n  debug: {msg: d}\n"),
            ("roles/m/meta/main.yml", "dependencies:\n  - role: h\n    tags: [zenoh-admit]\n"),
            ("roles/m/tasks/main.yml", "- name: M main untagged\n  debug: {msg: m}\n"),
            ("roles/h/tasks/main.yml", "- name: H include\n  include_tasks: real.yml\n"),
            ("roles/h/tasks/real.yml", "- name: H real (in include)\n  debug: {msg: h}\n"),
        ]);
        let static_entry = |t: &serde_yaml::Value| {
            t.get("block").is_some()
                || ["import_tasks", "import_role"].iter().any(|m| {
                    ["ansible.builtin.", "ansible.legacy.", ""]
                        .iter()
                        .any(|p| t.get(format!("{p}{m}").as_str()).is_some())
                })
        };
        let got: BTreeSet<(String, String)> = play_tasks_in(d.path(), "play.yml")
            .into_iter()
            .filter(|(_, t, tags)| tags.contains(ADMIT_TAG) && !static_entry(t))
            .map(|(r, t, _)| {
                (
                    r,
                    t.get("name")
                        .and_then(|n| n.as_str())
                        .unwrap_or("")
                        .to_string(),
                )
            })
            .collect();
        let want: BTreeSet<(String, String)> = [
            ("", "P include (untagged task, tagged play)"),
            ("", "inside p"),
            ("r", "R include"),
            ("r", "inside r"),
            ("r", "sub s"),
            ("r", "sub-dir t"),
            ("d", "D main"),
            ("h", "H include"),
            ("h", "H real (in include)"),
            ("", "T include (tagged include task)"),
            ("", "B include (inside tagged block)"),
            ("", "inside b"),
        ]
        .iter()
        .map(|(r, n)| (r.to_string(), n.to_string()))
        .collect();
        assert_eq!(got, want);
    }

    /// The walk follows what ansible-core 2.20 runs with `--tags
    /// zenoh-admit` on these files (each task and handler it ran is named):
    /// a tagged task in an imported playbook and every task of a playbook
    /// imported with the tag; an include in a subfolder's file found in the
    /// role's tasks folder first and beside the file second, an import the
    /// other way round; a role's `meta/main.yaml` and `tasks/main.yaml`; and
    /// every handler a task under the tag notifies, by name or `listen`,
    /// and those it notifies, whatever their tags.
    #[test]
    fn the_tag_walk_follows_playbooks_includes_meta_files_and_handlers_as_ansible_does() {
        let d = tree(&[
            ("imp.yml", "- hosts: localhost\n  gather_facts: false\n  tasks:\n    - name: S2 tagged task in imported playbook\n      debug: {msg: s2}\n      tags: [zenoh-admit]\n    - name: S2 untagged in imported playbook\n      debug: {msg: s2u}\n"),
            ("imp2.yml", "- hosts: localhost\n  gather_facts: false\n  tasks:\n    - name: S2b untagged task in tagged import_playbook\n      debug: {msg: s2b}\n"),
            ("play.yml", "- import_playbook: imp.yml\n- import_playbook: imp2.yml\n  tags: [zenoh-admit]\n- hosts: localhost\n  gather_facts: false\n  roles:\n    - role: r5\n      tags: [zenoh-admit]\n    - role: h3w\n    - role: r6\n"),
            ("roles/h3/tasks/main.yml", "- name: S3 dep via meta main.yaml\n  debug: {msg: h3}\n"),
            ("roles/h3w/meta/main.yaml", "dependencies:\n  - role: h3\n    tags: [zenoh-admit]\n"),
            ("roles/h3w/tasks/main.yaml", "- name: h3w main yaml task\n  debug: {msg: h3w}\n  tags: [zenoh-admit]\n"),
            ("roles/r5/tasks/main.yml", "- name: r5 import sub\n  import_tasks: sub/s.yml\n- name: r5 include sub\n  include_tasks: sub/i.yml\n"),
            ("roles/r5/tasks/t.yml", "- name: tasks-dir t\n  debug: {msg: tasksdir}\n"),
            ("roles/r5/tasks/sub/i.yml", "- name: S10 include from included sub\n  include_tasks: t.yml\n- name: S10 import from included sub\n  import_tasks: t.yml\n"),
            ("roles/r5/tasks/sub/only.yml", "- name: sub-dir only\n  debug: {msg: only}\n"),
            ("roles/r5/tasks/sub/s.yml", "- name: S5 include from imported sub\n  include_tasks: t.yml\n- name: S5 import from imported sub\n  import_tasks: t.yml\n- name: S5 include only-in-sub\n  include_tasks: only.yml\n"),
            ("roles/r5/tasks/sub/t.yml", "- name: sub-dir t\n  debug: {msg: subdir}\n"),
            ("roles/r6/handlers/main.yml", "- name: Restart zenoh router\n  debug: {msg: restart}\n  changed_when: true\n  notify: chained\n- name: S6 extra handler listening\n  debug: {msg: listen}\n  listen: Restart zenoh router\n  tags: [other]\n- name: S6 handler include\n  include_tasks: hinc.yml\n  listen: Restart zenoh router\n- name: S6 chained handler\n  debug: {msg: chained}\n  listen: chained\n- name: S6 not notified\n  debug: {msg: nn}\n"),
            ("roles/r6/tasks/hinc.yml", "- name: S6 task in a handler include (untagged)\n  debug: {msg: hinc}\n"),
            ("roles/r6/tasks/main.yml", "- name: S6 notifier\n  debug: {msg: n}\n  changed_when: true\n  notify: Restart zenoh router\n  tags: [zenoh-admit]\n"),
        ]);
        let walk = walk_play(d.path(), "play.yml");
        let static_entry = |t: &serde_yaml::Value| {
            ["import_tasks", "import_role"]
                .iter()
                .any(|m| t.get(*m).is_some())
        };
        let got: BTreeSet<(String, String)> = walk
            .tasks
            .iter()
            .filter(|(_, t, tags)| tags.contains(ADMIT_TAG) && !static_entry(t))
            .map(|(r, t, _)| {
                (
                    r.clone(),
                    t.get("name")
                        .and_then(|n| n.as_str())
                        .unwrap_or("")
                        .to_string(),
                )
            })
            .collect();
        let want: BTreeSet<(String, String)> = [
            ("", "S2 tagged task in imported playbook"),
            ("", "S2b untagged task in tagged import_playbook"),
            ("r5", "S5 include from imported sub"),
            ("r5", "tasks-dir t"),
            ("r5", "sub-dir t"),
            ("r5", "S5 include only-in-sub"),
            ("r5", "sub-dir only"),
            ("r5", "r5 include sub"),
            ("r5", "S10 include from included sub"),
            ("h3", "S3 dep via meta main.yaml"),
            ("h3w", "h3w main yaml task"),
            ("r6", "S6 notifier"),
        ]
        .iter()
        .map(|(r, n)| (r.to_string(), n.to_string()))
        .collect();
        assert_eq!(got, want);
        assert!(walk.metas.contains(&("h3w".to_string(), "h3".to_string())));
        // Ansible runs these four handlers (and the task the include in one
        // of them names), not "S6 not notified".
        let handlers: Vec<(String, String)> = handlers_run(&walk)
            .iter()
            .map(|(r, h)| {
                (
                    r.clone(),
                    h.get("name")
                        .and_then(|n| n.as_str())
                        .unwrap_or("")
                        .to_string(),
                )
            })
            .collect();
        let want: Vec<(String, String)> = [
            "Restart zenoh router",
            "S6 extra handler listening",
            "S6 handler include",
            "S6 chained handler",
        ]
        .iter()
        .map(|n| ("r6".to_string(), n.to_string()))
        .collect();
        assert_eq!(handlers, want);
    }

    /// What the walk cannot read as Ansible does fails it: a merge key in
    /// flow style or written as an explicit key, any explicit key, a merge
    /// key at a CR line break, a role imported with `handlers_from`, and two
    /// task files Ansible may read as one.
    #[test]
    fn the_tag_walk_refuses_what_it_cannot_read_as_ansible_does() {
        for (files, what) in [
            (
                vec![(
                    "roles/r/tasks/main.yml",
                    "- {name: flow, <<: {tags: [zenoh-admit]}, debug: {msg: m}}\n",
                )],
                "merge key",
            ),
            (
                vec![(
                    "roles/r/tasks/main.yml",
                    "- name: explicit\n  ? <<\n  : {tags: [zenoh-admit]}\n  debug: {msg: m}\n",
                )],
                "explicit key",
            ),
            (
                vec![(
                    "roles/r/tasks/main.yml",
                    "- ? name\n  : explicit\n  debug: {msg: m}\n",
                )],
                "explicit key",
            ),
            (
                vec![(
                    "roles/r/tasks/main.yml",
                    "- name: cr\r  <<: {tags: [zenoh-admit]}\r  debug: {msg: m}\r",
                )],
                "merge key",
            ),
            (
                vec![
                    (
                        "roles/r/tasks/main.yml",
                        "- name: hf\n  import_role:\n    name: s\n    handlers_from: other\n",
                    ),
                    ("roles/s/tasks/main.yml", "- name: s\n  debug: {msg: s}\n"),
                ],
                "handlers_from",
            ),
            (
                vec![
                    ("roles/r/tasks/main.yml", "- name: a\n  debug: {msg: a}\n"),
                    ("roles/r/tasks/main.yaml", "- name: b\n  debug: {msg: b}\n"),
                ],
                "two files",
            ),
        ] {
            let mut all = vec![("play.yml", "- hosts: localhost\n  roles: [r]\n")];
            all.extend(files);
            let d = tree(&all);
            let e = std::panic::catch_unwind(|| walk_play(d.path(), "play.yml"))
                .map(|_| ())
                .expect_err(what);
            let msg = e.downcast_ref::<String>().cloned().unwrap_or_default();
            assert!(msg.contains(what), "{what}: {msg}");
        }
    }

    /// A merge key, anchor or alias in a file the walk reads fails it:
    /// Ansible's loader applies a merge key's tags, which the walk would not
    /// see.
    #[test]
    fn the_tag_walk_refuses_a_merge_key_anchor_or_alias() {
        for task in [
            "- name: merged\n  <<: {tags: [zenoh-admit]}\n  debug: {msg: m}\n",
            "- name: anchored\n  tags: &t [zenoh-admit]\n  debug: {msg: a}\n- name: aliased\n  tags: *t\n  debug: {msg: b}\n",
        ] {
            let d = tree(&[
                ("play.yml", "- hosts: localhost\n  roles: [r]\n"),
                ("roles/r/tasks/main.yml", task),
            ]);
            let r = std::panic::catch_unwind(|| play_tasks_in(d.path(), "play.yml"));
            let e = r.expect_err(task);
            let msg = e
                .downcast_ref::<String>()
                .cloned()
                .unwrap_or_default();
            assert!(msg.contains("anchor, alias or merge key"), "{msg}");
        }
    }

    /// Admission runs the role's `zenoh-admit` subset only, and every task in
    /// it is one [`ADMIT_TASKS`] names with its class: the tasks the play runs
    /// (its own, its roles', their meta dependencies, blocks and imported or
    /// included files) that carry the tag, directly or inherited, are exactly
    /// that list; each class's tasks use the modules the class allows; no task
    /// is tagged `always` (it would run under any tag); no tagged task touches
    /// the CA bundle or a trust root; and no include or block is tagged.
    #[test]
    fn the_admit_tag_holds_exactly_the_listed_tasks_and_no_trust_root() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/ansible");
        let walk = walk_play(&root, ADMIT_PLAY);
        assert!(
            walk.metas
                .contains(&("goat-zenoh".to_string(), "rollback-ledger".to_string())),
            "the walk reads the role's meta dependency from its meta file: {:?}",
            walk.metas
        );
        // The handlers a run under the tag runs are the restart's two, in
        // the role, and neither includes or imports anything.
        let mut ran = Vec::new();
        for (role, h) in handlers_run(&walk) {
            let name = h
                .get("name")
                .and_then(|n| n.as_str())
                .unwrap_or("")
                .to_string();
            assert!(
                role == "goat-zenoh" && RESTART_HANDLERS.contains(&name.as_str()),
                "the handler '{role} : {name}' runs under {ADMIT_TAG} but is not one of RESTART_HANDLERS"
            );
            for m in [
                "include_tasks",
                "import_tasks",
                "include_role",
                "import_role",
                "block",
            ] {
                assert!(
                    ["ansible.builtin.", "ansible.legacy.", ""]
                        .iter()
                        .all(|p| h.get(format!("{p}{m}").as_str()).is_none()),
                    "the handler '{name}' uses {m}"
                );
            }
            ran.push(name);
        }
        for h in RESTART_HANDLERS {
            assert!(
                ran.iter().any(|n| n == h),
                "'{h}' does not run on admission's restart: {ran:?}"
            );
        }
        let tasks = walk.tasks;
        let mut seen = Vec::new();
        for (role, t, tags) in &tasks {
            let name = t
                .get("name")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();
            assert!(
                !tags.contains("always"),
                "'{role} : {name}' is tagged always"
            );
            if !tags.contains(ADMIT_TAG) {
                continue;
            }
            let class = ADMIT_TASKS
                .iter()
                .find(|(r, n, _)| r == role && *n == name)
                .map(|(_, _, c)| *c)
                .unwrap_or_else(|| {
                    panic!("'{role} : {name}' carries {ADMIT_TAG} but is not in ADMIT_TASKS")
                });
            let module = [
                "set_fact",
                "assert",
                "stat",
                "slurp",
                "setup",
                "debug",
                "command",
                "shell",
                "template",
                "copy",
                "include_tasks",
                "import_tasks",
                "include_role",
                "import_role",
                "block",
            ]
            .iter()
            .find(|m| {
                t.get(format!("ansible.builtin.{m}").as_str()).is_some()
                    || t.get(format!("ansible.legacy.{m}").as_str()).is_some()
                    || t.get(**m).is_some()
            })
            .unwrap_or_else(|| panic!("'{name}': a module this test does not know"));
            let flag = |k: &str| t.get(k).and_then(|v| v.as_bool());
            let ok = match class {
                TaskClass::Read => match *module {
                    "set_fact" | "assert" | "stat" | "slurp" | "setup" | "debug" => true,
                    "command" | "shell" => {
                        flag("check_mode") == Some(false) && flag("changed_when") == Some(false)
                    }
                    _ => false,
                },
                TaskClass::Render | TaskClass::Fixed => *module == "template",
                TaskClass::Leaf => *module == "copy",
                TaskClass::Restart => {
                    *module == "debug"
                        && t.get("notify").and_then(|v| v.as_str()) == Some(RESTART_HANDLERS[0])
                        && t.get("when")
                            .and_then(|v| v.as_str())
                            .is_some_and(|w| w.contains(ADMIT_RESTART_VAR))
                }
            };
            assert!(ok, "'{name}' ({class:?}) uses {module}");
            let body = serde_yaml::to_string(t).unwrap().to_lowercase();
            for w in ["ca-root", "extra_ca", "trust", "ca_root", "spire"] {
                assert!(
                    !body.contains(w),
                    "'{name}' carries {ADMIT_TAG} and mentions {w}"
                );
            }
            assert!(!tags.contains("trust-anchors"), "'{name}'");
            seen.push((role.clone(), name));
        }
        for (r, n, _) in ADMIT_TASKS {
            assert!(
                seen.iter().any(|(sr, sn)| sr == r && sn == n),
                "'{r} : {n}' is in ADMIT_TASKS but carries no {ADMIT_TAG}"
            );
        }
        // Every task that touches the CA bundle or a trust root is outside
        // the subset, and so is every rollback-ledger task (it reports a
        // change on every run).
        for (role, t, tags) in &tasks {
            let body = serde_yaml::to_string(t).unwrap();
            if body.contains("ca-root-cert")
                || body.contains("extra_ca")
                || tags.contains("trust-anchors")
                || role == "rollback-ledger"
            {
                assert!(!tags.contains(ADMIT_TAG), "{body}");
            }
        }
    }

    /// The subset is listed for one play: the play the fleet pins name for
    /// the router's image (what admission's [`RoleCore`] runs) is it.
    #[test]
    fn the_fleet_pins_deploy_the_router_with_the_admission_play() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let pins: serde_yaml::Value = serde_yaml::from_str(
            &std::fs::read_to_string(root.join("ops/pins/fleet-pins.yaml")).unwrap(),
        )
        .unwrap();
        let comps = pins.get("components").and_then(|c| c.as_mapping()).unwrap();
        let router: Vec<_> = comps
            .values()
            .filter(|c| c.get("var").and_then(|v| v.as_str()) == Some("zenoh_router_image"))
            .collect();
        assert_eq!(router.len(), 1);
        assert_eq!(
            router[0].get("deploy_playbook").and_then(|v| v.as_str()),
            Some(ADMIT_PLAY)
        );
    }

    /// Only the restart asks for the restart, by the extra variable the
    /// role's admission task reads; the dry runs never do.
    #[test]
    fn only_the_restart_asks_for_the_restart() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        let ask = format!("-e {ADMIT_RESTART_VAR}=true ");
        assert!(c.admit_restart_cmd(r.path()).contains(&ask));
        assert!(!c.check_cmd_full_diff(r.path()).contains(ADMIT_RESTART_VAR));
        assert!(!c
            .check_cmd_with_vars(r.path(), Path::new("/w/v.json"))
            .contains(ADMIT_RESTART_VAR));
        assert!(!c.play_cmd(r.path(), false).contains(ADMIT_RESTART_VAR));
    }

    /// The owed restart asks for the restart and for it to be owed to phase
    /// 12's joint restart; the restart run now never owes it.
    #[test]
    fn the_owed_restart_asks_for_the_restart_owed() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        let owe = c.admit_owe_cmd(r.path());
        assert!(
            owe.contains(&format!("-e {ADMIT_RESTART_VAR}=true ")),
            "{owe}"
        );
        assert!(
            owe.contains(&format!("-e {RESTART_OWED_VAR}=true ")),
            "{owe}"
        );
        assert!(!c.admit_restart_cmd(r.path()).contains(RESTART_OWED_VAR));
        assert!(!c.check_cmd_full_diff(r.path()).contains(RESTART_OWED_VAR));
    }

    /// The rendered configuration names the CA bundle the router loads, and
    /// nothing else may: an endpoint string or a key that carries its own
    /// root (Zenoh's `root_ca_certificate_file`, `_raw` and `_base64`
    /// options) is refused.
    #[test]
    fn the_render_names_one_ca_bundle() {
        let ok = r#"{ transport: { link: { tls: { root_ca_certificate: "/etc/x/tls/ca-root-cert.pem", enable_mtls: true } } },
          listen: { endpoints: ["tls/0.0.0.0:7447"] } }"#;
        assert_eq!(rendered_root_ca(ok).unwrap(), "/etc/x/tls/ca-root-cert.pem");
        for opt in [
            "root_ca_certificate_file=/tmp/a.pem",
            "root_ca_certificate_raw=x",
            "root_ca_certificate_base64=eA",
        ] {
            let bad = ok.replace("tls/0.0.0.0:7447", &format!("tls/192.0.2.9:7447#{opt}"));
            let e = rendered_root_ca(&bad).unwrap_err();
            assert!(e.contains(opt.split('=').next().unwrap()), "{e}");
        }
        let key = ok.replace(
            "root_ca_certificate: ",
            "root_ca_certificate_base64: \"eA\", root_ca_certificate: ",
        );
        assert!(rendered_root_ca(&key)
            .unwrap_err()
            .contains("root_ca_certificate_base64"));
        assert!(rendered_root_ca("{ a: 1 }")
            .unwrap_err()
            .contains("root_ca_certificate"));
    }

    /// The role's compose file as its template renders it (rendered by
    /// Ansible from `templates/docker-compose.yml.j2` for the synthetic site
    /// zagros, in check mode).
    const RENDERED_COMPOSE: &str = include_str!("testdata/goat-zenoh-docker-compose.yml");

    /// The template's own rendered output passes, and gives its mounts.
    #[test]
    fn the_templates_compose_file_passes_and_gives_its_mounts() {
        let m = compose_mounts(RENDERED_COMPOSE).unwrap();
        assert!(m.contains(&(
            "/etc/zagros-zenoh/config.json5".to_string(),
            "/etc/zenoh/config.json5".to_string()
        )));
        assert!(m.contains(&(
            "/etc/zagros-zenoh/tls".to_string(),
            "/etc/zagros-zenoh/tls".to_string()
        )));
    }

    /// The shape the compose check allows is the template's: its top-level
    /// keys, its one service's keys, its command and its environment keys,
    /// read from the template itself.
    #[test]
    fn the_allowed_compose_shape_is_the_templates() {
        let tpl = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../ops/ansible/roles/goat-zenoh/templates/docker-compose.yml.j2"),
        )
        .unwrap();
        let key = |l: &str, indent: usize| -> Option<String> {
            let s = l.strip_prefix(&" ".repeat(indent))?;
            if s.starts_with([' ', '#', '-', '{']) {
                return None;
            }
            s.split_once(':').map(|(k, _)| k.to_string())
        };
        let top: Vec<String> = tpl.lines().filter_map(|l| key(l, 0)).collect();
        assert_eq!(top, COMPOSE_TOP_KEYS);
        let svc: BTreeSet<String> = tpl.lines().filter_map(|l| key(l, 4)).collect();
        assert_eq!(
            svc,
            COMPOSE_SERVICE_KEYS.iter().map(|s| s.to_string()).collect()
        );
        let section = |name: &str| -> Vec<&str> {
            let mut it = tpl
                .lines()
                .skip_while(|l| *l != format!("    {name}:"))
                .skip(1);
            let mut out = Vec::new();
            for l in it.by_ref() {
                if !l.starts_with("      ")
                    && !l.trim().is_empty()
                    && !l.trim_start().starts_with('#')
                    && !l.starts_with("{%")
                {
                    break;
                }
                out.push(l);
            }
            out
        };
        let command: Vec<&str> = section("command")
            .into_iter()
            .filter_map(|l| l.trim().strip_prefix("- "))
            .collect();
        assert_eq!(command, COMPOSE_COMMAND);
        let env: Vec<String> = section("environment")
            .into_iter()
            .filter_map(|l| key(l, 6))
            .collect();
        let with_optional: Vec<&str> = COMPOSE_ENVIRONMENT
            .iter()
            .chain(COMPOSE_ENVIRONMENT_OPTIONAL.iter())
            .copied()
            .collect();
        assert_eq!(env, with_optional);
    }

    /// Anything outside the template's shape is refused: a key the template
    /// does not write (an entrypoint, configs, secrets, env_file,
    /// volumes_from, extends, include), another command, another
    /// environment key or a value with a quote or a line break, a `$`
    /// (Compose interpolates it), a YAML anchor, alias or merge key, a
    /// relative volume source, a volume not written source:target, two
    /// volumes with one target (Compose keeps the last), and another top
    /// level or a second service.
    #[test]
    fn a_compose_file_outside_the_templates_shape_is_refused() {
        let c = RENDERED_COMPOSE;
        let svc = "    container_name: zagros-zenoh-router\n";
        let vol = "      - \"/var/lib/zagros-zenoh/store:/var/lib/zagros-zenoh/store\"\n";
        let cases: Vec<(String, &str)> = vec![
            // (a) a value the template interpolates unescaped, breaking out
            // of its quotes into an entrypoint.
            (
                c.replace(
                    "      RUST_LOG: \"info\"\n",
                    "      RUST_LOG: \"info\"\n    entrypoint: [\"/zenohd\", \"--cfg=transport/link/tls/root_ca_certificate:/tmp/other.pem\"]\n    x-rest:\n",
                ),
                "entrypoint",
            ),
            // (b) a duplicate target: Compose keeps the last.
            (
                c.replace(vol, &format!("{vol}      - \"/tmp/other.json5:/etc/zenoh/config.json5:ro\"\n")),
                "/etc/zenoh/config.json5",
            ),
            // (c) configs targeting the configuration.
            (
                c.replace(svc, &format!("{svc}    configs:\n      - source: other\n        target: /etc/zenoh/config.json5\n")),
                "configs",
            ),
            (format!("{c}configs:\n  other:\n    file: /tmp/other.json5\n"), "configs"),
            (c.replace("RUST_LOG: \"info\"", "RUST_LOG: \"${LOG}\""), "$"),
            (c.replace("    restart: unless-stopped\n", "    restart: &r unless-stopped\n"), "anchor"),
            (c.replace(svc, &format!("{svc}    <<: {{privileged: true}}\n")), "merge"),
            (c.replace("      - /etc/zenoh/config.json5\n", "      - /tmp/other.json5\n"), "command"),
            (c.replace("      RUST_LOG: \"info\"\n", "      RUST_LOG: \"info\"\n      EXTRA: \"x\"\n"), "EXTRA"),
            (c.replace("RUST_LOG: \"info\"", "RUST_LOG: \"in'fo\""), "RUST_LOG"),
            (c.replace("RUST_LOG: \"info\"", "RUST_LOG: \"info\\nx\""), "RUST_LOG"),
            (c.replace(vol, "      - \"store:/var/lib/zagros-zenoh/store\"\n"), "store"),
            (c.replace(vol, "      - \"/var/lib/zagros-zenoh/store\"\n"), "source:target"),
            (c.replace(svc, &format!("{svc}    env_file: [/tmp/e]\n")), "env_file"),
            (c.replace(svc, &format!("{svc}    volumes_from: [other]\n")), "volumes_from"),
            (c.replace(svc, &format!("{svc}    extends: {{service: other}}\n")), "extends"),
            (format!("{c}include:\n  - /tmp/other.yml\n"), "include"),
            (format!("{c}  second:\n    image: x\n"), "services"),
        ];
        for (text, what) in cases {
            let e = compose_mounts(&text).expect_err(what);
            assert!(e.contains(what), "{what}: {e}");
        }
    }

    /// The handler's wait polls until the router answers: Ansible prints a
    /// `FAILED - RETRYING:` line per miss before the result, which must be
    /// `ok: [<the core machine>]`.
    #[test]
    fn the_routers_wait_passes_after_any_number_of_retries() {
        let banner = "RUNNING HANDLER [goat-zenoh : Wait for zenoh router after restart] ****";
        let retry = |n: usize| -> String {
            (0..n)
                .map(|i| format!("FAILED - RETRYING: [xaa-core]: Wait for zenoh router after restart ({} retries left).\n", 60 - i))
                .collect()
        };
        for n in [0, 1, 25] {
            let out = format!("{banner}\n{}ok: [xaa-core]\n\nPLAY RECAP ****\n", retry(n));
            assert_eq!(wait_passed(&out, "xaa-core"), Ok(()), "{n}");
        }
        let fatal = format!(
            "{banner}\n{}fatal: [xaa-core]: FAILED! => {{}}\n",
            retry(60)
        );
        assert!(wait_passed(&fatal, "xaa-core")
            .unwrap_err()
            .contains("fatal"));
        assert!(wait_passed(&format!("{banner}\n{}", retry(3)), "xaa-core").is_err());
        assert!(wait_passed("PLAY RECAP ****\n", "xaa-core").is_err());
        let other = format!("{banner}\nok: [other-core]\n");
        assert!(wait_passed(&other, "xaa-core").is_err());
    }

    /// The restart's own run re-renders: a change reported by any task but
    /// the render, the leaf and the restart (the compose file) is named.
    #[test]
    fn a_change_in_the_restarts_own_run_is_named() {
        let ok = "TASK [goat-zenoh : Render zenoh docker-compose.yml] ****\nok: [xaa-core]\n\nTASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\nchanged: [xaa-core]\n\nRUNNING HANDLER [goat-zenoh : Restart zenoh router] ****\nchanged: [xaa-core]\n";
        assert_eq!(restart_changes(ok), Ok(()));
        let bad = ok.replacen("ok: [xaa-core]", "changed: [xaa-core]", 1);
        assert!(restart_changes(&bad)
            .unwrap_err()
            .contains("goat-zenoh : Render zenoh docker-compose.yml"));
    }

    /// Compose cleans a mount path (`/./`, `//`, a trailing `/`) and keeps
    /// the last mount for a target: a source or target not already in clean
    /// form is refused, so two spellings of one target cannot both pass.
    #[test]
    fn a_compose_mount_path_not_in_clean_form_is_refused() {
        let c = RENDERED_COMPOSE;
        let vol = "      - \"/var/lib/zagros-zenoh/store:/var/lib/zagros-zenoh/store\"\n";
        let add = |v: &str| c.replace(vol, &format!("{vol}      - \"{v}\"\n"));
        let cases = [
            add("/tmp/other.json5:/etc/zenoh/./config.json5:ro"),
            add("/tmp/other.json5:/etc/zenoh//config.json5:ro"),
            add("/tmp/evtls:/etc/zagros-zenoh/tls/:ro"),
            add("/tmp/x:/etc/zenoh/../zenoh/config.json5:ro"),
            c.replace(
                "\"/etc/zagros-zenoh/config.json5:/etc/zenoh/config.json5:ro\"",
                "\"/etc/zagros-zenoh/./config.json5:/etc/zenoh/config.json5:ro\"",
            ),
            c.replace(
                "\"/etc/zagros-zenoh/tls:/etc/zagros-zenoh/tls:ro\"",
                "\"/etc/zagros-zenoh/tls/:/etc/zagros-zenoh/tls:ro\"",
            ),
        ];
        for text in cases {
            let e = compose_mounts(&text).expect_err(&text);
            assert!(e.contains("clean"), "{e}");
        }
    }

    /// A mount whose target lies inside another mount's target (a file over
    /// the TLS folder's CA bundle) replaces what the router reads there:
    /// refused.
    #[test]
    fn a_mount_inside_another_mounts_target_is_refused() {
        let vol = "      - \"/var/lib/zagros-zenoh/store:/var/lib/zagros-zenoh/store\"\n";
        let text = RENDERED_COMPOSE.replace(
            vol,
            &format!("{vol}      - \"/tmp/evil.pem:/etc/zagros-zenoh/tls/ca-root-cert.pem:ro\"\n"),
        );
        let e = compose_mounts(&text).unwrap_err();
        assert!(
            e.contains("/etc/zagros-zenoh/tls/ca-root-cert.pem") && e.contains("inside"),
            "{e}"
        );
    }

    /// A `$` written as a YAML escape is a `$` once parsed, which Compose
    /// interpolates at the restart: refused in any value or key.
    #[test]
    fn a_dollar_written_as_a_yaml_escape_is_refused() {
        let c = RENDERED_COMPOSE;
        for text in [
            c.replace(
                "image: example/zenoh:x@sha256:0000000000000000000000000000000000000000000000000000000000000000",
                "image: \"example/zenoh:\\x24{TAG:-x}\"",
            ),
            c.replace(
                "ZENOH_RUNTIME: \"(rx: (worker_threads: 8))\"",
                "ZENOH_RUNTIME: \"\\u0024{R:-x}\"",
            ),
            c.replace(
                "    restart: unless-stopped\n",
                "    restart: \"\\x24{R:-no}\"\n",
            ),
        ] {
            assert!(!text.contains('$'));
            let e = compose_mounts(&text).expect_err(&text);
            assert!(e.contains('$'), "{e}");
        }
    }

    /// A YAML tag is refused wherever it is: Compose decodes `!!binary` and
    /// then interpolates it, and acts on `!reset` and `!override`.
    #[test]
    fn a_yaml_tag_in_the_compose_file_is_refused() {
        let c = RENDERED_COMPOSE;
        let vol = "      - \"/var/lib/zagros-zenoh/store:/var/lib/zagros-zenoh/store\"\n";
        for text in [
            c.replace(
                "image: example/zenoh:x@sha256:0000000000000000000000000000000000000000000000000000000000000000",
                "image: !!binary ZXhhbXBsZS96ZW5vaDoke1RBRzoteH0=",
            ),
            c.replace(
                "ZENOH_RUNTIME: \"(rx: (worker_threads: 8))\"",
                "ZENOH_RUNTIME: !!binary JHtSOi14fQ==",
            ),
            c.replace("    command:\n", "    command: !reset\n"),
            c.replace(vol, &format!("{vol}      - !reset \"/tmp/evil:/opt/q\"\n")),
            c.replace("    volumes:\n", "    volumes: !override\n"),
            c.replace("restart: unless-stopped", "restart: !foo unless-stopped"),
            c.replace(
                "restart: unless-stopped",
                "restart: !<tag:yaml.org,2002:str> unless-stopped",
            ),
        ] {
            let e = compose_mounts(&text).expect_err(&text);
            assert!(e.contains("YAML tag"), "{e}");
        }
    }

    /// A volume's mode is the template's (`ro`) or none: an SELinux
    /// relabel, another mode, or a fourth field is refused.
    #[test]
    fn a_volume_mode_the_template_does_not_write_is_refused() {
        let vol = "\"/etc/zagros-zenoh/tls:/etc/zagros-zenoh/tls:ro\"";
        for v in [
            "\"/etc/zagros-zenoh/tls:/etc/zagros-zenoh/tls:Z\"",
            "\"/etc/zagros-zenoh/tls:/etc/zagros-zenoh/tls:z\"",
            "\"/etc/zagros-zenoh/tls:/etc/zagros-zenoh/tls:rw,z\"",
            "\"/etc/zagros-zenoh/tls:/etc/zagros-zenoh/tls:rw\"",
            "\"/etc/zagros-zenoh/tls:/etc/zagros-zenoh/tls:ro:/etc/zenoh/config.json5\"",
        ] {
            let text = RENDERED_COMPOSE.replace(vol, v);
            assert_ne!(text, RENDERED_COMPOSE);
            let e = compose_mounts(&text).expect_err(v);
            assert!(
                e.contains("mode") || e.contains("source:target[:ro]"),
                "{v}: {e}"
            );
        }
    }

    /// A warning Ansible prints between the wait's banner and its result is
    /// not the result.
    #[test]
    fn a_warning_before_the_waits_result_is_skipped() {
        let out = "RUNNING HANDLER [goat-zenoh : Wait for zenoh router after restart] ****\nFAILED - RETRYING: [xaa-core]: Wait for zenoh router after restart (60 retries left).\n[WARNING]: something\nok: [xaa-core]\n";
        assert_eq!(wait_passed(out, "xaa-core"), Ok(()));
    }

    /// An endpoint's `enable_mtls=` option is read whole: only `true`, and
    /// once.
    #[test]
    fn an_endpoints_mtls_option_is_read_exactly_and_once() {
        let r = |ep: &str| {
            rendered_root_ca(&format!(
                r#"{{ transport: {{ link: {{ tls: {{ root_ca_certificate: "/etc/x/tls/ca-root-cert.pem", enable_mtls: true }} }} }},
                  listen: {{ endpoints: ["{ep}"] }} }}"#
            ))
        };
        assert!(r("tls/0.0.0.0:7447#enable_mtls=true").is_ok());
        for bad in [
            "tls/0.0.0.0:7447#enable_mtls=truex",
            "tls/0.0.0.0:7447#enable_mtls=true;enable_mtls=false",
            "tls/0.0.0.0:7447#enable_mtls=false",
        ] {
            assert!(r(bad).unwrap_err().contains("enable_mtls"), "{bad}");
        }
    }

    /// With mTLS off, globally or on an endpoint, a peer presents no
    /// certificate and no subject's CN matches: refused.
    #[test]
    fn a_render_without_mtls_is_refused() {
        let ok = r#"{ transport: { link: { tls: { root_ca_certificate: "/etc/x/tls/ca-root-cert.pem", enable_mtls: true } } },
          listen: { endpoints: ["tls/0.0.0.0:7447"] } }"#;
        assert!(rendered_root_ca(ok).is_ok());
        for bad in [
            ok.replace("enable_mtls: true", "enable_mtls: false"),
            ok.replace(", enable_mtls: true", ""),
            ok.replace("tls/0.0.0.0:7447", "tls/0.0.0.0:7447#enable_mtls=false"),
        ] {
            assert!(
                rendered_root_ca(&bad).unwrap_err().contains("enable_mtls"),
                "{bad}"
            );
        }
    }

    /// `docker inspect` as the ansible command module prints it.
    #[test]
    fn a_containers_state_is_read_from_docker_inspect() {
        let out = "xaa-core | CHANGED | rc=0 >>\n[{\"Id\": \"c2\", \"State\": {\"Running\": true, \"StartedAt\": \"2026-12-04T00:00:02Z\"}}]\n";
        assert_eq!(
            docker_state(out).unwrap(),
            ("c2".to_string(), "2026-12-04T00:00:02Z".to_string(), true)
        );
        assert!(docker_state("xaa-core | FAILED | rc=1 >>\nError: No such object\n").is_err());
    }

    /// The two dry runs and the restart run the subset; the role's whole play
    /// (the back-out's) does not.
    #[test]
    fn admission_runs_the_tagged_subset_only() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        for cmd in [
            c.check_cmd_with_vars(r.path(), Path::new("/w/vars.json")),
            c.check_cmd_full_diff(r.path()),
            c.admit_restart_cmd(r.path()),
        ] {
            assert!(cmd.contains(" --tags 'zenoh-admit'"), "{cmd}");
        }
        assert!(!c.admit_restart_cmd(r.path()).contains("--check"));
        assert!(!c.play_cmd(r.path(), false).contains("--tags"));
    }

    /// A banner is matched whole, role and name: the same name under another
    /// role is neither the role's render nor its leaf.
    #[test]
    fn task_banners_are_matched_with_their_role() {
        let hunk = "--- before: /etc/x/config.json5\n+++ after: /tmp/a\n@@ -1,1 +1,1 @@\n-a\n+b\n\nchanged: [h]\n";
        let e = render_diff(
            &format!(
                "TASK [other : Render zenoh config.json5 directly (slot-pool mode)] ****\n{hunk}"
            ),
            "/etc/x/config.json5",
        )
        .unwrap_err();
        assert!(e.contains("other : Render zenoh config.json5"), "{e}");
        let e = render_diff(
            &format!("TASK [other : Deliver the goatnet's router leaf cert to host] ****\nchanged: [h]\nTASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n{hunk}"),
            "/etc/x/config.json5",
        )
        .unwrap_err();
        assert!(e.contains("other : Deliver"), "{e}");
    }

    /// Every ansible call admission makes pins the output it reads: colour
    /// off (forced colour off too, which an ansible.cfg could set), the
    /// default callback with skipped hosts shown, no check-mode markers, no
    /// task arguments in banners, JSON results, verbosity 0.
    #[test]
    fn every_ansible_call_pins_the_output_format() {
        for pin in [
            "ANSIBLE_NOCOLOR=1",
            "ANSIBLE_FORCE_COLOR=0",
            "ANSIBLE_STDOUT_CALLBACK=default",
            "ANSIBLE_DISPLAY_SKIPPED_HOSTS=true",
            "ANSIBLE_CHECK_MODE_MARKERS=false",
            "ANSIBLE_DISPLAY_ARGS_TO_STDOUT=false",
            "ANSIBLE_CALLBACK_RESULT_FORMAT=json",
            "-u ANSIBLE_VERBOSITY",
        ] {
            assert!(ANSIBLE_ENV.contains(pin), "{pin}");
        }
    }

    /// Below the service's keys the compose file is the template's tree:
    /// a device request a filled value broke out into (`devices`, which
    /// Compose turns into a CDI request), a healthcheck command other than
    /// the template's, a port published as Compose's default, and a label
    /// or a ulimit the template does not write are each refused.
    #[test]
    fn a_compose_file_is_refused_below_its_keys_where_it_is_not_the_templates_tree() {
        let c = RENDERED_COMPOSE;
        let res = "          memory: \"512M\"\n";
        assert_eq!(c.matches(res).count(), 1);
        for (text, what) in [
            (
                c.replace(res, &format!("{res}          devices:\n            - driver: cdi\n              capabilities: [gpu]\n              device_ids:\n                - \"zagros.example/cfg=router\"\n")),
                "reservations sets devices",
            ),
            (
                c.replace(
                    "test: [\"CMD\", \"wget\", \"-qO-\", \"http://127.0.0.1:8000/@/local/router/config\"]",
                    "test: [\"CMD-SHELL\", \"wget -qO- --post-data x http://127.0.0.1:8000/@/local/router/config/x || true\"]",
                ),
                "healthcheck.test",
            ),
            (
                c.replace("      - \"127.0.0.1:8000:8000\"\n", "      - \"127.0.0.1:8000:8000\"\n      - \"8000:8000\"\n"),
                "ports[2]",
            ),
            (c.replace("      - \"127.0.0.1:8000:8000\"\n", "      - \"8000:8000\"\n"), "ports[1]"),
            (
                c.replace("      org.goat.component: zenoh-core\n", "      org.goat.component: zenoh-core\n      com.example.injected: \"1\"\n"),
                "labels sets com.example.injected",
            ),
            (
                c.replace("        hard: 1048576\n", "        hard: 1048576\n      core:\n        soft: 0\n        hard: 0\n"),
                "ulimits sets core",
            ),
            (c.replace("interval: 30s", "interval: 1s"), "healthcheck.interval"),
            (c.replace("restart: unless-stopped", "restart: always"), "restart"),
            (c.replace("org.goat.component: zenoh-core", "org.goat.component: other"), "labels.org.goat.component"),
            (c.replace("container_name: zagros-zenoh-router", "container_name: other-zenoh-router"), "zenoh_stack"),
            (c.replace("      retries: 3\n", ""), "does not set retries"),
        ] {
            assert_ne!(text, c, "{what}");
            let e = compose_mounts(&text).expect_err(what);
            assert!(e.contains(what), "{what}: {e}");
        }
    }

    /// A value the template fills is a one-line scalar of its variable's
    /// form, with no quote: a memory value holding a quote, one that is not
    /// a size, a number written as a string or with a leading zero (YAML
    /// 1.1 reads it as octal), a log filter Compose reads as a number or a
    /// date, an address or a port out of range, and a path not in clean
    /// form are each refused.
    #[test]
    fn a_value_the_template_fills_must_have_its_form() {
        let c = RENDERED_COMPOSE;
        for (from, to, what) in [
            (
                "memory: \"512M\"",
                "memory: \"512M\\\" x\"",
                "quote or a line break",
            ),
            (
                "memory: \"512M\"",
                "memory: \"512M\\nx\"",
                "quote or a line break",
            ),
            ("memory: \"512M\"", "memory: \"lots\"", "not the form"),
            ("memory: \"512M\"", "memory: 512", "not the string"),
            ("soft: 1048576", "soft: \"1048576\"", "not the number"),
            ("soft: 1048576", "soft: 017", "ulimits.nofile.soft"),
            (
                "RUST_LOG: \"info\"",
                "RUST_LOG: 017",
                "environment.RUST_LOG",
            ),
            (
                "RUST_LOG: \"info\"",
                "RUST_LOG: 2001-12-14",
                "environment.RUST_LOG",
            ),
            (
                "RUST_LOG: \"info\"",
                "RUST_LOG: 1_000",
                "environment.RUST_LOG",
            ),
            ("cpus: \"6.0\"", "cpus: \"017\"", "not the form"),
            ("cpus: \"6.0\"", "cpus: 6.0", "not the string"),
            (
                "\"192.0.2.11:7447:7447\"",
                "\"192.0.2.311:7447:7447\"",
                "goat_zenoh_listen_host",
            ),
            (
                "\"192.0.2.11:7447:7447\"",
                "\"192.0.2.11:7447:7448\"",
                "goat_zenoh_listen_port",
            ),
            (
                "\"127.0.0.1:8000:8000\"",
                "\"127.0.0.1:99999:99999\"",
                "goat_zenoh_rest_port",
            ),
            (
                "http://127.0.0.1:8000/",
                "http://127.0.0.1:8001/",
                "goat_zenoh_rest_port",
            ),
            (
                "\"/var/lib/zagros-zenoh/store:/var/lib/zagros-zenoh/store\"",
                "\"/var/lib/zagros-zenoh/store:/var/lib/zagros-zenoh/other\"",
                "goat_zenoh_storage_path",
            ),
            (
                "image: example/zenoh:x@sha256:0000000000000000000000000000000000000000000000000000000000000000",
                "image: 2001-12-14",
                "zagros-zenoh-router.image",
            ),
        ] {
            let text = c.replace(from, to);
            assert_ne!(text, c, "{to}");
            let e = compose_mounts(&text).expect_err(to);
            assert!(e.contains(what), "{to}: {e}");
        }
        // The template's conditional items, present or not, pass: the QUIC
        // port, and no plugin folder (the FIPS image).
        let quic = c.replace(
            "      - \"192.0.2.11:7447:7447\"\n",
            "      - \"192.0.2.11:7447:7447\"\n      - \"192.0.2.11:7448:7448/udp\"\n",
        );
        assert_eq!(compose_mounts(&quic).map(|m| m.len()), Ok(5));
        // The loopback publish and a LAN goatlite's LAN publish pass; a second
        // fabric port that is not the template's does not.
        let fabric = "      - \"192.0.2.11:7447:7447\"\n";
        let more = |extra: &str| c.replace(fabric, &format!("{fabric}{extra}"));
        let lan = more("      - \"127.0.0.1:7447:7447\"\n      - \"198.51.100.7:7447:7447\"\n");
        assert_eq!(compose_mounts(&lan).map(|m| m.len()), Ok(5));
        assert!(compose_mounts(&more("      - \"0.0.0.0:7448:7448\"\n")).is_err());
        let fips = c.replace(
            "      - \"/opt/zagros-zenoh/plugins:/opt/zenoh/plugins:ro\"\n",
            "",
        );
        assert_eq!(compose_mounts(&fips).map(|m| m.len()), Ok(4));
        // Without goat_zenoh_acl_reload_signal: no reload file, no folder mount.
        let reload_env = "      GOAT_ZENOH_ACL_RELOAD_FILE: \"/etc/zenoh/host/config.json5\"\n";
        let folder = "      - \"/etc/zagros-zenoh:/etc/zenoh/host:ro\"\n";
        assert!(c.contains(reload_env) && c.contains(folder));
        let no_reload = c.replace(reload_env, "").replace(folder, "");
        assert_eq!(compose_mounts(&no_reload).map(|m| m.len()), Ok(4));
        // The reload file is the template's literal, and the folder a clean path.
        for (to, what) in [
            (
                c.replace(
                    reload_env,
                    "      GOAT_ZENOH_ACL_RELOAD_FILE: \"/etc/zenoh/config.json5\"\n",
                ),
                "GOAT_ZENOH_ACL_RELOAD_FILE",
            ),
            (
                c.replace(
                    folder,
                    "      - \"/etc/zagros-zenoh/.:/etc/zenoh/host:ro\"\n",
                ),
                "/etc/zagros-zenoh/.",
            ),
        ] {
            let e = compose_mounts(&to).expect_err(what);
            assert!(e.contains(what), "{what}: {e}");
        }
    }

    /// The template is read as its tree: every variable it fills has a
    /// form, and its conditional list items are known.
    #[test]
    fn the_compose_template_is_read_as_its_tree() {
        let s = compose_template_shape(COMPOSE_TEMPLATE).unwrap();
        let Shape::Map(top) = &s else { panic!("{s:?}") };
        assert_eq!(top.len(), 1);
        fn optional(s: &Shape) -> usize {
            match s {
                Shape::Map(m) => m
                    .iter()
                    .map(|(o, k, v)| usize::from(*o) + optional(k) + optional(v))
                    .sum(),
                Shape::Seq(i) => i.iter().map(|(o, x)| usize::from(*o) + optional(x)).sum(),
                _ => 0,
            }
        }
        // The loopback and LAN fabric ports, the QUIC port and its LAN
        // twin, the plugin folder, GOAT_ZENOH_KX_PQ_ONLY, and
        // GOAT_ZENOH_ACL_RELOAD_FILE with the configuration folder's mount.
        assert_eq!(optional(&s), 8, "{s:?}");
        assert!(compose_template_shape("a: {% for x in y %}\n").is_err());
        assert!(compose_template_shape("a: \"{{ undeclared_var }}\"\n").is_err());
        // A conditional entry is a NAME: "value" with no variable, indented.
        for bad in [
            "a:\n{% if x %}\n  B: \"{{ zenoh_stack }}\"\n{% endif %}\n",
            "a:\n{% if x %}\n  b: \"1\"\n{% endif %}\n",
            "{% if x %}\nB: \"1\"\n{% endif %}\n",
            "a:\n{% if x %}\n  B: 1\n{% endif %}\n",
        ] {
            assert!(compose_template_shape(bad).is_err(), "{bad}");
        }
    }

    /// The router's environment may add GOAT_ZENOH_KX_PQ_ONLY: "true" after
    /// its two keys, as the template writes it when goat_zenoh_kx_pq_only is
    /// on, and nothing else: another value, another place or another key is
    /// refused.
    #[test]
    fn the_key_exchange_switch_is_admitted_only_as_the_template_writes_it() {
        let c = RENDERED_COMPOSE;
        let runtime = "      ZENOH_RUNTIME: \"(rx: (worker_threads: 8))\"\n";
        assert!(c.contains(runtime));
        let with = |line: &str| c.replace(runtime, &format!("{runtime}{line}"));
        assert_eq!(
            compose_mounts(&with("      GOAT_ZENOH_KX_PQ_ONLY: \"true\"\n")),
            compose_mounts(c)
        );
        assert!(compose_mounts(c).is_ok());
        for (text, what) in [
            (
                with("      GOAT_ZENOH_KX_PQ_ONLY: \"false\"\n"),
                "GOAT_ZENOH_KX_PQ_ONLY",
            ),
            (
                with("      GOAT_ZENOH_KX_PQ_ONLY: \"yes\"\n"),
                "GOAT_ZENOH_KX_PQ_ONLY",
            ),
            (
                with("      GOAT_ZENOH_KX_PQ_ONLY: true\n"),
                "GOAT_ZENOH_KX_PQ_ONLY",
            ),
            (with("      EXTRA: \"true\"\n"), "EXTRA"),
            (
                c.replace(
                    "      RUST_LOG: \"info\"\n",
                    "      GOAT_ZENOH_KX_PQ_ONLY: \"true\"\n      RUST_LOG: \"info\"\n",
                ),
                "GOAT_ZENOH_KX_PQ_ONLY",
            ),
            (
                c.replace(
                    "      org.goat.component: zenoh-core\n",
                    "      org.goat.component: zenoh-core\n      GOAT_ZENOH_KX_PQ_ONLY: \"true\"\n",
                ),
                "GOAT_ZENOH_KX_PQ_ONLY",
            ),
        ] {
            let e = compose_mounts(&text).expect_err(what);
            assert!(e.contains(what), "{what}: {e}");
        }
    }

    /// A merge key, an explicit key and an anchor or alias are refused in
    /// flow style as in block style, and at a CR line break; so are a YAML
    /// directive and a NUL.
    #[test]
    fn a_merge_key_explicit_key_directive_or_nul_in_the_compose_file_is_refused() {
        let c = RENDERED_COMPOSE;
        let labels = "    labels:\n      org.goat.component: zenoh-core\n";
        assert!(c.contains(labels));
        for (text, what) in [
            (
                c.replace(labels, "    labels: {<<: {com.example.injected: \"1\"}, org.goat.component: zenoh-core}\n"),
                "merge key",
            ),
            (
                c.replace("          memory: \"512M\"\n", "          memory: \"512M\"\n          ? <<\n          : {cpus: \"0.5\"}\n"),
                "explicit key",
            ),
            (
                c.replace(labels, "    labels: &l {org.goat.component: zenoh-core}\n"),
                "anchor or alias",
            ),
            (
                c.replace(labels, "    labels:\n      <<: {com.example.injected: \"1\"}\n      org.goat.component: zenoh-core\n")
                    .replace('\n', "\r"),
                "merge key",
            ),
            (format!("%YAML 1.2\n---\n{c}"), "directive"),
            (
                c.replace("/var/lib/zagros-zenoh/store\"\n", "/var/lib/zagros-zenoh/store\\0\"\n"),
                "NUL",
            ),
        ] {
            assert_ne!(text, c, "{what}");
            let e = compose_mounts(&text).expect_err(what);
            assert!(e.contains(what), "{what}: {e}");
        }
    }

    /// The configuration and TLS mounts carry the template's `:ro`: written
    /// `:rw`, or with no mode (read-write), each is refused.
    #[test]
    fn the_configuration_and_tls_mounts_must_be_read_only() {
        let c = RENDERED_COMPOSE;
        for (from, to) in [
            (
                "/etc/zenoh/config.json5:ro\"",
                "/etc/zenoh/config.json5:rw\"",
            ),
            ("/etc/zenoh/config.json5:ro\"", "/etc/zenoh/config.json5\""),
            ("/etc/zagros-zenoh/tls:ro\"", "/etc/zagros-zenoh/tls:rw\""),
            ("/etc/zagros-zenoh/tls:ro\"", "/etc/zagros-zenoh/tls\""),
        ] {
            let text = c.replace(from, to);
            assert_ne!(text, c, "{to}");
            compose_mounts(&text).expect_err(to);
        }
    }

    /// Every listen and connect endpoint is TLS or QUIC, in the list form
    /// and the per-mode form: a tcp/ or ws/ link carries no certificate.
    #[test]
    fn an_endpoint_that_is_not_tls_or_quic_is_refused() {
        let r = |listen: &str, connect: &str| {
            rendered_root_ca(&format!(
                r#"{{ transport: {{ link: {{ tls: {{ root_ca_certificate: "/etc/x/tls/ca-root-cert.pem", enable_mtls: true }} }} }},
                  listen: {{ endpoints: {listen} }}, connect: {{ endpoints: {connect} }} }}"#
            ))
        };
        assert!(r(
            r#"["tls/0.0.0.0:7447", "quic/0.0.0.0:7448"]"#,
            r#"["tls/198.51.100.7:7447"]"#
        )
        .is_ok());
        assert!(r(
            r#"{ router: ["tls/0.0.0.0:7447"], peer: ["quic/0.0.0.0:7448"] }"#,
            "[]"
        )
        .is_ok());
        for (listen, connect, what) in [
            (
                r#"["tls/0.0.0.0:7447", "tcp/0.0.0.0:7449"]"#,
                "[]",
                "tcp/0.0.0.0:7449",
            ),
            (
                r#"["tls/0.0.0.0:7447"]"#,
                r#"["tcp/198.51.100.7:7447"]"#,
                "tcp/198.51.100.7:7447",
            ),
            (
                r#"["tls/0.0.0.0:7447", "ws/0.0.0.0:7450"]"#,
                "[]",
                "ws/0.0.0.0:7450",
            ),
            (
                r#"{ router: ["tls/0.0.0.0:7447", "tcp/0.0.0.0:7449"] }"#,
                "[]",
                "tcp/0.0.0.0:7449",
            ),
            (
                r#"["tls/0.0.0.0:7447"]"#,
                r#"{ peer: ["udp/198.51.100.7:7447"] }"#,
                "udp/198.51.100.7:7447",
            ),
        ] {
            let e = r(listen, connect).expect_err(what);
            assert!(
                e.contains(what) && e.contains("not a tls/ or quic/ endpoint"),
                "{e}"
            );
        }
    }

    /// An Ansible module call's result is read from its `=> {...}`; a stat
    /// of a link, or of nothing, and a find that matched a link are refused.
    #[test]
    fn a_symbolic_link_where_the_router_reads_is_refused() {
        let stat = |islnk: bool| {
            module_result(&format!(
                "[WARNING]: x\nxaa-core | SUCCESS => {{\n    \"changed\": false,\n    \"stat\": {{\n        \"exists\": true,\n        \"islnk\": {islnk}\n    }}\n}}\n"
            ))
            .unwrap()
        };
        assert_eq!(not_a_link(&stat(false), "/etc/x/tls"), Ok(()));
        assert!(not_a_link(&stat(true), "/etc/x/tls")
            .unwrap_err()
            .contains("is a symbolic link"));
        let gone = module_result(
            "xaa-core | SUCCESS => {\"changed\": false, \"stat\": {\"exists\": false}}\n",
        )
        .unwrap();
        assert!(not_a_link(&gone, "/etc/x/tls")
            .unwrap_err()
            .contains("not on the core host"));
        let found = |n: u32, files: &str| {
            module_result(&format!("xaa-core | SUCCESS => {{\"changed\": false, \"matched\": {n}, \"files\": [{files}]}}\n")).unwrap()
        };
        assert_eq!(no_links_found(&found(0, ""), "/etc/x/tls"), Ok(()));
        let e = no_links_found(
            &found(1, "{\"path\": \"/etc/x/tls/ca-root-cert.pem\"}"),
            "/etc/x/tls",
        )
        .unwrap_err();
        assert!(
            e.contains("symbolic link") && e.contains("/etc/x/tls/ca-root-cert.pem"),
            "{e}"
        );
        assert!(module_result("xaa-core | FAILED! => {\"msg\": \"x\"}\n").is_err());
    }

    /// Every module call passes its arguments as JSON, so a value holding a
    /// space, '=', a quote or a backslash stays one value and adds no key.
    #[test]
    fn every_module_call_passes_its_arguments_as_json() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        let v = "/x y=z src=/w \"q' \\b";
        let arg = |cmd: &str| -> serde_json::Value {
            let a = cmd.rsplit_once(" -a ").unwrap().1;
            let inner = a
                .strip_prefix('\'')
                .and_then(|x| x.strip_suffix('\''))
                .unwrap_or_else(|| panic!("{cmd}"))
                .replace(r"'\''", "'");
            serde_json::from_str(&inner).unwrap_or_else(|e| panic!("{cmd}: {e}"))
        };
        let f = arg(&c.fetch_cmd(r.path(), v, Path::new(v)));
        assert_eq!(f, serde_json::json!({"src": v, "dest": v, "flat": true}));
        let p = arg(&c.place_cmd(r.path(), Path::new(v), v));
        assert_eq!(p, serde_json::json!({"src": v, "dest": v}));
        let s = arg(&c.stat_cmd(r.path(), v));
        assert_eq!(
            (&s["path"], &s["follow"]),
            (&serde_json::json!(v), &serde_json::json!(false))
        );
        let l = arg(&c.links_cmd(r.path(), v));
        assert_eq!(
            (&l["paths"], &l["file_type"]),
            (&serde_json::json!(v), &serde_json::json!("link"))
        );
        let i = arg(&c.inspect_cmd(r.path(), v));
        assert_eq!(i, serde_json::json!({"argv": ["docker", "inspect", v]}));
    }

    /// A path the inventory gives must be in clean absolute form, and no
    /// value may hold a Jinja statement or comment: each is refused, naming
    /// the variable (GB-236).
    #[test]
    fn an_inventory_value_that_is_not_plain_is_refused() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "zagros_core").unwrap().unwrap();
        let vars = |k: &str, v: &str| {
            let mut m = serde_json::Map::new();
            m.insert(k.into(), serde_json::json!(v));
            m
        };
        for (k, v) in [
            ("goat_zenoh_compose_path", "/opt/a.yml src=/opt/b.yml"),
            ("goat_zenoh_tls_dir", "/etc/x/tls=y"),
            ("goat_zenoh_tls_dir", "/etc/x/../tls"),
            ("goat_zenoh_tls_dir", "/etc/x/tls/"),
            ("goat_zenoh_tls_dir", "etc/x/tls"),
            (
                "goat_zenoh_config_path",
                "/etc/{% if a %}x{% endif %}/c.json5",
            ),
            ("goat_zenoh_config_path", "/etc/{# c #}x/c.json5"),
            ("zenoh_stack", "xaa {# c #}"),
        ] {
            let e = c.value_in(r.path(), &vars(k, v), k).expect_err(v);
            assert!(e.contains("GB-236") && e.contains(k), "{v}: {e}");
        }
        assert_eq!(
            c.value_in(
                r.path(),
                &vars("goat_zenoh_tls_dir", "/etc/x-y_z/t.ls"),
                "goat_zenoh_tls_dir"
            ),
            Ok("/etc/x-y_z/t.ls".to_string())
        );
    }

    // ---- Mutation testing (ops/quality/rust, scope gb-federate-admit): the
    // ---- decisions below had no test that fails when they change.

    /// Ansible's next banner ends a file's diff block: a handler, a play
    /// line or a task. A line after the hunks that reads like the header's
    /// second line is kept as printed.
    #[test]
    fn a_diff_block_ends_at_a_handler_a_play_or_a_task_line() {
        let head = "TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n--- before: /etc/x/config.json5\n+++ after: /tmp/a/config.json5.j2\n@@ -1,1 +1,1 @@\n-a\n+b\n";
        let want = "--- before: /etc/x/config.json5\n+++ after\n@@ -1,1 +1,1 @@\n-a\n+b\n";
        for next in [
            "RUNNING HANDLER [goat-zenoh : Restart zenoh router] ****\n",
            "PLAY RECAP ****\n",
            "TASK [goat-zenoh : Other] ****\n",
        ] {
            assert_eq!(
                file_diff(&format!("{head}{next}trailing\n"), "/etc/x/config.json5"),
                want,
                "{next}"
            );
        }
        assert_eq!(
            file_diff(
                &format!("{head}+++ after: z\nchanged: [h]\n"),
                "/etc/x/config.json5"
            ),
            format!("{want}+++ after: z\n")
        );
    }

    /// A hunk's header counts removed lines for the old side, added lines
    /// for the new side, and a `\ No newline` marker for neither; only a
    /// `--- before` line followed by `+++ after` outside a hunk is a header.
    #[test]
    fn a_hunk_counts_its_removed_added_and_marker_lines_apart() {
        use super::LineKind::{Header as H, Hunk as K, Other as O};
        assert_eq!(
            line_kinds(&[
                "@@ -1,2 +1,1 @@",
                "-a",
                "\\ No newline at end of file",
                "--- before: /c",
                "+++ after"
            ]),
            [K, K, K, K, K]
        );
        assert_eq!(
            line_kinds(&["@@ -1,1 +1,1 @@", "-a", "--- before: /c", "+++ after"]),
            [K, K, K, K]
        );
        assert_eq!(
            line_kinds(&["@@ -1,1 +1,1 @@", "+a", "--- before: /c", "+++ after"]),
            [K, K, K, O]
        );
        assert_eq!(
            line_kinds(&["--- before: /c", "x", "y", "+++ after"]),
            [O, O, O, O]
        );
        assert_eq!(line_kinds(&["--- before: /c", "+++ after"]), [H, O]);
    }

    #[test]
    fn only_the_roles_own_restart_handlers_may_change() {
        assert!(change_allowed("goat-zenoh", "Restart zenoh router", true));
        assert!(!change_allowed(
            "goat-zenoh",
            "Render zenoh config.json5 directly (slot-pool mode)",
            true
        ));
        assert!(!change_allowed("other", "Restart zenoh router", true));
    }

    /// Every line of the diff is read for a control byte: a hunk's lines and
    /// the header's second line. A tab is text.
    #[test]
    fn a_control_byte_on_any_line_of_the_diff_is_refused_and_a_tab_is_not() {
        let run = |after: &str, line: &str| {
            format!("TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n--- before: /etc/x/config.json5\n+++ after{after}\n@@ -1,1 +1,1 @@\n-a\n+{line}\n\nchanged: [h]\n")
        };
        assert!(render_diff(&run("", "\tb"), "/etc/x/config.json5").is_ok());
        let e = render_diff(&run("", "b\u{7}"), "/etc/x/config.json5").unwrap_err();
        assert!(e.contains("U+0007"), "{e}");
        let e = render_diff(&run(": /tmp/\u{7}", "b"), "/etc/x/config.json5").unwrap_err();
        assert!(e.contains("U+0007") && e.contains("line 3"), "{e}");
    }

    /// A handler banner and a play line each start a new task: a change
    /// under another role's handler, or after a play line, is refused.
    #[test]
    fn a_change_under_a_handler_or_play_line_is_read_as_that_ones() {
        let render = "TASK [goat-zenoh : Render zenoh config.json5 directly (slot-pool mode)] ****\n--- before: /etc/x/config.json5\n+++ after: /tmp/a\n@@ -1,1 +1,1 @@\n-a\n+b\n\nchanged: [h]\n";
        for (other, name) in [
            (
                "RUNNING HANDLER [other : Restart zenoh router] ****\nchanged: [h]\n",
                "'other : Restart zenoh router'",
            ),
            ("PLAY [second] ****\nchanged: [h]\n", "'second'"),
        ] {
            let e = render_diff(&format!("{render}{other}"), "/etc/x/config.json5").unwrap_err();
            assert!(e.contains(name), "{name}: {e}");
        }
    }

    fn ca_pem(cn: &str) -> String {
        let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut p = rcgen::CertificateParams::new(vec![]).unwrap();
        p.distinguished_name.push(rcgen::DnType::CommonName, cn);
        p.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
        p.self_signed(&key).unwrap().pem()
    }

    #[test]
    fn a_pem_bundle_gives_each_certificate_in_order_and_refuses_anything_else() {
        let (a, b) = (ca_pem("zagros CA one"), ca_pem("zagros CA two"));
        let both = format!("{a}{b}");
        let got = pem_certs(both.as_bytes()).unwrap();
        assert_eq!(
            got.iter().map(|(f, _)| f.clone()).collect::<Vec<_>>(),
            super::super::confirm::pem_fingerprints(both.as_bytes())
        );
        assert!(
            got[0].1.contains("zagros CA one") && got[1].1.contains("zagros CA two"),
            "{got:?}"
        );
        assert!(pem_certs(b"").unwrap_err().contains("no certificate"));
        let crl = format!("{a}-----BEGIN X509 CRL-----\nAAAA\n-----END X509 CRL-----\n");
        let e = pem_certs(crl.as_bytes()).unwrap_err();
        assert!(
            e.contains("block 2 is a X509 CRL, not a certificate"),
            "{e}"
        );
    }

    /// A `$` written as a YAML escape is refused as one wherever it is, in a
    /// list as in a mapping; a relative volume source is refused as one.
    #[test]
    fn a_dollar_escape_in_a_list_and_a_relative_volume_source_are_refused_as_such() {
        let vol = "      - \"/var/lib/zagros-zenoh/store:/var/lib/zagros-zenoh/store\"\n";
        for text in [
            RENDERED_COMPOSE.replace(
                vol,
                "      - \"/var/lib/zagros-zenoh/\\x24{S}:/var/lib/zagros-zenoh/store\"\n",
            ),
            RENDERED_COMPOSE.replace("RUST_LOG: \"info\"", "RUST_LOG: \"\\x24{L}\""),
        ] {
            assert!(!text.contains('$'));
            let e = compose_mounts(&text).unwrap_err();
            assert!(e.contains("written as a YAML escape"), "{e}");
        }
        let e = compose_mounts(
            &RENDERED_COMPOSE.replace(vol, "      - \"store:/var/lib/zagros-zenoh/store\"\n"),
        )
        .unwrap_err();
        assert!(e.contains("not an absolute path"), "{e}");
    }

    #[test]
    fn a_compose_value_holds_what_its_form_allows_beyond_the_pattern() {
        assert!(compose_value_ok("goat_zenoh_listen_port", "7447"));
        assert!(!compose_value_ok("goat_zenoh_quic_port", "70000"));
        assert!(compose_value_ok("goat_zenoh_tls_dir", "/etc/x/tls"));
        assert!(!compose_value_ok(
            "goat_zenoh_config_path",
            "/etc/x/../config.json5"
        ));
        assert!(!compose_value_ok("goat_zenoh_listen_host", "192.0.2.256"));
        assert!(!compose_value_ok("zenoh_router_image", "1234"));
        assert!(compose_value_ok("goat_zenoh_rust_log", "info"));
    }

    #[test]
    fn the_template_reader_refuses_other_jinja_and_keeps_plain_text_literal() {
        for t in ["a: 1\n{% for x in y %}\n", "a: 1\n{# a note #}\n"] {
            let e = compose_template_shape(t).unwrap_err();
            assert!(e.contains("does not read"), "{t}: {e}");
        }
        let Shape::Map(m) = compose_template_shape("a: b\n").unwrap() else {
            panic!("not a mapping")
        };
        assert!(
            matches!(&m[..], [(false, Shape::Lit(_), Shape::Lit(_))]),
            "{m:?}"
        );
    }

    /// Admission restarts through the role's core only when the deployment
    /// names no route of its own; a blank setting is no setting.
    #[test]
    fn admission_uses_the_role_core_only_when_the_deployment_names_no_route() {
        let r = checkout(&[INV, GV]);
        let core = |pairs: &[(&str, &str)]| {
            let m: BTreeMap<String, String> = pairs
                .iter()
                .map(|(k, v)| (k.to_string(), v.to_string()))
                .collect();
            super::super::admit::role_core(r.path(), "xab", move |k| m.get(k).cloned()).unwrap()
        };
        assert_eq!(core(&[]).map(|c| c.group), Some("core_router".to_string()));
        assert_eq!(
            core(&[("FED_CORE_PLAY", "  ")]).map(|c| c.group),
            Some("core_router".to_string())
        );
        assert!(core(&[("FED_CORE_PLAY", "core.yml")]).is_none());
        assert!(core(&[("FED_CORE_RESTART", "systemctl restart zenoh")]).is_none());
    }

    // ---- Mutation testing (ops/quality/rust, scope gb-federate-admit), second
    // ---- pass: the decisions below had no test that fails when they change.

    fn indicator(text: &str) -> Option<&'static str> {
        yaml_indicator(text).map(|(what, _)| what)
    }

    /// A block scalar's text is never read for an indicator: its lines are
    /// skipped while they are indented past the key, and the first line back
    /// at the key's indent is read again. A '|' or '>' inside a plain scalar
    /// starts no block.
    #[test]
    fn a_block_scalars_text_is_skipped_until_a_line_returns_to_its_indent() {
        assert_eq!(indicator("a: |\n  &x\n  *y\n"), None);
        assert_eq!(indicator("a: >\n  ? x\nb: 1\n"), None);
        assert_eq!(
            indicator("a: |\n  text\nb: &x 1\n"),
            Some("a YAML anchor or alias")
        );
        assert_eq!(
            indicator("a: [x|y, &z w]\n"),
            Some("a YAML anchor or alias")
        );
    }

    /// Nothing inside a quoted scalar is an indicator, whether its quote is
    /// escaped (`\"`) or doubled (`''`); a quote that closes ends it, so the
    /// next line is read; a quote inside a plain scalar opens nothing; and
    /// after a quoted scalar closes, the rest of its line starts no node, on
    /// its first line or a later one.
    #[test]
    fn nothing_inside_or_after_a_quoted_scalar_is_an_indicator() {
        for text in [
            "a: \"q\\\", &y\"\n",
            "a: 'it''s, &y'\n",
            "a: \"x\" &z\n",
            "a: \"x\n  y\" &z\n",
            "a: 'x\n  y' &z\n",
        ] {
            assert_eq!(indicator(text), None, "{text}");
        }
        for text in [
            "a: 'x'\nb: &y 1\n",
            "a: ''\nb: &y 1\n",
            "a: [x\"y, &z w]\n",
            "a: [x'y, &z w]\n",
        ] {
            assert_eq!(indicator(text), Some("a YAML anchor or alias"), "{text}");
        }
    }

    /// A '#' starts a comment at a node's start (a line's start, after a flow
    /// ',' as libyaml reads it) or after a space, and the comment is not read;
    /// a '#' inside a word is text, and what follows it is read.
    #[test]
    fn a_hash_is_a_comment_only_at_a_nodes_start_or_after_a_space() {
        for text in ["a: 1 # see, &x\n", "# a, &b\n", "a: [1,#c, &x\n  2]\n"] {
            assert_eq!(indicator(text), None, "{text}");
        }
        assert_eq!(
            indicator("a: [x#y, &z w]\n"),
            Some("a YAML anchor or alias")
        );
    }

    /// Each indicator counts only where YAML reads it as one: a directive's
    /// '%' at a line's start, an explicit key's '?' at a node's start before a
    /// space, a tab or the line's end, and a merge key's '<<' at a node's
    /// start. The same characters inside a plain scalar (`50%`, `what? yes`,
    /// `?x`, `x<<`, `<b`, `-&x`, `x:&y`) are text.
    #[test]
    fn an_indicator_counts_only_where_yaml_reads_one() {
        for text in [
            "a: 50%\n",
            "a: what? yes\n",
            "a: ?x\n",
            "a: {x<<: 1}\n",
            "a: {x<y: 1}\n",
            "<b: 1\n",
            "a: -&x\n",
            "a: x:&y\n",
        ] {
            assert_eq!(indicator(text), None, "{text}");
        }
        assert_eq!(indicator("%YAML 1.2\n"), Some("a YAML directive"));
        assert_eq!(indicator("?\tb: 1\n"), Some("a YAML explicit key"));
        assert_eq!(indicator("? b\n: 1\n"), Some("a YAML explicit key"));
        assert_eq!(indicator("<<: {a: 1}\n"), Some("a YAML merge key"));
        assert_eq!(indicator("- &x a\n"), Some("a YAML anchor or alias"));
    }

    /// An environment that does not start with the template's two keys is
    /// refused for that, before its other keys are read.
    #[test]
    fn an_environment_without_the_templates_first_keys_is_refused_as_such() {
        let c = RENDERED_COMPOSE;
        let runtime = "      ZENOH_RUNTIME: \"(rx: (worker_threads: 8))\"\n";
        assert!(c.contains(runtime));
        let e = compose_mounts(&c.replace(runtime, "")).unwrap_err();
        assert!(e.contains("its environment sets"), "{e}");
    }

    /// A service whose name is not the template's form is a key the
    /// template does not write.
    #[test]
    fn a_service_not_named_as_the_template_names_it_is_refused() {
        let c = RENDERED_COMPOSE;
        let name = "  zagros-zenoh-router:\n";
        assert_eq!(c.matches(name).count(), 1);
        let e = compose_mounts(&c.replace(name, "  zagros-zenoh-routr:\n")).unwrap_err();
        assert!(
            e.contains(
                "its services sets zagros-zenoh-routr, which the role's template does not write"
            ),
            "{e}"
        );
    }

    /// A list shorter than the template's is refused; a conditional item the
    /// template writes last may be left out.
    #[test]
    fn a_short_list_is_refused_and_a_last_conditional_item_may_be_absent() {
        let c = RENDERED_COMPOSE;
        let test =
            "test: [\"CMD\", \"wget\", \"-qO-\", \"http://127.0.0.1:8000/@/local/router/config\"]";
        assert!(c.contains(test));
        let e =
            compose_mounts(&c.replace(test, "test: [\"CMD\", \"wget\", \"-qO-\"]")).unwrap_err();
        assert!(
            e.contains("healthcheck.test has 3 items, fewer than"),
            "{e}"
        );
        let s =
            compose_template_shape("a:\n  - \"x\"\n{% if c %}\n  - \"y\"\n{% endif %}\n").unwrap();
        let check = |text: &str| {
            let v: serde_yaml::Value = serde_yaml::from_str(text).unwrap();
            shape_matches(&s, &v, "", &mut Bound::new())
        };
        assert_eq!(check("a: [x]\n"), Ok(()));
        assert_eq!(check("a: [x, y]\n"), Ok(()));
        assert!(check("a: []\n").unwrap_err().contains("fewer than"));
    }

    /// A file that leaves out a key the template fills names it in the
    /// template's form.
    #[test]
    fn a_missing_templated_key_is_named_in_the_templates_form() {
        let v: serde_yaml::Value = serde_yaml::from_str("services: {}\n").unwrap();
        let e = compose_shape(&v).unwrap_err();
        assert!(
            e.contains("its services does not set {{ zenoh_stack }}-router"),
            "{e}"
        );
    }

    /// A group's variables are read from its .yml and .yaml files, and from
    /// no other file in its folder.
    #[test]
    fn group_vars_are_read_from_yml_and_yaml_files_only() {
        let r = checkout(&[INV, ("ops/ansible/group_vars/core_router/zenoh.yaml", GV.1)]);
        assert_eq!(
            find(r.path(), "xab_core").unwrap().unwrap().group,
            "core_router"
        );
        let r = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.json",
                "{\"zenoh_router_image\": \"x\", \"site_id\": \"zagros\"}\n",
            ),
        ]);
        assert_eq!(find(r.path(), "xab_core").unwrap(), None);
    }

    /// A fleet pin that names no deploy play is deployed by
    /// <ledger_component>-deploy.yml.
    #[test]
    fn the_deploy_play_is_found_by_the_pins_ledger_component() {
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/pins/fleet-pins.yaml",
                "components:\n  router:\n    var: zenoh_router_image\n    ledger_component: zenoh\n",
            ),
        ]);
        assert_eq!(
            find(r.path(), "xab_core").unwrap().unwrap().play,
            "zenoh-deploy.yml"
        );
    }

    /// Only peering-*.ini files give the peering core's address: a backup
    /// beside them that names another role group's address is not read.
    #[test]
    fn only_peering_ini_files_give_the_peering_cores_address() {
        let r = checkout(&[
            ("ops/ansible/inventory/core-router.ini", "[core_router]\nzagros-core ansible_host=192.0.2.10\n[spare_router]\nspare ansible_host=192.0.2.11\n"),
            GV,
            ("ops/ansible/group_vars/spare_router.yml", "zenoh_router_image: y\nsite_id: spare\n"),
            ("ops/ansible/inventory/peering-xab_edge.ini", "[xab_core]\nzagros-core-xab ansible_host=192.0.2.10\n"),
            ("ops/ansible/inventory/peering-xab_edge.ini.bak", "[xab_core]\nzagros-core-xab ansible_host=192.0.2.11\n"),
        ]);
        assert_eq!(
            find(r.path(), "xab_core").unwrap().unwrap().group,
            "core_router"
        );
    }

    /// A group listed in two site inventories is one candidate, not two.
    #[test]
    fn a_group_listed_in_two_inventories_is_one_candidate() {
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/inventory/mgmt.ini",
                "[core_router]\nzagros-core ansible_host=192.0.2.10\n",
            ),
        ]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        assert_eq!(
            (c.group.as_str(), c.inventory.as_str()),
            ("core_router", "inventory/core-router.ini")
        );
    }

    /// A site_id that is not a plain name (letters, digits, '.', '_', '-')
    /// gives no site_id, and the core is refused.
    #[test]
    fn a_site_id_that_is_not_a_plain_name_is_refused() {
        let r = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.yml",
                "zenoh_router_image: x\nsite_id: \"zag ros\"\n",
            ),
        ]);
        let e = find(r.path(), "xab_core").unwrap_err();
        assert!(e.contains("nothing gives its site_id"), "{e}");
    }

    /// A value that is empty, templated or holds a quote is not a plain
    /// value, from the machine's variables or the group's own files; nor is
    /// one holding a Jinja statement or comment, whitespace, a control
    /// character or '='.
    #[test]
    fn a_value_that_is_not_plain_is_refused_with_its_reason() {
        let r = checkout(&[
            INV,
            GV,
            (
                "ops/ansible/group_vars/core_router/mode.yml",
                "zenoh_mode: \"{{ x }}\"\nzenoh_note: \"a'b\"\n",
            ),
        ]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        for (v, why) in [
            ("", "is not a plain value"),
            ("{{x}}", "is not a plain value"),
            ("a'b", "is not a plain value"),
            ("{%x%}", "Jinja statement or comment"),
            ("{#x#}", "Jinja statement or comment"),
            ("a b", "holds whitespace"),
            ("a\u{7}b", "holds whitespace"),
            ("a=b", "holds whitespace"),
        ] {
            let mut m = serde_json::Map::new();
            m.insert("zenoh_mode".into(), serde_json::json!(v));
            let e = c.value_in(r.path(), &m, "zenoh_mode").expect_err(v);
            assert!(e.contains(why), "{v:?}: {e}");
        }
        for k in ["zenoh_mode", "zenoh_note"] {
            let e = c.role_value(r.path(), k).expect_err(k);
            assert!(e.contains("is not a plain value"), "{k}: {e}");
        }
    }

    /// When a machine's variables cannot be read, the group's own value
    /// decides its mode, and the mode says why.
    #[test]
    fn a_machine_whose_variables_cannot_be_read_takes_the_groups_mode() {
        let r = checkout(&[
            INV,
            (
                "ops/ansible/group_vars/core_router/zenoh.yml",
                "zenoh_router_image: x\nsite_id: zagros\nzenoh_identity_model: per-uuid-slot-pool\n",
            ),
        ]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        set_test_inventory_list(Some(
            serde_json::json!({"core_router": {"hosts": ["zagros-core"]}}),
        ));
        set_test_host_vars(Some(Err("unreachable".into())));
        let (slot_pool, note) = c.mode(r.path());
        set_test_host_vars(None);
        set_test_inventory_list(None);
        assert!(slot_pool);
        assert!(note.unwrap().contains("unreachable"));
    }

    /// A list element that is empty, templated or holds a quote is not
    /// guessed: the list is refused.
    #[test]
    fn a_list_element_that_is_not_plain_is_refused() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        set_test_inventory_list(Some(
            serde_json::json!({"core_router": {"hosts": ["zagros-core"]}}),
        ));
        let mut got = Vec::new();
        for bad in ["{{x}}", "", "a'b"] {
            let mut m = serde_json::Map::new();
            m.insert("zenoh_names".into(), serde_json::json!(["a", bad]));
            set_test_host_vars(Some(Ok(m)));
            got.push(c.resolved_list(r.path(), "zenoh_names"));
        }
        let mut m = serde_json::Map::new();
        m.insert("zenoh_names".into(), serde_json::json!(["a", "b"]));
        set_test_host_vars(Some(Ok(m)));
        let ok = c.resolved_list(r.path(), "zenoh_names");
        set_test_host_vars(None);
        set_test_inventory_list(None);
        for e in got {
            let e = e.unwrap_err();
            assert!(e.contains("which is not a plain path"), "{e}");
        }
        assert_eq!(ok, Ok(vec!["a".to_string(), "b".to_string()]));
    }

    #[test]
    fn the_route_names_the_play_group_inventory_and_site() {
        let r = checkout(&[INV, GV]);
        let c = find(r.path(), "xab_core").unwrap().unwrap();
        assert_eq!(
            c.route(),
            "the goat-zenoh role's play zenoh-deploy.yml on [core_router] in inventory/core-router.ini (site_id zagros)"
        );
    }

    /// With an agreed CN the fragment does not name, the refusal says so: a
    /// fragment naming another partner subject is not "several", and one
    /// naming no subject says it names none.
    #[test]
    fn a_fragment_without_the_agreed_cn_is_refused_for_that() {
        let edge = "fed.xab.xaa.01";
        let other = "##ACL-ORG-REGION subjects\n  { id: \"a\", cert_common_names: [\"fed.xac.xaa.01\"] },\n  { id: \"b\", cert_common_names: [\"fed.xaa.xab.republisher.01\"] },\n";
        let e = fragment_cn(other, Some(edge)).unwrap_err();
        assert!(
            e.contains("names no subject with the CN the agreement gives the partner's edge (fed.xab.xaa.01)"),
            "{e}"
        );
        let e = fragment_cn("no subjects", Some(edge)).unwrap_err();
        assert!(e.contains("names no partner subject CN"), "{e}");
    }

    /// A rule with no key expressions grants nothing, and a republisher CN
    /// the role cannot render unchanged is refused.
    #[test]
    fn an_empty_rule_grants_nothing_and_an_unrenderable_republisher_cn_is_refused() {
        let empty = "##ACL-ORG-REGION write-rules\n  { id: \"fed-r-xab\", key_exprs: [] },\n";
        assert_eq!(
            fragment_entry(empty, "xab", "fed.xab.xaa.01").unwrap(),
            Entry::cn("fed.xab.xaa.01")
        );
        let frag = include_str!("../../tests/fixtures/backout-role-core/org-admitted.json5");
        let bad = frag.replace("fed.xaa.xab.republisher.01", "fed_xaa.xab.republisher.01");
        assert_ne!(bad, frag);
        let e = fragment_entry(&bad, "xab", "fed.xab.xaa.01").unwrap_err();
        assert!(
            e.contains("fed-rp-xab names the CN \"fed_xaa.xab.republisher.01\""),
            "{e}"
        );
    }

    /// The list's value, or an entry in it, that admission cannot read is
    /// refused with what it is: a plain scalar, an entry that is not a
    /// mapping, an entry with no sovereign.
    #[test]
    fn a_list_or_entry_admission_cannot_read_is_refused_with_what_it_is() {
        for (body, why) in [
            (
                "zenoh_sovereign_peerings: none\n",
                "sets zenoh_sovereign_peerings to not a list",
            ),
            (
                "zenoh_sovereign_peerings:\n- xac\n",
                "entry 1 of zenoh_sovereign_peerings is not a mapping of sovereign and cn",
            ),
            (
                "zenoh_sovereign_peerings:\n- cn: fed.xac.zagros.01\n",
                "entry 1 of zenoh_sovereign_peerings has no literal sovereign",
            ),
            (
                "# partners\n{zenoh_mode: 1, zenoh_sovereign_peerings: []}\n",
                "its top level is flow style",
            ),
        ] {
            let r = checkout(&[
                INV,
                GV,
                ("ops/ansible/group_vars/core_router/peerings.yml", body),
            ]);
            let e = merge_peerings(
                r.path(),
                "core_router",
                "xab",
                &Entry::cn("fed.xab.zagros.01"),
            )
            .expect_err(body);
            assert!(e.contains(why) && e.contains("GB-237"), "{body}: {e}");
        }
    }

    /// A peerings.yml without the list gets it after its last line, on a
    /// line of its own and with no blank line before it.
    #[test]
    fn the_list_is_added_on_the_line_after_the_files_last() {
        let list = "zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed.xab.zagros.01\n";
        for (body, want) in [
            (
                "zenoh_peering_note: kept\n",
                format!("zenoh_peering_note: kept\n{list}"),
            ),
            (
                "zenoh_peering_note: kept",
                format!("zenoh_peering_note: kept\n{list}"),
            ),
            ("", list.to_string()),
        ] {
            let r = checkout(&[
                INV,
                GV,
                ("ops/ansible/group_vars/core_router/peerings.yml", body),
            ]);
            let text = merge_peerings(
                r.path(),
                "core_router",
                "xab",
                &Entry::cn("fed.xab.zagros.01"),
            )
            .unwrap();
            assert_eq!(text, want, "{body:?}");
        }
    }
}
