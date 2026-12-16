//! The native-Zenoh `BundlePublisher` — E1's write onto the fabric.
//!
//! `KeyService::rotate` hands a fully-assembled, signed bundle and its
//! `keys/<release-set>/<generation>` topic to a `BundlePublisher`; this is the
//! production impl, a thin wrapper over a live Zenoh session that PUTs the bytes
//! unchanged. Publishing is the ONLY thing that touches the fabric — the crypto is
//! already done and the bundle is self-authenticating (key-service signature +
//! the write-side ACL on `keys/**`), so the transport carries opaque bytes and the
//! router is never in the trust path (design §2, brokerless).
//!
//! Synchronous by construction: Zenoh 1.x's `.wait()` API runs the session without
//! an async runtime, matching the daemon's simple poll-and-publish loop.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use grant_crypto::service::{BundlePublisher, ServiceError};
use grant_crypto::KeyBundle;

use crate::daemon::GenerationStore;
use zenoh::query::{ConsolidationMode, Querier, QueryTarget};
use zenoh::{Session, Wait};

/// How long [`ZenohBundlePublisher::holds`] waits for storage to finish answering.
pub const STORAGE_ANSWER_TIMEOUT: Duration = Duration::from_secs(10);

/// Says whether a bundle read back from storage is one this key service
/// signed. [`ZenohBundlePublisher::holds`] counts a stored bundle only when it
/// passes this check.
pub type OwnBundleCheck = Box<dyn Fn(&KeyBundle) -> bool + Send + Sync>;

/// A `BundlePublisher` backed by a live Zenoh session.
pub struct ZenohBundlePublisher {
    session: Session,
    /// One querier per release-set, on `keys/<rs>/**` with target
    /// `AllComplete`, declared on the first question about that set and kept for
    /// the session's lifetime. Its matching status says whether a complete
    /// queryable covering the set's key space is routed to this session: a
    /// complete `keys/**` storage or a complete `keys/<rs>/**` storage. A
    /// storage for another set, or one not declared complete, does not count.
    storage: Mutex<HashMap<String, Querier<'static>>>,
    /// Decides whether the core storage's answer is a bundle this key service
    /// signed. Unset, no stored bundle counts and `holds` answers `Err`.
    own_bundle: Option<OwnBundleCheck>,
    /// Answers to `holds` and `stored` queries from any replier other than the
    /// router this session is connected to: ignored, and counted here.
    ignored_answers: AtomicU64,
}

/// How often a newly declared querier's matching status is read again while
/// the router's answer to its interest may still be on its way.
const MATCHING_POLL: Duration = Duration::from_millis(50);

/// The storage manager's status of each storage it runs, below a router's
/// `@/<zid>/router/` admin space: a JSON object carrying the storage's
/// `key_expr`.
const STORAGE_STATUS: &str = "status/plugins/storage_manager/storages/*";

/// How long the router's storage status is waited for.
const STORAGE_STATUS_TIMEOUT: Duration = Duration::from_secs(2);

/// The release-set and generation of a `keys/<rs>/<gen>` topic.
fn release_set_of(topic: &str) -> Option<(&str, u64)> {
    let rest = topic.strip_prefix("keys/")?;
    let (rs, generation) = rest.rsplit_once('/')?;
    let generation = generation.parse().ok()?;
    (!rs.is_empty()).then_some((rs, generation))
}

impl ZenohBundlePublisher {
    /// Wrap an already-open session (the daemon shares one session for its lifetime).
    pub fn new(session: Session) -> Result<Self, ServiceError> {
        Ok(Self {
            session,
            storage: Mutex::new(HashMap::new()),
            own_bundle: None,
            ignored_answers: AtomicU64::new(0),
        })
    }

    /// Set the check that decides whether a bundle the core storage answers
    /// with is one this key service signed.
    pub fn with_own_bundle_check(mut self, check: OwnBundleCheck) -> Self {
        self.own_bundle = Some(check);
        self
    }

