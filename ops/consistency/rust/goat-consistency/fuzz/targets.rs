//! The function each fuzz target calls, shared with the stable replay test
//! (`tests/fuzz_corpus_replay.rs`), so a corpus or regression input is replayed
//! through exactly the code the fuzzer ran it through. A refusal is the
//! expected answer to malformed or unsigned input; a panic, or an input that
//! verifies, is the defect.

use std::{cell::RefCell, fs, path::PathBuf};

use goat_consistency::{intent::self_consistent, verify};

/// The trusted key every input is checked against. Its private key was
/// generated for this file and discarded, so no input can carry a valid
/// signature: `load_verified` must refuse every one.
const TRUSTED_SPKI_PEM: &str = "-----BEGIN PUBLIC KEY-----
CA-ID: fuzz-ca
Note: fuzz target key, private key discarded

MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEuSCE/Y4Svx2uW4JnZht3fHsbH4tH
1dw0pYm0IvQ/Z8hscqJfmDBbULhk4+88RVk+OHpdrUBLPnYMwHZ3lo+Peg==
-----END PUBLIC KEY-----
";

/// The CA ids the trusted key is installed under: `fuzz-ca`, and the one the
/// seed corpus's generations (`ops/consistency/testdata/generations/`) name,
/// so a seed reaches the signature check rather than stopping at a missing key.
const CA_IDS: &[&str] = &["fuzz-ca", "dev-testnet-ca-ecdsa-2026-08-04"];

/// A thread's work directory: `pubkeys/` holds the trusted key under each CA
/// id; the intent and its signature are rewritten for every input. Removed
/// when the thread ends.
struct WorkDir(PathBuf);

impl Drop for WorkDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

thread_local! {
    static DIR: RefCell<Option<WorkDir>> = const { RefCell::new(None) };
}

fn work_dir() -> PathBuf {
    DIR.with(|d| {
        d.borrow_mut()
            .get_or_insert_with(|| {
                let dir = std::env::temp_dir().join(format!(
                    "goat-consistency-fuzz-{}-{:?}",
                    std::process::id(),
                    std::thread::current().id()
                ));
                let keys = dir.join("pubkeys");
                fs::create_dir_all(&keys).expect("create the fuzz work directory");
                for id in CA_IDS {
                    fs::write(keys.join(format!("{id}.pem")), TRUSTED_SPKI_PEM)
                        .expect("write the trusted key");
                }
                WorkDir(dir)
            })
            .0
            .clone()
    })
}

/// The signed-intent read path. The input is the intent file's bytes, then
/// 0xFF, then the detached signature file's text; with no 0xFF the intent has
/// no signature file. Runs `verify::load_verified`, the read both long-running
/// readers use, and asserts it refuses; runs `verify_detached` on the same
/// bytes and asserts it refuses; feeds the signature text to
/// `spki_der_from_pem` and, when the intent is JSON, the parse to
/// `self_consistent`.
pub fn intent(data: &[u8]) {
    let (body, sig) = match data.iter().position(|&b| b == 0xFF) {
        Some(i) => (&data[..i], Some(String::from_utf8_lossy(&data[i + 1..]))),
        None => (data, None),
    };
    let dir = work_dir();
    let path = dir.join("intent.json");
    let sig_path = dir.join("intent.json.sig");
    fs::write(&path, body).expect("write intent.json");
    match &sig {
        Some(text) => fs::write(&sig_path, text.as_bytes()).expect("write intent.json.sig"),
        None => {
            let _ = fs::remove_file(&sig_path);
        }
    }

    let (doc, refusal) = verify::load_verified(&path, &dir.join("pubkeys"));
    assert!(
        doc.is_none(),
        "an input verified against a key nobody holds"
    );
    assert!(!refusal.is_empty(), "a refusal with no reason");

    let spki = verify::spki_der_from_pem(TRUSTED_SPKI_PEM).expect("the trusted key parses");
    if let Some(text) = &sig {
        assert!(
            verify::verify_detached(body, text, &spki).is_err(),
            "verify_detached accepted a signature by a key nobody holds"
        );
        let _ = verify::spki_der_from_pem(text);
    }
    if let Ok(parsed) = serde_json::from_slice(body) {
        let _ = self_consistent(&parsed);
    }
}

/// A fuzz target: one input, every check it covers run on it.
pub type Target = fn(&[u8]);

/// Every target by its name: the fuzz binary's name and its corpus directory.
pub const TARGETS: &[(&str, Target)] = &[("intent", intent)];
