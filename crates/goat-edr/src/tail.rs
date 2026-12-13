//! Reading a sensor's file from where the last run stopped.
//!
//! Each sensor keeps `<state_dir>/<sensor>.offset`: the file's inode, the byte
//! offset up to which every line is in an event already written, the offset up
//! to which the file was read, and the start offset of each line an adapter
//! still holds (the records of an audit event not yet complete). A restart reads
//! again from the first offset and hands the adapter only the held lines before
//! the second, so it loses no line and writes no event twice.
//!
//! Rotation: the open handle keeps reading the old file until it reaches the
//! end, and only then does the tailer move to the file now at the path, from
//! its start. After a restart, the old file is found by its inode at the path
//! or at `<path>.1` (where logrotate and auditd move it). A file shorter than
//! the offset (truncated) is read from its start.
//!
//! The output file is created with mode `0600`. A write that fails part way is
//! rolled back, and a last line left without its newline (a run stopped during
//! a write) is cut off before the next append, so every line is whole.

use std::fs;
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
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
    /// The lines the adapter holds, oldest first: the sequence number it knows
    /// each by (lines handed to it before) and its start offset.
    held: Vec<(u64, u64)>,
    /// Lines handed to the adapter so far.
    seq: u64,
    /// After a restart: the last run read up to here; of the lines before it,
    /// only those starting at an offset in `replay` are handed to the adapter.
    skip_to: u64,
    replay: Vec<u64>,
    /// The open file with inode `inode`, kept across a rename.
    file: Option<fs::File>,
}

/// `<inode> <committed> [<read to> <held offset>...]`; the first two alone
/// (an older state file) mean nothing was held.
fn read_state(state_file: &Path) -> Option<(u64, u64, u64, Vec<u64>)> {
    let text = fs::read_to_string(state_file).ok()?;
    let n: Vec<u64> = text
        .split_whitespace()
        .map(str::parse::<u64>)
        .collect::<std::result::Result<_, _>>()
        .ok()?;
    match n.as_slice() {
        [inode, at] => Some((*inode, *at, *at, Vec::new())),
        [inode, at, to, held @ ..] => Some((*inode, *at, *to, held.to_vec())),
        _ => None,
    }
}

impl Tail {
    pub fn new(path: &Path, state_dir: &Path, sensor: &str) -> Tail {
        let state_file = state_dir.join(format!("{sensor}.offset"));
        let (inode, read_at, skip_to, replay) =
            read_state(&state_file).unwrap_or((0, 0, 0, Vec::new()));
        Tail {
            path: path.to_path_buf(),
            state_file,
            inode,
            read_at,
            held: Vec::new(),
            seq: 0,
            skip_to,
            replay,
            file: None,
        }
    }

    /// The file with inode `self.inode`: at the path, or rotated to `<path>.1`.
    /// A file that is not there is looked for at the next path; any other
    /// failure to open one is an error.
    fn open_current(&self) -> Result<Option<fs::File>> {
        let mut rotated = self.path.clone().into_os_string();
        rotated.push(".1");
        for p in [self.path.clone(), PathBuf::from(rotated)] {
            match fs::File::open(&p) {
                Ok(f) => {
                    let ino = f
                        .metadata()
                        .with_context(|| format!("stat {}", p.display()))?
                        .ino();
                    if ino == self.inode {
                        return Ok(Some(f));
                    }
                }
                Err(e) if e.kind() == io::ErrorKind::NotFound => {}
                Err(e) => return Err(e).with_context(|| format!("open {}", p.display())),
            }
        }
        Ok(None)
    }

