//! FIPS-PQC verification gate for the zenoh-pqc-fips image. Every mode first
//! asserts that the AWS-LC FIPS module enters FIPS mode, that the router's
//! provider (the construction in patches/zenohd-fips-aws-lc-fips.patch)
//! offers SecP256r1MLKEM768 first, fips=true, and still accepts every group
//! rustls's FIPS provider accepts by default, and that the router's
//! provider with GOAT_ZENOH_KX_PQ_ONLY=true (ADR 1305 decision 5 step 3)
//! holds SecP256r1MLKEM768 alone. Three modes:
//!
//! - `fips-probe`: loopback suite. Router to router negotiates
//!   SecP256r1MLKEM768 with no HelloRetryRequest; an X25519MLKEM768-first
//!   client still gets X25519MLKEM768; the router's client against an
//!   unchanged router gets X25519MLKEM768 after one HelloRetryRequest; a
//!   classical ring client gets P-256. With step 3: router to router still
//!   negotiates SecP256r1MLKEM768; an X25519MLKEM768-first client and a
//!   classical client are refused; the router's client against an unchanged
//!   router is refused.
//! - `fips-probe --connect <host:port> <sni> <ca.pem> <client.pem> <client.key> [--pq-only]`:
//!   dials a live mutual-TLS router listener (the smoke-booted zenohd, or an
//!   edge's partner-facing listener) and checks ADR 1302 decision 10 parts 2
//!   and 3 and ADR 1305 decision 7: an approved handshake (TLS 1.3,
//!   TLS_AES_256_GCM_SHA384, P-256, client certificate) is accepted; a
//!   ChaCha20-only offer (TLS 1.3 and TLS 1.2), an X25519-only offer and a
//!   handshake with no client certificate are refused, each with the alert
//!   the router sent; a FIPS client offering SecP256r1MLKEM768 first ends on
//!   it, fips=true; an X25519MLKEM768-first client still ends on
//!   X25519MLKEM768. With `--pq-only`, against a router started with
//!   GOAT_ZENOH_KX_PQ_ONLY=true: the approved handshake is made on
//!   SecP256r1MLKEM768, and a P-256-only FIPS client and an
//!   X25519MLKEM768-first FIPS client that does not offer
//!   SecP256r1MLKEM768 are refused.
//! - `fips-probe --serve <port> <cert.pem> <key.pem> <ca.pem> <expect-client.pem> [--pq-only]`:
//!   serves one handshake accepting every FIPS group and requiring a client
//!   certificate that chains to <ca.pem>, so the group negotiated is the
//!   dialling client's first offer; the smoke points the booted zenohd's
//!   outbound `connect` endpoint here and the probe checks that it presented
//!   <expect-client.pem> (its `connect_certificate`) and negotiated
//!   SecP256r1MLKEM768, fips=true, with no HelloRetryRequest. Every run
//!   reports the groups the router offered; with `--pq-only` it must have
//!   offered SecP256r1MLKEM768 and nothing else.
//!
//! The two live modes print one line per check in the shared probe format
//! (`PASS  <part>: <what> (<evidence>)` or `FAIL  <part>: <what>`), then
//! `fips-probe <mode>: every part passed` or `... N part(s) failed`, and exit
//! 0 only when every part passed, 1 on a failed part, 2 on bad arguments.
//!
//! Every assertion is the empirical form of a claim in
//! docs/design/zenoh-pqc-tls.md §5 and docs/design/validated-encryption-every-hop.md
//! §7 (ADR 1305); a failure fails the image build or the smoke (fail-closed).

use std::io::{ErrorKind, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use rustls::crypto::aws_lc_rs::{cipher_suite, kx_group, ALL_KX_GROUPS};
use rustls::crypto::CryptoProvider;
use rustls::pki_types::pem::PemObject;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, ServerName};
use rustls::server::{ClientHello, ResolvesServerCert, WebPkiClientVerifier};
use rustls::sign::CertifiedKey;
use rustls::{
    ClientConfig, ClientConnection, HandshakeKind, RootCertStore, ServerConfig, ServerConnection,
};

