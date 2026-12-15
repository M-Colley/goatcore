//! The watched files, keyed as the kernel half sees them: the superblock's
//! device number and the inode number.

use std::os::unix::fs::MetadataExt;
use std::path::Path;

use goat_edr_sensor_common::kernel_dev;

/// A watched file: `(kernel dev, inode)` and its path.
pub type Watched = ((u32, u64), String);

/// `(kernel dev, inode)` and the path, for each watched path. A directory
/// stands for itself and the regular files directly inside it. A path that
/// does not exist is skipped and returned in the second list.
pub fn resolve(paths: &[impl AsRef<Path>]) -> (Vec<Watched>, Vec<String>) {
    let mut out = Vec::new();
    let mut missing = Vec::new();
    let key = |md: &std::fs::Metadata| {
        let d = md.dev();
        (kernel_dev(libc::major(d), libc::minor(d)), md.ino())
    };
    for p in paths {
        let p = p.as_ref();
        let Ok(md) = std::fs::metadata(p) else {
            missing.push(p.display().to_string());
            continue;
        };
        out.push((key(&md), p.display().to_string()));
        if md.is_dir() {
            let Ok(rd) = std::fs::read_dir(p) else {
                continue;
            };
            for e in rd.flatten() {
                if let Ok(m) = e.metadata() {
                    if m.is_file() {
                        out.push((key(&m), e.path().display().to_string()));
                    }
                }
            }
        }
    }
    (out, missing)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_directory_stands_for_itself_and_its_files_and_a_missing_path_is_named() {
        let t = tempfile::tempdir().unwrap();
        std::fs::write(t.path().join("goatnet.toml"), "x").unwrap();
        std::fs::create_dir(t.path().join("sub")).unwrap();
        let gone = t.path().join("gone");
        let (keys, missing) = resolve(&[t.path().to_path_buf(), gone.clone()]);
        let paths: Vec<_> = keys.iter().map(|(_, p)| p.clone()).collect();
        assert_eq!(keys.len(), 2, "{paths:?}");
        assert!(paths.contains(&t.path().join("goatnet.toml").display().to_string()));
        assert_eq!(missing, vec![gone.display().to_string()]);
        let md = std::fs::metadata(t.path().join("goatnet.toml")).unwrap();
        let ((dev, ino), _) = keys
            .iter()
            .find(|(_, p)| p.ends_with("goatnet.toml"))
            .unwrap();
        assert_eq!(*ino, md.ino());
        assert_eq!(*dev >> 20, libc::major(md.dev()));
    }
}
