//! A `fips` build refuses to build a portal HTTP client unless the process TLS provider
//! is the FIPS one: with no provider installed, and with ring installed. Its own test
//! binary: the process default is global and `fips_http.rs` installs the FIPS provider.
#![cfg(feature = "fips")]

use grant_crypto::service::ServiceError;
use grant_keyd::directory::{AudienceClient, DataRolesClient};

fn refusals() -> Vec<String> {
    let url = "https://portal.example.org";
    [
        AudienceClient::new(url, "tok").err(),
        DataRolesClient::new(url, "tok").err(),
    ]
    .into_iter()
    .map(|e| match e.expect("no client without the FIPS provider") {
        ServiceError::Resolve(m) => m,
        other => panic!("unexpected error {other:?}"),
    })
    .collect()
}

#[test]
fn no_provider_or_ring_is_refused() {
    assert!(rustls::crypto::CryptoProvider::get_default().is_none());
    for m in refusals() {
        assert!(m.contains("no process TLS provider is installed"), "{m}");
    }

    rustls::crypto::ring::default_provider()
        .install_default()
        .expect("nothing installed yet");
    for m in refusals() {
        assert!(m.contains("is not the FIPS one"), "{m}");
    }
}
