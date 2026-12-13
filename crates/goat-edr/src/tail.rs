//! Reading a sensor's file from where the last run stopped.
//!
//! Each sensor keeps `<state_dir>/<sensor>.offset`: the file's inode and the
//! byte offset up to which every line is in an event already written. A line
//! an adapter still holds (an audit event whose records are not all read) is
//! not past that offset, so a restart reads it again and loses nothing.
//!
//! Rotation: the open handle keeps reading the old file until it reaches the
//! end, and only then does the tailer move to the file now at the path, from
//! its start. After a restart, the old file is found by its inode at the path
//! or at `<path>.1` (where logrotate and auditd move it). A file shorter than
//! the offset (truncated) is read from its start.

use std::fs;
use std::io::{Read, Seek, SeekFrom, Write};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

use anyhow::{Context, Result};

use crate::adapter::{Adapter, Ctx};
use crate::event::Event;

/// The most bytes read from one file in one poll.
pub const CHUNK: usize = 1 << 20;

pub struct Tail {
    path: PathBuf,
    state_file: PathBuf,
    inode: u64,
    /// Where the next read starts.
    read_at: u64,
    /// Start offsets of the lines the adapter holds, oldest first.
    held: Vec<u64>,
    /// The open file with inode `inode`, kept across a rename.
    file: Option<fs::File>,
}

fn read_state(state_file: &Path) -> Option<(u64, u64)> {
    let text = fs::read_to_string(state_file).ok()?;
    let mut it = text.split_whitespace().map(str::parse::<u64>);
    Some((it.next()?.ok()?, it.next()?.ok()?))
}

impl Tail {
    pub fn new(path: &Path, state_dir: &Path, sensor: &str) -> Tail {
        let state_file = state_dir.join(format!("{sensor}.offset"));
        let (inode, read_at) = read_state(&state_file).unwrap_or((0, 0));
        Tail {
            path: path.to_path_buf(),
            state_file,
            inode,
            read_at,
            held: Vec::new(),
            file: None,
        }
    }

    /// The file with inode `self.inode`: at the path, or rotated to `<path>.1`.
    fn open_current(&self) -> Option<fs::File> {
        let mut rotated = self.path.clone().into_os_string();
        rotated.push(".1");
        for p in [self.path.clone(), PathBuf::from(rotated)] {
            if let Ok(f) = fs::File::open(&p) {
                if f.metadata().map(|m| m.ino()).ok() == Some(self.inode) {
                    return Some(f);
                }
            }
        }
        None
    }

    /// Gives up what the adapter holds and starts the file at the path.
    fn restart(
        &mut self,
        adapter: &mut dyn Adapter,
        ctx: &mut Ctx,
        sink: &mut dyn FnMut(&[Event]) -> Result<()>,
        inode: u64,
    ) -> Result<()> {
        sink(&adapter.flush(ctx))?;
        self.inode = inode;
        self.read_at = 0;
        self.held.clear();
        self.file = fs::File::open(&self.path).ok();
        Ok(())
    }

    /// The offset every written event covers.
    pub fn committed(&self) -> u64 {
        self.held.first().copied().unwrap_or(self.read_at)
    }

    fn save(&self) -> Result<()> {
        let tmp = self.state_file.with_extension("offset.tmp");
        fs::write(&tmp, format!("{} {}\n", self.inode, self.committed()))
            .with_context(|| format!("write {}", tmp.display()))?;
        fs::rename(&tmp, &self.state_file)
            .with_context(|| format!("rename to {}", self.state_file.display()))
    }

