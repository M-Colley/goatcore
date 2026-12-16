//! Loopback throughput and memory of the `goat-relay` binary (ADR 1321).
//!
//! Starts the release-built relay as its own process on 127.0.0.1 with a
//! self-signed certificate and a relay secret generated for this run, then
//! drives it over WebSocket with TLS: each flow is one sending peer and one
//! receiving peer, and every sender writes `Transport` frames to its receiver
//! as fast as the relay takes them. Throughput is the payload bytes the
//! receivers get inside the measured window. Memory is the relay process's
//! peak resident set (`VmHWM` in `/proc/<pid>/status`, Linux only), read just
//! before the relay is stopped. Each run starts a fresh relay, so each run's
//! peak is its own.
//!
//! ```text
//! cargo bench -p goat-relay --bench loopback_throughput
//! ```
//!
//! Environment (all optional):
//!
//! | Variable | Default | Meaning |
//! |---|---|---|
//! | `PERF_FLOWS` | `1,8` | flow counts to measure, comma-separated |
//! | `PERF_RUNS` | `5` | runs per flow count |
//! | `PERF_SECONDS` | `10` | measured seconds per run |
//! | `PERF_WARMUP_SECONDS` | `2` | seconds sent before the window opens |
//! | `PERF_PAYLOAD_BYTES` | `1280` | payload bytes per `Transport` frame |
//! | `PERF_RELAY_SHARDS` | `1` | `--shards` given to the relay |
//! | `PERF_OUT` | unset | also write the JSON result to this file |
//!
//! The result is one JSON object on stdout: per flow count, each run's
//! Mbit/s and peak resident KiB, the median Mbit/s and the largest peak.
//! `ops/ci/perf_compare.py` turns it into result rows and a verdict.

#![allow(missing_docs)]

mod ready_gate;

use std::io::{BufRead, BufReader};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{channel, Sender};
use std::sync::{Arc, Barrier, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use aws_lc_rs::{digest, hmac};
use bytes::Bytes;
use futures_util::{SinkExt, StreamExt};
use goat_relay_protocol::messages::auth::{Auth, AuthResponse};
use goat_relay_protocol::messages::close::HEALTH_CHECK_BYTES;
use goat_relay_protocol::messages::payload::{Transport, TRANSPORT_PAYLOAD_OFFSET};
use goat_relay_protocol::messages::{read_msg_type, MsgType, PeerId, PEER_ID_SIZE};
use tokio_tungstenite::tungstenite::Message;

/// Peer-bound HMAC token, algorithm byte 2 (ADR 1021): the client-side
/// mirror of `goat_relay::auth`'s validator.
const AUTH_ALGO_PEER_BOUND: u8 = 2;

struct Config {
    flows: Vec<usize>,
    runs: usize,
    seconds: u64,
    warmup_seconds: u64,
    payload_bytes: usize,
    shards: usize,
    out: Option<PathBuf>,
}

fn env_or<T: std::str::FromStr>(name: &str, default: T) -> T {
    match std::env::var(name) {
        Ok(v) => v
            .parse()
            .unwrap_or_else(|_| panic!("{name}={v} is not a valid value")),
        Err(_) => default,
    }
}

impl Config {
    fn from_env() -> Self {
        let flows = std::env::var("PERF_FLOWS").unwrap_or_else(|_| "1,8".to_string());
        let flows = flows
            .split(',')
            .map(|f| {
                let n: usize = f
                    .trim()
                    .parse()
                    .expect("PERF_FLOWS holds positive integers");
                assert!((1..=100).contains(&n), "PERF_FLOWS: {n} is outside 1..=100");
                n
            })
            .collect();
        Config {
            flows,
            runs: env_or("PERF_RUNS", 5),
            seconds: env_or("PERF_SECONDS", 10),
            warmup_seconds: env_or("PERF_WARMUP_SECONDS", 2),
            payload_bytes: env_or("PERF_PAYLOAD_BYTES", 1280),
            shards: env_or("PERF_RELAY_SHARDS", 1),
            out: std::env::var_os("PERF_OUT").map(PathBuf::from),
        }
    }
}

fn peer_id(n: u16) -> PeerId {
    let mut b = [0u8; PEER_ID_SIZE];
    b[..4].copy_from_slice(b"sha-");
    b[4..6].copy_from_slice(&n.to_be_bytes());
    PeerId::from_bytes(b)
}

fn auth_frame(secret: &[u8], peer: PeerId) -> Vec<u8> {
    let expiry = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("clock after epoch")
        .as_secs()
        + 3600;
    let hashed = digest::digest(&digest::SHA256, secret);
    let key = hmac::Key::new(hmac::HMAC_SHA256, hashed.as_ref());
    let payload = expiry.to_string().into_bytes();
    let mut mac_msg = peer.as_bytes().to_vec();
    mac_msg.extend_from_slice(&payload);
    let sig = hmac::sign(&key, &mac_msg);
    let mut token = vec![AUTH_ALGO_PEER_BOUND];
    token.extend_from_slice(sig.as_ref());
    token.extend_from_slice(&payload);
    Auth::new(peer, Bytes::from(token))
        .expect("auth frame")
        .marshal()
}

/// A loopback port nothing listens on now. The relay binds it a moment
/// later; another process taking it in between fails the run loudly.
fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .expect("bind 127.0.0.1:0")
        .local_addr()
        .expect("local addr")
        .port()
}

