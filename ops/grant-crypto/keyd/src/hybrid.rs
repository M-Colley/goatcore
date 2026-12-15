//! Member hybrid keys: where grant-keyd looks up each member's suite `v2`
//! (X-Wing) public key.
//!
//! A member publishes its hybrid public key as a signed
//! [`HybridKeyPackage`] (format: `WIRE-FORMAT.md` § "Member hybrid key package"),
//! placed next to its recipient PEM in the member-key directory:
//! `<dir>/<member-id>.xwing.json`, or `<dir>/federated/<trust-domain>/<path>.xwing.json`
//! for a federated member. The package is signed by the certificate the member is
//! identified by, on the same identity plane its recipient key resolves on, tried
//! in the same order as the recipient-key sources:
//!
//! - a **portal-CA member** (its `<member-id>.pem` validates against the portal
//!   offline-CA root with the member-id = CN = URI-SAN binding): the package names
//!   `<portal_uri_prefix><member-id>` and carries a portal leaf for that member;
//! - otherwise a **SPIRE member**: the package names the member's SPIFFE ID and
//!   carries its SVID.
//!
//! A package signed on the other plane is refused. [`MemberHybridKeys`] accepts a
//! package only when:
//!
//! 1. it names exactly the member's identity on its plane;
//! 2. it is not expired, not issued in the future (beyond a small clock skew), and
//!    its lifetime is within the configured cap;
//! 3. it is the package last accepted for that member (same `issued_at`, same key),
//!    or it is newer than that one: a package with an older or equal `issued_at`
//!    and a different key is refused, so an older package put back cannot undo a
//!    rotation;
//! 4. the certificate it carries chains to that plane's root (SPIRE trust bundle,
//!    or the portal offline-CA root) and carries that identity, checked at the
//!    package's issue time, and for a package not yet accepted also at receipt: a
//!    past certificate key cannot sign a backdated package;
//! 5. the signature verifies under that certificate's key.
//!
//! The last accepted `issued_at` and key per member is kept in a state file
//! outside the member-key directory, so a restart does not reopen rollback. Any
//! failure fails the member, and with it the whole audience, exactly as a missing
//! recipient key does. Rotation: the member generates a new hybrid key, signs a new
//! package with its current certificate, and replaces the file; grant-keyd must read
//! it while that certificate is still valid. The daemon sees the changed key in the
//! audience fingerprint and rotates the release-set.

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

use crate::portal::PortalCertValidator;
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

/// The roots a package's signing certificate is validated against. At least one
/// must be set; they are the same two planes as the recipient-key sources.
#[derive(Default)]
pub struct HybridAnchors {
    /// SPIRE members: SVIDs against the SPIRE trust bundle.
    pub svid: Option<SvidValidator>,
    /// Portal-CA members: portal leaves against the portal offline-CA root.
    pub portal: Option<PortalCertValidator>,
}

/// The package last accepted for one member.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Accepted {
    issued_at: u64,
    /// The package's `pk` field as written (base64 X-Wing public key).
    pk: String,
}

/// The state file: the member's full identity (SPIFFE ID, or portal identity
/// URI) → the package last accepted for it.
#[derive(Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct AcceptedState {
    v: u32,
    members: BTreeMap<String, Accepted>,
}

const STATE_VERSION: u32 = 1;

