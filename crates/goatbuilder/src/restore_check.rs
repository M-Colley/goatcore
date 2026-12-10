//! `goatbuilder restore-check <PATH> --kind files`: the check an eviction
//! rebuild runs on a restored object or file store before loading it, so that
//! the restore carries data only (ADR 1319 decision 9,
//! docs/design/phoenix-restore-check.md).
//!
//! It walks a directory (or reads one file) and refuses, naming each path:
//! executables and scripts (ELF, Mach-O and PE headers, a `#!` line); PEM or
//! OpenSSH private keys and certificates; SSH public keys and `authorized_keys`
//! files; container images (an OCI layout, and any tar, zip or other archive
//! it cannot look inside); systemd units; cron entries; and anything that is
//! not a plain file or directory (a symbolic link, a device, a pipe), or that
//! is setuid or setgid. A gzip file is read through: its content is checked
//! as if it were the file. A file that cannot be read cannot be shown to be
//! data, so it is refused too.
//!
//! The check passes only when nothing is refused; otherwise it refuses with
//! GB-674. `--json` prints one canonical (RFC 8785) `goat-restore-check/v1`
//! object for the import's validation record.

use std::fs;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use anyhow::Result;
use regex::bytes::Regex;
use serde_json::{json, Value};

use crate::{extract, Check, Report, EXIT_REFUSED};

pub const SCHEMA: &str = "goat-restore-check/v1";
const REFUSED: &str = "GB-674";
/// How much of a file is read at a time.
const CHUNK: usize = 64 * 1024;
/// Bytes kept from the previous chunk, so a marker split across two chunks is
/// still found. Longer than any pattern below can match.
const OVERLAP: usize = 256;
/// How deep gzip is read through (a gzip inside a gzip is read once more).
const GZIP_DEPTH: u32 = 2;
const UNPACK: &str = ", which is not looked inside: unpack it into the restore and check again";

pub struct Options<'a> {
    pub path: &'a Path,
    pub kind: &'a str,
    pub json: bool,
    /// The table's colour choice, or None when stdout carries a document.
    pub table: Option<crate::output::ColorChoice>,
}

/// One refused path and why.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Finding {
    pub path: String,
    pub why: String,
}

/// What the walk saw.
#[derive(Debug, Default)]
pub struct Walk {
    pub files: u64,
    pub bytes: u64,
    pub refused: Vec<Finding>,
}

