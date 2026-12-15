//! `goat-edr-sensor run --config <file>`: loads the kernel half, keeps
//! `SPIFFE_BY_CGROUP` in step with the cgroup tree, and appends each record
//! the kernel half submits to the output file as one JSON line. Runs as root
//! (CAP_BPF, CAP_PERFMON, CAP_SYS_RESOURCE). When it exits its programs
//! detach; the pinned maps stay for the next start, which reconciles them.

use std::collections::HashMap;
use std::fs::OpenOptions;
use std::io::{BufWriter, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::{Duration, Instant};

use anyhow::{bail, Context, Result};
use aya::maps::{Array, HashMap as BpfHashMap, MapData, PerCpuArray, RingBuf};
use aya::programs::{FEntry, FExit, TracePoint};
use aya::{Btf as AyaBtf, Ebpf, EbpfLoader};

use goat_edr_sensor::cgroups::{self, Change, Watch};
use goat_edr_sensor::config::{Config, CONFIG_ERROR, LOAD_ERROR};
use goat_edr_sensor::metrics::{self, Counters};
use goat_edr_sensor::spiffe::{FileSource, SpiffeSource};
use goat_edr_sensor::{btf, offsets, record, watched};
use goat_edr_sensor_common::{
    InodeKey, Kind, Offsets, SpiffeId, AREAS, PIN_DIR, SPIFFE_ID_MAX, SPIFFE_MAP_ENTRIES,
};

const USAGE: &str = "usage: goat-edr-sensor run --config <file>";

fn parse_args(args: &[String]) -> Result<PathBuf> {
    match args {
        [run, flag, path] if run == "run" && flag == "--config" => Ok(PathBuf::from(path)),
        _ => bail!("{CONFIG_ERROR}: {USAGE}"),
    }
}

fn kernel_release() -> String {
    std::fs::read_to_string("/proc/sys/kernel/osrelease")
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|_| "unknown".into())
}

/// Unix time minus boot time, in nanoseconds, now.
fn boot_to_unix_ns() -> i128 {
    let read = |clock| {
        let mut ts = libc::timespec {
            tv_sec: 0,
            tv_nsec: 0,
        };
        // SAFETY: ts is a valid timespec to write into.
        unsafe { libc::clock_gettime(clock, &mut ts) };
        i128::from(ts.tv_sec) * 1_000_000_000 + i128::from(ts.tv_nsec)
    };
    read(libc::CLOCK_REALTIME) - read(libc::CLOCK_BOOTTIME)
}

type SpiffeMap = BpfHashMap<MapData, u64, SpiffeId>;

struct Identities {
    map: SpiffeMap,
    source: FileSource,
    counters: Counters,
}

impl Identities {
    fn add(&mut self, id: u64, cgroup: &str) {
        let Some(spiffe) = self.source.spiffe_id(cgroup) else {
            self.counters.unmapped += 1;
            return;
        };
        if spiffe.len() > SPIFFE_ID_MAX {
            self.counters.refused_too_long += 1;
            return;
        }
        let Some(value) = SpiffeId::new(&spiffe) else {
            return;
        };
        if self.counters.map_entries >= u64::from(SPIFFE_MAP_ENTRIES) {
            self.counters.refused_full += 1;
            return;
        }
        match self.map.insert(id, value, 0) {
            Ok(()) => self.counters.map_entries += 1,
            Err(_) => self.counters.refused_full += 1,
        }
    }

    fn remove(&mut self, id: u64) {
        if self.map.remove(&id).is_ok() {
            self.counters.map_entries = self.counters.map_entries.saturating_sub(1);
        }
    }

    /// Brings a pinned map left by an earlier run in step with the tree:
    /// every entry is rewritten from the source, and entries for cgroups
    /// that are gone are removed.
    fn reconcile(&mut self, tree: &HashMap<u64, String>) {
        let stale: Vec<u64> = self.map.keys().filter_map(Result::ok).collect();
        for id in stale {
            let _ = self.map.remove(&id);
        }
        self.counters.map_entries = 0;
        for (id, cg) in tree {
            self.add(*id, cg);
        }
    }
}

fn load_error(what: &str, e: impl std::fmt::Display) -> anyhow::Error {
    anyhow::anyhow!(
        "{LOAD_ERROR}: kernel {} refused {what}: {e}",
        kernel_release()
    )
}