struct Relay {
    child: Child,
    addr: SocketAddr,
    tls_mode: Arc<Mutex<String>>,
}

impl Relay {
    fn start(dir: &Path, secret: &str, shards: usize) -> Relay {
        let addr: SocketAddr = format!("127.0.0.1:{}", free_port()).parse().unwrap();
        let mut child = Command::new(env!("CARGO_BIN_EXE_goat-relay"))
            .arg("--tls-cert")
            .arg(dir.join("cert.pem"))
            .arg("--tls-key")
            .arg(dir.join("key.pem"))
            .arg("--bind")
            .arg(addr.to_string())
            .arg("--shards")
            .arg(shards.to_string())
            .env("GOAT_RELAY_AUTH_SECRET", secret)
            .env_remove("GOAT_RELAY_USE_URING")
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start goat-relay");
        // Read the relay's log so its pipe never fills, and note which TLS
        // path it reports (ws_ktls.rs prints one of two lines at start).
        let tls_mode = Arc::new(Mutex::new("unreported".to_string()));
        let stderr = child.stderr.take().expect("relay stderr");
        // From here on the relay is owned by `Relay`, whose Drop kills it,
        // so a panic below or in a run does not leave it running.
        let mut relay = Relay {
            child,
            addr,
            tls_mode: Arc::clone(&tls_mode),
        };
        let mode = Arc::clone(&tls_mode);
        std::thread::spawn(move || {
            for line in BufReader::new(stderr).lines().map_while(Result::ok) {
                if line.contains("kernel TLS ULP available") {
                    *mode.lock().unwrap() = "kernel".to_string();
                } else if line.contains("kernel TLS ULP NOT available") {
                    *mode.lock().unwrap() = "user".to_string();
                }
            }
        });
        let deadline = Instant::now() + Duration::from_secs(15);
        while TcpStream::connect(addr).is_err() {
            if let Some(status) = relay.child.try_wait().expect("relay status") {
                panic!("goat-relay exited before listening: {status}");
            }
            assert!(
                Instant::now() < deadline,
                "goat-relay did not listen on {addr} within 15s"
            );
            std::thread::sleep(Duration::from_millis(50));
        }
        relay
    }

    /// Peak resident set in KiB, from `/proc/<pid>/status`; `None` where
    /// there is no `/proc` (macOS).
    fn peak_rss_kib(&self) -> Option<u64> {
        let status = std::fs::read_to_string(format!("/proc/{}/status", self.child.id())).ok()?;
        status
            .lines()
            .find_map(|l| l.strip_prefix("VmHWM:"))
            .and_then(|v| v.trim().trim_end_matches("kB").trim().parse().ok())
    }
}

