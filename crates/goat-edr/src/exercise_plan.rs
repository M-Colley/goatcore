//! The runner's planning step for a controlled exercise
//! (docs/design/endpoint-detection.md, "Controlled exercises", step 1): read
//! the scenarios from `tests/edr-scenarios/<id>/scenario.yaml`, drop each
//! scenario a named host cannot see, and size the run's window from the holds
//! of the scenarios that remain, an osquery scenario's from its query's
//! interval on that host's own schedule.
//!
//! What a host can see is given to [`plan`] as a [`HostView`]: the sensors
//! the host's `/etc/goat-edr/sensors.d` names and the intervals of its osquery
//! schedule. Reading those from the host is the runner's work, not this
//! module's.

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use anyhow::{bail, Context, Result};
use serde::Deserialize;

use crate::event::SensorName;
use crate::exercise::{window_secs, Assignment, Hold};

/// The file in a scenario's directory that describes it.
pub const SCENARIO_FILE: &str = "scenario.yaml";

/// The script in a scenario's directory that does its act.
pub const RUN_SCRIPT: &str = "run.sh";

/// Where `run.sh` puts the tag, so a sensor records it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TagIn {
    Cmdline,
    Path,
    User,
}

/// A point on the way from the act to the page that the report checks.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Hop {
    Sensor,
    Event,
    Finding,
    Series,
    Page,
}

/// The sensor, and for osquery the scheduled query, that must see the act.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Requires {
    pub sensor: SensorName,
    /// The osquery schedule's query name; given exactly when `sensor` is
    /// `osquery`.
    #[serde(default)]
    pub query: Option<String>,
}

/// How long the act lasts, as written in `scenario.yaml`: `hold: 60`, in
/// seconds, for a sensor that records the act as it happens; `hold:
/// until_next_run` for an osquery scenario, whose window is two intervals of
/// its query on the host's schedule.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(try_from = "HoldText")]
pub enum HoldSpec {
    Fixed(i64),
    UntilNextRun,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum HoldText {
    Secs(i64),
    Word(String),
}

impl TryFrom<HoldText> for HoldSpec {
    type Error = String;
    fn try_from(t: HoldText) -> std::result::Result<Self, String> {
        match t {
            HoldText::Secs(s) => Ok(HoldSpec::Fixed(s)),
            HoldText::Word(w) if w == "until_next_run" => Ok(HoldSpec::UntilNextRun),
            HoldText::Word(w) => Err(format!("hold {w:?} is neither seconds nor until_next_run")),
        }
    }
}

/// A rule the scenario must make fire, and how many findings of it the act
/// makes. An osquery act makes two: the added row and the removed one.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExpectRule {
    pub rule: String,
    pub count: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Expect {
    pub rules: Vec<ExpectRule>,
    /// Event fields that must be present, for the harness's completeness.
    #[serde(default)]
    pub fields: Vec<String>,
}

/// One scenario's `scenario.yaml`. The harness fields (`area`, `technique`,
/// `services`, `expect`) are always present; the exercise fields are present
/// exactly when `exercise` is true.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scenario {
    pub id: String,
    pub area: String,
    pub technique: String,
    #[serde(default)]
    pub services: Vec<String>,
    pub expect: Expect,
    /// Safe to run on a live goatnet host.
    #[serde(default)]
    pub exercise: bool,
    #[serde(default)]
    pub tag_in: Option<TagIn>,
    #[serde(default)]
    pub hops: Vec<Hop>,
    #[serde(default)]
    pub requires: Option<Requires>,
    #[serde(default)]
    pub hold: Option<HoldSpec>,
}

