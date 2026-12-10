//! `goatbuilder bundle <env> --site <site>` (docs/design/site-bundle.md, build
//! order step 2, the images): on a goatlite checkout, every image the lite
//! preset pins is copied by digest into one OCI layout and named in
//! manifest.json; a dry run writes nothing; without crane nothing is written
//! (GB-455); a copy that changes a digest is refused.

use std::path::{Path, PathBuf};
use std::process::Command;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

/// A goatlite checkout: the learner's file, the pin tables and the script that
/// lists the images.
fn lite_checkout() -> tempfile::TempDir {
    let t = tempfile::tempdir().unwrap();
    let d = t.path();
    std::fs::write(d.join("goatlite.yaml"), "schema: goatbuilder/v1\npreset: lite\nlite:\n  name: pasture\n  host: 192.0.2.10\n  ssh_user: ubuntu\n  admin: admin@example.org\n").unwrap();
    for f in [
        "ops/scripts/standup-images.py",
        "ops/scripts/goatlite-render.py",
        "ops/pins/fleet-pins.yaml",
        "ops/pins/lite-pins.yaml",
        "ops/ansible/group_vars/all.yml",
    ] {
        let to = d.join(f);
        std::fs::create_dir_all(to.parent().unwrap()).unwrap();
        if repo().join(f).is_file() {
            std::fs::copy(repo().join(f), &to).unwrap();
        }
    }
    copy_dir(&repo().join("ops/consistency"), &d.join("ops/consistency"));
    copy_dir(&repo().join("ops/scripts/lib"), &d.join("ops/scripts/lib"));
    // This checkout's roles download nothing (tests/bundle_binaries.rs covers bin/).
    std::fs::write(d.join("ops/scripts/bundle-binaries.py"), "print('[]')\n").unwrap();
    t
}

fn copy_dir(from: &Path, to: &Path) {
    if !from.is_dir() {
        return;
    }
    std::fs::create_dir_all(to).unwrap();
    for e in std::fs::read_dir(from).unwrap() {
        let e = e.unwrap();
        if e.file_type().unwrap().is_dir() {
            copy_dir(&e.path(), &to.join(e.file_name()));
        } else {
            std::fs::copy(e.path(), to.join(e.file_name())).unwrap();
        }
    }
}

/// A stand-in crane on PATH: `pull --format oci <ref>... <dir>` writes an OCI
/// index naming each ref's digest (or a changed digest when told to);
/// `version` prints one.
fn fake_crane(dir: &Path, change: bool) -> PathBuf {
    let bin = dir.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    let body = format!(
        "#!/usr/bin/env python3\nimport json, os, sys\nif sys.argv[1] == 'version':\n    print('v0.20.2'); sys.exit(0)\nargs = [a for a in sys.argv[2:] if a not in ('--format', 'oci')]\nrefs, out = args[:-1], args[-1]\nos.makedirs(out, exist_ok=True)\nds = [r.rsplit('@', 1)[1] for r in refs]\nif {change}: ds[0] = 'sha256:' + '0' * 64\njson.dump({{'schemaVersion': 2, 'manifests': [{{'digest': d}} for d in ds]}}, open(os.path.join(out, 'index.json'), 'w'))\n",
        change = if change { "True" } else { "False" }
    );
    std::fs::write(bin.join("crane"), body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(bin.join("crane"), std::fs::Permissions::from_mode(0o755))
            .unwrap();
    }
    bin
}

fn run(root: &Path, path: &str, extra: &[&str]) -> (i32, String) {
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["-o", "json", "bundle", "-C"])
        .arg(root)
        .args(["pasture", "--site", "pasture", "--out"])
        .arg(root.join("out"))
        .args(extra)
        .env("PATH", path)
        .env("HOME", root.join("home"))
        .output()
        .unwrap();
    (
        o.status.code().unwrap_or(-1),
        format!(
            "{}{}",
            String::from_utf8_lossy(&o.stdout),
            String::from_utf8_lossy(&o.stderr)
        ),
    )
}

fn pinned(root: &Path) -> Vec<String> {
    let o = Command::new("python3")
        .arg(root.join("ops/scripts/standup-images.py"))
        .args(["--preset", "lite"])
        .current_dir(root)
        .output()
        .unwrap();
    String::from_utf8_lossy(&o.stdout)
        .lines()
        .map(String::from)
        .filter(|l| !l.is_empty())
        .collect()
}

fn system_path() -> String {
    std::env::var("PATH").unwrap_or_default()
}

