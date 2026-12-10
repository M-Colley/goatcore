//! The member hybrid key package: how a member publishes its suite `v2` (X-Wing)
//! public key so the key service can wrap a DEK to it.
//!
//! A member's SPIFFE certificate (SVID) carries a P-256 key, which is the `v1`
//! recipient key. An X-Wing public key does not fit in an X.509 certificate SPIRE
//! issues, so the member publishes it in a separate, signed record: the package
//! names the member's SPIFFE ID and carries the hybrid public key, an issue time and
//! an expiry, the SVID leaf that signed it, and an ECDSA P-256 signature by that
//! SVID's key. The verifier (grant-keyd) validates the SVID against the SPIRE trust
//! root for exactly the named SPIFFE ID, then checks the signature with the SVID's
//! key; only then does the hybrid key stand for that member.
//!
//! This module holds the format, the signing transcript, and the signature check.
//! Trust-root validation, the time policy (SVID valid at the issue time and, for a
//! package not seen before, at receipt; expiry not passed; lifetime cap) and the
//! refusal of a package older than the one last accepted belong to the verifier,
//! which owns the SPIRE trust bundle. The layout is specified in `WIRE-FORMAT.md` § "Member hybrid key
//! package".

use p256::ecdsa::{SigningKey, VerifyingKey};
use serde::{Deserialize, Serialize};

use crate::backend;
use crate::pqc::HybridPublic;
use crate::{b64, b64e, put_lp, Error, SUITE_V2};

/// Domain separator for the package signature.
const KEYPACKAGE_SIG_DOMAIN: &[u8] = b"grant-crypto/keypackage-sig/v1";

/// The package format version this code writes and reads.
pub const KEYPACKAGE_VERSION: u32 = 1;

/// A member's signed hybrid public key (JSON on the wire and on disk).
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct HybridKeyPackage {
    /// Format version ([`KEYPACKAGE_VERSION`]).
    pub v: u32,
    /// The suite the key is for: always [`SUITE_V2`] in this version.
    pub suite: String,
    /// The member's full SPIFFE ID, e.g. `spiffe://example.org/weather/a`.
    pub member: String,
    /// The X-Wing public key (1216 bytes), standard base64.
    pub pk: String,
    /// Unix seconds when the member signed the package.
    pub issued_at: u64,
    /// Unix seconds after which the package must not be used.
    pub not_after: u64,
    /// The member's SVID leaf (PEM) whose key signed the package.
    pub svid: String,
    /// ECDSA P-256 / SHA-256 signature over [`HybridKeyPackage::transcript`], DER, base64.
    pub sig: String,
}

impl HybridKeyPackage {
    /// Build and sign a package with the member's SVID key.
    pub fn sign(
        member_spiffe_id: &str,
        public: &HybridPublic,
        issued_at: u64,
        not_after: u64,
        svid_pem: &str,
        svid_key: &SigningKey,
    ) -> Result<Self, Error> {
        if not_after <= issued_at || member_spiffe_id.is_empty() {
            return Err(Error::Malformed);
        }
        let mut p = HybridKeyPackage {
            v: KEYPACKAGE_VERSION,
            suite: SUITE_V2.to_string(),
            member: member_spiffe_id.to_string(),
            pk: b64e(&public.to_bytes()),
            issued_at,
            not_after,
            svid: svid_pem.to_string(),
            sig: String::new(),
        };
        let sig =
            backend::ecdsa_p256_sign(svid_key, &p.transcript()?).map_err(|_| Error::Malformed)?;
        p.sig = b64e(&sig);
        Ok(p)
    }

    /// The signed bytes:
    /// `lp(domain) ‖ be32(v) ‖ lp(suite) ‖ lp(member) ‖ lp(pk) ‖ be64(issued_at) ‖ be64(not_after)`,
    /// where `lp(x) = be64(len(x)) ‖ x` and `pk` is the raw 1216-byte key.
    /// The SVID is not in the transcript: it is the key the signature is checked under.
    pub fn transcript(&self) -> Result<Vec<u8>, Error> {
        let mut b = Vec::new();
        put_lp(&mut b, KEYPACKAGE_SIG_DOMAIN);
        b.extend_from_slice(&self.v.to_be_bytes());
        put_lp(&mut b, self.suite.as_bytes());
        put_lp(&mut b, self.member.as_bytes());
        put_lp(&mut b, &b64(&self.pk)?);
        b.extend_from_slice(&self.issued_at.to_be_bytes());
        b.extend_from_slice(&self.not_after.to_be_bytes());
        Ok(b)
    }