/// The group ADR 1305 decision 1 requires on a hop that claims FIPS.
const P256_MLKEM: &str = "secp256r1MLKEM768";
/// The group today's routers and goat clients offer first; still accepted.
const X25519_MLKEM: &str = "X25519MLKEM768";

/// The data router's provider: the same construction as
/// `patches/zenohd-fips-aws-lc-fips.patch` — rustls's FIPS provider with
/// SecP256r1MLKEM768 put first. The router's TLS listener and its outbound
/// router-to-router client both build from it.
fn router_provider() -> CryptoProvider {
    let mut p = rustls::crypto::default_fips_provider();
    p.kx_groups.insert(0, kx_group::SECP256R1MLKEM768);
    p
}

/// The data router's provider with GOAT_ZENOH_KX_PQ_ONLY=true (ADR 1305
/// decision 5 step 3, the same construction as the patch): SecP256r1MLKEM768
/// is its only group, for the listener and the outbound client.
fn router_pq_only_provider() -> CryptoProvider {
    let mut p = rustls::crypto::default_fips_provider();
    p.kx_groups = vec![kx_group::SECP256R1MLKEM768];
    p
}

/// What a FIPS router or client offers without the change: rustls's FIPS
/// provider as shipped, X25519MLKEM768 first, no SecP256r1MLKEM768.
fn x25519_first_provider() -> CryptoProvider {
    rustls::crypto::default_fips_provider()
}

/// A server that accepts every FIPS group, so the group it negotiates is the
/// client's first offer. Used to read what a client offers first.
fn accept_all_fips_provider() -> CryptoProvider {
    let mut p = rustls::crypto::default_fips_provider();
    p.kx_groups = ALL_KX_GROUPS.iter().copied().filter(|g| g.fips()).collect();
    p
}

fn kx_names(provider: &CryptoProvider) -> Vec<String> {
    provider
        .kx_groups
        .iter()
        .map(|g| format!("{:?}(fips={})", g.name(), g.fips()))
        .collect()
}

/// What one handshake settled.
struct Negotiated {
    group: String,
    group_fips: bool,
    suite: String,
    kind: Option<HandshakeKind>,
}

impl Negotiated {
    fn line(&self) -> String {
        format!(
            "{} fips={} suite={} handshake={:?}",
            self.group, self.group_fips, self.suite, self.kind
        )
    }
}

fn negotiated(common: &rustls::CommonState) -> Negotiated {
    let g = common.negotiated_key_exchange_group();
    Negotiated {
        group: g.map_or_else(|| "none".to_string(), |g| format!("{:?}", g.name())),
        group_fips: g.is_some_and(|g| g.fips()),
        suite: common
            .negotiated_cipher_suite()
            .map_or_else(|| "none".to_string(), |s| format!("{:?}", s.suite())),
        kind: common.handshake_kind(),
    }
}

/// One line per check in the shared probe format; counts the failures.
#[derive(Default)]
struct Report {
    failed: usize,
}

impl Report {
    fn check(&mut self, ok: bool, part: &str, what: &str, evidence: &str) {
        if ok {
            println!("PASS  {part}: {what} ({evidence})");
        } else {
            self.failed += 1;
            println!("FAIL  {part}: {what} ({evidence})");
        }
    }

    fn finish(self, probe: &str) -> ! {
        if self.failed == 0 {
            println!("{probe}: every part passed");
            std::process::exit(0);
        }
        println!("{probe}: {} part(s) failed", self.failed);
        std::process::exit(1);
    }
}

/// The alert a refused handshake ended on, as the shared format writes it
/// (`alert handshake failure, 40`).
fn tls_error(e: &rustls::Error) -> String {
    match e {
        rustls::Error::AlertReceived(a) => {
            let name = format!("{a:?}");
            let mut words = String::new();
            for (i, c) in name.chars().enumerate() {
                if c.is_ascii_uppercase() && i > 0 {
                    words.push(' ');
                }
                words.push(c.to_ascii_lowercase());
            }
            format!("alert {words}, {}", u8::from(*a))
        }
        other => format!("{other}"),
    }
}

