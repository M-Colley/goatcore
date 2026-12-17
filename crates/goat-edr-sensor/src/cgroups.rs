//! The cgroup v2 tree: every cgroup's id and path, and an inotify watch that
//! reports cgroups created and removed.
//!
//! A cgroup's id, as `bpf_get_current_cgroup_id()` returns it, is the inode
//! number of its directory under the cgroup v2 mount.
//!
//! Each directory is watched before its children are read, so a child is
//! either in the listing or reported by the watch: none is missed between
//! the two. A full inotify queue (`IN_Q_OVERFLOW`) loses events, so the
//! tree is walked again and compared with what is watched.
//!
//! A root given as a symlink is resolved once; symlinks below it are not
//! followed.

use std::collections::HashMap;
use std::ffi::CString;
use std::io::ErrorKind;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

use anyhow::{anyhow, bail, Result};

/// `CGROUP2_SUPER_MAGIC`, the `f_type` `statfs` reports for a cgroup v2 mount.
pub const CGROUP2_SUPER_MAGIC: u64 = 0x6367_7270;

/// Whether `path` is on a cgroup v2 file system.
pub fn is_cgroup2(path: &Path) -> std::io::Result<bool> {
    let c = CString::new(path.as_os_str().as_bytes())
        .map_err(|e| std::io::Error::new(ErrorKind::InvalidInput, e))?;
    // SAFETY: a zeroed statfs is a valid value to write into.
    let mut st: libc::statfs = unsafe { std::mem::zeroed() };
    // SAFETY: c is NUL-terminated and st valid for writing.
    if unsafe { libc::statfs(c.as_ptr(), &mut st) } != 0 {
        return Err(std::io::Error::last_os_error());
    }
    Ok(st.f_type as u64 == CGROUP2_SUPER_MAGIC)
}

/// A change to the tree.
#[derive(Debug, PartialEq, Eq)]
pub enum Change {
    /// A cgroup appeared: its id and its path below the root.
    Added(u64, String),
    /// A cgroup's directory is gone: its id.
    Removed(u64),
}

/// What the watch could not do, since start.
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct WatchStats {
    /// `inotify_add_watch` refused a directory (e.g. `max_user_watches`):
    /// cgroups created inside it and its removal are not seen.
    pub add_failed: u64,
    /// The inotify queue overflowed; each one rescans the tree.
    pub overflows: u64,
    /// A directory or its listing could not be read for a reason other
    /// than its removal.
    pub unreadable: u64,
}

/// An inotify watch on every directory of the tree.
pub struct Watch {
    fd: i32,
    root: PathBuf,
    /// Watch descriptor -> (cgroup id, path below the root).
    by_wd: HashMap<i32, (u64, String)>,
    /// Cgroups reported whose watch the kernel refused: id -> path below
    /// the root. A rescan retires them when their directory is gone.
    refused: HashMap<u64, String>,
    /// What failed since the last [`Watch::take_errors`], for the log.
    errors: Vec<String>,
    pub stats: WatchStats,
}

const MASK: u32 = libc::IN_CREATE | libc::IN_DELETE_SELF | libc::IN_ONLYDIR;

/// The most `read` calls one [`Watch::read`] makes; what is left waits for
/// the next call, so the record loop is never starved.
pub const READS_PER_CALL: usize = 64;

impl Watch {
    pub fn new(root: &Path) -> Result<Watch> {
        let root = std::fs::canonicalize(root)
            .map_err(|e| anyhow!("cgroup_root {}: {e}", root.display()))?;
        // SAFETY: inotify_init1 takes flags only.
        let fd = unsafe { libc::inotify_init1(libc::IN_NONBLOCK | libc::IN_CLOEXEC) };
        if fd < 0 {
            bail!("inotify_init1: {}", std::io::Error::last_os_error());
        }
        Ok(Watch {
            fd,
            root,
            by_wd: HashMap::new(),
            refused: HashMap::new(),
            errors: Vec::new(),
            stats: WatchStats::default(),
        })
    }

    pub fn fd(&self) -> i32 {
        self.fd
    }

