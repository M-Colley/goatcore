//! Synthetic writer output consumed by the independent Go reference.
//! Explicitly run by tests/rustcrypto_wire_interop.sh; no Go dependency enters
//! this SDK workspace or its self-contained source tarball.
use base64::Engine;
use grant_crypto::{new_bundle, seal_envelope, sign_bundle};
use p256::pkcs8::{EncodePrivateKey, EncodePublicKey, LineEnding};
use p256::{ecdsa::SigningKey, SecretKey};
use std::collections::BTreeMap;

#[test]
#[ignore = "fixture producer for the repository's independent Go reader gate"]
fn export_go_fixture() {
    let output = std::env::var_os("GRANT_CRYPTO_WIRE_FIXTURE")
        .expect("fixture destination is required by the interoperability runner");
    // Public synthetic test scalars, independently reconstructed by Go.
    let member = SecretKey::from_slice(&[1u8; 32]).unwrap();
    let signer = SigningKey::from_slice(&[2u8; 32]).unwrap();
    let dek = [3u8; 32];
    let recipients = BTreeMap::from([("fixture-member".to_string(), member.public_key())]);
    let mut bundle = new_bundle("fixture-rs", 7, &dek, &recipients).unwrap();
    // A v2 (X-Wing) slot beside the v1 one: the mixed bundle of the v1→v2 transition.
    let hybrid = grant_crypto::pqc::HybridSecret::from_seed(&[5u8; 32]).unwrap();
    bundle.members.insert(
        "fixture-hybrid-member".to_string(),
        grant_crypto::pqc::wrap_dek_v2(&dek, &hybrid.public()).unwrap(),
    );
    sign_bundle(&mut bundle, "fixture-signer", &signer).unwrap();
    let envelope = seal_envelope(
        &dek,
        "fixture-rs",
        7,
        b"RustCrypto wire fixture",
        b"data/fixture/topic",
    )
    .unwrap();
    // The suite v2 writer as grant-keyd runs it: KeyService (default suite v2) wraps an
    // X-Wing slot for every member and labels the bundle v2; the producer's stream key
    // from that bundle labels its envelopes v2.
    let v2_member = grant_crypto::pqc::HybridSecret::from_seed(&[6u8; 32]).unwrap();
    let v2_bundle = {
        let captured = std::cell::RefCell::new(Vec::new());
        struct Capture<'a>(&'a std::cell::RefCell<Vec<u8>>);
        impl grant_crypto::service::BundlePublisher for Capture<'_> {
            fn publish(
                &self,
                _topic: &str,
                payload: &[u8],
            ) -> Result<(), grant_crypto::service::ServiceError> {
                *self.0.borrow_mut() = payload.to_vec();
                Ok(())
            }
        }
        let mut svc = grant_crypto::service::KeyService::new(signer.clone(), "fixture-signer");
        let audience = [grant_crypto::service::Member {
            id: "fixture-v2-member".into(),
            key: member.public_key(),
            hybrid: Some(v2_member.public()),
        }];
        svc.rotate_to("fixture-rs", &audience, &Capture(&captured))
            .unwrap();
        let bundle: grant_crypto::KeyBundle = serde_json::from_slice(&captured.borrow()).unwrap();
        bundle
    };
    let mut v2_key = grant_crypto::datapath::acquire_stream_key_with(
        "fixture-rs",
        std::slice::from_ref(&v2_bundle),
        "fixture-v2-member",
        grant_crypto::MemberKeys {
            p256: &member,
            hybrid: Some(&v2_member),
        },
    )
    .unwrap();
    let v2_envelope = v2_key
        .seal(
            grant_crypto::datapath::Context("data/fixture/topic"),
            b"RustCrypto v2 writer fixture",
        )
        .unwrap();
    let member_pem = member.to_pkcs8_pem(LineEnding::LF).unwrap();
    let signer_spki = signer.verifying_key().to_public_key_der().unwrap();
    let fixture = serde_json::json!({
        "bundle": bundle,
        "envelope": envelope,
        "v2_bundle": v2_bundle,
        "v2_envelope": v2_envelope,
        "member_pkcs8_pem": member_pem.as_str(),
        "signer_spki_der_b64": base64::engine::general_purpose::STANDARD.encode(signer_spki.as_bytes())
    });
    std::fs::write(output, serde_json::to_vec(&fixture).unwrap()).unwrap();
}
