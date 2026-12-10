//! The SSH public keys an image is written to let in (`goatbuilder image
//! <model> --authorized-key FILE`, docs/design/goatbuilder-build-targets.md
//! section 3.5). A key list is a file of OpenSSH public key lines, one key a
//! line, with blank lines and `#` comments; several lists are merged, each key
//! once by its type and key. The list comes from the flags, else from the file
//! `GOATBUILDER_AUTHORIZED_KEYS` names; there is no default, and the running
//! machine's own key is never added.
//!
//! The image's builder writes the keys as items of a YAML list on the card and
//! runs as root, so a line is taken only when it is exactly one key: a type
//! below, its base64 key (which decodes, and names the same type), and a
//! comment of the characters in `COMMENT_CHARS`. No options before the key.

use std::path::{Path, PathBuf};

use anyhow::Result;
use base64::Engine as _;

/// The variable that names a key list when no `--authorized-key` is given.
pub(crate) const VAR: &str = "GOATBUILDER_AUTHORIZED_KEYS";

/// The key types a list may hold.
pub(crate) const TYPES: &[&str] = &[
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com",
    "sk-ecdsa-sha2-nistp256@openssh.com",
    "ssh-rsa",
];

/// What a comment may hold besides letters and digits: nothing that needs
/// quoting in YAML's double quotes or in a shell. 01-flash.sh takes the same set.
const COMMENT_CHARS: &str = " ._-@+=:,/()";
/// A list larger than this is not one.
const MAX_BYTES: u64 = 65536;
const MAX_BODY: usize = 16384;
const MAX_COMMENT: usize = 256;

/// One public key.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct Key {
    /// Its type, as the line names it (`ssh-ed25519`).
    pub kind: String,
    /// Its base64 key.
    pub body: String,
    /// Its comment, words joined by one space; may be empty.
    pub comment: String,
}

impl Key {
    /// The line 01-flash.sh writes: `<type> <base64>[ <comment>]`.
    pub(crate) fn line(&self) -> String {
        if self.comment.is_empty() {
            format!("{} {}", self.kind, self.body)
        } else {
            format!("{} {} {}", self.kind, self.body, self.comment)
        }
    }

    /// `SHA256:<base64>`, as ssh-keygen -l prints it.
    pub(crate) fn fingerprint(&self) -> String {
        use sha2::{Digest, Sha256};
        let blob = base64::engine::general_purpose::STANDARD
            .decode(&self.body)
            .unwrap_or_default();
        format!(
            "SHA256:{}",
            base64::engine::general_purpose::STANDARD_NO_PAD.encode(Sha256::digest(&blob))
        )
    }

    /// The key as a person finds it, never the whole key: its type and its
    /// comment, or its fingerprint when it has none.
    pub(crate) fn label(&self) -> String {
        if self.comment.is_empty() {
            format!("{} {}", self.kind, self.fingerprint())
        } else {
            format!("{} {}", self.kind, self.comment)
        }
    }
}

/// How a key list is given, for the messages that ask for one.
pub(crate) fn how() -> String {
    format!("give one with --authorized-key FILE (repeatable), or name it once in {VAR} (export {VAR}=~/zagros-overlay/authorized_keys): a file of OpenSSH public key lines, one a line")
}

/// GB-515: a step that writes or checks the keys an image lets in, and no key list.
pub(crate) fn missing(step: &str) -> anyhow::Error {
    goat_errors::coded("GB-515", format!("image step {step} needs the SSH public keys the image lets in, and there is no key list: {}", how())).into()
}

/// GB-516, about one file.
fn bad(file: &Path, why: String) -> anyhow::Error {
    goat_errors::coded("GB-516", format!("the key list {} {why}", file.display())).into()
}