    /// Watches the root and every cgroup under it, and returns those
    /// cgroups by id with their paths below the root. The root itself is
    /// not listed: no workload runs as the root cgroup.
    pub fn start(&mut self) -> HashMap<u64, String> {
        let mut changes = Vec::new();
        self.walk(String::new(), &mut changes);
        changes
            .into_iter()
            .filter_map(|c| match c {
                Change::Added(id, rel) => Some((id, rel)),
                Change::Removed(_) => None,
            })
            .collect()
    }

    /// What could not be watched or read since the last call, one line each.
    pub fn take_errors(&mut self) -> Vec<String> {
        std::mem::take(&mut self.errors)
    }

    fn path_of(&self, rel: &str) -> PathBuf {
        if rel.is_empty() {
            self.root.clone()
        } else {
            self.root.join(rel)
        }
    }

    fn unreadable(&mut self, what: &str, dir: &Path, e: &std::io::Error) {
        self.stats.unreadable += 1;
        self.errors
            .push(format!("{what} {}: {e}; not watched", dir.display()));
    }

    /// Watches `dir`; true when it was not reported before (a directory
    /// whose watch the kernel refused is reported once: it exists).
    fn add(&mut self, dir: &Path, id: u64, rel: &str, changes: &mut Vec<Change>) -> bool {
        let Ok(c) = CString::new(dir.as_os_str().as_bytes()) else {
            return true;
        };
        // SAFETY: fd is our inotify descriptor and c a NUL-terminated path.
        let wd = unsafe { libc::inotify_add_watch(self.fd, c.as_ptr(), MASK) };
        if wd < 0 {
            let e = std::io::Error::last_os_error();
            if e.kind() != ErrorKind::NotFound {
                self.stats.add_failed += 1;
                self.errors.push(format!(
                    "inotify_add_watch {}: {e}; cgroups created in it are not seen",
                    dir.display()
                ));
            }
            if e.kind() == ErrorKind::NotFound {
                return false;
            }
            return self.refused.insert(id, rel.to_string()).is_none();
        }
        let was_refused = self.refused.remove(&id).is_some();
        // The kernel returns the same descriptor for an inode already watched.
        match self.by_wd.insert(wd, (id, rel.to_string())) {
            None => !was_refused,
            // The descriptor was recorded with another inode: the directory
            // was replaced between that stat and its watch, so the watch is
            // on this directory. The earlier cgroup is gone; this one is new.
            Some((old, _)) if old != id => {
                if old != 0 {
                    changes.push(Change::Removed(old));
                }
                true
            }
            Some(_) => false,
        }
    }

    /// Watches the directory `rel` and everything under it, each directory
    /// before its children are read, and reports each cgroup newly watched.
    fn walk(&mut self, rel: String, changes: &mut Vec<Change>) {
        let mut stack = vec![rel];
        while let Some(rel) = stack.pop() {
            let dir = self.path_of(&rel);
            let id = match std::fs::symlink_metadata(&dir) {
                Ok(md) if md.is_dir() => md.ino(),
                Ok(_) => continue,
                Err(e) if e.kind() == ErrorKind::NotFound => continue,
                Err(e) => {
                    self.unreadable("stat", &dir, &e);
                    continue;
                }
            };
            let new = self.add(&dir, if rel.is_empty() { 0 } else { id }, &rel, changes);
            if new && !rel.is_empty() {
                changes.push(Change::Added(id, rel.clone()));
            }
            let rd = match std::fs::read_dir(&dir) {
                Ok(rd) => rd,
                Err(e) if e.kind() == ErrorKind::NotFound => continue,
                Err(e) => {
                    self.unreadable("read", &dir, &e);
                    continue;
                }
            };
            for entry in rd {
                match entry {
                    Ok(e) if e.file_type().is_ok_and(|t| t.is_dir()) => {
                        let name = e.file_name().to_string_lossy().into_owned();
                        stack.push(if rel.is_empty() {
                            name
                        } else {
                            format!("{rel}/{name}")
                        });
                    }
                    Ok(_) => {}
                    Err(e) if e.kind() == ErrorKind::NotFound => {}
                    Err(e) => self.unreadable("read", &dir, &e),
                }
            }
        }
    }

