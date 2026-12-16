//! Gate row E1 (docs/design/goatbuilder-v1-gate.md, "Upgrading is tested"):
//! a deployment made with a released 0.x binary continues with the build
//! under test, with no change to its files.
//!
//! For each release pinned in `tests/upgrade/releases.sha256`:
//!   1. the released binary stands the tutorial-1 fixture up
//!      (`goatnet-from-scratch/01-founder`), then deploys one changed pin, so
//!      the deployment has a history to roll back to;
//!   2. the build under test runs `validate`, `status`, `deploy` and
//!      `rollback` on the same directory, which nothing edits in between.
//!
//! The released binaries are not built here and are never downloaded by the
//! test. `tests/upgrade/fetch.sh <dir>` puts them in `<dir>/<version>/`,
//! checked against the pinned checksums; the test reads them from
//! `$GOATBUILDER_UPGRADE_DIR` and checks each against its pin again. With the
//! variable unset the test says so and passes without running, unless
//! `GOATBUILDER_UPGRADE_REQUIRED=1`, which makes a missing binary a failure.

#[path = "common/test_home.rs"]
mod test_home;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

#[path = "upgrade/released.rs"]
mod released;

#[path = "../src/test_support.rs"]
mod test_support;

use released::pin;

/// The build under test: cargo's build, or the published candidate named by
/// `GOATBUILDER_CANDIDATE` (released.rs, `under_test`).
fn new_bin() -> &'static Path {
    &released::under_test().bin
}

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .expect("repo root")
}

fn run(bin: &Path, args: &[&str]) -> Output {
    test_home::isolate(&mut Command::new(bin))
        .args(args)
        .env("GOAT_MESH_PROBE", "0")
        .env("GOAT_NO_FUN", "1")
        .output()
        .expect("run goatbuilder")
}

fn says(o: &Output) -> String {
    format!(
        "exit {:?}\n{}{}",
        o.status.code(),
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    )
}

fn copy_tree(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for e in std::fs::read_dir(from).unwrap() {
        let e = e.unwrap();
        let dest = to.join(e.file_name());
        if e.file_type().unwrap().is_dir() {
            copy_tree(&e.path(), &dest);
        } else {
            std::fs::copy(e.path(), &dest).unwrap();
        }
    }
}

/// Every file under `dir` with its bytes, in a stable order.
fn snapshot(dir: &Path) -> Vec<(PathBuf, Vec<u8>)> {
    fn walk(d: &Path, root: &Path, out: &mut Vec<(PathBuf, Vec<u8>)>) {
        let mut entries: Vec<_> = std::fs::read_dir(d)
            .unwrap()
            .map(|e| e.unwrap().path())
            .collect();
        entries.sort();
        for p in entries {
            if p.is_dir() {
                walk(&p, root, out);
            } else {
                out.push((
                    p.strip_prefix(root).unwrap().to_path_buf(),
                    std::fs::read(&p).unwrap(),
                ));
            }
        }
    }
    let mut out = Vec::new();
    walk(dir, dir, &mut out);
    out
}

/// The files a person writes: the build under test must leave each of them
/// byte for byte as the released binary left it.
const DECLARED: &[&str] = &[
    "goatbuilder.yaml",
    "converger.yaml",
    "assay-values.yaml",
    "declared/pins.yaml",
];

const PORTAL_OLD: &str =
    "ghcr.io/example-org/portal:v1.4.0@sha256:3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c";
const PORTAL_NEW: &str =
    "ghcr.io/example-org/portal:v1.4.1@sha256:3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d";

/// `status -o json` rows for the portal: (machine row name, ok, detail).
fn portal_rows(bin: &Path, r: &str, f: &str) -> Vec<(String, bool, String)> {
    let o = run(
        bin,
        &[
            "-o", "json", "status", "-C", r, "--mock", f, "--env", "zagros",
        ],
    );
    assert_eq!(o.status.code(), Some(0), "status: {}", says(&o));
    let v: serde_json::Value = serde_json::from_slice(&o.stdout).expect("status -o json");
    v["checks"]
        .as_array()
        .expect("status rows")
        .iter()
        .filter(|c| c["name"].as_str().unwrap_or("").ends_with("/portal"))
        .map(|c| {
            (
                c["name"].as_str().unwrap_or("").to_string(),
                c["ok"] == true,
                c["detail"].as_str().unwrap_or("").to_string(),
            )
        })
        .collect()
}