/// The lists to read: the flags', else the one the variable names, else none.
pub(crate) fn sources(flags: &[PathBuf]) -> Option<Vec<PathBuf>> {
    if !flags.is_empty() {
        return Some(flags.to_vec());
    }
    let v = std::env::var_os(VAR).filter(|v| !v.is_empty())?;
    let p = PathBuf::from(&v);
    // A value written with a leading ~ (quoted, or in an env file) is the home directory's.
    let p = match (p.strip_prefix("~"), std::env::var_os("HOME")) {
        (Ok(rest), Some(h)) => PathBuf::from(h).join(rest),
        _ => p,
    };
    Some(vec![p])
}

/// Why a line is not exactly one key, or the key. Never the line's text.
fn parse(line: &str) -> std::result::Result<Key, &'static str> {
    if !line
        .chars()
        .all(|c| c.is_ascii() && (c == ' ' || c == '\t' || !c.is_ascii_control()))
    {
        return Err("it holds a character that is not printable ASCII");
    }
    let words: Vec<&str> = line.split_whitespace().collect();
    let kind = words[0];
    if !TYPES.contains(&kind) {
        return Err(if words.iter().skip(1).any(|w| TYPES.contains(w)) {
            "it has options or other words before the key type (the list takes the key alone)"
        } else {
            "it does not start with a key type this list takes (ssh-ed25519, ecdsa-sha2-nistp256/384/521, sk-ssh-ed25519@openssh.com, sk-ecdsa-sha2-nistp256@openssh.com, ssh-rsa)"
        });
    }
    let Some(body) = words.get(1) else {
        return Err("it has a key type and no key");
    };
    if body.len() < 16 || body.len() > MAX_BODY {
        return Err("its key is not the length of a public key");
    }
    let Ok(blob) = base64::engine::general_purpose::STANDARD.decode(body) else {
        return Err("its key is not base64 that decodes");
    };
    // The key names its own type first: a length, then the name.
    let named = blob
        .get(..4)
        .map(|n| u32::from_be_bytes([n[0], n[1], n[2], n[3]]) as usize)
        .and_then(|n| blob.get(4..4 + n));
    if named != Some(kind.as_bytes()) {
        return Err("its key is not a key of the type the line names");
    }
    let comment = words[2..].join(" ");
    if words[2..].iter().any(|w| TYPES.contains(w)) {
        return Err("it holds more than one key");
    }
    if comment.len() > MAX_COMMENT
        || !comment
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || COMMENT_CHARS.contains(c))
    {
        return Err("its comment holds a character other than letters, digits, spaces and . _ - @ + = : , / ( ), or is longer than 256");
    }
    Ok(Key {
        kind: kind.into(),
        body: (*body).into(),
        comment,
    })
}

/// Every key of the lists, in order, each once by its type and key (the first
/// comment kept). GB-516 for a file that cannot be read, holds no key, or has
/// a line that is not exactly one key, naming the file and the line.
pub(crate) fn load(files: &[PathBuf]) -> Result<Vec<Key>> {
    use std::io::Read as _;
    let mut out: Vec<Key> = Vec::new();
    for f in files {
        let mut text = String::new();
        let opened = std::fs::File::open(f).and_then(|h| {
            if !h.metadata()?.is_file() {
                return Err(std::io::Error::other("not a regular file"));
            }
            h.take(MAX_BYTES + 1).read_to_string(&mut text)
        });
        match opened {
            Err(e) => return Err(bad(f, format!("cannot be read: {e}"))),
            Ok(n) if n as u64 > MAX_BYTES => {
                return Err(bad(
                    f,
                    format!("is larger than {MAX_BYTES} bytes, so it is not a key list"),
                ))
            }
            Ok(_) => {}
        }
        let mut found = 0;
        for (i, line) in text.lines().enumerate() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let k = parse(line).map_err(|why| {
                goat_errors::coded(
                    "GB-516",
                    format!(
                        "{}:{}: the line is not exactly one OpenSSH public key: {why}",
                        f.display(),
                        i + 1
                    ),
                )
            })?;
            found += 1;
            if !out.iter().any(|o| o.kind == k.kind && o.body == k.body) {
                out.push(k);
            }
        }
        if found == 0 {
            return Err(bad(
                f,
                "holds no public key (only blank lines and # comments)".into(),
            ));
        }
    }
    Ok(out)
}

