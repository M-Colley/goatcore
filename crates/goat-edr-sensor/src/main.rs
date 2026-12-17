//! `goat-edr-sensor run --config <file>`: loads the kernel half, keeps
//! `SPIFFE_BY_CGROUP` in step with the cgroup tree, and appends each record
//! the kernel half submits to the output file as one JSON line. Runs as root
//! (CAP_BPF, CAP_PERFMON, CAP_SYS_RESOURCE). SIGTERM or SIGINT stops it
//! after the records already read are written and the metrics rewritten.
//! When it exits its programs detach; the pinned maps stay for the next
//! start, which reconciles them.

use std::collections::{BTreeMap, HashMap};
use std::fs::OpenOptions;
use std::io::{BufWriter, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use anyhow::{bail, Context, Result};
use aya::maps::{Array, HashMap as BpfHashMap, MapData, MapError, PerCpuArray, RingBuf};
use aya::programs::{FEntry, FExit, TracePoint};
use aya::sys::SyscallError;
use aya::{Btf as AyaBtf, Ebpf, EbpfLoader};

use goat_edr_sensor::cgroups::{is_cgroup2, still_there, Change, Watch};
use goat_edr_sensor::config::{Config, CONFIG_ERROR, LOAD_ERROR};
use goat_edr_sensor::metrics::{self, Counters};
use goat_edr_sensor::spiffe::{FileSource, SpiffeSource};
use goat_edr_sensor::{btf, offsets, record, watched};
use goat_edr_sensor_common::{
    InodeKey, Kind, Offsets, SpiffeId, AREAS, PIN_DIR, SPIFFE_ID_MAX, SPIFFE_MAP_ENTRIES,
};

const USAGE: &str = "usage: goat-edr-sensor run --config <file>";

/// The most ring buffer records one pass of the loop writes; the rest wait
/// for the next pass, so cgroup changes are read between them.
const RECORDS_PER_PASS: usize = 4096;

/// Set by SIGTERM or SIGINT.
static STOP: AtomicBool = AtomicBool::new(false);

extern "C" fn on_stop(_: libc::c_int) {
    STOP.store(true, Ordering::Relaxed);
}

/// SIGTERM and SIGINT set [`STOP`]; without SA_RESTART, so `poll` returns.
fn stop_on_signals() {
    for sig in [libc::SIGTERM, libc::SIGINT] {
        // SAFETY: a zeroed sigaction with a handler that only stores an
        // atomic is valid; sa_mask is emptied before use.
        unsafe {
            let mut sa: libc::sigaction = std::mem::zeroed();
            sa.sa_sigaction = on_stop as extern "C" fn(libc::c_int) as libc::sighandler_t;
            libc::sigemptyset(&mut sa.sa_mask);
            libc::sigaction(sig, &sa, std::ptr::null_mut());
        }
    }
}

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

/// What [`Identities`] does with `SPIFFE_BY_CGROUP`. The kernel's map needs
/// root; the tests keep one in memory.
trait IdentityMap {
    /// Inserts an entry, or fails with `EEXIST` when the cgroup has one.
    fn insert_new(&mut self, id: u64, value: SpiffeId) -> Result<(), MapError>;
    /// Deletes an entry; false when there was none to delete.
    fn delete(&mut self, id: u64) -> bool;
    fn ids(&self) -> Vec<u64>;
}

impl IdentityMap for SpiffeMap {
    fn insert_new(&mut self, id: u64, value: SpiffeId) -> Result<(), MapError> {
        self.insert(id, value, BPF_NOEXIST)
    }

    fn delete(&mut self, id: u64) -> bool {
        self.remove(&id).is_ok()
    }

    fn ids(&self) -> Vec<u64> {
        self.keys().filter_map(Result::ok).collect()
    }
}

struct Identities<M> {
    map: M,
    source: FileSource,
    counters: Counters,
    /// The cgroup v2 root, to check that a waiting cgroup still exists.
    cgroup_root: PathBuf,
    /// Cgroups refused because the map was full: id -> path below the
    /// root. Each removal that frees an entry inserts the next one that
    /// still exists and is not already mapped.
    waiting: BTreeMap<u64, String>,
}

/// What [`Identities::add`] did with a cgroup.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Admitted {
    Inserted,
    AlreadyPresent,
    /// No identity to write: unmapped, too long or invalid.
    NotWritten,
    /// Refused by a full map (or another insert error); now waiting.
    Waiting,
}

