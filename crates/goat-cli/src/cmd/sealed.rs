//! The grant-keyed (supplemental) encryption glue for `goat pub --sealed` and
//! `goat sub --open` — the machine-plane read cut that travels WITH the data
//! (ADR 1094/1102, docs/design/grant-keyed-encryption.md).
//!
//! What it does, and what it is NOT:
//! - It fetches the release-set's key bundles off `keys/<rs>/**`, **verifies
//!   each signer's SVID against a SPIRE trust bundle** (fail-closed — a bundle
//!   from an untrusted signer is dropped, never used to wrap or open), unwraps
//!   the caller's OWN slot with the profile's enrollment key, and seals/opens.
//! - The unwrap key is the profile's own `mtls.key.pem`; the member id is the
//!   profile cert's slot anchor (CN). No new key material, no new trust surface
//!   — the enrollment identity IS the recipient identity by design.
//! - It does NOT invent a fabric session: the caller passes the already-open
//!   `goat` zenoh session (the same mTLS path every other pub/sub op uses).
//!
//! The signer trust inputs (the SPIRE bundle, trust domain, key-service SPIFFE
//! id) are goatnet config, not per-user secrets; they arrive as flags. A future
//! step folds them into the profile so `--sealed`/`--open` need no flags on a
//! goatnet that ships them in the bundle.

use std::time::Duration;

use std::path::{Path, PathBuf};

use grant_crypto::datapath::{
    acquire_stream_key_with, decode_message, encode_message, Context, KeyStore,
};
use grant_crypto::pqc::{HybridSecret, HYBRID_SEED_LEN};
use grant_crypto::{KeyBundle, MemberKeys, SUITE_V2};
use grant_keyd::svid::{verify_bundle_self, SvidValidator, TrustBundle};
use p256::SecretKey;

use crate::profile::Profile;

/// The signer-trust inputs for a sealed op (the same set the grant-keyd
/// examples take). `key_service_id` defaults to `spiffe://<trust_domain>/grant-keyd`.
pub struct SealTrust {
    pub spire_bundle: String,
    pub trust_domain: String,
    pub key_service_id: String,
}

impl SealTrust {
    /// Resolve the trust inputs from flags. `key_service_id` defaults to the
    /// conventional `spiffe://<td>/grant-keyd` when not given.
    pub fn from_flags(
        spire_bundle: Option<String>,
        trust_domain: Option<String>,
        key_service_id: Option<String>,
    ) -> anyhow::Result<Self> {
        let spire_bundle = spire_bundle.ok_or_else(|| {
            anyhow::anyhow!(
                "--sealed/--open needs the key service's SPIRE trust bundle: pass \
                 --key-service-bundle <spire-root.pem> (the bundle grant-keyd signs with; \
                 on a goatnet's Thor it is the grant-keyd spire-bundle.pem)"
            )
        })?;
        let trust_domain = trust_domain.ok_or_else(|| {
            anyhow::anyhow!("--sealed/--open needs --trust-domain <td> (e.g. zagros.goat.example)")
        })?;
        let key_service_id =
            key_service_id.unwrap_or_else(|| format!("spiffe://{trust_domain}/grant-keyd"));
        Ok(Self {
            spire_bundle,
            trust_domain,
            key_service_id,
        })
    }

    fn validator(&self) -> anyhow::Result<SvidValidator> {
        // The authored message below used to never fire for a missing/
        // unreadable bundle file: `?` on the read short-circuited BEFORE
        // `.map_err()` got a chance to run (map_err only wrapped
        // `from_pem`'s own error), so a missing file surfaced as a bare,
        // unattributed io::Error instead of naming the path.
        use anyhow::Context;
        let pem = std::fs::read_to_string(&self.spire_bundle)
            .with_context(|| format!("read SPIRE bundle {}", self.spire_bundle))?;
        let bundle = TrustBundle::from_pem(&pem).map_err(|e| {
            anyhow::anyhow!("load key-service SPIRE bundle {}: {e:?}", self.spire_bundle)
        })?;
        Ok(SvidValidator::new(self.trust_domain.clone(), bundle))
    }
}

/// The caller's own member identity for a sealed op: its slot anchor (cert CN),
/// its enrollment private key, and its suite v2 hybrid key when it holds one, all
/// from the active profile.
pub struct SelfMember {
    pub anchor: String,
    pub secret: SecretKey,
    /// The hybrid key from the profile's seed file; `None` when there is no file.
    pub hybrid: Option<HybridSecret>,
    /// Where the seed is read from, for the error that names it.
    pub seed_path: PathBuf,
}