/// Dial `addr` and drive a client handshake, returning what it settled or
/// why it ended. A TLS 1.3 server that refuses the client's certificate
/// sends its alert after the client's Finished, so the client reads for two
/// seconds after its handshake ends: an alert there is a refusal, silence is
/// an accepted handshake (zenohd waits for the client's first frame).
fn attempt(cfg: ClientConfig, sni: &str, addr: &str) -> Result<Negotiated, String> {
    let server_name = ServerName::try_from(sni.to_string()).map_err(|e| format!("sni: {e}"))?;
    let mut conn = ClientConnection::new(Arc::new(cfg), server_name).map_err(|e| tls_error(&e))?;
    let mut sock = TcpStream::connect(addr).map_err(|e| format!("connect {addr}: {e}"))?;
    sock.set_read_timeout(Some(Duration::from_secs(10)))
        .map_err(|e| format!("socket: {e}"))?;
    while conn.is_handshaking() {
        if conn.wants_write() {
            conn.write_tls(&mut sock)
                .map_err(|e| format!("write: {e}"))?;
        }
        if conn.wants_read() {
            if conn.read_tls(&mut sock).map_err(|e| format!("read: {e}"))? == 0 {
                return Err("connection closed during the handshake".into());
            }
            conn.process_new_packets().map_err(|e| tls_error(&e))?;
        }
    }
    while conn.wants_write() {
        conn.write_tls(&mut sock)
            .map_err(|e| format!("write: {e}"))?;
    }
    sock.flush().map_err(|e| format!("flush: {e}"))?;
    sock.set_read_timeout(Some(Duration::from_secs(2)))
        .map_err(|e| format!("socket: {e}"))?;
    loop {
        match conn.read_tls(&mut sock) {
            Ok(0) => return Err("connection closed after the handshake, with no alert".into()),
            Ok(_) => {
                conn.process_new_packets().map_err(|e| tls_error(&e))?;
            }
            Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {
                return Ok(negotiated(&conn));
            }
            Err(e) => return Err(format!("read after the handshake: {e}")),
        }
    }
}

/// Drive a rustls client handshake over `sock`.
fn client_handshake(client_cfg: Arc<ClientConfig>, sni: &str, sock: &mut TcpStream) -> Negotiated {
    let server_name = ServerName::try_from(sni.to_string()).unwrap();
    let mut conn = ClientConnection::new(client_cfg, server_name).unwrap();
    while conn.is_handshaking() {
        if conn.wants_write() {
            conn.write_tls(sock).unwrap();
        }
        if conn.wants_read() {
            conn.read_tls(sock).unwrap();
            conn.process_new_packets().unwrap();
        }
    }
    while conn.wants_write() {
        conn.write_tls(sock).unwrap();
    }
    sock.flush().unwrap();
    negotiated(&conn)
}

/// Drive a rustls server handshake over `sock`.
fn server_handshake(server_cfg: Arc<ServerConfig>, sock: &mut TcpStream) -> Negotiated {
    let mut conn = ServerConnection::new(server_cfg).unwrap();
    while conn.is_handshaking() {
        if conn.wants_read() {
            conn.read_tls(sock).unwrap();
            conn.process_new_packets().unwrap();
        }
        if conn.wants_write() {
            conn.write_tls(sock).unwrap();
        }
    }
    while conn.wants_write() {
        conn.write_tls(sock).unwrap();
    }
    negotiated(&conn)
}

fn loopback(server_cfg: ServerConfig, client_cfg: ClientConfig) -> Negotiated {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = listener.local_addr().unwrap();
    let srv = std::thread::spawn(move || {
        let (mut sock, _) = listener.accept().unwrap();
        server_handshake(Arc::new(server_cfg), &mut sock);
    });
    let mut sock = TcpStream::connect(addr).unwrap();
    let n = client_handshake(Arc::new(client_cfg), "localhost", &mut sock);
    srv.join().unwrap();
    n
}

