//! The test release_file.rs makes of a component's attestation before any
//! cryptography: does the bundle claim SLSA provenance in an in-toto envelope?
//! Moved here from release_file.rs so the fuzz crate can link it
//! (docs/design/fuzzing-and-property-tests.md).

use serde_json::Value;

/// Whether a bundle is worth the cryptography: it claims SLSA provenance in an
/// in-toto envelope. Nothing it claims is trusted here.
pub fn claims_provenance(bundle: &str) -> bool {
    use base64::Engine as _;
    let v: Value = serde_json::from_str(bundle).unwrap_or_default();
    let env = &v["dsseEnvelope"];
    env["payloadType"] == crate::signature::attestation::PAYLOAD_TYPE
        && base64::engine::general_purpose::STANDARD
            .decode(env["payload"].as_str().unwrap_or_default())
            .ok()
            .and_then(|p| serde_json::from_slice::<Value>(&p).ok())
            .is_some_and(|st| st["predicateType"] == crate::signature::attestation::PREDICATE_TYPE)
}