impl SelfMember {
    pub fn from_profile(profile: &Profile) -> anyhow::Result<Self> {
        let anchor = crate::cmd::pubsub::own_anchor(profile).ok_or_else(|| {
            anyhow::anyhow!(
                "your profile cert carries no slot anchor (32-hex CN) — the sealed data path \
                 keys the audience on the slot anchor, so a legacy/shared cert cannot participate"
            )
        })?;
        let pem = {
            use anyhow::Context;
            std::fs::read_to_string(profile.key_path())
                .with_context(|| format!("read {}", profile.key_path().display()))?
        };
        let secret = load_secret(&pem).ok_or_else(|| {
            anyhow::anyhow!(
                "could not read a P-256 private key from {} — the enrollment key is the unwrap key",
                profile.key_path().display()
            )
        })?;
        let seed_path = profile.hybrid_seed_path();
        let hybrid = load_hybrid_seed(&seed_path)?;
        Ok(Self {
            anchor,
            secret,
            hybrid,
            seed_path,
        })
    }

    /// The keys a slot of either suite opens with.
    pub fn keys(&self) -> MemberKeys<'_> {
        MemberKeys {
            p256: &self.secret,
            hybrid: self.hybrid.as_ref(),
        }
    }

    /// The error for a suite v2 slot this member cannot open for want of its seed.
    fn no_seed(&self, rs: &str, gen: u64) -> anyhow::Error {
        anyhow::anyhow!(
            "{NO_HYBRID_SEED}: generation {gen} of release-set {rs} wraps your slot with suite \
             {SUITE_V2}, and {} does not exist. Generate your hybrid key with `grant-keyd \
             keypackage --seed-out {}` (mode 0600) and publish its package to the key service, \
             then retry",
            self.seed_path.display(),
            self.seed_path.display()
        )
    }
}

/// Names the failure of a reader that has a suite v2 slot and no hybrid seed.
pub const NO_HYBRID_SEED: &str = "no hybrid key seed";

/// Read the member's hybrid seed: `None` when the file does not exist; an error
/// when it is readable by anyone but its owner, or is not exactly a seed.
fn load_hybrid_seed(path: &Path) -> anyhow::Result<Option<HybridSecret>> {
    let meta = match std::fs::metadata(path) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => anyhow::bail!("read hybrid key seed {}: {e}", path.display()),
    };
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = meta.permissions().mode() & 0o777;
        if mode & 0o077 != 0 {
            anyhow::bail!(
                "hybrid key seed {} has mode {mode:03o}: it is the member's secret and must be \
                 readable by its owner only (chmod 600 {})",
                path.display(),
                path.display()
            );
        }
    }
    #[cfg(not(unix))]
    let _ = meta;
    let seed = std::fs::read(path)
        .map_err(|e| anyhow::anyhow!("read hybrid key seed {}: {e}", path.display()))?;
    if seed.len() != HYBRID_SEED_LEN {
        anyhow::bail!(
            "hybrid key seed {} is {} bytes, not {HYBRID_SEED_LEN}: it is not a seed written \
             by `grant-keyd keypackage`",
            path.display(),
            seed.len()
        );
    }
    let secret = HybridSecret::from_seed(&seed)
        .map_err(|e| anyhow::anyhow!("hybrid key seed {}: {e:?}", path.display()))?;
    Ok(Some(secret))
}

fn load_secret(pem: &str) -> Option<SecretKey> {
    use p256::pkcs8::DecodePrivateKey;
    SecretKey::from_pkcs8_pem(pem)
        .or_else(|_| SecretKey::from_sec1_pem(pem))
        .ok()
}

/// The release-set for a key: `rs ≡ producer anchor` = the leading segment.
/// Refuses a wildcard leading segment (the audience is per producer, so a
/// sealed op must name one concrete producer subtree).
pub fn release_set_of(key: &str) -> anyhow::Result<String> {
    let seg = key.split('/').next().unwrap_or("");
    if seg.is_empty() || seg.contains('*') {
        anyhow::bail!(
            "sealed pub/sub needs a concrete producer anchor as the first key segment \
             (rs ≡ producer); got {key:?}"
        );
    }
    Ok(seg.to_string())
}