/// Content patterns that may appear anywhere in a file.
fn patterns() -> &'static [(Regex, &'static str)] {
    static P: OnceLock<Vec<(Regex, &'static str)>> = OnceLock::new();
    P.get_or_init(|| {
        let r = |s: &str| Regex::new(s).expect("static regex");
        vec![
            (
                r(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----"),
                "a PEM or OpenSSH private key",
            ),
            (
                r(r"-----BEGIN [A-Z0-9 ]{0,20}CERTIFICATE-----"),
                "a PEM certificate",
            ),
            (
                r(r"[a-z0-9-]{3,40}-cert-v01@openssh\.com"),
                "an OpenSSH certificate",
            ),
            (
                r(r"(?:^|[\s,;\x22'])(?:ssh-(?:rsa|dss|ed25519)|ecdsa-sha2-nistp(?:256|384|521)|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com) AAAA[0-9A-Za-z+/]{16}"),
                "an SSH public key (authorized_keys material)",
            ),
            (
                r(r"(?m)^[ \t]*Exec(?:Start|StartPre|StartPost|Condition|Stop|StopPost|Reload)="),
                "a systemd unit (an Exec line)",
            ),
            (
                r(r"(?m)^@(?:reboot|yearly|annually|monthly|weekly|daily|hourly|midnight)[ \t]"),
                "a cron entry",
            ),
        ]
    })
}

/// What a file's first bytes say it is, when that is not data. `None` for
/// data; gzip is reported by `is_gzip` and read through by the caller.
fn magic(head: &[u8]) -> Option<String> {
    let starts = |m: &[u8]| head.starts_with(m);
    if starts(b"\x7fELF") {
        return Some("an ELF executable or library".into());
    }
    for m in [
        &b"\xfe\xed\xfa\xce"[..],
        b"\xfe\xed\xfa\xcf",
        b"\xce\xfa\xed\xfe",
        b"\xcf\xfa\xed\xfe",
        b"\xca\xfe\xba\xbe",
        b"\xbe\xba\xfe\xca",
    ] {
        if starts(m) {
            return Some("a Mach-O executable or library".into());
        }
    }
    if starts(b"MZ") && head.len() >= 0x40 {
        let at = u32::from_le_bytes([head[0x3c], head[0x3d], head[0x3e], head[0x3f]]) as usize;
        if head.get(at..at + 4) == Some(b"PE\0\0") {
            return Some("a PE (Windows) executable or library".into());
        }
    }
    if starts(b"\xac\xed\x00\x05") {
        return Some("Java serialized objects, which run code when loaded".into());
    }
    if head.len() >= 2 && head[0] == 0x80 && (2..=5).contains(&head[1]) {
        return Some("a Python pickle, which runs code when loaded".into());
    }
    if starts(b"#!") {
        return Some("a script (a #! line)".into());
    }
    if head.get(257..262) == Some(b"ustar") {
        return Some(format!("a tar archive{UNPACK}"));
    }
    for (m, what) in [
        (&b"PK\x03\x04"[..], "a zip archive"),
        (b"\xfd7zXZ\x00", "an xz archive"),
        (b"\x28\xb5\x2f\xfd", "a zstd archive"),
        (b"7z\xbc\xaf\x27\x1c", "a 7z archive"),
        (b"BZh", "a bzip2 archive"),
    ] {
        if starts(m) {
            return Some(format!("{what}{UNPACK}"));
        }
    }
    None
}

fn is_gzip(head: &[u8]) -> bool {
    head.starts_with(b"\x1f\x8b")
}

/// What a path's name says it is, when that is not data.
fn by_name(rel: &Path) -> Option<&'static str> {
    let name = rel.file_name().and_then(|n| n.to_str()).unwrap_or("");
    if matches!(name, "authorized_keys" | "authorized_keys2") {
        return Some("an SSH authorized_keys file");
    }
    if name == "oci-layout" {
        return Some("a container image (an OCI image layout)");
    }
    if matches!(name, "crontab" | "anacrontab")
        || rel.components().any(|c| {
            matches!(
                c.as_os_str().to_str(),
                Some(
                    "cron.d"
                        | "cron.hourly"
                        | "cron.daily"
                        | "cron.weekly"
                        | "cron.monthly"
                        | "crontabs"
                )
            )
        })
    {
        return Some("a cron entry (by its name or directory)");
    }
    const UNITS: [&str; 10] = [
        ".service",
        ".socket",
        ".timer",
        ".path",
        ".mount",
        ".automount",
        ".swap",
        ".target",
        ".slice",
        ".scope",
    ];
    if UNITS
        .iter()
        .any(|s| name.ends_with(s) && name.len() > s.len())
    {
        return Some("a systemd unit (by its name)");
    }
    None
}

/// Every reason a stream's content is not data, each once, in the order found.
fn scan(r: &mut dyn Read, depth: u32) -> io::Result<Vec<String>> {
    let mut found: Vec<String> = Vec::new();
    let add = |w: &str, found: &mut Vec<String>| {
        if !found.iter().any(|f| f == w) {
            found.push(w.to_string());
        }
    };
    let mut buf = vec![0u8; CHUNK];
    // The first chunk decides the file's kind from its header.
    let mut head = Vec::with_capacity(CHUNK);
    while head.len() < CHUNK {
        let n = r.read(&mut buf[..CHUNK - head.len()])?;
        if n == 0 {
            break;
        }
        head.extend_from_slice(&buf[..n]);
    }
    if is_gzip(&head) {
        if depth == 0 {
            add("gzip nested deeper than is read through", &mut found);
            return Ok(found);
        }
        let mut inner = flate2::read::MultiGzDecoder::new(io::Cursor::new(head).chain(r));
        return scan(&mut inner, depth - 1);
    }
    if let Some(w) = magic(&head) {
        add(&w, &mut found);
    }
    let mut window = head;
    loop {
        for (re, w) in patterns() {
            if re.is_match(&window) {
                add(w, &mut found);
            }
        }
        let keep = window.len().saturating_sub(OVERLAP);
        window.drain(..keep);
        let n = r.read(&mut buf)?;
        if n == 0 {
            break;
        }
        window.extend_from_slice(&buf[..n]);
    }
    Ok(found)
}

fn shown(rel: &Path) -> String {
    let s = rel.to_string_lossy();
    if s.is_empty() {
        ".".into()
    } else {
        s.into_owned()
    }
}

fn refuse(w: &mut Walk, rel: &Path, why: impl Into<String>) {
    w.refused.push(Finding {
        path: shown(rel),
        why: why.into(),
    });
}

fn file(w: &mut Walk, abs: &Path, rel: &Path, meta: &fs::Metadata) {
    w.files += 1;
    w.bytes += meta.len();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = meta.permissions().mode();
        if mode & 0o4000 != 0 {
            refuse(w, rel, "setuid");
        }
        if mode & 0o2000 != 0 {
            refuse(w, rel, "setgid");
        }
        if mode & 0o111 != 0 {
            refuse(w, rel, "an executable mode bit");
        }
    }
    if let Some(why) = by_name(rel) {
        refuse(w, rel, why);
    }
    match fs::File::open(abs).and_then(|mut f| scan(&mut f, GZIP_DEPTH)) {
        Ok(found) => {
            for why in found {
                refuse(w, rel, why);
            }
        }
        Err(e) => refuse(
            w,
            rel,
            format!("could not be read, so cannot be shown to be data: {e}"),
        ),
    }
}

