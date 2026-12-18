//! Temporary files and directories one run makes: each a new name, created by
//! the call that makes it (never one that already exists), readable by this
//! user only, and removed when its handle drops. A caller that cannot get one
//! refuses; it never falls back to a name of its own.
use std::io;
use std::path::Path;

/// A new directory under the temp directory, mode 0700.
pub fn private_dir(prefix: &str) -> io::Result<tempfile::TempDir> {
    private_dir_in(prefix, &std::env::temp_dir())
}

/// A new directory under `parent`, mode 0700.
pub fn private_dir_in(prefix: &str, parent: &Path) -> io::Result<tempfile::TempDir> {
    let mut b = tempfile::Builder::new();
    b.prefix(prefix);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        b.permissions(std::fs::Permissions::from_mode(0o700));
    }
    b.tempdir_in(parent)
}

/// A new file under the temp directory, created exclusively, mode 0600.
pub fn private_file(prefix: &str, suffix: &str) -> io::Result<tempfile::NamedTempFile> {
    let mut b = tempfile::Builder::new();
    b.prefix(prefix).suffix(suffix);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        b.permissions(std::fs::Permissions::from_mode(0o600));
    }
    b.tempfile_in(std::env::temp_dir())
}

/// Replaces what `f` holds with `text`, through its handle.
pub fn rewrite(f: &tempfile::NamedTempFile, text: &str) -> io::Result<()> {
    use std::io::{Seek, SeekFrom, Write};
    let mut h = f.as_file();
    h.set_len(0)?;
    h.seek(SeekFrom::Start(0))?;
    h.write_all(text.as_bytes())?;
    h.flush()
}

#[cfg(test)]
pub mod tests {
    use super::{private_dir_in, private_file, rewrite};

    /// The mode bits of `p`.
    #[cfg(unix)]
    pub fn mode(p: &std::path::Path) -> u32 {
        use std::os::unix::fs::PermissionsExt;
        std::fs::metadata(p).unwrap().permissions().mode() & 0o777
    }

    /// Plants a file at `p` and returns a check that it is still there, unchanged.
    pub fn plant(p: &std::path::Path) -> impl FnOnce() {
        std::fs::write(p, "planted").unwrap();
        let p = p.to_path_buf();
        move || {
            let after = std::fs::read_to_string(&p);
            let _ = std::fs::remove_file(&p);
            assert_eq!(after.unwrap(), "planted", "{} changed", p.display());
        }
    }

    #[test]
    fn each_directory_is_new_private_and_removed_after() {
        let parent = tempfile::tempdir().unwrap();
        let (a, b) = (
            private_dir_in("t-", parent.path()).unwrap(),
            private_dir_in("t-", parent.path()).unwrap(),
        );
        assert_ne!(a.path(), b.path());
        assert_eq!(a.path().parent(), Some(parent.path()));
        #[cfg(unix)]
        for d in [&a, &b] {
            assert_eq!(mode(d.path()), 0o700, "{}", d.path().display());
        }
        let gone = a.path().to_path_buf();
        drop(a);
        assert!(!gone.exists());
    }

    #[test]
    fn no_directory_is_an_error() {
        let parent = tempfile::tempdir().unwrap();
        let not_a_dir = parent.path().join("file");
        std::fs::write(&not_a_dir, "x").unwrap();
        assert!(private_dir_in("t-", &not_a_dir).is_err());
    }

    #[test]
    fn each_file_is_new_private_rewritten_in_place_and_removed_after() {
        let (a, b) = (
            private_file("t-", ".txt").unwrap(),
            private_file("t-", ".txt").unwrap(),
        );
        assert_ne!(a.path(), b.path());
        #[cfg(unix)]
        assert_eq!(mode(a.path()), 0o600);
        rewrite(&a, "a longer first text").unwrap();
        rewrite(&a, "second").unwrap();
        assert_eq!(std::fs::read_to_string(a.path()).unwrap(), "second");
        let gone = a.path().to_path_buf();
        drop(a);
        assert!(!gone.exists());
    }
}
