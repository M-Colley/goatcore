//! A `fips` build never opens zenoh with its TLS in ring. With no provider installed,
//! the router-certificate verifier zenoh-link-tls builds for keyd refuses and the
//! pre-open check fails. With ring installed first (what zenoh's links do when
//! nothing is set), keyd's FIPS install is refused and the pre-open check fails, so
//! the daemon exits instead of verifying the router in ring. Its own test binary:
//! the process default is global and `fips_tls.rs` installs the FIPS provider.
#![cfg(feature = "fips")]

use rustls::RootCertStore;

#[test]
fn no_provider_or_ring_first_is_refused() {
    assert!(rustls::crypto::CryptoProvider::get_default().is_none());
    assert!(zenoh_link_tls::AnyServerNameVerifier::new(RootCertStore::empty()).is_err());
    assert!(grant_keyd::require_fips_tls_default().is_err());

    rustls::crypto::ring::default_provider()
        .install_default()
        .expect("nothing installed yet");
    assert!(
        grant_keyd::install_fips_tls_provider().is_err(),
        "the FIPS install must refuse when ring is already the default"
    );
    assert!(grant_keyd::require_fips_tls_default().is_err());
}
