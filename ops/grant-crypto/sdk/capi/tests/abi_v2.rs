//! Suite v2 (`v2-x25519-mlkem768`, X-Wing) through the C ABI, against the fixture the Go
//! reference writes (envelope/testdata/v2-fixture.json): one bundle with a v1 slot
//! ("classic") and a v2 slot ("hybrid"), and an envelope of each suite label.

use std::ffi::CString;

use base64::Engine;
use grant_crypto_capi::*;

struct Fixture {
    hybrid_seed: Vec<u8>,
    classic_scalar: Vec<u8>,
    keyexpr: CString,
    plaintext: Vec<u8>,
    bundle: Vec<u8>,
    env_v1: Vec<u8>,
    env_v2: Vec<u8>,
}

fn fixture() -> Fixture {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../envelope/testdata/v2-fixture.json"
    );
    let v: serde_json::Value =
        serde_json::from_slice(&std::fs::read(path).expect("read v2 fixture")).unwrap();
    let b64 = |k: &str| {
        base64::engine::general_purpose::STANDARD
            .decode(v[k].as_str().unwrap())
            .unwrap()
    };
    Fixture {
        hybrid_seed: b64("hybrid_seed"),
        classic_scalar: b64("classic_p256_scalar"),
        keyexpr: CString::new(v["keyexpr"].as_str().unwrap()).unwrap(),
        plaintext: v["plaintext"].as_str().unwrap().as_bytes().to_vec(),
        bundle: serde_json::to_vec(&v["bundle"]).unwrap(),
        env_v1: serde_json::to_vec(&v["envelope_v1"]).unwrap(),
        env_v2: serde_json::to_vec(&v["envelope_v2"]).unwrap(),
    }
}

// The fixture's hybrid member has no P-256 key of its own; every identity carries one
// (a v1 slot needs it), so the classic scalar stands in. A v2 slot never uses it.
fn identity(member: &str, f: &Fixture, hybrid: bool) -> u64 {
    let cid = CString::new(member).unwrap();
    let mut h = 0u64;
    assert_eq!(
        unsafe { gc_identity_new(cid.as_ptr(), f.classic_scalar.as_ptr(), &mut h) },
        GC_OK
    );
    if hybrid {
        assert_eq!(
            unsafe { gc_identity_set_hybrid(h, f.hybrid_seed.as_ptr()) },
            GC_OK
        );
    }
    h
}

fn admit(ks: u64, id: u64, bundle: &[u8]) -> (i32, bool) {
    let mut had = false;
    let rc = unsafe { gc_keystore_admit(ks, id, bundle.as_ptr(), bundle.len(), &mut had) };
    (rc, had)
}

fn open(ks: u64, keyexpr: &CString, env: &[u8]) -> Result<Vec<u8>, i32> {
    let mut buf = 0u64;
    let rc = unsafe { gc_keystore_open(ks, keyexpr.as_ptr(), env.as_ptr(), env.len(), &mut buf) };
    if rc != GC_OK {
        return Err(rc);
    }
    let out = unsafe { std::slice::from_raw_parts(gc_buf_ptr(buf), gc_buf_len(buf)) }.to_vec();
    assert_eq!(gc_buf_dispose(buf), GC_OK);
    Ok(out)
}

#[test]
fn every_member_of_a_mixed_bundle_opens_both_envelopes() {
    let f = fixture();
    for (member, hybrid) in [("classic", false), ("hybrid", true)] {
        let id = identity(member, &f, hybrid);
        let mut ks = 0u64;
        assert_eq!(unsafe { gc_keystore_new(&mut ks) }, GC_OK);
        assert_eq!(admit(ks, id, &f.bundle), (GC_OK, true), "{member} admits");
        assert_eq!(
            open(ks, &f.keyexpr, &f.env_v1).unwrap(),
            f.plaintext,
            "{member} v1"
        );
        assert_eq!(
            open(ks, &f.keyexpr, &f.env_v2).unwrap(),
            f.plaintext,
            "{member} v2"
        );
        assert_eq!(gc_keystore_dispose(ks), GC_OK);
        assert_eq!(gc_identity_dispose(id), GC_OK);
    }
}

