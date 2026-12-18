//! Gate row E3 (docs/design/goatbuilder-v1-gate.md, "Upgrading is tested"):
//! `goatbuilder update` moves a 0.x install to the build under test and back.
//!
//! An install is a copy of the released 0.5.1 binary in its own directory,
//! with its own HOME. A download surface served from this process on
//! 127.0.0.1 (version.json, the platform binary, its .sha256 and SHA256SUMS,
//! the layout the goat-get role publishes) is named by GOATBUILDER_UPDATE_URL.
//!   1. There: the surface serves the build under test. The released copy
//!      runs `update`; afterwards the installed file is the build under test,
//!      byte for byte, and runs.
//!   2. Back: the surface serves 0.5.1. The updated copy runs `update`; an
//!      older served version is refused as "nothing to do" and the file is
//!      untouched; `update --force` is refused with GB-386, since it reinstalls
//!      only the same version; then `update --allow-downgrade` installs 0.5.1
//!      byte for byte.
//!
//! When the build under test is not newer than 0.5.1 by semver precedence
//! (main reports the released version until it is bumped), step 1 checks that
//! a plain `update` changes nothing, and then installs with `--force`. PATH is
//! /usr/bin:/bin, so no cosign answers: the signature check reports it was not
//! run, and the sha256 and SHA256SUMS checks still apply.
//!
//! The released binary comes from `$GOATBUILDER_UPGRADE_DIR`, as for E1.

#[path = "upgrade/released.rs"]
mod released;

#[path = "support/sigstore.rs"]
mod sigstore;

mod federate_world;

use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use sha2::{Digest, Sha256};

fn sha256(b: &[u8]) -> String {
    Sha256::digest(b)
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect()
}

/// The release signer every install is configured with, and the stand-in
/// Sigstore that signs the build under test as that signer's release. The
/// published 0.5.1 is signed by the real Sigstore as the same repository.
const SIGNER: &str = "USAREUR-AF/goatcore";

fn sigstore() -> &'static sigstore::Sigstore {
    static S: std::sync::OnceLock<sigstore::Sigstore> = std::sync::OnceLock::new();
    S.get_or_init(sigstore::Sigstore::new)
}

/// A surface on an ephemeral port serving `version` and `bin`, its SHA256SUMS
/// signed by the stand-in Sigstore as the signer's release of `version`;
/// anything else is a 404. Returns the base URL.
fn surface(version: &str, bin: Vec<u8>) -> String {
    let sum = sha256(&bin);
    surface_claiming(version, bin, &sum)
}

/// A surface that serves `bin` but names `sum` as its SHA-256, in the
/// `.sha256` and in SHA256SUMS: a binary that is not the one the surface
/// vouches for.
fn surface_claiming(version: &str, bin: Vec<u8>, sum: &str) -> String {
    let asset = released::asset();
    let sums = format!("{sum}  {asset}\n").into_bytes();
    let bundle = sigstore().bundle(&sums, &sigstore::Workflow::release(SIGNER, version));
    serve(version, bin, sum, sums, bundle.into_bytes())
}

/// The published 0.5.1 as its release serves it: the binary, its line of the
/// published SHA256SUMS, and the published SHA256SUMS.cosign-bundle, which the
/// real Sigstore signed.
fn surface_published_0_5_1(bin: Vec<u8>) -> String {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/signature/v0.5.1");
    let sums = std::fs::read(dir.join("SHA256SUMS")).unwrap();
    let bundle = std::fs::read(dir.join("SHA256SUMS.cosign-bundle")).unwrap();
    surface_published("0.5.1", bin, sums, bundle)
}

/// A published release as it serves itself: the binary, its line of the
/// release's own SHA256SUMS, and its SHA256SUMS.cosign-bundle.
fn surface_published(version: &str, bin: Vec<u8>, sums: Vec<u8>, bundle: Vec<u8>) -> String {
    let sum = sha256(&bin);
    assert!(
        String::from_utf8_lossy(&sums).contains(&format!("{sum}  {}", released::asset())),
        "the published {version} SHA256SUMS does not list this binary"
    );
    let attestations = released::published_attestations(&format!("v{version}"));
    serve_with(version, bin, &sum, sums, bundle, attestations)
}

