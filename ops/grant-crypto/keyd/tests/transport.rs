//! E1 on-fabric transport proof — the native-Rust production path.
//!
//! The Go+Python E0 proof (../transport-proof) showed the crypto composes with
//! a live Zenoh wire when the transport is Python. This proves the SAME thing on
//! the path E1 actually ships: a Rust `KeyService` mints + signs a bundle and its
//! `ZenohBundlePublisher` PUTs it over a real router link; a second session reads
//! it back and the machine-plane read cut holds — enforced by the crypto, not the
//! router.
//!
//! Two peer sessions over loopback TCP, multicast off (mirrors the Go harness).
//! Run: `cargo test -p grant-keyd --test transport` with a router-capable build.

use std::sync::mpsc;
use std::time::{Duration, Instant};

use grant_crypto::service::{
    AudienceResolver, BundlePublisher, KeyService, Member, ServiceError, WriteSuite,
};
use grant_crypto::{unwrap_dek, verify_bundle, KeyBundle};
use grant_keyd::daemon::{Daemon, FailureStage, SweepOutcome};
use grant_keyd::publisher::{OwnBundleCheck, ZenohBundlePublisher};
use p256::ecdsa::SigningKey;
use p256::elliptic_curve::Generate;
use p256::SecretKey;
use zenoh::{Config, Wait};

// A member plus its retained secret, so the test can attempt to open what the
// service wrapped. The `member` is what the resolver hands the service.
struct Recipient {
    secret: SecretKey,
    member: Member,
}
fn recipient(id: &str) -> Recipient {
    let secret = SecretKey::generate();
    let member = Member {
        id: id.into(),
        key: secret.public_key(),
        hybrid: None,
    };
    Recipient { secret, member }
}

struct FixedAudience(Vec<Member>);
impl AudienceResolver for FixedAudience {
    fn resolve(&self, _rs: &str) -> Result<Vec<Member>, ServiceError> {
        Ok(self.0.clone())
    }
}

