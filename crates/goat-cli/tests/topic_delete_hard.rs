//! `goat topic delete --hard` asks the portal to purge the topic, with the one
//! query the portal reads for it (`?purge=true`). Without `--hard` the request
//! has no query and the portal retires the topic (#3549).

use serde_json::json;
use wiremock::matchers::{method, path, query_param};
use wiremock::{Mock, MockServer, ResponseTemplate};

const KEY: &str = "zagros/observations/v1";
/// The portal lists this one only when it is asked for retired topics.
const RETIRED: &str = "zagros/observations/v0";

/// Runs `goat topic delete` for `KEY` with `flags` against a portal that holds
/// both topics and accepts any DELETE. Returns the command's stderr and the path and query
/// of each DELETE request.
async fn delete(flags: &[&str]) -> (String, Vec<String>) {
    let (ok, stderr, deletes) = answer(KEY, flags, "").await;
    assert!(ok, "{stderr}");
    (stderr, deletes)
}

/// As `delete`, for `key` and with `reply` typed at the prompt. Also returns whether the
/// command succeeded.
async fn answer(key: &str, flags: &[&str], reply: &str) -> (bool, String, Vec<String>) {
    let server = MockServer::start().await;
    // The client asks this first, to choose `/api/orgs` over `/api/vendors`.
    Mock::given(method("GET"))
        .and(path("/api/orgs"))
        .respond_with(ResponseTemplate::new(200))
        .mount(&server)
        .await;
    let live = json!({"id": 17, "org_prefix": "zagros", "key_pattern": KEY, "format": "json"});
    let retired =
        json!({"id": 16, "org_prefix": "zagros", "key_pattern": RETIRED, "format": "json"});
    // The first mock that matches answers.
    Mock::given(method("GET"))
        .and(path("/api/orgs/zagros/topics"))
        .and(query_param("retired", "true"))
        .respond_with(ResponseTemplate::new(200).set_body_json(json!({"topics": [retired, live]})))
        .mount(&server)
        .await;
    Mock::given(method("GET"))
        .and(path("/api/orgs/zagros/topics"))
        .respond_with(ResponseTemplate::new(200).set_body_json(json!({"topics": [live]})))
        .mount(&server)
        .await;
    Mock::given(method("DELETE"))
        .respond_with(ResponseTemplate::new(204))
        .mount(&server)
        .await;

    let dir = tempfile::tempdir().unwrap();
    let context = dir.path().join("contexts/zagros");
    std::fs::create_dir_all(&context).unwrap();
    std::fs::write(
        context.join("profile.toml"),
        format!("portal_endpoint = \"{}\"\n", server.uri()),
    )
    .unwrap();
    std::fs::write(context.join("portal.token"), "synthetic-topic-key").unwrap();
    let stdin = dir.path().join("reply");
    std::fs::write(&stdin, reply).unwrap();
    let out = tokio::time::timeout(
        std::time::Duration::from_secs(30),
        tokio::process::Command::new(env!("CARGO_BIN_EXE_goat"))
            .env_clear()
            .args(["--profile-dir", dir.path().to_str().unwrap()])
            .args(["--context", "zagros", "topic", "delete", key])
            .args(flags)
            .stdin(std::fs::File::open(&stdin).unwrap())
            .output(),
    )
    .await
    .expect("delete must finish")
    .unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr).into_owned();

    let deletes = server
        .received_requests()
        .await
        .unwrap()
        .iter()
        .filter(|r| r.method.as_str() == "DELETE")
        .map(|r| match r.url.query() {
            Some(query) => format!("{}?{query}", r.url.path()),
            None => r.url.path().to_string(),
        })
        .collect();
    (out.status.success(), stderr, deletes)
}

#[tokio::test]
async fn the_hard_prompt_says_the_topic_goes_for_good() {
    let (ok, stderr, deletes) = answer(KEY, &["--hard"], "n\n").await;
    assert!(!ok, "{stderr}");
    assert!(
        stderr.contains("its schemas and its code examples for good? This cannot be undone."),
        "{stderr}"
    );
    assert!(deletes.is_empty(), "{deletes:?}");

    let (ok, stderr, deletes) = answer(KEY, &["--hard"], "y\n").await;
    assert!(ok, "{stderr}");
    assert_eq!(deletes, ["/api/orgs/zagros/topics/17?purge=true"]);
}

#[tokio::test]
async fn the_default_prompt_does_not_say_for_good() {
    let (ok, stderr, deletes) = answer(KEY, &[], "y\n").await;
    assert!(ok, "{stderr}");
    assert!(!stderr.contains("for good"), "{stderr}");
    assert_eq!(deletes, ["/api/orgs/zagros/topics/17"]);
}

#[tokio::test]
async fn hard_asks_the_portal_to_purge() {
    let (_, deletes) = delete(&["--hard", "--yes"]).await;
    assert_eq!(deletes, ["/api/orgs/zagros/topics/17?purge=true"]);
}

#[tokio::test]
async fn the_default_sends_no_query() {
    let (_, deletes) = delete(&["--yes"]).await;
    assert_eq!(deletes, ["/api/orgs/zagros/topics/17"]);
}

#[tokio::test]
async fn a_hard_dry_run_shows_the_purge_and_sends_nothing() {
    let (stderr, deletes) = delete(&["--hard", "--dry-run"]).await;
    assert!(
        stderr.contains("/api/orgs/zagros/topics/17?purge=true"),
        "{stderr}"
    );
    assert!(deletes.is_empty(), "{deletes:?}");
}

#[tokio::test]
async fn hard_frees_the_key_of_a_retired_topic() {
    let (ok, stderr, deletes) = answer(RETIRED, &["--hard", "--yes"], "").await;
    assert!(ok, "{stderr}");
    assert_eq!(deletes, ["/api/orgs/zagros/topics/16?purge=true"]);
}

#[tokio::test]
async fn the_default_does_not_find_a_retired_topic() {
    let (ok, stderr, deletes) = answer(RETIRED, &["--yes"], "").await;
    assert!(!ok, "{stderr}");
    assert!(stderr.contains("not registered"), "{stderr}");
    assert!(deletes.is_empty(), "{deletes:?}");
}