impl Drop for Relay {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

type Ws =
    tokio_tungstenite::WebSocketStream<tokio_rustls::client::TlsStream<tokio::net::TcpStream>>;

async fn connect(addr: SocketAddr, tls: Arc<rustls::ClientConfig>, auth: Vec<u8>) -> Ws {
    let tcp = tokio::net::TcpStream::connect(addr)
        .await
        .expect("tcp connect");
    tcp.set_nodelay(true).expect("nodelay");
    let name = rustls::pki_types::ServerName::try_from("localhost").expect("server name");
    let stream = tokio_rustls::TlsConnector::from(tls)
        .connect(name, tcp)
        .await
        .expect("tls handshake");
    let url = format!("wss://localhost:{}/relay", addr.port());
    let (mut ws, _) = tokio_tungstenite::client_async(url.as_str(), stream)
        .await
        .expect("websocket upgrade");
    ws.send(Message::Binary(Bytes::from(auth)))
        .await
        .expect("send auth");
    match ws
        .next()
        .await
        .expect("auth response")
        .expect("auth response frame")
    {
        Message::Binary(b) => {
            AuthResponse::parse(&b).expect("relay accepted the auth");
        }
        other => panic!("expected a binary auth response, got {other:?}"),
    }
    ws
}

struct Window {
    open: Instant,
    close: Instant,
}

/// One flow on its own thread and its own current-thread runtime, as the
/// relay's shards are: connect and authenticate both peers, report ready,
/// wait to be released with every other flow, then send and count until the
/// window closes.
#[allow(clippy::too_many_arguments)]
fn run_flow(
    addr: SocketAddr,
    tls: Arc<rustls::ClientConfig>,
    secret: String,
    index: u16,
    payload_bytes: usize,
    ready: Sender<()>,
    go: Arc<Barrier>,
    window: Arc<Mutex<Option<Window>>>,
    received: Arc<AtomicU64>,
) {
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("runtime");
    rt.block_on(async move {
        let sender_id = peer_id(2 * index + 1);
        let receiver_id = peer_id(2 * index + 2);
        let receiver = connect(
            addr,
            Arc::clone(&tls),
            auth_frame(secret.as_bytes(), receiver_id),
        )
        .await;
        let sender = connect(addr, tls, auth_frame(secret.as_bytes(), sender_id)).await;
        ready.send(()).expect("the run waits for every flow");
        go.wait();
        let (open, close) = {
            let w = window.lock().unwrap();
            let w = w.as_ref().expect("window set before the barrier releases");
            (w.open, w.close)
        };
        let frame = Bytes::from(
            Transport::new(receiver_id, Bytes::from(vec![0xA5; payload_bytes]))
                .expect("transport frame")
                .marshal(),
        );
        let send = async move {
            let mut sender = sender;
            'send: while Instant::now() < close {
                for _ in 0..64 {
                    if sender.feed(Message::Binary(frame.clone())).await.is_err() {
                        break 'send;
                    }
                }
                if sender.flush().await.is_err() {
                    break;
                }
            }
            sender
        };
        let count = async move {
            let mut receiver = receiver;
            let mut bytes = 0u64;
            let deadline = tokio::time::Instant::from_std(close);
            loop {
                let next = tokio::time::timeout_at(deadline, receiver.next()).await;
                let msg = match next {
                    Ok(Some(Ok(Message::Binary(b)))) => b,
                    Ok(Some(Ok(_))) => continue,
                    // The window closed while waiting.
                    Err(_) => break,
                    // A receiver the relay dropped early would count a part
                    // of the window as all of it.
                    Ok(other) => {
                        assert!(
                            Instant::now() >= close,
                            "flow {index}: the receiver's connection ended before the window closed: {other:?}"
                        );
                        break;
                    }
                };
                // The relay closes a peer that does not echo its HealthCheck
                // (goat-relay-protocol keepalive.rs); a receiver sends nothing
                // else, so it echoes each one. The echo is not payload.
                if matches!(read_msg_type(&msg), Ok(MsgType::HealthCheck)) {
                    receiver
                        .send(Message::Binary(Bytes::from_static(&HEALTH_CHECK_BYTES)))
                        .await
                        .expect("echo the relay's HealthCheck");
                    continue;
                }
                // timeout_at polls the stream before it checks the deadline, so a
                // frame already buffered can arrive after close: it is not counted.
                let now = Instant::now();
                if now >= close {
                    break;
                }
                if now >= open
                    && matches!(read_msg_type(&msg), Ok(MsgType::Transport))
                    && msg.len() > TRANSPORT_PAYLOAD_OFFSET
                {
                    bytes += (msg.len() - TRANSPORT_PAYLOAD_OFFSET) as u64;
                }
            }
            received.fetch_add(bytes, Ordering::Relaxed);
            receiver
        };
        let (_s, _r) = tokio::join!(send, count);
    });
}