fn walk(w: &mut Walk, root: &Path, rel: &Path) {
    let abs = root.join(rel);
    let meta = match fs::symlink_metadata(&abs) {
        Ok(m) => m,
        Err(e) => {
            return refuse(
                w,
                rel,
                format!("could not be read, so cannot be shown to be data: {e}"),
            )
        }
    };
    let t = meta.file_type();
    if t.is_symlink() {
        return refuse(w, rel, "a symbolic link");
    }
    if t.is_file() {
        return file(w, &abs, rel, &meta);
    }
    if !t.is_dir() {
        return refuse(
            w,
            rel,
            "not a plain file or directory (a device, pipe or socket)",
        );
    }
    // An entry the listing cannot return leaves the directory unchecked, so
    // the directory is refused, as an unreadable one is.
    let mut names: Vec<PathBuf> = match fs::read_dir(&abs).and_then(|it| {
        it.map(|e| e.map(|e| PathBuf::from(e.file_name())))
            .collect()
    }) {
        Ok(names) => names,
        Err(e) => {
            return refuse(
                w,
                rel,
                format!("could not be read, so cannot be shown to be data: {e}"),
            )
        }
    };
    names.sort();
    for n in names {
        walk(w, root, &rel.join(n));
    }
}

/// Walk `path`: a directory, or one file.
pub fn check_files(path: &Path) -> Walk {
    let mut w = Walk::default();
    match fs::symlink_metadata(path) {
        Ok(m) if m.is_file() => {
            let rel = PathBuf::from(path.file_name().unwrap_or_default());
            file(&mut w, path, &rel, &m);
        }
        _ => walk(&mut w, path, Path::new("")),
    }
    w
}

/// The `goat-restore-check/v1` object.
pub fn document(kind: &str, w: &Walk) -> Value {
    json!({
        "schema": SCHEMA,
        "kind": kind,
        "files": w.files,
        "bytes": w.bytes,
        "refused": w.refused.iter().map(|f| json!({"path": f.path, "why": f.why})).collect::<Vec<_>>(),
        "passed": w.refused.is_empty(),
    })
}

fn refusal(w: &Walk) -> Option<anyhow::Error> {
    (!w.refused.is_empty()).then(|| {
        let mut paths: Vec<&str> = w.refused.iter().map(|f| f.path.as_str()).collect();
        paths.dedup();
        goat_errors::coded(
            REFUSED,
            format!(
                "the restore holds something other than data: {} paths refused, {} files read ({}). In an eviction rebuild a restore is loaded only when it holds data only (ADR 1319 decision 9)",
                paths.len(),
                w.files,
                paths.join(", ")
            ),
        )
        .into()
    })
}

fn checks(w: &Walk) -> Vec<Check> {
    if w.refused.is_empty() {
        return vec![Check {
            name: "data only".into(),
            ok: true,
            detail: format!("{} files, {} bytes: nothing but data", w.files, w.bytes),
            fix: None,
        }];
    }
    w.refused
        .iter()
        .map(|f| Check {
            name: f.path.clone(),
            ok: false,
            detail: f.why.clone(),
            fix: None,
        })
        .collect()
}

