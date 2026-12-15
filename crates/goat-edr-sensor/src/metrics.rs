//! The node-exporter textfile goat-edr-sensor writes,
//! `goat_edr_goat_sensor.prom`: one file, replaced whole.

use std::fmt::Write as _;
use std::path::Path;

use anyhow::{Context, Result};

use goat_edr_sensor_common::AREAS;

use crate::cgroups::WatchStats;

/// Counters since start, and the map's size.
#[derive(Debug, Default, Clone)]
pub struct Counters {
    /// Records written, by `Area` index.
    pub records: [u64; 3],
    /// Records the kernel half could not submit (ring buffer full), by
    /// `Area` index, summed over CPUs.
    pub dropped: [u64; 3],
    /// Records the user-space half could not read (short or unknown kind).
    pub unreadable: u64,
    /// Entries in `SPIFFE_BY_CGROUP`.
    pub map_entries: u64,
    /// Cgroups left out of the map: the source had no SPIFFE ID for them.
    pub unmapped: u64,
    /// SPIFFE IDs longer than the map holds.
    pub refused_too_long: u64,
    /// Writes refused because the map was full.
    pub refused_full: u64,
    /// What the cgroup watch could not do.
    pub cgroup_watch: WatchStats,
}

pub fn render(c: &Counters) -> String {
    let mut s = String::new();
    let mut counter = |name: &str, help: &str, rows: &[(String, u64)]| {
        let _ = writeln!(s, "# HELP {name} {help}");
        let _ = writeln!(s, "# TYPE {name} counter");
        for (labels, v) in rows {
            let _ = writeln!(s, "{name}{labels} {v}");
        }
    };
    let by_area = |v: &[u64; 3]| -> Vec<(String, u64)> {
        AREAS
            .iter()
            .map(|a| (format!("{{area=\"{}\"}}", a.name()), v[*a as usize]))
            .collect()
    };
    counter(
        "goat_edr_sensor_records_total",
        "Records goat-edr-sensor wrote, by area.",
        &by_area(&c.records),
    );
    counter(
        "goat_edr_sensor_dropped_total",
        "Records the kernel half could not submit because the ring buffer was full, by area.",
        &by_area(&c.dropped),
    );
    counter(
        "goat_edr_sensor_unreadable_total",
        "Ring buffer records the user-space half could not read.",
        &[(String::new(), c.unreadable)],
    );
    counter(
        "goat_edr_sensor_spiffe_map_refused_total",
        "Cgroups not written to SPIFFE_BY_CGROUP, by reason.",
        &[
            ("{reason=\"unmapped\"}".into(), c.unmapped),
            ("{reason=\"too_long\"}".into(), c.refused_too_long),
            ("{reason=\"full\"}".into(), c.refused_full),
        ],
    );
    counter(
        "goat_edr_sensor_cgroup_watch_errors_total",
        "Cgroup watch failures, by reason: a directory inotify refused to watch, \
         an inotify queue overflow (each rescans the tree), a directory that could not be read.",
        &[
            ("{reason=\"add_watch\"}".into(), c.cgroup_watch.add_failed),
            (
                "{reason=\"queue_overflow\"}".into(),
                c.cgroup_watch.overflows,
            ),
            ("{reason=\"unreadable\"}".into(), c.cgroup_watch.unreadable),
        ],
    );
    let _ = writeln!(
        s,
        "# HELP goat_edr_sensor_spiffe_map_entries Entries in SPIFFE_BY_CGROUP."
    );
    let _ = writeln!(s, "# TYPE goat_edr_sensor_spiffe_map_entries gauge");
    let _ = writeln!(s, "goat_edr_sensor_spiffe_map_entries {}", c.map_entries);
    s
}

/// Writes `goat_edr_goat_sensor.prom` in `dir`, through a temporary file and a rename.
pub fn write(dir: &Path, c: &Counters) -> Result<()> {
    let tmp = dir.join(".goat_edr_goat_sensor.prom.tmp");
    let dst = dir.join("goat_edr_goat_sensor.prom");
    std::fs::write(&tmp, render(c)).with_context(|| format!("write {}", tmp.display()))?;
    std::fs::rename(&tmp, &dst).with_context(|| format!("rename to {}", dst.display()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn drops_are_reported_per_area_and_refusals_per_reason() {
        let c = Counters {
            dropped: [3, 0, 1],
            refused_full: 2,
            map_entries: 7,
            cgroup_watch: WatchStats {
                overflows: 4,
                ..WatchStats::default()
            },
            ..Counters::default()
        };
        let t = render(&c);
        assert!(
            t.contains("goat_edr_sensor_dropped_total{area=\"process\"} 3\n"),
            "{t}"
        );
        assert!(t.contains("goat_edr_sensor_dropped_total{area=\"file\"} 1\n"));
        assert!(t.contains("goat_edr_sensor_dropped_total{area=\"network\"} 0\n"));
        assert!(t.contains("goat_edr_sensor_spiffe_map_refused_total{reason=\"full\"} 2\n"));
        assert!(t.contains("goat_edr_sensor_spiffe_map_entries 7\n"));
        assert!(
            t.contains("goat_edr_sensor_cgroup_watch_errors_total{reason=\"queue_overflow\"} 4\n")
        );
        assert!(t.contains("goat_edr_sensor_cgroup_watch_errors_total{reason=\"add_watch\"} 0\n"));
    }
}