impl<M: IdentityMap> Identities<M> {
    fn add(&mut self, id: u64, cgroup: &str) -> Admitted {
        let Some(spiffe) = self.source.spiffe_id(cgroup) else {
            self.counters.unmapped += 1;
            return Admitted::NotWritten;
        };
        if spiffe.len() > SPIFFE_ID_MAX {
            self.counters.refused_too_long += 1;
            return Admitted::NotWritten;
        }
        let Some(value) = SpiffeId::new(&spiffe) else {
            return Admitted::NotWritten;
        };
        if self.counters.map_entries >= u64::from(SPIFFE_MAP_ENTRIES) {
            self.counters.refused_full += 1;
            self.waiting.insert(id, cgroup.to_string());
            return Admitted::Waiting;
        }
        // An entry is never replaced, only inserted and, once its cgroup is
        // removed, deleted: the kernel half copies the value out of the
        // element it looked up, and a replaced element goes back to the
        // map's free list, where another write could reuse it mid-copy.
        match self.map.insert_new(id, value) {
            Ok(()) => {
                self.counters.map_entries += 1;
                Admitted::Inserted
            }
            Err(e) if already_present(&e) => Admitted::AlreadyPresent,
            Err(_) => {
                self.counters.refused_full += 1;
                self.waiting.insert(id, cgroup.to_string());
                Admitted::Waiting
            }
        }
    }

    fn remove(&mut self, id: u64) {
        self.waiting.remove(&id);
        if self.map.delete(id) {
            self.counters.map_entries = self.counters.map_entries.saturating_sub(1);
            self.admit_next_waiting();
        }
    }

    /// Gives a freed entry to the first waiting cgroup that still exists
    /// and is not already mapped. Stops at the first insert, or at a
    /// refusal (which puts that cgroup back to wait), so it never loops
    /// on one cgroup.
    fn admit_next_waiting(&mut self) {
        while let Some((id, cgroup)) = self.waiting.pop_first() {
            if !still_there(&self.cgroup_root, &cgroup, id) {
                continue;
            }
            match self.add(id, &cgroup) {
                Admitted::AlreadyPresent | Admitted::NotWritten => continue,
                Admitted::Inserted | Admitted::Waiting => break,
            }
        }
    }

    /// Brings a pinned map left by an earlier run in step with the tree:
    /// every entry is rewritten from the source, and entries for cgroups
    /// that are gone are removed.
    ///
    /// Must run before the programs attach. Then nothing reads the map, so
    /// removing every key is safe, and rewriting them is how an identity
    /// the source changed since the last run takes effect (`BPF_NOEXIST`
    /// would keep the old one). After attach, entries are only added for
    /// new cgroups and removed for deleted ones.
    fn reconcile(&mut self, tree: &HashMap<u64, String>) {
        self.waiting.clear();
        for id in self.map.ids() {
            self.map.delete(id);
        }
        self.counters.map_entries = 0;
        for (id, cg) in tree {
            self.add(*id, cg);
        }
    }
}

/// `bpf_map_update_elem`'s flag that refuses to replace an existing key.
const BPF_NOEXIST: u64 = 1;

