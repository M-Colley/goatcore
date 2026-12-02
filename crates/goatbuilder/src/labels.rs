//! `goatbuilder labels`: the label sheet of a site's machines (ADR 1282 §7).
//!
//! Reads an INI inventory and its `group_vars`, holds every machine of the
//! named group to the ADR 1282 name (the rules `ops/ci/check-machine-names.py`
//! applies in CI), and writes one self-contained, print-ready HTML file per
//! paper size: a front label, a top label and a box label for each machine.
//!
//! The vocabulary (`ops/bootstrap/machine-names.yaml`) and the platforms
//! (`ops/bootstrap/hardware-classes.yaml`) belong to no deployment and are
//! carried in the binary; the inventory is the deployment's.
//!
//! Refusals: a name the check refuses (GB-473); a machine whose label cannot be
//! filled (GB-474: no `site_location`, no or an unknown `goat_model`, a model
//! outside the name's hardware tag, a `goat_mac` that is not a MAC); a file
//! that cannot be read or written (GB-254). Nothing is written on a refusal.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::{Path, PathBuf};

use anyhow::Result;
use serde_yaml::Value;

use crate::{Check, Report, EXIT_REFUSED};

const VOCABULARY: &str = include_str!("../../../ops/bootstrap/machine-names.yaml");
const HARDWARE: &str = include_str!("../../../ops/bootstrap/hardware-classes.yaml");

/// The inventory a checkout declares its machines in.
pub const DEFAULT_INVENTORY: &str = "ops/ansible/inventory/mgmt-hosts.ini";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Paper {
    Letter,
    A4,
}

impl Paper {
    fn css(self) -> &'static str {
        match self {
            Paper::Letter => "letter",
            Paper::A4 => "A4",
        }
    }
    fn file(self) -> &'static str {
        match self {
            Paper::Letter => "letter",
            Paper::A4 => "a4",
        }
    }
}

pub struct Options<'a> {
    /// The inventory group whose machines are labelled (directly or through children).
    pub group: &'a str,
    pub inventory: Option<&'a Path>,
    pub group_vars: Option<&'a Path>,
    pub papers: Vec<Paper>,
    pub out: &'a Path,
}

// ---------------------------------------------------------------- vocabulary

struct Role {
    paired: bool,
    words: String,
}

struct Tag {
    platforms: Vec<String>,
    port_case: String,
    port_os: String,
}

struct Vocabulary {
    envs: Vec<String>,
    roles: BTreeMap<String, Role>,
    hw: BTreeMap<String, Tag>,
    /// platform -> its `model` in hardware-classes.yaml
    models: BTreeMap<String, String>,
}

fn s(v: &Value) -> String {
    match v {
        Value::String(x) => x.clone(),
        Value::Number(n) => n.to_string(),
        Value::Bool(b) => b.to_string(),
        _ => String::new(),
    }
}

fn vocabulary() -> Vocabulary {
    let v: Value =
        serde_yaml::from_str(VOCABULARY).expect("the embedded machine-names.yaml parses");
    let h: Value =
        serde_yaml::from_str(HARDWARE).expect("the embedded hardware-classes.yaml parses");
    let envs = v["envs"]
        .as_sequence()
        .map(|q| q.iter().map(s).collect())
        .unwrap_or_default();
    let mut roles = BTreeMap::new();
    for (k, r) in v["roles"].as_mapping().into_iter().flatten() {
        roles.insert(
            s(k),
            Role {
                paired: r["paired"].as_bool().unwrap_or(false),
                words: s(&r["words"]),
            },
        );
    }
    let mut hw = BTreeMap::new();
    for (k, t) in v["hw"].as_mapping().into_iter().flatten() {
        hw.insert(
            s(k),
            Tag {
                platforms: t["platforms"]
                    .as_sequence()
                    .map(|q| q.iter().map(s).collect())
                    .unwrap_or_default(),
                port_case: s(&t["port"]["case"]),
                port_os: s(&t["port"]["os"]),
            },
        );
    }
    let mut models = BTreeMap::new();
    for (k, p) in h["platforms"].as_mapping().into_iter().flatten() {
        models.insert(s(k), s(&p["model"]));
    }
    Vocabulary {
        envs,
        roles,
        hw,
        models,
    }
}

// ----------------------------------------------------------------- inventory

#[derive(Default)]
struct Host {
    vars: HashMap<String, String>,
    groups: BTreeSet<String>,
    line: usize,
}