/// Fetch + verify the release-set's key bundles off `keys/<rs>/**`. Only bundles
/// whose signer SVID chains to the SPIRE root are returned — fail-closed on the
/// trust anchor. `session.get` is the async goat path.
pub async fn fetch_verified_bundles(
    session: &zenoh::Session,
    rs: &str,
    trust: &SealTrust,
    router: &str,
) -> anyhow::Result<Vec<KeyBundle>> {
    let validator = trust.validator()?;
    let replies = session
        .get(format!("keys/{rs}/**"))
        .timeout(Duration::from_secs(10))
        .await
        .map_err(|e| crate::classify::classify_zenoh_err(e, router, "query key bundles"))?;
    let mut bundles = Vec::new();
    while let Ok(reply) = replies.recv_async().await {
        // Both drops below used to be totally silent — collapsing several
        // very different causes (a router ACL denial per F-177, a malformed
        // bundle, a version-skew wire-format mismatch) into one downstream
        // symptom: "fewer key bundles than expected, no idea why".
        let sample = match reply.result() {
            Ok(s) => s,
            Err(e) => {
                eprintln!("  reply error on keys/{rs}/**: {e:?} (a router ACL denial, F-177, reads this way too)");
                continue;
            }
        };
        let wire = sample.payload().to_bytes().to_vec();
        let bundle: KeyBundle = match serde_json::from_slice(&wire) {
            Ok(b) => b,
            Err(e) => {
                eprintln!(
                    "  skip undecodable key bundle on `{}`: {e}",
                    sample.key_expr().as_str()
                );
                continue;
            }
        };
        match verify_bundle_self(&bundle, &validator, &trust.key_service_id) {
            Ok(()) => bundles.push(bundle),
            Err(e) => eprintln!(
                "  reject key bundle {} gen={}: signer not trusted ({e:?})",
                bundle.rs, bundle.gen
            ),
        }
    }
    Ok(bundles)
}

/// Producer side: acquire the current DEK by unwrapping our own slot from the
/// newest verified bundle, seal `plaintext` for `keyexpr`, and return the
/// self-describing envelope wire bytes to PUT. Fail-closed when we hold no slot
/// (not in the audience) or no verified bundle exists.
pub async fn seal_for(
    session: &zenoh::Session,
    keyexpr: &str,
    plaintext: &[u8],
    me: &SelfMember,
    trust: &SealTrust,
    router: &str,
) -> anyhow::Result<Vec<u8>> {
    let rs = release_set_of(keyexpr)?;
    if rs != me.anchor {
        anyhow::bail!(
            "sealed publish must be under your own producer anchor {} (you are the release-set \
             member that holds the DEK); got a key under {rs:?}",
            me.anchor
        );
    }
    let bundles = fetch_verified_bundles(session, &rs, trust, router).await?;
    if bundles.is_empty() {
        anyhow::bail!(
            "no verified key bundle for release-set {rs:?} — is grant-keyd publishing keys/{rs}/**, \
             and are you in the audience? (grant yourself/your org first, then retry)"
        );
    }
    let mut sk = producer_key(&rs, &bundles, me)?;
    // seal_current, not seal: refuse if a newer generation exists for this
    // release set. This path re-fetches per message so it would be safe either
    // way, but the demonstrated path should be the correct one — a producer that
    // holds its key is the case F-498 is about.
    let env = sk
        .seal_current(Context(keyexpr), plaintext, &bundles)
        .map_err(|e| match e {
            grant_crypto::Error::Superseded => anyhow::anyhow!(
                "the key for {rs} was superseded while sealing — the owner changed who may read. \
                 Re-run to pick up the new generation."
            ),
            other => anyhow::anyhow!("seal: {other:?}"),
        })?;
    encode_message(&env).map_err(|e| anyhow::anyhow!("encode envelope: {e:?}"))
}

/// Consumer side: build a `KeyStore` admitting every slot we can open from the
/// verified bundles. `admitted()` reports how many generations we hold — zero
/// means every read will be DENIED (the expected outcome for a non-member).
pub async fn build_keystore(
    session: &zenoh::Session,
    rs: &str,
    me: &SelfMember,
    trust: &SealTrust,
    router: &str,
) -> anyhow::Result<(KeyStore, usize)> {
    let bundles = fetch_verified_bundles(session, rs, trust, router).await?;
    admit_all(&bundles, me)
}

/// The producer's stream key: its slot in the newest generation of `rs` that has
/// one, opened with whichever of its keys that slot's suite needs.
pub fn producer_key(
    rs: &str,
    bundles: &[KeyBundle],
    me: &SelfMember,
) -> anyhow::Result<grant_crypto::datapath::StreamKey> {
    let newest = bundles
        .iter()
        .filter(|b| b.rs == rs)
        .filter_map(|b| b.members.get(&me.anchor).map(|w| (b.gen, w)))
        .max_by_key(|(gen, _)| *gen);
    if let Some((gen, w)) = newest {
        if w.suite == SUITE_V2 && me.hybrid.is_none() {
            return Err(me.no_seed(rs, gen));
        }
    }
    acquire_stream_key_with(rs, bundles, &me.anchor, me.keys()).map_err(|e| {
        anyhow::anyhow!(
            "no slot for {} in any bundle — the producer must be in its own release-set audience: {e:?}",
            me.anchor
        )
    })
}

