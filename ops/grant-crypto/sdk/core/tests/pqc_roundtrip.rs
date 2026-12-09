//! Suite v2 (X-Wing = ML-KEM-768 + X25519): known-answer tests against the
//! draft-ietf-hpke-pq vectors, the wrap round trip and its rejections, and the
//! Go→Rust half of the interop check (a v2 bundle and envelope written by the Go
//! reference, opened here). The vector and fixture files are shared with the Go
//! reference, not copied.

use base64::Engine;
use grant_crypto::pqc::{
    unwrap_dek_v2, wrap_dek_v2, xwing_decapsulate, HybridPublic, HybridSecret,
    HYBRID_CIPHERTEXT_LEN, HYBRID_PUBLIC_KEY_LEN,
};
use grant_crypto::{
    consume, consume_hybrid, secret_from_scalar, unwrap_dek, verifying_key_from_spki, Envelope,
    Error, KeyBundle, SUITE_V2,
};
use serde::Deserialize;

fn shared(rel: &str) -> String {
    let path = format!(
        "{}/../../envelope/testdata/{rel}",
        env!("CARGO_MANIFEST_DIR")
    );
    std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {path}: {e}"))
}

#[derive(Deserialize)]
struct Kat {
    sk: String,
    pk: String,
    ct: String,
    ss: String,
}

#[derive(Deserialize)]
struct KatFile {
    vectors: Vec<Kat>,
}

#[test]
fn xwing_known_answer_tests() {
    let f: KatFile = serde_json::from_str(&shared("xwing-kat.json")).unwrap();
    assert!(!f.vectors.is_empty());
    for (i, v) in f.vectors.iter().enumerate() {
        let sk = HybridSecret::from_seed(&hex::decode(&v.sk).unwrap()).unwrap();
        assert_eq!(
            sk.public().to_bytes(),
            hex::decode(&v.pk).unwrap(),
            "vector {i}: public key"
        );
        let ss = xwing_decapsulate(&sk, &hex::decode(&v.ct).unwrap()).unwrap();
        assert_eq!(
            ss.to_vec(),
            hex::decode(&v.ss).unwrap(),
            "vector {i}: shared secret"
        );
    }
}

#[test]
fn xwing_wrap_roundtrip() {
    let d = grant_crypto::new_dek();
    let recipient = HybridSecret::generate();
    let w = wrap_dek_v2(&d, &recipient.public()).unwrap();
    assert_eq!(w.suite, SUITE_V2);
    assert_eq!(unwrap_dek_v2(&w, &recipient).unwrap(), d);
    // The seed reproduces the key.
    let again = HybridSecret::from_seed(recipient.seed()).unwrap();
    assert_eq!(unwrap_dek_v2(&w, &again).unwrap(), d);
}

#[test]
fn xwing_wrong_recipient_and_key_type_rejected() {
    let d = grant_crypto::new_dek();
    let recipient = HybridSecret::generate();
    let w = wrap_dek_v2(&d, &recipient.public()).unwrap();
    assert_eq!(
        unwrap_dek_v2(&w, &HybridSecret::generate()),
        Err(Error::Unwrap)
    );
    let p256 = secret_from_scalar(&[7u8; 32]).unwrap();
    assert_eq!(unwrap_dek(&w, &p256), Err(Error::Unwrap));
}

#[test]
fn xwing_tampered_wrap_rejected() {
    let d = grant_crypto::new_dek();
    let recipient = HybridSecret::generate();
    let w = wrap_dek_v2(&d, &recipient.public()).unwrap();
    let mut json = serde_json::to_value(&w).unwrap();
    let ct = base64::engine::general_purpose::STANDARD
        .decode(json["epk"].as_str().unwrap())
        .unwrap();
    assert_eq!(ct.len(), HYBRID_CIPHERTEXT_LEN);
    for idx in [0usize, HYBRID_CIPHERTEXT_LEN - 1] {
        let mut c = ct.clone();
        c[idx] ^= 1;
        json["epk"] = base64::engine::general_purpose::STANDARD.encode(&c).into();
        let t = serde_json::from_value(json.clone()).unwrap();
        assert_eq!(unwrap_dek_v2(&t, &recipient), Err(Error::Unwrap));
    }
    json["suite"] = "v9-made-up".into();
    let t = serde_json::from_value(json).unwrap();
    assert_eq!(unwrap_dek_v2(&t, &recipient), Err(Error::UnsupportedSuite));
}

