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

/// A `fips` build's TLS for zenoh (ADR 1305, row 10 of
/// docs/design/validated-encryption-every-hop.md): installs, as the process-wide rustls
/// provider, the AWS-LC FIPS provider with SecP256r1MLKEM768 as its only key exchange
/// group. zenoh's TLS and QUIC links install ring only when no provider is set and
/// build every config from the process default, so this must run before the zenoh
/// session opens. `Ok` with the line to log; `Err` when a provider is already
/// installed or a group is not FIPS-approved. A build without `fips` installs
/// nothing and returns `Ok(None)`.
#[cfg(feature = "fips")]
pub fn install_fips_tls_provider() -> Result<Option<String>, String> {
    let mut provider = rustls::crypto::default_fips_provider();
    provider.kx_groups = vec![rustls::crypto::aws_lc_rs::kx_group::SECP256R1MLKEM768];
    if !provider.fips() {
        return Err("grant-keyd: the TLS provider is not FIPS-approved; refusing to start".into());
    }
    provider.install_default().map_err(|_| {
        "grant-keyd: a TLS provider was installed before the FIPS one; refusing to start"
            .to_string()
    })?;
    Ok(Some(
        "grant-keyd: TLS runs in the AWS-LC FIPS module, key exchange SecP256r1MLKEM768 only"
            .into(),
    ))
}

/// A build without `fips` installs no TLS provider: zenoh keeps its ring default.
#[cfg(not(feature = "fips"))]
pub fn install_fips_tls_provider() -> Result<Option<String>, String> {
    Ok(None)
}

/// A `fips` build's check right before the zenoh session opens: the process-default
/// rustls provider must be the FIPS one. zenoh's links install ring as the default
/// when none is set and build every config from the default, the router-certificate
/// verifier included, so without this a session could open with its TLS outside the
/// module. `Err` when no provider or a non-FIPS one is installed.
#[cfg(feature = "fips")]
pub fn require_fips_tls_default() -> Result<(), String> {
    match rustls::crypto::CryptoProvider::get_default() {
        Some(p) if p.fips() => Ok(()),
        Some(_) => Err(
            "grant-keyd: the process TLS provider is not the FIPS one; refusing to open zenoh"
                .into(),
        ),
        None => {
            Err("grant-keyd: no process TLS provider is installed; refusing to open zenoh".into())
        }
    }
}

/// A build without `fips` has nothing to check: zenoh keeps its ring default.
#[cfg(not(feature = "fips"))]
pub fn require_fips_tls_default() -> Result<(), String> {
    Ok(())
}

/// The router endpoints a `fips` build may open zenoh on: only `tls/` ones. The
/// vendored `zenoh-link-tls` verifies the router's certificate with the process
/// provider; zenoh's QUIC link verifies it with `ring` whatever provider is
/// installed, `tcp/` carries no TLS, and no endpoint at all means peer scouting,
/// which can connect over either. `Err` names the first endpoint refused.
pub fn tls_endpoints_only(connect: &[String]) -> Result<(), String> {
    if connect.is_empty() {
        return Err("grant-keyd: a fips build needs zenoh_connect set to tls/ router endpoints; \
             without it zenoh scouts peers and can connect outside the module; refusing to open zenoh"
            .into());
    }
    match connect.iter().find(|e| !e.starts_with("tls/")) {
        Some(e) => Err(format!(
            "grant-keyd: zenoh_connect endpoint {e:?} is not tls/; a fips build connects to the \
             router only over its TLS link, which verifies in the module; refusing to open zenoh"
        )),
        None => Ok(()),
    }
}

/// A `fips` build opens zenoh only on `tls/` router endpoints ([`tls_endpoints_only`]).
#[cfg(feature = "fips")]
pub fn require_fips_endpoints(connect: &[String]) -> Result<(), String> {
    tls_endpoints_only(connect)
}

/// A build without `fips` connects on any endpoint zenoh supports.
#[cfg(not(feature = "fips"))]
pub fn require_fips_endpoints(_connect: &[String]) -> Result<(), String> {
    Ok(())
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
mod fips_endpoint_tests {
    use super::{require_fips_endpoints, tls_endpoints_only};

    fn eps(v: &[&str]) -> Vec<String> {
        v.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn only_tls_endpoints_pass() {
        assert!(tls_endpoints_only(&eps(&["tls/goat-zenoh-router:7447"])).is_ok());
        assert!(tls_endpoints_only(&eps(&["tls/a:7447", "tls/192.0.2.10:7447"])).is_ok());
    }

    #[test]
    fn quic_tcp_or_mixed_endpoints_are_refused_by_name() {
        for v in [
            &["quic/goat-zenoh-router:7447"][..],
            &["tcp/goat-zenoh-router:7447"][..],
            &["tls/a:7447", "quic/b:7447"][..],
        ] {
            let e = tls_endpoints_only(&eps(v)).unwrap_err();
            let bad = v.iter().find(|s| !s.starts_with("tls/")).unwrap();
            assert!(e.contains(bad), "{e}");
        }
    }

    #[test]
    fn no_endpoint_is_refused() {
        assert!(tls_endpoints_only(&[])
            .unwrap_err()
            .contains("zenoh_connect"));
    }

    #[cfg(feature = "fips")]
    #[test]
    fn a_fips_build_refuses_quic() {
        assert!(require_fips_endpoints(&eps(&["quic/goat-zenoh-router:7447"])).is_err());
        assert!(require_fips_endpoints(&[]).is_err());
        assert!(require_fips_endpoints(&eps(&["tls/goat-zenoh-router:7447"])).is_ok());
    }

    #[cfg(not(feature = "fips"))]
    #[test]
    fn a_build_without_fips_connects_on_any_endpoint() {
        assert!(require_fips_endpoints(&eps(&["quic/goat-zenoh-router:7447"])).is_ok());
        assert!(require_fips_endpoints(&[]).is_ok());
    }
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