fn continues_on_the_build_under_test(version: &str) {
    let Some(old) = released::binary(version) else {
        return;
    };
    let tmp = tempfile::tempdir().unwrap();
    let fx = tmp.path().join("zagros");
    copy_tree(
        &repo().join("ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder"),
        &fx,
    );
    let r = repo();
    let (r, f) = (r.to_str().unwrap(), fx.to_str().unwrap());
    let ack = ["--ack", "Upgrade Test", "--yes"];

    // 1. The deployment, made with the released binary: a standup, then one
    //    changed pin deployed, so there is an earlier ref to roll back to.
    let o = run(
        &old,
        &[
            &["standup", "-C", r, "zagros", "--site", "alpha", "--mock", f][..],
            &ack,
        ]
        .concat(),
    );
    assert_eq!(o.status.code(), Some(0), "{version} standup: {}", says(&o));
    let pins = fx.join("declared/pins.yaml");
    let text = std::fs::read_to_string(&pins).unwrap();
    assert!(
        text.contains(PORTAL_OLD),
        "the fixture's portal pin moved: {text}"
    );
    std::fs::write(&pins, text.replace(PORTAL_OLD, PORTAL_NEW)).unwrap();
    let deploy = [
        &[
            "deploy",
            "-C",
            r,
            "--mock",
            f,
            "--env",
            "zagros",
            "--component",
            "portal",
        ][..],
        &ack,
    ]
    .concat();
    let o = run(&old, &deploy);
    assert_eq!(o.status.code(), Some(0), "{version} deploy: {}", says(&o));
    let made = snapshot(&fx);
    let declared = |s: &[(PathBuf, Vec<u8>)]| -> Vec<(PathBuf, Vec<u8>)> {
        s.iter()
            .filter(|(p, _)| DECLARED.iter().any(|d| p == Path::new(d)))
            .cloned()
            .collect()
    };
    assert_eq!(
        declared(&made).len(),
        DECLARED.len(),
        "a declared file is missing"
    );

    // 2. The build under test, on the same directory, nothing edited.
    let new = new_bin();
    let o = run(
        new,
        &[
            "validate",
            "-C",
            r,
            fx.join("goatbuilder.yaml").to_str().unwrap(),
        ],
    );
    assert_eq!(
        o.status.code(),
        Some(0),
        "validate after {version}: {}",
        says(&o)
    );

    let rows = portal_rows(new, r, f);
    assert!(!rows.is_empty(), "status after {version} shows no portal");
    for (name, ok, detail) in &rows {
        assert!(
            *ok && detail.contains("v1.4.1"),
            "status after {version}: {name}: {detail}"
        );
    }
    assert_eq!(
        snapshot(&fx),
        made,
        "status after {version} changed the deployment"
    );

    let o = run(new, &deploy);
    assert_eq!(
        o.status.code(),
        Some(0),
        "deploy after {version}: {}",
        says(&o)
    );
    assert_eq!(
        declared(&snapshot(&fx)),
        declared(&made),
        "deploy after {version} rewrote a declared file"
    );

    // A rollback is a new declaration at the earlier ref (C9): it writes
    // declared/pins.yaml. It must write what the released binary's own
    // rollback writes from the same state, run here on a copy.
    let twin = tmp.path().join("twin");
    copy_tree(&fx, &twin);
    let rollback = |bin: &Path, dir: &Path| {
        let d = dir.to_str().unwrap();
        let o = run(
            bin,
            &[
                &[
                    "rollback", "-C", r, "--mock", d, "portal", "1", "--env", "zagros",
                ][..],
                &ack,
            ]
            .concat(),
        );
        assert_eq!(
            o.status.code(),
            Some(0),
            "rollback by {} after {version}: {}",
            bin.display(),
            says(&o)
        );
    };
    rollback(&old, &twin);
    rollback(new, &fx);
    assert_eq!(
        std::fs::read_to_string(fx.join("declared/pins.yaml")).unwrap(),
        std::fs::read_to_string(twin.join("declared/pins.yaml")).unwrap(),
        "the build under test's rollback declares something else than {version}'s"
    );
    for (name, ok, detail) in portal_rows(new, r, f) {
        assert!(
            ok && detail.contains("v1.4.0"),
            "after rollback on {version}'s deployment: {name}: {detail}"
        );
    }

    // Every other declared file is as the released binary left it; the
    // ledgers the tools keep (records, publications, transports: the .jsonl
    // files) were only appended to. state/ticks.json is the fixture's clock,
    // rewritten by every run, so it is not compared.
    let after = snapshot(&fx);
    let others = |s: &[(PathBuf, Vec<u8>)]| -> Vec<(PathBuf, Vec<u8>)> {
        declared(s)
            .into_iter()
            .filter(|(p, _)| p != Path::new("declared/pins.yaml"))
            .collect()
    };
    assert_eq!(
        others(&after),
        others(&made),
        "the build under test rewrote a declared file"
    );
    for (path, bytes) in &made {
        if DECLARED.iter().any(|d| path == Path::new(d))
            || path.extension().and_then(|e| e.to_str()) != Some("jsonl")
        {
            continue;
        }
        let now = after
            .iter()
            .find(|(p, _)| p == path)
            .unwrap_or_else(|| panic!("{} is gone after the upgrade", path.display()));
        assert!(
            now.1.starts_with(bytes),
            "{} was rewritten, not appended to, after the upgrade from {version}",
            path.display()
        );
    }
}