#[derive(Default)]
struct Inventory {
    /// In file order.
    hosts: Vec<(String, Host)>,
    group_vars: HashMap<String, HashMap<String, String>>,
    parents: HashMap<String, BTreeSet<String>>,
}

fn unquote(raw: &str) -> String {
    let r = raw.trim();
    let b = r.as_bytes();
    if b.len() >= 2 && b[0] == b[b.len() - 1] && (b[0] == b'"' || b[0] == b'\'') {
        return r[1..r.len() - 1].to_string();
    }
    r.to_string()
}

/// `key=value` pairs of a host line; a value may be quoted.
fn assignments(text: &str) -> HashMap<String, String> {
    let re = regex::Regex::new(r#"(\w+)=("[^"]*"|'[^']*'|\S+)"#).expect("static regex");
    re.captures_iter(text)
        .map(|c| (c[1].to_string(), unquote(&c[2])))
        .collect()
}

fn parse_inventory(path: &Path, text: &str) -> Result<Inventory> {
    let header = regex::Regex::new(r"^\[([^\]:]+)(?::(vars|children))?\]$").expect("static regex");
    let mut inv = Inventory::default();
    let mut section: Option<(String, String)> = None;
    for (i, line) in text.lines().enumerate() {
        let t = line.trim();
        if t.is_empty() || t.starts_with('#') || t.starts_with(';') {
            continue;
        }
        if let Some(c) = header.captures(t) {
            let g = c[1].to_string();
            inv.group_vars.entry(g.clone()).or_default();
            section = Some((g, c.get(2).map_or("hosts", |m| m.as_str()).to_string()));
            continue;
        }
        let Some((g, kind)) = &section else {
            return Err(goat_errors::coded(
                "GB-254",
                format!("{}:{}: a line before any [group]", path.display(), i + 1),
            )
            .into());
        };
        match kind.as_str() {
            "vars" => {
                let (k, v) = t.split_once('=').unwrap_or((t, ""));
                inv.group_vars
                    .entry(g.clone())
                    .or_default()
                    .insert(k.trim().to_string(), unquote(v));
            }
            "children" => {
                let child = t.split_whitespace().next().unwrap_or("").to_string();
                inv.parents.entry(child).or_default().insert(g.clone());
            }
            _ => {
                let (name, rest) = t.split_once(char::is_whitespace).unwrap_or((t, ""));
                let at = match inv.hosts.iter().position(|(n, _)| n == name) {
                    Some(p) => p,
                    None => {
                        inv.hosts.push((
                            name.to_string(),
                            Host {
                                line: i + 1,
                                ..Host::default()
                            },
                        ));
                        inv.hosts.len() - 1
                    }
                };
                let h = &mut inv.hosts[at].1;
                h.groups.insert(g.clone());
                h.vars.extend(assignments(rest));
            }
        }
    }
    Ok(inv)
}

/// `group_vars/<group>.yml`, then `group_vars/<group>/*.yml` in name order.
fn read_group_vars_dir(dir: Option<&Path>, group: &str) -> Result<HashMap<String, String>> {
    let mut found = HashMap::new();
    let Some(d) = dir else { return Ok(found) };
    let mut files = Vec::new();
    let one = d.join(format!("{group}.yml"));
    if one.is_file() {
        files.push(one);
    }
    let sub = d.join(group);
    if sub.is_dir() {
        let mut more: Vec<PathBuf> = std::fs::read_dir(&sub)
            .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", sub.display())))?
            .filter_map(|e| e.ok().map(|e| e.path()))
            .filter(|p| p.extension().is_some_and(|x| x == "yml"))
            .collect();
        more.sort();
        files.extend(more);
    }
    for f in files {
        let text = std::fs::read_to_string(&f)
            .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", f.display())))?;
        let v: Value = serde_yaml::from_str(&text).map_err(|e| {
            goat_errors::coded("GB-254", format!("{}: cannot parse: {e}", f.display()))
        })?;
        for (k, val) in v.as_mapping().into_iter().flatten() {
            found.insert(s(k), s(val));
        }
    }
    Ok(found)
}

/// Each group the host is in, directly or through children, with its depth
/// (a direct group is 0, its parent 1, ...).
fn group_depths(
    groups: &BTreeSet<String>,
    parents: &HashMap<String, BTreeSet<String>>,
) -> BTreeMap<String, usize> {
    let mut depth: BTreeMap<String, usize> = BTreeMap::new();
    let mut frontier: Vec<(String, usize)> = groups.iter().map(|g| (g.clone(), 0)).collect();
    while let Some((g, d)) = frontier.pop() {
        if depth.get(&g).is_some_and(|&have| have >= d) {
            continue;
        }
        depth.insert(g.clone(), d);
        for p in parents.get(&g).into_iter().flatten() {
            frontier.push((p.clone(), d + 1));
        }
    }
    depth
}

/// The host's variables: `all` lowest, then its groups from the farthest
/// parent to its own groups, each group's `[g:vars]` then its group_vars
/// files, then the host's own line.
fn host_vars(h: &Host, inv: &Inventory, gv: Option<&Path>) -> Result<HashMap<String, String>> {
    let mut layers: Vec<(String, usize)> =
        group_depths(&h.groups, &inv.parents).into_iter().collect();
    layers.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
    layers.insert(0, ("all".into(), usize::MAX));
    let mut merged = HashMap::new();
    for (g, _) in layers {
        if let Some(v) = inv.group_vars.get(&g) {
            merged.extend(v.clone());
        }
        merged.extend(read_group_vars_dir(gv, &g)?);
    }
    merged.extend(h.vars.clone());
    Ok(merged)
}

/// A value the check can read: set, not blank and not a Jinja expression.
fn literal<'a>(hv: &'a HashMap<String, String>, key: &str) -> Option<&'a str> {
    let v = hv.get(key)?.trim();
    (!v.is_empty() && !v.contains("{{") && !v.contains("{%")).then_some(v)
}