/// Admit every generation in which this member has a slot it can open. A suite v2
/// slot without the member's hybrid seed is reported by name and skipped, so the
/// generations it can open (suite v1 among them) still open; when it can open none
/// and at least one was skipped for the seed, that is the error.
pub fn admit_all(bundles: &[KeyBundle], me: &SelfMember) -> anyhow::Result<(KeyStore, usize)> {
    let mut store = KeyStore::new();
    let mut admitted = 0usize;
    let mut no_seed: Option<anyhow::Error> = None;
    for bundle in bundles {
        if let Some(w) = bundle.members.get(&me.anchor) {
            if w.suite == SUITE_V2 && me.hybrid.is_none() {
                let e = me.no_seed(&bundle.rs, bundle.gen);
                eprintln!("  bundle {} gen={}: {e}", bundle.rs, bundle.gen);
                no_seed.get_or_insert(e);
                continue;
            }
        }
        match store.admit_with(bundle, &me.anchor, me.keys()) {
            Ok(true) => admitted += 1,
            Ok(false) => {}
            Err(e) => eprintln!("  bundle {} gen={}: bad slot: {e:?}", bundle.rs, bundle.gen),
        }
    }
    match no_seed {
        Some(e) if admitted == 0 => Err(e),
        _ => Ok((store, admitted)),
    }
}

