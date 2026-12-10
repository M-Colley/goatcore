//! `goatbuilder bundle <env> --site <site>`: the binaries (docs/design/site-bundle.md
//! section 3, build order step 2). Each download `ops/scripts/bundle-binaries.py
//! --arch <arch>` lists with a declared digest and a URL is fetched, checked
//! against that digest and stored as `bin/<sha256>`, once per digest. A declared
//! download whose URL is learned only at run time, or that has no declared
//! digest, is named in the manifest's `not_in_bundle`, so every declared
//! download has a bundle path or a named reason. A download whose URL the role
//! learns at run time is fetched from the addresses the lister renders for it
//! (`bundle_urls`: the release mirror, then the release on GitHub), in order. A fetch whose bytes do not
//! have the declared digest, or that fails, refuses the bundle and writes no
//! manifest. The files are served by a local HTTP stand-in; the lister is a
//! stand-in script with the real one's output shape.

use std::io::{BufRead, BufReader, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::Command;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

fn sha(bytes: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    format!("{:x}", Sha256::digest(bytes))
}

/// Serves each (path, bytes) pair over HTTP on 127.0.0.1; any other path is 404.
/// Returns the base URL.
fn serve(files: Vec<(&'static str, Vec<u8>)>) -> String {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let base = format!("http://{}", l.local_addr().unwrap());
    std::thread::spawn(move || {
        for s in l.incoming() {
            let Ok(mut s) = s else { continue };
            let mut r = BufReader::new(s.try_clone().unwrap());
            let mut first = String::new();
            if r.read_line(&mut first).is_err() {
                continue;
            }
            loop {
                let mut h = String::new();
                if r.read_line(&mut h).map_or(true, |n| n == 0) || h == "\r\n" {
                    break;
                }
            }
            let path = first.split_whitespace().nth(1).unwrap_or("");
            match files.iter().find(|(p, _)| *p == path) {
                Some((_, b)) => {
                    let _ = write!(
                        s,
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                        b.len()
                    );
                    let _ = s.write_all(b);
                }
                None => {
                    let _ = write!(
                        s,
                        "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    );
                }
            }
        }
    });
    base
}

/// A goatlite checkout whose stand-in bundle-binaries.py prints `rows`.
fn checkout(rows: &serde_json::Value) -> tempfile::TempDir {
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
    std::fs::write(d.join("rows.json"), rows.to_string()).unwrap();
    std::fs::write(
        d.join("ops/scripts/bundle-binaries.py"),
        "import sys, pathlib\nassert sys.argv[1:5] == ['--arch', 'amd64', '--group', 'pasture_hosts'], sys.argv\nprint((pathlib.Path(__file__).resolve().parents[2] / 'rows.json').read_text())\n",
    )
    .unwrap();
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

/// A stand-in crane, as in tests/bundle_images.rs.
fn fake_crane(dir: &Path) -> PathBuf {
    let bin = dir.join("crane-bin");
    std::fs::create_dir_all(&bin).unwrap();
    let body = "#!/usr/bin/env python3\nimport json, os, sys\nif sys.argv[1] == 'version':\n    print('v0.20.2'); sys.exit(0)\nargs = [a for a in sys.argv[2:] if a not in ('--format', 'oci')]\nrefs, out = args[:-1], args[-1]\nos.makedirs(out, exist_ok=True)\njson.dump({'schemaVersion': 2, 'manifests': [{'digest': r.rsplit('@', 1)[1]} for r in refs]}, open(os.path.join(out, 'index.json'), 'w'))\n";
    std::fs::write(bin.join("crane"), body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(bin.join("crane"), std::fs::Permissions::from_mode(0o755))
            .unwrap();
    }
    bin
}

fn bundle(t: &tempfile::TempDir, extra: &[&str]) -> (i32, String) {
    let path = format!(
        "{}:{}",
        fake_crane(t.path()).display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["-o", "json", "bundle", "-C"])
        .arg(t.path())
        .args(["pasture", "--site", "pasture", "--arch", "amd64", "--out"])
        .arg(t.path().join("out"))
        .args(extra)
        .env("PATH", path)
        .env("HOME", t.path().join("home"))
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

fn row(task: &str, sha: Option<&str>, url: Option<String>, check: &str) -> serde_json::Value {
    serde_json::json!({"file": "roles/example/tasks/main.yml", "task": task, "check": check, "sha256": sha, "item": null, "url": url, "dest": format!("/var/cache/example/{task}"), "kind": "binary"})
}

fn manifest(t: &tempfile::TempDir) -> serde_json::Value {
    serde_json::from_str(&std::fs::read_to_string(t.path().join("out/manifest.json")).unwrap())
        .unwrap()
}

#[test]
fn each_declared_download_is_in_bin_by_its_digest_or_named_as_not_in_the_bundle() {
    let (key, tool) = (b"a signing key".to_vec(), b"a tool's bytes".to_vec());
    let (ks, ts) = (sha(&key), sha(&tool));
    let base = serve(vec![("/key", key.clone()), ("/tool", tool.clone())]);
    let run_time = "0".repeat(64);
    let rows = serde_json::json!([
        row(
            "key one",
            Some(&ks),
            Some(format!("{base}/key")),
            "declared"
        ),
        // A second task downloading the same file: one copy in bin/.
        row(
            "key two",
            Some(&ks),
            Some(format!("{base}/key")),
            "declared"
        ),
        row("tool", Some(&ts), Some(format!("{base}/tool")), "declared"),
        row("release asset", Some(&run_time), None, "declared"),
        row(
            "verified after",
            None,
            Some(format!("{base}/tool")),
            "verified-after"
        ),
        row("not this site's", None, None, "unselected"),
    ]);
    let t = checkout(&rows);
    let (rc, out) = bundle(&t, &[]);
    assert_eq!(rc, 0, "{out}");
    let bin = t.path().join("out/bin");
    assert_eq!(std::fs::read(bin.join(&ks)).unwrap(), key);
    assert_eq!(std::fs::read(bin.join(&ts)).unwrap(), tool);
    let mut held: Vec<String> = std::fs::read_dir(&bin)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    held.sort();
    let mut want = vec![ks.clone(), ts.clone()];
    want.sort();
    assert_eq!(
        held, want,
        "only the fetched files, each once, nothing half-written"
    );

    let m = manifest(&t);
    let items: Vec<&serde_json::Value> = m["items"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|i| i["kind"] == "binary")
        .collect();
    for (task, s) in [("key one", &ks), ("key two", &ks), ("tool", &ts)] {
        let i = items
            .iter()
            .find(|i| i["task"] == task)
            .unwrap_or_else(|| panic!("{task} is a manifest item: {m}"));
        assert_eq!(i["digest"], format!("sha256:{s}"));
        assert_eq!(i["source"], format!("bin/{s}"));
        assert_eq!(i["dest"], format!("/var/cache/example/{task}"));
    }
    let left: Vec<&serde_json::Value> = m["not_in_bundle"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|i| i["kind"] == "binary")
        .collect();
    let named = |task: &str| left.iter().find(|i| i["task"] == task).copied();
    assert_eq!(
        named("release asset").expect("a download with no build-time URL is named")["sha256"],
        run_time.as_str()
    );
    assert!(
        named("verified after").is_some(),
        "a download with no declared digest is named: {m}"
    );
    assert!(
        named("not this site's").is_none(),
        "an unselected download is not needed: {m}"
    );
    assert!(
        !m["not_in_bundle"]
            .as_array()
            .unwrap()
            .iter()
            .any(|i| i["kind"] == "binaries"),
        "the binaries are built now: {m}"
    );

    // Every declared download with a digest has a bundle path or a named reason.
    for r in rows
        .as_array()
        .unwrap()
        .iter()
        .filter(|r| r["check"] == "declared")
    {
        let task = r["task"].as_str().unwrap();
        assert!(
            items.iter().any(|i| i["task"] == task) || named(task).is_some(),
            "{task} has no bundle path and no reason"
        );
    }
}

#[test]
fn a_download_whose_bytes_do_not_have_the_declared_digest_refuses_the_bundle() {
    let base = serve(vec![("/key", b"other bytes".to_vec())]);
    let declared = sha(b"a signing key");
    let t = checkout(&serde_json::json!([row(
        "key one",
        Some(&declared),
        Some(format!("{base}/key")),
        "declared"
    )]));
    let (rc, out) = bundle(&t, &[]);
    assert_ne!(rc, 0, "{out}");
    assert!(out.contains("GB-542: "), "{out}");
    assert!(
        out.contains("key one") && out.contains(&declared) && out.contains(&sha(b"other bytes")),
        "names the task, the declared and the fetched digest: {out}"
    );
    assert!(!t.path().join("out/manifest.json").exists());
    assert!(!t.path().join("out/bin").join(&declared).exists());
}

#[test]
fn a_download_that_fails_refuses_the_bundle() {
    let base = serve(vec![]);
    let declared = sha(b"a signing key");
    let t = checkout(&serde_json::json!([row(
        "key one",
        Some(&declared),
        Some(format!("{base}/gone")),
        "declared"
    )]));
    let (rc, out) = bundle(&t, &[]);
    assert_ne!(rc, 0, "{out}");
    assert!(out.contains("GB-541: "), "{out}");
    assert!(
        out.contains("key one") && out.contains("/gone") && out.contains("404"),
        "{out}"
    );
    assert!(!t.path().join("out/manifest.json").exists());
}

/// A helper script of the checkout that fails is its own refusal (GB-587), naming the
/// script and what it printed, so a missing Python package reads as one.
#[test]
fn a_helper_script_that_fails_is_gb_587_with_what_it_printed() {
    let t = checkout(&serde_json::json!([]));
    std::fs::write(t.path().join("ops/scripts/bundle-binaries.py"), "import sys\nsys.stderr.write(\"ModuleNotFoundError: No module named 'jinja2'\\n\")\nsys.exit(1)\n").unwrap();
    let (rc, out) = bundle(&t, &[]);
    assert_ne!(rc, 0, "{out}");
    assert!(out.contains("GB-587: "), "{out}");
    assert!(
        !out.contains("GB-244"),
        "a helper script's failure is not a config file that cannot be read: {out}"
    );
    assert!(
        out.contains("bundle-binaries.py") && out.contains("No module named 'jinja2'"),
        "{out}"
    );
}

#[test]
fn a_helper_script_that_prints_no_list_is_gb_587() {
    let t = checkout(&serde_json::json!([]));
    std::fs::write(
        t.path().join("ops/scripts/bundle-binaries.py"),
        "print('not a list')\n",
    )
    .unwrap();
    let (rc, out) = bundle(&t, &[]);
    assert_ne!(rc, 0, "{out}");
    assert!(
        out.contains("GB-587: ") && out.contains("printed no list"),
        "{out}"
    );
    assert!(!out.contains("GB-244"), "{out}");
}

#[test]
fn gb_587_names_the_python_packages_the_helpers_need() {
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["explain", "GB-587"])
        .output()
        .unwrap();
    let text = String::from_utf8_lossy(&o.stdout);
    assert!(o.status.success(), "{text}");
    for p in ["pyyaml", "jinja2", "ansible-core"] {
        assert!(
            text.contains(p),
            "goatbuilder explain GB-587 names {p}: {text}"
        );
    }
}

#[test]
fn a_dry_run_names_each_binary_and_fetches_nothing() {
    let base = serve(vec![]);
    let declared = sha(b"a signing key");
    let t = checkout(&serde_json::json!([row(
        "key one",
        Some(&declared),
        Some(format!("{base}/key")),
        "declared"
    )]));
    let (rc, out) = bundle(&t, &["--dry-run"]);
    assert_eq!(rc, 0, "{out}");
    assert!(
        out.contains(&format!("bin/{declared}")) && out.contains(&format!("{base}/key")),
        "{out}"
    );
    assert!(!t.path().join("out").exists());
}

/// A run-time URL is fetched from the first of its declared addresses that
/// answers; with none declared, the download is named.
#[test]
fn a_run_time_url_is_fetched_from_the_first_declared_address_that_answers() {
    let asset = b"a release asset".to_vec();
    let s = sha(&asset);
    let base = serve(vec![("/github/goat-linux-amd64", asset.clone())]);
    let mut r = row("release asset", Some(&s), None, "declared");
    r["bundle_urls"] = serde_json::json!([
        format!("{base}/mirror/goat-linux-amd64"),
        format!("{base}/github/goat-linux-amd64")
    ]);
    let unknown = "1".repeat(64);
    let mut u = row("no address", Some(&unknown), None, "declared");
    u["bundle_urls"] = serde_json::json!([]);
    let t = checkout(&serde_json::json!([r, u]));
    let (rc, out) = bundle(&t, &[]);
    assert_eq!(rc, 0, "{out}");
    assert_eq!(
        std::fs::read(t.path().join("out/bin").join(&s)).unwrap(),
        asset
    );
    let m = manifest(&t);
    let item = m["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["task"] == "release asset")
        .expect("carried");
    assert_eq!(item["source"], format!("bin/{s}"));
    let named = m["not_in_bundle"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["task"] == "no address")
        .expect("named");
    assert_eq!(named["sha256"], unknown.as_str());
}

/// A refused build leaves no manifest.json in --out, not even one an earlier
/// build wrote: a run must never take a half-built bundle for a finished one.
#[test]
fn a_refused_build_removes_an_earlier_manifest() {
    let base = serve(vec![]);
    let declared = sha(b"a signing key");
    let t = checkout(&serde_json::json!([row(
        "key one",
        Some(&declared),
        Some(format!("{base}/gone")),
        "declared"
    )]));
    std::fs::create_dir_all(t.path().join("out")).unwrap();
    std::fs::write(
        t.path().join("out/manifest.json"),
        "{\"schema\": \"goatbuilder.site-bundle/v1\"}\n",
    )
    .unwrap();
    let (rc, out) = bundle(&t, &[]);
    assert_ne!(rc, 0, "{out}");
    assert!(
        !t.path().join("out/manifest.json").exists(),
        "the earlier manifest is gone: {out}"
    );
}

/// A download whose dest is a directory is named by its URL's last segment.
#[test]
fn a_download_into_a_directory_is_named_by_its_url() {
    let key = b"a signing key".to_vec();
    let ks = sha(&key);
    let base = serve(vec![("/keys/archive.gpg", key)]);
    let mut r = row(
        "key one",
        Some(&ks),
        Some(format!("{base}/keys/archive.gpg")),
        "declared",
    );
    r["dest"] = serde_json::json!("/etc/apt/keyrings/");
    let t = checkout(&serde_json::json!([r]));
    let (rc, out) = bundle(&t, &[]);
    assert_eq!(rc, 0, "{out}");
    let m = manifest(&t);
    let item = m["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["task"] == "key one")
        .expect("carried");
    assert_eq!(item["name"], "archive.gpg");
}

/// What the writer puts in bin/ is what an offline run's check (GB-548) reads.
#[test]
fn the_written_binaries_satisfy_the_offline_check() {
    let key = b"a signing key".to_vec();
    let ks = sha(&key);
    let base = serve(vec![("/key", key)]);
    let t = checkout(&serde_json::json!([row(
        "key one",
        Some(&ks),
        Some(format!("{base}/key")),
        "declared"
    )]));
    let (rc, out) = bundle(&t, &[]);
    assert_eq!(rc, 0, "{out}");
    let o = Command::new(env!("CARGO_BIN_EXE_goatbuilder"))
        .args(["--offline", "standup", "-C"])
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
    // Packages are not in this bundle (no --ubuntu), so the check still refuses;
    // no binary is among what it names.
    assert!(text.contains("GB-548"), "{text}");
    assert!(!text.contains("binary key one"), "{text}");
}
