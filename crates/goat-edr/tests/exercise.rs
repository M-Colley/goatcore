//! The verifier's admission of a run, with real `ssh-keygen -Y` signatures
//! made by a key generated for the test.

use std::path::{Path, PathBuf};
use std::process::Command;

use goat_edr::exercise::{admit, Assignment, Manifest, RunLedger, NAMESPACE};

const STARTER: &str = "starter@example.org";
const NOW: i64 = 1_800_000_000;

struct Keys {
    dir: tempfile::TempDir,
}

impl Keys {
    /// A starter key and an allowed_signers file naming it for `principal`
    /// in `namespace`.
    fn new(principal: &str, namespace: &str) -> Self {
        let dir = tempfile::tempdir().unwrap();
        let key = dir.path().join("starter");
        let ok = Command::new("ssh-keygen")
            .args(["-q", "-t", "ed25519", "-N", "", "-C", "", "-f"])
            .arg(&key)
            .status()
            .expect("ssh-keygen is installed")
            .success();
        assert!(ok, "ssh-keygen could not make a key");
        let public = std::fs::read_to_string(key.with_extension("pub")).unwrap();
        std::fs::write(
            dir.path().join("allowed_signers"),
            format!("{principal} namespaces=\"{namespace}\" {public}"),
        )
        .unwrap();
        Keys { dir }
    }

    fn allowed(&self) -> PathBuf {
        self.dir.path().join("allowed_signers")
    }

    /// Signs `bytes` in `namespace`; returns the signature file.
    fn sign(&self, bytes: &[u8], namespace: &str) -> PathBuf {
        let msg = self.dir.path().join("manifest.json");
        std::fs::write(&msg, bytes).unwrap();
        let sig = msg.with_extension("json.sig");
        let _ = std::fs::remove_file(&sig);
        let ok = Command::new("ssh-keygen")
            .args(["-q", "-Y", "sign", "-n", namespace, "-f"])
            .arg(self.dir.path().join("starter"))
            .arg(&msg)
            .status()
            .unwrap()
            .success();
        assert!(ok, "ssh-keygen -Y sign failed");
        sig
    }

    fn ledger(&self) -> RunLedger {
        RunLedger::new(self.dir.path().join("runs"))
    }
}

fn manifest(run_id: &str, starter: &str, end: i64) -> Vec<u8> {
    Manifest::new(
        run_id,
        &[9u8; 32],
        starter,
        vec![Assignment {
            host: "edge-1".into(),
            scenario: "falco-shell-in-container".into(),
        }],
        NOW - 60,
        end,
    )
    .unwrap()
    .to_bytes()
    .unwrap()
}

fn err(r: anyhow::Result<Manifest>) -> String {
    format!("{:#}", r.expect_err("admitted"))
}

#[test]
fn admits_a_signed_manifest_once() {
    let k = Keys::new(STARTER, NAMESPACE);
    let bytes = manifest("run-a", STARTER, NOW + 600);
    let sig = k.sign(&bytes, NAMESPACE);
    let m = admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW).unwrap();
    assert_eq!(m.run_id, "run-a");
    // The same manifest again is a replay.
    let e = err(admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW));
    assert!(e.contains("already admitted"), "{e}");
}

#[test]
fn two_concurrent_admissions_of_one_manifest_admit_it_once() {
    let k = Keys::new(STARTER, NAMESPACE);
    let bytes = manifest("run-race", STARTER, NOW + 600);
    let sig = k.sign(&bytes, NAMESPACE);
    let allowed = k.allowed();
    let gate = std::sync::Barrier::new(2);
    // Each admission has its own ledger value on the same file, as two
    // verifier processes would.
    let results: Vec<_> = std::thread::scope(|s| {
        let runs: Vec<_> = (0..2)
            .map(|_| {
                s.spawn(|| {
                    let ledger = k.ledger();
                    gate.wait();
                    admit(&bytes, &sig, &allowed, &ledger, NOW)
                })
            })
            .collect();
        runs.into_iter().map(|r| r.join().unwrap()).collect()
    });
    assert_eq!(results.iter().filter(|r| r.is_ok()).count(), 1);
    let e = format!("{:#}", results.into_iter().find_map(Result::err).unwrap());
    assert!(e.contains("already admitted"), "{e}");
}