/// A loopback handshake that may be refused: the client's result, or the
/// error that ended it. The server's side ends with the client.
fn try_loopback(server_cfg: ServerConfig, client_cfg: ClientConfig) -> Result<Negotiated, String> {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = listener.local_addr().unwrap();
    let srv = std::thread::spawn(move || {
        let (mut sock, _) = listener.accept().unwrap();
        let mut conn = ServerConnection::new(Arc::new(server_cfg)).unwrap();
        // The server's error is the client's alert; it is read there.
        let _ = conn.complete_io(&mut sock);
    });
    let mut sock = TcpStream::connect(addr).unwrap();
    let server_name = ServerName::try_from("localhost").unwrap();
    let mut conn = ClientConnection::new(Arc::new(client_cfg), server_name).unwrap();
    let res = conn.complete_io(&mut sock);
    srv.join().unwrap();
    match res {
        Ok(_) => Ok(negotiated(&conn)),
        Err(e) => Err(e
            .get_ref()
            .and_then(|i| i.downcast_ref::<rustls::Error>())
            .map_or_else(|| format!("{e}"), tls_error)),
    }
}

fn server_config(
    provider: CryptoProvider,
    cert: &[CertificateDer<'static>],
    key: &PrivateKeyDer<'static>,
) -> ServerConfig {
    ServerConfig::builder_with_provider(Arc::new(provider))
        .with_protocol_versions(&[&rustls::version::TLS13])
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(cert.to_vec(), key.clone_key())
        .unwrap()
}

fn client_config(provider: CryptoProvider, roots: RootCertStore) -> ClientConfig {
    ClientConfig::builder_with_provider(Arc::new(provider))
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_root_certificates(roots)
        .with_no_client_auth()
}

fn certs_from_pem(path: &str) -> Vec<CertificateDer<'static>> {
    CertificateDer::pem_file_iter(path)
        .unwrap_or_else(|e| panic!("read {path}: {e}"))
        .map(|c| c.expect("parse cert pem"))
        .collect()
}

fn roots_from_pem(path: &str) -> RootCertStore {
    let pem = std::fs::read(path).expect("read ca pem");
    let mut roots = RootCertStore::empty();
    for cert in CertificateDer::pem_slice_iter(&pem) {
        roots.add(cert.expect("parse ca pem")).unwrap();
    }
    roots
}

fn main() {
    let args: Vec<String> = std::env::args().collect();

    // §5 claim: the module really enters FIPS mode (power-on self tests pass).
    aws_lc_rs::try_fips_mode().expect("AWS-LC FIPS module failed to enter FIPS mode");
    println!("OK try_fips_mode");

    // The module that entered FIPS mode is the certified one: its own version
    // string, read at run time, is the version CMVP certificates 5298 and 5314
    // name (module_version in ops/upstream/deps/aws-lc-fips.yaml).
    // SAFETY: awslc_version_string returns a pointer to a static, NUL-terminated
    // string inside the module.
    let module = unsafe {
        let p = aws_lc_fips_sys::awslc_version_string();
        assert!(!p.is_null(), "AWS-LC returned no version string");
        std::ffi::CStr::from_ptr(p).to_string_lossy().into_owned()
    };
    assert_eq!(module, "AWS-LC FIPS 3.1.0", "linked module version");
    println!("OK module {module}");

    // ADR 1305 decision 5 steps 1 and 2: SecP256r1MLKEM768 first, fips=true,
    // and every group accepted before still accepted.
    let router = router_provider();
    let names = kx_names(&router);
    println!("router provider kx_groups: {names:?}");
    assert_eq!(
        names.first().map(String::as_str),
        Some("secp256r1MLKEM768(fips=true)"),
        "SecP256r1MLKEM768 must be offered FIRST and marked fips=true"
    );
    for kept in kx_names(&x25519_first_provider()) {
        assert!(
            names.contains(&kept),
            "router provider must still accept {kept}"
        );
    }
    assert!(
        router.kx_groups.iter().all(|g| g.fips()),
        "every router group must be fips"
    );

    // ADR 1305 decision 5 step 3: SecP256r1MLKEM768 alone.
    let pq_only = kx_names(&router_pq_only_provider());
    println!("router provider kx_groups with GOAT_ZENOH_KX_PQ_ONLY=true: {pq_only:?}");
    assert_eq!(
        pq_only,
        ["secp256r1MLKEM768(fips=true)"],
        "the step 3 provider must hold SecP256r1MLKEM768 alone, fips=true"
    );

    // An optional last argument `--pq-only` checks a router started with
    // GOAT_ZENOH_KX_PQ_ONLY=true.
    let pq = args.len() == 8 && args[7] == "--pq-only";
    let live = args.len() == 7 || pq;
    match args.get(1).map(String::as_str) {
        Some("--connect") if live => connect(&args[2], &args[3], &args[4], &args[5], &args[6], pq),
        Some("--serve") if live => serve(&args[2], &args[3], &args[4], &args[5], &args[6], pq),
        Some(_) => {
            eprintln!("usage: fips-probe [--connect <host:port> <sni> <ca.pem> <client.pem> <client.key> [--pq-only] | --serve <port> <cert.pem> <key.pem> <ca.pem> <expect-client.pem> [--pq-only]]");
            std::process::exit(2);
        }
        None => loopback_suite(),
    }
}