// --------------------------------------------------------------------- names

fn field(f: &str) -> bool {
    !f.is_empty()
        && f.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
}

fn number(slot: &str) -> bool {
    slot.len() == 2 && slot.bytes().all(|b| b.is_ascii_digit()) && slot != "00"
}

/// Why `name` is refused for a host with variables `hv` (empty: it passes).
/// The same rules, in the same words, as ops/ci/check-machine-names.py.
fn check_name(name: &str, hv: &HashMap<String, String>, v: &Vocabulary) -> Vec<String> {
    let mut problems = Vec::new();
    if name.len() > 63 {
        problems.push(format!(
            "is {} characters; a host name is at most 63",
            name.len()
        ));
    }
    let fields: Vec<&str> = name.split('-').collect();
    if fields.len() != 5 || !fields.iter().all(|f| field(f)) {
        problems.push("is not <role>-<a|b|nn>-<env>-<site>-<hw>: five lower-case [a-z0-9] fields joined by '-'".into());
        return problems;
    }
    let (role, slot, env, site, hw) = (fields[0], fields[1], fields[2], fields[3], fields[4]);
    match v.roles.get(role) {
        None => problems.push(format!(
            "role '{role}' is not in ops/bootstrap/machine-names.yaml (add it there, or use one of: {})",
            v.roles.keys().cloned().collect::<Vec<_>>().join(", ")
        )),
        Some(r) if r.paired => {
            if slot != "a" && slot != "b" {
                problems.push(format!("role {role} is paired: its slot is a or b, not '{slot}'"));
            } else {
                match literal(hv, "router_role") {
                    None => problems.push(format!("role {role} is paired: declare router_role=A or router_role=B for this host")),
                    Some(rr) if rr.to_lowercase() != slot => problems.push(format!("slot '{slot}' does not match router_role={rr}")),
                    Some(_) => {}
                }
            }
        }
        Some(_) => {
            if !number(slot) {
                problems.push(format!("role {role} is not paired: its slot is two digits from 01, not '{slot}'"));
            }
        }
    }
    if !v.envs.iter().any(|e| e == env) {
        problems.push(format!("env '{env}' is not one of {}", v.envs.join(", ")));
    }
    match literal(hv, "goatnet_rung") {
        None => problems.push("declare goatnet_rung (dev, preprod, prod or lab) for the goatnet in the site's variables".into()),
        Some(rung) if rung != env => problems.push(format!("env '{env}' is not goatnet_rung={rung}")),
        Some(_) => {}
    }
    let (code, source) = match literal(hv, "site_name_code") {
        Some(c) => (Some(c), "site_name_code"),
        None => (literal(hv, "site_id"), "site_id"),
    };
    match code {
        None => problems.push("declare site_name_code (or site_id) in the site's variables".into()),
        Some(c) if c != site => problems.push(format!("site '{site}' is not {source}={c}")),
        Some(_) => {}
    }
    if !v.hw.contains_key(hw) {
        problems.push(format!(
            "hardware tag '{hw}' is not in ops/bootstrap/machine-names.yaml (one of: {})",
            v.hw.keys().cloned().collect::<Vec<_>>().join(", ")
        ));
    }
    problems
}