/// Gate row E1 says "the last 0.x release": every 0.x release pinned in
/// releases.sha256 from 0.4.3 on, oldest first, so the newest one is always
/// among them and a release pinned later is tested with no change here.
#[test]
fn e1_a_deployment_made_with_each_pinned_0x_continues() {
    let versions = released::pinned_0x_before_under_test((0, 4, 3));
    assert_eq!(
        versions.first().map(String::as_str),
        Some("v0.4.3"),
        "pinned: {versions:?}"
    );
    // The newest 0.x is always among them: with cargo's build, and with a
    // candidate of a later major (a 1.0 candidate is tested from 0.9.0).
    let u = released::under_test();
    let later_major = goat_selfupdate::parse_semver(&u.version).is_some_and(|v| v.0 >= 1);
    if u.published.is_none() || later_major {
        assert_eq!(versions.last(), Some(&released::newest_pinned_0x()));
    }
    for v in &versions {
        eprintln!("e1: a deployment made with {v}");
        continues_on_the_build_under_test(v);
    }
}

/// Every release the test names has a pin for every platform it ships, and
/// fetch.sh reads the same file.
#[test]
fn every_release_is_pinned_for_each_platform() {
    for v in released::pinned_0x((0, 4, 3)) {
        let v = v.as_str();
        for a in [
            "goatbuilder-linux-amd64",
            "goatbuilder-linux-arm64",
            "goatbuilder-darwin-amd64",
            "goatbuilder-darwin-arm64",
        ] {
            let p = pin(v, a).unwrap_or_else(|| panic!("no pin for {v}/{a}"));
            assert_eq!(p.len(), 64, "{v}/{a}: {p}");
        }
    }
    assert!(include_str!("upgrade/fetch.sh").contains("releases.sha256"));
}

