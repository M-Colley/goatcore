//! grant-keyd — the E1 key-distribution service (design §3, M2.1).
//!
//! The pure state machine and assembly pipeline live in `grant_crypto::service`,
//! with the two integration points left as traits so the logic is unit-tested in
//! isolation. This crate supplies the concrete impls that carry the heavy deps:
//!
//! - [`publisher::ZenohBundlePublisher`] — the native-Zenoh `BundlePublisher`: it
//!   opens a real session and PUTs the signed bundle on `keys/<rs>/<gen>`. Proven
//!   end-to-end over a live loopback router in `tests/transport.rs` (the Rust
//!   analogue of the Go+Python E0 proof, now on the production transport path).
//! - [`directory::DataRolesClient`] — the portal role/member resolver client
//!   (`GET /api/access/data-roles`). The audience's *identity* half; it returns
//!   ids/producers, deliberately no key material.
//!
//! - [`datapath`] — the producer + consumer libraries (Piece A): a producer that is a
//!   member of its own release-set seals a live stream under the DEK it unwraps from the
//!   bundle, and a consumer that admits bundles and opens the stream — an outsider is
//!   denied by the crypto. The visible capability a data owner and a grantee actually use.
//!   As of the Phase-1 SDK hardening (ADR 1106) this module lives in the SDK core
//!   (`grant_crypto::datapath`) — with the typed `Context`, held-DEK zeroization, and the
//!   enforced seal cap — and is re-exported here so keyd's call sites and examples are
//!   unchanged in path.
//!
//! Still to come (next increments): release-set member enumeration from grant rows (the
//! grant-row `AudienceResolver` swapping in for `resolver::ConfiguredAudience`), and the
//! fabric distribution of the member-key directory (the F-267 durable half).

pub mod config;
pub mod daemon;
/// The producer + consumer data-path, hoisted into the SDK core (ADR 1106); re-exported so
/// `grant_keyd::datapath::…` paths keep resolving.
pub use grant_crypto::datapath;
pub mod directory;
pub mod hybrid;
/// The Prometheus `/metrics` + `/healthz` surface (dependency-free, std TCP).
pub mod metrics;
pub mod portal;
#[cfg(feature = "publisher")]
pub mod publisher;
pub mod recipient;
pub mod resolver;
pub mod signer;
pub mod svid;

/// The startup gate of a `fips` build: `Ok` with the line to log when the AWS-LC FIPS
/// module reports FIPS mode and the expected version, `Err` with the reason
/// otherwise. A build without the `fips` feature has no gate and returns `Ok(None)`.
pub fn fips_gate() -> Result<Option<String>, String> {
    if !cfg!(feature = "fips") {
        return Ok(None);
    }
    fips_gate_for(
        &grant_crypto::fips_status(),
        grant_crypto::FIPS_MODULE_VERSION,
    )
    .map(Some)
}

/// The gate's decision for one reported status: the module must be in FIPS mode
/// and report exactly `expected` as its version string.
pub fn fips_gate_for(s: &grant_crypto::FipsStatus, expected: &str) -> Result<String, String> {
    let module = s.module.as_deref().unwrap_or("AWS-LC FIPS module");
    if !s.active {
        return Err(format!(
            "grant-keyd: built with fips but {module} is not in FIPS mode ({}); refusing to start",
            s.reason.as_deref().unwrap_or_default()
        ));
    }
    if s.module.as_deref() != Some(expected) {
        return Err(format!(
            "grant-keyd: the linked module reports {module}, expected {expected}; refusing to start"
        ));
    }
    Ok(format!(
        "grant-keyd: cryptography runs in {module}, FIPS mode active"
    ))
}

#[cfg(test)]
mod fips_gate_tests {
    use super::fips_gate_for;
    use grant_crypto::FipsStatus;

    fn status(active: bool, module: Option<&str>) -> FipsStatus {
        FipsStatus {
            active,
            module: module.map(str::to_string),
            reason: (!active).then(|| "self-test failed".to_string()),
        }
    }

    #[test]
    fn accepts_the_expected_module_in_fips_mode() {
        let line = fips_gate_for(
            &status(true, Some("AWS-LC FIPS 3.1.0")),
            "AWS-LC FIPS 3.1.0",
        )
        .unwrap();
        assert_eq!(
            line,
            "grant-keyd: cryptography runs in AWS-LC FIPS 3.1.0, FIPS mode active"
        );
    }

    #[test]
    fn refuses_another_module_version() {
        let err = fips_gate_for(
            &status(true, Some("AWS-LC FIPS 3.3.0")),
            "AWS-LC FIPS 3.1.0",
        )
        .unwrap_err();
        assert!(err.contains("expected AWS-LC FIPS 3.1.0"), "{err}");
    }

    #[test]
    fn refuses_a_module_without_a_version_string() {
        assert!(fips_gate_for(&status(true, None), "AWS-LC FIPS 3.1.0").is_err());
    }

    #[test]
    fn refuses_a_module_not_in_fips_mode() {
        let err = fips_gate_for(
            &status(false, Some("AWS-LC FIPS 3.1.0")),
            "AWS-LC FIPS 3.1.0",
        )
        .unwrap_err();
        assert!(err.contains("not in FIPS mode"), "{err}");
    }
}