fn mac(m: &str) -> bool {
    let parts: Vec<&str> = m.split(':').collect();
    parts.len() == 6
        && parts.iter().all(|p| {
            p.len() == 2
                && p.bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        })
}

// -------------------------------------------------------------------- labels

#[derive(Debug, Clone, PartialEq, Eq)]
struct Label {
    name: String,
    host_today: Option<String>,
    words: String,
    env: String,
    site: String,
    location: String,
    port: String,
    mac: Option<String>,
    platform: String,
    model: String,
    serial: Option<String>,
}

fn port_words(t: &Tag) -> String {
    match (t.port_case.as_str(), t.port_os.as_str()) {
        ("", _) => "persistent wired port".into(),
        (c, "") => c.to_string(),
        (c, o) => format!("case {c} ({o})"),
    }
}

/// Every machine of `group`, held to the name and the label's needs.
fn collect(
    inv_path: &Path,
    text: &str,
    gv: Option<&Path>,
    group: &str,
    v: &Vocabulary,
) -> Result<Vec<Label>> {
    let inv = parse_inventory(inv_path, text)?;
    let mut name_refusals = Vec::new();
    let mut label_refusals = Vec::new();
    let mut seen: HashMap<String, String> = HashMap::new();
    let mut labels = Vec::new();
    let mut in_group = 0;
    for (host, h) in &inv.hosts {
        if !group_depths(&h.groups, &inv.parents).contains_key(group) {
            continue;
        }
        let hv = host_vars(h, &inv, gv)?;
        if literal(&hv, "ansible_connection") == Some("local") {
            continue;
        }
        in_group += 1;
        let canonical = literal(&hv, "machine_canonical_name").map(str::to_string);
        let name = canonical.clone().unwrap_or_else(|| host.clone());
        let at = format!(
            "{}:{}: {}",
            inv_path.display(),
            h.line,
            if name == *host {
                host.clone()
            } else {
                format!("{host} (machine_canonical_name {name})")
            }
        );
        if let Some(other) = seen.get(&name).filter(|o| *o != host) {
            name_refusals.push(format!("{at}: the name is also {other}'s"));
        }
        seen.entry(name.clone()).or_insert_with(|| host.clone());
        let problems = check_name(&name, &hv, v);
        if !problems.is_empty() {
            name_refusals.extend(problems.into_iter().map(|p| format!("{at}: {p}")));
            continue;
        }
        let f: Vec<&str> = name.split('-').collect();
        let tag = &v.hw[f[4]];
        let mut why = Vec::new();
        let location = literal(&hv, "site_location").map(str::to_string);
        if location.is_none() {
            why.push(
                "declare site_location (the place in words) in the site's variables".to_string(),
            );
        }
        let platform = literal(&hv, "goat_model").map(str::to_string);
        match &platform {
            None => why.push(format!(
                "declare goat_model, one of the {} platforms: {}",
                f[4],
                if tag.platforms.is_empty() {
                    "none yet (add the platform to the tag in ops/bootstrap/machine-names.yaml)"
                        .to_string()
                } else {
                    tag.platforms.join(", ")
                }
            )),
            Some(p) if !v.models.contains_key(p) => why.push(format!(
                "goat_model '{p}' is not a platform of ops/bootstrap/hardware-classes.yaml"
            )),
            Some(p) if !tag.platforms.iter().any(|x| x == p) => why.push(format!(
                "goat_model '{p}' is not a platform of the hardware tag {} (its platforms: {})",
                f[4],
                if tag.platforms.is_empty() {
                    "none".to_string()
                } else {
                    tag.platforms.join(", ")
                }
            )),
            Some(_) => {}
        }
        let mac_value = literal(&hv, "goat_mac").map(str::to_lowercase);
        if let Some(m) = mac_value.as_deref().filter(|m| !mac(m)) {
            why.push(format!(
                "goat_mac '{m}' is not six two-digit hex fields joined by ':'"
            ));
        }
        if !why.is_empty() {
            label_refusals.extend(why.into_iter().map(|w| format!("{at}: {w}")));
            continue;
        }
        let platform = platform.unwrap_or_default();
        labels.push(Label {
            host_today: canonical.is_some().then(|| host.clone()),
            words: v.roles[f[0]].words.clone(),
            env: f[2].to_string(),
            site: f[3].to_string(),
            location: location.unwrap_or_default(),
            port: port_words(tag),
            mac: mac_value,
            model: v.models.get(&platform).cloned().unwrap_or_default(),
            platform,
            serial: literal(&hv, "goat_serial").map(str::to_string),
            name,
        });
    }
    if in_group == 0 {
        return Err(goat_errors::coded("GB-473", format!("{}: the group {group} has no machine (no host in it, directly or through its children). Nothing was written", inv_path.display())).into());
    }
    if !name_refusals.is_empty() {
        return Err(goat_errors::coded(
            "GB-473",
            format!("{} name(s) refused by ADR 1282 (<role>-<a|b|nn>-<env>-<site>-<hw>). Nothing was written:\n  {}", name_refusals.len(), name_refusals.join("\n  ")),
        )
        .into());
    }
    if !label_refusals.is_empty() {
        return Err(goat_errors::coded(
            "GB-474",
            format!(
                "{} machine label(s) cannot be filled. Nothing was written:\n  {}",
                label_refusals.len(),
                label_refusals.join("\n  ")
            ),
        )
        .into());
    }
    Ok(labels)
}

