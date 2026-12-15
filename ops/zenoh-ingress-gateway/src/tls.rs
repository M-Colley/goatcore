//! The key-exchange groups the gateway offers on its links to our core router
//! and to the partner's router: SecP256r1MLKEM768 first, X25519MLKEM768
//! second, then the aws-lc-rs provider's classical defaults (ADR 1305 decision
//! 5 step 2). The vendored zenoh-link-tls installs the ring provider, which
//! offers classical groups only, but ignores the error when a provider is
//! already installed, and builds every client and server configuration from
//! the installed one. So `main` installs this provider before `gateway::run`
//! opens either session, and zenoh's TLS links use it.

use anyhow::{bail, Result};
use rustls::crypto::{aws_lc_rs, CryptoProvider};

/// The provider the router links use: aws-lc-rs, SecP256r1MLKEM768 first,
/// X25519MLKEM768 second, then X25519, secp256r1 and secp384r1. Every group
/// is placed explicitly, because a TLS 1.3 server picks the first group in the
/// client's order that it supports and the provider's default order differs
/// between rustls releases: a classical router negotiates X25519.
pub fn router_link_provider() -> CryptoProvider {
    use aws_lc_rs::kx_group;
    let mut provider = aws_lc_rs::default_provider();
    provider.kx_groups = vec![
        kx_group::SECP256R1MLKEM768,
        kx_group::X25519MLKEM768,
        kx_group::X25519,
        kx_group::SECP256R1,
        kx_group::SECP384R1,
    ];
    provider
}

