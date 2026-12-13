//! The node-exporter textfile goat-edr writes: one file, replaced whole.

use std::fmt::Write as _;
use std::fs;
use std::path::Path;

use anyhow::{Context, Result};

/// What one sensor's line in the metrics file says.
pub struct SensorMetrics<'a> {
    pub sensor: &'a str,
    pub untranslated: u64,
    /// Unix seconds when goat-edr last read a record from the sensor's file.
    pub last_event: Option<i64>,
}

/// The textfile's content.
pub fn render(sensors: &[SensorMetrics]) -> String {
    let mut s = String::new();
    s.push_str("# HELP goat_edr_adapter_untranslated_total Sensor records goat-edr kept as kind untranslated.\n");
    s.push_str("# TYPE goat_edr_adapter_untranslated_total counter\n");
    for m in sensors {
        let _ = writeln!(
            s,
            "goat_edr_adapter_untranslated_total{{sensor=\"{}\"}} {}",
            m.sensor, m.untranslated
        );
    }
    s.push_str("# HELP goat_edr_sensor_last_event_timestamp_seconds When goat-edr last read a record from the sensor.\n");
    s.push_str("# TYPE goat_edr_sensor_last_event_timestamp_seconds gauge\n");
    for m in sensors {
        if let Some(t) = m.last_event {
            let _ = writeln!(
                s,
                "goat_edr_sensor_last_event_timestamp_seconds{{sensor=\"{}\"}} {t}",
                m.sensor
            );
        }
    }
    s
}

/// Writes `goat_edr.prom` in `dir`, through a temporary file and a rename.
pub fn write(dir: &Path, sensors: &[SensorMetrics]) -> Result<()> {
    let tmp = dir.join(".goat_edr.prom.tmp");
    let dst = dir.join("goat_edr.prom");
    fs::write(&tmp, render(sensors)).with_context(|| format!("write {}", tmp.display()))?;
    fs::rename(&tmp, &dst).with_context(|| format!("rename to {}", dst.display()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sensor_not_yet_heard_has_no_last_event_line() {
        let text = render(&[
            SensorMetrics {
                sensor: "falco",
                untranslated: 2,
                last_event: Some(1_767_225_600),
            },
            SensorMetrics {
                sensor: "osquery",
                untranslated: 0,
                last_event: None,
            },
        ]);
        assert!(text.contains("goat_edr_adapter_untranslated_total{sensor=\"falco\"} 2\n"));
        assert!(text.contains("goat_edr_adapter_untranslated_total{sensor=\"osquery\"} 0\n"));
        assert!(text.contains(
            "goat_edr_sensor_last_event_timestamp_seconds{sensor=\"falco\"} 1767225600\n"
        ));
        assert!(!text.contains("last_event_timestamp_seconds{sensor=\"osquery\"}"));
    }
}
