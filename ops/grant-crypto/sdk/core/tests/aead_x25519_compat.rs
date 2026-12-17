//! Sealed-data compatibility across the move from aes-gcm 0.10 and x25519-dalek 2
//! to aes-gcm 0.11 and x25519-dalek 3. `testdata/aesgcm010-x25519dalek2-compat.json`
//! holds v1 and v2 wraps and envelopes sealed by this core at the previous pins,
//! written by `export_compat_fixture` below before the move. Both directions:
//!
//! - previous to now: every wrap and envelope in the fixture opens.
//! - now to previous: AES-256-GCM and X25519 on the same inputs give the bytes the
//!   previous pins gave, so what the current pins seal, the previous pins open.
//!
//! The file uses only the core's public API and calls both crate versions accept,
//! so it also builds at a commit with the previous pins. There,
//! `GRANT_CRYPTO_COMPAT_FIXTURE` points it at a fixture the current core exported.

use std::path::PathBuf;

use aes_gcm::aead::{Aead, Payload};
use aes_gcm::{Aes256Gcm, KeyInit};
use grant_crypto::pqc::{unwrap_dek_v2, wrap_dek_v2, HybridSecret};
use grant_crypto::{
    open_envelope, seal_envelope_as, secret_from_scalar, unwrap_dek, wrap_dek, Envelope, Error,
    WrappedDek, SUITE_V1, SUITE_V2,
};
use serde::{Deserialize, Serialize};
use x25519_dalek::{PublicKey, StaticSecret};

const KEYEXPR: &[u8] = b"data/fixture-rs/topic";
/// Payload lengths around the AES block size, and one of many blocks.
const PAYLOAD_LENS: [usize; 6] = [0, 1, 15, 16, 17, 4096];

/// Public synthetic keys: each is one repeated byte.
#[derive(Deserialize, Serialize)]
struct Sealed {
    key_byte: u8,
    dek_byte: u8,
    wrap_v1: WrappedDek,
    wrap_v2: WrappedDek,
    envelopes: Vec<Envelope>,
}

#[derive(Deserialize, Serialize)]
struct Fixture {
    sealed: Vec<Sealed>,
    gcm: Vec<String>,
    x25519: Vec<[String; 2]>,
}

fn payload(len: usize) -> Vec<u8> {
    (0..len).map(|i| (i % 251) as u8).collect()
}

/// AES-256-GCM over each payload length with fixed key, nonce and AAD.
fn gcm_known_bytes() -> Vec<String> {
    let cipher = Aes256Gcm::new_from_slice(&[7u8; 32]).unwrap();
    let nonce = [8u8; 12];
    PAYLOAD_LENS
        .iter()
        .map(|&len| {
            let msg = payload(len);
            let sealed = cipher.encrypt(
                (&nonce).into(),
                Payload {
                    msg: &msg,
                    aad: KEYEXPR,
                },
            );
            hex::encode(sealed.unwrap())
        })
        .collect()
}

/// [public key, shared secret] for fixed X25519 private keys with one peer.
fn x25519_known_bytes() -> Vec<[String; 2]> {
    let peer = PublicKey::from(&StaticSecret::from([9u8; 32]));
    [0u8, 1, 0x7f, 0xff]
        .iter()
        .map(|&b| {
            let secret = StaticSecret::from([b; 32]);
            [
                hex::encode(PublicKey::from(&secret).as_bytes()),
                hex::encode(secret.diffie_hellman(&peer).as_bytes()),
            ]
        })
        .collect()
}

fn seal(key_byte: u8) -> Sealed {
    let dek_byte = key_byte + 100;
    let dek = [dek_byte; 32];
    let member = secret_from_scalar(&[key_byte; 32]).unwrap();
    let hybrid = HybridSecret::from_seed(&[key_byte; 32]).unwrap();
    let envelopes = [SUITE_V1, SUITE_V2]
        .iter()
        .flat_map(|suite| PAYLOAD_LENS.map(|len| (suite, len)))
        .map(|(suite, len)| {
            seal_envelope_as(suite, &dek, "fixture-rs", 9, &payload(len), KEYEXPR).unwrap()
        })
        .collect();
    Sealed {
        key_byte,
        dek_byte,
        wrap_v1: wrap_dek(&dek, &member.public_key()).unwrap(),
        wrap_v2: wrap_dek_v2(&dek, &hybrid.public()).unwrap(),
        envelopes,
    }
}

fn fixture() -> Fixture {
    let path = std::env::var_os("GRANT_CRYPTO_COMPAT_FIXTURE").map_or_else(
        || {
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("tests/testdata/aesgcm010-x25519dalek2-compat.json")
        },
        PathBuf::from,
    );
    let text =
        std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {}: {e}", path.display()));
    let f: Fixture = serde_json::from_str(&text).expect("fixture parses");
    assert_eq!(f.sealed.len(), 3, "the fixture holds three keys");
    f
}

#[test]
#[ignore = "writes the fixture; run at the pins whose output it records"]
fn export_compat_fixture() {
    let out = std::env::var_os("GRANT_CRYPTO_COMPAT_OUT").expect("GRANT_CRYPTO_COMPAT_OUT is set");
    let f = Fixture {
        sealed: [1u8, 2, 3].map(seal).into(),
        gcm: gcm_known_bytes(),
        x25519: x25519_known_bytes(),
    };
    std::fs::write(out, serde_json::to_string_pretty(&f).unwrap() + "\n").unwrap();
}

#[test]
fn wraps_in_the_fixture_open() {
    for s in fixture().sealed {
        let member = secret_from_scalar(&[s.key_byte; 32]).unwrap();
        let hybrid = HybridSecret::from_seed(&[s.key_byte; 32]).unwrap();
        let dek = [s.dek_byte; 32];
        assert_eq!(s.wrap_v1.suite, SUITE_V1);
        assert_eq!(unwrap_dek(&s.wrap_v1, &member).unwrap(), dek);
        assert_eq!(s.wrap_v2.suite, SUITE_V2);
        assert_eq!(unwrap_dek_v2(&s.wrap_v2, &hybrid).unwrap(), dek);
    }
}

#[test]
fn envelopes_in_the_fixture_open_only_on_their_topic() {
    for s in fixture().sealed {
        let dek = [s.dek_byte; 32];
        assert_eq!(s.envelopes.len(), 2 * PAYLOAD_LENS.len());
        for (i, env) in s.envelopes.iter().enumerate() {
            let suite = [SUITE_V1, SUITE_V2][i / PAYLOAD_LENS.len()];
            assert_eq!(env.suite, suite);
            let want = payload(PAYLOAD_LENS[i % PAYLOAD_LENS.len()]);
            assert_eq!(open_envelope(&dek, env, KEYEXPR).unwrap(), want);
            assert!(matches!(
                open_envelope(&dek, env, b"data/fixture-rs/other"),
                Err(Error::Decrypt)
            ));
        }
    }
}

#[test]
fn aes_gcm_and_x25519_bytes_match_the_fixture() {
    let f = fixture();
    assert_eq!(gcm_known_bytes(), f.gcm);
    assert_eq!(x25519_known_bytes(), f.x25519);
}