#[test]
fn a_v2_slot_without_the_hybrid_key_does_not_open() {
    let f = fixture();
    let id = identity("hybrid", &f, false);
    let mut ks = 0u64;
    assert_eq!(unsafe { gc_keystore_new(&mut ks) }, GC_OK);
    assert_eq!(admit(ks, id, &f.bundle).0, GC_ERR_UNWRAP);
    assert_eq!(open(ks, &f.keyexpr, &f.env_v2), Err(GC_ERR_NO_SLOT));
    assert_eq!(gc_keystore_dispose(ks), GC_OK);
    assert_eq!(gc_identity_dispose(id), GC_OK);
}

#[test]
fn a_wrong_hybrid_key_does_not_open_the_v2_slot() {
    let f = fixture();
    let id = identity("hybrid", &f, false);
    let wrong = [7u8; 32];
    assert_eq!(unsafe { gc_identity_set_hybrid(id, wrong.as_ptr()) }, GC_OK);
    let mut ks = 0u64;
    assert_eq!(unsafe { gc_keystore_new(&mut ks) }, GC_OK);
    assert_eq!(admit(ks, id, &f.bundle).0, GC_ERR_UNWRAP);
    // Setting the right seed replaces the wrong one.
    assert_eq!(
        unsafe { gc_identity_set_hybrid(id, f.hybrid_seed.as_ptr()) },
        GC_OK
    );
    assert_eq!(admit(ks, id, &f.bundle), (GC_OK, true));
    assert_eq!(gc_keystore_dispose(ks), GC_OK);
    assert_eq!(gc_identity_dispose(id), GC_OK);
}

#[test]
fn the_hybrid_member_acquires_its_stream_key_and_seals() {
    let f = fixture();
    let id = identity("hybrid", &f, true);
    let bundles = format!("[{}]", String::from_utf8(f.bundle.clone()).unwrap());
    let rs = CString::new("fixture-rs").unwrap();
    let mut sk = 0u64;
    assert_eq!(
        unsafe { gc_streamkey_acquire(bundles.as_ptr(), bundles.len(), rs.as_ptr(), id, &mut sk) },
        GC_OK
    );
    let mut sealed = 0u64;
    let msg = b"sealed by a hybrid member";
    assert_eq!(
        unsafe { gc_streamkey_seal(sk, f.keyexpr.as_ptr(), msg.as_ptr(), msg.len(), &mut sealed) },
        GC_OK
    );
    let env =
        unsafe { std::slice::from_raw_parts(gc_buf_ptr(sealed), gc_buf_len(sealed)) }.to_vec();
    // The classic member opens what the hybrid member sealed.
    let classic = identity("classic", &f, false);
    let mut ks = 0u64;
    assert_eq!(unsafe { gc_keystore_new(&mut ks) }, GC_OK);
    assert_eq!(admit(ks, classic, &f.bundle), (GC_OK, true));
    assert_eq!(open(ks, &f.keyexpr, &env).unwrap(), msg);
    assert_eq!(gc_buf_dispose(sealed), GC_OK);
    assert_eq!(gc_streamkey_dispose(sk), GC_OK);
    assert_eq!(gc_keystore_dispose(ks), GC_OK);
    assert_eq!(gc_identity_dispose(id), GC_OK);
    assert_eq!(gc_identity_dispose(classic), GC_OK);
}

#[test]
fn set_hybrid_refuses_a_disposed_handle_and_null() {
    let f = fixture();
    let id = identity("hybrid", &f, false);
    assert_eq!(gc_identity_dispose(id), GC_OK);
    assert_eq!(
        unsafe { gc_identity_set_hybrid(id, f.hybrid_seed.as_ptr()) },
        GC_ERR_DISPOSED_HANDLE
    );
    assert_eq!(
        unsafe { gc_identity_set_hybrid(id, std::ptr::null()) },
        GC_ERR_NULL_ARG
    );
}

