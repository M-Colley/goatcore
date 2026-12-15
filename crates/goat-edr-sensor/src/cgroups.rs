//! The cgroup v2 tree: every cgroup's id and path, and an inotify watch that
//! reports cgroups created and removed.
//!
//! A cgroup's id, as `bpf_get_current_cgroup_id()` returns it, is the inode
//! number of its directory under the cgroup v2 mount.

use std::collections::HashMap;
use std::ffi::CString;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

use anyhow::{bail, Result};

/// A change to the tree.
#[derive(Debug, PartialEq, Eq)]
pub enum Change {
    /// A cgroup appeared: its id and its path below the root.
    Added(u64, String),
    /// A cgroup's directory is gone: its id.
    Removed(u64),
}

/// Every cgroup under `root`, by id, with its path below the root. The
/// root itself is not listed: no workload runs as the root cgroup.
pub fn scan(root: &Path) -> HashMap<u64, String> {
    let mut out = HashMap::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(rd) = std::fs::read_dir(&dir) else {
            continue;
        };
        for e in rd.flatten() {
            let Ok(md) = e.metadata() else { continue };
            if !md.is_dir() {
                continue;
            }
            let p = e.path();
            if let Ok(rel) = p.strip_prefix(root) {
                out.insert(md.ino(), rel.to_string_lossy().into_owned());
            }
            stack.push(p);
        }
    }
    out
}

/// An inotify watch on every directory of the tree.
pub struct Watch {
    fd: i32,
    root: PathBuf,
    /// Watch descriptor -> (cgroup id, path below the root).
    by_wd: HashMap<i32, (u64, String)>,
}

const MASK: u32 = libc::IN_CREATE | libc::IN_DELETE_SELF | libc::IN_ONLYDIR;

impl Watch {
    pub fn new(root: &Path) -> Result<Watch> {
        // SAFETY: inotify_init1 takes flags only.
        let fd = unsafe { libc::inotify_init1(libc::IN_NONBLOCK | libc::IN_CLOEXEC) };
        if fd < 0 {
            bail!("inotify_init1: {}", std::io::Error::last_os_error());
        }
        let mut w = Watch {
            fd,
            root: root.to_path_buf(),
            by_wd: HashMap::new(),
        };
        w.add(root, 0, String::new());
        Ok(w)
    }

    pub fn fd(&self) -> i32 {
        self.fd
    }

    fn add(&mut self, dir: &Path, id: u64, rel: String) {
        let Ok(c) = CString::new(dir.as_os_str().as_bytes()) else {
            return;
        };
        // SAFETY: fd is our inotify descriptor and c a NUL-terminated path.
        let wd = unsafe { libc::inotify_add_watch(self.fd, c.as_ptr(), MASK) };
        if wd >= 0 {
            self.by_wd.insert(wd, (id, rel));
        }
    }

    /// Adds a watch on every cgroup `scan` found.
    pub fn add_all(&mut self, tree: &HashMap<u64, String>) {
        for (id, rel) in tree {
            let dir = self.root.join(rel);
            self.add(&dir, *id, rel.clone());
        }
    }

    /// The changes waiting on the descriptor. A created cgroup is watched in
    /// turn, and its own children, created before the watch, are reported.
    pub fn read(&mut self) -> Vec<Change> {
        let mut changes = Vec::new();
        let mut buf = [0u8; 16 * 1024];
        loop {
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
                    self.created(rel, &mut changes);
                }
            }
        }
        changes
    }

    fn created(&mut self, rel: String, changes: &mut Vec<Change>) {
        let dir = self.root.join(&rel);
        let Ok(md) = std::fs::metadata(&dir) else {
            return;
        };
        self.add(&dir, md.ino(), rel.clone());
        changes.push(Change::Added(md.ino(), rel.clone()));
        // Children made between the mkdir and the watch.
        for (id, sub) in scan(&dir) {
            let full = format!("{rel}/{sub}");
            self.add(&self.root.join(&full), id, full.clone());
            changes.push(Change::Added(id, full));
        }
    }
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

    #[test]
    fn scan_lists_each_directory_by_inode_with_its_path_below_the_root() {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(t.path().join("goat.slice/portal.service")).unwrap();
        std::fs::write(t.path().join("goat.slice/cgroup.procs"), "").unwrap();
        let tree = scan(t.path());
        let ino = std::fs::metadata(t.path().join("goat.slice/portal.service"))
            .unwrap()
            .ino();
        assert_eq!(
            tree.get(&ino).map(String::as_str),
            Some("goat.slice/portal.service")
        );
        assert_eq!(tree.len(), 2);
    }

    #[test]
    fn the_watch_reports_a_created_tree_and_a_removed_directory() {
        let t = tempfile::tempdir().unwrap();
        std::fs::create_dir(t.path().join("a")).unwrap();
        let tree = scan(t.path());
        let mut w = Watch::new(t.path()).unwrap();
        w.add_all(&tree);
        std::fs::create_dir_all(t.path().join("a/b/c")).unwrap();
        let ch = w.read();
        let b = std::fs::metadata(t.path().join("a/b")).unwrap().ino();
        let c = std::fs::metadata(t.path().join("a/b/c")).unwrap().ino();
        assert!(ch.contains(&Change::Added(b, "a/b".into())), "{ch:?}");
        assert!(ch.contains(&Change::Added(c, "a/b/c".into())), "{ch:?}");
        std::fs::remove_dir(t.path().join("a/b/c")).unwrap();
        assert!(w.read().contains(&Change::Removed(c)));
    }
}
