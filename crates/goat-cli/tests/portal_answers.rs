//! A status the portal ANSWERED is never reported as unreachable (#2087).
//! Each answer has its own code and exit code and names the status and the
//! request path; only a network fault is `E_PORTAL_UNREACHABLE`.
//!
//! Driven through the built binary (`goat topic ls`, whose first request is
//! `GET /api/catalog`) against a local stub portal.

#[path = "../../goatbuilder/tests/common/coverage.rs"]
mod coverage;

use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use wiremock::matchers::{body_partial_json, method, path};
use wiremock::{Mock, MockServer, ResponseTemplate};

async fn ls(portal_endpoint: &str) -> std::process::Output {
    goat(portal_endpoint, &["topic", "ls"]).await
}

async fn goat(portal_endpoint: &str, args: &[&str]) -> std::process::Output {
    let dir = tempfile::tempdir().unwrap();
    let context = dir.path().join("contexts/fixture");
    std::fs::create_dir_all(&context).unwrap();
    std::fs::write(
        context.join("profile.toml"),
        format!("portal_endpoint = \"{portal_endpoint}\"\n"),
    )
    .unwrap();
    std::fs::write(context.join("portal.token"), "synthetic-topic-key").unwrap();
    tokio::time::timeout(
        std::time::Duration::from_secs(20),
        tokio::process::Command::new(env!("CARGO_BIN_EXE_goat"))
            .env_clear()
            .envs(coverage::profile())
            .env("RUST_LOG", "off")
            .args([
                "--profile-dir",
                dir.path().to_str().unwrap(),
                "--context",
                "fixture",
            ])
            .args(args)
            .output(),
    )
    .await
    .expect("the command must finish")
    .unwrap()
}

/// The exit code and stderr of `goat topic ls` against a portal answering
/// `/api/catalog` with `response`.
async fn answered(response: ResponseTemplate) -> (i32, String) {
    let server = MockServer::start().await;
    Mock::given(method("GET"))
        .and(path("/api/catalog"))
        .respond_with(response)
        .mount(&server)
        .await;
    let out = ls(&server.uri()).await;
    (
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stderr).into_owned(),
    )
}

fn assert_answer(exit: i32, stderr: &str, want_exit: i32, code: &str, needles: &[&str]) {
    assert_eq!(exit, want_exit, "{stderr}");
    assert!(stderr.contains(&format!("code: {code}")), "{stderr}");
    assert!(
        !stderr.contains("unreachable"),
        "an answer called unreachable: {stderr}"
    );
    for n in needles {
        assert!(stderr.contains(n), "missing {n:?}: {stderr}");
    }
}

#[tokio::test]
async fn a_404_is_not_found_with_the_path_exit_7() {
    // No catalog (404) sends the listing to the per-org walk; a portal whose
    // org listing also answers 404 says so as E_PORTAL_NOT_FOUND.
    let server = MockServer::start().await;
    Mock::given(method("GET"))
        .respond_with(ResponseTemplate::new(404))
        .mount(&server)
        .await;
    let out = ls(&server.uri()).await;
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert_answer(
        out.status.code().unwrap_or(-1),
        &stderr,
        7,
        "E_PORTAL_NOT_FOUND",
        &["HTTP 404", "/api/vendors"],
    );
}

#[tokio::test]
async fn a_429_is_rate_limited_with_retry_after_exit_8() {
    let (exit, stderr) =
        answered(ResponseTemplate::new(429).insert_header("Retry-After", "7")).await;
    assert_answer(
        exit,
        &stderr,
        8,
        "E_PORTAL_RATE_LIMITED",
        &["HTTP 429", "/api/catalog", "retry after 7 s"],
    );
}

#[tokio::test]
async fn a_5xx_is_a_server_error_with_its_status_exit_9() {
    for status in [500u16, 502, 503] {
        let (exit, stderr) = answered(ResponseTemplate::new(status)).await;
        assert_answer(
            exit,
            &stderr,
            9,
            "E_PORTAL_SERVER_ERROR",
            &[&format!("HTTP {status}"), "/api/catalog"],
        );
    }
}