fn one_run(
    cfg: &Config,
    dir: &Path,
    secret: &str,
    tls: &Arc<rustls::ClientConfig>,
    flows: usize,
) -> (f64, Option<u64>, String) {
    let mut relay = Relay::start(dir, secret, cfg.shards);
    let (ready, ready_rx) = channel();
    let go = Arc::new(Barrier::new(flows + 1));
    let window = Arc::new(Mutex::new(None));
    let received = Arc::new(AtomicU64::new(0));
    let threads: Vec<_> = (0..flows)
        .map(|i| {
            let (tls, secret) = (Arc::clone(tls), secret.to_string());
            let (ready, go, window, received) = (
                ready.clone(),
                Arc::clone(&go),
                Arc::clone(&window),
                Arc::clone(&received),
            );
            let (addr, payload) = (relay.addr, cfg.payload_bytes);
            std::thread::spawn(move || {
                run_flow(
                    addr, tls, secret, i as u16, payload, ready, go, window, received,
                )
            })
        })
        .collect::<Vec<_>>();
    drop(ready);
    let mut threads = threads;
    // A flow that panics while connecting fails the run here, at once.
    ready_gate::wait_ready(&ready_rx, &mut threads, flows);
    // Every flow is connected; set the window, then release them together.
    let open = Instant::now() + Duration::from_secs(cfg.warmup_seconds);
    let close = open + Duration::from_secs(cfg.seconds);
    *window.lock().unwrap() = Some(Window { open, close });
    go.wait();
    for t in threads {
        t.join().expect("flow thread");
    }
    // A relay that crashed mid-run may have delivered some payload, and an
    // exited process has no VmHWM: the run is refused, not counted.
    if let Some(status) = relay.child.try_wait().expect("relay status") {
        panic!("flows={flows}: goat-relay exited during the run: {status}");
    }
    let peak = relay.peak_rss_kib();
    if cfg!(target_os = "linux") {
        assert!(
            peak.is_some(),
            "flows={flows}: no VmHWM for the running relay in /proc"
        );
    }
    let tls_mode = relay.tls_mode.lock().unwrap().clone();
    drop(relay);
    let mbit = received.load(Ordering::Relaxed) as f64 * 8.0 / 1e6 / cfg.seconds as f64;
    (mbit, peak, tls_mode)
}

/// A new directory only this user can enter, under an unpredictable name, as
/// `mktemp -d` makes one: `create_dir` fails if the path exists, so nothing
/// another user placed there beforehand is written through.
fn scratch_dir() -> std::path::PathBuf {
    use aws_lc_rs::rand::SecureRandom;
    use std::os::unix::fs::DirBuilderExt;
    let rng = aws_lc_rs::rand::SystemRandom::new();
    let mut b = [0u8; 8];
    rng.fill(&mut b).expect("random scratch name");
    let name: String = b.iter().map(|x| format!("{x:02x}")).collect();
    let dir = std::env::temp_dir().join(format!("goat-relay-perf-{name}"));
    std::fs::DirBuilder::new()
        .mode(0o700)
        .create(&dir)
        .expect("create the scratch directory");
    dir
}