#[test]
fn the_bundle_holds_every_pinned_digest() {
    let t = lite_checkout();
    let refs = pinned(t.path());
    assert!(refs.len() >= 5, "the lite preset pins images: {refs:?}");
    let bin = fake_crane(t.path(), false);
    let (rc, out) = run(
        t.path(),
        &format!("{}:{}", bin.display(), system_path()),
        &[],
    );
    assert_eq!(rc, 0, "{out}");
    let m: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(t.path().join("out/manifest.json")).unwrap())
            .unwrap();
    assert_eq!(m["schema"], "goatbuilder.site-bundle/v1");
    let digests: Vec<&str> = m["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["digest"].as_str().unwrap())
        .collect();
    for r in &refs {
        assert!(
            digests.contains(&r.rsplit_once('@').unwrap().1),
            "{r} is in the manifest"
        );
    }
    assert_eq!(m["tools"][0]["name"], "crane");
    assert_eq!(m["tools"][0]["version"], "v0.20.2");
}

#[test]
fn a_dry_run_writes_nothing() {
    let t = lite_checkout();
    let bin = fake_crane(t.path(), false);
    let (rc, out) = run(
        t.path(),
        &format!("{}:{}", bin.display(), system_path()),
        &["--dry-run"],
    );
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("crane pull --format oci"), "{out}");
    assert!(!t.path().join("out").exists());
}

#[test]
fn without_crane_nothing_is_written() {
    let t = lite_checkout();
    // A PATH with python3 and git but no crane.
    let dir = t.path().join("nocrane");
    std::fs::create_dir_all(&dir).unwrap();
    for tool in ["python3", "git"] {
        if let Some(p) = std::env::split_paths(&system_path())
            .map(|d| d.join(tool))
            .find(|p| p.is_file())
        {
            std::os::unix::fs::symlink(p, dir.join(tool)).unwrap();
        }
    }
    let (rc, out) = run(t.path(), &dir.display().to_string(), &[]);
    assert_ne!(rc, 0, "{out}");
    assert!(out.contains("GB-455"), "{out}");
    assert!(!t.path().join("out/manifest.json").exists());
}

#[test]
fn a_copy_that_changes_a_digest_is_refused() {
    let t = lite_checkout();
    let bin = fake_crane(t.path(), true);
    let (rc, out) = run(
        t.path(),
        &format!("{}:{}", bin.display(), system_path()),
        &[],
    );
    assert_ne!(rc, 0, "{out}");
    assert!(out.contains("does not hold the pinned digest"), "{out}");
    assert!(!t.path().join("out/manifest.json").exists());
}

/// The bundle names each image in its layout by its pin, so a host's
/// `docker load` registers it under the digest the pre-pull looks for.
#[test]
fn the_layout_names_each_image_by_its_pin() {
    let t = lite_checkout();
    let refs = pinned(t.path());
    let bin = fake_crane(t.path(), false);
    let (rc, out) = run(
        t.path(),
        &format!("{}:{}", bin.display(), system_path()),
        &[],
    );
    assert_eq!(rc, 0, "{out}");
    let idx: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(t.path().join("out/images/index.json")).unwrap(),
    )
    .unwrap();
    let names: Vec<&str> = idx["manifests"]
        .as_array()
        .unwrap()
        .iter()
        .map(|m| {
            m["annotations"]["io.containerd.image.name"]
                .as_str()
                .unwrap()
        })
        .collect();
    for r in &refs {
        let (name, digest) = r.rsplit_once('@').unwrap();
        let repo = name
            .rsplit_once(':')
            .filter(|(_, t)| !t.contains('/'))
            .map(|(n, _)| n)
            .unwrap_or(name);
        assert!(
            names.contains(&format!("{repo}@{digest}").as_str()),
            "{r}: {names:?}"
        );
    }
}

/// standup --bundle and join-node --bundle refuse, before phase 1, a bundle
/// that is not this run's (GB-458).
#[test]
fn a_bundle_for_another_run_is_refused_before_phase_1() {
    let t = lite_checkout();
    let bin = fake_crane(t.path(), false);
    let (rc, out) = run(
        t.path(),
        &format!("{}:{}", bin.display(), system_path()),
        &[],
    );
    assert_eq!(rc, 0, "{out}");
    let m = t.path().join("out/manifest.json");
    let text = std::fs::read_to_string(&m).unwrap();
    std::fs::write(
        &m,
        text.replace("\"site\": \"pasture\"", "\"site\": \"meadow\""),
    )
    .unwrap();
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["standup", "-C"])
        .arg(t.path())
        .args(["pasture", "--site", "pasture", "--dry-run", "--bundle"])
        .arg(t.path().join("out"))
        .env("HOME", t.path().join("home"))
        .output()
        .unwrap();
    let text = format!(
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    );
    assert!(
        !o.status.success() && text.contains("GB-458") && text.contains("built for pasture/meadow"),
        "{text}"
    );
}