/// fetch.sh tries a failed download again and still checks what arrives
/// against its pin. Run on a copy of the script beside pins of its own, with a
/// stand-in `curl` first on PATH that fails the first request for each URL.
#[test]
fn fetch_tries_a_failed_download_again_and_still_checks_the_pin() {
    use std::os::unix::fs::PermissionsExt;
    let d = tempfile::tempdir().unwrap();
    let here = d.path().join("upgrade");
    let bin = d.path().join("bin");
    let state = d.path().join("state");
    for p in [&here, &bin, &state] {
        std::fs::create_dir_all(p).unwrap();
    }
    std::fs::write(here.join("fetch.sh"), include_str!("upgrade/fetch.sh")).unwrap();
    std::fs::set_permissions(
        here.join("fetch.sh"),
        std::fs::Permissions::from_mode(0o755),
    )
    .unwrap();
    // The stand-in serves each file's own name as its body, or WRONG's value.
    let body = |name: &str| goat_selfupdate::sha256_hex(format!("{name}\n").as_bytes());
    let mut pins = String::new();
    for os in ["linux", "darwin"] {
        for arch in ["amd64", "arm64"] {
            let a = format!("goatbuilder-{os}-{arch}");
            pins.push_str(&format!("{}  v9.9.9/{a}\n", body(&a)));
        }
    }
    std::fs::write(here.join("releases.sha256"), pins).unwrap();
    std::fs::write(
        here.join("signatures.sha256"),
        format!("{}  v9.9.9/SHA256SUMS\n", body("SHA256SUMS")),
    )
    .unwrap();
    std::fs::write(
        bin.join("curl"),
        "#!/bin/sh\n\
         # called as: curl -fsSL -o <file> <url>\n\
         out=\"$3\"; url=\"$4\"\n\
         echo \"$url\" >> \"$STATE/calls\"\n\
         mark=\"$STATE/$(echo \"$url\" | tr '/:' '__')\"\n\
         if [ -n \"$ALWAYS_FAIL\" ] || [ ! -e \"$mark\" ]; then : > \"$mark\"; exit 22; fi\n\
         if [ -n \"$WRONG\" ]; then echo \"$WRONG\" > \"$out\"; else basename \"$url\" > \"$out\"; fi\n",
    )
    .unwrap();
    std::fs::set_permissions(bin.join("curl"), std::fs::Permissions::from_mode(0o755)).unwrap();
    let path = format!(
        "{}:{}",
        bin.display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let run = |out: &str, env: &[(&str, &str)]| {
        for e in std::fs::read_dir(&state).unwrap() {
            std::fs::remove_file(e.unwrap().path()).unwrap();
        }
        let mut c = Command::new("bash");
        c.arg(here.join("fetch.sh"))
            .arg(d.path().join(out))
            .env("PATH", &path)
            .env("STATE", &state)
            .env("FETCH_RETRY_WAIT", "0")
            .env(
                "GOATBUILDER_RELEASES_URL",
                "https://releases.example.org/download",
            );
        for (k, v) in env {
            c.env(k, v);
        }
        let o = c.output().unwrap();
        let calls = std::fs::read_to_string(state.join("calls"))
            .unwrap_or_default()
            .lines()
            .count();
        (
            o.status.code(),
            String::from_utf8_lossy(&o.stderr).into_owned(),
            calls,
        )
    };

    // Each of the two files fails once and arrives on its second try.
    let (rc, err, calls) = run("ok", &[]);
    assert_eq!(rc, Some(0), "{err}");
    assert!(
        err.contains("failed (try 1 of 4); trying again in 0s"),
        "{err}"
    );
    assert_eq!(calls, 4, "{err}");
    assert!(d.path().join("ok/v9.9.9/SHA256SUMS").is_file());

    // Tried again or not, a body that is not the pinned one is refused.
    let (rc, err, _) = run("wrong", &[("WRONG", "another build")]);
    assert_eq!(rc, Some(1), "{err}");
    assert!(err.contains("the pin in releases.sha256 is"), "{err}");

    // A download that keeps failing stops after the last try.
    let (rc, err, calls) = run("down", &[("ALWAYS_FAIL", "1"), ("FETCH_TRIES", "3")]);
    assert_eq!(rc, Some(1), "{err}");
    assert!(err.contains("failed 3 times"), "{err}");
    assert_eq!(calls, 3, "{err}");
}

/// Every line of releases.sha256 reads the same to each of its readers
/// (fetch.sh splits on whitespace, released.rs on two spaces, and the
/// compatibility check reads the same file): 64 lowercase hex characters, two
/// spaces, then `v<MAJOR>.<MINOR>.<PATCH>/goatbuilder-<linux|darwin>-<amd64|arm64>`,
/// with no path twice.
#[test]
fn every_pin_line_has_the_one_format() {
    let text = include_str!("upgrade/releases.sha256");
    let mut seen = std::collections::BTreeSet::new();
    for (n, line) in text.lines().enumerate() {
        let at = || format!("releases.sha256 line {}: {line:?}", n + 1);
        let (sum, path) = line.split_once("  ").unwrap_or_else(|| panic!("{}", at()));
        assert!(
            sum.len() == 64
                && sum
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)),
            "{}",
            at()
        );
        let (version, asset) = path.split_once('/').unwrap_or_else(|| panic!("{}", at()));
        let core = version
            .strip_prefix('v')
            .unwrap_or_else(|| panic!("{}", at()));
        let parts: Vec<&str> = core.split('.').collect();
        assert!(
            parts.len() == 3
                && parts
                    .iter()
                    .all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit())),
            "{}",
            at()
        );
        assert!(
            ["linux-amd64", "linux-arm64", "darwin-amd64", "darwin-arm64"]
                .iter()
                .any(|p| asset == format!("goatbuilder-{p}")),
            "{}",
            at()
        );
        assert!(seen.insert(path.to_string()), "{} is pinned twice", path);
        assert_eq!(pin(version, asset).as_deref(), Some(sum), "{}", at());
    }
    assert!(!seen.is_empty());
}