fn attach(bpf: &mut Ebpf, aya_btf: &AyaBtf, offs: &Offsets) -> Result<()> {
    for (prog, event) in [
        ("exec", "sched_process_exec"),
        ("exit", "sched_process_exit"),
    ] {
        let p: &mut TracePoint = bpf
            .program_mut(prog)
            .with_context(|| format!("{LOAD_ERROR}: the object has no program {prog}"))?
            .try_into()?;
        p.load()
            .map_err(|e| load_error(&format!("program {prog}"), e))?;
        p.attach("sched", event)
            .map_err(|e| load_error(&format!("tracepoint sched/{event}"), e))?;
    }
    let p: &mut FEntry = bpf
        .program_mut("file_open")
        .context("no program file_open")?
        .try_into()?;
    p.load("security_file_open", aya_btf)
        .map_err(|e| load_error("program file_open", e))?;
    p.attach()
        .map_err(|e| load_error("fentry security_file_open", e))?;
    let p: &mut FExit = bpf
        .program_mut("connect")
        .context("no program connect")?
        .try_into()?;
    p.load("tcp_connect", aya_btf)
        .map_err(|e| load_error("program connect", e))?;
    p.attach().map_err(|e| load_error("fexit tcp_connect", e))?;
    let prog = accept_program(offs.accept_ret_index).with_context(|| {
        format!(
            "{LOAD_ERROR}: kernel {} has an inet_csk_accept with {} parameters; \
             this sensor reads the 2 of 6.10 and later or the 4 of earlier kernels",
            kernel_release(),
            offs.accept_ret_index
        )
    })?;
    let p: &mut FExit = bpf
        .program_mut(prog)
        .with_context(|| format!("{LOAD_ERROR}: the object has no program {prog}"))?
        .try_into()?;
    p.load("inet_csk_accept", aya_btf)
        .map_err(|e| load_error(&format!("program {prog}"), e))?;
    p.attach()
        .map_err(|e| load_error("fexit inet_csk_accept", e))?;
    Ok(())
}

/// The accept program for an `inet_csk_accept` with `params` parameters:
/// its return value is argument `params`, and each program reads one
/// constant index.
fn accept_program(params: u32) -> Option<&'static str> {
    match params {
        2 => Some("accept2"),
        4 => Some("accept4"),
        _ => None,
    }
}

fn raise_memlock() {
    let lim = libc::rlimit {
        rlim_cur: libc::RLIM_INFINITY,
        rlim_max: libc::RLIM_INFINITY,
    };
    // SAFETY: lim is a valid rlimit. Kernels before 5.11 charge maps to it.
    unsafe { libc::setrlimit(libc::RLIMIT_MEMLOCK, &lim) };
}

