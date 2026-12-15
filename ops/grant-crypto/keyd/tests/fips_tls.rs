//! A `fips` build's TLS for zenoh: `install_fips_tls_provider` makes the AWS-LC FIPS
//! provider, with SecP256r1MLKEM768 as its only group, the process default that zenoh's
//! links build from. A client config built the way zenoh-link-tls builds it
//! (`ClientConfig::builder()`) completes a handshake with a server that accepts
//! SecP256r1MLKEM768 alone, and fails against a server that accepts P-256 alone.
//! The router-certificate verifier zenoh-link-tls builds for keyd (the copy's
//! `AnyServerNameVerifier`), built after the install, verifies with the FIPS
//! provider's signature algorithms.
//! One test: the process default is global to the test binary.
#![cfg(feature = "fips")]

use std::sync::Arc;

use rustls::client::danger::ServerCertVerifier;
use rustls::crypto::aws_lc_rs::kx_group;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer, ServerName};
use rustls::{
    ClientConfig, ClientConnection, NamedGroup, RootCertStore, ServerConfig, ServerConnection,
};

struct Pki {
    ca: CertificateDer<'static>,
    leaf: CertificateDer<'static>,
    key: PrivatePkcs8KeyDer<'static>,
}

fn pki() -> Pki {
    let ca_key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let mut ca_params = rcgen::CertificateParams::new(Vec::<String>::new()).unwrap();
    ca_params.is_ca = rcgen::IsCa::Ca(rcgen::BasicConstraints::Unconstrained);
    let ca = ca_params.self_signed(&ca_key).unwrap();
    let leaf_key = rcgen::KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
    let leaf = rcgen::CertificateParams::new(vec!["router.test".to_string()])
        .unwrap()
        .signed_by(&leaf_key, &rcgen::Issuer::from_params(&ca_params, &ca_key))
        .unwrap();
    Pki {
        ca: ca.der().clone(),
        leaf: leaf.der().clone(),
        key: PrivatePkcs8KeyDer::from(leaf_key.serialize_der()),
    }
}

fn server(
    pki: &Pki,
    groups: Vec<&'static dyn rustls::crypto::SupportedKxGroup>,
) -> Arc<ServerConfig> {
    let mut provider = rustls::crypto::default_fips_provider();
    provider.kx_groups = groups;
    Arc::new(
        ServerConfig::builder_with_provider(Arc::new(provider))
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_no_client_auth()
            .with_single_cert(
                vec![pki.leaf.clone()],
                PrivateKeyDer::Pkcs8(pki.key.clone_key()),
            )
            .unwrap(),
    )
}

/// Drives one handshake in memory; `Ok` with the negotiated group, `Err` with the
/// first side's error.
fn handshake(client: Arc<ClientConfig>, server: Arc<ServerConfig>) -> Result<NamedGroup, String> {
    let name = ServerName::try_from("router.test").unwrap();
    let mut c = ClientConnection::new(client, name).map_err(|e| e.to_string())?;
    let mut s = ServerConnection::new(server).map_err(|e| e.to_string())?;
    for _ in 0..20 {
        if !c.is_handshaking() && !s.is_handshaking() {
            break;
        }
        let mut buf = Vec::new();
        while c.wants_write() {
            c.write_tls(&mut buf).map_err(|e| e.to_string())?;
        }
        let mut rd = &buf[..];
        while !rd.is_empty() {
            s.read_tls(&mut rd).map_err(|e| e.to_string())?;
        }
        s.process_new_packets()
            .map_err(|e| format!("server: {e}"))?;
        let mut buf = Vec::new();
        while s.wants_write() {
            s.write_tls(&mut buf).map_err(|e| e.to_string())?;
        }
        let mut rd = &buf[..];
        while !rd.is_empty() {
            c.read_tls(&mut rd).map_err(|e| e.to_string())?;
        }
        c.process_new_packets()
            .map_err(|e| format!("client: {e}"))?;
    }
    if c.is_handshaking() {
        return Err("handshake did not finish".into());
    }
    c.negotiated_key_exchange_group()
        .map(|g| g.name())
        .ok_or_else(|| "no key exchange group".into())
}

#[test]
fn the_fips_provider_offers_secp256r1mlkem768_alone() {
    let line = grant_keyd::install_fips_tls_provider()
        .expect("the first install succeeds")
        .expect("a fips build installs a provider");
    assert_eq!(
        line,
        "grant-keyd: TLS runs in the AWS-LC FIPS module, key exchange SecP256r1MLKEM768 only"
    );
    assert!(
        grant_keyd::install_fips_tls_provider().is_err(),
        "a second install is refused, so an earlier provider can never stay in place"
    );
    let default = rustls::crypto::CryptoProvider::get_default().expect("installed");
    assert!(default.fips());
    let groups: Vec<NamedGroup> = default.kx_groups.iter().map(|g| g.name()).collect();
    assert_eq!(groups, vec![NamedGroup::secp256r1MLKEM768]);

    // The client the way zenoh-link-tls builds it: from the process default.
    let pki = pki();
    let mut roots = RootCertStore::empty();
    roots.add(pki.ca.clone()).unwrap();
    let client = Arc::new(
        ClientConfig::builder()
            .with_root_certificates(roots)
            .with_no_client_auth(),
    );
    assert!(client.fips());

    let pq = handshake(
        client.clone(),
        server(&pki, vec![kx_group::SECP256R1MLKEM768]),
    );
    assert_eq!(pq, Ok(NamedGroup::secp256r1MLKEM768));

    let classical = handshake(client, server(&pki, vec![kx_group::SECP256R1]));
    assert!(
        classical.is_err(),
        "a P-256-only server must not be reached: {classical:?}"
    );

    // The verifier zenoh-link-tls builds for keyd: the FIPS
    // provider's signature algorithms, not ring's. ECDSA P-521 is in the FIPS
    // provider's list and not in ring's, so equality tells the two apart.
    let mut roots = RootCertStore::empty();
    roots.add(pki.ca.clone()).unwrap();
    let verifier = Arc::new(
        zenoh_link_tls::AnyServerNameVerifier::new(roots).expect("the FIPS provider is installed"),
    );
    let fips_schemes = default
        .signature_verification_algorithms
        .supported_schemes();
    assert_eq!(verifier.supported_verify_schemes(), fips_schemes);
    assert!(fips_schemes.contains(&rustls::SignatureScheme::ECDSA_NISTP521_SHA512));
    assert!(!rustls::crypto::ring::default_provider()
        .signature_verification_algorithms
        .supported_schemes()
        .contains(&rustls::SignatureScheme::ECDSA_NISTP521_SHA512));
    let any_name = Arc::new(
        ClientConfig::builder()
            .dangerous()
            .with_custom_certificate_verifier(verifier)
            .with_no_client_auth(),
    );
    assert_eq!(
        handshake(
            any_name.clone(),
            server(&pki, vec![kx_group::SECP256R1MLKEM768])
        ),
        Ok(NamedGroup::secp256r1MLKEM768)
    );
    assert!(handshake(any_name, server(&pki, vec![kx_group::SECP256R1])).is_err());
}