#[test]
fn refuses_bytes_changed_after_signing() {
    let k = Keys::new(STARTER, NAMESPACE);
    let bytes = manifest("run-b", STARTER, NOW + 600);
    let sig = k.sign(&bytes, NAMESPACE);
    let changed = String::from_utf8(bytes)
        .unwrap()
        .replace("edge-1", "edge-2")
        .into_bytes();
    let e = err(admit(&changed, &sig, &k.allowed(), &k.ledger(), NOW));
    assert!(e.contains("does not verify"), "{e}");
}

#[test]
fn refuses_a_starter_not_on_the_list() {
    let k = Keys::new(STARTER, NAMESPACE);
    let bytes = manifest("run-c", "someone@example.org", NOW + 600);
    let sig = k.sign(&bytes, NAMESPACE);
    let e = err(admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW));
    assert!(e.contains("does not verify for someone@example.org"), "{e}");
}

#[test]
fn refuses_a_signature_made_in_another_namespace() {
    let k = Keys::new(STARTER, NAMESPACE);
    let bytes = manifest("run-d", STARTER, NOW + 600);
    let sig = k.sign(&bytes, "file");
    let e = err(admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW));
    assert!(e.contains("does not verify"), "{e}");
}

#[test]
fn refuses_a_key_listed_for_another_namespace() {
    let k = Keys::new(STARTER, "file");
    let bytes = manifest("run-e", STARTER, NOW + 600);
    let sig = k.sign(&bytes, NAMESPACE);
    let e = err(admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW));
    assert!(e.contains("does not verify"), "{e}");
}

#[test]
fn refuses_a_window_that_has_ended_and_records_nothing() {
    let k = Keys::new(STARTER, NAMESPACE);
    let bytes = manifest("run-f", STARTER, NOW);
    let sig = k.sign(&bytes, NAMESPACE);
    let e = err(admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW));
    assert!(e.contains("has ended"), "{e}");
    assert!(!Path::new(&k.dir.path().join("runs")).exists());
}

fn manifest_from(run_id: &str, start: i64, end: i64) -> Vec<u8> {
    Manifest::new(
        run_id,
        &[9u8; 32],
        STARTER,
        vec![Assignment {
            host: "edge-1".into(),
            scenario: "falco-shell-in-container".into(),
        }],
        start,
        end,
    )
    .unwrap()
    .to_bytes()
    .unwrap()
}

#[test]
fn refuses_a_window_that_starts_too_far_ahead_and_records_nothing() {
    let k = Keys::new(STARTER, NAMESPACE);
    let start = NOW + 3600;
    let bytes = manifest_from("run-ahead", start, start + 600);
    let sig = k.sign(&bytes, NAMESPACE);
    let e = err(admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW));
    assert!(e.contains("starts"), "{e}");
    assert!(!Path::new(&k.dir.path().join("runs")).exists());
}

#[test]
fn admits_a_window_that_starts_within_the_allowance() {
    let k = Keys::new(STARTER, NAMESPACE);
    let start = NOW + goat_edr::exercise::MAX_START_AHEAD_SECS;
    let bytes = manifest_from("run-skew", start, start + 600);
    let sig = k.sign(&bytes, NAMESPACE);
    admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW).unwrap();
}

#[test]
fn the_start_bound_admits_300_s_ahead_and_refuses_301_s() {
    assert_eq!(goat_edr::exercise::MAX_START_AHEAD_SECS, 300);
    let k = Keys::new(STARTER, NAMESPACE);
    let at = |run: &str, ahead: i64| {
        let bytes = manifest_from(run, NOW + ahead, NOW + ahead + 600);
        let sig = k.sign(&bytes, NAMESPACE);
        admit(&bytes, &sig, &k.allowed(), &k.ledger(), NOW)
    };
    let e = err(at("run-301", 301));
    assert!(e.contains("starts 301 s from now"), "{e}");
    at("run-300", 300).unwrap();
}
