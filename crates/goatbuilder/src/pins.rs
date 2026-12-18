//! `pins`: ONE resolution pass with TWO renderings — the verb that replaces
//! ops/pins/generate-pins.py behind the parity gate (byte-identical pins.yml
//! and intent.json, goatbuilder-conformance.md §The parity gate).
//!
//!   1. `ops/ansible/group_vars/<member>/pins.yml` for every member host-group
//!      of every goatnet listed in ops/pins/fleet-pins.yaml (plus the lite
//!      sidecar ops/pins/lite-pins.yaml, ADR 1213 — merged at load).
//!   2. `ops/consistency/intent/<goatnet>/intent.json` — IntentV1, the typed
//!      intent artifact (docs/design/consistency-foundation.md §3, ADR 1110 D1).
//!
//! The resolution semantics are the Python package's
//! (ops/consistency/python/goat_consistency/: resolve.py, intent.py,
//! signing.py), ported function for function and held to the same outputs
//! by ops/goatbuilder/parity-pins.sh. Two precedences live here and nowhere
//! else in this binary:
//!
//!   pins  — member deviation -> goatnet deviation -> fleet value
//!   vars  — member group_vars -> group_vars/all.yml -> role default
//!
//! Modes: (default) rewrite every listed member's pins.yml and every listed
//! goatnet's intent.json; `--check` validate, regenerate, and refuse (exit 1)
//! on any difference, on an intent whose detached offline-CA signature is
//! missing or does not verify (CF-5), and on a governed pin defined outside
//! pins.yml. The unmigrated tail (ops/pins/unmigrated-pins.txt) may only
//! shrink; its baseline is declared in that file.
//!
//! Exit codes: 0 ok, 1 drift/violation, 2 usage or schema error — the
//! script's, which are also this binary's (C10).

use crate::runner::Cmd;
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

use anyhow::Result;
use serde_json::{json, Map, Value};

use crate::{Check, Report, EXIT_REFUSED};

// The pin table's text-in part lives in the library target, so the fuzz crate
// links it (src/pins_table.rs).
use goatbuilder::pins_table::{die, get, members_of, obj, parse_yaml, table_from_values};
pub use goatbuilder::pins_table::{
    image_registry_of, opted_out, py_str, registry_for, registry_host, registry_is_loopback,
    served_from, yaml_to_json, Placement, Table, LITE_BASENAME,
};

// The release pin and signer checks, text in, live in the library target, so
// the fuzz crate links them (src/release_pin.rs).
pub use goatbuilder::release_pin::{is_digest, is_release_ref, is_release_signer};
pub(crate) use goatbuilder::release_pin::{pin_repository_is_signers, signer_repository};
// The intent artifact as text, its canonical form, hash, read and render,
// lives in the library target, so the fuzz crate links it (src/intent.rs).
pub use goatbuilder::intent::{
    canonical_json, parse_committed, render_intent, self_consistent, sha256_of,
};

mod caps;
mod edit;
mod render;
mod resolve;
mod sign;
mod validate;
mod verify;

pub use caps::*;
pub use edit::*;
pub use render::*;
pub use resolve::*;
pub use sign::*;
pub use validate::*;
pub use verify::*;

pub const GENERATED_BASENAME: &str = "pins.yml";
const INTENT_FORMAT: &str = "goat-intent-v1";
const TTL_SECONDS: i64 = 2_592_000;
const ARTIFACT_TYPES: [&str; 7] = [
    "image",
    "config",
    "acl",
    "data",
    "cert",
    "forward-only",
    "release",
];
/// The architectures a `release` component names a file for.
const RELEASE_ARCHES: [&str; 2] = ["amd64", "arm64"];
/// The keys of a `release:` declaration.
const RELEASE_KEYS: [&str; 5] = ["bundle", "checksums", "files", "play", "signer"];
/// The signature formats of `release.bundle`; the first is the default.
const RELEASE_BUNDLES: [&str; 3] = ["cosign", "sigstore", "attestation"];
const DEFAULT_ARTIFACT_TYPE: &str = "image";
const TRUTHY: [&str; 3] = ["true", "yes", "on"];
const FALSY: [&str; 3] = ["false", "no", "off"];

pub const SIGNER_HINT: &str = "re-sign with ops/enrollment/cmd/intent-sign (cd ops/enrollment && GOFIPS140=v1.0.0-c2097c7c go run ./cmd/intent-sign --intent <path> --root-key <ca.key.age> --age-identity <keys.txt>) and commit intent.json and intent.json.sig together";

// --- where things are (paths.py) ------------------------------------------------

pub struct Paths {
    pub repo: PathBuf,
}

impl Paths {
    pub fn new(repo: &Path) -> Self {
        Paths {
            repo: repo.to_path_buf(),
        }
    }
    pub fn table(&self) -> PathBuf {
        self.repo.join("ops/pins/fleet-pins.yaml")
    }
    /// The lite sidecar (ADR 1213): goatnet rows + deviations only, merged at load.
    pub fn lite_table(&self) -> PathBuf {
        self.repo.join("ops/pins/lite-pins.yaml")
    }
    pub fn caps(&self) -> PathBuf {
        self.repo.join("ops/pins/parity-capabilities.yaml")
    }
    /// The capabilities file and the extensions a deployment supplies beside it
    /// (`ops/pins/parity-capabilities.d/*.yaml`), in merge order (resolve.py `caps_files`).
    pub fn caps_files(&self) -> Vec<PathBuf> {
        let mut files = vec![self.caps()];
        if let Ok(rd) = std::fs::read_dir(self.repo.join("ops/pins/parity-capabilities.d")) {
            let mut ext: Vec<PathBuf> = rd
                .filter_map(|e| e.ok().map(|e| e.path()))
                .filter(|p| {
                    let name = p
                        .file_name()
                        .map(|n| n.to_string_lossy().into_owned())
                        .unwrap_or_default();
                    !name.starts_with('.') && name.ends_with(".yaml")
                })
                .collect();
            ext.sort();
            files.extend(ext);
        }
        files
    }
    pub fn allowlist(&self) -> PathBuf {
        self.repo.join("ops/pins/unmigrated-pins.txt")
    }
    pub fn group_vars(&self) -> PathBuf {
        self.repo.join("ops/ansible/group_vars")
    }
    pub fn roles(&self) -> PathBuf {
        self.repo.join("ops/ansible/roles")
    }
    pub fn intent_schema(&self) -> PathBuf {
        self.repo
            .join("ops/consistency/schema/intent-v1.schema.json")
    }
    pub fn pubkey_dir(&self) -> PathBuf {
        self.repo.join("ops/enrollment/public-keys")
    }
    pub fn intent_path(&self, goatnet: &str) -> PathBuf {
        self.repo
            .join("ops/consistency/intent")
            .join(goatnet)
            .join("intent.json")
    }
    pub fn rel(&self, p: &Path) -> String {
        p.strip_prefix(&self.repo)
            .unwrap_or(p)
            .display()
            .to_string()
    }
}

// --- YAML as the Python package sees it ----------------------------------------

pub fn read_yaml(path: &Path) -> Result<Value> {
    let text = std::fs::read_to_string(path).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-254",
            format!("{}: {e}", path.display()),
        ))
    })?;
    // The file was read; what it holds does not parse (GB-329, not GB-254).
    parse_yaml(&text).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-329",
            format!("{}: {e}", path.display()),
        ))
    })
}