/// The releases the changelog names (`## <MAJOR>.<MINOR>.<PATCH> — <date>`),
/// newest first.
fn changelog_releases() -> Vec<(u32, u32, u32)> {
    let mut v: Vec<(u32, u32, u32)> = include_str!("../CHANGELOG.md")
        .lines()
        .filter_map(|l| l.strip_prefix("## ")?.split_whitespace().next())
        .filter_map(|ver| {
            let mut n = ver.split('.').map(|x| x.parse::<u32>().ok());
            let t = (n.next()??, n.next()??, n.next()??);
            n.next().is_none().then_some(t)
        })
        .collect();
    v.sort();
    v.dedup();
    v.reverse();
    v
}

/// Releases the changelog names that were never published, so have no
/// binaries to pin (gate row A2).
const NEVER_PUBLISHED: [(u32, u32, u32); 2] = [(0, 5, 0), (0, 5, 2)];

/// Gate rows E1 to E3 test "the last 0.x release", which they read from
/// releases.sha256. The pins may trail the changelog only by the release
/// being cut: a release is not cut while the one before it is unpinned, and
/// every published release from 0.4.3 to the newest pinned one is pinned.
#[test]
fn the_pins_trail_the_changelog_by_at_most_the_release_being_cut() {
    let released = changelog_releases();
    let pinned: Vec<String> = released::pinned_0x((0, 4, 3));
    let newest = released::newest_pinned_0x();
    let tag = |t: &(u32, u32, u32)| format!("v{}.{}.{}", t.0, t.1, t.2);
    let previous = released
        .iter()
        .filter(|t| t.0 == 0)
        .nth(1)
        .expect("the changelog names at least two 0.x releases");
    assert!(
        pinned.contains(&tag(previous)),
        "the changelog names {} and releases.sha256 does not pin it (newest pinned: {newest}); \
         pin its four binaries from its published SHA256SUMS, and its SHA256SUMS and \
         SHA256SUMS.cosign-bundle in signatures.sha256 when it is the newest (from 0.18.10 \
         its goatbuilder.intoto.jsonl and goatbuilder.spdx.intoto.jsonl too)",
        tag(previous)
    );
    let newest_t = released
        .iter()
        .find(|t| tag(t) == newest)
        .copied()
        .unwrap_or_else(|| panic!("the newest pinned {newest} is not in the changelog"));
    for t in released
        .iter()
        .filter(|t| **t >= (0, 4, 3) && **t <= newest_t && !NEVER_PUBLISHED.contains(t))
    {
        assert!(
            pinned.contains(&tag(t)),
            "{} is in the changelog, not newer than the newest pinned {newest}, and not pinned",
            tag(t)
        );
    }
}