#[test]
fn hybrid_public_key_bytes_roundtrip() {
    let k = HybridSecret::generate();
    let b = k.public().to_bytes();
    assert_eq!(b.len(), HYBRID_PUBLIC_KEY_LEN);
    assert_eq!(HybridPublic::from_bytes(&b).unwrap(), k.public());
    assert!(HybridPublic::from_bytes(&b[1..]).is_err());
}

/// Two wraps of one DEK to one key share no ciphertext bytes in either half:
/// the ML-KEM message and the X25519 ephemeral are both fresh from the backend.
#[test]
fn two_wraps_to_one_key_differ_in_both_halves() {
    const MLKEM_CT_LEN: usize = HYBRID_CIPHERTEXT_LEN - 32;
    let d = grant_crypto::new_dek();
    let recipient = HybridSecret::generate();
    let epk = |w: &grant_crypto::WrappedDek| {
        let json = serde_json::to_value(w).unwrap();
        base64::engine::general_purpose::STANDARD
            .decode(json["epk"].as_str().unwrap())
            .unwrap()
    };
    let w1 = wrap_dek_v2(&d, &recipient.public()).unwrap();
    let w2 = wrap_dek_v2(&d, &recipient.public()).unwrap();
    let (c1, c2) = (epk(&w1), epk(&w2));
    assert_ne!(
        c1[..MLKEM_CT_LEN],
        c2[..MLKEM_CT_LEN],
        "ML-KEM ciphertext repeated"
    );
    assert_ne!(
        c1[MLKEM_CT_LEN..],
        c2[MLKEM_CT_LEN..],
        "X25519 ephemeral repeated"
    );
    assert_eq!(unwrap_dek_v2(&w1, &recipient).unwrap(), d);
    assert_eq!(unwrap_dek_v2(&w2, &recipient).unwrap(), d);
}

/// An ML-KEM encapsulation key with a coefficient at or above q = 3329 fails
/// FIPS 203's modulus check, so it is refused when parsed; q - 1 is accepted.
#[test]
fn public_key_with_a_coefficient_at_or_above_q_is_malformed() {
    let good = HybridSecret::generate().public().to_bytes();
    // The first coefficient is the low 12 bits of bytes 0 and 1 (ByteEncode_12).
    let with_first = |v: u16| {
        let mut b = good.clone();
        b[0] = (v & 0xff) as u8;
        b[1] = (b[1] & 0xf0) | (v >> 8) as u8;
        b
    };
    for v in [3329u16, 4095] {
        assert_eq!(
            HybridPublic::from_bytes(&with_first(v)),
            Err(Error::Malformed),
            "coefficient {v} accepted"
        );
    }
    assert!(HybridPublic::from_bytes(&with_first(3328)).is_ok());
}

#[derive(Deserialize)]
struct GoFixture {
    hybrid_seed: String,
    classic_p256_scalar: String,
    signer_spki_der: String,
    keyexpr: String,
    plaintext: String,
    bundle: KeyBundle,
    envelope_v1: Envelope,
    envelope_v2: Envelope,
}

/// A mixed v1/v2 bundle and envelopes of both labels, written by the Go reference.
#[test]
fn go_written_v2_fixture_opens() {
    let f: GoFixture = serde_json::from_str(&shared("v2-fixture.json")).unwrap();
    let b64 = |s: &str| base64::engine::general_purpose::STANDARD.decode(s).unwrap();
    let vk = verifying_key_from_spki(&b64(&f.signer_spki_der)).unwrap();
    let hybrid = HybridSecret::from_seed(&b64(&f.hybrid_seed)).unwrap();
    let classic = secret_from_scalar(&b64(&f.classic_p256_scalar)).unwrap();
    for env in [&f.envelope_v1, &f.envelope_v2] {
        let pt = consume_hybrid(&f.bundle, env, "hybrid", &hybrid, Some(&vk), &f.keyexpr).unwrap();
        assert_eq!(pt, f.plaintext.as_bytes());
        let pt = consume(&f.bundle, env, "classic", &classic, Some(&vk), &f.keyexpr).unwrap();
        assert_eq!(pt, f.plaintext.as_bytes());
    }
    // A hybrid key on the classic slot, and the wrong topic, are refused.
    assert_eq!(
        consume_hybrid(
            &f.bundle,
            &f.envelope_v2,
            "classic",
            &hybrid,
            Some(&vk),
            &f.keyexpr
        ),
        Err(Error::Unwrap)
    );
    assert_eq!(
        consume_hybrid(
            &f.bundle,
            &f.envelope_v2,
            "hybrid",
            &hybrid,
            Some(&vk),
            "data/other"
        ),
        Err(Error::Decrypt)
    );
}