fn run(cfg: &Config) -> Result<()> {
    raise_memlock();
    let source =
        FileSource::load(&cfg.spiffe_map).map_err(|e| anyhow::anyhow!("{CONFIG_ERROR}: {e:#}"))?;
    let blob = std::fs::read("/sys/kernel/btf/vmlinux")
        .map_err(|e| load_error("to read its BTF (/sys/kernel/btf/vmlinux)", e))?;
    let kbtf = btf::Btf::parse(&blob).map_err(|e| load_error("BTF parsing", e))?;
    let mut offs = offsets::from_btf(&kbtf).map_err(|e| load_error("offset resolution", e))?;
    offs.exec_filename_loc = offsets::read_exec_filename_loc()
        .map_err(|e| load_error("the exec tracepoint format", e))?;
    let aya_btf = AyaBtf::from_sys_fs().map_err(|e| load_error("BTF load", e))?;

    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(PIN_DIR)
        .with_context(|| {
            format!("{LOAD_ERROR}: create {PIN_DIR} (is bpffs mounted on /sys/fs/bpf?)")
        })?;
    let mut bpf = EbpfLoader::new()
        .map_pin_path(PIN_DIR)
        .load_file(&cfg.ebpf_object)
        .map_err(|e| load_error(&format!("object {}", cfg.ebpf_object.display()), e))?;

    let mut off_map: Array<_, Offsets> =
        Array::try_from(bpf.map_mut("OFFSETS").context("no map OFFSETS")?)?;
    off_map.set(0, offs, 0)?;

    let (inodes, missing) = watched::resolve(&cfg.watched_paths);
    for m in &missing {
        eprintln!("goat-edr-sensor: watched path {m} does not exist; not watched");
    }
    let mut wmap: BpfHashMap<_, InodeKey, u8> = BpfHashMap::try_from(
        bpf.map_mut("WATCHED_INODES")
            .context("no map WATCHED_INODES")?,
    )?;
    let mut watched_paths = HashMap::new();
    for ((dev, ino), path) in inodes {
        wmap.insert(InodeKey { dev, _pad: 0, ino }, 1, 0)?;
        watched_paths.insert((dev, ino), path);
    }

    let map: SpiffeMap = BpfHashMap::try_from(
        bpf.take_map("SPIFFE_BY_CGROUP")
            .context("no map SPIFFE_BY_CGROUP")?,
    )?;
    let mut ids = Identities {
        map,
        source,
        counters: Counters::default(),
    };
    let mut watch = Watch::new(&cfg.cgroup_root)?;
    let tree = cgroups::scan(&cfg.cgroup_root);
    watch.add_all(&tree);
    ids.reconcile(&tree);

    let drops: PerCpuArray<MapData, u64> =
        PerCpuArray::try_from(bpf.take_map("DROPS").context("no map DROPS")?)?;
    let mut ring = RingBuf::try_from(bpf.take_map("EVENTS").context("no map EVENTS")?)?;
    attach(&mut bpf, &aya_btf, &offs)?;

    if let Some(dir) = cfg.output.parent() {
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o750)
            .create(dir)?;
    }
    let file = OpenOptions::new()
        .create(true)
        .append(true)
        .mode(0o600)
        .open(&cfg.output)
        .with_context(|| format!("open {}", cfg.output.display()))?;
    let mut out = BufWriter::new(file);
    eprintln!(
        "goat-edr-sensor: attached on kernel {}; writing {}",
        kernel_release(),
        cfg.output.display()
    );

    let mut last_metrics = Instant::now() - Duration::from_secs(60);
    loop {
        let mut fds = [
            libc::pollfd {
                fd: ring.as_raw_fd(),
                events: libc::POLLIN,
                revents: 0,
            },
            libc::pollfd {
                fd: watch.fd(),
                events: libc::POLLIN,
                revents: 0,
            },
        ];
        // SAFETY: fds is a valid array of two pollfd.
        unsafe { libc::poll(fds.as_mut_ptr(), 2, 1000) };
        for c in watch.read() {
            match c {
                Change::Added(id, cg) => ids.add(id, &cg),
                Change::Removed(id) => ids.remove(id),
            }
        }
        let offset = boot_to_unix_ns();
        while let Some(item) = ring.next() {
            let Some(r) = record::from_bytes(&item) else {
                ids.counters.unreadable += 1;
                continue;
            };
            let Some(v) = record::to_json(&r, offset, &watched_paths) else {
                ids.counters.unreadable += 1;
                continue;
            };
            if let Some(k) = Kind::from_u32(r.kind) {
                ids.counters.records[k.area() as usize] += 1;
            }
            writeln!(out, "{v}")?;
        }
        out.flush()?;
        if let Some(dir) = &cfg.metrics_dir {
            if last_metrics.elapsed() >= Duration::from_secs(15) {
                for a in AREAS {
                    if let Ok(v) = drops.get(&(a as u32), 0) {
                        ids.counters.dropped[a as usize] = v.iter().sum();
                    }
                }
                if let Err(e) = metrics::write(dir, &ids.counters) {
                    eprintln!("goat-edr-sensor: {e:#}");
                }
                last_metrics = Instant::now();
            }
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let result = parse_args(&args)
        .and_then(|p| Config::load(&p))
        .and_then(|c| run(&c));
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            let text = format!("{e:#}");
            eprintln!("goat-edr-sensor: {text}");
            if text.starts_with(CONFIG_ERROR) {
                ExitCode::from(2)
            } else {
                ExitCode::from(1)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    #[test]
    fn the_accept_program_follows_the_prototype() {
        assert_eq!(accept_program(2), Some("accept2"));
        assert_eq!(accept_program(4), Some("accept4"));
        assert_eq!(accept_program(3), None);
    }

    #[test]
    fn only_run_with_a_config_is_accepted() {
        let a = |v: &[&str]| parse_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        assert_eq!(
            a(&["run", "--config", "/etc/x.json"]).unwrap(),
            Path::new("/etc/x.json")
        );
        assert!(a(&["run"])
            .unwrap_err()
            .to_string()
            .starts_with("X-EDR-002"));
        assert!(a(&["run", "--config"]).is_err());
    }
}