    /// Gives up what the adapter holds and starts the file at the path, from
    /// its start. The inode is the opened file's own, so a rename between
    /// looking at the path and opening it cannot pair one file's inode with
    /// another's contents.
    fn restart(
        &mut self,
        adapter: &mut dyn Adapter,
        ctx: &mut Ctx,
        sink: &mut dyn FnMut(&[Event]) -> Result<()>,
    ) -> Result<()> {
        sink(&adapter.flush(ctx))?;
        self.read_at = 0;
        self.held.clear();
        self.skip_to = 0;
        self.replay.clear();
        match fs::File::open(&self.path) {
            Ok(f) => {
                self.inode = f
                    .metadata()
                    .with_context(|| format!("stat {}", self.path.display()))?
                    .ino();
                self.file = Some(f);
            }
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                self.inode = 0;
                self.file = None;
            }
            Err(e) => return Err(e).with_context(|| format!("open {}", self.path.display())),
        }
        Ok(())
    }

    /// The offset every written event covers.
    pub fn committed(&self) -> u64 {
        self.held.first().map_or(self.read_at, |(_, o)| *o)
    }

    fn save(&self) -> Result<()> {
        let tmp = self.state_file.with_extension("offset.tmp");
        let mut text = format!(
            "{} {} {}",
            self.inode,
            self.committed(),
            self.read_at.max(self.skip_to)
        );
        let replay = self.replay.iter().copied().filter(|o| *o >= self.read_at);
        for o in self.held.iter().map(|(_, o)| *o).chain(replay) {
            text.push_str(&format!(" {o}"));
        }
        text.push('\n');
        fs::write(&tmp, text).with_context(|| format!("write {}", tmp.display()))?;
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
        let stat = fs::metadata(&self.path);
        let at_path = stat.as_ref().ok().map(|m| m.ino());
        if self.file.is_none() && self.inode != 0 {
            self.file = self.open_current()?;
        }
        if self.file.is_none() {
            match stat {
                Ok(_) => self.restart(adapter, ctx, sink)?,
                // No sensor file yet: nothing to read.
                Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(0),
                Err(e) => return Err(e).with_context(|| format!("stat {}", self.path.display())),
            }
        }
        let mut buf = Vec::new();
        let mut rotated = false;
        for _ in 0..2 {
            let Some(f) = self.file.as_ref() else {
                return Ok(0);
            };
            if f.metadata()?.len() < self.read_at {
                self.restart(adapter, ctx, sink)?;
                continue;
            }
            let f = self.file.as_mut().expect("opened above");
            f.seek(SeekFrom::Start(self.read_at))?;
            f.take(CHUNK as u64).read_to_end(&mut buf)?;
            rotated = at_path.is_some_and(|ino| ino != self.inode);
            if rotated && buf.is_empty() {
                // The old file is read to its end: move to the new one.
                self.restart(adapter, ctx, sink)?;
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
            let offset = self.read_at + start as u64;
            // Before `skip_to`, a line the last run wrote into an event is not
            // handed to the adapter again; one it held is.
            // It still counts as read, so held records age as they did.
            if offset >= self.skip_to || self.replay.contains(&offset) {
                self.held.push((self.seq, offset));
                let line = String::from_utf8_lossy(&buf[start..end]);
                events.extend(adapter.translate_line(&line, ctx));
            } else {
                events.extend(adapter.skip_line(ctx));
            }
            self.seq += 1;
            let keep = adapter.held();
            self.held.retain(|(s, _)| keep.binary_search(s).is_ok());
            lines += 1;
            start = end + 1;
        }
        self.read_at += consumed as u64;
        if self.read_at >= self.skip_to {
            self.skip_to = 0;
            self.replay.clear();
        }
        if lines == 0 {
            events.extend(adapter.flush(ctx));
            self.held.clear();
        }
        sink(&events)?;
        self.save()?;
        Ok(lines)
    }
}

/// Takes group and other access off the open output file.
/// The output file's mode with no access for others and no group write; group
/// read stays when the file's group is not root (the log group a shipper such
/// as goat-logship reads it by). Never adds a bit.
fn output_mode(mode: u32, gid: u32) -> u32 {
    let mode = mode & 0o7777;
    if gid == 0 {
        mode & 0o700
    } else {
        mode & 0o740
    }
}

fn owner_only(f: &fs::File, output: &Path) -> Result<()> {
    let meta = f
        .metadata()
        .with_context(|| format!("stat {}", output.display()))?;
    let (mode, want) = (meta.mode() & 0o7777, output_mode(meta.mode(), meta.gid()));
    if mode != want {
        f.set_permissions(fs::Permissions::from_mode(want))
            .with_context(|| format!("chmod {}", output.display()))?;
    }
    Ok(())
}

/// Appends events to the output file, one JSON line each, and syncs it. The
/// file is created `0640`; it keeps no access for others and no group write,
/// and group read only when its group is not root (it takes its directory's
/// group where the directory is setgid):
/// events carry process arguments. A write that fails is rolled back.
pub fn append(output: &Path, events: &[Event]) -> Result<()> {
    if events.is_empty() {
        // Nothing to write: an existing file still loses group and other access.
        return match fs::File::open(output) {
            Ok(f) => owner_only(&f, output),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
            Err(e) => Err(e).with_context(|| format!("open {}", output.display())),
        };
    }
    let mut text = String::new();
    for e in events {
        text.push_str(&e.to_line());
        text.push('\n');
    }
    let mut f = fs::OpenOptions::new()
        .create(true)
        .read(true)
        .append(true)
        .mode(0o640)
        .open(output)
        .with_context(|| format!("open {}", output.display()))?;
    owner_only(&f, output)?;
    let len = whole_lines(&mut f).with_context(|| format!("read {}", output.display()))?;
    if let Err(e) = f.write_all(text.as_bytes()).and_then(|()| f.sync_data()) {
        // The offset is not saved, so these events are written again: what
        // part of them reached the file goes, or the next line would join it.
        let _ = f.set_len(len);
        return Err(e).with_context(|| format!("write {}", output.display()));
    }
    Ok(())
}

