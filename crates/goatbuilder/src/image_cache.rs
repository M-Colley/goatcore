//! The host's image cache (`GOATBUILDER_IMAGE_CACHE`): one OCI image layout, keyed by
//! digest, that `goatbuilder bundle` reads before any registry (docs/design/site-bundle.md,
//! the images).
//!
//! A registry counts a request for a manifest by digest against its pull limit (Docker
//! Hub's), even when the host already has the image. So an image whose digest the cache
//! holds is copied from it into the bundle's layout, blob by blob, and no registry is
//! asked; crane pulls only the rest, which are then added to the cache for the next
//! bundle on the host. Every blob copied, either way, has the bytes its digest names: the
//! cache is shared by every build on the host, and a blob with other bytes is not used.
//! Unset, every image is pulled, as before.

use std::path::{Path, PathBuf};

/// The cache this run reads, when `GOATBUILDER_IMAGE_CACHE` names one.
pub(crate) fn dir() -> Option<PathBuf> {
    std::env::var_os("GOATBUILDER_IMAGE_CACHE")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
}

fn blob_path(layout: &Path, digest: &str) -> Option<PathBuf> {
    let hex = digest.strip_prefix("sha256:")?;
    (hex.len() == 64 && hex.bytes().all(|b| b.is_ascii_hexdigit()))
        .then(|| layout.join("blobs/sha256").join(hex))
}

/// Whether a blob of `layout` has the bytes its digest names, hashed as it streams (a
/// layer can be large).
fn intact(layout: &Path, digest: &str) -> bool {
    use sha2::{Digest, Sha256};
    let Some(p) = blob_path(layout, digest) else {
        return false;
    };
    let Ok(mut f) = std::fs::File::open(p) else {
        return false;
    };
    let mut h = Sha256::new();
    std::io::copy(&mut f, &mut h).is_ok() && format!("sha256:{:x}", h.finalize()) == digest
}

/// The bytes of a manifest or index blob of `layout` (small JSON), only when they have
/// the digest that names them.
fn verified(layout: &Path, digest: &str) -> Option<Vec<u8>> {
    use sha2::{Digest, Sha256};
    let b = std::fs::read(blob_path(layout, digest)?).ok()?;
    (format!("sha256:{:x}", Sha256::digest(&b)) == digest).then_some(b)
}

/// Every blob the image or index `digest` needs (itself first), each verified; None when
/// one is missing or has other bytes.
fn closure(layout: &Path, digest: &str) -> Option<Vec<String>> {
    let mut out = vec![digest.to_string()];
    let b = verified(layout, digest)?;
    let v: serde_json::Value = serde_json::from_slice(&b).ok()?;
    let children = v["manifests"]
        .as_array()
        .into_iter()
        .flatten()
        .chain(v["config"].is_object().then_some(&v["config"]))
        .chain(v["layers"].as_array().into_iter().flatten());
    for c in children {
        let d = c["digest"].as_str()?;
        if c.get("mediaType")
            .and_then(|m| m.as_str())
            .is_some_and(|m| m.contains("manifest") || m.contains("index"))
        {
            out.extend(closure(layout, d)?);
        } else {
            intact(layout, d).then_some(())?;
            out.push(d.to_string());
        }
    }
    Some(out)
}

fn read_index(layout: &Path) -> serde_json::Value {
    std::fs::read_to_string(layout.join("index.json"))
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .unwrap_or_else(|| serde_json::json!({"schemaVersion": 2, "manifests": []}))
}

/// Whether `layout` holds the image `digest` whole, every blob with its own bytes.
pub(crate) fn holds(layout: &Path, digest: &str) -> bool {
    read_index(layout)["manifests"]
        .as_array()
        .is_some_and(|a| a.iter().any(|m| m["digest"] == digest))
        && closure(layout, digest).is_some()
}

/// A part file name no other copy on the host uses: this process, and a counter.
fn part_name(dst: &Path) -> PathBuf {
    use std::sync::atomic::{AtomicU64, Ordering};
    static N: AtomicU64 = AtomicU64::new(0);
    let n = N.fetch_add(1, Ordering::Relaxed);
    let mut name = dst.file_name().unwrap_or_default().to_os_string();
    name.push(format!(".part.{}.{n}", std::process::id()));
    dst.with_file_name(name)
}

