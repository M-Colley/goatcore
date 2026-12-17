//! A `fips` build's portal HTTPS client runs TLS on the AWS-LC FIPS provider. A server
//! that accepts SecP256r1MLKEM768 alone records the group it negotiated with a real
//! portal client: ring has no such group, so only the installed provider reaches it.
//! The server's certificate is self-signed, so the client then refuses the connection.
//! One test: the process default is global to the test binary.
#![cfg(feature = "fips")]

use std::net::TcpListener;
use std::sync::Arc;
use std::thread;

use rustls::crypto::aws_lc_rs::kx_group;
use rustls::pki_types::{PrivateKeyDer, PrivatePkcs8KeyDer};
use rustls::{NamedGroup, ServerConfig, ServerConnection};

use grant_keyd::directory::AudienceClient;

#[test]
fn the_portal_https_client_uses_the_fips_provider() {
    grant_keyd::install_fips_tls_provider().expect("the first install succeeds");

    let key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let cert = rcgen::CertificateParams::new(vec!["localhost".to_string()])
        .unwrap()
        .self_signed(&key)
        .unwrap();
    let mut provider = rustls::crypto::default_fips_provider();
    provider.kx_groups = vec![kx_group::SECP256R1MLKEM768];
    let config = Arc::new(
        ServerConfig::builder_with_provider(Arc::new(provider))
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_no_client_auth()
            .with_single_cert(
                vec![cert.der().clone()],
                PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(key.serialize_der())),
            )
            .unwrap(),
    );

    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let server = thread::spawn(move || {
        let (mut sock, _) = listener.accept().unwrap();
        let mut conn = ServerConnection::new(config).unwrap();
        // Ends with the client's certificate alert; the group is already negotiated.
        let end = conn.complete_io(&mut sock);
        (
            conn.negotiated_key_exchange_group().map(|g| g.name()),
            format!("{end:?}"),
        )
    });

    let client = AudienceClient::new(format!("https://localhost:{port}"), "tok")
        .expect("the FIPS provider is installed");
    let err = client
        .release_sets()
        .expect_err("a self-signed portal certificate is refused");
    let (group, end) = server.join().unwrap();
    assert_eq!(
        group,
        Some(NamedGroup::secp256r1MLKEM768),
        "server: {end}; client: {err:?}"
    );
}