/// A stand-in candidate directory: a binary that reports `version`, a
/// SHA256SUMS that lists `listed` (its own digest when `None`), and a bundle.
fn candidate_dir(version: &str, listed: Option<&str>) -> tempfile::TempDir {
    use sha2::{Digest, Sha256};
    let d = tempfile::tempdir().unwrap();
    let asset = released::asset();
    let script = format!("#!/bin/sh\necho \"goatbuilder {version}\"\n");
    let bin = d.path().join(&asset);
    test_support::executable(&bin, &script);
    let sum: String = Sha256::digest(script.as_bytes())
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect();
    let listed = listed.unwrap_or(&sum);
    std::fs::write(
        d.path().join("SHA256SUMS"),
        format!(
            "{listed}  {asset}\n{}  goatbuilder-docs.tar.gz\n",
            "0".repeat(64)
        ),
    )
    .unwrap();
    std::fs::write(d.path().join("SHA256SUMS.cosign-bundle"), "{}").unwrap();
    d
}

/// GOATBUILDER_CANDIDATE names a release's published files; the test runs that
/// binary only when its SHA256SUMS lists it, and reads its version from it.
#[test]
fn a_candidate_is_its_published_binary_and_its_version() {
    let d = candidate_dir("1.0.0-rc.1", None);
    let u = released::candidate(d.path(), &released::asset()).unwrap();
    assert_eq!(u.version, "1.0.0-rc.1");
    assert_eq!(u.bin, d.path().join(released::asset()));
    let (sums, bundle) = u
        .published
        .expect("a candidate carries its published files");
    assert!(String::from_utf8_lossy(&sums).contains(&released::asset()));
    assert_eq!(bundle, b"{}");
}

#[test]
fn a_candidate_its_sha256sums_does_not_list_is_refused() {
    let d = candidate_dir("1.0.0-rc.1", Some(&"f".repeat(64)));
    let e = released::candidate(d.path(), &released::asset())
        .err()
        .expect("a binary its SHA256SUMS does not vouch for is refused");
    assert!(e.contains("its SHA256SUMS lists"), "{e}");
    // A second line for the asset, or a binary-mode marker, is refused.
    let d = candidate_dir("1.0.0-rc.1", None);
    let sums = std::fs::read_to_string(d.path().join("SHA256SUMS")).unwrap();
    let first = sums.lines().next().unwrap().to_string();
    std::fs::write(d.path().join("SHA256SUMS"), format!("{sums}{first}\n")).unwrap();
    let e = released::candidate(d.path(), &released::asset())
        .err()
        .expect("a duplicate line is refused");
    assert!(e.contains("2 times"), "{e}");
    std::fs::write(
        d.path().join("SHA256SUMS"),
        first.replacen("  ", " *", 1) + "\n",
    )
    .unwrap();
    let e = released::candidate(d.path(), &released::asset())
        .err()
        .expect("a binary-mode line is refused");
    assert!(e.contains("is not"), "{e}");
    let d = candidate_dir("1.0.0-rc.1", None);
    std::fs::remove_file(d.path().join("SHA256SUMS.cosign-bundle")).unwrap();
    let e = released::candidate(d.path(), &released::asset())
        .err()
        .expect("a candidate without its bundle is refused");
    assert!(e.contains("SHA256SUMS.cosign-bundle"), "{e}");
    let e = released::candidate(d.path(), "goatbuilder-plan9-mips")
        .err()
        .expect("a candidate without this platform's binary is refused");
    assert!(e.contains("goatbuilder-plan9-mips"), "{e}");
}

/// An upgrade goes forward: the tests run from the pinned releases older than
/// a candidate. A 1.0 candidate is newer than every 0.x; a 0.9.0 candidate (a
/// rehearsal on a published release) runs from those before it.
#[test]
fn the_tests_run_from_the_pinned_releases_older_than_a_candidate() {
    let all = released::pinned_0x((0, 4, 3));
    assert_eq!(released::pinned_0x_before((0, 4, 3), None), all);
    assert_eq!(
        released::pinned_0x_before((0, 4, 3), Some("1.0.0-rc.1")),
        all
    );
    let before_090 = released::pinned_0x_before((0, 4, 3), Some("0.9.0"));
    assert!(before_090.contains(&"v0.8.0".to_string()), "{before_090:?}");
    assert!(
        !before_090.contains(&"v0.9.0".to_string()),
        "{before_090:?}"
    );
    assert_eq!(before_090.first().map(String::as_str), Some("v0.4.3"));
}