/// Open one received sample body with the keystore. Returns the plaintext, or a
/// reason it could not be opened (wrong key, unknown generation, not-an-envelope).
pub fn open_sample(store: &KeyStore, keyexpr: &str, body: &[u8]) -> Result<Vec<u8>, String> {
    let env = decode_message(body).map_err(|_| "not a sealed envelope".to_string())?;
    store
        .open(Context(keyexpr), &env)
        .map_err(|e| format!("cannot open (no key for this generation, or not a member): {e:?}"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use grant_crypto::service::{
        AudienceResolver, BundlePublisher, KeyService, Member, ServiceError, WriteSuite,
    };
    use p256::elliptic_curve::Generate;
    use std::cell::RefCell;

    struct Fixed(Vec<Member>);
    impl AudienceResolver for Fixed {
        fn resolve(&self, _rs: &str) -> Result<Vec<Member>, ServiceError> {
            Ok(self.0.clone())
        }
    }
    #[derive(Default)]
    struct Capture(RefCell<Vec<Vec<u8>>>);
    impl BundlePublisher for Capture {
        fn publish(&self, _topic: &str, payload: &[u8]) -> Result<(), ServiceError> {
            self.0.borrow_mut().push(payload.to_vec());
            Ok(())
        }
    }

    const RS: &str = "0123456789abcdef0123456789abcdef";
    const READER: &str = "fedcba9876543210fedcba9876543210";

    /// The producer (the release-set's own anchor) and a reader, each with a hybrid
    /// key, and the bundles a key service publishes for them: generation 1 in suite
    /// v2, then generation 2 in suite v1 (the rollback value).
    struct World {
        producer: SelfMember,
        reader_secret: SecretKey,
        reader_hybrid: HybridSecret,
        bundles: Vec<KeyBundle>,
    }
    fn world() -> World {
        let p_secret = SecretKey::generate();
        let p_hybrid = HybridSecret::generate();
        let r_secret = SecretKey::generate();
        let r_hybrid = HybridSecret::generate();
        let audience = Fixed(vec![
            Member {
                id: RS.into(),
                key: p_secret.public_key(),
                hybrid: Some(p_hybrid.public()),
            },
            Member {
                id: READER.into(),
                key: r_secret.public_key(),
                hybrid: Some(r_hybrid.public()),
            },
        ]);
        let out = Capture::default();
        let mut svc = KeyService::new(
            p256::ecdsa::SigningKey::from_slice(&[9u8; 32]).unwrap(),
            "ks",
        );
        assert_eq!(svc.write_suite(), WriteSuite::V2);
        svc.rotate(RS, &audience, &out).unwrap();
        let mut svc = svc.with_write_suite(WriteSuite::V1);
        svc.rotate(RS, &audience, &out).unwrap();
        let bundles: Vec<KeyBundle> = out
            .0
            .borrow()
            .iter()
            .map(|b| serde_json::from_slice(b).unwrap())
            .collect();
        assert_eq!(bundles[0].suite, SUITE_V2);
        assert_eq!(bundles[1].suite, grant_crypto::SUITE_V1);
        World {
            producer: SelfMember {
                anchor: RS.into(),
                secret: p_secret,
                hybrid: Some(p_hybrid),
                seed_path: PathBuf::from("/producer/xwing.seed"),
            },
            reader_secret: r_secret,
            reader_hybrid: r_hybrid,
            bundles,
        }
    }
    fn reader(w: &World, hybrid: Option<HybridSecret>) -> SelfMember {
        SelfMember {
            anchor: READER.into(),
            secret: w.reader_secret.clone(),
            hybrid,
            seed_path: PathBuf::from("/reader/xwing.seed"),
        }
    }
    /// A message the producer seals under generation `gen`.
    fn sealed_under(w: &World, gen: u64, body: &[u8]) -> grant_crypto::Envelope {
        let upto: Vec<KeyBundle> = w.bundles.iter().filter(|b| b.gen <= gen).cloned().collect();
        let mut sk = producer_key(RS, &upto, &w.producer).unwrap();
        sk.seal(Context(&format!("{RS}/t")), body).unwrap()
    }
    fn seed_copy(h: &HybridSecret) -> HybridSecret {
        HybridSecret::from_seed(h.seed()).unwrap()
    }

    #[test]
    fn a_reader_with_its_seed_opens_the_v2_generation_and_the_v1_one() {
        let w = world();
        let me = reader(&w, Some(seed_copy(&w.reader_hybrid)));
        let (store, admitted) = admit_all(&w.bundles, &me).unwrap();
        assert_eq!(admitted, 2);
        let topic = format!("{RS}/t");
        assert_eq!(
            store
                .open(Context(&topic), &sealed_under(&w, 1, b"v2"))
                .unwrap(),
            b"v2"
        );
        assert_eq!(
            store
                .open(Context(&topic), &sealed_under(&w, 2, b"v1"))
                .unwrap(),
            b"v1"
        );
    }

    #[test]
    fn a_reader_without_its_seed_fails_on_v2_by_name_and_still_opens_v1() {
        let w = world();
        let me = reader(&w, None);
        // Only the v2 generation: the named error, naming where the seed goes.
        let err = admit_all(&w.bundles[..1], &me)
            .err()
            .expect("v2 without a seed must fail");
        let msg = err.to_string();
        assert!(msg.starts_with(NO_HYBRID_SEED), "{msg}");
        assert!(msg.contains("/reader/xwing.seed"), "{msg}");
        // Both generations: the v1 one is admitted and opens; the v2 one is not held.
        let (store, admitted) = admit_all(&w.bundles, &me).unwrap();
        assert_eq!(admitted, 1);
        let topic = format!("{RS}/t");
        assert_eq!(
            store
                .open(Context(&topic), &sealed_under(&w, 2, b"v1"))
                .unwrap(),
            b"v1"
        );
        assert!(store
            .open(Context(&topic), &sealed_under(&w, 1, b"v2"))
            .is_err());
        // A producer whose newest generation is v2 and that has no seed: the named error.
        let mut producer = reader(&w, None);
        producer.anchor = RS.into();
        producer.secret = w.producer.secret.clone();
        let err = producer_key(RS, &w.bundles[..1], &producer).err().unwrap();
        assert!(err.to_string().starts_with(NO_HYBRID_SEED), "{err}");
        // A wrong seed opens nothing.
        let wrong = reader(&w, Some(HybridSecret::generate()));
        let (_, admitted) = admit_all(&w.bundles[..1], &wrong).unwrap();
        assert_eq!(admitted, 0);
    }

    #[test]
    fn the_seed_file_is_owner_only_and_exactly_a_seed() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("xwing.seed");
        // No file: no hybrid key, not an error.
        assert!(load_hybrid_seed(&path).unwrap().is_none());
        let h = HybridSecret::generate();
        std::fs::write(&path, h.seed()).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();
            let err = load_hybrid_seed(&path).err().unwrap().to_string();
            assert!(err.contains("chmod 600"), "{err}");
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        assert_eq!(
            load_hybrid_seed(&path).unwrap().unwrap().public(),
            h.public()
        );
        std::fs::write(&path, [0u8; 31]).unwrap();
        assert!(load_hybrid_seed(&path).is_err());
    }
}