/// The merged list in a private file (a directory only this user can enter,
/// the file mode 0600), removed when this is dropped: the builder's scripts
/// read it from `AUTHORIZED_KEYS_FILE`.
pub(crate) struct ListFile {
    dir: PathBuf,
    pub path: PathBuf,
}

impl ListFile {
    pub(crate) fn write(keys: &[Key]) -> std::io::Result<ListFile> {
        use std::io::Write as _;
        let base = std::env::temp_dir();
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.subsec_nanos())
            .unwrap_or(0);
        let mut made = None;
        for i in 0..64u32 {
            let dir = base.join(format!(
                "goatbuilder-keys-{}-{nanos:x}-{i}",
                std::process::id()
            ));
            let mut b = std::fs::DirBuilder::new();
            #[cfg(unix)]
            {
                use std::os::unix::fs::DirBuilderExt as _;
                b.mode(0o700);
            }
            // create, never create_all: a directory already there (anyone's) is not taken.
            match b.create(&dir) {
                Ok(()) => {
                    made = Some(dir);
                    break;
                }
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(e),
            }
        }
        let dir =
            made.ok_or_else(|| std::io::Error::other("no fresh private directory could be made"))?;
        let list = ListFile {
            path: dir.join("authorized_keys"),
            dir,
        };
        let mut o = std::fs::OpenOptions::new();
        o.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt as _;
            o.mode(0o600);
        }
        let mut f = o.open(&list.path)?;
        for k in keys {
            writeln!(f, "{}", k.line())?;
        }
        f.sync_all()?;
        Ok(list)
    }
}

impl Drop for ListFile {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A throwaway public key line, made by ssh-keygen here (never a real key).
    fn keygen(dir: &Path, name: &str, comment: &str) -> String {
        let o = std::process::Command::new("ssh-keygen")
            .args(["-q", "-t", "ed25519", "-N", "", "-C", comment, "-f"])
            .arg(dir.join(name))
            .stdin(std::process::Stdio::null())
            .output()
            .expect("ssh-keygen");
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
        std::fs::read_to_string(dir.join(format!("{name}.pub")))
            .unwrap()
            .trim()
            .to_string()
    }

    #[test]
    fn a_key_is_written_back_as_read_and_named_by_comment_or_fingerprint() {
        let t = tempfile::tempdir().unwrap();
        let line = keygen(t.path(), "k", "zagros-operator");
        let k = parse(&line.replace(' ', "\t")).unwrap();
        assert_eq!(k.line(), line);
        assert_eq!(k.label(), "ssh-ed25519 zagros-operator");
        let o = std::process::Command::new("ssh-keygen")
            .args(["-l", "-f"])
            .arg(t.path().join("k.pub"))
            .output()
            .unwrap();
        let want = String::from_utf8_lossy(&o.stdout)
            .split_whitespace()
            .nth(1)
            .unwrap()
            .to_string();
        assert_eq!(k.fingerprint(), want);
        let bare = Key {
            comment: String::new(),
            ..k
        };
        assert_eq!(bare.label(), format!("ssh-ed25519 {want}"));
    }

    #[test]
    fn the_private_file_is_the_owners_alone_and_goes_when_dropped() {
        let t = tempfile::tempdir().unwrap();
        let k = parse(&keygen(t.path(), "k", "zagros-operator")).unwrap();
        let f = ListFile::write(std::slice::from_ref(&k)).unwrap();
        assert_eq!(
            std::fs::read_to_string(&f.path).unwrap(),
            format!("{}\n", k.line())
        );
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt as _;
            assert_eq!(
                std::fs::metadata(&f.path).unwrap().permissions().mode() & 0o077,
                0
            );
            assert_eq!(
                std::fs::metadata(f.path.parent().unwrap())
                    .unwrap()
                    .permissions()
                    .mode()
                    & 0o077,
                0
            );
        }
        let dir = f.path.parent().unwrap().to_path_buf();
        drop(f);
        assert!(!dir.exists());
    }
}