    /// Answers to `holds` and `stored` queries that came from a replier other
    /// than the router this session is connected to, and were ignored, since
    /// start.
    pub fn storage_answers_ignored(&self) -> u64 {
        self.ignored_answers.load(Ordering::Relaxed)
    }

    /// Open a session from a Zenoh config and wrap it. On the fleet this config
    /// carries the key-service's mTLS identity and the router endpoints; failure to
    /// connect is a `Publish` error (nothing was ever put).
    pub fn connect(config: zenoh::Config) -> Result<Self, ServiceError> {
        let session = zenoh::open(config)
            .wait()
            .map_err(|e| ServiceError::Publish(format!("open session: {e}")))?;
        Self::new(session)
    }

    /// The bundles the fabric's `keys/**` storage holds for `rs`, as raw
    /// payloads, one per generation. Used on a release-set's first sweep so a
    /// restarted daemon continues from what it published before. An empty
    /// answer is not an error: a new release-set has no bundles yet.
    ///
    /// Only the core storage's replies are read: those from the router this
    /// session is connected to. Replies from any other queryable are ignored
    /// and counted ([`Self::storage_answers_ignored`]). `Err` when the session
    /// is connected to no router.
    pub fn stored(&self, rs: &str) -> Result<Vec<Vec<u8>>, ServiceError> {
        let routers = self.routers();
        if routers.is_empty() {
            return Err(ServiceError::Publish(format!(
                "no stored bundles read for {rs}: this session is connected to no router"
            )));
        }
        let replies = self
            .session
            .get(format!("keys/{rs}/*"))
            .target(QueryTarget::AllComplete)
            // Every reply reaches the replier check: merging replies on the
            // same key could let another queryable's reply stand in for the
            // core storage's.
            .consolidation(ConsolidationMode::None)
            .wait()
            .map_err(|e| ServiceError::Publish(format!("get keys/{rs}/*: {e}")))?;
        let mut out = Vec::new();
        while let Ok(Some(reply)) = replies.recv_timeout(std::time::Duration::from_secs(10)) {
            if !self.is_core_reply(&reply, &routers) {
                continue;
            }
            if let Ok(sample) = reply.result() {
                out.push(sample.payload().to_bytes().to_vec());
            }
        }
        Ok(out)
    }

    /// The routers this session is connected to.
    fn routers(&self) -> Vec<zenoh::session::ZenohId> {
        self.session.info().routers_zid().wait().collect()
    }

    /// Whether `reply` came from one of `routers`; a reply from anyone else is
    /// counted as ignored.
    fn is_core_reply(
        &self,
        reply: &zenoh::query::Reply,
        routers: &[zenoh::session::ZenohId],
    ) -> bool {
        let core = reply
            .replier_id()
            .is_some_and(|id| routers.contains(&id.zid()));
        if !core {
            self.ignored_answers.fetch_add(1, Ordering::Relaxed);
        }
        core
    }

    /// Whether storage holds a bundle on exactly `topic`, waiting up to
    /// [`STORAGE_ANSWER_TIMEOUT`].
    pub fn holds(&self, topic: &str) -> Result<bool, ServiceError> {
        self.holds_within(topic, STORAGE_ANSWER_TIMEOUT)
    }