/// The plane a member is identified on, with what its package is checked against.
enum Plane<'a> {
    Svid(&'a SvidValidator),
    Portal(&'a PortalCertValidator),
}

/// Reads and verifies member hybrid key packages, anchored to SPIRE or to the
/// portal offline-CA root.
pub struct MemberHybridKeys {
    dir: PathBuf,
    anchors: HybridAnchors,
    max_lifetime_secs: u64,
    state_path: PathBuf,
    accepted: Mutex<BTreeMap<String, Accepted>>,
}

impl MemberHybridKeys {
    /// `state_path` holds the last accepted package per member; it must not be
    /// writable by whoever writes `dir`. A missing file starts empty; an unreadable
    /// or malformed one is an error (fail-closed), as is an empty `anchors`.
    pub fn new(
        dir: impl Into<PathBuf>,
        anchors: HybridAnchors,
        max_lifetime_secs: u64,
        state_path: impl Into<PathBuf>,
    ) -> Result<Self, ServiceError> {
        if anchors.svid.is_none() && anchors.portal.is_none() {
            return Err(crypto(
                "no root to verify packages against (set the SPIRE pair or the portal pair)".into(),
            ));
        }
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
            anchors,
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

    /// The member's plane, decided as the recipient-key sources decide it: portal
    /// first, when its `<member-id>.pem` is a valid portal leaf for that member;
    /// else SPIRE.
    fn plane(&self, member_id: &str, now: u64) -> Result<Plane<'_>, ServiceError> {
        if let Some(portal) = &self.anchors.portal {
            let pem_path = member_pem_path(&self.dir, member_id)?;
            if let Ok(pem) = std::fs::read_to_string(&pem_path) {
                if portal.validate_at_unix(&pem, member_id, now).is_ok() {
                    return Ok(Plane::Portal(portal));
                }
            }
        }
        match &self.anchors.svid {
            Some(svid) => Ok(Plane::Svid(svid)),
            None => Err(crypto(format!(
                "member {member_id:?} has no valid portal leaf, and no SPIRE root is \
                 configured"
            ))),
        }
    }

    fn hybrid_key_at(&self, member_id: &str, now: u64) -> Result<HybridPublic, ServiceError> {
        let plane = self.plane(member_id, now)?;
        let expected = match &plane {
            Plane::Svid(v) => expected_spiffe_id(v.trust_domain(), member_id),
            Plane::Portal(v) => v.identity(member_id),
        };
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

        // The signing certificate must have been valid when it signed, and, for a
        // package seen for the first time, also now, so a rotated-out or
        // compromised certificate key cannot plant a backdated package.
        let check = |at: u64| -> Result<PublicKey, ServiceError> {
            match &plane {
                Plane::Svid(v) => v.validate_at_unix(&pkg.svid, &expected, at),
                Plane::Portal(v) => v.validate_at_unix(&pkg.svid, member_id, at),
            }
        };
        let signer: PublicKey = check(pkg.issued_at)?;
        if !already {
            check(now)?;
        }
        let key = pkg
            .verify_signature(&VerifyingKey::from(signer))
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
    hybrid: MemberHybridKeys,
}

impl<R: RecipientKeys> WithHybridKeys<R> {
    pub fn new(inner: R, hybrid: MemberHybridKeys) -> Self {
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
        params: CertificateParams,
        key: KeyPair,
    }
    fn ca() -> Ca {
        let key = KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut p = CertificateParams::new(vec![]).unwrap();
        p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        let cert = p.self_signed(&key).unwrap();
        Ca {
            cert,
            params: p,
            key,
        }
    }
    /// An SVID valid for one hour from T0, and its signing key.
    fn svid(ca: &Ca, spiffe_id: &str) -> (String, SigningKey) {
        let key = KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut p = CertificateParams::new(vec![]).unwrap();
        p.subject_alt_names = vec![SanType::URI(spiffe_id.try_into().unwrap())];
        p.extended_key_usages = vec![
            ExtendedKeyUsagePurpose::ClientAuth,
            ExtendedKeyUsagePurpose::ServerAuth,
        ];
        p.not_before = time::OffsetDateTime::from_unix_timestamp(T0 as i64).unwrap();
        p.not_after = time::OffsetDateTime::from_unix_timestamp((T0 + 3600) as i64).unwrap();
        let pem = p
            .signed_by(&key, &rcgen::Issuer::from_params(&ca.params, &ca.key))
            .unwrap()
            .pem();
        let sk = SigningKey::from_pkcs8_der(&key.serialize_der()).unwrap();
        (pem, sk)
    }
    /// The state file lives in its own directory, as it must in a deployment.
    fn source(ca: &Ca, dir: &std::path::Path, state: &TmpDir) -> MemberHybridKeys {
        let v = SvidValidator::new(TD, TrustBundle::from_pem(&ca.cert.pem()).unwrap());
        MemberHybridKeys::new(
            dir,
            HybridAnchors {
                svid: Some(v),
                portal: None,
            },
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
        assert!(MemberHybridKeys::new(
            "/nonexistent",
            HybridAnchors {
                svid: Some(v),
                portal: None,
            },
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
        let refused =
            |pkg: &HybridKeyPackage, src: &MemberHybridKeys, dir: &std::path::Path, now| {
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

    // ---- Portal-CA members (members identified by the portal offline CA) ----

    const PREFIX: &str = "urn:goat:zagros:org=";
    const ANCHOR: &str = "acme";

    /// The offline-CA root: Ed25519, as the portal's root is.
    fn portal_root() -> Ca {
        let key = KeyPair::generate_for(&rcgen::PKCS_ED25519).unwrap();
        let mut p = CertificateParams::new(vec![]).unwrap();
        p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
        let cert = p.self_signed(&key).unwrap();
        Ca {
            cert,
            params: p,
            key,
        }
    }
    /// A portal-shaped leaf for `anchor` (CN = anchor, URI-SAN = PREFIX+anchor,
    /// clientAuth, P-256), valid over `[from, to]` (Unix seconds), and its key.
    fn portal_leaf_between(ca: &Ca, anchor: &str, from: u64, to: u64) -> (String, SigningKey) {
        let key = KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut p = CertificateParams::new(vec![]).unwrap();
        let mut dn = rcgen::DistinguishedName::new();
        dn.push(rcgen::DnType::CommonName, anchor);
        p.distinguished_name = dn;
        p.subject_alt_names = vec![SanType::URI(
            format!("{PREFIX}{anchor}").try_into().unwrap(),
        )];
        p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ClientAuth];
        p.not_before = time::OffsetDateTime::from_unix_timestamp(from as i64).unwrap();
        p.not_after = time::OffsetDateTime::from_unix_timestamp(to as i64).unwrap();
        let pem = p
            .signed_by(&key, &rcgen::Issuer::from_params(&ca.params, &ca.key))
            .unwrap()
            .pem();
        (
            pem,
            SigningKey::from_pkcs8_der(&key.serialize_der()).unwrap(),
        )
    }
    /// A portal leaf valid for 90 days from T0, as the member's recipient PEM.
    fn portal_leaf(ca: &Ca, anchor: &str) -> (String, SigningKey) {
        portal_leaf_between(ca, anchor, T0, T0 + 90 * DAY)
    }
    fn portal_validator(ca: &Ca) -> PortalCertValidator {
        PortalCertValidator::new(PREFIX, TrustBundle::from_pem(&ca.cert.pem()).unwrap())
    }
    /// Both planes, as grant-keyd runs with the portal pair and the SPIRE pair set.
    fn both_planes(
        portal: &Ca,
        spire: &Ca,
        dir: &std::path::Path,
        state: &TmpDir,
    ) -> MemberHybridKeys {
        MemberHybridKeys::new(
            dir,
            HybridAnchors {
                svid: Some(SvidValidator::new(
                    TD,
                    TrustBundle::from_pem(&spire.cert.pem()).unwrap(),
                )),
                portal: Some(portal_validator(portal)),
            },
            DEFAULT_MAX_LIFETIME_SECS,
            state.path().join("hybrid-accepted.json"),
        )
        .unwrap()
    }
    fn write_pem(dir: &std::path::Path, member: &str, pem: &str) {
        let path = member_pem_path(dir, member).unwrap();
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, pem).unwrap();
    }

    #[test]
    fn a_portal_member_package_signed_by_its_leaf_resolves() {
        let (portal, spire) = (portal_root(), ca());
        let dir = TmpDir::new();
        let state = TmpDir::new();
        let leaf = portal_leaf(&portal, ANCHOR);
        write_pem(dir.path(), ANCHOR, &leaf.0);
        let (p, hs) = package(&leaf, &format!("{PREFIX}{ANCHOR}"), T0 + DAY, 7 * DAY);
        write(dir.path(), ANCHOR, &p);
        let src = both_planes(&portal, &spire, dir.path(), &state);
        assert_eq!(
            src.hybrid_key_at(ANCHOR, T0 + DAY + 60).unwrap(),
            hs.public()
        );
        // Recorded under the member's portal identity, and still resolves after a
        // restart.
        let st = std::fs::read_to_string(state.path().join("hybrid-accepted.json")).unwrap();
        assert!(st.contains("urn:goat:zagros:org=acme"), "{st}");
        assert_eq!(
            both_planes(&portal, &spire, dir.path(), &state)
                .hybrid_key_at(ANCHOR, T0 + 2 * DAY)
                .unwrap(),
            hs.public()
        );
        // A portal-only grant-keyd (no SPIRE pair) resolves it too.
        let portal_only = MemberHybridKeys::new(
            dir.path(),
            HybridAnchors {
                svid: None,
                portal: Some(portal_validator(&portal)),
            },
            DEFAULT_MAX_LIFETIME_SECS,
            state.path().join("hybrid-accepted.json"),
        )
        .unwrap();
        assert_eq!(
            portal_only.hybrid_key_at(ANCHOR, T0 + 2 * DAY).unwrap(),
            hs.public()
        );
    }

    #[test]
    fn portal_member_package_refusals() {
        let (portal, spire) = (portal_root(), ca());
        let identity = format!("{PREFIX}{ANCHOR}");
        let now = T0 + 10 * DAY;
        let dir = TmpDir::new();
        let state = TmpDir::new();
        let leaf = portal_leaf(&portal, ANCHOR);
        write_pem(dir.path(), ANCHOR, &leaf.0);
        let src = both_planes(&portal, &spire, dir.path(), &state);
        let refused = |pkg: &HybridKeyPackage, at: u64, why: &str| {
            write(dir.path(), ANCHOR, pkg);
            let err = src.hybrid_key_at(ANCHOR, at).err();
            assert!(
                err.is_some(),
                "accepted a package that should be refused: {why}"
            );
        };

        // Signed by a leaf from another CA, for the right identity.
        let stranger = portal_leaf(&portal_root(), ANCHOR);
        refused(
            &package(&stranger, &identity, now - 60, 7 * DAY).0,
            now,
            "wrong CA",
        );
        // Names another member.
        refused(
            &package(&leaf, &format!("{PREFIX}globex"), now - 60, 7 * DAY).0,
            now,
            "names another member",
        );
        // Signed by another member's valid leaf, naming this member.
        let other = portal_leaf(&portal, "globex");
        refused(
            &package(&other, &identity, now - 60, 7 * DAY).0,
            now,
            "another member's leaf",
        );
        // Names the member's SPIFFE form and carries an SVID: the member is on the
        // portal plane, so a SPIRE-signed package is refused.
        let svid_for_anchor = svid(&spire, &format!("spiffe://{TD}/{ANCHOR}"));
        refused(
            &package(
                &svid_for_anchor,
                &format!("spiffe://{TD}/{ANCHOR}"),
                T0 + 60,
                7 * DAY,
            )
            .0,
            T0 + 120,
            "SPIRE-signed package for a portal member",
        );
        // Expired.
        refused(
            &package(&leaf, &identity, now - 2 * DAY, DAY).0,
            now,
            "expired",
        );
        // Signed with a leaf that has since expired (a backdated package from a
        // past leaf key), not yet accepted.
        let past = portal_leaf_between(&portal, ANCHOR, T0, T0 + DAY);
        refused(
            &package(&past, &identity, T0 + 60, 20 * DAY).0,
            now,
            "past leaf",
        );
        // Nothing was recorded.
        assert!(!state.path().join("hybrid-accepted.json").exists());

        // Rotation, then the older package put back: refused.
        let (first, _) = package(&leaf, &identity, now - 600, 7 * DAY);
        write(dir.path(), ANCHOR, &first);
        src.hybrid_key_at(ANCHOR, now).unwrap();
        let (second, hs2) = package(&leaf, &identity, now - 60, 7 * DAY);
        write(dir.path(), ANCHOR, &second);
        assert_eq!(src.hybrid_key_at(ANCHOR, now).unwrap(), hs2.public());
        refused(&first, now + 60, "older issued_at");
        assert!(both_planes(&portal, &spire, dir.path(), &state)
            .hybrid_key_at(ANCHOR, now + 60)
            .is_err());
    }

    #[test]
    fn no_root_at_all_is_refused() {
        let state = TmpDir::new();
        assert!(MemberHybridKeys::new(
            "/nonexistent",
            HybridAnchors::default(),
            DEFAULT_MAX_LIFETIME_SECS,
            state.path().join("hybrid-accepted.json"),
        )
        .is_err());
    }

    /// grant-keyd's own path end to end: a v2 rotation over an audience of one
    /// portal-CA member and one SPIRE member, each resolved through its validated
    /// source and its hybrid key package, mints a v2 generation that each member
    /// opens with the seed it generated.
    #[test]
    fn v2_rotation_with_a_portal_member_mints_and_its_seed_opens_the_generation() {
        use crate::portal::PortalCertRecipientKeys;
        use crate::recipient::ChainedRecipientKeys;
        use crate::resolver::ConfiguredAudience;
        use crate::svid::SvidRecipientKeys;
        use grant_crypto::service::{BundlePublisher, KeyService, WriteSuite};
        use grant_crypto::{verify_bundle, KeyBundle, MemberKeys};
        use std::cell::RefCell;

        #[derive(Default)]
        struct Capture(RefCell<Vec<Vec<u8>>>);
        impl BundlePublisher for Capture {
            fn publish(&self, _topic: &str, payload: &[u8]) -> Result<(), ServiceError> {
                self.0.borrow_mut().push(payload.to_vec());
                Ok(())
            }
        }

        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let (portal, spire) = (portal_root(), ca());
        let dir = TmpDir::new();
        let state = TmpDir::new();

        // The portal member: its leaf is its recipient PEM and signs its package.
        let leaf = portal_leaf_between(&portal, ANCHOR, now - DAY, now + 90 * DAY);
        write_pem(dir.path(), ANCHOR, &leaf.0);
        let (pp, portal_seed) = package(&leaf, &format!("{PREFIX}{ANCHOR}"), now - 60, 7 * DAY);
        write(dir.path(), ANCHOR, &pp);
        // The SPIRE member: an SVID valid now.
        let svid_key = KeyPair::generate_for(&rcgen::PKCS_ECDSA_P256_SHA256).unwrap();
        let mut sp = CertificateParams::new(vec![]).unwrap();
        sp.subject_alt_names = vec![SanType::URI(SPIFFE.try_into().unwrap())];
        sp.extended_key_usages = vec![
            ExtendedKeyUsagePurpose::ClientAuth,
            ExtendedKeyUsagePurpose::ServerAuth,
        ];
        sp.not_before = time::OffsetDateTime::from_unix_timestamp((now - 600) as i64).unwrap();
        sp.not_after = time::OffsetDateTime::from_unix_timestamp((now + 3600) as i64).unwrap();
        let svid_pem = sp
            .signed_by(
                &svid_key,
                &rcgen::Issuer::from_params(&spire.params, &spire.key),
            )
            .unwrap()
            .pem();
        let svid_sk = SigningKey::from_pkcs8_der(&svid_key.serialize_der()).unwrap();
        write_pem(dir.path(), ID, &svid_pem);
        let (sp_pkg, spire_seed) = package(&(svid_pem.clone(), svid_sk), SPIFFE, now - 60, 7 * DAY);
        write(dir.path(), ID, &sp_pkg);

        // The recipient sources in grant-keyd's order: portal first, then SPIRE.
        let spire_v = || SvidValidator::new(TD, TrustBundle::from_pem(&spire.cert.pem()).unwrap());
        let keys = WithHybridKeys::new(
            ChainedRecipientKeys::new(vec![
                Box::new(PortalCertRecipientKeys::new(
                    dir.path(),
                    portal_validator(&portal),
                )),
                Box::new(SvidRecipientKeys::new(dir.path(), spire_v())),
            ]),
            both_planes(&portal, &spire, dir.path(), &state),
        );
        let audience = ConfiguredAudience::new(
            BTreeMap::from([(
                "coalition-air".to_string(),
                vec![ANCHOR.to_string(), ID.to_string()],
            )]),
            keys,
        );

        let mut svc = KeyService::new(
            p256::ecdsa::SigningKey::from_slice(&[7u8; 32]).unwrap(),
            "ks",
        )
        .with_write_suite(WriteSuite::V2);
        let pubr = Capture::default();
        let r = svc.rotate("coalition-air", &audience, &pubr).unwrap();
        assert_eq!((r.generation, r.members), (1, 2));
        let bundle: KeyBundle = serde_json::from_slice(&pubr.0.borrow()[0]).unwrap();
        verify_bundle(&bundle, svc.verifying_key()).unwrap();
        assert_eq!(bundle.suite, grant_crypto::SUITE_V2);

        // Each member opens its slot with its P-256 key and the seed it generated.
        let portal_p256 = p256::SecretKey::from(*leaf.1.as_nonzero_scalar());
        let portal_hybrid = HybridSecret::from_seed(portal_seed.seed()).unwrap();
        let d1 = grant_crypto::unwrap_slot(
            &bundle.members[ANCHOR],
            MemberKeys {
                p256: &portal_p256,
                hybrid: Some(&portal_hybrid),
            },
        )
        .unwrap();
        let spire_p256 = p256::SecretKey::from(svid_sk_scalar(&svid_key));
        let d2 = grant_crypto::unwrap_slot(
            &bundle.members[ID],
            MemberKeys {
                p256: &spire_p256,
                hybrid: Some(&HybridSecret::from_seed(spire_seed.seed()).unwrap()),
            },
        )
        .unwrap();
        assert_eq!(d1, d2);
        // Another seed opens nothing.
        assert!(grant_crypto::unwrap_slot(
            &bundle.members[ANCHOR],
            MemberKeys {
                p256: &portal_p256,
                hybrid: Some(&HybridSecret::generate()),
            },
        )
        .is_err());
    }

    fn svid_sk_scalar(kp: &KeyPair) -> p256::NonZeroScalar {
        *SigningKey::from_pkcs8_der(&kp.serialize_der())
            .unwrap()
            .as_nonzero_scalar()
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
