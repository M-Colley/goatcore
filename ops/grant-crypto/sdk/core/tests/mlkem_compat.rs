//! ML-KEM version compatibility for suite v2: material made at the previous
//! ml-kem pin (0.2.3, `testdata/mlkem02-compat.json`, generated before the move
//! to 0.3) against the current pin. Both directions:
//!
//! - 0.2 to now: the same seed expands to the same hybrid public key, and a v2
//!   wrap sealed at 0.2 opens.
//! - now to 0.2: ML-KEM encapsulation with the same 32-byte message gives the
//!   byte-identical ciphertext and shared secret the 0.2 pin gave (and that the
//!   0.2 pin decapsulated when the fixture was made), so what the current pin
//!   seals, the 0.2 pin opens.
//!
//! The X-Wing known-answer tests (`pqc_roundtrip.rs`) check both pins against
//! the draft's vectors; this file checks one pin against the other.

use grant_crypto::pqc::{unwrap_dek_v2, HybridPublic, HybridSecret};
use grant_crypto::WrappedDek;
use ml_kem::{EncapsulationKey768, Key, B32};
use serde::Deserialize;

#[derive(Deserialize)]
struct Case {
    name: String,
    seed: String,
    public_key: String,
    dek: String,
    wrapped: WrappedDek,
    mlkem_m: String,
    mlkem_ct: String,
    mlkem_ss: String,
}

#[derive(Deserialize)]
struct Fixture {
    cases: Vec<Case>,
}

fn fixture() -> Vec<Case> {
    let path = format!(
        "{}/tests/testdata/mlkem02-compat.json",
        env!("CARGO_MANIFEST_DIR")
    );
    let text = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {path}: {e}"));
    let f: Fixture = serde_json::from_str(&text).expect("fixture parses");
    assert_eq!(f.cases.len(), 3, "the fixture holds three seeds");
    f.cases
}

fn hex(s: &str) -> Vec<u8> {
    hex::decode(s).expect("hex")
}

#[test]
fn same_seed_same_public_key() {
    for c in fixture() {
        let sk = HybridSecret::from_seed(&hex(&c.seed)).unwrap();
        assert_eq!(sk.public().to_bytes(), hex(&c.public_key), "{}", c.name);
        HybridPublic::from_bytes(&hex(&c.public_key)).unwrap();
    }
}

#[test]
fn wrap_sealed_at_mlkem_0_2_opens() {
    for c in fixture() {
        let sk = HybridSecret::from_seed(&hex(&c.seed)).unwrap();
        let dek = unwrap_dek_v2(&c.wrapped, &sk).unwrap_or_else(|e| panic!("{}: {e:?}", c.name));
        assert_eq!(dek.to_vec(), hex(&c.dek), "{}", c.name);
    }
}

#[test]
fn encapsulation_matches_mlkem_0_2_byte_for_byte() {
    for c in fixture() {
        let pk = hex(&c.public_key);
        let ek = Key::<EncapsulationKey768>::try_from(&pk[..1184]).unwrap();
        let ek = EncapsulationKey768::new(&ek).unwrap();
        let m = B32::try_from(&hex(&c.mlkem_m)[..]).unwrap();
        let (ct, ss) = ek.encapsulate_deterministic(&m);
        assert_eq!(ct.to_vec(), hex(&c.mlkem_ct), "{}: ciphertext", c.name);
        assert_eq!(ss.to_vec(), hex(&c.mlkem_ss), "{}: shared secret", c.name);
    }
}
