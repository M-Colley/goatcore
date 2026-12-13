//! `goat-edr run --config <file>`: the host's identity and the sensor files to
//! read, as JSON. Nothing about a deployment has a default; a missing or
//! invalid value stops the tool with X-EDR-001 (ops/errors/catalog.d/X-EDR-001.yaml).

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use anyhow::{bail, Result};
use serde::Deserialize;

use crate::event::{Host, SensorName};

/// The catalog code for a configuration goat-edr refuses.
pub const CONFIG_ERROR: &str = "X-EDR-001";

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HostConfig {
    pub id: String,
    pub site: String,
    pub peer: String,
    pub mesh_address: String,
    /// `uname -r`; read from /proc/sys/kernel/osrelease when absent.
    pub kernel: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SensorConfig {
    pub name: SensorName,
    /// The sensor's version, for `sensor.version`.
    pub version: String,
    /// The file the sensor writes.
    pub path: PathBuf,
}

fn default_output() -> PathBuf {
    PathBuf::from("/var/log/goat-edr/events.jsonl")
}

fn default_state_dir() -> PathBuf {
    PathBuf::from("/var/lib/goat-edr")
}

fn default_poll_ms() -> u64 {
    1000
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    pub host: HostConfig,
    pub sensors: Vec<SensorConfig>,
    /// Where events are appended, one JSON line each.
    #[serde(default = "default_output")]
    pub output: PathBuf,
    /// Where each sensor's file offset is kept between runs.
    #[serde(default = "default_state_dir")]
    pub state_dir: PathBuf,
    /// The node-exporter textfile directory; no metrics file when absent.
    #[serde(default)]
    pub textfile_dir: Option<PathBuf>,
    #[serde(default = "default_poll_ms")]
    pub poll_interval_ms: u64,
}

fn refuse(what: impl std::fmt::Display) -> anyhow::Error {
    anyhow::anyhow!("{CONFIG_ERROR}: {what}")
}

impl Config {
    pub fn parse(text: &str) -> Result<Config> {
        let c: Config = serde_json::from_str(text)
            .map_err(|e| refuse(format!("not a goat-edr configuration: {e}")))?;
        c.check()?;
        Ok(c)
    }

    pub fn load(path: &Path) -> Result<Config> {
        let text = std::fs::read_to_string(path)
            .map_err(|e| refuse(format!("cannot read {}: {e}", path.display())))?;
        Config::parse(&text)
    }

    fn check(&self) -> Result<()> {
        let h = &self.host;
        for (name, v) in [
            ("host.id", &h.id),
            ("host.site", &h.site),
            ("host.peer", &h.peer),
            ("host.mesh_address", &h.mesh_address),
        ] {
            if v.trim().is_empty() {
                bail!(refuse(format!(
                    "{name} is empty; set it to this host's value"
                )));
            }
        }
        if self.sensors.is_empty() {
            bail!(refuse(
                "sensors is empty; name at least one sensor file to read"
            ));
        }
        let mut seen = BTreeSet::new();
        for s in &self.sensors {
            let n = s.name.as_str();
            if s.name == SensorName::GoatSensor {
                bail!(refuse("sensor goat-sensor has no adapter in this goat-edr"));
            }
            if !seen.insert(n) {
                bail!(refuse(format!("sensor {n} is named twice")));
            }
            if s.version.trim().is_empty() {
                bail!(refuse(format!("sensor {n}: version is empty")));
            }
            if !s.path.is_absolute() {
                bail!(refuse(format!(
                    "sensor {n}: path {} is not absolute",
                    s.path.display()
                )));
            }
        }
        if self.poll_interval_ms == 0 {
            bail!(refuse("poll_interval_ms is 0"));
        }
        Ok(())
    }

    /// The host as events carry it.
    pub fn host(&self) -> Result<Host> {
        let kernel = match &self.host.kernel {
            Some(k) if !k.trim().is_empty() => k.clone(),
            _ => std::fs::read_to_string("/proc/sys/kernel/osrelease")
                .map(|s| s.trim().to_string())
                .ok()
                .filter(|s| !s.is_empty())
                .ok_or_else(|| {
                    refuse("host.kernel is not set and /proc/sys/kernel/osrelease is unreadable")
                })?,
        };
        Ok(Host {
            id: self.host.id.clone(),
            site: self.host.site.clone(),
            peer: self.host.peer.clone(),
            mesh_address: self.host.mesh_address.clone(),
            kernel,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const OK: &str = r#"{"host": {"id": "zagros-core-01", "site": "zagros-a", "peer": "zagros-core-01",
        "mesh_address": "100.127.0.10", "kernel": "6.8.0-generic"},
        "sensors": [{"name": "falco", "version": "0.45.0", "path": "/var/log/falco/events.json"}]}"#;

    #[test]
    fn a_minimal_configuration_takes_the_fixed_paths() {
        let c = Config::parse(OK).unwrap();
        assert_eq!(c.output, PathBuf::from("/var/log/goat-edr/events.jsonl"));
        assert_eq!(c.state_dir, PathBuf::from("/var/lib/goat-edr"));
        assert_eq!(c.poll_interval_ms, 1000);
        assert_eq!(c.host().unwrap().kernel, "6.8.0-generic");
    }

    fn refused(text: &str) -> String {
        Config::parse(text).unwrap_err().to_string()
    }

    #[test]
    fn refusals_carry_the_catalog_code() {
        let e = refused("{}");
        assert!(e.starts_with("X-EDR-001: "), "{e}");
        assert!(refused(&OK.replace("zagros-a", " ")).contains("host.site is empty"));
        assert!(refused(&OK.replace("/var/log", "var/log")).contains("not absolute"));
        assert!(refused(&OK.replace("0.45.0", "")).contains("version is empty"));
        assert!(refused(&OK.replace("\"falco\"", "\"goat-sensor\"")).contains("no adapter"));
        let none = OK.split("\"sensors\"").next().unwrap().to_string() + "\"sensors\": []}";
        assert!(refused(&none).contains("sensors is empty"));
        let twice = OK.replace(
            "}]}",
            "}, {\"name\": \"falco\", \"version\": \"1\", \"path\": \"/x\"}]}",
        );
        assert!(refused(&twice).contains("named twice"));
        let zero = OK.replace("}]}", "}], \"poll_interval_ms\": 0}");
        assert!(refused(&zero).contains("poll_interval_ms"));
        let unknown = OK.replace("}]}", "}], \"extra\": 1}");
        assert!(refused(&unknown).contains("not a goat-edr configuration"));
    }
}