/// A client with the given provider, TLS versions and, if any, a client
/// certificate.
fn probe_client(
    provider: CryptoProvider,
    versions: &[&'static rustls::SupportedProtocolVersion],
    roots: &RootCertStore,
    identity: Option<(&[CertificateDer<'static>], &PrivateKeyDer<'static>)>,
) -> ClientConfig {
    let b = ClientConfig::builder_with_provider(Arc::new(provider))
        .with_protocol_versions(versions)
        .expect("protocol versions")
        .with_root_certificates(roots.clone());
    match identity {
        Some((certs, key)) => b
            .with_client_auth_cert(certs.to_vec(), key.clone_key())
            .expect("client certificate"),
        None => b.with_no_client_auth(),
    }
}

/// Live mode, hops 4 and 6 (program to router, partner to edge router):
/// dial a running mutual-TLS router listener with each client of ADR 1302
/// decision 10 and ADR 1305 decision 7. `pq_only`: the router was started
/// with GOAT_ZENOH_KX_PQ_ONLY=true (ADR 1305 decision 5 step 3).
fn connect(
    addr: &str,
    sni: &str,
    ca: &str,
    client_pem: &str,
    client_key: &str,
    pq_only: bool,
) -> ! {
    let roots = roots_from_pem(ca);
    let certs = certs_from_pem(client_pem);
    let key = PrivateKeyDer::from_pem_file(client_key).expect("read client key pem");
    let id = Some((certs.as_slice(), &key));
    let tls13: &[&'static rustls::SupportedProtocolVersion] = &[&rustls::version::TLS13];
    let mut r = Report::default();

    // approved: the approved handshake, in the module, mutual. Classical
    // P-256 while the router accepts it; SecP256r1MLKEM768 at step 3.
    let (approved_group, approved_kx, approved_what) = if pq_only {
        (
            P256_MLKEM,
            kx_group::SECP256R1MLKEM768,
            "TLS 1.3, TLS_AES_256_GCM_SHA384, SecP256r1MLKEM768, client certificate, server certificate verified",
        )
    } else {
        (
            "secp256r1",
            kx_group::SECP256R1,
            "TLS 1.3, TLS_AES_256_GCM_SHA384, P-256, client certificate, server certificate verified",
        )
    };
    let mut p = rustls::crypto::default_fips_provider();
    p.kx_groups = vec![approved_kx];
    p.cipher_suites = vec![cipher_suite::TLS13_AES_256_GCM_SHA384];
    let cfg = probe_client(p, tls13, &roots, id);
    assert!(cfg.fips(), "the approved client config must be fips");
    match attempt(cfg, sni, addr) {
        Ok(n) => r.check(
            n.group == approved_group && n.suite == "TLS13_AES_256_GCM_SHA384",
            "approved",
            approved_what,
            &n.line(),
        ),
        Err(e) => r.check(false, "approved", approved_what, &e),
    }

    // refused: offers the router must turn away. The clients are ring's, not
    // the module's: a FIPS configuration cannot offer these at all.
    let ring = rustls::crypto::ring::default_provider;
    let mut chacha13 = ring();
    chacha13.cipher_suites =
        vec![rustls::crypto::ring::cipher_suite::TLS13_CHACHA20_POLY1305_SHA256];
    let mut chacha12 = ring();
    chacha12.cipher_suites =
        vec![rustls::crypto::ring::cipher_suite::TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256];
    let mut x25519 = ring();
    x25519.kx_groups = vec![rustls::crypto::ring::kx_group::X25519];
    let mut refusals = vec![
        (
            "TLS 1.3 ChaCha20 only",
            probe_client(chacha13, tls13, &roots, id),
        ),
        (
            "TLS 1.2 ChaCha20 only",
            probe_client(chacha12, &[&rustls::version::TLS12], &roots, id),
        ),
        ("X25519 only", probe_client(x25519, tls13, &roots, id)),
        (
            "no client certificate",
            probe_client(router_provider(), tls13, &roots, None),
        ),
    ];
    if pq_only {
        // Step 3: FIPS clients that do not offer SecP256r1MLKEM768. Both are
        // approved configurations; the router refuses them for the group.
        let mut p256 = rustls::crypto::default_fips_provider();
        p256.kx_groups = vec![kx_group::SECP256R1];
        refusals.push((
            "P-256 only, a FIPS client (step 3)",
            probe_client(p256, tls13, &roots, id),
        ));
        refusals.push((
            "X25519MLKEM768 first with no SecP256r1MLKEM768, a FIPS client (step 3)",
            probe_client(x25519_first_provider(), tls13, &roots, id),
        ));
    }
    for (what, cfg) in refusals {
        match attempt(cfg, sni, addr) {
            Ok(n) => r.check(false, "refused", what, &format!("accepted: {}", n.line())),
            Err(e) => r.check(e.starts_with("alert "), "refused", what, &e),
        }
    }

    // group: SecP256r1MLKEM768 from a FIPS client offering it first.
    let cfg = probe_client(router_provider(), tls13, &roots, id);
    assert!(cfg.fips(), "the group client config must be fips");
    match attempt(cfg, sni, addr) {
        Ok(n) => r.check(
            n.group == P256_MLKEM && n.group_fips,
            "group",
            "a FIPS client offering SecP256r1MLKEM768 first ends on it",
            &n.line(),
        ),
        Err(e) => r.check(
            false,
            "group",
            "a FIPS client offering SecP256r1MLKEM768 first ends on it",
            &e,
        ),
    }
    // Until step 3 is switched on, a client offering X25519MLKEM768 first
    // (today's clients) is still accepted.
    if !pq_only {
        let cfg = probe_client(x25519_first_provider(), tls13, &roots, id);
        match attempt(cfg, sni, addr) {
            Ok(n) => r.check(
                n.group == X25519_MLKEM,
                "group",
                "a client offering X25519MLKEM768 first still ends on it (step 3 off)",
                &n.line(),
            ),
            Err(e) => r.check(
                false,
                "group",
                "a client offering X25519MLKEM768 first still ends on it",
                &e,
            ),
        }
    }

    r.finish("fips-probe --connect")
}

/// Live mode, hop 5 (router to router): serve one mutual-TLS handshake on
/// `port` with every FIPS group accepted, so the negotiated group is the
/// dialling client's first offer. The smoke points the booted router's
/// outbound `connect` endpoint here: the router must present
/// `expect_client_pem` (its `connect_certificate`, chaining to `ca`) and
/// offer SecP256r1MLKEM768 first, with no HelloRetryRequest. `pq_only`: the
/// router was started with GOAT_ZENOH_KX_PQ_ONLY=true and must offer
/// SecP256r1MLKEM768 and no other group.
fn serve(
    port: &str,
    chain_path: &str,
    key_pem: &str,
    ca: &str,
    expect_client_pem: &str,
    pq_only: bool,
) -> ! {
    let certs = certs_from_pem(chain_path);
    let key = PrivateKeyDer::from_pem_file(key_pem).expect("read key pem");
    let expected = certs_from_pem(expect_client_pem);
    let provider = Arc::new(accept_all_fips_provider());
    let verifier =
        WebPkiClientVerifier::builder_with_provider(Arc::new(roots_from_pem(ca)), provider.clone())
            .build()
            .expect("client verifier");
    let groups = Arc::new(OfferedGroups {
        key: Arc::new(CertifiedKey::from_der(certs, key, &provider).expect("server certificate")),
        offered: Mutex::new(Vec::new()),
    });
    let cfg = ServerConfig::builder_with_provider(provider)
        .with_protocol_versions(&[&rustls::version::TLS13])
        .unwrap()
        .with_client_cert_verifier(verifier)
        .with_cert_resolver(groups.clone());
    assert!(cfg.fips(), "server config must be fips");

    let listener = TcpListener::bind(format!("0.0.0.0:{port}")).expect("bind");
    println!("serving one handshake on :{port}");
    std::thread::spawn(|| {
        std::thread::sleep(Duration::from_secs(60));
        println!("FAIL  approved: the dialling router made no handshake within 60 s");
        println!("fips-probe --serve: 1 part(s) failed");
        std::process::exit(1);
    });
    let (mut sock, peer) = listener.accept().expect("accept");
    let mut conn = ServerConnection::new(Arc::new(cfg)).unwrap();
    let mut r = Report::default();
    let mut ended = None;
    while conn.is_handshaking() && ended.is_none() {
        if conn.wants_read() {
            match conn.read_tls(&mut sock) {
                Ok(0) => ended = Some("connection closed during the handshake".to_string()),
                Ok(_) => {
                    if let Err(e) = conn.process_new_packets() {
                        ended = Some(tls_error(&e));
                    }
                }
                Err(e) => ended = Some(format!("read: {e}")),
            }
        }
        while conn.wants_write() {
            if let Err(e) = conn.write_tls(&mut sock) {
                ended = Some(format!("write: {e}"));
                break;
            }
        }
    }
    if let Some(e) = ended {
        r.check(
            false,
            "approved",
            &format!("mutual handshake with the dialling router {peer}"),
            &e,
        );
        r.finish("fips-probe --serve");
    }
    let n = negotiated(&conn);
    let presented = conn
        .peer_certificates()
        .map(<[_]>::to_vec)
        .unwrap_or_default();
    r.check(
        !presented.is_empty() && presented.first() == expected.first(),
        "approved",
        "the dialling router presents its connect_certificate, verified against the CA",
        &format!(
            "{} certificate(s) from {peer}; {}",
            presented.len(),
            n.line()
        ),
    );
    let offered = groups.offered.lock().unwrap().clone();
    r.check(
        n.group == P256_MLKEM && n.group_fips && n.kind == Some(HandshakeKind::Full),
        "group",
        "the dialling router offers SecP256r1MLKEM768 first, no HelloRetryRequest",
        &format!("{}; offered {offered:?}", n.line()),
    );
    if pq_only {
        r.check(
            offered == [P256_MLKEM],
            "group",
            "the dialling router offers SecP256r1MLKEM768 and no other group (step 3)",
            &format!("offered {offered:?}"),
        );
    }
    r.finish("fips-probe --serve")
}

/// Answers every handshake with one certificate and records the groups the
/// client offered (its supported_groups), which a negotiated group alone
/// does not show.
#[derive(Debug)]
struct OfferedGroups {
    key: Arc<CertifiedKey>,
    offered: Mutex<Vec<String>>,
}

impl ResolvesServerCert for OfferedGroups {
    fn resolve(&self, hello: ClientHello<'_>) -> Option<Arc<CertifiedKey>> {
        *self.offered.lock().unwrap() = hello
            .named_groups()
            .unwrap_or_default()
            .iter()
            .map(|g| format!("{g:?}"))
            .collect();
        Some(self.key.clone())
    }
}

/// Loopback suite: the router provider against each client the fleet holds
/// during the rollout. Self-signed P-256, the same curve as the goat CA chain.
fn loopback_suite() {
    let ck = rcgen::generate_simple_self_signed(vec!["localhost".into()]).unwrap();
    let cert = vec![CertificateDer::from(ck.cert.der().to_vec())];
    let key = PrivateKeyDer::try_from(ck.key_pair.serialize_der()).unwrap();
    let mut roots = RootCertStore::empty();
    roots.add(cert[0].clone()).unwrap();

    // Router to router, both on the new provider.
    let s = server_config(router_provider(), &cert, &key);
    let c = client_config(router_provider(), roots.clone());
    assert!(s.fips() && c.fips(), "configs must be fips");
    let n = loopback(s, c);
    println!("FIPS<->FIPS negotiated: {}", n.line());
    assert_eq!(n.group, P256_MLKEM);
    assert!(n.group_fips);
    assert_eq!(n.kind, Some(HandshakeKind::Full));

    // A client offering X25519MLKEM768 first (today's routers and clients)
    // against the new router: still accepted.
    let n = loopback(
        server_config(router_provider(), &cert, &key),
        client_config(x25519_first_provider(), roots.clone()),
    );
    println!(
        "X25519MLKEM768-first client<->router negotiated: {}",
        n.line()
    );
    assert_eq!(n.group, X25519_MLKEM);

    // The new router's outbound client against a router without the change:
    // connects on X25519MLKEM768 after one HelloRetryRequest.
    let n = loopback(
        server_config(x25519_first_provider(), &cert, &key),
        client_config(router_provider(), roots.clone()),
    );
    println!("router client<->unchanged router negotiated: {}", n.line());
    assert_eq!(n.group, X25519_MLKEM);
    assert_eq!(n.kind, Some(HandshakeKind::FullWithHelloRetryRequest));

    // Classical ring client (no hybrid group) against the router: P-256.
    let n = loopback(
        server_config(router_provider(), &cert, &key),
        client_config(rustls::crypto::ring::default_provider(), roots.clone()),
    );
    println!("ring-client<->router negotiated: {}", n.line());
    assert_eq!(
        n.group, "secp256r1",
        "classical client must negotiate P-256"
    );

    // Step 3 (GOAT_ZENOH_KX_PQ_ONLY=true). Router to router, both at step 3,
    // and a step 3 router against a step 2 client: SecP256r1MLKEM768.
    for (what, client) in [
        ("step 3 router<->step 3 router", router_pq_only_provider()),
        ("step 2 router client<->step 3 router", router_provider()),
    ] {
        let s = server_config(router_pq_only_provider(), &cert, &key);
        let c = client_config(client, roots.clone());
        assert!(s.fips() && c.fips(), "configs must be fips");
        let n = loopback(s, c);
        println!("{what} negotiated: {}", n.line());
        assert_eq!(n.group, P256_MLKEM);
        assert_eq!(n.kind, Some(HandshakeKind::Full));
    }
    // Refused at step 3: clients that do not offer SecP256r1MLKEM768, and the
    // step 3 client against a router that does not accept it.
    let refused = [
        (
            "X25519MLKEM768-first client->step 3 router",
            server_config(router_pq_only_provider(), &cert, &key),
            client_config(x25519_first_provider(), roots.clone()),
        ),
        (
            "ring-client->step 3 router",
            server_config(router_pq_only_provider(), &cert, &key),
            client_config(rustls::crypto::ring::default_provider(), roots.clone()),
        ),
        (
            "step 3 router client->unchanged router",
            server_config(x25519_first_provider(), &cert, &key),
            client_config(router_pq_only_provider(), roots.clone()),
        ),
    ];
    for (what, s, c) in refused {
        match try_loopback(s, c) {
            Ok(n) => panic!("{what}: step 3 must refuse, negotiated {}", n.line()),
            Err(e) => println!("{what} refused: {e}"),
        }
    }

    println!("fips-probe: loopback {P256_MLKEM} fips=true router<->router; X25519MLKEM768 and P-256 clients still accepted; step 3 accepts {P256_MLKEM} alone");
}