// ---- GOATBUILDER_IMAGE_CACHE: a host-wide OCI layout read before any registry ----
//
// A digest GET still counts against a registry's pull limit (Docker Hub's), so an image
// whose digest the cache holds is copied from the cache with no registry request; crane
// pulls only the rest, and they are added to the cache.

fn sha_hex(b: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    format!("{:x}", Sha256::digest(b))
}

/// Write `b` as a blob of the OCI layout at `dir`; its digest.
fn blob(dir: &Path, b: &[u8]) -> String {
    let hex = sha_hex(b);
    std::fs::create_dir_all(dir.join("blobs/sha256")).unwrap();
    std::fs::write(dir.join("blobs/sha256").join(&hex), b).unwrap();
    format!("sha256:{hex}")
}

/// One small image (config, layer, manifest) as blobs of `dir`; its manifest digest.
fn image_blobs(dir: &Path, name: &str) -> String {
    let config = format!("{{\"architecture\":\"amd64\",\"os\":\"linux\",\"config\":{{\"Labels\":{{\"name\":\"{name}\"}}}}}}");
    let layer = format!("layer of {name}");
    let (c, l) = (blob(dir, config.as_bytes()), blob(dir, layer.as_bytes()));
    let manifest = serde_json::json!({
        "schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": c, "size": config.len()},
        "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar", "digest": l, "size": layer.len()}],
    });
    blob(dir, manifest.to_string().as_bytes())
}

/// An OCI layout at `dir` whose index names `digests` (their blobs already written).
fn index(dir: &Path, digests: &[&str]) {
    std::fs::write(dir.join("oci-layout"), "{\"imageLayoutVersion\":\"1.0.0\"}").unwrap();
    let ms: Vec<_> = digests.iter().map(|d| {
        let size = std::fs::metadata(dir.join("blobs/sha256").join(d.trim_start_matches("sha256:"))).unwrap().len();
        serde_json::json!({"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": d, "size": size})
    }).collect();
    std::fs::write(
        dir.join("index.json"),
        serde_json::json!({"schemaVersion": 2, "manifests": ms}).to_string(),
    )
    .unwrap();
}

