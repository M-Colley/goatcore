//! Member hybrid keys: where grant-keyd looks up each member's suite `v2`
//! (X-Wing) public key.
//!
//! A member publishes its hybrid public key as a signed
//! [`HybridKeyPackage`] (format: `WIRE-FORMAT.md` § "Member hybrid key package"),
//! placed next to its recipient PEM in the member-key directory:
//! `<dir>/<member-id>.xwing.json`, or `<dir>/federated/<trust-domain>/<path>.xwing.json`
//! for a federated member. [`SvidHybridKeys`] accepts a package only when:
//!
//! 1. it names exactly the member's SPIFFE ID;
//! 2. it is not expired, not issued in the future (beyond a small clock skew), and
//!    its lifetime is within the configured cap;
//! 3. it is the package last accepted for that member (same `issued_at`, same key),
//!    or it is newer than that one: a package with an older or equal `issued_at`
//!    and a different key is refused, so an older package put back cannot undo a
//!    rotation;
//! 4. the SVID it carries chains to the SPIRE trust root and carries that SPIFFE ID,
//!    checked at the package's issue time, and for a package not yet accepted also
//!    at receipt: a past SVID key cannot sign a backdated package;
//! 5. the signature verifies under that SVID's key.
//!
//! The last accepted `issued_at` and key per member is kept in a state file
//! outside the member-key directory, so a restart does not reopen rollback. Any
//! failure fails the member, and with it the whole audience, exactly as a missing
//! recipient key does. Rotation: the member generates a new hybrid key, signs a new
//! package with its current SVID, and replaces the file; grant-keyd must read it
//! while that SVID is still valid. The daemon sees the changed key in the audience
//! fingerprint and rotates the release-set.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

use p256::ecdsa::VerifyingKey;
use p256::PublicKey;
use serde::{Deserialize, Serialize};

use grant_crypto::keypackage::HybridKeyPackage;
use grant_crypto::pqc::HybridPublic;
use grant_crypto::service::ServiceError;

use crate::recipient::{expected_spiffe_id, member_pem_path, RecipientKeys};
use crate::svid::SvidValidator;

/// The longest package lifetime accepted unless the configuration sets another.
pub const DEFAULT_MAX_LIFETIME_SECS: u64 = 30 * 24 * 3600;

/// How far in the future a package's issue time may be (clock skew).
const ISSUE_SKEW_SECS: u64 = 300;

fn crypto(msg: String) -> ServiceError {
    ServiceError::Crypto(format!("hybrid key: {msg}"))
}

/// Where a member's hybrid key package lives under the member-key directory.
pub fn package_path(dir: &Path, member_id: &str) -> Result<PathBuf, ServiceError> {
    Ok(member_pem_path(dir, member_id)?.with_extension("xwing.json"))
}

/// The package last accepted for one member.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Accepted {
    issued_at: u64,
    /// The package's `pk` field as written (base64 X-Wing public key).
    pk: String,
}

/// The state file: full SPIFFE ID → the package last accepted for it.
#[derive(Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct AcceptedState {
    v: u32,
    members: BTreeMap<String, Accepted>,
}

const STATE_VERSION: u32 = 1;

/// Reads and verifies member hybrid key packages, anchored to SPIRE.
pub struct SvidHybridKeys {
    dir: PathBuf,
    validator: SvidValidator,
    max_lifetime_secs: u64,
    state_path: PathBuf,
    accepted: Mutex<BTreeMap<String, Accepted>>,
}

