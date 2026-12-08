//! FIPS-PQC verification gate for the zenoh-pqc-fips image. Every mode first
//! asserts that the AWS-LC FIPS module enters FIPS mode and that the router's
//! provider (the construction in patches/zenohd-fips-aws-lc-fips.patch)
//! offers SecP256r1MLKEM768 first, fips=true, and still accepts every group
//! rustls's FIPS provider accepts by default. Three modes:
//!
//! - `fips-probe`: loopback suite. Router to router negotiates
//!   SecP256r1MLKEM768 with no HelloRetryRequest; an X25519MLKEM768-first
//!   client still gets X25519MLKEM768; the router's client against an
//!   unchanged router gets X25519MLKEM768 after one HelloRetryRequest; a
//!   classical ring client gets P-256.
//! - `fips-probe --connect <host:port> <sni> <ca.pem>`: dials a live router
//!   listener (the smoke-booted zenohd) as a FIPS client offering
//!   SecP256r1MLKEM768 first and asserts it negotiates, fips=true; then
//!   asserts an X25519MLKEM768-first client still gets X25519MLKEM768.
//! - `fips-probe --serve <port> <cert.pem> <key.pem>`: serves one handshake
//!   accepting every FIPS group, so the group negotiated is the dialling
//!   client's first offer; the smoke points the booted zenohd's outbound
//!   `connect` endpoint here and the probe asserts SecP256r1MLKEM768,
//!   fips=true, with no HelloRetryRequest.
//!
//! Every assertion is the empirical form of a claim in
//! docs/design/zenoh-pqc-tls.md §5 and docs/design/validated-encryption-every-hop.md
//! §7 (ADR 1305); a failure fails the image build or the smoke (fail-closed).

use std::io::Write;
use std::net::{TcpListener, TcpStream};
use std::sync::Arc;
use std::time::Duration;

use rustls::crypto::aws_lc_rs::{kx_group, ALL_KX_GROUPS};
use rustls::crypto::CryptoProvider;
use rustls::pki_types::pem::PemObject;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, ServerName};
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
    kind: Option<HandshakeKind>,
}

impl Negotiated {
    fn line(&self) -> String {
        format!(
            "{} fips={} handshake={:?}",
            self.group, self.group_fips, self.kind
        )
    }
}

fn negotiated(common: &rustls::CommonState) -> Negotiated {
    let g = common.negotiated_key_exchange_group();
    Negotiated {
        group: g.map_or_else(|| "none".to_string(), |g| format!("{:?}", g.name())),
        group_fips: g.is_some_and(|g| g.fips()),
        kind: common.handshake_kind(),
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

    match args.get(1).map(String::as_str) {
        Some("--connect") if args.len() >= 4 => {
            connect(&args[2], &args[3], args.get(4).map(String::as_str))
        }
        Some("--serve") if args.len() >= 5 => serve(&args[2], &args[3], &args[4]),
        Some(other) => panic!("unknown mode {other}; see Cargo.toml for the modes"),
        None => loopback_suite(),
    }
}

/// Live mode, hop 4 (program to router): dial a running router's TLS
/// listener as a FIPS-mode client offering SecP256r1MLKEM768 first, then as
/// one offering X25519MLKEM768 first (today's clients, still accepted).
fn connect(addr: &str, sni: &str, ca: Option<&str>) {
    let roots = ca.map_or_else(RootCertStore::empty, roots_from_pem);

    let cfg = client_config(router_provider(), roots.clone());
    assert!(cfg.fips(), "client config must be fips");
    let mut sock = TcpStream::connect(addr).expect("connect");
    let n = client_handshake(Arc::new(cfg), sni, &mut sock);
    println!(
        "negotiated against {addr} (SecP256r1MLKEM768-first client): {}",
        n.line()
    );
    assert_eq!(
        n.group, P256_MLKEM,
        "the router must accept SecP256r1MLKEM768"
    );
    assert!(n.group_fips, "the negotiated group must be fips");

    let old = client_config(x25519_first_provider(), roots);
    let mut sock = TcpStream::connect(addr).expect("connect");
    let o = client_handshake(Arc::new(old), sni, &mut sock);
    println!(
        "negotiated against {addr} (X25519MLKEM768-first client): {}",
        o.line()
    );
    assert_eq!(
        o.group, X25519_MLKEM,
        "the router must still accept X25519MLKEM768"
    );

    println!("fips-probe: router {addr} accepts {P256_MLKEM} fips=true from a FIPS client offering it first; X25519MLKEM768 still accepted");
}

/// Live mode, hop 5 (router to router): serve one TLS handshake on `port`
/// with every FIPS group accepted, so the negotiated group is the dialling
/// client's first offer, and assert it is SecP256r1MLKEM768 with no
/// HelloRetryRequest (the client sent its key share for it first). The smoke
/// points the booted router's outbound `connect` endpoint here.
fn serve(port: &str, cert_pem: &str, key_pem: &str) {
    let certs: Vec<CertificateDer<'static>> = CertificateDer::pem_file_iter(cert_pem)
        .expect("read cert pem")
        .map(|c| c.expect("parse cert pem"))
        .collect();
    let key = PrivateKeyDer::from_pem_file(key_pem).expect("read key pem");
    let cfg = server_config(accept_all_fips_provider(), &certs, &key);
    assert!(cfg.fips(), "server config must be fips");

    let listener = TcpListener::bind(format!("0.0.0.0:{port}")).expect("bind");
    println!("serving one handshake on :{port}");
    std::thread::spawn(|| {
        std::thread::sleep(Duration::from_secs(60));
        eprintln!("fips-probe: no client handshake within 60 s");
        std::process::exit(2);
    });
    let (mut sock, peer) = listener.accept().expect("accept");
    let n = server_handshake(Arc::new(cfg), &mut sock);
    println!("negotiated with client {peer}: {}", n.line());
    assert_eq!(
        n.group, P256_MLKEM,
        "the dialling router must offer SecP256r1MLKEM768 first"
    );
    assert!(n.group_fips, "the negotiated group must be fips");
    assert_eq!(
        n.kind,
        Some(HandshakeKind::Full),
        "the client's first key share must be SecP256r1MLKEM768"
    );
    println!("fips-probe: outbound client {peer} offers {P256_MLKEM} first; negotiated fips=true, no HelloRetryRequest");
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
        client_config(rustls::crypto::ring::default_provider(), roots),
    );
    println!("ring-client<->router negotiated: {}", n.line());
    assert_eq!(
        n.group, "secp256r1",
        "classical client must negotiate P-256"
    );

    println!("fips-probe: loopback {P256_MLKEM} fips=true router<->router; X25519MLKEM768 and P-256 clients still accepted");
}
