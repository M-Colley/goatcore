//! `goat-edr-sensor run --config <file>`: where the kernel half's object
//! is, where records and metrics go, the SPIFFE map file, and the paths
//! whose opens are reported. A missing or invalid value stops the tool with
//! X-EDR-002 (ops/errors/catalog.d/X-EDR-002.yaml).

use std::path::{Path, PathBuf};

use anyhow::{bail, Context, Result};
use serde::Deserialize;

/// The catalog code for a configuration goat-edr-sensor refuses.
pub const CONFIG_ERROR: &str = "X-EDR-002";

/// The catalog code for a kernel that refuses a program, map or attachment.
pub const LOAD_ERROR: &str = "X-EDR-003";

fn default_output() -> PathBuf {
    PathBuf::from("/var/log/goat-edr-sensor/records.jsonl")
}

fn default_cgroup_root() -> PathBuf {
    PathBuf::from("/sys/fs/cgroup")
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    /// The kernel half: the eBPF object built from `ebpf/`.
    pub ebpf_object: PathBuf,
    /// Where records are appended, one JSON line each; `goat-edr` reads it
    /// as sensor `goat-sensor`.
    #[serde(default = "default_output")]
    pub output: PathBuf,
    /// The node-exporter textfile directory; no metrics file when absent.
    pub metrics_dir: Option<PathBuf>,
    /// The cgroup v2 mount.
    #[serde(default = "default_cgroup_root")]
    pub cgroup_root: PathBuf,
    /// The SPIFFE map file (`spiffe::FileSource`).
    pub spiffe_map: PathBuf,
    /// Files whose opens are reported. A directory stands for itself and
    /// the files directly inside it when the sensor starts.
    #[serde(default)]
    pub watched_paths: Vec<PathBuf>,
}

fn refuse(msg: impl std::fmt::Display) -> String {
    format!("{CONFIG_ERROR}: {msg}")
}

impl Config {
    pub fn parse(text: &str) -> Result<Config> {
        let cfg: Config = serde_json::from_str(text).map_err(|e| {
            anyhow::anyhow!(refuse(format!("not a goat-edr-sensor configuration: {e}")))
        })?;
        let abs = [
            ("ebpf_object", Some(&cfg.ebpf_object)),
            ("output", Some(&cfg.output)),
            ("metrics_dir", cfg.metrics_dir.as_ref()),
            ("cgroup_root", Some(&cfg.cgroup_root)),
            ("spiffe_map", Some(&cfg.spiffe_map)),
        ];
        for (name, p) in abs {
            if let Some(p) = p {
                if !p.is_absolute() {
                    bail!(refuse(format!(
                        "{name} {} is not an absolute path",
                        p.display()
                    )));
                }
            }
        }
        for p in &cfg.watched_paths {
            if !p.is_absolute() {
                bail!(refuse(format!(
                    "watched path {} is not absolute",
                    p.display()
                )));
            }
        }
        Ok(cfg)
    }

    pub fn load(path: &Path) -> Result<Config> {
        let text = std::fs::read_to_string(path)
            .with_context(|| refuse(format!("cannot read {}", path.display())))?;
        Config::parse(&text)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const OK: &str = r#"{"ebpf_object": "/usr/lib/goat-edr-sensor/goat-edr-sensor.bpf.o",
        "spiffe_map": "/etc/goat-edr-sensor/spiffe-map.json",
        "watched_paths": ["/etc/goat"]}"#;

    #[test]
    fn a_minimal_configuration_takes_the_product_defaults() {
        let c = Config::parse(OK).unwrap();
        assert_eq!(
            c.output,
            PathBuf::from("/var/log/goat-edr-sensor/records.jsonl")
        );
        assert_eq!(c.cgroup_root, PathBuf::from("/sys/fs/cgroup"));
        assert!(c.metrics_dir.is_none());
    }

    #[test]
    fn a_relative_path_an_unknown_field_or_a_missing_value_is_refused_with_the_code() {
        for bad in [
            OK.replace("\"/etc/goat\"", "\"etc/goat\""),
            OK.replace("/usr/lib", "usr/lib"),
            OK.replace("\"watched_paths\"", "\"watched\""),
            r#"{"ebpf_object": "/x.o"}"#.to_string(),
        ] {
            let e = Config::parse(&bad).unwrap_err().to_string();
            assert!(e.starts_with("X-EDR-002: "), "{e}");
        }
    }
}