fn peer_listen(port: u16) -> Config {
    let mut c = Config::default();
    c.insert_json5("mode", r#""peer""#).unwrap();
    c.insert_json5("listen/endpoints", &format!(r#"["tcp/127.0.0.1:{port}"]"#))
        .unwrap();
    c.insert_json5("scouting/multicast/enabled", "false")
        .unwrap();
    c
}
fn peer_connect(port: u16) -> Config {
    let mut c = Config::default();
    c.insert_json5("mode", r#""peer""#).unwrap();
    c.insert_json5("connect/endpoints", &format!(r#"["tcp/127.0.0.1:{port}"]"#))
        .unwrap();
    c.insert_json5("listen/endpoints", "[]").unwrap();
    c.insert_json5("scouting/multicast/enabled", "false")
        .unwrap();
    c
}

#[test]
fn bundle_survives_a_live_router_and_the_read_cut_holds() {
    // A fixed loopback port in the ephemeral range; multicast is off so nothing
    // escapes the link.
    let port: u16 = 47447;

    // Consumer side: a session that subscribes to the key namespace and captures
    // the raw bytes exactly as they leave the router.
    let consumer = zenoh::open(peer_listen(port))
        .wait()
        .expect("open consumer");
    let (tx, rx) = mpsc::channel::<(String, Vec<u8>)>();
    let _sub = consumer
        .declare_subscriber("keys/**")
        .callback(move |sample| {
            let key = sample.key_expr().as_str().to_string();
            let payload = sample.payload().to_bytes().to_vec();
            let _ = tx.send((key, payload));
        })
        .wait()
        .expect("declare subscriber");

    // Producer side: the key-service's own session + native publisher.
    let publisher =
        ZenohBundlePublisher::connect(peer_connect(port)).expect("connect publisher session");

    // Give the two peers a moment to establish the TCP link before publishing.
    std::thread::sleep(Duration::from_millis(1500));

    // Audience: two members in the release-set, plus an outsider that is NOT.
    let a = recipient("coalition-air/a");
    let b = recipient("coalition-air/b");
    let outsider = recipient("outsider");
    let resolver = FixedAudience(vec![a.member.clone(), b.member.clone()]);

    // P-256-only members: the v1 path (the v2 writer is unit-tested in grant_crypto::service).
    let mut svc =
        KeyService::new(SigningKey::generate(), "key-service").with_write_suite(WriteSuite::V1);
    let rotation = svc
        .rotate("coalition-air", &resolver, &publisher)
        .expect("rotate + publish");
    assert_eq!(rotation.generation, 1);
    assert_eq!(rotation.members, 2);

    // (1) The bundle arrives over the live router on the expected key topic.
    let (topic, wire) = rx
        .recv_timeout(Duration::from_secs(5))
        .expect("bundle did not arrive over the router");
    assert_eq!(topic, "keys/coalition-air/1");

    // (2) It deserializes and is authenticated by the key-service signature. This
    //     is the integrity proof: the signature covers the canonical transcript, so
    //     a single corrupted byte anywhere in transit would fail verification here.
    let bundle: KeyBundle = serde_json::from_slice(&wire).expect("parse bundle off the wire");
    verify_bundle(&bundle, svc.verifying_key()).expect("bundle authenticity");

    // (3) The authorized members recover the DEK off the wire bytes; both get the
    //     same key (the AEAD-wrapped slots also survived intact).
    let dek_a = unwrap_dek(&bundle.members["coalition-air/a"], &a.secret).expect("member a opens");
    let dek_b = unwrap_dek(&bundle.members["coalition-air/b"], &b.secret).expect("member b opens");
    assert_eq!(dek_a, dek_b, "one DEK for the release-set generation");

    // (4) The outsider has no slot — the read cut, enforced by the crypto. The
    //     router delivered the identical bytes to the session; only members open.
    assert!(
        !bundle.members.contains_key("outsider"),
        "outsider must have no slot"
    );
    // And even handed a member's slot, the outsider's key cannot unwrap it.
    assert!(
        unwrap_dek(&bundle.members["coalition-air/a"], &outsider.secret).is_err(),
        "outsider key must not unwrap a member slot"
    );

    let _ = publisher.close();
    let _ = consumer.close().wait();
}

// The deployed shape for the storage questions: a router whose `keys/**`
// queryable is its own (router-local, as the storage plugin's is), and
// grant-keyd's session in client mode dialling it.
fn router_listen(port: u16) -> Config {
    let mut c = Config::default();
    c.insert_json5("mode", r#""router""#).unwrap();
    c.insert_json5("listen/endpoints", &format!(r#"["tcp/127.0.0.1:{port}"]"#))
        .unwrap();
    c.insert_json5("scouting/multicast/enabled", "false")
        .unwrap();
    c
}
fn client_connect(port: u16) -> Config {
    let mut c = Config::default();
    c.insert_json5("mode", r#""client""#).unwrap();
    c.insert_json5("connect/endpoints", &format!(r#"["tcp/127.0.0.1:{port}"]"#))
        .unwrap();
    c.insert_json5("scouting/multicast/enabled", "false")
        .unwrap();
    c
}

// Captures what a key service publishes, so a test can serve genuine bundles
// from a stand-in storage.
struct Captured(std::sync::Mutex<Vec<Vec<u8>>>);
impl BundlePublisher for Captured {
    fn publish(&self, _topic: &str, payload: &[u8]) -> Result<(), ServiceError> {
        self.0.lock().unwrap().push(payload.to_vec());
        Ok(())
    }
}

// A key service and the bundles it signed for generations 1..=n of `rs`.
fn minted(rs: &str, n: usize) -> (KeyService, Vec<Vec<u8>>) {
    let mut svc =
        KeyService::new(SigningKey::generate(), "key-service").with_write_suite(WriteSuite::V1);
    let resolver = FixedAudience(vec![recipient("coalition-air/a").member]);
    let out = Captured(std::sync::Mutex::new(Vec::new()));
    for _ in 0..n {
        svc.rotate(rs, &resolver, &out).expect("rotate");
    }
    let bundles = out.0.into_inner().unwrap();
    (svc, bundles)
}

// The check main.rs installs, with the test service's key standing in for the
// SVID-validated one.
fn own_check(svc: &KeyService) -> OwnBundleCheck {
    let vk = *svc.verifying_key();
    Box::new(move |b| verify_bundle(b, &vk).is_ok())
}

// The router's storage status for one storage, as the storage manager
// reports it below the router's own admin space: a JSON object carrying the
// storage's key expression.
fn storage_status(
    router: &zenoh::Session,
    name: &str,
    key_expr: &'static str,
) -> zenoh::query::Queryable<()> {
    let at = format!(
        "@/{}/router/status/plugins/storage_manager/storages/{name}",
        router.zid()
    );
    router
        .declare_queryable(at.clone())
        .callback(move |q| {
            let status = format!(r#"{{"key_expr":"{key_expr}","volume":{{"id":"memory"}}}}"#);
            let _ = q.reply(at.clone(), status).wait();
        })
        .wait()
        .expect("declare storage status")
}

#[test]
fn holds_answers_whether_storage_has_the_topic() {
    let port: u16 = 47452;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    // Stands in for the `keys/**` storage: it holds generation 1 of one
    // release-set and answers every other key with nothing.
    let (svc, bundles) = minted("rs", 1);
    let stored = bundles[0].clone();
    let _q = router
        .declare_queryable("keys/**")
        .complete(true)
        .callback(move |query| {
            if query.key_expr().as_str() == "keys/rs/1" {
                let _ = query.reply("keys/rs/1", stored.clone()).wait();
            }
        })
        .wait()
        .expect("declare queryable");
    let _status = storage_status(&router, "keys", "keys/**");
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    assert!(publisher.holds("keys/rs/1").expect("ask storage"));
    assert!(!publisher.holds("keys/rs/2").expect("ask storage"));
    assert!(!publisher.holds("keys/other/1").expect("ask storage"));
}

#[test]
fn with_no_storage_answering_nothing_is_published() {
    let port: u16 = 47453;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (tx, rx) = mpsc::channel::<String>();
    let _sub = router
        .declare_subscriber("keys/**")
        .callback(move |sample| {
            let _ = tx.send(sample.key_expr().as_str().to_string());
        })
        .wait()
        .expect("declare subscriber");
    let publisher = ZenohBundlePublisher::connect(client_connect(port)).expect("connect");
    std::thread::sleep(Duration::from_millis(1500));

    // No queryable for keys/** is routed: no answer is not evidence of a free
    // generation, so the question fails rather than answering "free".
    let e = publisher
        .holds("keys/rs/1")
        .expect_err("no storage must not read as free");
    assert!(e.to_string().contains("no storage answers"), "{e}");

    let svc =
        KeyService::new(SigningKey::generate(), "key-service").with_write_suite(WriteSuite::V1);
    let resolver = FixedAudience(vec![recipient("coalition-air/a").member]);
    let mut daemon = Daemon::new(svc, resolver, publisher);
    let out = daemon.sweep(&["rs".to_string()]);
    assert!(
        matches!(
            &out[0],
            SweepOutcome::Failed {
                stage: FailureStage::Rotate,
                ..
            }
        ),
        "{out:?}"
    );
    assert!(
        rx.recv_timeout(Duration::from_secs(2)).is_err(),
        "nothing may be put on keys/** when storage cannot be asked"
    );
}

#[test]
fn storage_slower_than_the_deadline_is_not_read_as_free() {
    let port: u16 = 47454;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let _q = router
        .declare_queryable("keys/**")
        .complete(true)
        .callback(|query| {
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_secs(3));
                drop(query);
            });
        })
        .wait()
        .expect("declare queryable");
    let _status = storage_status(&router, "keys", "keys/**");
    let publisher = ZenohBundlePublisher::connect(client_connect(port)).expect("connect");
    std::thread::sleep(Duration::from_millis(1500));

    let asked = Instant::now();
    let answer = publisher.holds_within("keys/rs/1", Duration::from_secs(1));
    let took = asked.elapsed();
    let e = answer.expect_err(&format!(
        "a query that did not finish must not read as free (answered after {took:?})"
    ));
    assert!(e.to_string().contains("did not finish"), "{e}");
}

#[test]
fn a_complete_storage_for_the_asked_release_set_answers() {
    let port: u16 = 47455;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    // A complete storage for one release-set only: it holds generation 1.
    let (svc, bundles) = minted("rs", 1);
    let stored = bundles[0].clone();
    let _q = router
        .declare_queryable("keys/rs/**")
        .complete(true)
        .callback(move |query| {
            if query.key_expr().as_str() == "keys/rs/1" {
                let _ = query.reply("keys/rs/1", stored.clone()).wait();
            }
        })
        .wait()
        .expect("declare queryable");
    let _status = storage_status(&router, "keys-rs", "keys/rs/**");
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    assert!(publisher.holds("keys/rs/1").expect("ask storage"));
    assert!(!publisher.holds("keys/rs/2").expect("ask storage"));
}

#[test]
fn a_storage_for_another_release_set_only_is_not_read_as_storage_answering() {
    let port: u16 = 47456;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let _q = router
        .declare_queryable("keys/other/**")
        .complete(true)
        .callback(|_query| {})
        .wait()
        .expect("declare queryable");
    let _status = storage_status(&router, "keys-other", "keys/other/**");
    let publisher = ZenohBundlePublisher::connect(client_connect(port)).expect("connect");
    std::thread::sleep(Duration::from_millis(1500));

    let e = publisher
        .holds_within("keys/rs/1", Duration::from_secs(2))
        .expect_err("another set's storage must not read as free");
    assert!(e.to_string().contains("no storage answers"), "{e}");
    // The same storage answers for its own set.
    assert!(!publisher.holds("keys/other/1").expect("ask storage"));
}

#[test]
fn a_storage_not_declared_complete_is_not_read_as_storage_answering() {
    let port: u16 = 47457;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let _all = router
        .declare_queryable("keys/**")
        .callback(|_query| {})
        .wait()
        .expect("declare queryable");
    let _set = router
        .declare_queryable("keys/rs/**")
        .callback(|_query| {})
        .wait()
        .expect("declare queryable");
    let publisher = ZenohBundlePublisher::connect(client_connect(port)).expect("connect");
    std::thread::sleep(Duration::from_millis(1500));

    let e = publisher
        .holds_within("keys/rs/1", Duration::from_secs(2))
        .expect_err("a storage not declared complete must not read as free");
    assert!(e.to_string().contains("no storage answers"), "{e}");
}

// Another session on the router declaring a complete queryable over the set's
// key space, answering every query with `answer`.
fn other_queryable(
    port: u16,
    answer: impl Fn(&zenoh::query::Query) + Send + Sync + 'static,
) -> (zenoh::Session, zenoh::query::Queryable<()>) {
    let other = zenoh::open(client_connect(port))
        .wait()
        .expect("open other session");
    let q = other
        .declare_queryable("keys/rs/**")
        .complete(true)
        .callback(move |query| answer(&query))
        .wait()
        .expect("declare other queryable");
    (other, q)
}

// The core storage on the router: complete over keys/**, holding `held` (a
// topic and its payload) and answering every other key with nothing, and the
// router's storage status listing it.
fn core_storage(
    router: &zenoh::Session,
    held: Option<(&'static str, Vec<u8>)>,
) -> (zenoh::query::Queryable<()>, zenoh::query::Queryable<()>) {
    let status = storage_status(router, "keys", "keys/**");
    let storage = router
        .declare_queryable("keys/**")
        .complete(true)
        .callback(move |query| {
            if let Some((topic, payload)) = &held {
                if query.key_expr().as_str() == *topic {
                    let _ = query.reply(*topic, payload.clone()).wait();
                }
            }
        })
        .wait()
        .expect("declare core storage");
    (storage, status)
}

#[test]
fn another_queryable_answering_a_genuine_bundle_is_ignored() {
    let port: u16 = 47458;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let _core = core_storage(&router, None);
    let (svc, bundles) = minted("rs", 1);
    // A replay of this key service's own bundle for the asked topic, from a
    // queryable other than the core storage.
    let replay = bundles[0].clone();
    let _other = other_queryable(port, move |q| {
        let _ = q.reply(q.key_expr().clone(), replay.clone()).wait();
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    assert!(!publisher.holds("keys/rs/1").expect("ask storage"));
    assert!(publisher.storage_answers_ignored() > 0);
}

#[test]
fn another_queryable_answering_an_error_is_ignored() {
    let port: u16 = 47459;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let _core = core_storage(&router, None);
    let (svc, _) = minted("rs", 1);
    let _other = other_queryable(port, |q| {
        let _ = q.reply_err(b"refused".to_vec()).wait();
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    assert!(!publisher.holds("keys/rs/1").expect("ask storage"));
    assert!(publisher.storage_answers_ignored() > 0);
}

#[test]
fn another_queryable_answering_a_forged_or_other_topic_bundle_is_ignored() {
    let port: u16 = 47460;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let _core = core_storage(&router, None);
    let (svc, bundles) = minted("rs", 2);
    // Signed by another key, for the asked topic.
    let (_, forged) = minted("rs", 1);
    let forged = forged[0].clone();
    // This key service's own bundle, for another generation.
    let other_topic = bundles[1].clone();
    let _forger = other_queryable(port, move |q| {
        let _ = q.reply(q.key_expr().clone(), forged.clone()).wait();
    });
    let _replayer = other_queryable(port, move |q| {
        let _ = q.reply(q.key_expr().clone(), other_topic.clone()).wait();
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    assert!(!publisher.holds("keys/rs/1").expect("ask storage"));
    assert!(publisher.storage_answers_ignored() >= 2);
}

#[test]
fn the_core_storage_answering_a_genuine_bundle_reads_as_stored() {
    let port: u16 = 47461;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, bundles) = minted("rs", 1);
    let (_, forged) = minted("rs", 1);
    let forged = forged[0].clone();
    let _core = core_storage(&router, Some(("keys/rs/1", bundles[0].clone())));
    // Another queryable answering errors, or another bundle on the same key,
    // does not change or replace the core's answer.
    let _other = other_queryable(port, |q| {
        let _ = q.reply_err(b"refused".to_vec()).wait();
    });
    let _forger = other_queryable(port, move |q| {
        let _ = q.reply(q.key_expr().clone(), forged.clone()).wait();
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    for _ in 0..3 {
        assert!(publisher.holds("keys/rs/1").expect("ask storage"));
    }
}

#[test]
fn the_core_storage_answering_what_does_not_verify_is_an_error() {
    let port: u16 = 47462;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, bundles) = minted("rs", 2);
    let (_, forged) = minted("rs", 1);
    let forged = forged[0].clone();
    let other_topic = bundles[1].clone();
    let _core = router
        .declare_queryable("keys/**")
        .complete(true)
        .callback(move |query| match query.key_expr().as_str() {
            // Signed by another key.
            "keys/rs/1" => {
                let _ = query.reply("keys/rs/1", forged.clone()).wait();
            }
            // This key service's generation 2 bundle, stored on generation 3.
            "keys/rs/3" => {
                let _ = query.reply("keys/rs/3", other_topic.clone()).wait();
            }
            // Not a bundle.
            "keys/rs/4" => {
                let _ = query.reply("keys/rs/4", b"stored".to_vec()).wait();
            }
            _ => {}
        })
        .wait()
        .expect("declare core storage");
    let _status = storage_status(&router, "keys", "keys/**");
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    for topic in ["keys/rs/1", "keys/rs/3", "keys/rs/4"] {
        let e = publisher
            .holds(topic)
            .expect_err("a core answer that does not verify must not read as stored");
        assert!(
            e.to_string().contains("other than a bundle"),
            "{topic}: {e}"
        );
    }
    // Without the check, no stored bundle counts.
    let unchecked = ZenohBundlePublisher::connect(client_connect(port)).expect("connect");
    std::thread::sleep(Duration::from_millis(1500));
    assert!(unchecked.holds("keys/rs/1").is_err());
}

#[test]
fn stored_bundles_are_read_only_from_the_core_storage() {
    let port: u16 = 47463;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, bundles) = minted("rs", 2);
    // The core storage holds generation 1 only.
    let held = bundles[0].clone();
    let _core = router
        .declare_queryable("keys/**")
        .complete(true)
        .callback(move |q| {
            if q.key_expr().as_str() == "keys/rs/*" {
                let _ = q.reply("keys/rs/1", held.clone()).wait();
            }
        })
        .wait()
        .expect("declare core storage");
    // Another queryable offers this key service's own generation 2 bundle, a
    // replay the core storage does not hold, on its own key and on the core's.
    let replay = bundles[1].clone();
    let _other = other_queryable(port, move |q| {
        let _ = q.reply("keys/rs/2", replay.clone()).wait();
        let _ = q.reply("keys/rs/1", replay.clone()).wait();
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    let stored = publisher.stored("rs").expect("read stored bundles");
    assert_eq!(stored, vec![bundles[0].clone()]);
    assert!(publisher.storage_answers_ignored() >= 2);
}

#[test]
fn with_no_router_stored_bundles_are_not_read() {
    let port: u16 = 47464;
    let peer = zenoh::open(peer_listen(port)).wait().expect("open peer");
    let (_, bundles) = minted("rs", 1);
    let held = bundles[0].clone();
    let _q = peer
        .declare_queryable("keys/**")
        .complete(true)
        .callback(move |q| {
            let _ = q.reply("keys/rs/1", held.clone()).wait();
        })
        .wait()
        .expect("declare queryable");
    let publisher = ZenohBundlePublisher::connect(peer_connect(port)).expect("connect");
    std::thread::sleep(Duration::from_millis(1500));

    let e = publisher
        .stored("rs")
        .expect_err("a session with no router must not read stored bundles");
    assert!(e.to_string().contains("connected to no router"), "{e}");
}

#[test]
fn the_core_storage_withdrawn_while_another_complete_queryable_is_routed_is_an_error() {
    let port: u16 = 47465;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, bundles) = minted("rs", 1);
    let core = core_storage(&router, None);
    // Another complete queryable over the set, answering with a replay of
    // this key service's own bundle.
    let replay = bundles[0].clone();
    let _other = other_queryable(port, move |q| {
        let _ = q.reply(q.key_expr().clone(), replay.clone()).wait();
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));
    assert!(!publisher.holds("keys/rs/1").expect("ask storage"));

    // The core storage goes away; the other queryable stays routed.
    drop(core);
    std::thread::sleep(Duration::from_millis(500));
    let e = publisher
        .holds("keys/rs/1")
        .expect_err("with the core storage gone, no answer must not read as free");
    assert!(e.to_string().contains("core storage"), "{e}");
}

#[test]
fn with_no_core_storage_another_complete_queryable_is_not_read_as_free() {
    let port: u16 = 47466;
    let _router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, _) = minted("rs", 1);
    let _silent = other_queryable(port, |_q| {});
    let _refusing = other_queryable(port, |q| {
        let _ = q.reply_err(b"refused".to_vec()).wait();
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    let e = publisher
        .holds("keys/rs/1")
        .expect_err("another queryable alone must not read as free");
    assert!(e.to_string().contains("core storage"), "{e}");
}

#[test]
fn a_storage_status_from_another_session_is_ignored() {
    let port: u16 = 47467;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, _) = minted("rs", 1);
    // Another session answers on the router's storage status key and offers a
    // complete queryable over the set.
    let (other, _q) = other_queryable(port, |_q| {});
    let at = format!(
        "@/{}/router/status/plugins/storage_manager/storages/keys",
        router.zid()
    );
    let _status = other
        .declare_queryable(at.clone())
        .callback(move |q| {
            let _ = q
                .reply(
                    at.clone(),
                    r#"{"key_expr":"keys/**","volume":{"id":"memory"}}"#,
                )
                .wait();
        })
        .wait()
        .expect("declare status");
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    let e = publisher
        .holds("keys/rs/1")
        .expect_err("a status answer from another session must not read as free");
    assert!(e.to_string().contains("core storage"), "{e}");
    assert!(publisher.storage_answers_ignored() > 0);
}

#[test]
fn a_core_storage_for_another_release_set_only_is_not_read_as_free() {
    let port: u16 = 47468;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, _) = minted("rs", 1);
    let _core = router
        .declare_queryable("keys/other/**")
        .complete(true)
        .callback(|_q| {})
        .wait()
        .expect("declare core storage");
    let _status = storage_status(&router, "keys-other", "keys/other/**");
    let _other = other_queryable(port, |_q| {});
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    let e = publisher
        .holds("keys/rs/1")
        .expect_err("a core storage for another set must not read as free");
    assert!(e.to_string().contains("core storage"), "{e}");
}

#[test]
fn a_core_storage_not_declared_complete_is_still_asked() {
    let port: u16 = 47469;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, bundles) = minted("rs", 1);
    let held = bundles[0].clone();
    let _core = router
        .declare_queryable("keys/**")
        .callback(move |q| {
            if q.key_expr().as_str() == "keys/rs/1" {
                let _ = q.reply("keys/rs/1", held.clone()).wait();
            }
        })
        .wait()
        .expect("declare core storage");
    let _status = storage_status(&router, "keys", "keys/**");
    let _other = other_queryable(port, |_q| {});
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    assert!(publisher.holds("keys/rs/1").expect("ask storage"));
    assert!(!publisher.holds("keys/rs/2").expect("ask storage"));
}

#[test]
fn a_core_storage_that_comes_up_while_the_query_is_in_flight_is_not_read_as_free() {
    let port: u16 = 47470;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, _) = minted("rs", 1);
    // Another complete queryable over the set holds each query open for a
    // while, then finishes with no answer.
    let _slow = other_queryable(port, |q| {
        let q = q.clone();
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(1500));
            drop(q);
        });
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    // The core storage comes up after the query is sent and is routed when it
    // ends.
    let late = router.clone();
    let up = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        core_storage(&late, None)
    });
    let answer = publisher.holds("keys/rs/1");
    let _core = up.join().expect("core storage thread");
    let e = answer.expect_err("a core storage that was not asked must not read as free");
    assert!(e.to_string().contains("core storage"), "{e}");
}

#[test]
fn the_core_storage_withdrawn_while_the_query_is_in_flight_is_an_error() {
    let port: u16 = 47471;
    let router = zenoh::open(router_listen(port))
        .wait()
        .expect("open router");
    let (svc, _) = minted("rs", 1);
    let core = core_storage(&router, None);
    // Another complete queryable over the set holds each query open for a
    // while, then finishes with no answer.
    let _slow = other_queryable(port, |q| {
        let q = q.clone();
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(1500));
            drop(q);
        });
    });
    let publisher = ZenohBundlePublisher::connect(client_connect(port))
        .expect("connect")
        .with_own_bundle_check(own_check(&svc));
    std::thread::sleep(Duration::from_millis(1500));

    // The core storage and its status are routed when the query is sent and
    // go away before it ends.
    let gone = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        drop(core);
    });
    let answer = publisher.holds("keys/rs/1");
    gone.join().expect("withdraw thread");
    let e = answer.expect_err("a core storage gone when the query ends must not read as free");
    assert!(e.to_string().contains("core storage"), "{e}");
}
