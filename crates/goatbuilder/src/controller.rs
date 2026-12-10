//! The controller as a measured input (docs/design/goatbuilder-speed.md, "The
//! controller as a measured input"): the cores, load averages and free memory
//! of the machine a stand-up runs from, read in process (no command is
//! started, so a plan is unchanged), in the same words and with the same
//! warning as `ops/scripts/controller-facts.sh`, which goat-standup.sh runs.
//! On Linux the two read the same files; a test holds them to the same output.

use std::path::Path;

/// What was read; a value that could not be read is None.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Facts {
    pub cores: Option<u64>,
    pub load: Option<[f64; 3]>,
    pub mem_available_mb: Option<u64>,
}

/// The facts of this machine.
pub(crate) fn read() -> Facts {
    read_from(Path::new("/proc"))
}

/// The facts, with Linux's cpuinfo, loadavg and meminfo read from `proc` (a
/// stand-in directory in the tests): the online processors, as `getconf
/// _NPROCESSORS_ONLN` counts them, the three load averages and MemAvailable.
/// Elsewhere only the cores are read (the processors this process may use), and
/// the load and memory are `unknown`; goat-standup.sh's script reads the load on
/// macOS too.
pub(crate) fn read_from(proc: &Path) -> Facts {
    if !cfg!(target_os = "linux") {
        return Facts {
            cores: std::thread::available_parallelism()
                .ok()
                .map(|n| n.get() as u64),
            load: None,
            mem_available_mb: None,
        };
    }
    let cores = std::fs::read_to_string(proc.join("cpuinfo"))
        .ok()
        .map(|t| {
            t.lines()
                .filter(|l| l.split(':').next().map(str::trim) == Some("processor"))
                .count() as u64
        })
        .filter(|n| *n > 0);
    let load = std::fs::read_to_string(proc.join("loadavg"))
        .ok()
        .and_then(|t| {
            let v: Vec<f64> = t
                .split_whitespace()
                .take(3)
                .filter_map(|x| x.parse().ok())
                .collect();
            (v.len() == 3).then(|| [v[0], v[1], v[2]])
        });
    let mem_available_mb = std::fs::read_to_string(proc.join("meminfo"))
        .ok()
        .and_then(|t| {
            t.lines().find_map(|l| {
                l.strip_prefix("MemAvailable:")
                    .and_then(|r| r.split_whitespace().next()?.parse::<u64>().ok())
            })
        })
        .map(|kb| kb / 1024);
    Facts {
        cores,
        load,
        mem_available_mb,
    }
}

/// The line the timings file and the run carry.
pub(crate) fn line(f: &Facts) -> String {
    let u = |v: Option<String>| v.unwrap_or_else(|| "unknown".into());
    let l = |i: usize| u(f.load.map(|a| format!("{:.2}", a[i])));
    format!(
        "cores={} load1={} load5={} load15={} mem_available_mb={}",
        u(f.cores.map(|c| c.to_string())),
        l(0),
        l(1),
        l(2),
        u(f.mem_available_mb.map(|m| m.to_string()))
    )
}

/// Why the controller would slow the run, when it would: the one-minute load
/// above 75% of the cores, or less than 1024 MB of memory available.
pub(crate) fn warning(f: &Facts) -> Option<String> {
    let mut why = Vec::new();
    if let (Some(c), Some(l)) = (f.cores, f.load) {
        if c > 0 && l[0] > 0.75 * c as f64 {
            why.push(format!("the one-minute load is {:.2} on {c} cores (above 75%): each step's start-up and every task wait for the controller", l[0]));
        }
    }
    if let Some(m) = f.mem_available_mb.filter(|m| *m < 1024) {
        why.push(format!(
            "only {m} MB of memory is available (under 1024 MB): Ansible's workers may swap"
        ));
    }
    (!why.is_empty()).then(|| why.join("; "))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn stand_in(loadavg: &str, mem_kb: u64) -> tempfile::TempDir {
        let d = tempfile::tempdir().unwrap();
        std::fs::write(
            d.path().join("cpuinfo"),
            "processor\t: 0\nmodel name\t: x\n\nprocessor\t: 1\nmodel name\t: x\n",
        )
        .unwrap();
        std::fs::write(d.path().join("loadavg"), format!("{loadavg} 1/100 12345\n")).unwrap();
        std::fs::write(
            d.path().join("meminfo"),
            format!("MemTotal: 8000000 kB\nMemAvailable: {mem_kb} kB\n"),
        )
        .unwrap();
        d
    }

    #[test]
    fn the_line_names_each_fact_or_says_unknown() {
        let f = Facts {
            cores: Some(4),
            load: Some([0.5, 1.0, 1.25]),
            mem_available_mb: Some(4000),
        };
        assert_eq!(
            line(&f),
            "cores=4 load1=0.50 load5=1.00 load15=1.25 mem_available_mb=4000"
        );
        assert_eq!(
            line(&Facts {
                cores: None,
                load: None,
                mem_available_mb: None
            }),
            "cores=unknown load1=unknown load5=unknown load15=unknown mem_available_mb=unknown"
        );
        assert_eq!(warning(&f), None);
    }

    #[test]
    fn a_loaded_or_short_controller_is_warned_about() {
        let busy = Facts {
            cores: Some(4),
            load: Some([3.5, 1.0, 1.0]),
            mem_available_mb: Some(4000),
        };
        assert_eq!(warning(&busy).unwrap(), "the one-minute load is 3.50 on 4 cores (above 75%): each step's start-up and every task wait for the controller");
        let short = Facts {
            cores: Some(4),
            load: Some([0.0, 0.0, 0.0]),
            mem_available_mb: Some(500),
        };
        assert_eq!(
            warning(&short).unwrap(),
            "only 500 MB of memory is available (under 1024 MB): Ansible's workers may swap"
        );
        let at_the_line = Facts {
            cores: Some(4),
            load: Some([3.0, 0.0, 0.0]),
            mem_available_mb: Some(1024),
        };
        assert_eq!(
            warning(&at_the_line),
            None,
            "75% and 1024 MB exactly are not over the line"
        );
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn linux_reads_loadavg_and_meminfo() {
        let d = stand_in("0.00 0.10 0.20", 4096000);
        let f = read_from(d.path());
        assert_eq!(
            f,
            Facts {
                cores: Some(2),
                load: Some([0.0, 0.1, 0.2]),
                mem_available_mb: Some(4000)
            }
        );
    }

    /// The script goat-standup.sh runs says the same: one line in the same words,
    /// and the same warning.
    #[cfg(target_os = "linux")]
    #[test]
    fn the_script_and_the_binary_agree() {
        let d = stand_in("123.45 0.10 0.20", 512000);
        let script =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/controller-facts.sh");
        let out = std::process::Command::new(script)
            .env("GOAT_CONTROLLER_PROC", d.path())
            .output()
            .unwrap();
        let text = String::from_utf8_lossy(&out.stdout).to_string();
        let f = read_from(d.path());
        assert_eq!(
            text,
            format!("{}\nwarn: {}\n", line(&f), warning(&f).unwrap())
        );
    }
}