fn is_name(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 128
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

impl Scenario {
    /// The scenario in `text`, with its fields checked against each other.
    pub fn parse(text: &str) -> Result<Self> {
        let s: Scenario = serde_yaml::from_str(text).context("scenario.yaml does not parse")?;
        s.check()?;
        Ok(s)
    }

    fn check(&self) -> Result<()> {
        let id = &self.id;
        if !is_name(id) {
            bail!("scenario id {id:?} is not a name");
        }
        if self.expect.rules.is_empty() {
            bail!("scenario {id}: expect names no rule");
        }
        let mut rules = BTreeSet::new();
        for r in &self.expect.rules {
            if r.count == 0 {
                bail!("scenario {id}: rule {} expects a count of 0", r.rule);
            }
            if !rules.insert(r.rule.as_str()) {
                bail!("scenario {id}: rule {} appears twice in expect", r.rule);
            }
        }
        if !self.exercise {
            if self.tag_in.is_some()
                || !self.hops.is_empty()
                || self.requires.is_some()
                || self.hold.is_some()
            {
                bail!("scenario {id}: exercise fields are given but exercise is not true");
            }
            return Ok(());
        }
        if self.tag_in.is_none() {
            bail!("scenario {id}: an exercise scenario needs tag_in");
        }
        if self.hops.is_empty() {
            bail!("scenario {id}: an exercise scenario needs hops");
        }
        if self.hops.iter().collect::<BTreeSet<_>>().len() != self.hops.len() {
            bail!("scenario {id}: a hop appears twice");
        }
        let req = self
            .requires
            .as_ref()
            .with_context(|| format!("scenario {id}: an exercise scenario needs requires"))?;
        let hold = self
            .hold
            .with_context(|| format!("scenario {id}: an exercise scenario needs hold"))?;
        match (req.sensor, &req.query, hold) {
            (SensorName::Osquery, Some(q), HoldSpec::UntilNextRun) if is_name(q) => {}
            (SensorName::Osquery, _, _) => {
                bail!("scenario {id}: an osquery scenario names its query and holds until_next_run")
            }
            (_, Some(_), _) => bail!("scenario {id}: only an osquery scenario names a query"),
            (_, None, HoldSpec::UntilNextRun) => {
                bail!("scenario {id}: only an osquery scenario holds until_next_run")
            }
            (_, None, HoldSpec::Fixed(secs)) if secs < 0 => {
                bail!("scenario {id}: a fixed hold is never negative")
            }
            (_, None, HoldSpec::Fixed(_)) => {}
        }
        Ok(())
    }
}

/// Every scenario under `dir`, one per directory, each with a `run.sh`. A
/// directory whose `scenario.yaml` names another id is refused.
pub fn load_scenarios(dir: &Path) -> Result<Vec<Scenario>> {
    let mut out = Vec::new();
    let entries = std::fs::read_dir(dir).with_context(|| format!("read {}", dir.display()))?;
    for e in entries {
        let e = e.with_context(|| format!("read {}", dir.display()))?;
        if !e.file_type()?.is_dir() {
            continue;
        }
        let d = e.path();
        let file = d.join(SCENARIO_FILE);
        let text =
            std::fs::read_to_string(&file).with_context(|| format!("read {}", file.display()))?;
        let s = Scenario::parse(&text).with_context(|| file.display().to_string())?;
        if e.file_name().to_str() != Some(s.id.as_str()) {
            bail!(
                "{}: id {} is not its directory's name",
                file.display(),
                s.id
            );
        }
        let run = d.join(RUN_SCRIPT);
        if !run.is_file() {
            bail!("scenario {}: no {}", s.id, run.display());
        }
        out.push(s);
    }
    out.sort_by(|a, b| a.id.cmp(&b.id));
    Ok(out)
}

/// What one named host can see: the sensors its `/etc/goat-edr/sensors.d`
/// names, and its osquery schedule as query name to interval in seconds.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HostView {
    pub host: String,
    pub sensors: Vec<SensorName>,
    pub osquery_intervals: BTreeMap<String, i64>,
}

/// A scenario left out on a host, with the sensor or query the host lacks.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Skipped {
    pub host: String,
    pub scenario: String,
    pub reason: String,
}

/// The run as planned: what runs where, what was left out, and the window.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Plan {
    pub assignments: Vec<Assignment>,
    pub skipped: Vec<Skipped>,
    pub window_secs: i64,
}