    /// Reads what is new, translates it, and hands the events to `sink`
    /// before saving the offset. Returns the number of lines read; a poll that
    /// reads none flushes what the adapter holds.
    pub fn poll(
        &mut self,
        adapter: &mut dyn Adapter,
        ctx: &mut Ctx,
        sink: &mut dyn FnMut(&[Event]) -> Result<()>,
    ) -> Result<usize> {
        let at_path = fs::metadata(&self.path).ok().map(|m| m.ino());
        if self.file.is_none() && self.inode != 0 {
            self.file = self.open_current();
        }
        if self.file.is_none() {
            match at_path {
                Some(ino) => self.restart(adapter, ctx, sink, ino)?,
                None => return Ok(0),
            }
        }
        let mut buf = Vec::new();
        let mut rotated = false;
        for _ in 0..2 {
            let Some(f) = self.file.as_ref() else {
                return Ok(0);
            };
            if f.metadata()?.len() < self.read_at {
                let ino = self.inode;
                self.restart(adapter, ctx, sink, ino)?;
                continue;
            }
            let f = self.file.as_mut().expect("opened above");
            f.seek(SeekFrom::Start(self.read_at))?;
            f.take(CHUNK as u64).read_to_end(&mut buf)?;
            rotated = at_path.is_some_and(|ino| ino != self.inode);
            if rotated && buf.is_empty() {
                // The old file is read to its end: move to the new one.
                self.restart(adapter, ctx, sink, at_path.expect("rotated"))?;
                rotated = false;
                continue;
            }
            break;
        }
        let mut consumed = match buf.iter().rposition(|b| *b == b'\n') {
            Some(p) => p + 1,
            None => 0,
        };
        if consumed == 0 && (buf.len() == CHUNK || rotated) {
            // A line longer than a chunk is read as one line, cut there; so is
            // the last line of a rotated file once nothing else is left in it.
            consumed = buf.len();
        }
        let mut events = Vec::new();
        let mut lines = 0;
        let mut start = 0usize;
        while start < consumed {
            let end = buf[start..consumed]
                .iter()
                .position(|b| *b == b'\n')
                .map_or(consumed, |p| start + p);
            self.held.push(self.read_at + start as u64);
            let line = String::from_utf8_lossy(&buf[start..end]);
            events.extend(adapter.translate_line(&line, ctx));
            let keep = adapter.held_lines();
            if self.held.len() > keep {
                self.held.drain(..self.held.len() - keep);
            }
            lines += 1;
            start = end + 1;
        }
        self.read_at += consumed as u64;
        if lines == 0 {
            events.extend(adapter.flush(ctx));
            self.held.clear();
        }
        sink(&events)?;
        self.save()?;
        Ok(lines)
    }
}

/// Appends events to the output file, one JSON line each, and syncs it.
pub fn append(output: &Path, events: &[Event]) -> Result<()> {
    if events.is_empty() {
        return Ok(());
    }
    let mut text = String::new();
    for e in events {
        text.push_str(&e.to_line());
        text.push('\n');
    }
    let mut f = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(output)
        .with_context(|| format!("open {}", output.display()))?;
    f.write_all(text.as_bytes())?;
    f.sync_data()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::event::{Host, SensorName};

    /// Keeps every line it is given and emits nothing.
    #[derive(Default)]
    struct Lines(Vec<String>);

    impl Adapter for Lines {
        fn translate_line(&mut self, line: &str, _ctx: &mut Ctx) -> Vec<Event> {
            self.0.push(line.to_string());
            Vec::new()
        }
    }

    fn ctx() -> Ctx {
        let host = Host {
            id: "h".into(),
            site: "s".into(),
            peer: "h".into(),
            mesh_address: "100.127.0.1".into(),
            kernel: "6.8".into(),
        };
        Ctx::new(SensorName::Falco, "0", host)
    }

    fn append_to(path: &Path, text: &str) {
        let mut f = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
            .unwrap();
        f.write_all(text.as_bytes()).unwrap();
    }

    fn drain(tail: &mut Tail, a: &mut Lines, c: &mut Ctx) {
        let mut sink = |_: &[Event]| Ok(());
        while tail.poll(a, c, &mut sink).unwrap() > 0 {}
    }

    #[test]
    fn a_rotated_file_is_read_to_its_end_before_the_new_one() {
        let dir = tempfile::tempdir().unwrap();
        let (log, old) = (dir.path().join("s.log"), dir.path().join("s.log.1"));
        let (mut a, mut c) = (Lines::default(), ctx());
        let mut tail = Tail::new(&log, dir.path(), "falco");
        append_to(&log, "a\n");
        drain(&mut tail, &mut a, &mut c);
        // Written after the last poll, then rotated; the writer still adds a
        // last line without a newline to the old file.
        append_to(&log, "b\n");
        fs::rename(&log, &old).unwrap();
        append_to(&old, "c");
        append_to(&log, "d\n");
        drain(&mut tail, &mut a, &mut c);
        assert_eq!(a.0, ["a", "b", "c", "d"]);
    }

    #[test]
    fn a_file_rotated_while_stopped_is_found_at_dot_one() {
        let dir = tempfile::tempdir().unwrap();
        let (log, old) = (dir.path().join("s.log"), dir.path().join("s.log.1"));
        let (mut a, mut c) = (Lines::default(), ctx());
        append_to(&log, "a\n");
        drain(&mut Tail::new(&log, dir.path(), "falco"), &mut a, &mut c);
        append_to(&log, "b\n");
        fs::rename(&log, &old).unwrap();
        append_to(&log, "c\n");
        drain(&mut Tail::new(&log, dir.path(), "falco"), &mut a, &mut c);
        assert_eq!(a.0, ["a", "b", "c"]);
    }
}