/// A crane that pulls from a stand-in registry (an OCI layout at $FAKE_REGISTRY):
/// `pull --format oci <ref>... <dir>` appends each ref's blobs and index entry to the
/// layout at <dir>, as crane does; every call is logged to $CRANE_LOG.
fn registry_crane(dir: &Path) -> PathBuf {
    let bin = dir.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    let body = r#"#!/usr/bin/env python3
import json, os, shutil, sys
with open(os.environ["CRANE_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
if sys.argv[1] == "version":
    print("v0.20.2"); sys.exit(0)
args = [a for a in sys.argv[2:] if a not in ("--format", "oci")]
refs, out = args[:-1], args[-1]
reg = os.environ["FAKE_REGISTRY"]
os.makedirs(os.path.join(out, "blobs/sha256"), exist_ok=True)
idx_path = os.path.join(out, "index.json")
idx = json.load(open(idx_path)) if os.path.exists(idx_path) else {"schemaVersion": 2, "manifests": []}
def copy(d):
    h = d.split(":", 1)[1]
    src = os.path.join(reg, "blobs/sha256", h)
    shutil.copyfile(src, os.path.join(out, "blobs/sha256", h))
    try:
        m = json.load(open(src))
    except Exception:
        return
    if "schemaVersion" not in m:
        return
    for c in ([m["config"]] if "config" in m else []) + m.get("layers", []) + m.get("manifests", []):
        copy(c["digest"])
for r in refs:
    d = r.rsplit("@", 1)[1]
    copy(d)
    idx["manifests"].append({"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": d, "size": os.path.getsize(os.path.join(reg, "blobs/sha256", d.split(":", 1)[1]))})
open(os.path.join(out, "oci-layout"), "w").write('{"imageLayoutVersion":"1.0.0"}')
json.dump(idx, open(idx_path, "w"))
"#;
    std::fs::write(bin.join("crane"), body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(bin.join("crane"), std::fs::Permissions::from_mode(0o755))
            .unwrap();
    }
    bin
}

struct CacheLab {
    t: tempfile::TempDir,
    refs: Vec<String>,
}

/// A goatlite checkout whose pins name two Docker Hub images (nginx, traefik), each a
/// real image in the stand-in registry, and an empty cache.
fn cache_lab() -> CacheLab {
    let t = lite_checkout();
    let reg = t.path().join("registry");
    let refs: Vec<String> = [
        "docker.io/library/nginx:1.30.6-alpine",
        "docker.io/library/traefik:v3.7.16",
    ]
    .iter()
    .map(|n| format!("{n}@{}", image_blobs(&reg, n)))
    .collect();
    let ds: Vec<String> = refs
        .iter()
        .map(|r| r.rsplit_once('@').unwrap().1.to_string())
        .collect();
    index(&reg, &ds.iter().map(String::as_str).collect::<Vec<_>>());
    std::fs::write(
        t.path().join("ops/scripts/standup-images.py"),
        format!("print({:?})\n", refs.join("\n")),
    )
    .unwrap();
    CacheLab { t, refs }
}

impl CacheLab {
    fn digest(&self, i: usize) -> String {
        self.refs[i].rsplit_once('@').unwrap().1.to_string()
    }
    /// Put image i of the registry into the cache at `cache` (the layout a seeded host holds).
    fn seed(&self, cache: &Path, which: &[usize]) {
        let reg = self.t.path().join("registry");
        for &i in which {
            let d = self.digest(i);
            let m: serde_json::Value = serde_json::from_slice(
                &std::fs::read(
                    reg.join("blobs/sha256")
                        .join(d.trim_start_matches("sha256:")),
                )
                .unwrap(),
            )
            .unwrap();
            for c in std::iter::once(&m["config"])
                .chain(m["layers"].as_array().unwrap())
                .map(|x| x["digest"].as_str().unwrap())
                .chain([d.as_str()])
            {
                let h = c.trim_start_matches("sha256:");
                std::fs::create_dir_all(cache.join("blobs/sha256")).unwrap();
                std::fs::copy(
                    reg.join("blobs/sha256").join(h),
                    cache.join("blobs/sha256").join(h),
                )
                .unwrap();
            }
        }
        let ds: Vec<String> = which.iter().map(|&i| self.digest(i)).collect();
        index(cache, &ds.iter().map(String::as_str).collect::<Vec<_>>());
    }
    fn bundle(&self, cache: &Path) -> (i32, String, String) {
        let root = self.t.path();
        let path = format!(
            "{}:{}",
            registry_crane(root).display(),
            std::env::var("PATH").unwrap_or_default()
        );
        let log = root.join("crane.log");
        let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
            .args(["-o", "json", "bundle", "-C"])
            .arg(root)
            .args(["pasture", "--site", "pasture", "--out"])
            .arg(root.join("out"))
            .env("PATH", path)
            .env("HOME", root.join("home"))
            .env("GOATBUILDER_IMAGE_CACHE", cache)
            .env("FAKE_REGISTRY", root.join("registry"))
            .env("CRANE_LOG", &log)
            .output()
            .unwrap();
        (
            o.status.code().unwrap_or(-1),
            format!(
                "{}{}",
                String::from_utf8_lossy(&o.stdout),
                String::from_utf8_lossy(&o.stderr)
            ),
            std::fs::read_to_string(&log).unwrap_or_default(),
        )
    }
    /// Every blob an image of the layout at `dir` needs is there, with the bytes its digest names.
    fn holds(&self, dir: &Path, i: usize) -> bool {
        let named: serde_json::Value = serde_json::from_str(
            &std::fs::read_to_string(dir.join("index.json")).unwrap_or_default(),
        )
        .unwrap_or_default();
        let d = self.digest(i);
        let in_index = named["manifests"]
            .as_array()
            .is_some_and(|a| a.iter().any(|m| m["digest"] == d.as_str()));
        let ok = |dg: &str| {
            std::fs::read(
                dir.join("blobs/sha256")
                    .join(dg.trim_start_matches("sha256:")),
            )
            .is_ok_and(|b| format!("sha256:{}", sha_hex(&b)) == dg)
        };
        let Ok(mb) = std::fs::read(
            dir.join("blobs/sha256")
                .join(d.trim_start_matches("sha256:")),
        ) else {
            return false;
        };
        let m: serde_json::Value = serde_json::from_slice(&mb).unwrap();
        in_index
            && ok(&d)
            && ok(m["config"]["digest"].as_str().unwrap())
            && m["layers"]
                .as_array()
                .unwrap()
                .iter()
                .all(|l| ok(l["digest"].as_str().unwrap()))
    }
}

#[test]
fn an_image_the_cache_holds_is_copied_from_it_with_no_registry_request() {
    let lab = cache_lab();
    let cache = lab.t.path().join("cache");
    lab.seed(&cache, &[0, 1]);
    let (rc, out, crane) = lab.bundle(&cache);
    assert_eq!(rc, 0, "{out}");
    assert!(
        !crane.lines().any(|l| l.starts_with("pull")),
        "crane pulled with every digest in the cache: {crane}"
    );
    for i in 0..2 {
        assert!(
            lab.holds(&lab.t.path().join("out/images"), i),
            "the bundle holds {}",
            lab.refs[i]
        );
    }
}

#[test]
fn only_an_image_the_cache_lacks_is_pulled_and_then_it_is_cached() {
    let lab = cache_lab();
    let cache = lab.t.path().join("cache");
    lab.seed(&cache, &[0]);
    let (rc, out, crane) = lab.bundle(&cache);
    assert_eq!(rc, 0, "{out}");
    let pulls: Vec<&str> = crane.lines().filter(|l| l.starts_with("pull")).collect();
    assert_eq!(pulls.len(), 1, "{crane}");
    assert!(
        pulls[0].contains(&lab.refs[1]) && !pulls[0].contains(&lab.refs[0]),
        "only the image the cache lacks is pulled: {}",
        pulls[0]
    );
    for i in 0..2 {
        assert!(
            lab.holds(&lab.t.path().join("out/images"), i),
            "the bundle holds {}",
            lab.refs[i]
        );
    }
    assert!(
        lab.holds(&cache, 1),
        "the pulled image is added to the cache"
    );
    assert!(lab.holds(&cache, 0), "the cache keeps what it held");
}

#[test]
fn a_cached_blob_with_other_bytes_is_not_used() {
    // The cache is shared by every job on the host: a blob is used only when its
    // bytes have the digest that names it; otherwise the image is pulled.
    let lab = cache_lab();
    let cache = lab.t.path().join("cache");
    lab.seed(&cache, &[0, 1]);
    let m: serde_json::Value = serde_json::from_slice(
        &std::fs::read(
            cache
                .join("blobs/sha256")
                .join(lab.digest(0).trim_start_matches("sha256:")),
        )
        .unwrap(),
    )
    .unwrap();
    let layer = m["layers"][0]["digest"]
        .as_str()
        .unwrap()
        .trim_start_matches("sha256:")
        .to_string();
    std::fs::write(cache.join("blobs/sha256").join(layer), b"other bytes").unwrap();
    let (rc, out, crane) = lab.bundle(&cache);
    assert_eq!(rc, 0, "{out}");
    let pulls: Vec<&str> = crane.lines().filter(|l| l.starts_with("pull")).collect();
    assert!(
        pulls.len() == 1 && pulls[0].contains(&lab.refs[0]) && !pulls[0].contains(&lab.refs[1]),
        "{crane}"
    );
    assert!(lab.holds(&lab.t.path().join("out/images"), 0));
}

#[test]
fn with_no_cache_every_image_is_pulled_as_before() {
    let lab = cache_lab();
    let root = lab.t.path();
    let path = format!(
        "{}:{}",
        registry_crane(root).display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["-o", "json", "bundle", "-C"])
        .arg(root)
        .args(["pasture", "--site", "pasture", "--out"])
        .arg(root.join("out"))
        .env("PATH", path)
        .env("HOME", root.join("home"))
        .env_remove("GOATBUILDER_IMAGE_CACHE")
        .env("FAKE_REGISTRY", root.join("registry"))
        .env("CRANE_LOG", root.join("crane.log"))
        .output()
        .unwrap();
    assert_eq!(
        o.status.code(),
        Some(0),
        "{}",
        String::from_utf8_lossy(&o.stdout)
    );
    let crane = std::fs::read_to_string(root.join("crane.log")).unwrap();
    let pulls: Vec<&str> = crane.lines().filter(|l| l.starts_with("pull")).collect();
    assert!(
        pulls.len() == 1 && lab.refs.iter().all(|r| pulls[0].contains(r.as_str())),
        "{crane}"
    );
}