    /// Check the version, suite, key encoding and signature under `svid_key` (the
    /// key of the SVID the caller has already validated for [`Self::member`]), and
    /// return the hybrid public key. Time checks are the caller's.
    pub fn verify_signature(&self, svid_key: &VerifyingKey) -> Result<HybridPublic, Error> {
        if self.v != KEYPACKAGE_VERSION {
            return Err(Error::Malformed);
        }
        if self.suite != SUITE_V2 {
            return Err(Error::UnsupportedSuite);
        }
        if self.not_after <= self.issued_at {
            return Err(Error::Malformed);
        }
        let public = HybridPublic::from_bytes(&b64(&self.pk)?)?;
        let sig = b64(&self.sig)?;
        p256::ecdsa::Signature::from_der(&sig).map_err(|_| Error::BadSignature)?;
        backend::ecdsa_p256_verify(svid_key, &self.transcript()?, &sig)
            .map_err(|_| Error::BadSignature)?;
        Ok(public)
    }

    /// Parse a package from its JSON form.
    pub fn from_json(b: &[u8]) -> Result<Self, Error> {
        serde_json::from_slice(b).map_err(|_| Error::Malformed)
    }

    /// The JSON form.
    pub fn to_json(&self) -> Result<Vec<u8>, Error> {
        serde_json::to_vec_pretty(self).map_err(|_| Error::Malformed)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pqc::HybridSecret;
    use p256::elliptic_curve::Generate;

    fn pkg() -> (HybridKeyPackage, SigningKey) {
        let sk = SigningKey::generate();
        let hs = HybridSecret::generate();
        let p = HybridKeyPackage::sign(
            "spiffe://example.org/weather/a",
            &hs.public(),
            1_000,
            2_000,
            "PEM",
            &sk,
        )
        .unwrap();
        (p, sk)
    }

    #[test]
    fn sign_then_verify_returns_the_key() {
        let (p, sk) = pkg();
        let back = HybridKeyPackage::from_json(&p.to_json().unwrap()).unwrap();
        let k = back.verify_signature(sk.verifying_key()).unwrap();
        assert_eq!(b64e(&k.to_bytes()), p.pk);
    }

    #[test]
    fn every_signed_field_is_bound() {
        let (p, sk) = pkg();
        let other = HybridSecret::generate().public();
        let mut cases = vec![p.clone(); 5];
        cases[0].member = "spiffe://example.org/weather/b".into();
        cases[1].pk = b64e(&other.to_bytes());
        cases[2].issued_at = 999;
        cases[3].not_after = 2_001;
        cases[4].sig = b64e(&[0u8; 8]);
        for c in cases {
            assert!(matches!(
                c.verify_signature(sk.verifying_key()),
                Err(Error::BadSignature)
            ));
        }
    }

    #[test]
    fn wrong_signer_suite_version_and_lifetime_refused() {
        let (p, _) = pkg();
        let stranger = SigningKey::generate();
        assert!(matches!(
            p.verify_signature(stranger.verifying_key()),
            Err(Error::BadSignature)
        ));
        let (mut q, sk) = pkg();
        q.suite = crate::SUITE_V1.into();
        assert!(matches!(
            q.verify_signature(sk.verifying_key()),
            Err(Error::UnsupportedSuite)
        ));
        let (mut r, sk) = pkg();
        r.v = 2;
        assert!(matches!(
            r.verify_signature(sk.verifying_key()),
            Err(Error::Malformed)
        ));
        let hs = HybridSecret::generate();
        assert!(HybridKeyPackage::sign("spiffe://e/a", &hs.public(), 5, 5, "P", &sk).is_err());
    }

    #[test]
    fn unknown_fields_refused() {
        let (p, _) = pkg();
        let mut v: serde_json::Value = serde_json::from_slice(&p.to_json().unwrap()).unwrap();
        v["extra"] = serde_json::json!(1);
        assert!(HybridKeyPackage::from_json(&serde_json::to_vec(&v).unwrap()).is_err());
    }
}