fn serve(version: &str, bin: Vec<u8>, sum: &str, sums: Vec<u8>, bundle: Vec<u8>) -> String {
    serve_with(version, bin, sum, sums, bundle, Vec::new())
}

/// [`serve`], and `extra` (name, bytes) beside the release.
fn serve_with(
    version: &str,
    bin: Vec<u8>,
    sum: &str,
    sums: Vec<u8>,
    bundle: Vec<u8>,
    extra: Vec<(String, Vec<u8>)>,
) -> String {
    let asset = released::asset();
    let mut routes: Vec<(String, Vec<u8>)> = vec![
        (
            "/goatbuilder/version.json".into(),
            format!("{{\"version\":\"{version}\",\"tag\":\"goatbuilder/v{version}\"}}")
                .into_bytes(),
        ),
        (format!("/goatbuilder/{asset}"), bin),
        (
            format!("/goatbuilder/{asset}.sha256"),
            format!("{sum}  {asset}\n").into_bytes(),
        ),
        ("/goatbuilder/SHA256SUMS".into(), sums),
        ("/goatbuilder/SHA256SUMS.cosign-bundle".into(), bundle),
    ];
    routes.extend(
        extra
            .into_iter()
            .map(|(name, b)| (format!("/goatbuilder/{name}"), b)),
    );
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = l.local_addr().unwrap();
    std::thread::spawn(move || {
        for s in l.incoming() {
            let Ok(mut s) = s else { continue };
            let routes = routes.clone();
            std::thread::spawn(move || {
                let mut buf = [0u8; 4096];
                let n = s.read(&mut buf).unwrap_or(0);
                let req = String::from_utf8_lossy(&buf[..n]);
                let path = req.split_whitespace().nth(1).unwrap_or("").to_string();
                match routes.iter().find(|(p, _)| *p == path) {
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
            });
        }
    });
    format!("http://{addr}/goatbuilder")
}

struct Install {
    _dir: tempfile::TempDir,
    exe: PathBuf,
    home: PathBuf,
}

fn install_of(bin: &Path) -> Install {
    let dir = tempfile::tempdir().unwrap();
    let exe = dir.path().join("bin/goatbuilder");
    std::fs::create_dir_all(exe.parent().unwrap()).unwrap();
    // Copied in a child process, so no fork of another test thread holds it open
    // for writing when it runs (ETXTBSY).
    federate_world::test_support::copied_executable(bin, &exe);
    let home = dir.path().join("home");
    std::fs::create_dir_all(&home).unwrap();
    // The stand-in Sigstore's trusted root, beside the embedded public one,
    // and the release signer, from a goatbuilder.yaml where update runs.
    std::fs::write(home.join("trusted_root.json"), sigstore().trusted_root()).unwrap();
    std::fs::create_dir_all(home.join("ops/goatbuilder")).unwrap();
    std::fs::write(
        home.join("ops/goatbuilder/goatbuilder.yaml"),
        format!("schema: goatbuilder/v1\npreset: lite\nrepo:\n  source: example-org/declarations\n  image_namespace: ghcr.io/example-org\n  release_source: {SIGNER}\ncomponents:\n  portal:\n    declared_in: declared/pins.yaml\nenvironments:\n  - name: dev\n    converger: push-ansible\npromotion:\n  path:\n    - name: dev\n      kind: rung\n      environment: dev\n"),
    )
    .unwrap();
    Install {
        _dir: dir,
        exe,
        home,
    }
}

fn run(i: &Install, url: &str, args: &[&str]) -> Output {
    Command::new(&i.exe)
        .args(args)
        .env("GOATBUILDER_UPDATE_URL", url)
        .env("HOME", &i.home)
        .env("PATH", "/usr/bin:/bin")
        .env("GOAT_LANG", "en")
        .env("GOAT_NO_FUN", "1")
        .env(
            "GOATBUILDER_UPDATE_TRUSTED_ROOT",
            i.home.join("trusted_root.json"),
        )
        .env_remove("GOAT_EXPLAIN")
        .current_dir(&i.home)
        .output()
        .unwrap()
}

fn says(o: &Output) -> String {
    format!(
        "exit {:?}\n{}{}",
        o.status.code(),
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    )
}

/// The version the installed binary reports (`goatbuilder 0.5.1` → `0.5.1`).
fn version_of(i: &Install) -> String {
    let o = run(i, "http://127.0.0.1:9/goatbuilder", &["--version"]);
    assert!(
        o.status.success(),
        "the installed binary does not run: {}",
        says(&o)
    );
    String::from_utf8_lossy(&o.stdout)
        .split_whitespace()
        .last()
        .unwrap_or("")
        .to_string()
}

/// Print a step and its whole output (shown with `--nocapture`, kept by CI's log).
fn step(what: &str, o: &Output) {
    println!("=== {what}\n{}", says(o));
}

fn installed(i: &Install) -> Vec<u8> {
    std::fs::read(&i.exe).unwrap()
}

#[test]
fn e3_update_moves_a_0_5_1_install_to_this_build_and_back() {
    let Some(old_bin) = released::binary("v0.5.1") else {
        return;
    };
    there_and_back("0.5.1", &old_bin, surface_published_0_5_1);
}

/// Gate row E3 says "a 0.x install": the newest 0.x release pinned (older than
/// the build under test), with the
/// SHA256SUMS and cosign bundle its own release published (pinned in
/// tests/upgrade/signatures.sha256, fetched by fetch.sh), so the way back
/// verifies that release's real signature.
#[test]
fn e3_update_moves_the_newest_pinned_0x_install_to_this_build_and_back() {
    // The newest pinned release older than the build under test: the newest
    // pinned with cargo's build, the last 0.x with a 1.0 candidate.
    let tag = released::pinned_0x_before_under_test((0, 0, 0))
        .pop()
        .expect("a pinned 0.x release older than the build under test");
    let Some(old_bin) = released::binary(&tag) else {
        return;
    };
    let Some((sums, bundle)) = released::published_signature(&tag) else {
        return;
    };
    let version = tag.trim_start_matches('v').to_string();
    let v = version.clone();
    there_and_back(&version, &old_bin, move |bin| {
        surface_published(&v, bin, sums.clone(), bundle.clone())
    });
}

/// The newest pinned 0.x release has its published signature pinned, and
/// from 0.18.10 its provenance and SBOM attestations, which `update` verifies
/// on E3's way back, so E3's second source cannot fall behind the releases
/// E1 and E2 test.
#[test]
fn the_newest_pinned_0x_has_its_published_signature_pinned() {
    let tag = released::newest_pinned_0x();
    let attested = goat_selfupdate::parse_semver(tag.trim_start_matches('v'))
        .is_some_and(|v| v >= (0, 18, 10));
    let files: &[&str] = if attested {
        &[
            "SHA256SUMS",
            "SHA256SUMS.cosign-bundle",
            "goatbuilder.intoto.jsonl",
            "goatbuilder.spdx.intoto.jsonl",
        ]
    } else {
        &["SHA256SUMS", "SHA256SUMS.cosign-bundle"]
    };
    for file in files.iter().copied() {
        let p = released::signature_pin(&tag, file)
            .unwrap_or_else(|| panic!("tests/upgrade/signatures.sha256 pins no {tag}/{file}"));
        assert!(
            p.len() == 64
                && p.bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase()),
            "{tag}/{file}: {p}"
        );
    }
    assert!(include_str!("upgrade/fetch.sh").contains("signatures.sha256"));
}