pub fn run(o: &Options) -> Result<Report> {
    if fs::symlink_metadata(o.path).is_err() {
        return Err(goat_errors::coded(
            "GB-242",
            format!("restore-check: {} does not exist", o.path.display()),
        )
        .into());
    }
    let w = check_files(o.path);
    if o.json {
        println!("{}", extract::canonical(&document(o.kind, &w))?);
    }
    let shown = if o.json { Vec::new() } else { checks(&w) };
    match refusal(&w) {
        None => Ok(Report::new("restore-check", shown, EXIT_REFUSED)),
        Some(e) => {
            if let (false, Some(color)) = (o.json, o.table) {
                let r = Report::new("restore-check", shown, EXIT_REFUSED);
                println!(
                    "{}",
                    crate::output::render(&r, crate::OutputFormat::Table, color)
                );
            }
            Err(e)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    fn put(root: &Path, rel: &str, bytes: &[u8]) {
        let f = root.join(rel);
        fs::create_dir_all(f.parent().unwrap()).unwrap();
        fs::write(f, bytes).unwrap();
    }

    fn gz(bytes: &[u8]) -> Vec<u8> {
        let mut e = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
        e.write_all(bytes).unwrap();
        e.finish().unwrap()
    }

    fn why(w: &Walk, path: &str) -> Vec<String> {
        w.refused
            .iter()
            .filter(|f| f.path == path)
            .map(|f| f.why.clone())
            .collect()
    }

    fn pe() -> Vec<u8> {
        let mut b = vec![0u8; 0x100];
        b[0] = b'M';
        b[1] = b'Z';
        b[0x3c] = 0x80;
        b[0x80..0x84].copy_from_slice(b"PE\0\0");
        b
    }

    fn tar_header() -> Vec<u8> {
        let mut b = vec![0u8; 1024];
        b[..8].copy_from_slice(b"data.csv");
        b[257..263].copy_from_slice(b"ustar\0");
        b
    }

    /// A tree of CSV, JSON, Parquet-like bytes and gzip'd CSV passes.
    #[test]
    fn data_passes() {
        let t = tempfile::tempdir().unwrap();
        put(t.path(), "a/rows.csv", b"id,name\n1,ana\n2,ben\n");
        put(
            t.path(),
            "a/b/doc.json",
            br#"{"k":"v","note":"MZ is two letters"}"#,
        );
        put(
            t.path(),
            "p/part-0.parquet",
            b"PAR1\x15\x00\x15\x1c\x15\x1cPAR1",
        );
        put(t.path(), "rows.csv.gz", &gz(b"id\n1\n"));
        put(t.path(), "MZ.txt", b"MZ but no PE header");
        let w = check_files(t.path());
        assert!(w.refused.is_empty(), "{:?}", w.refused);
        assert_eq!(w.files, 5);
        assert!(refusal(&w).is_none());
        let doc = document("files", &w);
        assert_eq!(doc["passed"], true);
        assert_eq!(doc["schema"], SCHEMA);
    }

    /// Each kind ADR 1319 decision 9 names is refused, and named.
    #[test]
    fn each_non_data_kind_is_refused() {
        let t = tempfile::tempdir().unwrap();
        let r = t.path();
        let key = ["-----BEGIN OPENSSH ", "PRIVATE KEY-----\nb3Blbg==\n"].concat();
        let rsa = ["-----BEGIN RSA ", "PRIVATE KEY-----\nMIIE\n"].concat();
        let cert = ["-----BEGIN ", "CERTIFICATE-----\nMIIB\n"].concat();
        let cases: Vec<(&str, Vec<u8>, &str)> = vec![
            ("bin/elf", b"\x7fELF\x02\x01\x01".to_vec(), "ELF"),
            ("bin/macho", b"\xcf\xfa\xed\xfe\x07".to_vec(), "Mach-O"),
            ("bin/app.exe", pe(), "PE"),
            ("run.sh", b"#!/bin/sh\necho hi\n".to_vec(), "script"),
            ("k/id", key.into_bytes(), "private key"),
            ("k/rsa.txt", rsa.into_bytes(), "private key"),
            ("k/ca.crt", cert.into_bytes(), "certificate"),
            (
                "k/id-cert.pub",
                b"ssh-ed25519-cert-v01@openssh.com AAAAIHNzaC1lZDI1NTE5LWNlcnQ".to_vec(),
                "OpenSSH certificate",
            ),
            (
                "home/x/.ssh/authorized_keys",
                b"# none\n".to_vec(),
                "authorized_keys",
            ),
            (
                "keys.txt",
                b"ana,ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample\n".to_vec(),
                "SSH public key",
            ),
            (
                "img/oci-layout",
                br#"{"imageLayoutVersion":"1.0.0"}"#.to_vec(),
                "OCI",
            ),
            ("img/layer.tar", tar_header(), "tar archive"),
            ("z.zip", b"PK\x03\x04rest".to_vec(), "zip archive"),
            ("units/goat.service", b"[Unit]\n".to_vec(), "systemd unit"),
            (
                "units/x.conf",
                b"[Service]\nExecStart=/bin/true\n".to_vec(),
                "systemd unit",
            ),
            ("etc/cron.d/job", b"* * * * * root true\n".to_vec(), "cron"),
            ("jobs.txt", b"@reboot /usr/bin/true\n".to_vec(), "cron"),
            ("rows.csv.gz", gz(b"#!/bin/sh\n"), "script"),
            ("double.gz", gz(&gz(&gz(b"x"))), "gzip nested"),
            ("obj.ser", b"\xac\xed\x00\x05sr".to_vec(), "Java serialized"),
            (
                "model.pkl",
                b"\x80\x04\x95\x10\x00".to_vec(),
                "Python pickle",
            ),
            (
                "units/c.conf",
                b"[Service]\nExecCondition=/bin/true\n".to_vec(),
                "systemd unit",
            ),
        ];
        for (p, b, _) in &cases {
            put(r, p, b);
        }
        let w = check_files(r);
        for (p, _, want) in &cases {
            let got = why(&w, p);
            assert!(
                got.iter().any(|g| g.contains(want)),
                "{p}: want {want}, got {got:?}"
            );
        }
        let e = refusal(&w).expect("refused");
        let c = e.downcast_ref::<goat_errors::Coded>().unwrap();
        assert_eq!(c.code, "GB-674");
        assert!(
            c.message.contains(&format!(
                "{} paths refused, {} files read",
                cases.len(),
                cases.len()
            )),
            "{}",
            c.message
        );
        assert_eq!(document("files", &w)["passed"], false);
    }

    /// A marker split across two read chunks is still found.
    #[test]
    fn a_marker_across_a_chunk_boundary_is_found() {
        let t = tempfile::tempdir().unwrap();
        let mut b = vec![b'a'; CHUNK - 10];
        b.extend_from_slice(["-----BEGIN EC ", "PRIVATE KEY-----"].concat().as_bytes());
        put(t.path(), "big.txt", &b);
        let w = check_files(t.path());
        assert_eq!(
            why(&w, "big.txt"),
            vec!["a PEM or OpenSSH private key".to_string()]
        );
    }

    /// Links, setuid files and unreadable entries are refused.
    #[cfg(unix)]
    #[test]
    fn links_and_setuid_are_refused() {
        use std::os::unix::fs::PermissionsExt;
        let t = tempfile::tempdir().unwrap();
        put(t.path(), "rows.csv", b"1\n");
        std::os::unix::fs::symlink("/etc/passwd", t.path().join("link")).unwrap();
        put(t.path(), "s.csv", b"1\n");
        fs::set_permissions(t.path().join("s.csv"), fs::Permissions::from_mode(0o4644)).unwrap();
        let w = check_files(t.path());
        assert_eq!(why(&w, "link"), vec!["a symbolic link".to_string()]);
        assert_eq!(why(&w, "s.csv"), vec!["setuid".to_string()]);
        put(t.path(), "x.csv", b"1\n");
        fs::set_permissions(t.path().join("x.csv"), fs::Permissions::from_mode(0o755)).unwrap();
        let w = check_files(t.path());
        assert_eq!(why(&w, "x.csv"), vec!["an executable mode bit".to_string()]);
        assert!(why(&w, "rows.csv").is_empty());
    }

    /// One file can be checked on its own.
    #[test]
    fn one_file_is_checked() {
        let t = tempfile::tempdir().unwrap();
        put(t.path(), "x.sh", b"#!/bin/bash\n");
        let w = check_files(&t.path().join("x.sh"));
        assert_eq!(w.files, 1);
        assert_eq!(why(&w, "x.sh"), vec!["a script (a #! line)".to_string()]);
    }
}