/// Installs [`router_link_provider`] as the process's default. Refused when
/// another provider was installed first, since zenoh's links would then
/// offer that provider's groups.
pub fn install_router_link_provider() -> Result<()> {
    if router_link_provider().install_default().is_ok() {
        return Ok(());
    }
    let first = CryptoProvider::get_default()
        .and_then(|p| p.kx_groups.first())
        .map(|g| g.name());
    if first == Some(aws_lc_rs::kx_group::SECP256R1MLKEM768.name()) {
        return Ok(());
    }
    bail!(
        "another TLS provider was installed before the gateway's (its first key-exchange group is {first:?}); the router links would not offer SecP256r1MLKEM768 first"
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use rustls::crypto::aws_lc_rs::kx_group;

    fn group_names(p: &CryptoProvider) -> Vec<String> {
        p.kx_groups
            .iter()
            .map(|g| format!("{:?}", g.name()))
            .collect()
    }

    #[test]
    fn the_router_links_offer_secp256r1mlkem768_first_and_keep_the_defaults() {
        let names = group_names(&router_link_provider());
        assert_eq!(names[..2], ["secp256r1MLKEM768", "X25519MLKEM768"]);
        assert_eq!(
            names.iter().filter(|n| *n == "secp256r1MLKEM768").count(),
            1
        );
        for kept in group_names(&aws_lc_rs::default_provider()) {
            assert!(names.contains(&kept), "{kept} must still be offered");
        }
    }

    /// One in-memory TLS 1.3 handshake in which the server requires a client
    /// certificate, as the router's listener does; returns the negotiated
    /// group and whether the server sent a HelloRetryRequest.
    fn handshake(client: CryptoProvider, server: CryptoProvider) -> (String, bool) {
        use rustls::pki_types::{CertificateDer, PrivateKeyDer};
        use std::sync::Arc;
        let sk = rcgen::generate_simple_self_signed(vec!["localhost".into()]).unwrap();
        let ck = rcgen::generate_simple_self_signed(vec!["zenoh-ingress-gateway".into()]).unwrap();
        let der =
            |c: &rcgen::CertifiedKey<rcgen::KeyPair>| CertificateDer::from(c.cert.der().to_vec());
        let key = |c: &rcgen::CertifiedKey<rcgen::KeyPair>| {
            PrivateKeyDer::try_from(c.signing_key.serialize_der()).unwrap()
        };
        let mut server_roots = rustls::RootCertStore::empty();
        server_roots.add(der(&ck)).unwrap();
        let mut client_roots = rustls::RootCertStore::empty();
        client_roots.add(der(&sk)).unwrap();
        let server = Arc::new(server);
        let verifier = rustls::server::WebPkiClientVerifier::builder_with_provider(
            Arc::new(server_roots),
            server.clone(),
        )
        .build()
        .unwrap();
        let scfg = rustls::ServerConfig::builder_with_provider(server)
            .with_protocol_versions(&[&rustls::version::TLS13])
            .unwrap()
            .with_client_cert_verifier(verifier)
            .with_single_cert(vec![der(&sk)], key(&sk))
            .unwrap();
        let ccfg = rustls::ClientConfig::builder_with_provider(Arc::new(client))
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_root_certificates(client_roots)
            .with_client_auth_cert(vec![der(&ck)], key(&ck))
            .unwrap();
        let mut c =
            rustls::ClientConnection::new(Arc::new(ccfg), "localhost".try_into().unwrap()).unwrap();
        let mut s = rustls::ServerConnection::new(Arc::new(scfg)).unwrap();
        while c.is_handshaking() || s.is_handshaking() {
            let mut buf = Vec::new();
            while c.wants_write() {
                c.write_tls(&mut buf).unwrap();
            }
            if !buf.is_empty() {
                s.read_tls(&mut buf.as_slice()).unwrap();
                s.process_new_packets().unwrap();
            }
            let mut buf = Vec::new();
            while s.wants_write() {
                s.write_tls(&mut buf).unwrap();
            }
            if !buf.is_empty() {
                c.read_tls(&mut buf.as_slice()).unwrap();
                c.process_new_packets().unwrap();
            }
        }
        assert!(s.peer_certificates().is_some_and(|c| !c.is_empty()));
        let group = format!("{:?}", c.negotiated_key_exchange_group().unwrap().name());
        let hrr = c.handshake_kind() == Some(rustls::HandshakeKind::FullWithHelloRetryRequest);
        (group, hrr)
    }

    #[test]
    fn the_router_links_reach_every_router_kind() {
        let ours = router_link_provider;

        // The FIPS router image: SecP256r1MLKEM768 first, then its other
        // groups (ops/zenoh/pqc-image/patches/zenohd-fips-aws-lc-fips.patch).
        let mut fips = aws_lc_rs::default_provider();
        fips.kx_groups = vec![
            kx_group::SECP256R1MLKEM768,
            kx_group::X25519MLKEM768,
            kx_group::SECP256R1,
            kx_group::SECP384R1,
        ];
        assert_eq!(handshake(ours(), fips), ("secp256r1MLKEM768".into(), false));

        // The FIPS router with GOAT_ZENOH_KX_PQ_ONLY (step 3): that group alone.
        let mut pq_only = aws_lc_rs::default_provider();
        pq_only.kx_groups = vec![kx_group::SECP256R1MLKEM768];
        assert_eq!(
            handshake(ours(), pq_only),
            ("secp256r1MLKEM768".into(), false)
        );

        // The non-FIPS router image: X25519MLKEM768 first, SecP256r1MLKEM768
        // next. The server takes the first group in the client's order that it
        // supports.
        let mut non_fips = aws_lc_rs::default_provider();
        non_fips.kx_groups = vec![
            kx_group::X25519MLKEM768,
            kx_group::SECP256R1MLKEM768,
            kx_group::X25519,
            kx_group::SECP256R1,
            kx_group::SECP384R1,
        ];
        assert_eq!(
            handshake(ours(), non_fips),
            ("secp256r1MLKEM768".into(), false)
        );

        // A router image without SecP256r1MLKEM768: X25519MLKEM768 after one
        // HelloRetryRequest.
        let mut before = aws_lc_rs::default_provider();
        before.kx_groups = vec![
            kx_group::X25519MLKEM768,
            kx_group::X25519,
            kx_group::SECP256R1,
            kx_group::SECP384R1,
        ];
        assert_eq!(handshake(ours(), before), ("X25519MLKEM768".into(), true));

        // A classical router (upstream zenoh on ring): X25519 after one
        // HelloRetryRequest.
        let mut classical = aws_lc_rs::default_provider();
        classical.kx_groups = vec![kx_group::X25519, kx_group::SECP256R1, kx_group::SECP384R1];
        assert_eq!(handshake(ours(), classical), ("X25519".into(), true));
    }

    /// Run alone in a fresh process by the test below: the process default
    /// is the process's first install, so it cannot share one with tests that
    /// open a zenoh session.
    #[test]
    #[ignore = "run in its own process by installed_first_the_provider_outlasts_zenohs_ring_install"]
    #[allow(deprecated)] // zenoh-link-tls still installs ring; this test reproduces it
    fn installed_alone() {
        if std::env::var_os("GATEWAY_TLS_INSTALL_CHILD").is_none() {
            return;
        }
        install_router_link_provider().unwrap();
        // What the vendored zenoh-link-tls does on every TLS link.
        assert!(rustls::crypto::ring::default_provider()
            .install_default()
            .is_err());
        let names = group_names(CryptoProvider::get_default().unwrap());
        assert_eq!(names.first().map(String::as_str), Some("secp256r1MLKEM768"));
        install_router_link_provider().unwrap();
    }

    #[test]
    fn installed_first_the_provider_outlasts_zenohs_ring_install() {
        let out = std::process::Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "tls::tests::installed_alone",
                "--ignored",
                "--nocapture",
            ])
            .env("GATEWAY_TLS_INSTALL_CHILD", "1")
            .output()
            .unwrap();
        let text = String::from_utf8_lossy(&out.stdout);
        assert!(
            out.status.success(),
            "{text}{}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(text.contains("1 passed"), "{text}");
    }

    /// The other order: ring installed first (as zenoh does when a session
    /// opens before `main` installs ours) is refused, not run classical.
    #[test]
    #[ignore = "run in its own process by installed_second_the_install_is_refused"]
    #[allow(deprecated)] // zenoh-link-tls still installs ring; this test reproduces it
    fn ring_first() {
        if std::env::var_os("GATEWAY_TLS_INSTALL_CHILD").is_none() {
            return;
        }
        rustls::crypto::ring::default_provider()
            .install_default()
            .unwrap();
        let e = install_router_link_provider().unwrap_err().to_string();
        assert!(e.contains("SecP256r1MLKEM768"), "{e}");
    }

    #[test]
    fn installed_second_the_install_is_refused() {
        let out = std::process::Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "tls::tests::ring_first",
                "--ignored",
                "--nocapture",
            ])
            .env("GATEWAY_TLS_INSTALL_CHILD", "1")
            .output()
            .unwrap();
        let text = String::from_utf8_lossy(&out.stdout);
        assert!(
            out.status.success(),
            "{text}{}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(text.contains("1 passed"), "{text}");
    }
}