#[tokio::test]
async fn an_uncurated_4xx_is_refused_exit_4() {
    let (exit, stderr) = answered(ResponseTemplate::new(422)).await;
    assert_answer(
        exit,
        &stderr,
        4,
        "E_PORTAL_REFUSED",
        &["HTTP 422", "/api/catalog"],
    );
}

#[tokio::test]
async fn the_portal_own_message_rides_under_the_answer() {
    let (exit, stderr) = answered(
        ResponseTemplate::new(503)
            .set_body_json(serde_json::json!({"error": "registry database is restarting"})),
    )
    .await;
    assert_answer(
        exit,
        &stderr,
        9,
        "E_PORTAL_SERVER_ERROR",
        &["server: registry database is restarting"],
    );
}

#[tokio::test]
async fn no_answer_at_all_is_still_unreachable_exit_4() {
    // A port nothing listens on: a network fault, the one case that IS
    // E_PORTAL_UNREACHABLE.
    let port = std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port();
    let out = ls(&format!("http://127.0.0.1:{port}")).await;
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert_eq!(out.status.code(), Some(4), "{stderr}");
    assert!(stderr.contains("code: E_PORTAL_UNREACHABLE"), "{stderr}");
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct TopicCreateFixture {
    name: String,
    status: u16,
    headers: BTreeMap<String, String>,
    body: Value,
    api_code: String,
    cli_code: String,
    exit: i32,
    guidance: String,
    input_key: Option<String>,
    input_format: Option<String>,
    request_id: Option<String>,
}

/// The words of a command line as a POSIX shell splits it: `'...'` quoting
/// and a backslash outside quotes (so `'\''` is an apostrophe), nothing else.
fn shell_words(line: &str) -> Vec<String> {
    let (mut words, mut word) = (Vec::new(), None::<String>);
    let (mut quoted, mut escaped) = (false, false);
    for c in line.chars() {
        if escaped {
            word.get_or_insert_with(String::new).push(c);
            escaped = false;
        } else if c == '\'' {
            quoted = !quoted;
            word.get_or_insert_with(String::new);
        } else if c == '\\' && !quoted {
            escaped = true;
        } else if c == ' ' && !quoted {
            words.extend(word.take());
        } else {
            word.get_or_insert_with(String::new).push(c);
        }
    }
    words.extend(word);
    words
}

#[tokio::test]
async fn a_conflicts_show_command_asks_the_portal_that_answered_it() {
    const KEY: &str = "zagros/weather/observations";
    let answered = MockServer::start().await;
    let other = MockServer::start().await;
    Mock::given(method("POST"))
        .and(path("/api/orgs/zagros/topics"))
        .respond_with(ResponseTemplate::new(409).set_body_json(json!({
            "error": "topic exists", "code": "exists",
            "recovery": {"action": "inspect_existing_topic", "message": "Review the existing topic or choose a different key."}
        })))
        .expect(1)
        .mount(&answered)
        .await;
    Mock::given(method("GET"))
        .and(path("/api/orgs"))
        .respond_with(ResponseTemplate::new(200))
        .with_priority(1)
        .mount(&answered)
        .await;
    Mock::given(method("GET"))
        .respond_with(ResponseTemplate::new(404))
        .mount(&answered)
        .await;
    Mock::given(method("GET"))
        .respond_with(ResponseTemplate::new(404))
        .expect(0)
        .mount(&other)
        .await;
    // The default context points at the other portal; the create names its own,
    // whose name starts with a hyphen, so the printed command must attach it.
    let dir = tempfile::tempdir().unwrap();
    for (name, uri) in [("-fixture", answered.uri()), ("default-one", other.uri())] {
        let context = dir.path().join("contexts").join(name);
        std::fs::create_dir_all(&context).unwrap();
        std::fs::write(
            context.join("profile.toml"),
            format!("portal_endpoint = \"{uri}\"\n"),
        )
        .unwrap();
        std::fs::write(context.join("portal.token"), "synthetic-topic-key").unwrap();
    }
    std::fs::write(
        dir.path().join("config.toml"),
        "current_context = \"default-one\"\n",
    )
    .unwrap();
    let run = |args: Vec<String>| {
        tokio::time::timeout(
            std::time::Duration::from_secs(20),
            tokio::process::Command::new(env!("CARGO_BIN_EXE_goat"))
                .env_clear()
                .envs(coverage::profile())
                .env("RUST_LOG", "off")
                .args(args)
                .output(),
        )
    };
    let create = [
        "--profile-dir",
        dir.path().to_str().unwrap(),
        "--context=-fixture",
        "topic",
        "create",
        "--format",
        "json",
        "--description",
        "d",
        KEY,
    ]
    .map(String::from)
    .to_vec();
    let out = run(create).await.unwrap().unwrap();
    let stderr = String::from_utf8_lossy(&out.stderr);
    let line = stderr
        .lines()
        .find_map(|l| l.trim().strip_prefix("command: "))
        .unwrap_or_else(|| panic!("no command line: {stderr}"));
    let words = shell_words(line);
    assert_eq!(words[0], "goat", "{line}");
    assert_eq!(
        &words[words.len() - 4..],
        ["topic", "show", "--", KEY],
        "{line}"
    );
    let before = answered.received_requests().await.unwrap().len();
    run(words[1..].to_vec()).await.unwrap().unwrap();
    assert!(
        answered.received_requests().await.unwrap().len() > before,
        "the printed command did not ask the portal that answered: {line}"
    );
    other.verify().await;
}

#[tokio::test]
async fn topic_create_renders_shared_error_fixtures() {
    const KEY: &str = "zagros/weather/observations";
    const PATH: &str = "/api/orgs/zagros/topics";
    let fixtures: Vec<TopicCreateFixture> = serde_json::from_str(include_str!(
        "../../../ops/goat-zenoh-portal/web/e2e/fixtures/topic-create-errors.json"
    ))
    .unwrap();
    for mut fixture in fixtures {
        let server = MockServer::start().await;
        Mock::given(method("GET"))
            .and(path("/api/orgs"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&server)
            .await;

        let fields = fixture.body["field_errors"].as_array();
        let correct_and_retry = fields.is_some_and(|fields| fields.len() == 2);
        if correct_and_retry {
            Mock::given(method("POST"))
                .and(path(PATH))
                .and(body_partial_json(
                    json!({"format": "json", "description": "Corrected"}),
                ))
                .respond_with(ResponseTemplate::new(201).set_body_json(json!({
                    "id": 7, "org_prefix": "zagros", "key_pattern": KEY
                })))
                .with_priority(1)
                .expect(1)
                .mount(&server)
                .await;
        }
        let content_type = fixture.headers.remove("Content-Type").unwrap();
        let mut response = ResponseTemplate::new(fixture.status)
            .set_body_raw(fixture.body.to_string(), &content_type);
        for (name, value) in fixture.headers {
            response = response.insert_header(name.as_str(), value.as_str());
        }
        Mock::given(method("POST"))
            .and(path(PATH))
            .respond_with(response)
            .with_priority(2)
            .expect(if correct_and_retry { 2 } else { 1 })
            .mount(&server)
            .await;

        let long_format = format!("protobuf:{}", "a".repeat(24));
        let long_description = "a".repeat(2001);
        let (format, description) = if correct_and_retry {
            (long_format.as_str(), long_description.as_str())
        } else {
            (
                fixture.input_format.as_deref().unwrap_or("json"),
                "Description",
            )
        };
        let languages = if correct_and_retry {
            &["en", "es"][..]
        } else {
            &["en"]
        };
        for lang in languages {
            let out = goat(
                &server.uri(),
                &[
                    "--lang",
                    lang,
                    "topic",
                    "create",
                    "--format",
                    format,
                    "--description",
                    description,
                    fixture.input_key.as_deref().unwrap_or(KEY),
                ],
            )
            .await;
            let stderr = String::from_utf8_lossy(&out.stderr);
            assert_answer(
                out.status.code().unwrap_or(-1),
                &stderr,
                fixture.exit,
                &fixture.cli_code,
                &[&format!("api-code: {}", fixture.api_code)],
            );
            assert!(out.stdout.is_empty(), "{} reported success", fixture.name);
            assert!(
                stderr
                    .to_lowercase()
                    .contains(&fixture.guidance.to_lowercase()),
                "{stderr}"
            );
            assert!(!stderr.contains("operator-key collect"), "{stderr}");
            if let Some(request_id) = fixture.request_id.as_deref() {
                assert!(
                    stderr.contains(&format!("request-id: {request_id}")),
                    "{stderr}"
                );
            }
            if let Some(action) = fixture.body["recovery"]["action"].as_str() {
                assert!(
                    stderr.contains(&format!("recovery-action: {action}")),
                    "{stderr}"
                );
                assert_eq!(
                    stderr.contains(&format!("--context='fixture' topic show -- '{KEY}'")),
                    action == "inspect_existing_topic",
                    "{stderr}"
                );
            }
            for field in fields.into_iter().flatten() {
                let expected = format!(
                    "field: {} ({}): {}",
                    field["field"].as_str().unwrap(),
                    field["code"].as_str().unwrap(),
                    field["message"].as_str().unwrap(),
                );
                assert!(stderr.contains(&expected), "{stderr}");
            }
        }
        if correct_and_retry {
            let out = goat(
                &server.uri(),
                &[
                    "topic",
                    "create",
                    "--format",
                    "json",
                    "--description",
                    "Corrected",
                    KEY,
                ],
            )
            .await;
            assert!(
                out.status.success(),
                "{}",
                String::from_utf8_lossy(&out.stderr)
            );
            assert!(String::from_utf8_lossy(&out.stdout).contains("created topic"));
        }
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct CatalogFixture {
    operation: String,
    status: u16,
    headers: BTreeMap<String, String>,
    body: Value,
    api_code: String,
    cli_code: Option<String>,
    exit: i32,
    guidance: String,
}

#[tokio::test]
async fn catalog_and_schema_render_shared_error_fixtures() {
    const KEY: &str = "zagros/weather/observations";
    let fixtures: Vec<CatalogFixture> = serde_json::from_str(include_str!(
        "../../../ops/goat-zenoh-portal/web/e2e/fixtures/catalog-schema-errors.json"
    ))
    .unwrap();
    let files = tempfile::tempdir().unwrap();
    let schema = files.path().join("mismatch.proto");
    let malformed = files.path().join("broken.proto");
    let import = files.path().join("topics.json");
    std::fs::write(&schema, "syntax = \"proto3\"; message Status {}").unwrap();
    std::fs::write(&malformed, "syntax = \"proto3\"; message Observation {").unwrap();
    std::fs::write(&import, json!({
        "org": "zagros",
        "topics": [{"key_pattern": KEY, "format": "x".repeat(33), "description": "x".repeat(2001)}],
    }).to_string()).unwrap();

    for mut fixture in fixtures {
        let server = MockServer::start().await;
        Mock::given(method("GET"))
            .and(path("/api/orgs"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&server)
            .await;
        Mock::given(method("GET")).and(path("/api/orgs/zagros/topics"))
            .respond_with(ResponseTemplate::new(200).set_body_json(json!({
                "topics": [{"id": 17, "org_prefix": "zagros", "key_pattern": KEY, "format": "protobuf:Observation"}]
            })))
            .mount(&server).await;

        let (verb, endpoint, args): (&str, &str, &[&str]) = match fixture.operation.as_str() {
            "schema_upload" | "schema_compile" => (
                "POST",
                "/api/orgs/zagros/topics/17/schemas",
                &[
                    "schema",
                    "upload",
                    KEY,
                    if fixture.operation == "schema_compile" {
                        malformed.to_str().unwrap()
                    } else {
                        schema.to_str().unwrap()
                    },
                    "--version",
                    "v1",
                ],
            ),
            "topic_import" | "topic_import_scope" => (
                "POST",
                "/api/orgs/zagros/topics/import",
                &[
                    "topic",
                    "import",
                    "zagros",
                    "--file",
                    import.to_str().unwrap(),
                    "--format",
                    "json",
                    "--dry-run",
                ],
            ),
            "schema_show" => (
                "GET",
                "/api/schemas/render/zagros/weather/observations",
                &["schema", "show", KEY],
            ),
            "catalog" => ("GET", "/api/catalog", &["topic", "ls"]),
            "topic_export" => (
                "GET",
                "/api/orgs/zagros/topics/export",
                &["topic", "export", "zagros"],
            ),
            "topic_retire" => (
                "DELETE",
                "/api/orgs/zagros/topics/17",
                &["topic", "delete", KEY, "--yes"],
            ),
            other => panic!("unknown fixture operation {other}"),
        };
        let request_id = fixture.headers.get("X-Request-Id").cloned();
        let content_type = fixture.headers.remove("Content-Type").unwrap();
        let mut response = ResponseTemplate::new(fixture.status)
            .set_body_raw(fixture.body.to_string(), &content_type);
        for (name, value) in fixture.headers {
            response = response.insert_header(name.as_str(), value.as_str());
        }
        let compare_locales = fixture.operation == "schema_upload";
        Mock::given(method(verb))
            .and(path(endpoint))
            .respond_with(response)
            .expect(if compare_locales { 2 } else { 1 })
            .mount(&server)
            .await;

        let out = goat(&server.uri(), args).await;
        let stderr = String::from_utf8_lossy(&out.stderr);
        if let Some(request_id) = request_id {
            assert!(
                stderr
                    .lines()
                    .any(|line| line.trim() == format!("request-id: {request_id}")),
                "{stderr}"
            );
        }
        if matches!(fixture.status, 400 | 422) {
            let detail = fixture.body["detail"].as_str().unwrap();
            assert!(
                stderr.starts_with(&format!("error: {detail}\n")),
                "{stderr}"
            );
        }
        if compare_locales {
            let spanish_args: Vec<_> = ["--lang", "es"]
                .into_iter()
                .chain(args.iter().copied())
                .collect();
            let spanish = goat(&server.uri(), &spanish_args).await;
            let stable_lines = |output: &str| {
                output
                    .lines()
                    .map(str::trim)
                    .filter(|line| {
                        ["api-code:", "code:", "recovery-action:", "field:"]
                            .iter()
                            .any(|prefix| line.starts_with(prefix))
                    })
                    .map(str::to_string)
                    .collect::<Vec<_>>()
            };
            assert_eq!(spanish.status.code(), out.status.code());
            assert_eq!(
                stable_lines(&String::from_utf8_lossy(&spanish.stderr)),
                stable_lines(&stderr)
            );
        }
        assert_eq!(
            out.status.code(),
            Some(fixture.exit),
            "{}: {stderr}",
            fixture.operation
        );
        assert!(
            out.stdout.is_empty(),
            "{} reported success",
            fixture.operation
        );
        assert!(
            stderr
                .lines()
                .any(|line| line.trim() == format!("api-code: {}", fixture.api_code)),
            "{stderr}"
        );
        if let Some(code) = fixture.cli_code {
            assert!(
                stderr
                    .lines()
                    .any(|line| line.trim() == format!("code: {code}")),
                "{stderr}"
            );
        }
        assert!(
            stderr
                .to_lowercase()
                .contains(&fixture.guidance.to_lowercase()),
            "{stderr}"
        );
        if let Some(action) = fixture.body["recovery"]["action"].as_str() {
            assert!(
                stderr.contains(&format!("recovery-action: {action}")),
                "{stderr}"
            );
        }
        for field in fixture.body["field_errors"]
            .as_array()
            .into_iter()
            .flatten()
        {
            let expected = format!(
                "field: {} ({}):",
                field["field"].as_str().unwrap(),
                field["code"].as_str().unwrap(),
            );
            assert!(stderr.contains(&expected), "{stderr}");
        }
    }
}

#[tokio::test]
async fn access_carriage_and_queue_render_the_actual_refusal() {
    let fixtures: Value = serde_json::from_str(include_str!(
        "../../../ops/goat-zenoh-portal/web/e2e/fixtures/access-carriage-errors.json"
    ))
    .unwrap();
    let wrong_site = json!({
        "error": {"code": "not_owner", "message": "The site that owns this request must record its decision."},
        "recovery": {"action": "use_owning_site", "message": "Open the request at the owning site and record the decision there."}
    });
    let not_custodian = json!({
        "code": "forbidden",
        "detail": "Only the producer's custodian can change this grant.",
        "recovery": {"action": "ask_custodian", "message": "Ask the producer's custodian to revoke the grant."}
    });
    let cases = [
        (
            "/api/access/grants",
            &[
                "access",
                "grant",
                "zagros",
                "zagros-missing",
                "--justification",
                "fixture",
            ][..],
            400,
            4,
            "E_PORTAL_REFUSED",
            &fixtures["unknownOrg"],
        ),
        (
            "/api/carriage/local-rules/lr-fixture/ratify",
            &["carriage", "ratify", "lr-fixture"][..],
            409,
            1,
            "E_CARRIAGE_EXPIRED",
            &fixtures["expiredChange"],
        ),
        (
            "/api/access/grants/grant-fixture/revoke",
            &["access", "co-publish", "revoke", "grant-fixture"][..],
            403,
            1,
            "",
            &not_custodian,
        ),
        (
            "/api/onboard/proposals/fixture/approve",
            &["admin", "queue", "approve", "fixture"][..],
            409,
            1,
            "",
            &wrong_site,
        ),
    ];
    for (endpoint, args, status, exit, cli_code, body) in cases {
        let server = MockServer::start().await;
        Mock::given(method("POST"))
            .and(path(endpoint))
            .respond_with(ResponseTemplate::new(status).set_body_json(body))
            .expect(1)
            .mount(&server)
            .await;
        let output = goat(&server.uri(), args).await;
        let stderr = String::from_utf8_lossy(&output.stderr);
        assert_eq!(output.status.code(), Some(exit), "{stderr}");
        assert!(output.stdout.is_empty(), "{output:?}");
        if !cli_code.is_empty() {
            assert!(stderr.contains(&format!("code: {cli_code}")), "{stderr}");
        }
        let message = body["detail"]
            .as_str()
            .or_else(|| body["error"]["message"].as_str())
            .unwrap();
        let code = body["code"]
            .as_str()
            .or_else(|| body["error"]["code"].as_str())
            .unwrap();
        assert!(stderr.contains(message), "{stderr}");
        assert!(stderr.contains(&format!("api-code: {code}")), "{stderr}");
        assert!(
            stderr.contains(body["recovery"]["message"].as_str().unwrap()),
            "{stderr}"
        );
        for misleading in [
            "goat doctor",
            "goat carriage reactivate",
            "sponsor must vouch",
        ] {
            assert!(!stderr.contains(misleading), "{stderr}");
        }
        if code == "local_rule_expired" {
            assert!(
                stderr.contains("goat carriage lapse lr-fixture"),
                "{stderr}"
            );
        }
        if code == "unknown_org" {
            assert!(
                stderr.contains("field: grantee_id (unknown_org)"),
                "{stderr}"
            );
        }
    }
}

#[tokio::test]
async fn operator_key_revoke_prints_the_consoles_warning() {
    const WARNING: &str = "synthetic warning from the console";
    let server = MockServer::start().await;
    for (id, warning) in [("warned", WARNING), ("plain", "")] {
        let mut body = json!({"id": id, "handle": "alice", "status": "revoked"});
        if !warning.is_empty() {
            body["warning"] = json!(warning);
        }
        Mock::given(method("POST"))
            .and(path(format!("/api/onboard/operator-keys/{id}/revoke")))
            .respond_with(ResponseTemplate::new(200).set_body_json(body))
            .expect(2)
            .mount(&server)
            .await;
        let revoke = ["admin", "operator-key", "revoke", id];

        let out = goat(&server.uri(), &revoke).await;
        let stdout = String::from_utf8_lossy(&out.stdout);
        let stderr = String::from_utf8_lossy(&out.stderr);
        assert!(out.status.success(), "{stderr}");
        assert!(stdout.contains("revoked alice"), "{stdout}");
        assert_eq!(
            stdout.contains("stops accepting"),
            warning.is_empty(),
            "{stdout}"
        );
        assert_eq!(stderr.contains(WARNING), !warning.is_empty(), "{stderr}");

        let out = goat(&server.uri(), &[&revoke[..], &["--json"]].concat()).await;
        assert!(out.status.success(), "{out:?}");
        let answer: Value = serde_json::from_slice(&out.stdout).unwrap();
        assert_eq!(answer["warning"], warning);
    }
}