/// Copy the image `digest` from the layout `from` into the layout `to`: its blobs, then
/// its entry in `to`'s index.json, written whole through a file beside it. Each blob
/// goes through a part file of its own (never a path another copy may hold, which can
/// be a hard link to that copy's own bundle) and is renamed into place. `shared` is set
/// for the host's cache, which several builds write at once: its index is rewritten under
/// a lock file kept in the cache. A bundle's layout gets no lock file.
pub(crate) fn copy(from: &Path, to: &Path, digest: &str, shared: bool) -> std::io::Result<()> {
    let err = |what: String| std::io::Error::other(what);
    let blobs = closure(from, digest)
        .ok_or_else(|| err(format!("{} does not hold {digest} whole", from.display())))?;
    std::fs::create_dir_all(to.join("blobs/sha256"))?;
    for d in &blobs {
        let (src, dst) = (blob_path(from, d).unwrap(), blob_path(to, d).unwrap());
        if intact(to, d) {
            continue;
        }
        let part = part_name(&dst);
        if std::fs::hard_link(&src, &part).is_err() {
            let mut w = std::fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&part)?;
            std::io::copy(&mut std::fs::File::open(&src)?, &mut w)?;
        }
        std::fs::rename(&part, &dst)?;
    }
    let lock = if shared {
        let f = std::fs::OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(to.join(".goatbuilder.lock"))?;
        f.lock()?;
        Some(f)
    } else {
        None
    };
    let entry = read_index(from)["manifests"]
        .as_array()
        .and_then(|a| a.iter().find(|m| m["digest"] == digest).cloned())
        .unwrap_or_else(|| {
            let b = verified(from, digest).unwrap_or_default();
            let mt = serde_json::from_slice::<serde_json::Value>(&b)
                .ok()
                .and_then(|v| v["mediaType"].as_str().map(String::from))
                .unwrap_or_else(|| "application/vnd.oci.image.manifest.v1+json".into());
            serde_json::json!({"mediaType": mt, "digest": digest, "size": b.len()})
        });
    let mut idx = read_index(to);
    if let Some(ms) = idx["manifests"].as_array_mut() {
        if !ms.iter().any(|m| m["digest"] == digest) {
            ms.push(entry);
        }
    }
    std::fs::write(to.join("oci-layout"), "{\"imageLayoutVersion\":\"1.0.0\"}")?;
    let part = part_name(&to.join("index.json"));
    std::fs::write(&part, serde_json::to_string(&idx).unwrap_or_default())?;
    std::fs::rename(&part, to.join("index.json"))?;
    match lock {
        Some(f) => f.unlock(),
        None => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn put(dir: &Path, b: &[u8]) -> String {
        use sha2::{Digest, Sha256};
        let hex = format!("{:x}", Sha256::digest(b));
        std::fs::create_dir_all(dir.join("blobs/sha256")).unwrap();
        std::fs::write(dir.join("blobs/sha256").join(&hex), b).unwrap();
        format!("sha256:{hex}")
    }

    /// A one-layer image in the layout `dir`, named in its index; its manifest digest.
    fn image(dir: &Path) -> (String, String) {
        let layer = put(dir, b"layer bytes");
        let config = put(dir, b"{\"architecture\":\"amd64\",\"os\":\"linux\"}");
        let m = serde_json::json!({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": config, "size": 1},
            "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar", "digest": layer, "size": 1}]});
        let d = put(dir, m.to_string().as_bytes());
        std::fs::write(
            dir.join("index.json"),
            serde_json::json!({"schemaVersion": 2, "manifests": [{"digest": d, "size": 1}]})
                .to_string(),
        )
        .unwrap();
        (d, layer)
    }

    #[test]
    fn a_part_file_another_copy_holds_is_left_unchanged() {
        // Two bundles on one host adding the same image: the other's part file (here a
        // hard link to its own bundle's blob) is never written through.
        let t = tempfile::tempdir().unwrap();
        let (from, to, other) = (
            t.path().join("from"),
            t.path().join("to"),
            t.path().join("other-bundle"),
        );
        let (d, layer) = image(&from);
        let hex = layer.trim_start_matches("sha256:");
        std::fs::create_dir_all(other.join("blobs/sha256")).unwrap();
        std::fs::write(other.join("blobs/sha256").join(hex), b"layer bytes").unwrap();
        std::fs::create_dir_all(to.join("blobs/sha256")).unwrap();
        let theirs = to.join("blobs/sha256").join(format!("{hex}.part"));
        std::fs::hard_link(other.join("blobs/sha256").join(hex), &theirs).unwrap();
        copy(&from, &to, &d, false).unwrap();
        assert_eq!(
            std::fs::read(&theirs).unwrap(),
            b"layer bytes",
            "the other copy's part file keeps its bytes"
        );
        assert_eq!(
            std::fs::read(other.join("blobs/sha256").join(hex)).unwrap(),
            b"layer bytes",
            "the other bundle's blob keeps its bytes"
        );
        assert!(holds(&to, &d));
    }

    #[test]
    fn a_copy_into_a_bundle_leaves_no_lock_file_and_one_into_the_cache_is_locked() {
        let t = tempfile::tempdir().unwrap();
        let (from, bundle, cache) = (
            t.path().join("from"),
            t.path().join("bundle"),
            t.path().join("cache"),
        );
        let (d, _) = image(&from);
        copy(&from, &bundle, &d, false).unwrap();
        let left: Vec<_> = std::fs::read_dir(&bundle)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        assert!(
            left.iter()
                .all(|n| ["blobs", "index.json", "oci-layout"].contains(&n.as_str())),
            "a bundle's layout holds only the layout: {left:?}"
        );
        assert!(
            std::fs::read_dir(bundle.join("blobs/sha256"))
                .unwrap()
                .all(|e| !e.unwrap().file_name().to_string_lossy().contains(".part")),
            "no part file is left"
        );
        copy(&from, &cache, &d, true).unwrap();
        assert!(holds(&cache, &d));
    }
}