/// `update` moves an install of the released `old_v` to the build under test,
/// then back to `old_v` served by `published` (the release's own signed
/// SHA256SUMS), byte for byte.
fn there_and_back(old_v_want: &str, old_bin: &Path, published: impl Fn(Vec<u8>) -> String) {
    let old = std::fs::read(old_bin).unwrap();
    let under = released::under_test();
    let new = std::fs::read(&under.bin).unwrap();
    assert_ne!(old, new, "the build under test is the released binary");
    let i = install_of(old_bin);
    let (old_v, new_v) = (version_of(&i), {
        let probe = install_of(&under.bin);
        version_of(&probe)
    });
    assert_eq!(old_v, old_v_want, "the released copy reports {old_v}");
    assert_eq!(new_v, under.version);

    // 1. There. A published candidate is served with its own SHA256SUMS and
    //    bundle, which the real Sigstore signed; cargo's build with the
    //    stand-in Sigstore's signature as the signer's release.
    let there = match &under.published {
        Some((sums, bundle)) => {
            surface_published(&new_v, new.clone(), sums.clone(), bundle.clone())
        }
        None => surface(&new_v, new.clone()),
    };
    if !goat_selfupdate::is_outdated(&old_v, &new_v) {
        let o = run(&i, &there, &["update"]);
        step(
            &format!("there: {old_v} runs `update`, served a build that is not newer"),
            &o,
        );
        assert_eq!(o.status.code(), Some(0), "{}", says(&o));
        assert_eq!(
            installed(&i),
            old,
            "a plain update to a version that is not newer installed it"
        );
        let o = run(&i, &there, &["update", "--force"]);
        step(&format!("there: {old_v} runs `update --force`"), &o);
        assert_eq!(
            o.status.code(),
            Some(0),
            "update --force to the build under test: {}",
            says(&o)
        );
    } else {
        let o = run(&i, &there, &["update"]);
        step(
            &format!("there: {old_v} runs a plain `update`, served the newer build under test"),
            &o,
        );
        assert_eq!(
            o.status.code(),
            Some(0),
            "update to the build under test: {}",
            says(&o)
        );
        // A published candidate's real signature, checked by the install on
        // the way there. From 0.7.3 on a release verifies it in process; 0.5.1
        // checks a signature only with cosign on PATH, and PATH has none here.
        let in_process = goat_selfupdate::parse_semver(&old_v).is_some_and(|v| v >= (0, 7, 3));
        if under.published.is_some() && in_process {
            let signer = format!("SHA256SUMS signed by https://github.com/USAREUR-AF/goatcore/.github/workflows/goatbuilder-release.yml@refs/tags/goatbuilder/v{new_v}");
            assert!(
                says(&o).contains(&signer),
                "{old_v} did not verify the candidate's published signature: {}",
                says(&o)
            );
        }
    }
    assert!(
        installed(&i) == new,
        "the install is not the build under test after the update"
    );
    assert_eq!(version_of(&i), new_v);

    // 2. Back: the published release, signed by the real Sigstore. An older
    //    served version needs --allow-downgrade; --force alone is refused.
    let back = published(old.clone());
    let way_back = if old_v != new_v {
        let o = run(&i, &back, &["update"]);
        step(
            &format!("back: the build under test runs a plain `update`, served the older {old_v}"),
            &o,
        );
        assert_eq!(o.status.code(), Some(0), "{}", says(&o));
        assert!(
            says(&o).contains("--allow-downgrade"),
            "an older served version is not named as needing --allow-downgrade: {}",
            says(&o)
        );
        assert!(
            installed(&i) == new,
            "a plain update installed an older version"
        );
        let o = run(&i, &back, &["update", "--force"]);
        step(
            &format!("back: the build under test runs `update --force`, served the older {old_v}"),
            &o,
        );
        assert_ne!(
            o.status.code(),
            Some(0),
            "update --force went back: {}",
            says(&o)
        );
        assert!(says(&o).contains("GB-386"), "{}", says(&o));
        assert!(
            installed(&i) == new,
            "update --force installed an older version"
        );
        "--allow-downgrade"
    } else {
        "--force"
    };
    let o = run(&i, &back, &["update", way_back]);
    step(
        &format!("back: the build under test runs `update {way_back}`, served {old_v}"),
        &o,
    );
    assert_eq!(
        o.status.code(),
        Some(0),
        "update {way_back} back to {old_v}: {}",
        says(&o)
    );
    // The way back checked the published release's own signature, offline.
    let signer = format!("SHA256SUMS signed by https://github.com/USAREUR-AF/goatcore/.github/workflows/goatbuilder-release.yml@refs/tags/goatbuilder/v{old_v}");
    assert!(
        says(&o).contains(&signer),
        "the published {old_v} signature was not verified: {}",
        says(&o)
    );
    assert!(
        installed(&i) == old,
        "the install is not {old_v} after going back"
    );
    assert_eq!(
        sha256(&installed(&i)),
        released::pin(&format!("v{old_v}"), &released::asset()).unwrap()
    );
    assert_eq!(version_of(&i), old_v);
}