/// The map already holds the key: `BPF_NOEXIST` refused the write with `EEXIST`.
fn already_present(e: &MapError) -> bool {
    matches!(e, MapError::SyscallError(SyscallError { io_error, .. })
        if io_error.raw_os_error() == Some(libc::EEXIST))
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
    match is_cgroup2(&cfg.cgroup_root) {
        Ok(true) => {}
        Ok(false) => bail!(
            "{CONFIG_ERROR}: cgroup_root {} is not on a cgroup v2 file system",
            cfg.cgroup_root.display()
        ),
        Err(e) => bail!(
            "{CONFIG_ERROR}: cgroup_root {}: {e}",
            cfg.cgroup_root.display()
        ),
    }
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

    let (inodes, not_watched) = watched::resolve(&cfg.watched_paths);
    for m in &not_watched {
        eprintln!("goat-edr-sensor: watched path {m}; not watched");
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
    // One resolved root for the watcher and for the waiting list's checks,
    // so removing or moving a symlinked cgroup_root later changes neither.
    let cgroup_root = std::fs::canonicalize(&cfg.cgroup_root)
        .with_context(|| format!("{CONFIG_ERROR}: cgroup_root {}", cfg.cgroup_root.display()))?;
    let mut ids = Identities {
        map,
        source,
        counters: Counters::default(),
        cgroup_root: cgroup_root.clone(),
        waiting: BTreeMap::new(),
    };
    let mut watch = Watch::new(&cgroup_root)?;
    let tree = watch.start();
    for e in watch.take_errors() {
        eprintln!("goat-edr-sensor: cgroup {e}");
    }
    // Before attach: reconcile rewrites every entry, safe only while no
    // program reads the map.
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

    stop_on_signals();
    let write_metrics = |counters: &mut Counters, watch: &Watch| {
        let Some(dir) = &cfg.metrics_dir else { return };
        for a in AREAS {
            if let Ok(v) = drops.get(&(a as u32), 0) {
                counters.dropped[a as usize] = v.iter().sum();
            }
        }
        counters.cgroup_watch = watch.stats;
        if let Err(e) = metrics::write(dir, counters) {
            eprintln!("goat-edr-sensor: {e:#}");
        }
    };
    let mut last_metrics = Instant::now() - Duration::from_secs(60);
    while !STOP.load(Ordering::Relaxed) {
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
                Change::Added(id, cg) => {
                    ids.add(id, &cg);
                }
                Change::Removed(id) => ids.remove(id),
            }
        }
        for e in watch.take_errors() {
            eprintln!("goat-edr-sensor: cgroup {e}");
        }
        let offset = boot_to_unix_ns();
        for _ in 0..RECORDS_PER_PASS {
            let Some(item) = ring.next() else { break };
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
        if last_metrics.elapsed() >= Duration::from_secs(15) {
            write_metrics(&mut ids.counters, &watch);
            last_metrics = Instant::now();
        }
    }
    out.flush()?;
    write_metrics(&mut ids.counters, &watch);
    eprintln!("goat-edr-sensor: stopped by signal");
    Ok(())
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
    fn only_eexist_means_the_key_is_already_present() {
        let err = |code| {
            MapError::SyscallError(SyscallError {
                call: "bpf_map_update_elem",
                io_error: std::io::Error::from_raw_os_error(code),
            })
        };
        assert!(already_present(&err(libc::EEXIST)));
        assert!(!already_present(&err(libc::E2BIG)));
        assert!(!already_present(&err(libc::ENOMEM)));
    }

    /// `SPIFFE_BY_CGROUP` in memory. `refuse` is the error of every insert.
    #[derive(Default)]
    struct InMemory {
        entries: BTreeMap<u64, SpiffeId>,
        refuse: Option<i32>,
    }

    impl IdentityMap for InMemory {
        fn insert_new(&mut self, id: u64, value: SpiffeId) -> Result<(), MapError> {
            let exists = self.entries.contains_key(&id).then_some(libc::EEXIST);
            if let Some(code) = self.refuse.or(exists) {
                return Err(MapError::SyscallError(SyscallError {
                    call: "bpf_map_update_elem",
                    io_error: std::io::Error::from_raw_os_error(code),
                }));
            }
            self.entries.insert(id, value);
            Ok(())
        }

        fn delete(&mut self, id: u64) -> bool {
            self.entries.remove(&id).is_some()
        }

        fn ids(&self) -> Vec<u64> {
            self.entries.keys().copied().collect()
        }
    }

    /// Identities of the cgroups a, b and c below `root`, each with its own.
    fn identities(root: &Path) -> Identities<InMemory> {
        Identities {
            map: InMemory::default(),
            source: source("spiffe://zagros.example"),
            counters: Counters::default(),
            cgroup_root: root.to_path_buf(),
            waiting: BTreeMap::new(),
        }
    }

    fn source(domain: &str) -> FileSource {
        let entry = |n| format!(r#"{{"cgroup": "{n}", "spiffe_id": "{domain}/{n}"}}"#);
        let entries = ["a", "b", "c"].map(entry).join(",");
        FileSource::parse(&format!(r#"{{"entries": [{entries}]}}"#)).unwrap()
    }

    fn held(ids: &Identities<InMemory>) -> Vec<(u64, String)> {
        let text = |v: &SpiffeId| String::from_utf8(v.as_bytes().to_vec()).unwrap();
        ids.map.entries.iter().map(|(k, v)| (*k, text(v))).collect()
    }

    #[test]
    fn a_cgroup_gets_its_identity_once_and_one_without_an_identity_gets_none() {
        let mut ids = identities(Path::new("/nonexistent"));
        assert_eq!(ids.add(1, "a"), Admitted::Inserted);
        assert_eq!(ids.add(9, "system.slice"), Admitted::NotWritten);
        // The entry is never replaced, so the first identity stays.
        assert_eq!(ids.add(1, "b"), Admitted::AlreadyPresent);
        assert_eq!(held(&ids), [(1, "spiffe://zagros.example/a".to_string())]);
        assert_eq!((ids.counters.map_entries, ids.counters.unmapped), (1, 1));
        assert!(ids.waiting.is_empty());
    }

    #[test]
    fn an_insert_the_kernel_refuses_waits_and_is_counted() {
        let mut ids = identities(Path::new("/nonexistent"));
        ids.map.refuse = Some(libc::E2BIG);
        assert_eq!(ids.add(1, "a"), Admitted::Waiting);
        assert_eq!(
            (ids.counters.map_entries, ids.counters.refused_full),
            (0, 1)
        );
        assert_eq!(ids.waiting, BTreeMap::from([(1, "a".to_string())]));
    }

    #[test]
    fn a_removal_from_a_full_map_admits_the_next_waiting_cgroup_that_still_exists() {
        use std::os::unix::fs::MetadataExt;
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir(t.path().join("c")).unwrap();
        let c = std::fs::metadata(t.path().join("c")).unwrap().ino();
        let mut ids = identities(t.path());
        assert_eq!(ids.add(u64::MAX, "a"), Admitted::Inserted);
        ids.counters.map_entries = u64::from(SPIFFE_MAP_ENTRIES);
        // b's directory does not exist: it was removed while it waited.
        assert_eq!(ids.add(0, "b"), Admitted::Waiting);
        assert_eq!(ids.add(c, "c"), Admitted::Waiting);
        assert_eq!(ids.counters.refused_full, 2);
        // Nothing is freed by the removal of a cgroup without an entry.
        ids.remove(u64::MAX - 1);
        assert_eq!(ids.waiting.len(), 2);
        ids.remove(u64::MAX);
        assert_eq!(held(&ids), [(c, "spiffe://zagros.example/c".to_string())]);
        assert_eq!(ids.counters.map_entries, u64::from(SPIFFE_MAP_ENTRIES));
        assert!(ids.waiting.is_empty());
    }

    #[test]
    fn a_start_rewrites_a_changed_identity_and_drops_the_cgroups_that_are_gone() {
        let mut ids = identities(Path::new("/nonexistent"));
        ids.add(1, "a");
        ids.add(2, "b");
        ids.waiting.insert(3, "c".to_string());
        ids.source = source("spiffe://new.example");
        ids.reconcile(&HashMap::from([(1, "a".to_string())]));
        assert_eq!(held(&ids), [(1, "spiffe://new.example/a".to_string())]);
        assert_eq!(ids.counters.map_entries, 1);
        assert!(ids.waiting.is_empty());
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