fn median(v: &[f64]) -> f64 {
    let mut s = v.to_vec();
    s.sort_by(|a, b| a.partial_cmp(b).expect("no NaN"));
    let n = s.len();
    if n % 2 == 1 {
        s[n / 2]
    } else {
        (s[n / 2 - 1] + s[n / 2]) / 2.0
    }
}

fn main() {
    // `cargo bench` passes `--bench` and any filter; this driver has none.
    let cfg = Config::from_env();
    assert!(
        cfg.runs >= 1 && cfg.seconds >= 1,
        "PERF_RUNS and PERF_SECONDS must be at least 1"
    );
    let _ = rustls::crypto::aws_lc_rs::default_provider().install_default();

    let dir = scratch_dir();
    let key = rcgen::KeyPair::generate().expect("key");
    let cert = rcgen::CertificateParams::new(vec!["localhost".to_string()])
        .expect("cert params")
        .self_signed(&key)
        .expect("self-signed cert");
    std::fs::write(dir.join("cert.pem"), cert.pem()).expect("write cert");
    std::fs::write(dir.join("key.pem"), key.serialize_pem()).expect("write key");
    let mut roots = rustls::RootCertStore::empty();
    roots
        .add(rustls::pki_types::CertificateDer::from(cert.der().to_vec()))
        .expect("trust the run's certificate");
    let tls = Arc::new(
        rustls::ClientConfig::builder()
            .with_root_certificates(roots)
            .with_no_client_auth(),
    );
    // The relay secret is made for this run and never leaves it.
    let secret: String = {
        let rng = aws_lc_rs::rand::SystemRandom::new();
        let mut b = [0u8; 32];
        aws_lc_rs::rand::SecureRandom::fill(&rng, &mut b).expect("random secret");
        b.iter().map(|x| format!("{x:02x}")).collect()
    };

    let mut results = Vec::new();
    let mut tls_mode = String::from("unreported");
    for &flows in &cfg.flows {
        let mut mbits = Vec::new();
        let mut peaks = Vec::new();
        for run in 1..=cfg.runs {
            let (mbit, peak, mode) = one_run(&cfg, &dir, &secret, &tls, flows);
            eprintln!(
                "flows={flows} run={run}: {mbit:.1} Mbit/s, relay peak {} KiB, TLS {mode}",
                peak.map_or("n/a".to_string(), |p| p.to_string())
            );
            assert!(
                mbit > 0.0,
                "flows={flows} run={run}: no payload reached a receiver"
            );
            mbits.push(mbit);
            peaks.extend(peak);
            tls_mode = mode;
        }
        let runs: Vec<String> = mbits.iter().map(|m| format!("{m:.1}")).collect();
        let peak_list: Vec<String> = peaks.iter().map(|p| p.to_string()).collect();
        results.push(format!(
            "{{\"flows\":{flows},\"mbit_s_runs\":[{}],\"mbit_s_median\":{:.1},\"peak_rss_kib_runs\":[{}],\"peak_rss_kib_max\":{}}}",
            runs.join(","),
            median(&mbits),
            peak_list.join(","),
            peaks.iter().max().map_or("null".to_string(), |p| p.to_string()),
        ));
    }
    let _ = std::fs::remove_dir_all(&dir);
    let json = format!(
        "{{\"transport\":\"ws-tls\",\"tls_mode\":\"{tls_mode}\",\"shards\":{},\"seconds\":{},\"warmup_seconds\":{},\"payload_bytes\":{},\"results\":[{}]}}",
        cfg.shards,
        cfg.seconds,
        cfg.warmup_seconds,
        cfg.payload_bytes,
        results.join(",")
    );
    println!("{json}");
    if let Some(out) = cfg.out {
        std::fs::write(&out, format!("{json}\n")).expect("write PERF_OUT");
    }
}