/// After going back, a run journal that a later build wrote can name a phase
/// outcome 0.5.1 does not know (0.6 adds "waiting" and "incomplete" for phase
/// 14). Measured here: 0.5.1 refuses it with GB-182, for a run, a resume and
/// `status`, and leaves the file byte for byte as it was. It does not
/// overwrite the only account of what ran. The run is stranded on 0.5.1 until
/// the later build is installed again or the file is moved aside; that is the
/// case the rule "a reader accepts outcomes from a later version" is for.
#[test]
fn e3_back_on_0_5_1_a_journal_from_a_later_build_is_refused_and_kept() {
    let Some(old) = released::binary("v0.5.1") else {
        return;
    };
    let new = released::under_test().bin.as_path();
    let run_as = |bin: &Path, w: &federate_world::World, extra: &[&str]| -> Output {
        let c = w.command(extra);
        let mut o = Command::new(bin);
        o.args(c.get_args())
            .env_clear()
            .envs(federate_world::coverage::profile());
        for (k, v) in c.get_envs() {
            if let Some(v) = v {
                o.env(k, v);
            }
        }
        if let Some(d) = c.get_current_dir() {
            o.current_dir(d);
        }
        o.stdin(std::process::Stdio::null()).output().unwrap()
    };
    for word in ["waiting", "incomplete"] {
        let w = federate_world::world();
        run_as(new, &w, &["hello-ally"]);
        std::fs::write(w.work.join("keys.txt"), "xaa=QUJD\nxab=QUJE\n").unwrap();
        run_as(new, &w, &["hello-ally", "--from", "6"]);
        let o = run_as(new, &w, &["hello-ally", "--from", "11"]);
        assert!(o.status.success(), "{}", says(&o));
        // The journal as a later build leaves it: phase 14 `word`.
        let path = w.work.join("state.json");
        let mut v: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        v["phases"]["14"]["outcome"] = serde_json::json!(word);
        std::fs::write(&path, serde_json::to_string_pretty(&v).unwrap()).unwrap();
        let kept = std::fs::read(&path).unwrap();
        for args in [vec!["hello-ally", "--from", "14"], vec!["hello-ally"]] {
            let o = run_as(&old, &w, &args);
            assert_ne!(
                o.status.code(),
                Some(0),
                "0.5.1 {args:?} took a journal it cannot read: {}",
                says(&o)
            );
            let text = says(&o);
            assert!(
                text.contains("GB-182") && text.contains(&format!("unknown variant `{word}`")),
                "0.5.1 {args:?} on phase 14 {word}: {text}"
            );
        }
        let o = run_as(&old, &w, &["status", "hello-ally"]);
        assert!(
            says(&o).contains("GB-182"),
            "0.5.1 status on phase 14 {word}: {}",
            says(&o)
        );
        assert_eq!(
            std::fs::read(&path).unwrap(),
            kept,
            "0.5.1 rewrote a journal it cannot read"
        );
    }
}