impl SvidHybridKeys {
    /// `state_path` holds the last accepted package per member; it must not be
    /// writable by whoever writes `dir`. A missing file starts empty; an unreadable
    /// or malformed one is an error (fail-closed).
    pub fn new(
        dir: impl Into<PathBuf>,
        validator: SvidValidator,
        max_lifetime_secs: u64,
        state_path: impl Into<PathBuf>,
    ) -> Result<Self, ServiceError> {
        let state_path = state_path.into();
        let accepted = match std::fs::read(&state_path) {
            Ok(bytes) => {
                let st: AcceptedState = serde_json::from_slice(&bytes)
                    .map_err(|e| crypto(format!("state {}: {e}", state_path.display())))?;
                if st.v != STATE_VERSION {
                    return Err(crypto(format!(
                        "state {}: version {} unknown",
                        state_path.display(),
                        st.v
                    )));
                }
                st.members
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => BTreeMap::new(),
            Err(e) => return Err(crypto(format!("state {}: {e}", state_path.display()))),
        };
        Ok(Self {
            dir: dir.into(),
            validator,
            max_lifetime_secs,
            state_path,
            accepted: Mutex::new(accepted),
        })
    }

    /// The member's verified hybrid public key.
    pub fn hybrid_key(&self, member_id: &str) -> Result<HybridPublic, ServiceError> {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|e| crypto(format!("clock: {e}")))?
            .as_secs();
        self.hybrid_key_at(member_id, now)
    }

    fn hybrid_key_at(&self, member_id: &str, now: u64) -> Result<HybridPublic, ServiceError> {
        let expected = expected_spiffe_id(self.validator.trust_domain(), member_id);
        let path = package_path(&self.dir, member_id)?;
        let bytes =
            std::fs::read(&path).map_err(|e| crypto(format!("read {}: {e}", path.display())))?;
        let pkg = HybridKeyPackage::from_json(&bytes)
            .map_err(|e| crypto(format!("parse {}: {e:?}", path.display())))?;
        if pkg.member != expected {
            return Err(crypto(format!(
                "package for {:?} found where {expected:?} was expected",
                pkg.member
            )));
        }
        if pkg.not_after <= now {
            return Err(crypto(format!("package for {expected:?} has expired")));
        }
        if pkg.issued_at > now + ISSUE_SKEW_SECS {
            return Err(crypto(format!(
                "package for {expected:?} is issued in the future"
            )));
        }
        if pkg.not_after.saturating_sub(pkg.issued_at) > self.max_lifetime_secs {
            return Err(crypto(format!(
                "package for {expected:?} lives longer than {} s",
                self.max_lifetime_secs
            )));
        }

        let mut accepted = self
            .accepted
            .lock()
            .map_err(|_| crypto("state lock poisoned".into()))?;
        let this = Accepted {
            issued_at: pkg.issued_at,
            pk: pkg.pk.clone(),
        };
        let already = match accepted.get(&expected) {
            Some(last) if *last == this => true,
            Some(last) if pkg.issued_at <= last.issued_at => {
                return Err(crypto(format!(
                    "package for {expected:?} is not newer than the one last accepted \
                     (issued_at {} <= {})",
                    pkg.issued_at, last.issued_at
                )));
            }
            _ => false,
        };

        // The signer's SVID must have been valid when it signed.
        let svid_key: PublicKey =
            self.validator
                .validate_at_unix(&pkg.svid, &expected, pkg.issued_at)?;
        // A package seen for the first time must also carry an SVID valid now, so
        // a rotated-out or compromised SVID key cannot plant a backdated package.
        if !already {
            self.validator.validate_at_unix(&pkg.svid, &expected, now)?;
        }
        let key = pkg
            .verify_signature(&VerifyingKey::from(svid_key))
            .map_err(|e| crypto(format!("package for {expected:?}: {e:?}")))?;

        if !already {
            let mut next = accepted.clone();
            next.insert(expected.clone(), this);
            self.persist(&next)?;
            *accepted = next;
        }
        Ok(key)
    }

