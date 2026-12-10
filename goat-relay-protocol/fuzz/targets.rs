//! The function each fuzz target calls, shared with the stable replay test
//! (`tests/fuzz_corpus_replay.rs`), so a corpus or regression input is replayed
//! through exactly the code the fuzzer ran it through. Each function feeds the
//! input to one or more parsers and ignores the result: an `Err` is the
//! expected answer to malformed input, a panic is the defect.

use goat_relay_protocol::{
    framing::Frame,
    handshake::HandshakeRequest,
    messages::{
        auth::{Auth, AuthResponse, Hello, HelloResponse},
        close::{parse_close, parse_health_check},
        payload::Transport,
        peer_state::parse_peer_list,
    },
};

/// `Frame::parse`, the dispatcher every message read after the handshake goes through.
pub fn frame(data: &[u8]) {
    let _ = Frame::parse(data);
}

/// `HandshakeRequest::parse`, the first message read from a new connection.
pub fn handshake(data: &[u8]) {
    let _ = HandshakeRequest::parse(data);
}

/// The four auth and hello parsers, each on the same input.
pub fn auth(data: &[u8]) {
    let _ = Auth::parse(data);
    let _ = AuthResponse::parse(data);
    let _ = Hello::parse(data);
    let _ = HelloResponse::parse(data);
}

/// The transport, peer-list, close and health-check parsers, each on the same input.
pub fn payload(data: &[u8]) {
    let _ = Transport::parse(data);
    let _ = parse_peer_list(data);
    let _ = parse_close(data);
    let _ = parse_health_check(data);
}

/// A fuzz target: one input, every parser it covers run on it.
pub type Target = fn(&[u8]);

/// Every target by its name: the fuzz binary's name and its corpus directory.
pub const TARGETS: &[(&str, Target)] = &[
    ("frame", frame),
    ("handshake", handshake),
    ("auth", auth),
    ("payload", payload),
];
