//! The `fips` build runs its cryptography in the AWS-LC FIPS module at run time,
//! not only links it: the module reports FIPS mode (its power-on self-tests
//! passed), names itself AWS-LC FIPS 3.1.0, and suite v1 seal/open, bundle
//! signing and suite v2 encapsulation/decapsulation round-trip through the
//! backend. The service-indicator check per primitive is in `src/backend.rs`;
//! the conformance vectors run unchanged in this build (`cargo test --features fips`).
#![cfg(feature = "fips")]

use std::collections::BTreeMap;

use grant_crypto::pqc::{unwrap_dek_v2, wrap_dek_v2, HybridSecret};
use grant_crypto::{
    consume, fips_status, new_bundle, new_dek, open_envelope, seal_envelope, sign_bundle,
    unwrap_dek, verify_bundle, wrap_dek, Error,
};
use p256::ecdsa::SigningKey;
use p256::elliptic_curve::Generate;
use p256::SecretKey;

#[test]
fn module_is_in_fips_mode() {
    aws_lc_rs::try_fips_mode().expect("AWS-LC FIPS module failed to enter FIPS mode");
    let s = fips_status();
    assert!(s.active, "fips_status: {s:?}");
    assert_eq!(
        s.module.as_deref(),
        Some(grant_crypto::FIPS_MODULE_VERSION),
        "{s:?}"
    );
    assert_eq!(grant_crypto::FIPS_MODULE_VERSION, "AWS-LC FIPS 3.1.0");
    assert_eq!(s.reason, None);
}

#[test]
fn v1_seal_open_and_wrap_unwrap() {
    let dek = new_dek();
    let env = seal_envelope(&dek, "rs", 3, b"payload", b"data/topic").unwrap();
    assert_eq!(
        open_envelope(&dek, &env, b"data/topic").unwrap(),
        b"payload"
    );
    assert_eq!(
        open_envelope(&dek, &env, b"data/other"),
        Err(Error::Decrypt)
    );

    let member = SecretKey::generate();
    let w = wrap_dek(&dek, &member.public_key()).unwrap();
    assert_eq!(unwrap_dek(&w, &member).unwrap(), dek);
    assert_eq!(unwrap_dek(&w, &SecretKey::generate()), Err(Error::Unwrap));
}

#[test]
fn ecdsa_bundle_sign_verify() {
    let member = SecretKey::generate();
    let dek = new_dek();
    let recipients = BTreeMap::from([("m".to_string(), member.public_key())]);
    let mut bundle = new_bundle("rs", 1, &dek, &recipients).unwrap();
    let ks = SigningKey::generate();
    sign_bundle(&mut bundle, "key-service", &ks).unwrap();
    verify_bundle(&bundle, ks.verifying_key()).unwrap();
    assert_eq!(
        verify_bundle(&bundle, SigningKey::generate().verifying_key()),
        Err(Error::BadSignature)
    );
    let env = seal_envelope(&dek, "rs", 1, b"hello", b"t").unwrap();
    assert_eq!(
        consume(&bundle, &env, "m", &member, Some(ks.verifying_key()), "t").unwrap(),
        b"hello"
    );
}

#[test]
fn v2_encapsulate_decapsulate() {
    let dek = new_dek();
    let member = HybridSecret::generate();
    let w = wrap_dek_v2(&dek, &member.public()).unwrap();
    assert_eq!(unwrap_dek_v2(&w, &member).unwrap(), dek);
    assert_eq!(
        unwrap_dek_v2(&w, &HybridSecret::generate()),
        Err(Error::Unwrap)
    );
}