/// Python truthiness for the values the package tests with `or` / `if`.
fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().map(|f| f != 0.0).unwrap_or(true),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// `" ".join(str(text or "").split())`.
pub fn one_line(v: Option<&Value>) -> String {
    let s = if truthy(v) {
        py_str(v.unwrap())
    } else {
        String::new()
    };
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn s_of(v: Option<&Value>) -> String {
    v.map(py_str).unwrap_or_default()
}

// --- the pin table (resolve.py) ------------------------------------------------

/// The sidecar beside a fleet table — beside a scratch copy too, so a parity run
/// on a copied tree reads ITS copy, never the checkout's.
pub fn lite_table_for(path: &Path) -> PathBuf {
    path.parent()
        .map(|d| d.join(LITE_BASENAME))
        .unwrap_or_else(|| PathBuf::from(LITE_BASENAME))
}

pub fn load_table(path: &Path) -> Result<Table> {
    let lite = lite_table_for(path);
    // A missing sidecar is an empty one. It is read after the fleet table's
    // shape is checked, so a fleet table error is reported first.
    table_from_values(read_yaml(path)?, || {
        if lite.is_file() {
            read_yaml(&lite).map(Some)
        } else {
            Ok(None)
        }
    })
}

pub fn run(repo: &Path, check: bool) -> Result<Report> {
    let p = Paths::new(repo);
    let mut rows: Vec<Check> = Vec::new();
    let mut failed = false;
    let fail = |rows: &mut Vec<Check>, s: String| {
        rows.push(Check {
            name: "pins".into(),
            ok: false,
            detail: s,
            fix: None,
        })
    };
    let note = |rows: &mut Vec<Check>, s: String| {
        rows.push(Check {
            name: "pins".into(),
            ok: true,
            detail: s,
            fix: None,
        })
    };

    let mut t = load_table(&p.table())?;
    t.placement = crate::targets::placement(repo)?;
    let member_of = validate(&p, &t)?;
    for w in redundant_member_deviations(&t, &member_of) {
        note(&mut rows, w);
    }
    let mut sorted: Vec<&(String, String)> = member_of.iter().collect();
    sorted.sort();
    for (member, goatnet) in sorted {
        let text = render_pins(member, goatnet, &t);
        let path = p.group_vars().join(member).join(GENERATED_BASENAME);
        let relpath = p.rel(&path);
        if check {
            let current = std::fs::read_to_string(&path).unwrap_or_default();
            if current != text {
                failed = true;
                fail(
                    &mut rows,
                    format!("FAIL: {relpath} is out of date with ops/pins/fleet-pins.yaml"),
                );
                for l in unified_diff(
                    &current,
                    &text,
                    &format!("{relpath} (committed)"),
                    &format!("{relpath} (rendered)"),
                ) {
                    note(&mut rows, format!("  {l}"));
                }
            }
        } else {
            std::fs::write(&path, &text).map_err(|e| {
                anyhow::Error::from(goat_errors::coded(
                    "GB-254",
                    format!("{}: {e}", path.display()),
                ))
            })?;
            note(&mut rows, format!("wrote {relpath}"));
        }
    }

    let caps = load_caps(&p)?;
    let (allow, allow_len, baseline) = load_allowlist(&p)?;
    let outside = scan_outside_pins(&p, &member_of)?;
    let mut goatnets: Vec<&String> = t.goatnets.keys().collect();
    goatnets.sort();
    for goatnet in &goatnets {
        let path = p.intent_path(goatnet);
        let rp = p.rel(&path);
        let committed = read_committed(&path);
        let body = build_body(&p, goatnet, &t, &caps, &member_of, &allow, &outside)?;
        let (text, doc) = render_intent(&body, &committed, None);
        validate_schema(&p, &doc, &format!("rendered intent for '{goatnet}'"))?;
        if check {
            if !committed.is_empty() {
                validate_schema(&p, &committed, &format!("committed {rp}"))?;
                let (stated, actual) = self_consistent(&committed);
                if stated != actual {
                    failed = true;
                    fail(&mut rows, format!("FAIL: {rp} carries content_hash {stated} but its body hashes to {actual} — the file was hand-edited."));
                }
                let v = verify_file(&p, &path, &committed);
                if v.state != "verified" {
                    failed = true;
                    fail(&mut rows, format!("FAIL: {}", v.detail));
                }
            }
            let current = std::fs::read_to_string(&path).unwrap_or_default();
            if current != text {
                failed = true;
                fail(
                    &mut rows,
                    format!("FAIL: {rp} is out of date with the tree."),
                );
                for l in unified_diff(
                    &current,
                    &text,
                    &format!("{rp} (committed)"),
                    &format!("{rp} (rendered)"),
                ) {
                    note(&mut rows, format!("  {l}"));
                }
            }
        } else {
            if let Some(d) = path.parent() {
                std::fs::create_dir_all(d).map_err(|e| {
                    goat_errors::coded(
                        "GB-254",
                        format!("{}: {e}", std::path::Path::new(&(d)).display()),
                    )
                })?;
            }
            let current = std::fs::read_to_string(&path).unwrap_or_default();
            std::fs::write(&path, &text).map_err(|e| {
                anyhow::Error::from(goat_errors::coded(
                    "GB-254",
                    format!("{}: {e}", path.display()),
                ))
            })?;
            note(
                &mut rows,
                format!(
                    "wrote {rp} (serial {}, {})",
                    doc["serial"],
                    doc["content_hash"].as_str().unwrap_or("")
                ),
            );
            if current != text {
                note(
                    &mut rows,
                    format!(
                        "      body changed — the committed signature is now STALE; {SIGNER_HINT}"
                    ),
                );
            }
        }
    }

    if !check {
        return Ok(Report::new("pins", rows, EXIT_REFUSED));
    }

    for (member, key, path) in &outside {
        let row = format!("{member}:{key}");
        let goatnet = member_of
            .iter()
            .find(|(m, _)| m == member)
            .map(|(_, g)| g.as_str())
            .unwrap_or("");
        if governed_vars_for(&t.components, goatnet).contains(key) {
            failed = true;
            fail(&mut rows, format!("FAIL: {path} defines {key} ({member}), which is GOVERNED by ops/pins/fleet-pins.yaml."));
            note(&mut rows, "      vars.yml sorts after pins.yml, so this hand pin silently shadows the generated one. Delete it.".into());
        } else if !allow.contains(&row) {
            failed = true;
            fail(
                &mut rows,
                format!("FAIL: {path} defines {key} ({member}) outside the generated pins.yml."),
            );
            note(&mut rows, format!("      Migrate it into ops/pins/fleet-pins.yaml, or add '{row}' to ops/pins/unmigrated-pins.txt"));
            note(
                &mut rows,
                "      and raise its `# baseline:` line (a visible, reviewable regression).".into(),
            );
        }
    }
    let baseline = match baseline {
        Some(b) => b,
        None => {
            failed = true;
            fail(&mut rows, "FAIL: ops/pins/unmigrated-pins.txt declares no `# baseline: <n>` line — the shrink-only ratchet has no number to hold.".into());
            0
        }
    };
    if allow_len > baseline {
        failed = true;
        fail(&mut rows, format!("FAIL: ops/pins/unmigrated-pins.txt has {allow_len} rows; baseline is {baseline} (it may only shrink)."));
    }
    let present: BTreeSet<String> = outside.iter().map(|(m, k, _)| format!("{m}:{k}")).collect();
    let stale: Vec<&String> = allow.iter().filter(|r| !present.contains(*r)).collect();
    if !stale.is_empty() {
        failed = true;
        fail(
            &mut rows,
            format!(
                "FAIL: ops/pins/unmigrated-pins.txt lists rows that no longer exist: {}",
                stale
                    .iter()
                    .map(|s| s.as_str())
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        );
        note(&mut rows, "      Delete them and lower the `# baseline:` line — the ratchet only pays off if it tightens.".into());
    }
    if failed {
        note(&mut rows, String::new());
        note(&mut rows, "Canon: docs/design/environment-parity.md §3. Regenerate with `goatbuilder pins` or `python3 ops/pins/generate-pins.py` (both avenues, ADR 1201).".into());
        let mut r = Report::new("pins", rows, EXIT_REFUSED);
        r.ok = false;
        r.exit = EXIT_REFUSED;
        return Ok(r);
    }
    note(&mut rows, format!("ok: fleet pins — {} component(s) across {} member group(s); {allow_len}/{baseline} unmigrated pins allowlisted (shrinking); intent current for {}.", t.components.len(), member_of.len(), goatnets.iter().map(|s| s.as_str()).collect::<Vec<_>>().join(", ")));
    Ok(Report::new("pins", rows, EXIT_REFUSED))
}

/// One goatnet's part of `pins --check`, as deploy runs it before any host: its
/// members' pins.yml are what the table renders, and its committed intent is
/// there, its content_hash is its body's, its detached signature verifies, and
/// it is what the tree renders. No network. Each reason is in the words of `generate-pins.py --check --goatnet`,
/// the script avenue's half.
pub fn check_goatnet(repo: &Path, goatnet: &str) -> GoatnetCheck {
    let mut c = GoatnetCheck::default();
    if let Err(e) = check_goatnet_into(repo, goatnet, &mut c) {
        c.why.push(format!("{e:#}"));
    }
    c
}

/// What [`check_goatnet`] found.
#[derive(Default)]
pub struct GoatnetCheck {
    /// Why the intent does not verify; empty when it does.
    pub why: Vec<String>,
    /// What verified.
    pub detail: String,
    /// The command it started.
    pub ran: Option<String>,
}

fn check_goatnet_into(repo: &Path, goatnet: &str, c: &mut GoatnetCheck) -> Result<()> {
    let p = Paths::new(repo);
    let mut t = load_table(&p.table())?;
    t.placement = crate::targets::placement(repo)?;
    let member_of = validate(&p, &t)?;
    if !t.goatnets.contains_key(goatnet) {
        return Err(goat_errors::coded("GB-002", format!("unknown goatnet {goatnet:?}")).into());
    }
    let mut members: Vec<&String> = member_of
        .iter()
        .filter(|(_, g)| g == goatnet)
        .map(|(m, _)| m)
        .collect();
    members.sort();
    for m in members {
        let path = p.group_vars().join(m).join(GENERATED_BASENAME);
        if std::fs::read_to_string(&path).unwrap_or_default() != render_pins(m, goatnet, &t) {
            c.why.push(format!(
                "{} is out of date with ops/pins/fleet-pins.yaml",
                p.rel(&path)
            ));
        }
    }
    let path = p.intent_path(goatnet);
    let rp = p.rel(&path);
    let committed = read_committed(&path);
    if committed.is_empty() {
        c.why.push(format!(
            "{rp} is not there, or is not a JSON object: goatnet {goatnet} has no signed intent"
        ));
        return Ok(());
    }
    let (stated, actual) = self_consistent(&committed);
    if stated != actual {
        c.why.push(format!("{rp} carries content_hash {stated} but its body hashes to {actual} — the file was hand-edited."));
    }
    let v = verify_file(&p, &path, &committed);
    c.ran = v.ran;
    if v.state == "verified" {
        c.detail = v.detail;
    } else {
        c.why.push(v.detail);
    }
    validate_schema(&p, &committed, &format!("committed {rp}"))?;
    let caps = load_caps(&p)?;
    let (allow, _, _) = load_allowlist(&p)?;
    let outside = scan_outside_pins(&p, &member_of)?;
    let body = build_body(&p, goatnet, &t, &caps, &member_of, &allow, &outside)?;
    let (text, _) = render_intent(&body, &committed, None);
    if std::fs::read_to_string(&path).unwrap_or_default() != text {
        c.why.push(format!("{rp} is out of date with the tree."));
    }
    Ok(())
}

/// Render everything without writing: what `release` and `fastlane` call to
/// regenerate pins and intents as a typed step.
pub fn render_all(repo: &Path) -> Result<Rendered> {
    let p = Paths::new(repo);
    let mut t = load_table(&p.table())?;
    t.placement = crate::targets::placement(repo)?;
    let member_of = validate(&p, &t)?;
    let caps = load_caps(&p)?;
    let (allow, _, _) = load_allowlist(&p)?;
    let outside = scan_outside_pins(&p, &member_of)?;
    let mut sorted: Vec<&(String, String)> = member_of.iter().collect();
    sorted.sort();
    let pins = sorted
        .iter()
        .map(|(m, g)| {
            (
                m.clone(),
                p.group_vars().join(m).join(GENERATED_BASENAME),
                render_pins(m, g, &t),
            )
        })
        .collect();
    let mut goatnets: Vec<&String> = t.goatnets.keys().collect();
    goatnets.sort();
    let mut intents = Vec::new();
    for g in goatnets {
        let path = p.intent_path(g);
        let committed = read_committed(&path);
        let body = build_body(&p, g, &t, &caps, &member_of, &allow, &outside)?;
        let (text, doc) = render_intent(&body, &committed, None);
        let changed = std::fs::read_to_string(&path).unwrap_or_default() != text;
        intents.push((g.clone(), path, text, doc, changed));
    }
    Ok(Rendered { pins, intents })
}

#[cfg(test)]
mod tests {
    use super::*;
    use goatbuilder::intent::content_hash;

    pub(super) fn over_table(devs: Value, fleet: Value) -> (Table, Vec<(String, String)>) {
        let goatnets =
            serde_json::json!({"zagros": {"members": ["zagros_a_hosts", "zagros_b_hosts"]}});
        let comps =
            serde_json::json!({"app": {"var": "app_image", "fleet": fleet, "deviations": devs}});
        let t = Table {
            goatnets: goatnets.as_object().unwrap().clone(),
            components: comps.as_object().unwrap().clone(),
            lite: BTreeSet::new(),
            placement: Placement::default(),
        };
        let m = vec![
            ("zagros_a_hosts".to_string(), "zagros".to_string()),
            ("zagros_b_hosts".to_string(), "zagros".to_string()),
        ];
        (t, m)
    }

    fn over_refusal(devs: Value, fleet: Value) -> Option<String> {
        let (t, m) = over_table(devs, fleet);
        check_member_over(&t, &m).err().map(|e| format!("{e:#}"))
    }

    pub(super) const OLD: &str = "ghcr.io/example/app@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const FIX: &str = "ghcr.io/example/app@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    const PIN: &str = "ghcr.io/example/app@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";

    #[test]
    fn a_member_deviation_written_over_an_older_goatnet_value_is_refused_gb357() {
        let msg = over_refusal(serde_json::json!({"zagros": {"value": FIX, "reason": "hotfix"}, "zagros_b_hosts": {"value": PIN, "over": OLD, "reason": "r"}}), Value::String(OLD.into())).unwrap();
        assert!(
            msg.starts_with("GB-357") && msg.contains(&format!("over: \"{FIX}\"")),
            "{msg}"
        );
    }

    #[test]
    fn a_member_value_without_over_is_refused_gb358_with_the_line_to_paste() {
        let msg = over_refusal(
            serde_json::json!({"zagros_b_hosts": {"value": PIN, "reason": "r"}}),
            Value::String(OLD.into()),
        )
        .unwrap();
        assert!(
            msg.starts_with("GB-358") && msg.contains(&format!("over: \"{OLD}\"")),
            "{msg}"
        );
    }

    #[test]
    fn over_naming_the_current_value_absent_members_and_goatnet_deviations_pass() {
        assert!(over_refusal(serde_json::json!({"zagros": {"value": FIX, "reason": "h"}, "zagros_b_hosts": {"value": PIN, "over": FIX, "reason": "r"}}), Value::String(OLD.into())).is_none());
        assert!(over_refusal(serde_json::json!({"zagros": {"value": FIX, "reason": "h"}, "zagros_b_hosts": {"absent": true, "reason": "r"}}), Value::String(OLD.into())).is_none());
        assert!(over_refusal(serde_json::json!({"zagros_a_hosts": {"value": PIN, "over": "none", "reason": "r"}, "zagros_b_hosts": {"value": PIN, "over": "none", "reason": "r"}}), Value::Null).is_none());
    }

    #[test]
    fn over_where_it_means_nothing_is_refused_gb358() {
        let on_goatnet = over_refusal(
            serde_json::json!({"zagros": {"value": FIX, "over": OLD, "reason": "h"}}),
            Value::String(OLD.into()),
        )
        .unwrap();
        assert!(
            on_goatnet.starts_with("GB-358") && on_goatnet.contains("goatnet deviation"),
            "{on_goatnet}"
        );
        let on_absent = over_refusal(
            serde_json::json!({"zagros_b_hosts": {"absent": true, "over": OLD, "reason": "r"}}),
            Value::String(OLD.into()),
        )
        .unwrap();
        assert!(
            on_absent.starts_with("GB-358") && on_absent.contains("absent"),
            "{on_absent}"
        );
    }

    pub(super) const REL: &str = "example-org/example-tool@v1.2.0@sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";

    /// One component in a table with no goatnet: validate() reads only the component.
    pub(super) fn release_refusal(comp: Value) -> Option<String> {
        let t = Table {
            goatnets: Map::new(),
            components: json!({"tool": comp}).as_object().unwrap().clone(),
            lite: BTreeSet::new(),
            placement: Placement::default(),
        };
        validate(&Paths::new(Path::new("/nonexistent")), &t)
            .err()
            .map(coded_text)
    }

    /// "<code> <message>" of a coded refusal.
    pub(super) fn coded_text(e: anyhow::Error) -> String {
        let code = e
            .downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.clone())
            .unwrap_or_default();
        format!("{code} {e:#}")
    }

    pub(super) fn release_comp() -> Value {
        json!({"var": "tool_release", "artifact_type": "release", "fleet": REL,
               "release": {"checksums": "SHA256SUMS", "files": {"amd64": "tool-linux-amd64", "arm64": "tool-linux-arm64"}, "signer": "https://github.com/example-org/example-tool/.github/workflows/release.yml"}})
    }

    #[test]
    fn a_release_component_with_its_declaration_and_a_release_pin_passes() {
        assert_eq!(release_refusal(release_comp()), None);
        let mut one_arch = release_comp();
        one_arch["release"]["files"] = json!({"arm64": "tool-linux-arm64"});
        assert_eq!(release_refusal(one_arch), None);
        for format in ["cosign", "sigstore", "attestation"] {
            let mut named = release_comp();
            named["release"]["bundle"] = json!(format);
            assert_eq!(release_refusal(named), None);
        }
        let mut carried = release_comp();
        carried["release"]["play"] = json!("deploy/ansible/tool-deploy.yml");
        assert_eq!(release_refusal(carried), None);
        let mut unset = release_comp();
        unset["fleet"] = Value::Null;
        assert_eq!(
            release_refusal(unset),
            None,
            "fleet: null with no goatnet to resolve is not a release-pin question"
        );
        let mut slash = release_comp();
        slash["fleet"] = json!(REL.replace("@v1.2.0@", "@tool/v1.2.0@"));
        assert_eq!(
            release_refusal(slash),
            None,
            "a tag may hold a slash, as goatbuilder/v0.7.3 does"
        );
    }

    #[test]
    fn a_release_component_missing_or_misdeclaring_its_release_is_refused_gb365() {
        let case = |edit: &dyn Fn(&mut Value), want: &str| {
            let mut c = release_comp();
            edit(&mut c);
            let msg = release_refusal(c).unwrap_or_default();
            assert!(
                msg.starts_with("GB-365") && msg.contains(want),
                "{want}: {msg}"
            );
        };
        case(
            &|c| {
                c.as_object_mut().unwrap().remove("release");
            },
            "has no `release:` mapping",
        );
        case(
            &|c| c["release"] = json!("SHA256SUMS"),
            "has no `release:` mapping",
        );
        case(&|c| c["release"]["url"] = json!("x"), "unknown key 'url'");
        case(
            &|c| c["release"]["bundle"] = json!("other"),
            "`release.bundle:` must be one of cosign, sigstore, attestation",
        );
        case(
            &|c| c["release"]["bundle"] = Value::Null,
            "`release.bundle:`",
        );
        case(
            &|c| c["release"]["bundle"] = json!(["cosign"]),
            "`release.bundle:`",
        );
        case(
            &|c| c["release"]["play"] = json!("../play.yml"),
            "`release.play:` is a play's path",
        );
        case(
            &|c| c["release"]["play"] = json!("deploy/play.sh"),
            "`release.play:` is a play's path",
        );
        case(
            &|c| c["release"]["play"] = Value::Null,
            "`release.play:` is a play's path",
        );
        case(
            &|c| {
                c["release"]["play"] = json!("deploy/play.yml");
                c["deploy_playbook"] = json!("tool-deploy.yml");
            },
            "its play is in one place",
        );
        case(
            &|c| {
                c["release"].as_object_mut().unwrap().remove("checksums");
            },
            "`release.checksums:`",
        );
        case(
            &|c| c["release"]["checksums"] = json!("../SHA256SUMS"),
            "`release.checksums:`",
        );
        case(
            &|c| c["release"]["checksums"] = json!("tool.attestations.json"),
            "`release.checksums:`",
        );
        case(
            &|c| c["release"]["files"]["amd64"] = json!("tool-linux-arm64.attestations.json"),
            "`release.files.amd64:`",
        );
        case(
            &|c| c["release"]["files"] = json!({}),
            "`release.files:` must map",
        );
        case(
            &|c| c["release"]["files"]["riscv64"] = json!("tool"),
            "architecture 'riscv64'",
        );
        case(
            &|c| c["release"]["files"]["amd64"] = json!("bin/tool"),
            "`release.files.amd64:`",
        );
        case(
            &|c| c["release"]["signer"] = json!(" "),
            "`release.signer:`",
        );
        case(
            &|c| {
                c["release"]["signer"] = json!("https://github.com/example-org/example-tool/.github/workflows/release.yml@refs/tags/v1.2.0")
            },
            "with no ref",
        );
        case(
            &|c| c["release"]["signer"] = json!("example-org/example-tool"),
            "`release.signer:` is the workflow",
        );
        case(
            &|c| {
                c["fleet"] = json!("example-org/example-tool@tool//v1@sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd")
            },
            "is not a release pin",
        );
        case(
            &|c| {
                c["fleet"] = json!("ghcr.io/example-org/tool@sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd")
            },
            "is not a release pin",
        );
        case(
            &|c| {
                c["fleet"] = json!("example-org/example-tool@sha256:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd")
            },
            "is not a release pin",
        );
        case(
            &|c| c["release"]["files"]["amd64"] = json!("tool linux amd64"),
            "`release.files.amd64:`",
        );
        case(
            &|c| c["release"]["checksums"] = json!("SHA256SUMS;x"),
            "`release.checksums:`",
        );
    }

    #[test]
    fn only_a_release_component_names_a_release() {
        let mut c = release_comp();
        c["artifact_type"] = json!("image");
        c["fleet"] = json!(OLD);
        let msg = release_refusal(c).unwrap_or_default();
        assert!(
            msg.starts_with("GB-365")
                && msg.contains("declares `release:` but its artifact_type is 'image'"),
            "{msg}"
        );
    }

    #[test]
    fn canonical_json_sorts_keys_indents_two_and_ends_with_one_newline() {
        let v = json!({"b": 1, "a": {"d": [], "c": {}}, "s": "é\"\\\n"});
        assert_eq!(canonical_json(&v), "{\n  \"a\": {\n    \"c\": {},\n    \"d\": []\n  },\n  \"b\": 1,\n  \"s\": \"é\\\"\\\\\\n\"\n}\n");
    }

    #[test]
    fn content_hash_excludes_the_generation_identity() {
        let mut a = Map::new();
        a.insert("x".into(), json!(1));
        let mut b = a.clone();
        b.insert("serial".into(), json!(9));
        b.insert("generated_at".into(), json!("now"));
        b.insert("content_hash".into(), json!("sha256:0"));
        assert_eq!(content_hash(&a), content_hash(&b));
    }

    #[test]
    fn render_intent_is_a_byte_no_op_when_the_body_is_unchanged() {
        let mut body = Map::new();
        body.insert("format".into(), json!(INTENT_FORMAT));
        let (text1, doc1) = render_intent(&body, &Map::new(), Some("2026-01-01T00:00:00Z"));
        assert_eq!(doc1["serial"], json!(1));
        let (text2, doc2) = render_intent(&body, &doc1, Some("2026-02-02T00:00:00Z"));
        assert_eq!(text1, text2);
        assert_eq!(doc2["generated_at"], json!("2026-01-01T00:00:00Z"));
        let mut body2 = body.clone();
        body2.insert("x".into(), json!(1));
        let (_, doc3) = render_intent(&body2, &doc2, Some("2026-03-03T00:00:00Z"));
        assert_eq!(doc3["serial"], json!(2));
        assert_eq!(doc3["history"].as_array().map(|a| a.len()), Some(1));
        assert_eq!(doc3["history"][0]["serial"], json!(1));
    }

    #[test]
    fn the_repository_tree_renders_byte_identical_to_its_committed_pins_and_intents() {
        if !crate::config::checkout_declares_a_deployment() {
            return; // a public clone of goatcore ships no deployment
        }
        // The parity case CI runs in full (ops/goatbuilder/parity-pins.sh); here
        // the committed outputs themselves are the oracle: a tree whose pins and
        // intents are current must render to exactly those bytes.
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        if !repo.join("ops/pins/fleet-pins.yaml").is_file() {
            return;
        }
        let r = render_all(&repo).expect("render");
        for (m, path, text) in &r.pins {
            let committed = std::fs::read_to_string(path).unwrap_or_default();
            assert_eq!(
                &committed, text,
                "pins.yml for {m} differs from the committed file"
            );
        }
        for (g, _path, _text, _doc, changed) in &r.intents {
            assert!(!changed, "intent for {g} differs from the committed file");
        }
    }
}

#[cfg(test)]
mod lite_tests {
    //! The lite sidecar's merge rules (ADR 1213) — the same cases as
    //! ops/consistency/python/tests/test_lite_sidecar.py, same words.
    use super::*;
    use goatbuilder::intent::content_hash;

    const D: &str = "@sha256:0000000000000000000000000000000000000000000000000000000000000000";

    fn fleet() -> String {
        format!("goatnets:\n  zagros:\n    members: [zagros_a]\ncomponents:\n  alpha:\n    var: alpha_image\n    fleet: \"a{D}\"\n    deviations:\n      zagros:\n        value: \"a:tag\"\n        reason: rc\n  beta:\n    var: beta_image\n    fleet: \"b{D}\"\n")
    }

    fn tree(name: &str, lite: Option<&str>) -> crate::testdir::Held<PathBuf> {
        let d = crate::testdir::path(&format!("goatbuilder-lite-{name}-"));
        std::fs::create_dir_all(d.join("ops/pins")).unwrap();
        std::fs::write(d.join("ops/pins/fleet-pins.yaml"), fleet()).unwrap();
        if let Some(l) = lite {
            std::fs::write(d.join("ops/pins/lite-pins.yaml"), l).unwrap();
        }
        d
    }

    #[test]
    fn a_lite_only_checkout_loads_and_an_empty_one_is_refused() {
        let d = tree(
            "lite-only",
            Some("goatnets:\n  pasture:\n    members: [pasture_hosts]\ncomponents: {}\n"),
        );
        let empty = fleet()
            .replace(
                "goatnets:\n  zagros:\n    members: [zagros_a]\n",
                "goatnets: {}\n",
            )
            .replace(
                "    deviations:\n      zagros:\n        value: \"a:tag\"\n        reason: rc\n",
                "",
            );
        std::fs::write(d.join("ops/pins/fleet-pins.yaml"), &empty).unwrap();
        let t =
            load_table(&d.join("ops/pins/fleet-pins.yaml")).expect("a lite-only checkout loads");
        assert_eq!(
            t.goatnets.keys().cloned().collect::<Vec<_>>(),
            vec!["pasture".to_string()]
        );
        assert!(t.lite.contains("pasture"));
        std::fs::write(
            d.join("ops/pins/lite-pins.yaml"),
            "goatnets: {}\ncomponents: {}\n",
        )
        .unwrap();
        let err = match load_table(&d.join("ops/pins/fleet-pins.yaml")) {
            Ok(_) => panic!("both empty was accepted"),
            Err(e) => e.to_string(),
        };
        assert!(err.contains("no goatnet is declared"), "{err}");
        let _ = std::fs::remove_dir_all(&d);
    }

    /// The code an error carries, if it was raised with `goat_errors::coded`.
    fn code_of(e: &anyhow::Error) -> Option<String> {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.clone())
    }

    #[test]
    fn a_table_that_breaks_the_pins_schema_is_refused_with_gb_365() {
        let d = tree("schema-coded", Some("goatnets: []\ncomponents: {}\n"));
        let e = match load_table(&d.join("ops/pins/fleet-pins.yaml")) {
            Ok(_) => panic!("a sidecar whose goatnets: is a list was accepted"),
            Err(e) => e,
        };
        assert!(
            e.to_string().contains("`goatnets:` must be a mapping"),
            "{e}"
        );
        assert_eq!(code_of(&e).as_deref(), Some("GB-365"), "{e}");
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn an_unmigrated_pins_list_that_cannot_be_read_is_refused_with_gb_254_and_its_path() {
        let d = tree("allowlist-unreadable", None);
        // A directory where the list belongs: it exists, and reading it fails.
        std::fs::create_dir_all(d.join("ops/pins/unmigrated-pins.txt")).unwrap();
        let e = match load_allowlist(&Paths::new(d.as_path())) {
            Ok(_) => panic!("an unreadable unmigrated-pins list was read"),
            Err(e) => e,
        };
        assert_eq!(code_of(&e).as_deref(), Some("GB-254"), "{e}");
        assert!(
            e.to_string().contains("unmigrated-pins.txt"),
            "the refusal names the file: {e}"
        );
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn a_malformed_unmigrated_pins_row_is_refused_with_gb_365() {
        let d = tree("allowlist-malformed", None);
        std::fs::write(
            d.join("ops/pins/unmigrated-pins.txt"),
            "# baseline: 1\nno-colon-here\n",
        )
        .unwrap();
        let e = match load_allowlist(&Paths::new(d.as_path())) {
            Ok(_) => panic!("a row with no colon was accepted"),
            Err(e) => e,
        };
        assert!(
            e.to_string().contains("malformed row 'no-colon-here'"),
            "{e}"
        );
        assert_eq!(code_of(&e).as_deref(), Some("GB-365"), "{e}");
        let _ = std::fs::remove_dir_all(&d);
    }

    fn refuses(name: &str, lite: &str, needle: &str) {
        let d = tree(name, Some(lite));
        let err = match load_table(&d.join("ops/pins/fleet-pins.yaml")) {
            Ok(_) => panic!("{name}: was accepted, must be refused"),
            Err(e) => e.to_string(),
        };
        assert!(
            err.contains(needle),
            "{name}: refused, but not for the right reason: {err}"
        );
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn no_sidecar_or_an_empty_one_is_the_fleet_table_alone() {
        for (i, lite) in [
            None,
            Some("goatnets: {}\ncomponents: {}\n"),
            Some("---\n# header\ngoatnets: {}\ncomponents: {}\n"),
        ]
        .iter()
        .enumerate()
        {
            let d = tree(&format!("empty{i}"), *lite);
            let t = load_table(&d.join("ops/pins/fleet-pins.yaml")).unwrap();
            assert_eq!(t.goatnets.keys().collect::<Vec<_>>(), vec!["zagros"]);
            assert_eq!(
                deviations(&t.components["alpha"])
                    .keys()
                    .collect::<Vec<_>>(),
                vec!["zagros"]
            );
            assert!(t.lite.is_empty());
            let _ = std::fs::remove_dir_all(&d);
        }
    }

    #[test]
    fn a_lite_goatnet_merges_its_row_and_its_deviations() {
        let lite = "goatnets:\n  pasture:\n    members: [pasture_hosts]\n    ca_id_var: goat_ca_id\ncomponents:\n  alpha:\n    deviations:\n      pasture:\n        absent: true\n        reason: tier ceiling\n  beta:\n    deviations:\n      pasture_hosts:\n        value: \"b:tag\"\n        reason: dev rung\n";
        let d = tree("merge", Some(lite));
        let t = load_table(&d.join("ops/pins/fleet-pins.yaml")).unwrap();
        assert_eq!(
            t.goatnets.keys().cloned().collect::<BTreeSet<_>>(),
            ["zagros", "pasture"]
                .iter()
                .map(|s| s.to_string())
                .collect()
        );
        assert_eq!(t.lite, ["pasture"].iter().map(|s| s.to_string()).collect());
        assert_eq!(
            deviations(&t.components["alpha"])
                .keys()
                .cloned()
                .collect::<BTreeSet<_>>(),
            ["zagros", "pasture"]
                .iter()
                .map(|s| s.to_string())
                .collect()
        );
        assert_eq!(
            deviations(&t.components["beta"])["pasture_hosts"]["value"],
            json!("b:tag")
        );
        assert_eq!(t.components["beta"]["fleet"], json!(format!("b{D}")));
        let (v, dev) = resolve(&t.components["alpha"], "pasture_hosts", "pasture");
        assert!(v.is_none());
        assert_eq!(dev.unwrap()["absent"], json!(true));
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn the_sidecar_refuses_what_belongs_in_fleet_pins() {
        refuses(
            "both",
            "goatnets:\n  zagros:\n    members: [x]\ncomponents: {}\n",
            "one table",
        );
        refuses("unknown-comp", "goatnets:\n  p:\n    members: [p_hosts]\ncomponents:\n  gamma:\n    deviations:\n      p:\n        absent: true\n        reason: r\n", "component definitions live in fleet-pins.yaml");
        refuses("definition", "goatnets:\n  p:\n    members: [p_hosts]\ncomponents:\n  alpha:\n    var: alpha_image\n    deviations:\n      p:\n        absent: true\n        reason: r\n", "component definitions live in fleet-pins.yaml");
        refuses("foreign-scope", "goatnets:\n  p:\n    members: [p_hosts]\ncomponents:\n  alpha:\n    deviations:\n      zagros_a:\n        absent: true\n        reason: r\n", "neither a goatnet declared in this sidecar nor one of its members");
        refuses("scope-in-both", "goatnets:\n  p:\n    members: [zagros]\ncomponents:\n  alpha:\n    deviations:\n      zagros:\n        absent: true\n        reason: r\n", "is also declared in");
        refuses(
            "extra-key",
            "goatnets: {}\ncomponents: {}\nextra: 1\n",
            "unknown top-level key",
        );
        refuses(
            "not-a-map",
            "goatnets: [a]\ncomponents: {}\n",
            "`goatnets:` must be a mapping",
        );
    }

    /// The `sources` and content hash of one goatnet's intent, rendered from a
    /// tree holding `fleet` and, when given, `lite`.
    fn intent_of(name: &str, goatnet: &str, fleet: &str, lite: Option<&str>) -> (Value, String) {
        let d = tree(name, lite);
        std::fs::write(d.join("ops/pins/fleet-pins.yaml"), fleet).unwrap();
        std::fs::write(
            d.join("ops/pins/parity-capabilities.yaml"),
            "capabilities: []\n",
        )
        .unwrap();
        let p = Paths::new(d.as_path());
        let t = load_table(&p.table()).unwrap();
        let body = build_body(&p, goatnet, &t, &json!({}), &[], &BTreeSet::new(), &[]).unwrap();
        let _ = std::fs::remove_dir_all(&d);
        (body["sources"].clone(), content_hash(&body))
    }

    /// A goatnet's CA id: from the key its row names in `ca_id_var:`, else from
    /// `goat_ca_id`, the key tutorial 1 has a founder set, so a row written as the
    /// tutorial shows it renders an intent that intent-sign can sign
    /// (intent.py `resolve_ca_id`, the same rule).
    #[test]
    fn a_row_without_ca_id_var_takes_its_ca_id_from_goat_ca_id() {
        let ca_id = |name: &str, row_extra: &str| -> Value {
            let d = tree(name, None);
            let fleet = fleet().replace(
                "    members: [zagros_a]\n",
                &format!("    members: [zagros_a]\n{row_extra}"),
            );
            std::fs::write(d.join("ops/pins/fleet-pins.yaml"), fleet).unwrap();
            std::fs::write(
                d.join("ops/pins/parity-capabilities.yaml"),
                "capabilities: []\n",
            )
            .unwrap();
            let gv = d.join("ops/ansible/group_vars/zagros_a");
            std::fs::create_dir_all(&gv).unwrap();
            std::fs::write(
                gv.join("vars.yml"),
                "goat_ca_id: dev-zagros-ca-ecdsa-2026-12-07\nhub_ca_id: dev-zagros-hub-ca\n",
            )
            .unwrap();
            let p = Paths::new(d.as_path());
            let t = load_table(&p.table()).unwrap();
            let body =
                build_body(&p, "zagros", &t, &json!({}), &[], &BTreeSet::new(), &[]).unwrap();
            let _ = std::fs::remove_dir_all(&d);
            body["ca_id"].clone()
        };
        assert_eq!(
            ca_id("ca-default", ""),
            json!("dev-zagros-ca-ecdsa-2026-12-07")
        );
        assert_eq!(
            ca_id("ca-named", "    ca_id_var: hub_ca_id\n"),
            json!("dev-zagros-hub-ca")
        );
    }

    /// The slice hash is the same bytes the Python renderer hashes: a date stays
    /// its text, `yes` stays a string, a float and non-ASCII text survive
    /// (test_lite_sidecar.py `SLICE_GOLDEN`, same table, same hash).
    #[test]
    fn the_slice_hash_matches_the_python_renderer() {
        let d = tree("slice-golden", None);
        let path = d.join("ops/pins/fleet-pins.yaml");
        std::fs::write(&path, "goatnets:\n  zagros:\n    members: [zagros_a]\n    note: yes\n  pasture:\n    members: [pasture_a]\ncomponents:\n  alpha:\n    var: alpha_image\n    fleet: \"a@sha256:0000000000000000000000000000000000000000000000000000000000000000\"\n    weight: 1.5\n    deviations:\n      zagros_a:\n        value: \"a:tag\"\n        reason: \"rc — über\"\n        until: 2026-12-31\n      pasture:\n        absent: true\n        reason: off\n").unwrap();
        let scopes: BTreeSet<String> = ["zagros".to_string(), "zagros_a".to_string()].into();
        assert_eq!(
            slice_hash(&path, "zagros", &scopes).unwrap(),
            "sha256:47a0db598ff2e0f40eb3648f4e125c6e3b37229f2c504ade592913e177b56959"
        );
        let _ = std::fs::remove_dir_all(&d);
    }

    /// A change to another goatnet's rows leaves a goatnet's intent current, so
    /// one goatnet's pin change needs only its own CA holder's signature.
    #[test]
    fn another_goatnets_rows_leave_a_goatnets_intent_unchanged() {
        let base = format!("goatnets:\n  zagros:\n    members: [zagros_a]\n  pasture:\n    members: [pasture_a]\ncomponents:\n  alpha:\n    var: alpha_image\n    fleet: \"a{D}\"\n    deviations:\n      zagros:\n        value: \"a:tag\"\n        reason: rc\n  beta:\n    var: beta_image\n    fleet: \"b{D}\"\n");
        let (sources, hash) = intent_of("scoped-base", "zagros", &base, None);

        let other_member = base.replace("members: [pasture_a]", "members: [pasture_a, pasture_b]");
        assert_eq!(
            intent_of("scoped-member", "zagros", &other_member, None),
            (sources.clone(), hash.clone()),
            "a member added to pasture moved zagros's intent"
        );
        let other_dev = base.replace("    fleet: \"b", "    deviations:\n      pasture_a:\n        absent: true\n        reason: not here\n    fleet: \"b");
        assert_eq!(
            intent_of("scoped-dev", "zagros", &other_dev, None),
            (sources.clone(), hash.clone()),
            "a pasture deviation moved zagros's intent"
        );
        let comment = format!("# a note about pasture\n{base}");
        assert_eq!(
            intent_of("scoped-comment", "zagros", &comment, None),
            (sources.clone(), hash.clone()),
            "a comment moved zagros's intent"
        );

        let own_reason = base.replace("reason: rc", "reason: rc two");
        assert_ne!(
            intent_of("scoped-own", "zagros", &own_reason, None).0,
            sources,
            "zagros's own deviation reason did not move its sources"
        );
        let definition = base.replace("var: beta_image\n", "var: beta_image\n    note: moved\n");
        assert_ne!(
            intent_of("scoped-def", "zagros", &definition, None).0,
            sources,
            "a component definition did not move its sources"
        );

        // Two lite goatnets share the sidecar: one's rows leave the other's intent as it was.
        let lite = "goatnets:\n  hill:\n    members: [hill_a]\n  dale:\n    members: [dale_a]\ncomponents:\n  beta:\n    deviations:\n      hill:\n        absent: true\n        reason: r\n";
        let (lite_sources, lite_hash) = intent_of("scoped-lite", "hill", &base, Some(lite));
        let dale_dev = lite.replace(
            "        reason: r\n",
            "        reason: r\n      dale_a:\n        absent: true\n        reason: d\n",
        );
        assert_eq!(
            intent_of("scoped-lite-dale", "hill", &base, Some(&dale_dev)),
            (lite_sources.clone(), lite_hash.clone()),
            "a dale deviation moved hill's intent"
        );
        assert_eq!(
            intent_of("scoped-lite-fleet", "hill", &other_member, Some(lite)),
            (lite_sources, lite_hash),
            "a pasture member moved hill's intent"
        );
    }
}

#[cfg(test)]
mod malformed_checkout_file_tests {
    //! A checkout file goatbuilder reads that is not well formed stops with GB-329
    //! (exit 1), not GB-254 ("cannot be read or written"): the file was read.
    use super::*;

    fn code_of(e: &anyhow::Error) -> Option<String> {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.clone())
    }

    fn exit_of(code: &str) -> Option<i32> {
        goat_errors::explain(code).and_then(|e| e.exit)
    }

    #[test]
    fn a_pin_table_that_is_not_yaml_is_gb_329_and_names_the_file() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("fleet-pins.yaml");
        std::fs::write(&p, "components:\n  portal: [unclosed\n").unwrap();
        let e = read_yaml(&p).unwrap_err();
        assert_eq!(code_of(&e).as_deref(), Some("GB-329"), "{e:#}");
        assert!(format!("{e:#}").contains("fleet-pins.yaml"), "{e:#}");
        assert_eq!(exit_of("GB-329"), Some(1));
    }

    #[test]
    fn a_missing_pin_table_is_still_gb_254() {
        let d = tempfile::tempdir().unwrap();
        let e = read_yaml(&d.path().join("fleet-pins.yaml")).unwrap_err();
        assert_eq!(code_of(&e).as_deref(), Some("GB-254"), "{e:#}");
    }

    fn checkout_with_schema(text: &str) -> tempfile::TempDir {
        let d = tempfile::tempdir().unwrap();
        let p = Paths::new(d.path()).intent_schema();
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(&p, text).unwrap();
        d
    }

    #[test]
    fn an_intent_schema_that_does_not_compile_is_gb_329() {
        let d = checkout_with_schema("{\"type\": 7}\n");
        let e = validate_schema(
            &Paths::new(d.path()),
            &Map::new(),
            "rendered intent for 'zagros'",
        )
        .unwrap_err();
        assert_eq!(code_of(&e).as_deref(), Some("GB-329"), "{e:#}");
        assert!(format!("{e:#}").contains("intent-v1.schema.json"), "{e:#}");
    }

    #[test]
    fn an_intent_schema_that_is_not_json_is_gb_329() {
        let d = checkout_with_schema("{ not json\n");
        let e = validate_schema(
            &Paths::new(d.path()),
            &Map::new(),
            "rendered intent for 'zagros'",
        )
        .unwrap_err();
        assert_eq!(code_of(&e).as_deref(), Some("GB-329"), "{e:#}");
        assert!(format!("{e:#}").contains("intent-v1.schema.json"), "{e:#}");
    }
}

#[cfg(test)]
mod decision_tests {
    //! The decisions of the pins verb, each pinned by an assertion that fails
    //! when the decision flips: the precedences, the refusals of `validate`,
    //! the rendering of pins.yml and the intent, the signature check, and the
    //! verb itself on a synthetic tree with a signing key made for the test.
    use super::*;

    fn dg(name: &str) -> String {
        format!("{name}@sha256:{}", "0".repeat(64))
    }

    fn put(root: &Path, rel: &str, text: &str) {
        let f = root.join(rel);
        std::fs::create_dir_all(f.parent().unwrap()).unwrap();
        std::fs::write(f, text).unwrap();
    }

    fn table(goatnets: Value, comps: Value) -> Table {
        Table {
            goatnets: goatnets.as_object().unwrap().clone(),
            components: comps.as_object().unwrap().clone(),
            lite: BTreeSet::new(),
            placement: Placement::default(),
        }
    }

    fn gv_tree(members: &[&str]) -> crate::testdir::Held<PathBuf> {
        let d = crate::testdir::path("goatbuilder-pins-decide-");
        for m in members {
            std::fs::create_dir_all(d.join("ops/ansible/group_vars").join(m)).unwrap();
        }
        d
    }

    fn msg(e: anyhow::Error) -> String {
        format!("{e:#}")
    }

    #[test]
    fn paths_name_the_files_the_package_reads() {
        let p = Paths::new(Path::new("/r"));
        assert_eq!(p.lite_table(), PathBuf::from("/r/ops/pins/lite-pins.yaml"));
        assert_eq!(
            p.caps(),
            PathBuf::from("/r/ops/pins/parity-capabilities.yaml")
        );
        assert_eq!(p.group_vars(), PathBuf::from("/r/ops/ansible/group_vars"));
        assert_eq!(
            p.pubkey_dir(),
            PathBuf::from("/r/ops/enrollment/public-keys")
        );
        assert_eq!(
            p.intent_path("zagros"),
            PathBuf::from("/r/ops/consistency/intent/zagros/intent.json")
        );
        let d = crate::testdir::path("goatbuilder-pins-capsfiles-");
        for f in ["b.yaml", "a.yaml", ".hidden.yaml", "notes.txt"] {
            put(&d, &format!("ops/pins/parity-capabilities.d/{f}"), "{}\n");
        }
        let p = Paths::new(&d);
        let ext = d.join("ops/pins/parity-capabilities.d");
        assert_eq!(
            p.caps_files(),
            vec![p.caps(), ext.join("a.yaml"), ext.join("b.yaml")]
        );
    }

    #[test]
    fn truthiness_is_pythons() {
        for (v, want) in [
            (json!(null), false),
            (json!(false), false),
            (json!(true), true),
            (json!(0), false),
            (json!(1.5), true),
            (json!(""), false),
            (json!("x"), true),
            (json!([]), false),
            (json!([1]), true),
            (json!({}), false),
            (json!({"a": 1}), true),
        ] {
            assert_eq!(truthy(Some(&v)), want, "{v}");
        }
        assert!(!truthy(None));
        assert_eq!(one_line(Some(&json!("  a \n b  "))), "a b");
        assert_eq!(one_line(Some(&json!(0))), "");
        assert_eq!(one_line(None), "");
    }

    #[test]
    fn a_typed_group_carries_its_types_components_and_the_most_literal_template_decides() {
        let set = |c: &[&str]| {
            c.iter()
                .map(|s| s.to_string())
                .collect::<BTreeSet<String>>()
        };
        let pl = Placement::new([
            ("{site_us}_hosts".to_string(), set(&["core"])),
            ("{site_us}_hosts".to_string(), set(&["phone"])),
            ("{site_us}_proc_hosts".to_string(), set(&["proc"])),
            ("{site_us}_empty_hosts".to_string(), set(&[])),
        ]);
        assert_eq!(
            pl.group_components("x_hosts"),
            Some(set(&["core", "phone"]))
        );
        assert_eq!(pl.group_components("x_proc_hosts"), Some(set(&["proc"])));
        assert_eq!(
            pl.group_components("x_empty_hosts"),
            None,
            "a group whose types declare none is not typed"
        );
        assert_eq!(pl.group_components("plain"), None);
        let plain = json!({"var": "v"});
        let opt = json!({"var": "v", "opt_in": true});
        assert!(pl.carries("core", &plain, "x_hosts"));
        assert!(!pl.carries("proc", &plain, "x_hosts"));
        assert!(
            pl.carries("proc", &plain, "plain"),
            "an untyped group carries every non-opt-in component"
        );
        assert!(
            !pl.carries("proc", &opt, "plain"),
            "an opt-in component some type declares lands only in that type's groups"
        );
        assert!(
            pl.carries("other", &opt, "plain"),
            "an opt-in component no type declares is carried"
        );
    }

    #[test]
    fn a_table_with_no_components_is_refused_and_a_null_sidecar_section_is_empty() {
        let d = crate::testdir::path("goatbuilder-pins-load-");
        put(
            &d,
            "ops/pins/fleet-pins.yaml",
            "goatnets:\n  g:\n    members: [m]\ncomponents: {}\n",
        );
        let e = load_table(&d.join("ops/pins/fleet-pins.yaml"))
            .err()
            .map(msg)
            .unwrap_or_default();
        assert!(
            e.contains("`components:` must be a non-empty mapping"),
            "{e}"
        );
        put(&d, "ops/pins/fleet-pins.yaml", &format!("goatnets:\n  g:\n    members: [m]\ncomponents:\n  a:\n    var: a_image\n    fleet: \"{}\"\n", dg("a")));
        put(&d, "ops/pins/lite-pins.yaml", "goatnets:\ncomponents:\n");
        let t = load_table(&d.join("ops/pins/fleet-pins.yaml")).unwrap();
        assert!(t.lite.is_empty());
        assert_eq!(t.goatnets.keys().collect::<Vec<_>>(), vec!["g"]);
    }

    #[test]
    fn opt_in_naming_a_value_that_is_not_a_component_says_so() {
        let goatnets: Map<String, Value> =
            serde_json::from_value(json!({"g": {"members": ["m"], "opt_in": ["weird"]}})).unwrap();
        let mut comps: Map<String, Value> = serde_json::from_value(
            json!({"weird": 5, "map": {"var": "map_image", "opt_in": true, "fleet": null}}),
        )
        .unwrap();
        let e = goatbuilder::pins_table::apply_opt_in(&goatnets, &mut comps)
            .err()
            .map(msg)
            .unwrap_or_default();
        assert!(
            e.contains("names 'weird', which is not a component")
                && !e.contains("opt-in component"),
            "{e}"
        );
    }

    #[test]
    fn an_image_ref_is_a_digest_unless_a_deviation_allows_a_tag() {
        assert!(is_digest(&dg("a")));
        assert!(!is_digest("a:tag"));
        assert!(check_ref("c", "fleet", &json!(dg("a")), false).is_ok());
        assert!(check_ref("c", "fleet", &json!("a:tag"), false)
            .err()
            .map(msg)
            .unwrap_or_default()
            .contains("mutable/bare tag"));
        assert!(check_ref("c", "deviation 'g'", &json!("a:tag"), true).is_ok());
        assert!(check_ref("c", "deviation 'g'", &json!("  "), true)
            .err()
            .map(msg)
            .unwrap_or_default()
            .contains("non-empty string"));
        assert!(check_ref("c", "deviation 'g'", &json!(5), true).is_err());
    }

    #[test]
    fn a_signer_names_an_owner_and_a_repository() {
        assert_eq!(
            signer_repository("https://github.com/o/r/.github/workflows/x.yml").as_deref(),
            Some("o/r")
        );
        assert_eq!(
            signer_repository("https://github.com//r/.github/workflows/x.yml"),
            None
        );
        assert_eq!(signer_repository("https://github.com/o//.github"), None);
        assert_eq!(signer_repository("https://example.org/o/r"), None);
    }

    /// One component `c` in a table with goatnets g (m1, m2) and h (n1).
    fn one(comp: Value) -> std::result::Result<Vec<(String, String)>, String> {
        let d = gv_tree(&["m1", "m2", "n1"]);
        let t = table(
            json!({"g": {"members": ["m1", "m2"]}, "h": {"members": ["n1"]}}),
            json!({ "c": comp }),
        );
        validate(&Paths::new(&d), &t).map_err(msg)
    }

    fn refused(comp: Value, needle: &str) {
        let e = one(comp.clone()).err().unwrap_or_default();
        assert!(
            e.contains(needle),
            "{comp}: want a refusal with {needle:?}, got {e:?}"
        );
    }

    #[test]
    fn validate_accepts_a_well_formed_table_and_names_each_member_once() {
        let d = gv_tree(&["m1", "m2", "n1"]);
        let t = table(
            json!({"g": {"members": ["m1", "m2"]}, "h": {"members": ["n1"]}}),
            json!({
                "alpha": {"var": "alpha_image", "fleet": dg("a"), "render_watch": ["/etc/a", "/etc/b"], "deviations": {
                    "g": {"value": "a:rc", "reason": "rc"},
                    "n1": {"value": "a:hot", "reason": "hotfix", "over": dg("a")}}},
                "beta": {"var": "beta_image", "fleet": null, "render_watch": null, "deviations": {
                    "g": {"absent": true, "reason": "r"}, "h": {"absent": true, "reason": "r"}}},
                "gamma": {"var": "gamma_image", "fleet": dg("c"), "opt_in": true, "deviations": {"h": {"absent": true, "reason": "not here"}}},
            }),
        );
        let got = validate(&Paths::new(&d), &t).unwrap();
        assert_eq!(
            got,
            vec![
                ("m1".to_string(), "g".to_string()),
                ("m2".to_string(), "g".to_string()),
                ("n1".to_string(), "h".to_string())
            ]
        );
    }

    #[test]
    fn validate_refuses_each_broken_rule_with_its_reason() {
        let d = gv_tree(&["m1"]);
        let twice = table(
            json!({"g": {"members": ["m1"]}, "h": {"members": ["m1"]}}),
            json!({"c": {"var": "c_image", "fleet": dg("c")}}),
        );
        assert!(validate(&Paths::new(&d), &twice)
            .err()
            .map(msg)
            .unwrap_or_default()
            .contains("member 'm1' is claimed by both 'g' and 'h'"));
        let nodir = table(
            json!({"g": {"members": ["m9"]}}),
            json!({"c": {"var": "c_image", "fleet": dg("c")}}),
        );
        assert!(validate(&Paths::new(&d), &nodir)
            .err()
            .map(msg)
            .unwrap_or_default()
            .contains("lists member 'm9', but"));
        refused(json!({"var": "", "fleet": dg("c")}), "has no `var:`");
        refused(
            json!({"var": "c_image", "fleet": "c:tag"}),
            "mutable/bare tag",
        );
        refused(
            json!({"var": "c_image", "fleet": dg("c"), "opt_in": true, "deviations": {"g": {"value": "c:x", "reason": "r"}}}),
            "is opt-in (`opt_in: true`)",
        );
        refused(
            json!({"var": "c_image", "fleet": dg("c"), "deviations": {"zz": {"value": "c:x", "reason": "r"}}}),
            "deviation scope 'zz' is neither a listed goatnet nor a member host-group",
        );
        refused(
            json!({"var": "c_image", "fleet": dg("c"), "render_watch": []}),
            "must be a non-empty list",
        );
        refused(
            json!({"var": "c_image", "fleet": dg("c"), "render_watch": ["  "]}),
            "must be non-empty path strings",
        );
        refused(
            json!({"var": "c_image", "fleet": dg("c"), "render_watch": ["/a", "/a"]}),
            "lists a path twice",
        );
        assert!(one(json!({"var": "c_image", "fleet": dg("c"), "render_watch": ["/a", "/b"], "deviations": {"m2": {"value": "c:x", "reason": "r", "over": dg("c")}}})).is_ok());
    }

    #[test]
    fn over_names_a_token_bare_and_a_ref_quoted() {
        assert_eq!(over_line("absent"), "over: absent");
        assert_eq!(over_line("none"), "over: none");
        assert_eq!(over_line("x@sha256:1"), "over: \"x@sha256:1\"");
    }

    #[test]
    fn a_member_deviation_is_held_to_its_own_goatnets_resolution() {
        let old = dg("old");
        let fix = dg("fix");
        let two = |b: Value| {
            let t = table(
                json!({"g": {"members": ["a"]}, "h": {"members": ["b"]}}),
                json!({"app": {"var": "app_image", "fleet": old, "deviations": {"h": {"value": fix, "reason": "r"}, "b": b}}}),
            );
            let m = [
                ("a".to_string(), "g".to_string()),
                ("b".to_string(), "h".to_string()),
            ];
            (
                check_member_over(&t, &m).err().map(msg),
                redundant_member_deviations(&t, &m),
            )
        };
        let (refusal, warn) = two(json!({"value": dg("pin"), "over": fix, "reason": "r"}));
        assert_eq!((refusal, warn.len()), (None, 0));
        let (refusal, warn) = two(json!({"value": fix, "over": fix, "reason": "r"}));
        assert!(refusal.is_none());
        assert!(
            warn.len() == 1 && warn[0].contains("goatnet 'h' already resolves to"),
            "{warn:?}"
        );
        let (_, warn) = two(json!({"absent": true, "value": fix, "reason": "r"}));
        assert!(
            warn.is_empty(),
            "an absent member deviation shadows nothing: {warn:?}"
        );
    }

    #[test]
    fn artifact_type_defaults_to_image_when_unset_or_blank() {
        assert_eq!(artifact_type(&json!({})), "image");
        assert_eq!(artifact_type(&json!({"artifact_type": ""})), "image");
        assert_eq!(artifact_type(&json!({"artifact_type": "config"})), "config");
    }

    #[test]
    fn the_rung_handed_to_intent_sign_is_prod_when_any_member_says_prod() {
        let d = gv_tree(&["m_a", "m_b"]);
        let intent = d.join("intent.json");
        put(&d, "intent.json", r#"{"members": ["m_a", "m_b"]}"#);
        let rung = || sign::goatnet_rung(&d, &intent).unwrap();
        assert_eq!(rung(), "", "no member and no all.yml declares one");
        put(&d, "ops/ansible/group_vars/all.yml", "goatnet_rung: lab\n");
        assert_eq!(rung(), "lab", "all.yml when no member declares one");
        put(
            &d,
            "ops/ansible/group_vars/m_a/vars.yml",
            "goatnet_rung: dev\n",
        );
        assert_eq!(rung(), "dev", "a member's own over all.yml");
        put(
            &d,
            "ops/ansible/group_vars/m_b/vars.yml",
            "goatnet_rung: prod\n",
        );
        assert_eq!(rung(), "prod", "one member on prod makes the goatnet prod");
        let line = sign::sign_intent_cmd(&d, &intent, &rung(), "k").line_from(&d);
        assert!(line.contains("GOATNET_RUNG=prod"), "{line}");
    }

    #[test]
    fn a_member_without_a_rung_takes_all_yml_and_a_bad_rung_on_any_member_is_refused() {
        let d = gv_tree(&["m_a", "m_b"]);
        let intent = d.join("intent.json");
        put(&d, "intent.json", r#"{"members": ["m_a", "m_b"]}"#);
        put(&d, "ops/ansible/group_vars/all.yml", "goatnet_rung: prod\n");
        put(
            &d,
            "ops/ansible/group_vars/m_b/vars.yml",
            "goatnet_rung: preprod\n",
        );
        assert_eq!(
            sign::goatnet_rung(&d, &intent).unwrap(),
            "prod",
            "m_a declares none, so it is prod by all.yml"
        );
        for bad in ["production", "false"] {
            put(
                &d,
                "ops/ansible/group_vars/m_b/vars.yml",
                &format!("goatnet_rung: {bad}\n"),
            );
            let e = sign::goatnet_rung(&d, &intent).unwrap_err();
            let code = e
                .downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.clone());
            assert_eq!(code.as_deref(), Some("GB-696"), "{bad}: {e:#}");
            assert!(format!("{e:#}").contains("group_vars/m_b"), "{bad}: {e:#}");
        }
    }

    #[test]
    fn group_vars_load_alphabetically_and_the_later_file_wins() {
        let d = gv_tree(&["m"]);
        let p = Paths::new(&d);
        put(&d, "ops/ansible/group_vars/m/b.yml", "x: 2\n");
        put(&d, "ops/ansible/group_vars/m/a.yml", "x: 1\ny: 1\n");
        put(&d, "ops/ansible/group_vars/m/c.yaml", "x: 3\n");
        std::fs::create_dir_all(d.join("ops/ansible/group_vars/m/d.yml")).unwrap();
        let dir = d.join("ops/ansible/group_vars/m");
        assert_eq!(sorted_yml(&dir), vec![dir.join("a.yml"), dir.join("b.yml")]);
        let s = scope_vars(&p, &dir).unwrap();
        assert_eq!(
            s.get("x"),
            Some(&(json!(2), "ops/ansible/group_vars/m/b.yml".to_string()))
        );
        assert_eq!(
            s.get("y"),
            Some(&(json!(1), "ops/ansible/group_vars/m/a.yml".to_string()))
        );
        assert_eq!(s.len(), 2);
        assert!(all_scope_vars(&p).unwrap().is_empty(), "no all.yml");
        put(&d, "ops/ansible/group_vars/all.yml", "z: v\n");
        let all = all_scope_vars(&p).unwrap();
        assert_eq!(
            all.into_iter().collect::<Vec<_>>(),
            vec![(
                "z".to_string(),
                (json!("v"), "ops/ansible/group_vars/all.yml".to_string())
            )]
        );
    }

    #[test]
    fn a_var_resolves_member_then_all_then_one_role_default() {
        let member: BTreeMap<String, (Value, String)> =
            [("m".to_string(), (json!("mv"), "gv/m/a.yml".to_string()))].into();
        let all: BTreeMap<String, (Value, String)> = [
            ("a".to_string(), (json!("av"), "x".to_string())),
            ("m".to_string(), (json!("shadowed"), "x".to_string())),
        ]
        .into();
        let defaults: BTreeMap<String, Vec<(String, Value)>> = [
            ("one".to_string(), vec![("r1".to_string(), json!("d1"))]),
            (
                "two".to_string(),
                vec![("r2".to_string(), json!(1)), ("r1".to_string(), json!(2))],
            ),
        ]
        .into();
        let r = resolve_var_full("m", &member, &all, &defaults);
        assert_eq!(
            (r.key.as_deref(), r.source.as_deref()),
            (Some("mv"), Some("gv/m/a.yml"))
        );
        let r = resolve_var_full("a", &member, &all, &defaults);
        assert_eq!(
            (r.key.as_deref(), r.source.as_deref()),
            (Some("av"), Some("group_vars/all.yml"))
        );
        let r = resolve_var_full("one", &member, &all, &defaults);
        assert_eq!(
            (r.state, r.key.as_deref(), r.source.as_deref()),
            ("resolved", Some("d1"), Some("role default: r1"))
        );
        let r = resolve_var_full("two", &member, &all, &defaults);
        assert_eq!(
            (r.state, r.detail.as_deref()),
            (
                "unreadable",
                Some("defined as a default by 2 roles (r1, r2) — no single default to attribute")
            )
        );
        let r = resolve_var_full("none", &member, &all, &defaults);
        assert_eq!(
            (r.state, r.detail.as_deref()),
            ("unset", Some("no group_vars entry, no role default"))
        );
    }

    #[test]
    fn capability_extensions_replace_rows_by_key_and_carry_their_own_deviations() {
        let d = crate::testdir::path("goatbuilder-pins-caps-");
        put(&d, "ops/pins/parity-capabilities.yaml", "capabilities:\n  - var: a\n    why: w\n  - var: b\n    why: w\ndeviations:\n  a:\n    m1:\n      reason: r\n");
        put(&d, "ops/pins/parity-capabilities.d/x.yaml", "capabilities:\n  - var: b\n    why: w2\n  - var: c\n    why: w\nnode_shape: []\ndeviations:\n  b:\n    m1:\n      reason: r2\n");
        put(
            &d,
            "ops/pins/parity-capabilities.d/.hidden.yaml",
            "capabilities: 5\n",
        );
        let caps = load_caps(&Paths::new(&d)).unwrap();
        assert_eq!(
            caps["capabilities"],
            json!([{"var": "a", "why": "w"}, {"var": "b", "why": "w2"}, {"var": "c", "why": "w"}])
        );
        assert!(
            caps.get("node_shape").is_none(),
            "an empty section adds nothing: {caps}"
        );
        assert_eq!(
            caps["deviations"],
            json!({"a": {"m1": {"reason": "r"}}, "b": {"m1": {"reason": "r2"}}})
        );
        let p = Paths::new(&d);
        let path = d.join("ops/pins/parity-capabilities.yaml");
        assert!(
            check_caps(&p, &path, &json!({"capabilities": [{"why": "w"}]}))
                .err()
                .map(msg)
                .unwrap_or_default()
                .contains("row has no `var:`")
        );
        assert!(check_caps(&p, &path, &json!({"retired": [{"var": "v"}]}))
            .err()
            .map(msg)
            .unwrap_or_default()
            .contains("has no `why:`"));
        assert!(
            check_caps(&p, &path, &json!({"deviations": {"v": {"m": {}}}}))
                .err()
                .map(msg)
                .unwrap_or_default()
                .contains("deviation v/m has no `reason:`")
        );
        assert!(check_caps(
            &p,
            &path,
            &json!({"capabilities": [{"var": "v", "why": "w"}]})
        )
        .is_ok());
    }

    #[test]
    fn pin_shaped_keys_outside_pins_yml_are_found_and_pins_yml_is_skipped() {
        let d = gv_tree(&["m1", "m2"]);
        put(
            &d,
            "ops/ansible/group_vars/m1/vars.yml",
            "foo_image: x\nbar: y\nbaz_release_tag: t\n",
        );
        put(&d, "ops/ansible/group_vars/m1/pins.yml", "skip_image: x\n");
        put(&d, "ops/ansible/group_vars/m2/a.yml", "q_image: z\n");
        let mo = [
            ("m2".to_string(), "g".to_string()),
            ("m1".to_string(), "g".to_string()),
        ];
        let mut got = scan_outside_pins(&Paths::new(&d), &mo).unwrap();
        got.sort();
        let row = |m: &str, k: &str, f: &str| {
            (
                m.to_string(),
                k.to_string(),
                format!("ops/ansible/group_vars/{m}/{f}"),
            )
        };
        assert_eq!(
            got,
            vec![
                row("m1", "baz_release_tag", "vars.yml"),
                row("m1", "foo_image", "vars.yml"),
                row("m2", "q_image", "a.yml")
            ]
        );
    }

    #[test]
    fn a_comment_wraps_at_76_counting_the_trailing_space() {
        let a = |n: usize| vec!["a"; n].join(" ");
        assert_eq!(
            wrap_comment(&a(37)),
            vec![format!("# {}", a(37))],
            "76 columns with the space fit"
        );
        assert_eq!(
            wrap_comment(&a(38)),
            vec![format!("# {}", a(37)), "# a".to_string()]
        );
        let long = "x".repeat(80);
        assert_eq!(
            wrap_comment(&long),
            vec![format!("# {long}")],
            "a word longer than the width is never split off an empty line"
        );
        assert_eq!(
            wrap_comment(&format!("a {long}")),
            vec!["# a".to_string(), format!("# {long}")]
        );
        assert_eq!(wrap_comment("a"), vec!["# a".to_string()]);
        assert!(wrap_comment("").is_empty());
        assert!(wrap_comment("   ").is_empty());
        let got = wrap_comment("the `zagros` goatnet's mgmt nodes are one fabric (design doc §7 node-parity rule). zagros_hosts and zagros_b_hosts and zagros_cloud_hosts render from the same table row, so bumping one and missing the other is structurally impossible.");
        assert_eq!(
            got,
            vec![
                "# the `zagros` goatnet's mgmt nodes are one fabric (design doc §7",
                "# node-parity rule). zagros_hosts and zagros_b_hosts and zagros_cloud_hosts",
                "# render from the same table row, so bumping one and missing the other is",
                "# structurally impossible.",
            ]
        );
    }

    fn render_table() -> Table {
        let mut t = table(
            json!({"g": {"members": ["m1", "m2"]}, "solo": {"members": ["s1"]}, "typed": {"members": ["x_typed_hosts"]}, "bare": {"members": ["y_bare_hosts"]}}),
            json!({
                "alpha": {"var": "alpha_image", "fleet": "A", "note": "  a   note ", "render_watch": ["/etc/a"], "ledger_component": "alpha-ledger"},
                "beta": {"var": "beta_image", "fleet": "B", "render_watch": ["/etc/b"], "deviations": {"g": {"value": "B2", "reason": "why", "until": "2027-01-01"}}},
                "gamma": {"var": "gamma_image", "fleet": "G", "render_watch": ["/etc/g"], "deviations": {"m1": {"absent": true, "reason": "not here"}}},
                "delta": {"var": "delta_image", "fleet": "D", "opt_in": true, "_opted_in": []},
                "eps": {"var": "eps_image", "fleet": "E", "ledger_component": "", "render_watch": ["/etc/e"]},
                "zeta": {"var": "zeta_image", "fleet": "Z"},
            }),
        );
        let one = |c: &str| BTreeSet::from([c.to_string()]);
        t.placement = Placement::new([
            ("{site_us}_typed_hosts".to_string(), one("alpha")),
            ("{site_us}_bare_hosts".to_string(), one("zeta")),
        ]);
        t
    }

    #[test]
    fn pins_yml_names_each_carried_component_its_deviation_and_its_watch_set() {
        let t = render_table();
        let m1 = render_pins("m1", "g", &t);
        let fabric = |a: &str, b: &str| {
            wrap_comment(&format!("the `g` goatnet's mgmt nodes are one fabric (design doc §7 node-parity rule). {a} and {b} render from the same table row, so bumping one and missing the other is structurally impossible.")).join("\n")
        };
        assert!(m1.contains(&fabric("m1", "m2")), "{m1}");
        assert!(
            m1.contains("consistency_goatnet: \"g\"\nconsistency_member_group: \"m1\"\n"),
            "{m1}"
        );
        assert!(m1.contains("consistency_render_watch:\n"), "{m1}");
        for block in [
            "  \"alpha-ledger\":\n    - \"/etc/a\"\n",
            "  \"beta\":\n    - \"/etc/b\"\n",
            "  \"eps\":\n    - \"/etc/e\"\n",
        ] {
            assert!(m1.contains(block), "{block} missing from {m1}");
        }
        assert!(
            !m1.contains("/etc/g"),
            "an absent component has no watch set: {m1}"
        );
        assert!(m1.contains("# gamma — NOT DEPLOYED here (declared `absent` in fleet-pins.yaml).\n# Reason: not here\n"), "{m1}");
        assert!(m1.contains("# beta\n# DEVIATION from the fleet value. Reason: why\n# until: 2027-01-01\nbeta_image: \"B2\"\n"), "{m1}");
        assert!(
            m1.contains("# alpha\n# a note\nalpha_image: \"A\"\n"),
            "{m1}"
        );
        assert!(m1.contains("zeta_image: \"Z\"\n"), "{m1}");
        assert!(
            !m1.contains("delta"),
            "an opt-in component not taken is not named: {m1}"
        );
        assert!(m1.ends_with("\"\n") && !m1.ends_with("\n\n"), "{m1}");
        let m2 = render_pins("m2", "g", &t);
        assert!(
            m2.contains(&fabric("m2", "m1"))
                && m2.contains("    - \"/etc/g\"\n")
                && m2.contains("gamma_image: \"G\"\n"),
            "{m2}"
        );
        let s1 = render_pins("s1", "solo", &t);
        assert!(s1.contains(&wrap_comment("the `solo` goatnet has one member today; the table row is still the single home so a second node inherits the pins by existing.").join("\n")), "{s1}");
        let typed = render_pins("x_typed_hosts", "typed", &t);
        assert!(
            typed.contains("alpha_image: \"A\"")
                && typed.contains("\"alpha-ledger\"")
                && !typed.contains("beta_image")
                && !typed.contains("/etc/b"),
            "{typed}"
        );
        let bare = render_pins("y_bare_hosts", "bare", &t);
        assert!(
            bare.contains("zeta_image: \"Z\"")
                && !bare.contains("consistency_render_watch")
                && !bare.contains("alpha_image"),
            "{bare}"
        );
    }

    #[test]
    fn canonical_json_puts_a_comma_between_items_and_none_after_the_last() {
        let got =
            canonical_json(&json!({"b": [1, {"c": [], "d": [true, null]}], "a": {}, "e": []}));
        assert_eq!(got, "{\n  \"a\": {},\n  \"b\": [\n    1,\n    {\n      \"c\": [],\n      \"d\": [\n        true,\n        null\n      ]\n    }\n  ],\n  \"e\": []\n}\n");
    }

    #[test]
    fn small_renderings_of_the_intent() {
        let d = crate::testdir::path("goatbuilder-pins-small-");
        put(&d, "f", "abc");
        assert_eq!(
            sha256_of_file(&d.join("f")).unwrap(),
            "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(
            declared_block("s", &json!({"reason": " a\n b ", "until": "u"})),
            json!({"scope": "s", "reason": "a b", "until": "u"})
        );
        assert_eq!(
            declared_block("s", &json!({"reason": "r", "until": ""})),
            json!({"scope": "s", "reason": "r"})
        );
        let res = |state: &'static str,
                   key: Option<&str>,
                   source: Option<&str>,
                   detail: Option<&str>| Resolution {
            key: key.map(String::from),
            state,
            source: source.map(String::from),
            detail: detail.map(String::from),
        };
        assert_eq!(
            var_cell(&res("resolved", Some("k"), Some("s"), None)),
            json!({"state": "resolved", "value": "k", "source": "s"})
        );
        assert_eq!(
            var_cell(&res("unreadable", None, Some("s"), Some("templated"))),
            json!({"state": "unreadable", "detail": "templated", "source": "s"})
        );
        assert_eq!(
            var_cell(&res("unreadable", None, Some(""), Some("templated"))),
            json!({"state": "unreadable", "detail": "templated"})
        );
        assert_eq!(
            var_cell(&res("unset", None, None, Some("none"))),
            json!({"state": "unset", "detail": "none"})
        );
        put(&d, "c.json", "{\"serial\": 1}");
        put(&d, "l.json", "[1]");
        assert_eq!(
            read_committed(&d.join("c.json")),
            json!({"serial": 1}).as_object().unwrap().clone()
        );
        assert!(read_committed(&d.join("l.json")).is_empty());
        let doc = |v: Value| v.as_object().unwrap().clone();
        let mut body = doc(json!({"format": INTENT_FORMAT}));
        let h = goatbuilder::intent::content_hash(&body);
        assert_eq!(self_consistent(&body), ("None".to_string(), h.clone()));
        body.insert("content_hash".into(), json!(h.clone()));
        assert_eq!(self_consistent(&body), (h.clone(), h));
        let diff = unified_diff("a\nb\n", "a\nc\n", "x", "y");
        for l in ["--- x", "+++ y", "-b", "+c"] {
            assert!(diff.iter().any(|d| d == l), "{l} missing from {diff:?}");
        }
    }

    fn tree_of(scopes: &[(&str, &[(&str, Value)])], defaults: &[(&str, &str, Value)]) -> Tree {
        let mut s = BTreeMap::new();
        for (m, vars) in scopes {
            let vars: BTreeMap<String, (Value, String)> = vars
                .iter()
                .map(|(k, v)| (k.to_string(), (v.clone(), format!("gv/{m}/vars.yml"))))
                .collect();
            s.insert(m.to_string(), vars);
        }
        let mut d: BTreeMap<String, Vec<(String, Value)>> = BTreeMap::new();
        for (k, role, v) in defaults {
            d.entry(k.to_string())
                .or_default()
                .push((role.to_string(), v.clone()));
        }
        Tree {
            all_scope: BTreeMap::new(),
            defaults: d,
            scopes: s,
        }
    }

    #[test]
    fn a_capability_row_carries_each_members_cell_and_only_its_goatnets_deviations() {
        let tree = tree_of(&[("m1", &[("v", json!(true))]), ("m2", &[])], &[]);
        let members = ["m1".to_string(), "m2".to_string()];
        let devs = json!({"v": {"m1": {"reason": "r1"}, "g": {"reason": "r2", "until": "u"}, "other": {"reason": "r3"}}});
        let row = var_row(
            &json!({"var": "v", "why": "  w  "}),
            &members,
            "g",
            &tree,
            devs.as_object().unwrap(),
        );
        assert_eq!(
            row,
            json!({"var": "v", "why": "w",
                "members": {"m1": {"state": "resolved", "value": "true", "source": "gv/m1/vars.yml"}, "m2": {"state": "unset", "detail": "no group_vars entry, no role default"}},
                "declared": {"m1": {"scope": "m1", "reason": "r1"}, "g": {"scope": "g", "reason": "r2", "until": "u"}}})
        );
        let row = var_row(
            &json!({"var": "v", "why": "w"}),
            &members,
            "g",
            &tree,
            &Map::new(),
        );
        assert!(row.get("declared").is_none(), "{row}");
    }

    #[test]
    fn ca_id_is_the_one_value_the_members_resolve_and_never_a_role_default() {
        let members = ["m1".to_string(), "m2".to_string()];
        let spec = json!({"ca_id_var": "ca"});
        let same = tree_of(
            &[
                ("m1", &[("ca", json!("dev-x"))]),
                ("m2", &[("ca", json!("dev-x"))]),
            ],
            &[],
        );
        assert_eq!(resolve_ca_id(&spec, &members, &same), json!("dev-x"));
        let differ = tree_of(
            &[
                ("m1", &[("ca", json!("dev-x"))]),
                ("m2", &[("ca", json!("dev-y"))]),
            ],
            &[],
        );
        assert_eq!(resolve_ca_id(&spec, &members, &differ), Value::Null);
        let blank = tree_of(
            &[
                ("m1", &[("ca", json!(""))]),
                ("m2", &[("ca", json!("dev-x"))]),
            ],
            &[],
        );
        assert_eq!(
            resolve_ca_id(&spec, &members, &blank),
            json!("dev-x"),
            "an empty value is not a CA"
        );
        let templated = tree_of(
            &[
                ("m1", &[("ca", json!("{{ x }}"))]),
                ("m2", &[("ca", json!("dev-x"))]),
            ],
            &[],
        );
        assert_eq!(resolve_ca_id(&spec, &members, &templated), json!("dev-x"));
        let defaulted = tree_of(
            &[("m1", &[]), ("m2", &[])],
            &[("ca", "role", json!("dev-r"))],
        );
        assert_eq!(resolve_ca_id(&spec, &members, &defaulted), Value::Null);
        assert_eq!(resolve_ca_id(&json!({}), &members, &same), Value::Null);
        let keyed_blank = tree_of(&[("m1", &[("", json!("dev-z"))]), ("m2", &[])], &[]);
        assert_eq!(
            resolve_ca_id(&json!({"ca_id_var": ""}), &members, &keyed_blank),
            Value::Null,
            "a blank ca_id_var names no key"
        );
    }

    #[test]
    fn a_spki_pem_is_the_public_key_block_without_headers() {
        let d = crate::testdir::path("goatbuilder-pins-pem-");
        put(&d, "k.pem", "ZZZZ\n-----BEGIN PUBLIC KEY-----\nComment: x\nAAAA\n\nBBBB\n-----END PUBLIC KEY-----\nCCCC\n");
        assert_eq!(
            clean_spki_pem(&d.join("k.pem")).as_deref(),
            Some("-----BEGIN PUBLIC KEY-----\nAAAA\nBBBB\n-----END PUBLIC KEY-----\n")
        );
        put(&d, "n.pem", "AAAA\n");
        assert_eq!(clean_spki_pem(&d.join("n.pem")), None);
        assert_eq!(clean_spki_pem(&d.join("missing.pem")), None);
    }

    fn openssl(args: &[&str], dir: &Path) {
        let st = std::process::Command::new("openssl")
            .current_dir(dir)
            .args(args)
            .stderr(std::process::Stdio::null())
            .status()
            .expect("openssl is on PATH");
        assert!(st.success(), "openssl {args:?}");
    }

    /// A P-256 key in `dir`, its SPKI written to `pubkey`.
    fn keypair(dir: &Path, pubkey: &Path) -> PathBuf {
        std::fs::create_dir_all(dir).unwrap();
        std::fs::create_dir_all(pubkey.parent().unwrap()).unwrap();
        openssl(
            &[
                "ecparam",
                "-name",
                "prime256v1",
                "-genkey",
                "-noout",
                "-out",
                "ca.key",
            ],
            dir,
        );
        openssl(
            &[
                "ec",
                "-in",
                "ca.key",
                "-pubout",
                "-out",
                pubkey.to_str().unwrap(),
            ],
            dir,
        );
        dir.join("ca.key")
    }

    /// `<file>.sig`: the base64 DER signature intent-sign writes.
    fn sign(key: &Path, file: &Path) {
        use base64::Engine;
        let der = key.with_extension("der");
        openssl(
            &[
                "dgst",
                "-sha256",
                "-sign",
                key.to_str().unwrap(),
                "-out",
                der.to_str().unwrap(),
                file.to_str().unwrap(),
            ],
            key.parent().unwrap(),
        );
        std::fs::write(
            format!("{}.sig", file.display()),
            base64::engine::general_purpose::STANDARD.encode(std::fs::read(der).unwrap()),
        )
        .unwrap();
    }

    #[test]
    fn an_intent_verifies_only_with_its_signature_and_its_committed_key() {
        let d = crate::testdir::path("goatbuilder-pins-verify-");
        let p = Paths::new(&d);
        let ca = "dev-unitverify-ecdsa-20260101";
        let intent = d.join("i.json");
        put(&d, "i.json", "{}\n");
        let doc = |ca: &str| json!({"ca_id": ca}).as_object().unwrap().clone();
        let v = verify_file(&p, &intent, &doc(ca));
        assert!(
            v.state == "failed"
                && v.detail.contains("has no detached signature")
                && v.ran.is_none(),
            "{}",
            v.detail
        );
        put(&d, "i.json.sig", "AAAA\n");
        for bad in ["", "a/b"] {
            let v = verify_file(&p, &intent, &doc(bad));
            assert!(
                v.state == "failed" && v.detail.contains("declares no usable ca_id"),
                "{bad}: {}",
                v.detail
            );
        }
        let v = verify_file(&p, &intent, &doc(ca));
        assert!(
            v.state == "failed" && v.detail.contains("is not committed"),
            "{}",
            v.detail
        );
        let pubkey = p.pubkey_dir().join(format!("{ca}.pem"));
        put(&d, &p.rel(&pubkey), "junk\n");
        let v = verify_file(&p, &intent, &doc(ca));
        assert!(
            v.state == "failed" && v.detail.contains("carries no PUBLIC KEY block"),
            "{}",
            v.detail
        );
        let key = keypair(&d.join("keys"), &pubkey);
        put(&d, "i.json.sig", "!!!\n");
        let v = verify_file(&p, &intent, &doc(ca));
        assert!(
            v.state == "failed" && v.detail.contains("is not base64"),
            "{}",
            v.detail
        );
        sign(&key, &intent);
        let v = verify_file(&p, &intent, &doc(ca));
        assert_eq!(v.state, "verified", "{}", v.detail);
        assert!(v.detail.contains(&format!("ca {ca}")), "{}", v.detail);
        assert!(
            v.ran.as_deref().is_some_and(
                |l| l.contains("dgst -sha256 -verify spki.pem -signature sig.der body")
            ),
            "{:?}",
            v.ran
        );
        put(&d, "i.json", "{\"x\": 1}\n");
        let v = verify_file(&p, &intent, &doc(ca));
        assert!(
            v.state == "failed" && v.detail.contains("FAILED signature verification"),
            "{}",
            v.detail
        );
        assert!(v.ran.is_some());
    }

    /// Two goatnets: g (m1) and h (m2, which opts in to `extra`), one CA, an
    /// allowlist of the two pin-shaped keys m1 defines outside pins.yml.
    fn verb_tree(ca: &str) -> crate::testdir::Held<PathBuf> {
        let d = crate::testdir::path("goatbuilder-pins-verb-");
        put(&d, "ops/pins/fleet-pins.yaml", &format!(
            "goatnets:\n  g:\n    members: [m1]\n    ca_id_var: goat_ca_id\n  h:\n    members: [m2]\n    ca_id_var: goat_ca_id\n    opt_in: [extra]\ncomponents:\n  alpha:\n    var: alpha_image\n    fleet: \"{}\"\n  extra:\n    var: extra_image\n    fleet: \"{}\"\n    opt_in: true\n",
            dg("a"), dg("e")
        ));
        put(
            &d,
            "ops/ansible/group_vars/m1/vars.yml",
            &format!("goat_ca_id: {ca}\nlegacy_image: \"l:1\"\nextra_image: \"e:1\"\n"),
        );
        put(
            &d,
            "ops/ansible/group_vars/m2/vars.yml",
            &format!("goat_ca_id: {ca}\n"),
        );
        put(&d, "ops/pins/parity-capabilities.yaml", "capabilities:\n  - var: goat_ca_id\n    why: the signing CA\nretired:\n  - var: old_image\n    why: gone\n");
        put(
            &d,
            "ops/pins/unmigrated-pins.txt",
            "# baseline: 2\nm1:extra_image\nm1:legacy_image\n",
        );
        let schema = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../ops/consistency/schema/intent-v1.schema.json"),
        )
        .unwrap();
        put(&d, "ops/consistency/schema/intent-v1.schema.json", &schema);
        d
    }

    fn details(r: &Report) -> Vec<String> {
        r.checks.iter().map(|c| c.detail.clone()).collect()
    }

    fn has(r: &Report, needle: &str) -> bool {
        r.checks.iter().any(|c| c.detail.contains(needle))
    }

    #[test]
    fn the_verb_writes_checks_and_refuses_on_a_synthetic_tree() {
        let ca = "dev-pinsverb-ecdsa-20260101";
        let d = verb_tree(ca);
        let p = Paths::new(&d);
        let rel = |r: &str| d.join(r);

        // regenerate (release, fastlane): every file written; only a changed intent is to re-sign.
        let reg = regenerate(&d).unwrap();
        assert_eq!(
            reg.wrote,
            vec![
                "ops/ansible/group_vars/m1/pins.yml",
                "ops/ansible/group_vars/m2/pins.yml",
                "ops/consistency/intent/g/intent.json",
                "ops/consistency/intent/h/intent.json"
            ]
        );
        assert_eq!(reg.changed_intents, vec!["g", "h"]);
        assert!(regenerate(&d).unwrap().changed_intents.is_empty());
        assert!(render_all(&d).unwrap().intents.iter().all(|i| !i.4));
        let pins_m1 = std::fs::read_to_string(rel("ops/ansible/group_vars/m1/pins.yml")).unwrap();
        assert!(
            pins_m1.contains(&format!("alpha_image: \"{}\"", dg("a")))
                && !pins_m1.contains("extra_image"),
            "{pins_m1}"
        );
        let intent_g =
            std::fs::read_to_string(rel("ops/consistency/intent/g/intent.json")).unwrap();
        let doc: Value = serde_json::from_str(&intent_g).unwrap();
        assert_eq!(doc["ca_id"], json!(ca));
        assert_eq!(
            doc["retired"],
            json!([{"var": "old_image", "why": "gone", "present_in": []}])
        );

        // write mode: a body that did not change says nothing about the signature.
        let r = run(&d, false).unwrap();
        assert!(
            r.ok && has(&r, "wrote ops/ansible/group_vars/m1/pins.yml")
                && has(
                    &r,
                    "wrote ops/consistency/intent/g/intent.json (serial 1, sha256:"
                ),
            "{:?}",
            details(&r)
        );
        assert!(!has(&r, "body changed"), "{:?}", details(&r));
        std::fs::remove_file(rel("ops/consistency/intent/g/intent.json")).unwrap();
        let r = run(&d, false).unwrap();
        assert_eq!(
            r.checks
                .iter()
                .filter(|c| c.detail.contains("body changed"))
                .count(),
            1,
            "{:?}",
            details(&r)
        );

        // signed: the check passes, and so does deploy's per-goatnet check.
        let key = keypair(&d.join("keys"), &p.pubkey_dir().join(format!("{ca}.pem")));
        for g in ["g", "h"] {
            sign(&key, &p.intent_path(g));
        }
        let r = run(&d, true).unwrap();
        assert!(r.ok, "{:?}", details(&r));
        assert!(details(&r).last().unwrap().starts_with("ok: fleet pins — 2 component(s) across 2 member group(s); 2/2 unmigrated pins allowlisted"), "{:?}", details(&r));
        let c = check_goatnet(&d, "g");
        assert!(
            c.why.is_empty() && c.detail.contains("signature valid") && c.ran.is_some(),
            "{:?}",
            c.why
        );
        assert!(check_goatnet(&d, "zz")
            .why
            .iter()
            .any(|w| w.contains("unknown goatnet")));

        // a hand-edited pins.yml
        let m2 = rel("ops/ansible/group_vars/m2/pins.yml");
        let kept = std::fs::read_to_string(&m2).unwrap();
        std::fs::write(&m2, format!("{kept}# x\n")).unwrap();
        let r = run(&d, true).unwrap();
        assert!(!r.ok && has(&r, "FAIL: ops/ansible/group_vars/m2/pins.yml is out of date with ops/pins/fleet-pins.yaml") && has(&r, "  -# x"), "{:?}", details(&r));
        assert!(check_goatnet(&d, "h")
            .why
            .iter()
            .any(|w| w.contains("ops/ansible/group_vars/m2/pins.yml is out of date")));
        assert!(
            check_goatnet(&d, "g").why.is_empty(),
            "another goatnet's member is not g's"
        );
        std::fs::write(m2, kept).unwrap();

        // a hand-edited intent
        let ig = p.intent_path("g");
        let kept = std::fs::read_to_string(&ig).unwrap();
        assert!(kept.contains("\"ttl_seconds\": 2592000"));
        std::fs::write(
            &ig,
            kept.replace("\"ttl_seconds\": 2592000", "\"ttl_seconds\": 2592001"),
        )
        .unwrap();
        let r = run(&d, true).unwrap();
        for needle in [
            "the file was hand-edited",
            "FAILED signature verification",
            "FAIL: ops/consistency/intent/g/intent.json is out of date with the tree.",
        ] {
            assert!(!r.ok && has(&r, needle), "{needle}: {:?}", details(&r));
        }
        let why = check_goatnet(&d, "g").why;
        assert_eq!(why.len(), 3, "{why:?}");
        std::fs::write(&ig, &kept).unwrap();

        // an unsigned intent, then none at all
        let sig = PathBuf::from(format!("{}.sig", ig.display()));
        let kept_sig = std::fs::read(&sig).unwrap();
        std::fs::remove_file(&sig).unwrap();
        assert!(has(&run(&d, true).unwrap(), "has no detached signature"));
        std::fs::remove_file(&ig).unwrap();
        let r = run(&d, true).unwrap();
        assert!(
            !r.ok
                && has(
                    &r,
                    "FAIL: ops/consistency/intent/g/intent.json is out of date with the tree."
                )
                && !has(&r, "has no detached signature"),
            "{:?}",
            details(&r)
        );
        assert_eq!(check_goatnet(&d, "g").why, vec!["ops/consistency/intent/g/intent.json is not there, or is not a JSON object: goatnet g has no signed intent".to_string()]);
        std::fs::write(ig, kept).unwrap();
        std::fs::write(sig, kept_sig).unwrap();
        assert!(run(&d, true).unwrap().ok);

        // the shrink-only tail
        let allow = rel("ops/pins/unmigrated-pins.txt");
        let tail = |text: &str| {
            std::fs::write(&allow, text).unwrap();
            run(&d, true).unwrap()
        };
        assert!(has(
            &tail("m1:extra_image\nm1:legacy_image\n"),
            "declares no `# baseline: <n>` line"
        ));
        assert!(has(
            &tail("# baseline: 1\nm1:extra_image\nm1:legacy_image\n"),
            "has 2 rows; baseline is 1 (it may only shrink)"
        ));
        assert!(tail("# baseline: 3\nm1:extra_image\nm1:legacy_image\n").ok);
        assert!(has(
            &tail("# baseline: 3\nm1:extra_image\nm1:gone_image\nm1:legacy_image\n"),
            "lists rows that no longer exist: m1:gone_image"
        ));
        assert!(has(
            &tail("# baseline: 2\nm1:extra_image\n"),
            "defines legacy_image (m1) outside the generated pins.yml"
        ));
        tail("# baseline: 2\nm1:extra_image\nm1:legacy_image\n");

        // a governed pin defined outside pins.yml
        let vars = rel("ops/ansible/group_vars/m1/vars.yml");
        let kept = std::fs::read_to_string(&vars).unwrap();
        std::fs::write(&vars, format!("{kept}alpha_image: \"a:x\"\n")).unwrap();
        assert!(has(
            &run(&d, true).unwrap(),
            "defines alpha_image (m1), which is GOVERNED by ops/pins/fleet-pins.yaml"
        ));
        std::fs::write(vars, kept).unwrap();
    }

    #[test]
    fn the_intent_body_carries_capabilities_retired_keys_and_only_its_members_ungoverned_keys() {
        let ca = "dev-pinsbody-ecdsa-20260101";
        let d = verb_tree(ca);
        let p = Paths::new(&d);
        put(&d, "ops/ansible/group_vars/all.yml", "old_image: x\n");
        put(&d, "ops/ansible/group_vars/m1/zz.yml", "old_image: y\n");
        let t = load_table(&p.table()).unwrap();
        let caps = json!({
            "capabilities": [{"var": "goat_ca_id", "why": "w"}],
            "node_shape": [{"var": "legacy_image", "why": "n"}],
            "retired": [{"var": "old_image", "why": "gone"}],
            "deviations": {"goat_ca_id": {"m1": {"reason": "r"}}},
        });
        let member_of = [
            ("m1".to_string(), "g".to_string()),
            ("m2".to_string(), "h".to_string()),
        ];
        let outside = [
            ("m2".to_string(), "x_image".to_string(), "p2".to_string()),
            ("m1".to_string(), "y_image".to_string(), "p1".to_string()),
        ];
        let allow: BTreeSet<String> = ["m1:y_image".to_string()].into();
        let body = build_body(&p, "g", &t, &caps, &member_of, &allow, &outside).unwrap();
        assert_eq!(body["ca_id"], json!(ca));
        assert_eq!(body["members"], json!(["m1"]));
        assert_eq!(
            body["components"]
                .as_array()
                .unwrap()
                .iter()
                .map(|c| c["name"].clone())
                .collect::<Vec<_>>(),
            vec![json!("alpha")]
        );
        assert_eq!(
            body["capabilities"][0]["declared"]["m1"]["reason"],
            json!("r")
        );
        assert_eq!(body["node_shape"][0]["var"], json!("legacy_image"));
        assert_eq!(
            body["retired"],
            json!([{"var": "old_image", "why": "gone", "present_in": ["m1", "group_vars/all.yml"]}])
        );
        assert_eq!(
            body["ungoverned"],
            json!([{"member": "m1", "var": "y_image", "source": "p1", "allowlisted": true}])
        );
        let sources = body["sources"].as_object().unwrap();
        assert!(
            sources.contains_key("ops/pins/fleet-pins.yaml")
                && sources.contains_key("ops/pins/parity-capabilities.yaml"),
            "{sources:?}"
        );
    }

    #[test]
    fn the_ca_key_is_the_override_or_the_state_dirs_named_ca() {
        let d = crate::testdir::path("goatbuilder-pins-cakey-");
        let i = d.join("intent.json");
        let w = |ca: &str| std::fs::write(&i, json!({"ca_id": ca}).to_string()).unwrap();
        // The override variable is read, never written: no test sets
        // GOAT_CA_KEY_PINS_CAKEY_NET, so the key path is derived from ca_id.
        let var = "GOAT_CA_KEY_PINS_CAKEY_NET";
        w("dev-meadow-ecdsa-20260101");
        let (k, v, ca) = ca_key_for(&i, "pins-cakey-net").unwrap();
        assert!(k.ends_with("/meadow/ca.key.age"), "{k}");
        assert_eq!(
            (v.as_str(), ca.as_str()),
            (var, "dev-meadow-ecdsa-20260101")
        );
        w("plain");
        assert!(ca_key_for(&i, "pins-cakey-net")
            .unwrap()
            .0
            .ends_with("/plain/ca.key.age"));
        w("dev--ecdsa-1");
        assert!(ca_key_for(&i, "pins-cakey-net")
            .err()
            .map(msg)
            .unwrap_or_default()
            .contains("cannot derive a CA name"));
        w("");
        assert!(ca_key_for(&i, "pins-cakey-net")
            .err()
            .map(msg)
            .unwrap_or_default()
            .contains("declares no ca_id"));
    }

    #[test]
    fn a_component_block_runs_from_its_head_to_the_next_component() {
        let s = "components:\n  a:\n    x: 1\n  b:\n    y: 2\n";
        let (a, b) = (s.find("  a:\n").unwrap(), s.find("  b:\n").unwrap());
        assert_eq!(component_block(s, "a"), Some((a, b)));
        assert_eq!(component_block(s, "b"), Some((b, s.len())));
        assert_eq!(component_block("  a:\n    x: 1\n", "a"), Some((0, 14)));
        assert_eq!(component_block(s, "zz"), None);
        assert_eq!(
            drop_value_deviation("      g:\n", "g"),
            "      g:\n",
            "a key on the last line has no value line to drop"
        );
        assert_eq!(
            drop_value_deviation(
                "      g:\n        value: x\n        reason: r\n      h:\n        absent: true\n",
                "g"
            ),
            "      h:\n        absent: true\n"
        );
    }

    #[test]
    fn move_fleet_keeps_an_absent_marker_before_a_value_and_the_keys_after_deviations() {
        let d = crate::testdir::path("goatbuilder-pins-move2-");
        let p = d.join("fleet-pins.yaml");
        let new = dg("n");
        std::fs::write(&p, format!(
            "components:\n  first:\n    var: first_image\n    fleet: \"{}\"\n  alpha:\n    var: alpha_image\n    fleet: \"{}\"\n    deviations:\n      h:\n        absent: true\n        reason: topology\n      g:\n        value: \"a:rc\"\n        reason: rc\n    note: kept\n  beta:\n    var: beta_image\n",
            dg("f"), dg("a")
        )).unwrap();
        let printed = edit_move_fleet(&p, "alpha", &new, &dg("a"), "why", "Ack").unwrap();
        assert_eq!(
            printed[0],
            "    deviations: cleared (absent: true markers PRESERVED — topology, not skew)"
        );
        let s = std::fs::read_to_string(p).unwrap();
        assert!(s.starts_with(&format!("components:\n  first:\n    var: first_image\n    fleet: \"{}\"\n  alpha:\n    var: alpha_image\n", dg("f"))), "{s}");
        assert!(s.contains(&format!("    fleet: \"{new}\"\n    deviations:\n      h:\n        absent: true\n        reason: topology\n    note: kept\n  beta:\n    var: beta_image\n")), "{s}");
        assert!(!s.contains("a:rc"), "{s}");
    }
}

#[cfg(test)]
mod verify_scratch_tests {
    //! openssl reads an intent's key, signature and body from a directory this
    //! process made for that one verification: a new name, this user only.
    use super::{verify_file, Paths};
    use std::process::Command;

    /// How many verifications in this process the planted names cover.
    const RUNS: u64 = 256;

    /// The paths in the temp directory a verification for `tag` would take if
    /// it named its directory from this process, `tag` and a count of the
    /// verifications before it: the test fills them before a verification runs.
    fn preexisting(tag: &str) -> Vec<std::path::PathBuf> {
        (0..RUNS)
            .map(|run| {
                std::env::temp_dir().join(format!(
                    "intent-verify-{}-{}-{run}",
                    std::process::id(),
                    tag
                ))
            })
            .collect()
    }

    fn openssl(args: &[&str]) {
        let o = Command::new("openssl").args(args).output().unwrap();
        assert!(
            o.status.success(),
            "openssl {args:?}: {}",
            String::from_utf8_lossy(&o.stderr)
        );
    }

    /// An EC key pair in `dir`: (private key path, public key PEM path).
    fn keypair(dir: &std::path::Path, name: &str) -> (std::path::PathBuf, std::path::PathBuf) {
        let (key, pem) = (
            dir.join(format!("{name}.key")),
            dir.join(format!("{name}.pem")),
        );
        openssl(&[
            "ecparam",
            "-name",
            "prime256v1",
            "-genkey",
            "-noout",
            "-out",
            key.to_str().unwrap(),
        ]);
        openssl(&[
            "ec",
            "-in",
            key.to_str().unwrap(),
            "-pubout",
            "-out",
            pem.to_str().unwrap(),
        ]);
        (key, pem)
    }

    fn sign_der(key: &std::path::Path, body: &std::path::Path, out: &std::path::Path) {
        openssl(&[
            "dgst",
            "-sha256",
            "-sign",
            key.to_str().unwrap(),
            "-out",
            out.to_str().unwrap(),
            body.to_str().unwrap(),
        ]);
    }

    /// A checkout holding one signed intent for CA `ca`: (checkout, intent path, document).
    fn signed_intent(
        ca: &str,
    ) -> (
        tempfile::TempDir,
        std::path::PathBuf,
        serde_json::Map<String, serde_json::Value>,
    ) {
        let repo = tempfile::tempdir().unwrap();
        let keys = tempfile::tempdir().unwrap();
        let p = Paths::new(repo.path());
        let (key, pem) = keypair(keys.path(), "ca");
        std::fs::create_dir_all(p.pubkey_dir()).unwrap();
        std::fs::copy(&pem, p.pubkey_dir().join(format!("{ca}.pem"))).unwrap();
        let intent = p.intent_path("zagros");
        std::fs::create_dir_all(intent.parent().unwrap()).unwrap();
        let doc: serde_json::Map<String, serde_json::Value> =
            serde_json::from_str(&format!("{{\"ca_id\":\"{ca}\"}}")).unwrap();
        std::fs::write(&intent, serde_json::to_string(&doc).unwrap()).unwrap();
        let der = keys.path().join("sig.der");
        sign_der(&key, &intent, &der);
        use base64::Engine;
        std::fs::write(
            intent.with_file_name("intent.json.sig"),
            base64::engine::general_purpose::STANDARD.encode(std::fs::read(&der).unwrap()) + "\n",
        )
        .unwrap();
        (repo, intent, doc)
    }

    /// Every entry under `dir`, by name: a symlink as its target, a file as its bytes.
    fn snapshot(dir: &std::path::Path) -> Vec<(String, String, Vec<u8>)> {
        let mut out: Vec<(String, String, Vec<u8>)> = std::fs::read_dir(dir)
            .unwrap()
            .flatten()
            .map(|e| {
                let name = e.file_name().to_string_lossy().into_owned();
                match std::fs::read_link(e.path()) {
                    Ok(t) => (name, format!("link {}", t.display()), Vec::new()),
                    Err(_) => (name, "file".into(), std::fs::read(e.path()).unwrap()),
                }
            })
            .collect();
        out.sort();
        out
    }

    fn assert_verifies_against_the_committed_key(ca: &str) {
        let (repo, intent, doc) = signed_intent(ca);
        let p = Paths::new(repo.path());
        let v = verify_file(&p, &intent, &doc);
        assert_eq!(v.state, "verified", "{}", v.detail);
        assert_eq!(
            v.ran
                .as_deref()
                .map(|l| l.ends_with("dgst -sha256 -verify spki.pem -signature sig.der body")),
            Some(true),
            "{:?}",
            v.ran
        );
        // The signature still decides: a changed body fails against the same key.
        std::fs::write(&intent, serde_json::to_string(&doc).unwrap() + " ").unwrap();
        assert_eq!(verify_file(&p, &intent, &doc).state, "failed");
    }

    #[test]
    fn a_preexisting_file_in_the_temp_dir_is_not_used() {
        let ca = "scratch-test-file";
        let planted = preexisting(ca);
        for p in &planted {
            std::fs::write(p, "not a directory").unwrap();
        }
        let r = std::panic::catch_unwind(|| assert_verifies_against_the_committed_key(ca));
        let after: Vec<_> = planted.iter().map(std::fs::read_to_string).collect();
        for p in &planted {
            std::fs::remove_file(p).unwrap();
        }
        r.unwrap();
        for a in after {
            assert_eq!(a.unwrap(), "not a directory");
        }
    }

    /// A directory in the temp dir holding a key pair and a signed body of its own,
    /// with spki.pem as a file or as a symlink to a file outside it.
    fn preexisting_directory_case(ca: &str, link: bool) {
        let planted = preexisting(ca);
        let other = tempfile::tempdir().unwrap();
        let (key, pem) = keypair(other.path(), "other");
        let body = other.path().join("body");
        std::fs::write(&body, "{\"ca_id\":\"other\"}").unwrap();
        sign_der(&key, &body, &other.path().join("sig.der"));
        for d in &planted {
            let _ = std::fs::remove_dir_all(d);
            std::fs::create_dir(d).unwrap();
            std::fs::copy(&body, d.join("body")).unwrap();
            std::fs::copy(other.path().join("sig.der"), d.join("sig.der")).unwrap();
            if link {
                #[cfg(unix)]
                std::os::unix::fs::symlink(&pem, d.join("spki.pem")).unwrap();
            } else {
                std::fs::copy(&pem, d.join("spki.pem")).unwrap();
            }
        }
        let before: Vec<_> = planted.iter().map(|d| snapshot(d)).collect();
        let pem_before = std::fs::read(&pem).unwrap();
        let r = std::panic::catch_unwind(|| assert_verifies_against_the_committed_key(ca));
        let after: Vec<_> = planted
            .iter()
            .map(|d| d.is_dir().then(|| snapshot(d)))
            .collect();
        let pem_after = std::fs::read(&pem).unwrap();
        for d in &planted {
            let _ = std::fs::remove_dir_all(d);
        }
        r.unwrap();
        for (a, b) in after.iter().zip(&before) {
            assert_eq!(a.as_ref(), Some(b), "a directory in the temp dir changed");
        }
        assert_eq!(pem_after, pem_before, "the file spki.pem links to changed");
    }

    #[test]
    fn a_preexisting_directory_in_the_temp_dir_is_not_used() {
        preexisting_directory_case("scratch-test-dir", false);
    }

    #[cfg(unix)]
    #[test]
    fn a_preexisting_directory_with_a_linked_key_is_not_used() {
        preexisting_directory_case("scratch-test-link", true);
    }
}