    /// Whether storage holds a bundle on exactly `topic` (`keys/<rs>/<gen>`).
    ///
    /// Only the core storage's answer decides: a reply from the router this
    /// session is connected to. Replies and errors from any other queryable
    /// are ignored and counted ([`Self::storage_answers_ignored`]).
    ///
    /// `Ok(true)` when the core storage answers with a bundle this key service
    /// signed (the [`OwnBundleCheck`]) for exactly that release-set and
    /// generation. `Ok(false)` only when a complete queryable covering the
    /// release-set's key space (`keys/<rs>/**`, or wider) is routed to this
    /// session, the query finished within `timeout` with no answer from the
    /// core storage, and the core storage is routed both when the query is
    /// sent and when it ends: each time, the router this session is connected
    /// to reports, in its own storage status, a storage covering the set. The
    /// query is sent to every queryable on the topic, so the core storage is
    /// asked whether or not it is declared complete. `Err` when no complete
    /// queryable covering the set is routed (one for another set, or one not
    /// declared complete, does not count), when the core storage is not routed
    /// when the query is sent or when it ends, when the session is connected
    /// to no router, when the query did not finish within `timeout`, when the
    /// core storage answered with an error, or when its answer is not a bundle
    /// this key service signed for that topic.
    pub fn holds_within(&self, topic: &str, timeout: Duration) -> Result<bool, ServiceError> {
        let deadline = Instant::now() + timeout;
        let (rs, generation) = release_set_of(topic).ok_or_else(|| {
            ServiceError::Publish(format!(
                "{topic} is not a keys/<release-set>/<generation> topic"
            ))
        })?;
        let space = format!("keys/{rs}/**");
        let routed = {
            let mut queriers = self
                .storage
                .lock()
                .map_err(|_| ServiceError::Publish(format!("querier {space}: lock poisoned")))?;
            let fresh = !queriers.contains_key(rs);
            if fresh {
                let querier = self
                    .session
                    .declare_querier(space.clone())
                    .target(QueryTarget::AllComplete)
                    .wait()
                    .map_err(|e| ServiceError::Publish(format!("declare querier {space}: {e}")))?;
                queriers.insert(rs.to_string(), querier);
            }
            let querier = &queriers[rs];
            let matching = || -> Result<bool, ServiceError> {
                Ok(querier
                    .matching_status()
                    .wait()
                    .map_err(|e| ServiceError::Publish(format!("matching status {space}: {e}")))?
                    .matching())
            };
            // A querier declared just now may be read before the router's
            // answer to its interest arrives: read it again until the deadline.
            let mut routed = matching()?;
            while fresh && !routed && Instant::now() + MATCHING_POLL < deadline {
                std::thread::sleep(MATCHING_POLL);
                routed = matching()?;
            }
            routed
        };
        if !routed {
            return Err(ServiceError::Publish(format!(
                "no storage answers for {topic}: no complete queryable covering {space} is routed to this session"
            )));
        }
        // The daemon waits on its own deadline; zenoh's query timeout sits a
        // second after the caller's timeout. A query that finishes before the
        // deadline therefore finished because every routed complete queryable
        // sent its final, never because zenoh gave up on it.
        let routers = self.routers();
        if routers.is_empty() {
            return Err(ServiceError::Publish(format!(
                "no storage answers for {topic}: this session is connected to no router"
            )));
        }
        // The core storage must be routed when the query is sent, so that it
        // is asked, and again when the query ends.
        if !self.core_storage_covers(&space, &routers)? {
            return Err(ServiceError::Publish(format!(
                "no storage answers for {topic}: the core storage covering {space} is not routed when the query is sent"
            )));
        }
        let replies = self
            .session
            .get(topic.to_string())
            // Sent to every queryable on the topic, so the core storage is
            // asked whether or not it is declared complete.
            .target(QueryTarget::All)
            // Every reply reaches the replier check below: merging replies on
            // the same key could let another queryable's reply stand in for
            // the core storage's.
            .consolidation(ConsolidationMode::None)
            .timeout(timeout + Duration::from_secs(1))
            .wait()
            .map_err(|e| ServiceError::Publish(format!("get {topic}: {e}")))?;
        loop {
            match replies.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
                Ok(Some(reply)) => {
                    if !self.is_core_reply(&reply, &routers) {
                        continue;
                    }
                    return match reply.result() {
                        Ok(sample) => {
                            self.own_bundle_on(topic, rs, generation, &sample.payload().to_bytes())
                        }
                        Err(e) => Err(ServiceError::Publish(format!(
                            "get {topic}: storage answered with an error: {e:?}"
                        ))),
                    };
                }
                // The query finished with no answer from the core storage.
                // A query that reached no storage finishes the same way, so
                // the topic reads as free only if the router this session is
                // connected to still serves a storage covering the set.
                Err(_) => {
                    return if self.core_storage_covers(&space, &routers)? {
                        Ok(false)
                    } else {
                        Err(ServiceError::Publish(format!(
                            "no storage answers for {topic}: the core storage covering {space} was not routed when the query finished"
                        )))
                    };
                }
                Ok(None) => {
                    return Err(ServiceError::Publish(format!(
                        "get {topic}: storage did not finish answering within {timeout:?}"
                    )))
                }
            }
        }
    }

    /// Whether one of `routers` serves a storage whose key expression covers
    /// `space`, read from that router's storage status. Only status answers
    /// from the router they describe count; others are ignored and counted.
    fn core_storage_covers(
        &self,
        space: &str,
        routers: &[zenoh::session::ZenohId],
    ) -> Result<bool, ServiceError> {
        let space = zenoh::key_expr::KeyExpr::try_from(space)
            .map_err(|e| ServiceError::Publish(format!("{space}: {e}")))?;
        for router in routers {
            let status = format!("@/{router}/router/{STORAGE_STATUS}");
            let replies = self
                .session
                .get(status.clone())
                .consolidation(ConsolidationMode::None)
                .timeout(STORAGE_STATUS_TIMEOUT)
                .wait()
                .map_err(|e| ServiceError::Publish(format!("get {status}: {e}")))?;
            let deadline = Instant::now() + STORAGE_STATUS_TIMEOUT;
            while let Ok(Some(reply)) =
                replies.recv_timeout(deadline.saturating_duration_since(Instant::now()))
            {
                if reply.replier_id().map(|id| id.zid()) != Some(*router) {
                    self.ignored_answers.fetch_add(1, Ordering::Relaxed);
                    continue;
                }
                let Ok(sample) = reply.result() else { continue };
                let Ok(storage) =
                    serde_json::from_slice::<serde_json::Value>(&sample.payload().to_bytes())
                else {
                    continue;
                };
                let covers = storage
                    .get("key_expr")
                    .and_then(|k| k.as_str())
                    .and_then(|k| zenoh::key_expr::KeyExpr::try_from(k).ok())
                    .is_some_and(|k| k.includes(&space));
                if covers {
                    return Ok(true);
                }
            }
        }
        Ok(false)
    }

    /// `Ok(true)` when `payload` is a bundle this key service signed for
    /// exactly `rs` and `generation`; `Err` otherwise.
    fn own_bundle_on(
        &self,
        topic: &str,
        rs: &str,
        generation: u64,
        payload: &[u8],
    ) -> Result<bool, ServiceError> {
        let own = match (
            &self.own_bundle,
            serde_json::from_slice::<KeyBundle>(payload),
        ) {
            (Some(check), Ok(b)) => b.rs == rs && b.gen == generation && check(&b),
            _ => false,
        };
        if own {
            Ok(true)
        } else {
            Err(ServiceError::Publish(format!(
                "get {topic}: storage answered with something other than a bundle this key service signed for {topic}"
            )))
        }
    }

    /// Close the session, flushing any in-flight publications.
    pub fn close(self) -> Result<(), ServiceError> {
        self.session
            .close()
            .wait()
            .map_err(|e| ServiceError::Publish(format!("close session: {e}")))
    }
}

impl BundlePublisher for ZenohBundlePublisher {
    fn publish(&self, topic: &str, payload: &[u8]) -> Result<(), ServiceError> {
        self.session
            .put(topic.to_string(), payload.to_vec())
            .wait()
            .map_err(|e| ServiceError::Publish(format!("put {topic}: {e}")))
    }
}

impl GenerationStore for ZenohBundlePublisher {
    fn holds(&self, topic: &str) -> Result<bool, ServiceError> {
        ZenohBundlePublisher::holds(self, topic)
    }
}