    /// Write the state atomically (temp file + rename, mode 0600).
    fn persist(&self, members: &BTreeMap<String, Accepted>) -> Result<(), ServiceError> {
        use std::io::Write;
        let st = AcceptedState {
            v: STATE_VERSION,
            members: members.clone(),
        };
        let json = serde_json::to_vec_pretty(&st).map_err(|e| crypto(format!("state: {e}")))?;
        let tmp = self.state_path.with_extension("tmp");
        let mut open = std::fs::OpenOptions::new();
        open.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            open.mode(0o600);
        }
        let err = |e: std::io::Error| crypto(format!("state {}: {e}", self.state_path.display()));
        let mut f = open.open(&tmp).map_err(err)?;
        f.write_all(&json).map_err(err)?;
        f.sync_all().map_err(err)?;
        std::fs::rename(&tmp, &self.state_path).map_err(err)
    }
}

/// A recipient-key source plus the member hybrid keys: `key` comes from the inner
/// source unchanged; `hybrid` is required for every member.
pub struct WithHybridKeys<R: RecipientKeys> {
    inner: R,
    hybrid: SvidHybridKeys,
}

impl<R: RecipientKeys> WithHybridKeys<R> {
    pub fn new(inner: R, hybrid: SvidHybridKeys) -> Self {
        Self { inner, hybrid }
    }
}

impl<R: RecipientKeys> RecipientKeys for WithHybridKeys<R> {
    fn key(&self, member_id: &str) -> Result<PublicKey, ServiceError> {
        self.inner.key(member_id)
    }
    fn hybrid(&self, member_id: &str) -> Result<Option<HybridPublic>, ServiceError> {
        self.hybrid.hybrid_key(member_id).map(Some)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::svid::TrustBundle;
    use grant_crypto::pqc::HybridSecret;
    use p256::ecdsa::SigningKey;
    use p256::pkcs8::DecodePrivateKey;
    use rcgen::{
        BasicConstraints, CertificateParams, ExtendedKeyUsagePurpose, IsCa, KeyPair, SanType,
    };

    const TD: &str = "zagros.zagros.example";
    const ID: &str = "weather/a";
    const SPIFFE: &str = "spiffe://zagros.zagros.example/weather/a";
    // 2026-01-01T00:00:00Z and one hour of SVID validity from it.
    const T0: u64 = 1_767_225_600;

    struct Ca {
        cert: rcgen::Certificate,
        key: KeyPair,
    }
    fn ca() -> Ca {
        let key = KeyPair::generate().unwrap();
        let mut p = CertificateParams::new(vec![]).unwrap();
        p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        let cert = p.self_signed(&key).unwrap();
        Ca { cert, key }
    }
    /// An SVID valid for one hour from T0, and its signing key.
    fn svid(ca: &Ca, spiffe_id: &str) -> (String, SigningKey) {
        let key = KeyPair::generate().unwrap();
        let mut p = CertificateParams::new(vec![]).unwrap();
        p.subject_alt_names = vec![SanType::URI(spiffe_id.try_into().unwrap())];
        p.extended_key_usages = vec![
            ExtendedKeyUsagePurpose::ClientAuth,
            ExtendedKeyUsagePurpose::ServerAuth,
        ];
        p.not_before = time::OffsetDateTime::from_unix_timestamp(T0 as i64).unwrap();
        p.not_after = time::OffsetDateTime::from_unix_timestamp((T0 + 3600) as i64).unwrap();
        let pem = p.signed_by(&key, &ca.cert, &ca.key).unwrap().pem();
        let sk = SigningKey::from_pkcs8_der(&key.serialize_der()).unwrap();
        (pem, sk)
    }
    /// The state file lives in its own directory, as it must in a deployment.
    fn source(ca: &Ca, dir: &std::path::Path, state: &TmpDir) -> SvidHybridKeys {
        let v = SvidValidator::new(TD, TrustBundle::from_pem(&ca.cert.pem()).unwrap());
        SvidHybridKeys::new(
            dir,
            v,
            DEFAULT_MAX_LIFETIME_SECS,
            state.path().join("hybrid-accepted.json"),
        )
        .unwrap()
    }
    fn write(dir: &std::path::Path, member: &str, pkg: &HybridKeyPackage) {
        let path = package_path(dir, member).unwrap();
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, pkg.to_json().unwrap()).unwrap();
    }
    fn package(
        svid: &(String, SigningKey),
        member: &str,
        issued: u64,
        life: u64,
    ) -> (HybridKeyPackage, HybridSecret) {
        let hs = HybridSecret::generate();
        let p = HybridKeyPackage::sign(
            member,
            &hs.public(),
            issued,
            issued + life,
            &svid.0,
            &svid.1,
        )
        .unwrap();
        (p, hs)
    }
    const DAY: u64 = 86_400;