    /// After lost events: every reported cgroup, watched or refused, whose
    /// directory is gone or is now another directory is removed; one that
    /// cannot be read is kept and named. Then the tree is walked again.
    fn rescan(&mut self, changes: &mut Vec<Change>) {
        let known: Vec<(Option<i32>, u64, String)> = self
            .by_wd
            .iter()
            .map(|(wd, (id, rel))| (Some(*wd), *id, rel.clone()))
            .chain(
                self.refused
                    .iter()
                    .map(|(id, rel)| (None, *id, rel.clone())),
            )
            .filter(|(_, _, rel)| !rel.is_empty())
            .collect();
        for (wd, id, rel) in known {
            let dir = self.path_of(&rel);
            let stat = std::fs::symlink_metadata(&dir).map(|m| m.ino());
            match seen(&stat, id) {
                Seen::Present => {}
                Seen::Unknown => {
                    if let Err(e) = &stat {
                        self.stats.unreadable += 1;
                        self.errors.push(format!(
                            "stat {}: {e}; its map entry is kept",
                            dir.display()
                        ));
                    }
                }
                Seen::Removed => {
                    match wd {
                        Some(wd) => {
                            self.by_wd.remove(&wd);
                            // SAFETY: fd is our inotify descriptor; a stale wd only errs.
                            unsafe { libc::inotify_rm_watch(self.fd, wd) };
                        }
                        None => {
                            self.refused.remove(&id);
                        }
                    }
                    changes.push(Change::Removed(id));
                }
            }
        }
        self.walk(String::new(), changes);
    }