// ---------------------------------------------------------------------- html

fn esc(t: &str) -> String {
    t.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}

const BLANK: &str = "<span class=\"blank\">&nbsp;</span>";

fn label_html(l: &Label, place: &str, boxed: bool) -> String {
    let mut o = format!(
        "<div class=\"label\"><div class=\"where\">{}</div>",
        esc(place)
    );
    o += &format!("<div class=\"name\">{}</div>", esc(&l.name));
    o += &format!("<div class=\"line\">{}</div>", esc(&l.words));
    o += &format!(
        "<div class=\"line\">rung {} &middot; site {} &middot; {}</div>",
        esc(&l.env),
        esc(&l.site),
        esc(&l.location)
    );
    o += &format!(
        "<div class=\"line\">{} MAC: {}</div>",
        esc(&l.port),
        l.mac.as_deref().map_or(BLANK.to_string(), esc)
    );
    if let Some(h) = &l.host_today {
        o += &format!(
            "<div class=\"line\">host name today: <b>{}</b></div>",
            esc(h)
        );
    }
    if boxed {
        o += &format!(
            "<div class=\"line\">model: {} ({})</div>",
            esc(&l.model),
            esc(&l.platform)
        );
        o += &format!(
            "<div class=\"line\">serial: {}</div>",
            l.serial.as_deref().map_or(BLANK.to_string(), esc)
        );
    }
    o + "</div>"
}