// The suite v2 writer (grant-keyd's KeyService, default suite v2): an all-v2 bundle.
// Through the ABI the member acquires its stream key, seals (the envelope carries the
// v2 label of its generation), and opens what it sealed.
#[test]
fn a_v2_writer_bundle_seals_v2_labeled_envelopes_through_the_abi() {
    use grant_crypto::service::{BundlePublisher, KeyService, Member, ServiceError};
    use std::cell::RefCell;
    struct Capture(RefCell<Vec<u8>>);
    impl BundlePublisher for Capture {
        fn publish(&self, _t: &str, payload: &[u8]) -> Result<(), ServiceError> {
            *self.0.borrow_mut() = payload.to_vec();
            Ok(())
        }
    }
    let f = fixture();
    let hybrid = grant_crypto::pqc::HybridSecret::from_seed(&f.hybrid_seed).unwrap();
    let classic = grant_crypto::secret_from_scalar(&f.classic_scalar).unwrap();
    let cap = Capture(RefCell::new(Vec::new()));
    let mut svc = KeyService::new(
        p256::ecdsa::SigningKey::from_slice(&[9u8; 32]).unwrap(),
        "ks",
    );
    let audience = [Member {
        id: "hybrid".into(),
        key: classic.public_key(),
        hybrid: Some(hybrid.public()),
    }];
    svc.rotate_to("fixture-rs", &audience, &cap).unwrap();
    let bundle = cap.0.into_inner();
    let parsed: serde_json::Value = serde_json::from_slice(&bundle).unwrap();
    assert_eq!(parsed["suite"], grant_crypto::SUITE_V2);

    let id = identity("hybrid", &f, true);
    let bundles = format!("[{}]", String::from_utf8(bundle.clone()).unwrap());
    let rs = CString::new("fixture-rs").unwrap();
    let mut sk = 0u64;
    assert_eq!(
        unsafe { gc_streamkey_acquire(bundles.as_ptr(), bundles.len(), rs.as_ptr(), id, &mut sk) },
        GC_OK
    );
    let mut sealed = 0u64;
    let msg = b"sealed under a v2 generation";
    assert_eq!(
        unsafe { gc_streamkey_seal(sk, f.keyexpr.as_ptr(), msg.as_ptr(), msg.len(), &mut sealed) },
        GC_OK
    );
    let env =
        unsafe { std::slice::from_raw_parts(gc_buf_ptr(sealed), gc_buf_len(sealed)) }.to_vec();
    let env_json: serde_json::Value = serde_json::from_slice(&env).unwrap();
    assert_eq!(env_json["suite"], grant_crypto::SUITE_V2);
    let mut ks = 0u64;
    assert_eq!(unsafe { gc_keystore_new(&mut ks) }, GC_OK);
    assert_eq!(admit(ks, id, &bundle), (GC_OK, true));
    assert_eq!(open(ks, &f.keyexpr, &env).unwrap(), msg);
    // Without the hybrid key the v2 slot does not admit.
    let p256_only = identity("hybrid", &f, false);
    let mut ks2 = 0u64;
    assert_eq!(unsafe { gc_keystore_new(&mut ks2) }, GC_OK);
    assert_eq!(admit(ks2, p256_only, &bundle).0, GC_ERR_UNWRAP);
    assert_eq!(gc_buf_dispose(sealed), GC_OK);
    assert_eq!(gc_streamkey_dispose(sk), GC_OK);
    assert_eq!(gc_keystore_dispose(ks), GC_OK);
    assert_eq!(gc_keystore_dispose(ks2), GC_OK);
    assert_eq!(gc_identity_dispose(id), GC_OK);
    assert_eq!(gc_identity_dispose(p256_only), GC_OK);
}