    /// A fresh directory under the system temp dir, removed on drop.
    struct TmpDir(PathBuf);
    impl TmpDir {
        fn new() -> Self {
            let seed = hex::encode(&HybridSecret::generate().public().to_bytes()[..8]);
            let d = std::env::temp_dir().join(format!("keyd-hybrid-{seed}"));
            std::fs::create_dir_all(&d).unwrap();
            TmpDir(d)
        }
        fn path(&self) -> &std::path::Path {
            &self.0
        }
    }
    impl Drop for TmpDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn an_accepted_package_resolves_after_its_svid_expired() {
        let ca = ca();
        let dir = TmpDir::new();
        let state = TmpDir::new();
        let s = svid(&ca, SPIFFE);
        let (p, hs) = package(&s, SPIFFE, T0 + 60, 7 * DAY);
        write(dir.path(), ID, &p);
        // Read while the SVID is valid: accepted and recorded.
        let src = source(&ca, dir.path(), &state);
        assert_eq!(src.hybrid_key_at(ID, T0 + 120).unwrap(), hs.public());
        // Three days later the SVID is long expired, the package is not: the same
        // package still resolves, also after a restart (state read back from disk).
        assert_eq!(src.hybrid_key_at(ID, T0 + 3 * DAY).unwrap(), hs.public());
        let restarted = source(&ca, dir.path(), &state);
        assert_eq!(
            restarted.hybrid_key_at(ID, T0 + 3 * DAY).unwrap(),
            hs.public()
        );
    }

    #[test]
    fn a_backdated_package_signed_with_a_past_svid_key_is_refused() {
        let ca = ca();
        let dir = TmpDir::new();
        let state = TmpDir::new();
        // The member's SVID of T0..T0+1h; its key is later held by someone else.
        let old = svid(&ca, SPIFFE);
        // A day later they sign their own X-Wing key, dated inside the old SVID's
        // validity, and place it. keyd has never accepted it.
        let (p, _) = package(&old, SPIFFE, T0 + 60, 7 * DAY);
        write(dir.path(), ID, &p);
        let src = source(&ca, dir.path(), &state);
        assert!(src.hybrid_key_at(ID, T0 + DAY).is_err());
        // Nothing was recorded: a refused package leaves no state.
        assert!(!state.path().join("hybrid-accepted.json").exists());
    }

    #[test]
    fn an_older_package_after_a_newer_one_is_refused() {
        let ca = ca();
        let dir = TmpDir::new();
        let state = TmpDir::new();
        let s = svid(&ca, SPIFFE);
        let src = source(&ca, dir.path(), &state);
        let (first, _) = package(&s, SPIFFE, T0 + 60, 7 * DAY);
        write(dir.path(), ID, &first);
        src.hybrid_key_at(ID, T0 + 100).unwrap();
        // Rotation: a newer package, accepted.
        let (second, hs2) = package(&s, SPIFFE, T0 + 600, 7 * DAY);
        write(dir.path(), ID, &second);
        assert_eq!(src.hybrid_key_at(ID, T0 + 700).unwrap(), hs2.public());
        // The first package put back, still unexpired and correctly signed: refused,
        // by this process and by a restarted one.
        write(dir.path(), ID, &first);
        assert!(src.hybrid_key_at(ID, T0 + 800).is_err());
        assert!(source(&ca, dir.path(), &state)
            .hybrid_key_at(ID, T0 + 800)
            .is_err());
        // Another key with the same issued_at as the accepted one: refused.
        let (same_time, _) = package(&s, SPIFFE, T0 + 600, 7 * DAY);
        write(dir.path(), ID, &same_time);
        assert!(src.hybrid_key_at(ID, T0 + 800).is_err());
        // The accepted package still resolves.
        write(dir.path(), ID, &second);
        assert_eq!(src.hybrid_key_at(ID, T0 + 800).unwrap(), hs2.public());
    }