    /// The changes waiting on the descriptor, from at most
    /// [`READS_PER_CALL`] reads. A created cgroup is watched in turn, and
    /// its own children, created before the watch, are reported.
    pub fn read(&mut self) -> Vec<Change> {
        let mut changes = Vec::new();
        let mut buf = [0u8; 16 * 1024];
        for _ in 0..READS_PER_CALL {
            // SAFETY: buf is valid for its length; the descriptor is non-blocking.
            let n = unsafe { libc::read(self.fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n <= 0 {
                break;
            }
            let mut at = 0usize;
            let n = n as usize;
            let head = std::mem::size_of::<libc::inotify_event>();
            while at + head <= n {
                // SAFETY: the kernel wrote a whole inotify_event at `at`.
                let ev: libc::inotify_event =
                    unsafe { std::ptr::read_unaligned(buf.as_ptr().add(at).cast()) };
                let name_bytes = &buf[at + head..(at + head + ev.len as usize).min(n)];
                let end = name_bytes
                    .iter()
                    .position(|&c| c == 0)
                    .unwrap_or(name_bytes.len());
                let name = String::from_utf8_lossy(&name_bytes[..end]).into_owned();
                at += head + ev.len as usize;
                if ev.mask & libc::IN_Q_OVERFLOW != 0 {
                    self.stats.overflows += 1;
                    self.errors.push(
                        "inotify queue overflowed, events were lost; rescanning the cgroup tree"
                            .to_string(),
                    );
                    self.rescan(&mut changes);
                    continue;
                }
                if ev.mask & libc::IN_DELETE_SELF != 0 {
                    if let Some((id, _)) = self.by_wd.remove(&ev.wd) {
                        if id != 0 {
                            changes.push(Change::Removed(id));
                        }
                    }
                    continue;
                }
                if ev.mask & libc::IN_CREATE != 0 && ev.mask & libc::IN_ISDIR != 0 {
                    let Some((_, parent)) = self.by_wd.get(&ev.wd).cloned() else {
                        continue;
                    };
                    let rel = if parent.is_empty() {
                        name
                    } else {
                        format!("{parent}/{name}")
                    };
                    self.walk(rel, &mut changes);
                }
            }
        }
        changes
    }
}

/// What a stat of a reported cgroup's directory says about the cgroup.
#[derive(Debug, PartialEq, Eq)]
enum Seen {
    Present,
    Removed,
    Unknown,
}

/// Only a missing directory, or another directory at its path, is a
/// removal; any other error says nothing about the cgroup.
fn seen(stat: &std::io::Result<u64>, id: u64) -> Seen {
    match stat {
        Ok(ino) if *ino == id => Seen::Present,
        Ok(_) => Seen::Removed,
        Err(e) if e.kind() == ErrorKind::NotFound => Seen::Removed,
        Err(_) => Seen::Unknown,
    }
}

/// Whether the cgroup `id`, last seen at `rel` below `root`, may still be
/// there: false only when its directory is missing or is another directory.
pub fn still_there(root: &Path, rel: &str, id: u64) -> bool {
    let stat = std::fs::symlink_metadata(root.join(rel)).map(|m| m.ino());
    seen(&stat, id) != Seen::Removed
}

impl Drop for Watch {
    fn drop(&mut self) {
        // SAFETY: we own the descriptor.
        unsafe { libc::close(self.fd) };
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ino(p: &Path) -> u64 {
        std::fs::metadata(p).unwrap().ino()
    }

    #[test]
    fn start_lists_each_directory_by_inode_with_its_path_below_the_root() {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(t.path().join("goat.slice/portal.service")).unwrap();
        std::fs::write(t.path().join("goat.slice/cgroup.procs"), "").unwrap();
        let mut w = Watch::new(t.path()).unwrap();
        let tree = w.start();
        assert_eq!(
            tree.get(&ino(&t.path().join("goat.slice/portal.service")))
                .map(String::as_str),
            Some("goat.slice/portal.service")
        );
        assert_eq!(tree.len(), 2);
        assert!(w.take_errors().is_empty());
        assert_eq!(w.stats, WatchStats::default());
    }

    #[test]
    fn the_watch_reports_a_created_tree_once_and_a_removed_directory() {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir(t.path().join("a")).unwrap();
        let mut w = Watch::new(t.path()).unwrap();
        w.start();
        std::fs::create_dir_all(t.path().join("a/b/c")).unwrap();
        let ch = w.read();
        let b = ino(&t.path().join("a/b"));
        let c = ino(&t.path().join("a/b/c"));
        assert!(ch.contains(&Change::Added(b, "a/b".into())), "{ch:?}");
        assert!(ch.contains(&Change::Added(c, "a/b/c".into())), "{ch:?}");
        // c is reported once, though both b's listing and c's own IN_CREATE name it.
        assert_eq!(
            ch.iter()
                .filter(|x| **x == Change::Added(c, "a/b/c".into()))
                .count(),
            1
        );
        std::fs::remove_dir(t.path().join("a/b/c")).unwrap();
        assert!(w.read().contains(&Change::Removed(c)));
    }

    #[test]
    fn a_rescan_finds_what_lost_events_hid() {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(t.path().join("a/gone")).unwrap();
        let mut w = Watch::new(t.path()).unwrap();
        w.start();
        let gone = ino(&t.path().join("a/gone"));
        std::fs::remove_dir(t.path().join("a/gone")).unwrap();
        std::fs::create_dir(t.path().join("a/new")).unwrap();
        // As if the queue had overflowed: drop what is waiting, then rescan.
        while w.read_raw_pending() {}
        let mut ch = Vec::new();
        w.rescan(&mut ch);
        assert!(ch.contains(&Change::Removed(gone)), "{ch:?}");
        let new = ino(&t.path().join("a/new"));
        assert!(ch.contains(&Change::Added(new, "a/new".into())), "{ch:?}");
        assert!(
            !ch.iter()
                .any(|c| matches!(c, Change::Added(_, r) if r == "a")),
            "{ch:?}"
        );
    }

    #[test]
    fn a_directory_that_cannot_be_watched_is_counted_and_named() {
        let t = tempfile::tempdir().unwrap();
        // No descriptor: every inotify_add_watch fails (EBADF).
        let mut w = Watch {
            fd: -1,
            root: t.path().to_path_buf(),
            by_wd: HashMap::new(),
            refused: HashMap::new(),
            errors: Vec::new(),
            stats: WatchStats::default(),
        };
        std::fs::create_dir(t.path().join("a")).unwrap();
        let tree = w.start();
        assert_eq!(tree.len(), 1, "an unwatched cgroup is still mapped");
        assert_eq!(w.stats.add_failed, 2);
        assert_eq!(w.take_errors().len(), 2);
        // A rescan reports it once, and retires it when its directory is gone.
        let a = ino(&t.path().join("a"));
        let mut ch = Vec::new();
        w.rescan(&mut ch);
        assert!(ch.is_empty(), "{ch:?}");
        std::fs::remove_dir(t.path().join("a")).unwrap();
        let mut ch = Vec::new();
        w.rescan(&mut ch);
        assert_eq!(ch, vec![Change::Removed(a)]);
    }

    #[test]
    fn a_path_that_is_gone_is_passed_over_and_one_that_cannot_be_read_is_named() {
        let t = tempfile::tempdir().unwrap();
        std::fs::write(t.path().join("cgroup.procs"), "").unwrap();
        let mut w = Watch::new(t.path()).unwrap();
        let mut ch = Vec::new();
        // Removed between its event and its stat, or not a directory.
        w.walk("gone".into(), &mut ch);
        w.walk("cgroup.procs".into(), &mut ch);
        assert_eq!(w.stats, WatchStats::default());
        assert!(w.take_errors().is_empty());
        // Below a file, stat fails with ENOTDIR: not a removal.
        w.walk("cgroup.procs/a".into(), &mut ch);
        assert_eq!(w.stats.unreadable, 1);
        let errors = w.take_errors();
        assert_eq!(errors.len(), 1);
        assert!(errors[0].starts_with("stat "), "{errors:?}");
        assert!(errors[0].contains("cgroup.procs/a"), "{errors:?}");
        assert!(ch.is_empty(), "{ch:?}");
    }

    #[test]
    fn a_watch_recorded_with_a_replaced_directory_reports_the_swap() {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir(t.path().join("a")).unwrap();
        let mut w = Watch::new(t.path()).unwrap();
        w.start();
        // As if "a" had been replaced between its stat and its watch: the
        // watch's descriptor is recorded with the earlier directory's inode.
        let stale = 999_999;
        for v in w.by_wd.values_mut() {
            if v.1 == "a" {
                v.0 = stale;
            }
        }
        let mut ch = Vec::new();
        w.walk("a".into(), &mut ch);
        let a = ino(&t.path().join("a"));
        assert_eq!(
            ch,
            vec![Change::Removed(stale), Change::Added(a, "a".into())]
        );
    }

    #[test]
    fn a_cgroup_is_still_there_until_its_directory_is_gone_or_replaced() {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir(t.path().join("a")).unwrap();
        let a = ino(&t.path().join("a"));
        assert!(still_there(t.path(), "a", a));
        assert!(!still_there(t.path(), "a", a + 1));
        assert!(!still_there(t.path(), "b", a));
    }

    #[test]
    fn only_a_missing_or_replaced_directory_is_a_removal() {
        use std::io::Error;
        assert_eq!(seen(&Ok(7), 7), Seen::Present);
        assert_eq!(seen(&Ok(8), 7), Seen::Removed);
        assert_eq!(
            seen(&Err(Error::from(ErrorKind::NotFound)), 7),
            Seen::Removed
        );
        assert_eq!(
            seen(&Err(Error::from(ErrorKind::PermissionDenied)), 7),
            Seen::Unknown
        );
    }

    #[test]
    fn a_root_given_as_a_symlink_is_followed_and_links_below_it_are_not() {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(t.path().join("tree/a")).unwrap();
        std::os::unix::fs::symlink(t.path().join("tree"), t.path().join("root")).unwrap();
        std::os::unix::fs::symlink(t.path().join("tree/a"), t.path().join("tree/link")).unwrap();
        let mut w = Watch::new(&t.path().join("root")).unwrap();
        let tree = w.start();
        assert_eq!(
            tree.into_values().collect::<Vec<_>>(),
            vec!["a".to_string()]
        );
    }

    #[test]
    fn only_a_cgroup2_mount_is_cgroup2() {
        let t = tempfile::tempdir().unwrap();
        assert!(!is_cgroup2(t.path()).unwrap());
        assert!(is_cgroup2(&t.path().join("missing")).is_err());
    }

    impl Watch {
        /// Discards one read's worth of pending events; true when it read any.
        fn read_raw_pending(&mut self) -> bool {
            let mut buf = [0u8; 16 * 1024];
            // SAFETY: as in read.
            unsafe { libc::read(self.fd, buf.as_mut_ptr().cast(), buf.len()) > 0 }
        }
    }
}