const CSS: &str = "* { box-sizing: border-box; }
body { font-family: \"DejaVu Sans\", Arial, sans-serif; color: #000; margin: 0; }
h1 { font-size: 14pt; margin: 0 0 2mm; }
p.note { font-size: 9pt; margin: 0 0 4mm; }
table.sum { border-collapse: collapse; font-size: 9pt; width: 100%; margin-bottom: 4mm; }
table.sum th, table.sum td { border: 0.3mm solid #000; padding: 1mm 1.5mm; text-align: left; vertical-align: top; }
.machine { break-inside: avoid; page-break-inside: avoid; margin-bottom: 5mm; }
.machine h2 { font-size: 10pt; margin: 0 0 1.5mm; }
.row { display: flex; gap: 4mm; flex-wrap: wrap; }
.label { width: 88mm; min-height: 38mm; border: 0.5mm dashed #000; padding: 2.5mm 3mm; }
.where { font-size: 7pt; text-transform: uppercase; letter-spacing: 0.3mm; }
.name { font-family: \"DejaVu Sans Mono\", \"Courier New\", monospace; font-weight: bold; font-size: 13pt; margin: 1mm 0; word-break: break-all; }
.line { font-size: 8.5pt; margin: 0.6mm 0; }
.blank { display: inline-block; border-bottom: 0.3mm solid #000; min-width: 34mm; }
";

fn sheet(labels: &[Label], group: &str, paper: Paper) -> String {
    let title = format!("Machine labels: {group}");
    let mut o = format!(
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\"><title>{t}</title>\n<style>@page {{ size: {p}; margin: 10mm; }}\n{CSS}</style></head><body>\n<h1>{t}</h1>\n",
        t = esc(&title),
        p = paper.css()
    );
    o += "<p class=\"note\">Names per ADR 1282. Print on durable (laminated) label-printer tape, or print and laminate. \
          The front and top labels go on the case and the box label on its box, at unboxing. \
          A blank MAC line is filled once the platform engineer has matched the MAC to the name from the installer's boot log; \
          then send one photo per labelled machine.</p>\n";
    o += "<table class=\"sum\"><tr><th>Name</th><th>Host name today</th><th>Role</th><th>Model</th><th>Port</th><th>MAC</th></tr>\n";
    for l in labels {
        o += &format!(
            "<tr><td><code>{}</code></td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>\n",
            esc(&l.name),
            esc(l.host_today.as_deref().unwrap_or("")),
            esc(&l.words),
            esc(&l.platform),
            esc(&l.port),
            esc(l.mac.as_deref().unwrap_or(""))
        );
    }
    o += "</table>\n";
    for l in labels {
        o += &format!(
            "<div class=\"machine\"><h2>{}</h2><div class=\"row\">",
            esc(&l.name)
        );
        o += &label_html(l, "case front", false);
        o += &label_html(l, "case top", false);
        o += &label_html(l, "box", true);
        o += "</div></div>\n";
    }
    o + "</body></html>\n"
}

// ----------------------------------------------------------------------- run

pub fn run(repo: &Path, o: &Options) -> Result<Report> {
    let inv_path = o
        .inventory
        .map(Path::to_path_buf)
        .unwrap_or_else(|| repo.join(DEFAULT_INVENTORY));
    let text = std::fs::read_to_string(&inv_path)
        .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", inv_path.display())))?;
    let gv = match o.group_vars {
        Some(d) => Some(d.to_path_buf()),
        None => inv_path
            .parent()
            .and_then(Path::parent)
            .map(|p| p.join("group_vars"))
            .filter(|p| p.is_dir()),
    };
    let labels = collect(&inv_path, &text, gv.as_deref(), o.group, &vocabulary())?;
    let blank = labels.iter().filter(|l| l.mac.is_none()).count();
    let mut checks = vec![Check {
        name: "names".into(),
        ok: true,
        detail: format!(
            "{} machine(s) of {} named by ADR 1282; {} with a blank MAC line",
            labels.len(),
            o.group,
            blank
        ),
        fix: None,
    }];
    for p in &o.papers {
        let file = o.out.join(format!("labels-{}-{}.html", o.group, p.file()));
        std::fs::write(&file, sheet(&labels, o.group, *p))
            .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", file.display())))?;
        checks.push(Check {
            name: format!("sheet {}", p.file()),
            ok: true,
            detail: format!("wrote {}", file.display()),
            fix: None,
        });
    }
    Ok(Report::new("labels", checks, EXIT_REFUSED))
}

#[cfg(test)]
mod tests {
    use super::*;

    const SITE: &str = "[zagros_site:vars]\nsite_id=zagros\nsite_name_code=north\ngoatnet_rung=lab\nsite_location=\"north hall, rack 2\"\n";

    fn inv(hosts: &str, extra_vars: &str) -> String {
        format!("[zagros_relay_hosts]\n{hosts}\n[zagros_site:children]\nzagros_relay_hosts\n{SITE}{extra_vars}")
    }

    fn run_on(text: &str) -> Result<Vec<Label>> {
        collect(
            Path::new("hosts.ini"),
            text,
            None,
            "zagros_site",
            &vocabulary(),
        )
    }

    fn err(text: &str) -> (String, String) {
        let e = run_on(text).expect_err("refused");
        let code = e
            .downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.clone())
            .unwrap_or_default();
        (code, format!("{e:#}"))
    }

    #[test]
    fn the_embedded_vocabulary_covers_the_hardware_it_names() {
        let v = vocabulary();
        assert!(v.roles["core"].paired && !v.roles["relay"].paired);
        for (tag, t) in &v.hw {
            for p in &t.platforms {
                assert!(
                    v.models.contains_key(p),
                    "tag {tag} names {p}, which hardware-classes.yaml lacks"
                );
            }
        }
    }

    /// The refusals of ops/ci/check-machine-names.py's self-test, one by one:
    /// the two checks hold a name to the same rules.
    #[test]
    fn each_name_the_ci_check_refuses_is_refused() {
        let x50 = format!("relay-01-lab-north-{}", "x".repeat(50));
        let cases: &[(&str, &str, &str)] = &[
            ("zagros-core-a", "", "five lower-case"),
            ("Core-a-lab-north-karbon router_role=A", "", "five lower-case"),
            ("core-a-lab-north-karbon-x router_role=A", "", "five lower-case"),
            ("db-01-lab-north-karbon", "", "role 'db'"),
            ("core-01-lab-north-karbon router_role=A", "", "its slot is a or b"),
            ("core-a-lab-north-karbon", "", "declare router_role"),
            ("core-b-lab-north-karbon router_role=A", "", "does not match router_role=A"),
            ("relay-a-lab-north-vm", "", "two digits"),
            ("relay-00-lab-north-vm", "", "two digits"),
            ("relay-1-lab-north-vm", "", "two digits"),
            ("relay-01-qa-north-vm", "", "env 'qa' is not one of"),
            ("relay-01-prod-north-vm", "", "is not goatnet_rung=lab"),
            ("relay-01-lab-south-vm", "", "is not site_name_code=north"),
            ("relay-01-lab-north-vm", "[zagros_relay_hosts:vars]\ngoatnet_rung=\n", "declare goatnet_rung"),
            ("relay-01-lab-north-vm", "[zagros_relay_hosts:vars]\ngoatnet_rung={{ rung }}\n", "declare goatnet_rung"),
            ("relay-01-lab-zagros-vm", "[zagros_relay_hosts:vars]\nsite_name_code=south\n", "is not site_name_code=south"),
            ("relay-01-lab-north-toaster", "", "hardware tag 'toaster'"),
            ("relay-01-lab-north-vm goat_model=ec2\nother machine_canonical_name=relay-01-lab-north-vm", "", "the name is also"),
            ("old machine_canonical_name=relay-a-lab-north-vm", "", "two digits"),
            (x50.as_str(), "", "at most 63"),
        ];
        for (hosts, extra, frag) in cases {
            let (code, msg) = err(&inv(hosts, extra));
            assert_eq!(code, "GB-473", "{hosts}: {msg}");
            assert!(
                msg.contains(frag) && msg.contains("Nothing was written"),
                "{hosts}: expected {frag:?} in {msg}"
            );
        }
    }

    #[test]
    fn a_missing_site_code_is_refused() {
        let text = "[zagros_relay_hosts]\nrelay-01-lab-north-vm goat_model=ec2\n[zagros_relay_hosts:vars]\ngoatnet_rung=lab\nsite_location=x\n";
        let e = collect(
            Path::new("h.ini"),
            text,
            None,
            "zagros_relay_hosts",
            &vocabulary(),
        )
        .expect_err("refused");
        assert!(format!("{e:#}").contains("declare site_name_code"), "{e:#}");
    }

    #[test]
    fn a_group_with_no_machine_is_refused() {
        let (code, msg) =
            err("[zagros_site:vars]\nsite_id=zagros\n[other]\nrelay-01-lab-north-vm\n");
        assert_eq!(code, "GB-473");
        assert!(msg.contains("has no machine"), "{msg}");
    }

    #[test]
    fn a_label_that_cannot_be_filled_is_refused() {
        let cases: &[(&str, &str)] = &[
            (
                "relay-01-lab-north-vm",
                "declare goat_model, one of the vm platforms: ec2",
            ),
            (
                "relay-01-lab-north-vm goat_model=toaster",
                "goat_model 'toaster' is not a platform of ops/bootstrap/hardware-classes.yaml",
            ),
            (
                "relay-01-lab-north-vm goat_model=rpi5",
                "is not a platform of the hardware tag vm",
            ),
            (
                "relay-01-lab-north-nuc goat_model=ec2",
                "is not a platform of the hardware tag nuc (its platforms: none)",
            ),
            (
                "relay-01-lab-north-vm goat_model=ec2 goat_mac=0a:0b",
                "is not six two-digit hex fields",
            ),
        ];
        for (hosts, frag) in cases {
            let (code, msg) = err(&inv(hosts, ""));
            assert_eq!(code, "GB-474", "{hosts}: {msg}");
            assert!(msg.contains(frag), "{hosts}: expected {frag:?} in {msg}");
        }
        let no_place = "[zagros_relay_hosts]\nrelay-01-lab-north-vm goat_model=ec2\n[zagros_relay_hosts:vars]\nsite_id=north\ngoatnet_rung=lab\n";
        let e = collect(
            Path::new("h.ini"),
            no_place,
            None,
            "zagros_relay_hosts",
            &vocabulary(),
        )
        .expect_err("refused");
        assert!(format!("{e:#}").contains("declare site_location"), "{e:#}");
    }

    #[test]
    fn a_machine_gets_its_label_lines() {
        let m = ["00", "00", "5E", "00", "53", "01"].join(":");
        let text = inv(
            &format!("relay-01-lab-north-vm goat_model=ec2 goat_mac={m} goat_serial=SN1\nold-relay goat_model=ec2 machine_canonical_name=relay-02-lab-north-vm\nlocalhost ansible_connection=local"),
            "",
        );
        let l = run_on(&text).expect("labels");
        assert_eq!(l.len(), 2, "localhost is not a machine");
        assert_eq!(l[0].name, "relay-01-lab-north-vm");
        assert_eq!(l[0].mac.as_deref(), Some(m.to_lowercase().as_str()));
        assert_eq!(
            (
                l[0].location.as_str(),
                l[0].words.as_str(),
                l[0].serial.as_deref()
            ),
            ("north hall, rack 2", "mesh relay", Some("SN1"))
        );
        assert_eq!(
            (
                l[1].name.as_str(),
                l[1].host_today.as_deref(),
                l[1].mac.as_deref()
            ),
            ("relay-02-lab-north-vm", Some("old-relay"), None)
        );
        let page = sheet(&l, "zagros_site", Paper::A4);
        assert!(
            page.contains("size: A4;")
                && page.contains("host name today: <b>old-relay</b>")
                && page.contains("north hall, rack 2"),
            "{page}"
        );
        assert_eq!(
            page.matches("class=\"label\"").count(),
            6,
            "front, top and box per machine"
        );
    }

    #[test]
    fn a_karbon_label_names_its_case_port() {
        let text = "[zagros_hosts]\ncore-a-lab-north-karbon router_role=A goat_model=karbon-801\n[zagros_hosts:vars]\nsite_id=north\ngoatnet_rung=lab\nsite_location=bench\n";
        let l = collect(
            Path::new("h.ini"),
            text,
            None,
            "zagros_hosts",
            &vocabulary(),
        )
        .expect("labels");
        assert_eq!(l[0].port, "case port 1 (enp5s0)");
        assert!(l[0].model.contains("Karbon"), "{}", l[0].model);
    }

    #[test]
    fn group_vars_layer_child_over_parent_and_host_over_group() {
        let d = tempfile::tempdir().unwrap();
        let gv = d.path().join("group_vars");
        std::fs::create_dir_all(gv.join("zagros_site")).unwrap();
        std::fs::write(
            gv.join("zagros_site/vars.yml"),
            "site_id: zagros\ngoatnet_rung: prod\nsite_location: hall\n",
        )
        .unwrap();
        std::fs::write(
            gv.join("zagros_obs_hosts.yml"),
            "goatnet_rung: dev\ngoat_model: karbon-802\n",
        )
        .unwrap();
        let text = "[zagros_obs_hosts]\nobs-a-dev-zagros-karbon router_role=A\n[zagros_hosts]\ncore-a-prod-zagros-karbon router_role=A goat_model=karbon-801\n[zagros_site:children]\nzagros_obs_hosts\nzagros_hosts\n";
        let l = collect(
            Path::new("h.ini"),
            text,
            Some(&gv),
            "zagros_site",
            &vocabulary(),
        )
        .expect("labels");
        assert_eq!(
            l.iter()
                .map(|x| (x.name.as_str(), x.platform.as_str()))
                .collect::<Vec<_>>(),
            [
                ("obs-a-dev-zagros-karbon", "karbon-802"),
                ("core-a-prod-zagros-karbon", "karbon-801")
            ]
        );
    }

    #[test]
    fn text_is_escaped() {
        let text = inv("relay-01-lab-north-vm goat_model=ec2 goat_serial=<b>", "");
        let page = sheet(&run_on(&text).unwrap(), "g", Paper::Letter);
        assert!(
            page.contains("serial: &lt;b&gt;") && !page.contains("serial: <b>"),
            "{page}"
        );
    }
}