/// The plan for running the scenarios named in `wanted` on `hosts`. Refused
/// when a name is unknown or given twice, a named scenario is not an exercise
/// scenario, no scenario can run on any host, or the window would pass the cap.
pub fn plan(scenarios: &[Scenario], wanted: &[String], hosts: &[HostView]) -> Result<Plan> {
    let by_id: BTreeMap<&str, &Scenario> = scenarios.iter().map(|s| (s.id.as_str(), s)).collect();
    if wanted.is_empty() {
        bail!("no scenario named");
    }
    if hosts.is_empty() {
        bail!("no host named");
    }
    let mut chosen = Vec::new();
    let mut seen = BTreeSet::new();
    for w in wanted {
        if !seen.insert(w.as_str()) {
            bail!("scenario {w} is named twice");
        }
        let s = by_id
            .get(w.as_str())
            .with_context(|| format!("no scenario {w}"))?;
        if !s.exercise {
            bail!(
                "scenario {w} is not marked exercise: true, so it does not run on a goatnet host"
            );
        }
        chosen.push(*s);
    }
    let mut host_seen = BTreeSet::new();
    let mut assignments = Vec::new();
    let mut skipped = Vec::new();
    let mut holds = Vec::new();
    for h in hosts {
        if !host_seen.insert(h.host.as_str()) {
            bail!("host {} is named twice", h.host);
        }
        for s in &chosen {
            let req = s.requires.as_ref().expect("checked by Scenario::check");
            let skip = |reason: String| Skipped {
                host: h.host.clone(),
                scenario: s.id.clone(),
                reason,
            };
            if !h.sensors.contains(&req.sensor) {
                skipped.push(skip(format!("no {} sensor entry", req.sensor.as_str())));
                continue;
            }
            let hold = match (s.hold.expect("checked by Scenario::check"), &req.query) {
                (HoldSpec::Fixed(secs), _) => Hold::Fixed { secs },
                (HoldSpec::UntilNextRun, Some(q)) => match h.osquery_intervals.get(q) {
                    Some(&interval_secs) => Hold::UntilNextRun { interval_secs },
                    None => {
                        skipped.push(skip(format!("no {q} query in its osquery schedule")));
                        continue;
                    }
                },
                (HoldSpec::UntilNextRun, None) => unreachable!("checked by Scenario::check"),
            };
            holds.push(hold);
            assignments.push(Assignment {
                host: h.host.clone(),
                scenario: s.id.clone(),
            });
        }
    }
    if assignments.is_empty() {
        let why: Vec<String> = skipped
            .iter()
            .map(|k| format!("{}/{}: {}", k.host, k.scenario, k.reason))
            .collect();
        bail!(
            "no named scenario can run on any named host ({})",
            why.join("; ")
        );
    }
    let window_secs = window_secs(&holds)?;
    assignments.sort();
    Ok(Plan {
        assignments,
        skipped,
        window_secs,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::exercise::{HOP_ALLOWANCE_SECS, MAX_WINDOW_SECS};

    const FALCO: &str = "\
id: shell-in-container
area: process
technique: T1609
services: [docker]
expect:
  rules:
    - {rule: container-shell, count: 1}
  fields: [process.cmdline]
exercise: true
tag_in: cmdline
hops: [sensor, event, finding, series, page]
requires: {sensor: falco}
hold: 60
";

    const LISTEN: &str = "\
id: new-listener
area: network
technique: T1571
expect:
  rules:
    - {rule: new-listener, count: 2}
exercise: true
tag_in: path
hops: [sensor, event, finding]
requires: {sensor: osquery, query: listening_ports}
hold: until_next_run
";

    const SUID: &str = "\
id: new-setuid
area: file
technique: T1548.001
expect:
  rules:
    - {rule: new-setuid, count: 2}
exercise: true
tag_in: path
hops: [sensor, event]
requires: {sensor: osquery, query: suid_bin}
hold: until_next_run
";

    const HARNESS_ONLY: &str = "\
id: ptrace-inject
area: process
technique: T1055.008
expect:
  rules:
    - {rule: ptrace-attach, count: 1}
";

    fn all() -> Vec<Scenario> {
        [FALCO, LISTEN, SUID, HARNESS_ONLY]
            .iter()
            .map(|t| Scenario::parse(t).unwrap())
            .collect()
    }

    fn full(host: &str) -> HostView {
        HostView {
            host: host.into(),
            sensors: vec![SensorName::Falco, SensorName::Auditd, SensorName::Osquery],
            osquery_intervals: [("listening_ports", 300), ("suid_bin", 3600)]
                .into_iter()
                .map(|(q, i)| (q.to_string(), i))
                .collect(),
        }
    }

    // A no-btf host: no Falco, and the reduced pack: slower, no suid_bin.
    fn reduced(host: &str) -> HostView {
        HostView {
            host: host.into(),
            sensors: vec![SensorName::Auditd, SensorName::Osquery],
            osquery_intervals: [("listening_ports".to_string(), 900)].into_iter().collect(),
        }
    }

    fn names(v: &[&str]) -> Vec<String> {
        v.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn parses_both_hold_forms() {
        let s = all();
        assert_eq!(s[0].hold, Some(HoldSpec::Fixed(60)));
        assert_eq!(s[1].hold, Some(HoldSpec::UntilNextRun));
        assert_eq!(
            s[1].requires.as_ref().unwrap().query.as_deref(),
            Some("listening_ports")
        );
        assert!(!s[3].exercise);
    }

    #[test]
    fn refuses_inconsistent_scenarios() {
        let cases = [
            // osquery without a query
            LISTEN.replace(", query: listening_ports", ""),
            // osquery with a fixed hold
            LISTEN.replace("hold: until_next_run", "hold: 60"),
            // a query on a sensor other than osquery
            FALCO.replace("{sensor: falco}", "{sensor: falco, query: x}"),
            // until_next_run on Falco
            FALCO.replace("hold: 60", "hold: until_next_run"),
            FALCO.replace("hold: 60", "hold: -1"),
            FALCO.replace("hold: 60", "hold: forever"),
            FALCO.replace("tag_in: cmdline\n", ""),
            FALCO.replace("hops: [sensor, event, finding, series, page]", "hops: []"),
            FALCO.replace("hops: [sensor,", "hops: [sensor, sensor,"),
            FALCO.replace("count: 1", "count: 0"),
            FALCO.replace("exercise: true", "exercise: false"),
            format!("{HARNESS_ONLY}tag_in: path\n"),
            format!("{FALCO}extra: 1\n"),
            FALCO.replace("id: shell-in-container", "id: a/b"),
        ];
        for c in cases {
            assert!(Scenario::parse(&c).is_err(), "accepted:\n{c}");
        }
    }

    #[test]
    fn plans_from_each_hosts_own_sensors_and_schedule() {
        let p = plan(
            &all(),
            &names(&["shell-in-container", "new-listener"]),
            &[full("core-a"), reduced("edge-j")],
        )
        .unwrap();
        let got: Vec<(&str, &str)> = p
            .assignments
            .iter()
            .map(|a| (a.host.as_str(), a.scenario.as_str()))
            .collect();
        assert_eq!(
            got,
            [
                ("core-a", "new-listener"),
                ("core-a", "shell-in-container"),
                ("edge-j", "new-listener"),
            ]
        );
        assert_eq!(p.skipped.len(), 1);
        assert_eq!(p.skipped[0].scenario, "shell-in-container");
        assert_eq!(p.skipped[0].reason, "no falco sensor entry");
        // The reduced pack's 900 s interval sets the window: 35 minutes.
        assert_eq!(p.window_secs, 2 * 900 + HOP_ALLOWANCE_SECS);
    }

    #[test]
    fn a_host_without_the_query_skips_the_scenario() {
        let p = plan(
            &all(),
            &names(&["new-setuid", "new-listener"]),
            &[full("core-a"), reduced("edge-j")],
        )
        .unwrap();
        assert!(
            p.skipped
                .iter()
                .any(|k| k.host == "edge-j"
                    && k.reason == "no suid_bin query in its osquery schedule")
        );
        assert_eq!(p.window_secs, MAX_WINDOW_SECS);
    }

    #[test]
    fn refuses_what_cannot_run() {
        let s = all();
        let h = [full("core-a")];
        assert!(plan(&s, &names(&["ptrace-inject"]), &h).is_err());
        assert!(plan(&s, &names(&["nope"]), &h).is_err());
        assert!(plan(&s, &names(&["new-listener", "new-listener"]), &h).is_err());
        assert!(plan(&s, &names(&[]), &h).is_err());
        assert!(plan(&s, &names(&["new-listener"]), &[]).is_err());
        assert!(plan(&s, &names(&["new-listener"]), &[full("a"), full("a")]).is_err());
        let err = plan(&s, &names(&["shell-in-container"]), &[reduced("edge-j")]).unwrap_err();
        assert!(err
            .to_string()
            .contains("edge-j/shell-in-container: no falco sensor entry"));
        // A schedule slower than the cap allows is refused, not cut short.
        let mut slow = full("core-a");
        slow.osquery_intervals.insert("suid_bin".into(), 7200);
        assert!(plan(&s, &names(&["new-setuid"]), &[slow]).is_err());
    }

    #[test]
    fn loads_a_scenario_directory() {
        let d = tempfile::tempdir().unwrap();
        let mk = |id: &str, text: &str, run: bool| {
            let sd = d.path().join(id);
            std::fs::create_dir(&sd).unwrap();
            std::fs::write(sd.join(SCENARIO_FILE), text).unwrap();
            if run {
                std::fs::write(sd.join(RUN_SCRIPT), "#!/bin/sh\n").unwrap();
            }
        };
        mk("shell-in-container", FALCO, true);
        mk("new-listener", LISTEN, true);
        let got = load_scenarios(d.path()).unwrap();
        assert_eq!(got.len(), 2);
        assert_eq!(got[0].id, "new-listener");

        mk("new-setuid", SUID, false);
        assert!(load_scenarios(d.path()).is_err(), "no run.sh");
        std::fs::write(d.path().join("new-setuid").join(RUN_SCRIPT), "").unwrap();
        load_scenarios(d.path()).unwrap();

        mk("misnamed", FALCO, true);
        assert!(load_scenarios(d.path()).is_err(), "id is not its directory");
    }
}