/// A surface whose binary is not the one its checksums vouch for: `update`
/// refuses it with a checksum mismatch, with and without `--force`, and the
/// install stays byte for byte the released 0.5.1.
#[test]
fn e3_a_binary_that_does_not_match_its_checksum_is_refused_and_the_install_kept() {
    let Some(old_bin) = released::binary("v0.5.1") else {
        return;
    };
    let old = std::fs::read(&old_bin).unwrap();
    let new = std::fs::read(&released::under_test().bin).unwrap();
    let i = install_of(&old_bin);
    // The served bytes are the build under test; the checksums name 0.5.1's.
    let tampered = surface_claiming("99.0.0", new, &sha256(&old));
    for args in [vec!["update"], vec!["update", "--force"]] {
        let o = run(&i, &tampered, &args);
        step(&format!("tampered: 0.5.1 runs `{}`", args.join(" ")), &o);
        assert_ne!(
            o.status.code(),
            Some(0),
            "{args:?} installed a binary that does not match its checksum: {}",
            says(&o)
        );
        assert!(
            says(&o).contains("checksum mismatch") && says(&o).contains("GB-074"),
            "{args:?}: {}",
            says(&o)
        );
        assert!(
            installed(&i) == old,
            "{args:?} changed the install although it refused"
        );
    }
    assert_eq!(version_of(&i), "0.5.1");
}
