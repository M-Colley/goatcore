//! `goat status` refreshes the cached peer self-claims whenever the served
//! name snapshot is as new as the cached one. Peers renew their claims while
//! the snapshot, and so its serial, stays the same (#3539).

#[path = "../../goatbuilder/tests/common/coverage.rs"]
mod coverage;

use base64::Engine as _;
use p256::ecdsa::{signature::Signer as _, Signature, SigningKey, VerifyingKey};
use p256::pkcs8::EncodePublicKey as _;
use serde_json::json;
use std::path::{Path, PathBuf};
use wiremock::matchers::{method, path};
use wiremock::{Mock, MockServer, ResponseTemplate};

const SNAPSHOT: &str = "name-snapshot.json";
const SIGNATURE: &str = "name-snapshot.json.sig";
const CLAIMS: &str = "claims.json";

fn signed_snapshot(serial: u64) -> (Vec<u8>, String) {
    let body = serde_json::to_vec(&json!({
        "format": "goat-name-snapshot-v1",
        "site_id": "zagros",
        "zone": "netbird.example.org",
        "serial": serial,
        "generated_at": "2026-07-15T00:00:00Z",
        "generated_at_unix": 1_784_073_600,
        "ttl_seconds": 2_592_000,
        "ca_id": "test-ca",
        "records": [{"name": "portal.zagros.netbird.example.org", "ip": "100.127.0.10"}]
    }))
    .unwrap();
    let signature: Signature = signing_key().sign(&body);
    let encoded = base64::engine::general_purpose::STANDARD.encode(signature.to_der());
    (body, encoded)
}

fn signing_key() -> SigningKey {
    SigningKey::from_slice(&[7; 32]).unwrap()
}

/// Refresh only checks that the file parses; each claim is verified when read.
fn claims(marker: &str) -> Vec<u8> {
    serde_json::to_vec(&json!([
        {"artifact_b64": marker, "sig_b64": "", "leaf_pem": ""}
    ]))
    .unwrap()
}

/// A profile whose cache holds the snapshot at `serial` and `cached_claims`.
fn profile(dir: &Path, serial: u64, cached_claims: &[u8], router: &str) -> PathBuf {
    let context = dir.join("contexts/zagros");
    std::fs::create_dir_all(&context).unwrap();
    std::fs::write(
        context.join("profile.toml"),
        format!("router_endpoint = \"tls/{router}\"\nportal_endpoint = \"http://{router}\"\n"),
    )
    .unwrap();
    let roots = dir.join("ca-roots");
    std::fs::create_dir_all(&roots).unwrap();
    let root = VerifyingKey::from(&signing_key())
        .to_public_key_pem(Default::default())
        .unwrap();
    std::fs::write(roots.join("test-ca.pem"), root).unwrap();
    let (snapshot, signature) = signed_snapshot(serial);
    std::fs::write(context.join(SNAPSHOT), snapshot).unwrap();
    std::fs::write(context.join(SIGNATURE), signature).unwrap();
    std::fs::write(context.join(CLAIMS), cached_claims).unwrap();
    context
}

async fn serve(server: &MockServer, serial: u64, served_claims: &[u8]) {
    let (snapshot, signature) = signed_snapshot(serial);
    for (name, body) in [
        (SNAPSHOT, snapshot),
        (SIGNATURE, signature.into_bytes()),
        (CLAIMS, served_claims.to_vec()),
    ] {
        Mock::given(method("GET"))
            .and(path(format!("/{name}")))
            .respond_with(ResponseTemplate::new(200).set_body_bytes(body))
            .mount(server)
            .await;
    }
}

/// The refresh runs only when the router's port answers, so the profile names
/// the mock server as its router. Other rows of the report may fail here.
async fn status(dir: &Path, server: &MockServer) {
    tokio::time::timeout(
        std::time::Duration::from_secs(60),
        tokio::process::Command::new(env!("CARGO_BIN_EXE_goat"))
            .env_clear()
            .envs(coverage::profile())
            .env("GOAT_GET_ENDPOINT", server.uri())
            .env("GOAT_DAEMON_NAMES_DIR", "")
            .args(["--profile-dir", dir.to_str().unwrap()])
            .args(["--context", "zagros", "status"])
            .output(),
    )
    .await
    .expect("status must finish")
    .unwrap();
    let requests = server.received_requests().await.unwrap();
    assert!(
        requests
            .iter()
            .any(|r| r.url.path() == format!("/{SIGNATURE}")),
        "status did not refresh the snapshot"
    );
}

#[tokio::test]
async fn an_unchanged_snapshot_still_brings_the_current_claims() {
    let server = MockServer::start().await;
    let dir = tempfile::tempdir().unwrap();
    let context = profile(dir.path(), 5, &claims("old"), &server.address().to_string());
    serve(&server, 5, &claims("renewed")).await;
    status(dir.path(), &server).await;
    assert_eq!(
        std::fs::read(context.join(CLAIMS)).unwrap(),
        claims("renewed")
    );
    assert_eq!(
        std::fs::read(context.join(SNAPSHOT)).unwrap(),
        signed_snapshot(5).0
    );
}

#[tokio::test]
async fn an_older_snapshot_replaces_neither_the_claims_nor_the_snapshot() {
    let server = MockServer::start().await;
    let dir = tempfile::tempdir().unwrap();
    let context = profile(
        dir.path(),
        5,
        &claims("cached"),
        &server.address().to_string(),
    );
    serve(&server, 4, &claims("replayed")).await;
    status(dir.path(), &server).await;
    assert_eq!(
        std::fs::read(context.join(CLAIMS)).unwrap(),
        claims("cached")
    );
    assert_eq!(
        std::fs::read(context.join(SNAPSHOT)).unwrap(),
        signed_snapshot(5).0
    );
}

#[tokio::test]
async fn a_newer_snapshot_replaces_both() {
    let server = MockServer::start().await;
    let dir = tempfile::tempdir().unwrap();
    let context = profile(dir.path(), 5, &claims("old"), &server.address().to_string());
    serve(&server, 6, &claims("renewed")).await;
    status(dir.path(), &server).await;
    assert_eq!(
        std::fs::read(context.join(CLAIMS)).unwrap(),
        claims("renewed")
    );
    assert_eq!(
        std::fs::read(context.join(SNAPSHOT)).unwrap(),
        signed_snapshot(6).0
    );
}