    #[test]
    fn a_malformed_state_file_fails_closed() {
        let ca = ca();
        let state = TmpDir::new();
        std::fs::write(state.path().join("hybrid-accepted.json"), b"{").unwrap();
        let v = SvidValidator::new(TD, TrustBundle::from_pem(&ca.cert.pem()).unwrap());
        assert!(SvidHybridKeys::new(
            "/nonexistent",
            v,
            DEFAULT_MAX_LIFETIME_SECS,
            state.path().join("hybrid-accepted.json"),
        )
        .is_err());
    }

    #[test]
    fn package_refusals() {
        let ca = ca();
        let s = svid(&ca, SPIFFE);
        // Inside the SVID's validity, so each case is refused for its own reason.
        let now = T0 + 1800;
        let refused = |pkg: &HybridKeyPackage, src: &SvidHybridKeys, dir: &std::path::Path, now| {
            write(dir, ID, pkg);
            assert!(src.hybrid_key_at(ID, now).is_err());
        };
        let dir = TmpDir::new();
        let state = TmpDir::new();
        let src = source(&ca, dir.path(), &state);

        // Missing file.
        assert!(src.hybrid_key_at(ID, now).is_err());
        // Expired.
        let (p, _) = package(&s, SPIFFE, T0 + 60, 600);
        refused(&p, &src, dir.path(), now);
        // Issued in the future.
        let (p, _) = package(&s, SPIFFE, T0 + 60, 7 * DAY);
        refused(&p, &src, dir.path(), T0 - 3600);
        // Lifetime over the cap.
        let (p, _) = package(&s, SPIFFE, T0 + 60, 31 * DAY);
        refused(&p, &src, dir.path(), now);
        // Dated before the SVID's validity began (SVID valid now, not at issue).
        let (p, _) = package(&s, SPIFFE, T0 - 600, 7 * DAY);
        refused(&p, &src, dir.path(), now);
        // Names another member.
        let (p, _) = package(
            &s,
            "spiffe://zagros.zagros.example/weather/b",
            T0 + 60,
            7 * DAY,
        );
        refused(&p, &src, dir.path(), now);
        // Signed by another member's valid SVID for this member's id.
        let other = svid(&ca, "spiffe://zagros.zagros.example/weather/b");
        let (p, _) = package(&other, SPIFFE, T0 + 60, 7 * DAY);
        refused(&p, &src, dir.path(), now);
        // SVID from a different CA.
        let stranger = svid(&super::tests::ca(), SPIFFE);
        let (p, _) = package(&stranger, SPIFFE, T0 + 60, 7 * DAY);
        refused(&p, &src, dir.path(), now);
        // Tampered key.
        let (mut p, _) = package(&s, SPIFFE, T0 + 60, 7 * DAY);
        let (q, _) = package(&s, SPIFFE, T0 + 60, 7 * DAY);
        p.pk = q.pk;
        refused(&p, &src, dir.path(), now);
        // None of the refusals left state behind.
        assert!(!state.path().join("hybrid-accepted.json").exists());
    }

    #[test]
    fn federated_member_package_path() {
        let dir = std::path::Path::new("/m");
        assert_eq!(
            package_path(dir, "spiffe://partner.example/svc/x").unwrap(),
            PathBuf::from("/m/federated/partner.example/svc/x.xwing.json")
        );
        assert_eq!(
            package_path(dir, ID).unwrap(),
            PathBuf::from("/m/weather/a.xwing.json")
        );
        assert!(package_path(dir, "../x").is_err());
    }
}