/// Cuts off a last line with no newline (a write that did not finish) and
/// returns the length left: every line before it is kept.
fn whole_lines(f: &mut fs::File) -> io::Result<u64> {
    let len = f.metadata()?.len();
    let mut end = len;
    let mut buf = vec![0u8; 4096];
    while end > 0 {
        let start = end.saturating_sub(buf.len() as u64);
        let n = (end - start) as usize;
        f.seek(SeekFrom::Start(start))?;
        f.read_exact(&mut buf[..n])?;
        if let Some(p) = buf[..n].iter().rposition(|b| *b == b'\n') {
            end = start + p as u64 + 1;
            break;
        }
        end = start;
    }
    if end < len {
        f.set_len(end)?;
    }
    Ok(end)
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

    fn one_event() -> Vec<Event> {
        let mut c = ctx();
        vec![c.untranslated_line("x")]
    }

    fn mode_of(p: &Path) -> u32 {
        fs::metadata(p).unwrap().permissions().mode() & 0o777
    }

    /// What `append` leaves on a file of this test's group.
    fn expected(p: &Path, from: u32) -> u32 {
        output_mode(from, fs::metadata(p).unwrap().gid())
    }

    #[test]
    fn the_output_mode_keeps_group_read_for_a_log_group_and_never_adds_a_bit() {
        assert_eq!(output_mode(0o644, 0), 0o600);
        assert_eq!(output_mode(0o644, 4), 0o640);
        assert_eq!(output_mode(0o666, 4), 0o640);
        assert_eq!(output_mode(0o640, 0), 0o600);
        assert_eq!(output_mode(0o600, 4), 0o600);
        assert_eq!(output_mode(0o400, 4), 0o400);
    }

    #[test]
    fn the_output_is_created_0640_and_an_open_one_loses_other_access() {
        let dir = tempfile::tempdir().unwrap();
        let out = dir.path().join("events.jsonl");
        append(&out, &one_event()).unwrap();
        assert_eq!(mode_of(&out), expected(&out, 0o640));
        fs::set_permissions(&out, fs::Permissions::from_mode(0o666)).unwrap();
        append(&out, &one_event()).unwrap();
        assert_eq!(mode_of(&out), expected(&out, 0o666));
        assert_eq!(
            mode_of(&out) & 0o037,
            0,
            "no group write, nothing for others"
        );
    }

    #[test]
    fn a_last_line_without_its_newline_is_cut_before_the_next_append() {
        let dir = tempfile::tempdir().unwrap();
        let out = dir.path().join("events.jsonl");
        fs::write(&out, "{\"a\":1}\n{\"half").unwrap();
        append(&out, &one_event()).unwrap();
        let text = fs::read_to_string(&out).unwrap();
        let lines: Vec<&str> = text.lines().collect();
        assert_eq!(lines.len(), 2, "{text}");
        assert_eq!(lines[0], "{\"a\":1}");
        for l in lines {
            serde_json::from_str::<serde_json::Value>(l).unwrap();
        }
        // A file that is all one unfinished line is emptied first.
        fs::write(&out, "{\"half").unwrap();
        append(&out, &one_event()).unwrap();
        assert_eq!(fs::read_to_string(&out).unwrap().lines().count(), 1);
    }

    #[test]
    fn a_sensor_file_that_cannot_be_opened_is_an_error() {
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("s.log");
        append_to(&log, "a\n");
        fs::set_permissions(&log, fs::Permissions::from_mode(0o000)).unwrap();
        if fs::File::open(&log).is_ok() {
            return; // run as root: nothing is refused
        }
        let (mut a, mut c) = (Lines::default(), ctx());
        let mut sink = |_: &[Event]| Ok(());
        let err = Tail::new(&log, dir.path(), "falco")
            .poll(&mut a, &mut c, &mut sink)
            .unwrap_err();
        assert!(format!("{err:#}").contains("s.log"), "{err:#}");
    }

    #[test]
    fn a_held_record_followed_by_other_lines_is_read_again_after_a_restart() {
        use crate::auditd::Auditd;
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("audit.log");
        let mut written: Vec<Event> = Vec::new();
        let rec = "type=SYSCALL msg=audit(1.0:7): arch=c000003e syscall=4 pid=5 key=\"x\"";
        append_to(&log, &format!("{rec}\ngarbage\n"));
        {
            let (mut a, mut c) = (Auditd::default(), ctx());
            let mut sink = |e: &[Event]| {
                written.extend_from_slice(e);
                Ok(())
            };
            // One poll: the record is held, the garbage line written.
            assert_eq!(
                Tail::new(&log, dir.path(), "auditd")
                    .poll(&mut a, &mut c, &mut sink)
                    .unwrap(),
                2
            );
        }
        assert_eq!(written.len(), 1);
        append_to(&log, "type=EOE msg=audit(1.0:7): \n");
        let (mut a, mut c) = (Auditd::default(), ctx());
        let mut sink = |e: &[Event]| {
            written.extend_from_slice(e);
            Ok(())
        };
        let mut tail = Tail::new(&log, dir.path(), "auditd");
        while tail.poll(&mut a, &mut c, &mut sink).unwrap() > 0 {}
        // The record's event, once; the garbage line is not written again.
        assert_eq!(written.len(), 2);
        let raw = written[1].raw.as_ref().unwrap().to_string();
        assert!(raw.contains("audit(1.0:7)"), "{raw}");
    }

    #[test]
    fn an_empty_batch_secures_an_existing_output_and_creates_none() {
        let dir = tempfile::tempdir().unwrap();
        let out = dir.path().join("events.jsonl");
        append(&out, &[]).unwrap();
        assert!(!out.exists());
        fs::write(&out, "").unwrap();
        fs::set_permissions(&out, fs::Permissions::from_mode(0o644)).unwrap();
        append(&out, &[]).unwrap();
        assert_eq!(mode_of(&out), expected(&out, 0o644));
        assert_eq!(mode_of(&out) & 0o007, 0);
    }

    #[test]
    fn a_sensor_directory_that_cannot_be_searched_is_an_error() {
        let dir = tempfile::tempdir().unwrap();
        let sub = dir.path().join("sensor");
        fs::create_dir(&sub).unwrap();
        let log = sub.join("s.log");
        append_to(&log, "a\n");
        fs::set_permissions(&sub, fs::Permissions::from_mode(0o000)).unwrap();
        let refused = fs::metadata(&log).is_err();
        let (mut a, mut c) = (Lines::default(), ctx());
        let mut sink = |_: &[Event]| Ok(());
        let got = Tail::new(&log, dir.path(), "falco").poll(&mut a, &mut c, &mut sink);
        fs::set_permissions(&sub, fs::Permissions::from_mode(0o700)).unwrap();
        if !refused {
            return; // run as root: nothing is refused
        }
        let err = got.unwrap_err();
        assert!(format!("{err:#}").contains("s.log"), "{err:#}");
    }

    #[test]
    fn lines_skipped_after_a_restart_still_age_a_held_record() {
        use crate::auditd::Auditd;
        let dir = tempfile::tempdir().unwrap();
        let log = dir.path().join("audit.log");
        let rec = "type=SYSCALL msg=audit(1.0:7): arch=c000003e syscall=4 pid=5 key=\"x\"";
        append_to(&log, &format!("{rec}\n{}", "garbage\n".repeat(62)));
        let mut written: Vec<Event> = Vec::new();
        {
            let (mut a, mut c) = (Auditd::default(), ctx());
            let mut sink = |e: &[Event]| {
                written.extend_from_slice(e);
                Ok(())
            };
            // One poll: the record held, 62 lines written.
            Tail::new(&log, dir.path(), "auditd")
                .poll(&mut a, &mut c, &mut sink)
                .unwrap();
        }
        assert_eq!(written.len(), 62);
        // Two more lines: the second is the 64th after the record, as in a
        // run that never stopped, so one poll gives the record up.
        append_to(&log, "garbage\ngarbage\n");
        let (mut a, mut c) = (Auditd::default(), ctx());
        let mut sink = |e: &[Event]| {
            written.extend_from_slice(e);
            Ok(())
        };
        Tail::new(&log, dir.path(), "auditd")
            .poll(&mut a, &mut c, &mut sink)
            .unwrap();
        assert_eq!(written.len(), 65);
        assert!(written[62..].iter().any(|e| e
            .raw
            .as_ref()
            .is_some_and(|r| r.to_string().contains("audit(1.0:7)"))));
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
