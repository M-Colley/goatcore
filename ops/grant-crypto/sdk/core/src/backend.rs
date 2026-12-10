//! The cryptographic primitives grant-crypto uses, behind one seam.
//!
//! Every cryptographic operation in this crate goes through this module: the
//! wire code in `lib.rs`, `pqc.rs` and `keypackage.rs` builds transcripts and
//! AAD and calls these functions. Two implementations, chosen at build time:
//!
//! - default: RustCrypto (`aes-gcm`, `p256`, `hkdf`, `sha3`, `ml-kem`), with
//!   `OsRng` for randomness;
//! - `fips`: the AWS-LC FIPS 140-3 validated module (AWS-LC FIPS 3.1.0 through
//!   `aws-lc-fips-sys` =0.13.11 and `aws-lc-rs` =1.17.1): AES-256-GCM (sealing
//!   with the module's internally generated nonce), ECDH P-256, ECDSA P-256 with
//!   SHA-256, HKDF-SHA256, SHA3-256, ML-KEM-768 encapsulation and decapsulation,
//!   and the module's DRBG for every random byte.
//!
//! Both produce the same bytes on the wire (the conformance vectors gate both
//! builds). Two operations stay on RustCrypto in the `fips` build because the
//! module does not offer them: SHAKE256, which expands an X-Wing seed into the
//! ML-KEM-768 and X25519 keys (`pqc::HybridSecret::from_seed`), and X25519,
//! which is not a FIPS-approved algorithm.
//!
//! The p256 key types (`SecretKey`, `PublicKey`, `SigningKey`, `VerifyingKey`)
//! remain the public containers for parsing and encoding keys; under `fips`
//! their bytes are imported into the module for each operation.

use p256::ecdsa::{SigningKey, VerifyingKey};
use p256::{PublicKey, SecretKey};
use rand_core::{CryptoRng, RngCore};
use zeroize::Zeroizing;

use crate::{KEY_LEN, NONCE_LEN};

/// A 32-byte secret (a KEK, a shared secret) that wipes itself on drop.
pub(crate) type Secret32 = Zeroizing<[u8; 32]>;

/// The randomness source: `OsRng` in the default build, the module's DRBG under
/// `fips`. Usable wherever a `rand_core` RNG is required (X25519 ephemerals).
pub(crate) struct Rng;

impl RngCore for Rng {
    fn next_u32(&mut self) -> u32 {
        rand_core::impls::next_u32_via_fill(self)
    }
    fn next_u64(&mut self) -> u64 {
        rand_core::impls::next_u64_via_fill(self)
    }
    fn fill_bytes(&mut self, dest: &mut [u8]) {
        fill_random(dest);
    }
    fn try_fill_bytes(&mut self, dest: &mut [u8]) -> Result<(), rand_core::Error> {
        fill_random(dest);
        Ok(())
    }
}

impl CryptoRng for Rng {}

pub(crate) use imp::*;

#[cfg(not(feature = "fips"))]
mod imp {
    use super::*;
    use aes_gcm::aead::{Aead, Payload};
    use aes_gcm::{AeadCore, Aes256Gcm, KeyInit, Nonce};
    use hkdf::Hkdf;
    use ml_kem::{Decapsulate, DecapsulationKey768, EncapsulationKey768, Key, B32};
    use p256::ecdsa::signature::{Signer, Verifier};
    use p256::ecdsa::Signature;
    use rand_core::OsRng;
    use sha2::Sha256;
    use sha3::{Digest, Sha3_256};

    pub(crate) type MlDk = DecapsulationKey768;

    /// Fill `buf` from the system CSPRNG.
    pub(crate) fn fill_random(buf: &mut [u8]) {
        OsRng.fill_bytes(buf);
    }

    /// AES-256-GCM seal with a fresh random 96-bit nonce: (nonce, ciphertext ‖ tag).
    #[allow(deprecated)] // transitive generic-array deprecation only
    pub(crate) fn aes256gcm_seal(
        key: &[u8; KEY_LEN],
        aad: &[u8],
        plaintext: &[u8],
    ) -> Result<([u8; NONCE_LEN], Vec<u8>), ()> {
        let cipher = Aes256Gcm::new_from_slice(key).map_err(|_| ())?;
        let nonce = Aes256Gcm::generate_nonce(&mut OsRng);
        let ct = cipher
            .encrypt(
                &nonce,
                Payload {
                    msg: plaintext,
                    aad,
                },
            )
            .map_err(|_| ())?;
        let mut n = [0u8; NONCE_LEN];
        n.copy_from_slice(&nonce);
        Ok((n, ct))
    }

    /// AES-256-GCM open; `nonce` is 12 bytes (callers check the length).
    #[allow(deprecated)] // transitive generic-array deprecation only
    pub(crate) fn aes256gcm_open(
        key: &[u8; KEY_LEN],
        nonce: &[u8],
        aad: &[u8],
        ciphertext: &[u8],
    ) -> Result<Vec<u8>, ()> {
        if nonce.len() != NONCE_LEN {
            return Err(());
        }
        let cipher = Aes256Gcm::new_from_slice(key).map_err(|_| ())?;
        cipher
            .decrypt(
                Nonce::from_slice(nonce),
                Payload {
                    msg: ciphertext,
                    aad,
                },
            )
            .map_err(|_| ())
    }

    /// HKDF-SHA256 with no salt, 32 bytes of output.
    pub(crate) fn hkdf_sha256(ikm: &[u8], info: &[u8]) -> Result<Secret32, ()> {
        let hk = Hkdf::<Sha256>::new(None, ikm);
        let mut out = Zeroizing::new([0u8; 32]);
        hk.expand(info, &mut out[..]).map_err(|_| ())?;
        Ok(out)
    }

    /// SHA3-256 over the concatenation of `parts`.
    pub(crate) fn sha3_256(parts: &[&[u8]]) -> [u8; 32] {
        let mut h = Sha3_256::new();
        for p in parts {
            Digest::update(&mut h, p);
        }
        h.finalize().into()
    }

    /// Static-ephemeral ECDH P-256: the x-coordinate shared secret.
    pub(crate) fn ecdh_p256(secret: &SecretKey, peer: &PublicKey) -> Result<Secret32, ()> {
        let shared = p256::ecdh::diffie_hellman(secret.to_nonzero_scalar(), peer.as_affine());
        let mut out = Zeroizing::new([0u8; 32]);
        out.copy_from_slice(shared.raw_secret_bytes());
        Ok(out)
    }

    /// ECDH P-256 with a fresh ephemeral key: (ephemeral public key, uncompressed
    /// SEC1, shared secret).
    pub(crate) fn ecdh_p256_ephemeral(peer: &PublicKey) -> Result<(Vec<u8>, Secret32), ()> {
        use p256::elliptic_curve::Generate;
        let eph = SecretKey::try_generate().map_err(|_| ())?;
        let shared = ecdh_p256(&eph, peer)?;
        Ok((eph.public_key().to_sec1_bytes().to_vec(), shared))
    }

    /// ECDSA P-256 / SHA-256 signature, DER.
    pub(crate) fn ecdsa_p256_sign(key: &SigningKey, msg: &[u8]) -> Result<Vec<u8>, ()> {
        let sig: Signature = key.sign(msg);
        Ok(sig.to_der().as_bytes().to_vec())
    }

    /// Verify an ECDSA P-256 / SHA-256 DER signature.
    pub(crate) fn ecdsa_p256_verify(
        vk: &VerifyingKey,
        msg: &[u8],
        sig_der: &[u8],
    ) -> Result<(), ()> {
        let sig = Signature::from_der(sig_der).map_err(|_| ())?;
        vk.verify(msg, &sig).map_err(|_| ())
    }

    /// An ML-KEM-768 decapsulation key held for repeated use.
    pub(crate) struct MlKemDecapKey(MlDk);

    impl MlKemDecapKey {
        /// Take the decapsulation key expanded from an X-Wing seed.
        pub(crate) fn from_expanded(dk: MlDk) -> Result<Self, ()> {
            Ok(MlKemDecapKey(dk))
        }
    }

    /// ML-KEM-768 encapsulation to the 1184-byte encapsulation key `ek`:
    /// (ciphertext, shared secret). The 32-byte message is FIPS 203's
    /// encapsulation randomness, drawn here from the system CSPRNG.
    pub(crate) fn mlkem768_encapsulate(ek: &[u8]) -> Result<(Vec<u8>, Secret32), ()> {
        let ek_arr = Key::<EncapsulationKey768>::try_from(ek).map_err(|_| ())?;
        let ek = EncapsulationKey768::new(&ek_arr).map_err(|_| ())?;
        let mut m = B32::default();
        fill_random(m.as_mut_slice());
        let (ct, ss) = ek.encapsulate_deterministic(&m);
        zeroize::Zeroize::zeroize(m.as_mut_slice());
        let mut out = Zeroizing::new([0u8; 32]);
        out.copy_from_slice(ss.as_slice());
        let mut ss = ss;
        zeroize::Zeroize::zeroize(ss.as_mut_slice());
        Ok((ct.as_slice().to_vec(), out))
    }

    /// ML-KEM-768 decapsulation of a 1088-byte ciphertext.
    pub(crate) fn mlkem768_decapsulate(dk: &MlKemDecapKey, ct: &[u8]) -> Result<Secret32, ()> {
        let ct_arr = ml_kem::ml_kem_768::Ciphertext::try_from(ct).map_err(|_| ())?;
        let mut ss = dk.0.decapsulate(&ct_arr);
        let mut out = Zeroizing::new([0u8; 32]);
        out.copy_from_slice(ss.as_slice());
        zeroize::Zeroize::zeroize(ss.as_mut_slice());
        Ok(out)
    }
}

#[cfg(feature = "fips")]
mod imp {
    use super::*;
    use aws_lc_rs::aead::{Aad, LessSafeKey, Nonce, RandomizedNonceKey, UnboundKey, AES_256_GCM};
    use aws_lc_rs::agreement::{self, UnparsedPublicKey as AgreePublicKey, ECDH_P256};
    use aws_lc_rs::digest::{Context, SHA3_256};
    use aws_lc_rs::hkdf::{Salt, HKDF_SHA256};
    use aws_lc_rs::kem::{Ciphertext, DecapsulationKey, EncapsulationKey, ML_KEM_768};
    use aws_lc_rs::rand::SystemRandom;
    use aws_lc_rs::signature::{
        EcdsaKeyPair, UnparsedPublicKey, ECDSA_P256_SHA256_ASN1, ECDSA_P256_SHA256_ASN1_SIGNING,
    };
    #[allow(deprecated)] // the module loads the expanded form (see from_expanded)
    use ml_kem::{DecapsulationKey768, ExpandedKeyEncoding};
    use zeroize::Zeroize;

    pub(crate) type MlDk = DecapsulationKey768;

    /// Fill `buf` from the module's DRBG. A DRBG failure is fatal, as an `OsRng`
    /// failure is in the default build.
    pub(crate) fn fill_random(buf: &mut [u8]) {
        aws_lc_rs::rand::fill(buf).expect("AWS-LC FIPS DRBG failed");
    }

    /// AES-256-GCM seal; the module generates the 96-bit nonce itself (the
    /// approved form of GCM encryption): (nonce, ciphertext ‖ tag).
    pub(crate) fn aes256gcm_seal(
        key: &[u8; KEY_LEN],
        aad: &[u8],
        plaintext: &[u8],
    ) -> Result<([u8; NONCE_LEN], Vec<u8>), ()> {
        let k = RandomizedNonceKey::new(&AES_256_GCM, key).map_err(|_| ())?;
        let mut buf = plaintext.to_vec();
        let nonce = k
            .seal_in_place_append_tag(Aad::from(aad), &mut buf)
            .map_err(|_| ())?;
        Ok((*nonce.as_ref(), buf))
    }

    /// AES-256-GCM open with the nonce from the wire.
    pub(crate) fn aes256gcm_open(
        key: &[u8; KEY_LEN],
        nonce: &[u8],
        aad: &[u8],
        ciphertext: &[u8],
    ) -> Result<Vec<u8>, ()> {
        let nonce = Nonce::try_assume_unique_for_key(nonce).map_err(|_| ())?;
        let k = LessSafeKey::new(UnboundKey::new(&AES_256_GCM, key).map_err(|_| ())?);
        let mut buf = ciphertext.to_vec();
        match k.open_in_place(nonce, Aad::from(aad), &mut buf) {
            Ok(pt) => {
                let n = pt.len();
                buf.truncate(n);
                Ok(buf)
            }
            Err(_) => {
                buf.zeroize();
                Err(())
            }
        }
    }

    /// HKDF-SHA256 with no salt, 32 bytes of output. The salt is passed as 32 zero
    /// bytes: RFC 5869's and SP 800-56C's default for an absent salt, so the output is
    /// the same as the default build's `Hkdf::new(None, ..)`. An empty salt would give
    /// the same bytes but is not an approved HKDF call in the module.
    pub(crate) fn hkdf_sha256(ikm: &[u8], info: &[u8]) -> Result<Secret32, ()> {
        let prk = Salt::new(HKDF_SHA256, &[0u8; 32]).extract(ikm);
        let info = [info];
        let okm = prk.expand(&info, HKDF_SHA256).map_err(|_| ())?;
        let mut out = Zeroizing::new([0u8; 32]);
        okm.fill(&mut out[..]).map_err(|_| ())?;
        Ok(out)
    }

    /// SHA3-256 over the concatenation of `parts`.
    pub(crate) fn sha3_256(parts: &[&[u8]]) -> [u8; 32] {
        let mut ctx = Context::new(&SHA3_256);
        for p in parts {
            ctx.update(p);
        }
        let d = ctx.finish();
        let mut out = [0u8; 32];
        out.copy_from_slice(d.as_ref());
        out
    }

    fn agree(sk: &agreement::PrivateKey, peer: &PublicKey) -> Result<Secret32, ()> {
        let peer_bytes = peer.to_sec1_bytes();
        agreement::agree(
            sk,
            AgreePublicKey::new(&ECDH_P256, &peer_bytes[..]),
            (),
            |ss| {
                if ss.len() != 32 {
                    return Err(());
                }
                let mut out = Zeroizing::new([0u8; 32]);
                out.copy_from_slice(ss);
                Ok(out)
            },
        )
    }

    /// Static-ephemeral ECDH P-256: the x-coordinate shared secret.
    pub(crate) fn ecdh_p256(secret: &SecretKey, peer: &PublicKey) -> Result<Secret32, ()> {
        let scalar = Zeroizing::new(secret.to_bytes());
        let sk =
            agreement::PrivateKey::from_private_key(&ECDH_P256, &scalar[..]).map_err(|_| ())?;
        agree(&sk, peer)
    }

    /// ECDH P-256 with a fresh ephemeral key generated in the module:
    /// (ephemeral public key, uncompressed SEC1, shared secret).
    pub(crate) fn ecdh_p256_ephemeral(peer: &PublicKey) -> Result<(Vec<u8>, Secret32), ()> {
        let eph = agreement::PrivateKey::generate(&ECDH_P256).map_err(|_| ())?;
        let eph_pub = eph.compute_public_key().map_err(|_| ())?.as_ref().to_vec();
        let shared = agree(&eph, peer)?;
        Ok((eph_pub, shared))
    }

    /// ECDSA P-256 / SHA-256 signature, DER.
    pub(crate) fn ecdsa_p256_sign(key: &SigningKey, msg: &[u8]) -> Result<Vec<u8>, ()> {
        let scalar = Zeroizing::new(key.to_bytes());
        let public = PublicKey::from(key.verifying_key()).to_sec1_bytes();
        let kp = EcdsaKeyPair::from_private_key_and_public_key(
            &ECDSA_P256_SHA256_ASN1_SIGNING,
            &scalar[..],
            &public,
        )
        .map_err(|_| ())?;
        let sig = kp.sign(&SystemRandom::new(), msg).map_err(|_| ())?;
        Ok(sig.as_ref().to_vec())
    }

    /// Verify an ECDSA P-256 / SHA-256 DER signature.
    pub(crate) fn ecdsa_p256_verify(
        vk: &VerifyingKey,
        msg: &[u8],
        sig_der: &[u8],
    ) -> Result<(), ()> {
        let public = PublicKey::from(vk).to_sec1_bytes();
        UnparsedPublicKey::new(&ECDSA_P256_SHA256_ASN1, &public[..])
            .verify(msg, sig_der)
            .map_err(|_| ())
    }

    /// An ML-KEM-768 decapsulation key held in the module.
    pub(crate) struct MlKemDecapKey(DecapsulationKey);

    impl MlKemDecapKey {
        /// Import the decapsulation key expanded from an X-Wing seed: its
        /// 2400-byte FIPS 203 encoding goes into the module and the RustCrypto
        /// copy is dropped (wiped on drop by ml-kem's `zeroize`).
        #[allow(deprecated)] // ml-kem 0.3 deprecates the expanded form; aws-lc-rs loads only it
        pub(crate) fn from_expanded(dk: MlDk) -> Result<Self, ()> {
            let mut enc = dk.to_expanded_bytes();
            let r = DecapsulationKey::new(&ML_KEM_768, enc.as_slice());
            enc.as_mut_slice().zeroize();
            r.map(MlKemDecapKey).map_err(|_| ())
        }
    }

    /// ML-KEM-768 encapsulation to the 1184-byte encapsulation key `ek`:
    /// (ciphertext, shared secret).
    pub(crate) fn mlkem768_encapsulate(ek: &[u8]) -> Result<(Vec<u8>, Secret32), ()> {
        let ek = EncapsulationKey::new(&ML_KEM_768, ek).map_err(|_| ())?;
        let (ct, ss) = ek.encapsulate().map_err(|_| ())?;
        let ss = ss.as_ref();
        if ss.len() != 32 {
            return Err(());
        }
        let mut out = Zeroizing::new([0u8; 32]);
        out.copy_from_slice(ss);
        Ok((ct.as_ref().to_vec(), out))
    }

    /// ML-KEM-768 decapsulation of a 1088-byte ciphertext.
    pub(crate) fn mlkem768_decapsulate(dk: &MlKemDecapKey, ct: &[u8]) -> Result<Secret32, ()> {
        if ct.len() != 1088 {
            return Err(());
        }
        let ss = dk.0.decapsulate(Ciphertext::from(ct)).map_err(|_| ())?;
        let ss = ss.as_ref();
        if ss.len() != 32 {
            return Err(());
        }
        let mut out = Zeroizing::new([0u8; 32]);
        out.copy_from_slice(ss);
        Ok(out)
    }
}

/// The version string the validated module must report at run time in a `fips`
/// build: the module CMVP certificates 5298 and 5314 name, vendored by
/// `aws-lc-fips-sys` 0.13.11. `ops/upstream/deps/aws-lc-fips.yaml` checks this
/// string against its `module_version`, so a pin move changes it in the same change.
pub const FIPS_MODULE_VERSION: &str = "AWS-LC FIPS 3.1.0";

/// Whether grant-crypto's cryptography runs in a FIPS 140-3 validated module.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FipsStatus {
    /// True only in a build with the `fips` feature whose module reports FIPS
    /// mode (its power-on self-tests passed).
    pub active: bool,
    /// The module's own version string, read from the linked library (for
    /// example `AWS-LC FIPS 3.1.0`); `None` in the default build.
    pub module: Option<String>,
    /// Why the module is not active, when it is not.
    pub reason: Option<String>,
}

/// Report whether the validated module is active. Default build: never active
/// (RustCrypto). `fips` build: `aws_lc_rs::try_fips_mode()` and the module's
/// version string.
pub fn fips_status() -> FipsStatus {
    #[cfg(feature = "fips")]
    {
        let mode = aws_lc_rs::try_fips_mode();
        // SAFETY: awslc_version_string returns a pointer to a static,
        // NUL-terminated string inside the module.
        let module = unsafe {
            let p = aws_lc_fips_sys::awslc_version_string();
            (!p.is_null()).then(|| std::ffi::CStr::from_ptr(p).to_string_lossy().into_owned())
        };
        FipsStatus {
            active: mode.is_ok(),
            module,
            reason: mode.err().map(str::to_string),
        }
    }
    #[cfg(not(feature = "fips"))]
    {
        FipsStatus {
            active: false,
            module: None,
            reason: Some("built without the fips feature: RustCrypto".to_string()),
        }
    }
}

#[cfg(all(test, feature = "fips"))]
mod fips_indicator_tests {
    //! The module's service indicator: AWS-LC counts each call it performs as an
    //! approved service, per thread. Each backend primitive must move the counter,
    //! so the operation ran inside the module as an approved service, not merely
    //! somewhere in a linked library.
    use super::*;
    use aws_lc_fips_sys::{FIPS_service_indicator_after_call, FIPS_service_indicator_before_call};
    use p256::elliptic_curve::Generate;

    fn approved<T>(what: &str, f: impl FnOnce() -> T) -> T {
        // SAFETY: plain reads of a thread-local counter in the module.
        let before = unsafe { FIPS_service_indicator_before_call() };
        let out = f();
        let after = unsafe { FIPS_service_indicator_after_call() };
        assert!(
            after > before,
            "{what}: not an approved service in the module"
        );
        out
    }

    #[test]
    fn every_primitive_is_an_approved_service() {
        aws_lc_rs::try_fips_mode().expect("FIPS mode");
        let key = [7u8; 32];
        let (nonce, ct) = approved("AES-256-GCM seal", || {
            aes256gcm_seal(&key, b"aad", b"plaintext").unwrap()
        });
        let pt = approved("AES-256-GCM open", || {
            aes256gcm_open(&key, &nonce, b"aad", &ct).unwrap()
        });
        assert_eq!(pt, b"plaintext");
        approved("HKDF-SHA256", || hkdf_sha256(b"ikm", b"info").unwrap());
        approved("SHA3-256", || sha3_256(&[b"a", b"b"]));

        let member = SecretKey::generate();
        let (eph_pub, s1) = approved("ECDH P-256 ephemeral", || {
            ecdh_p256_ephemeral(&member.public_key()).unwrap()
        });
        assert_eq!(eph_pub.len(), 65, "uncompressed SEC1 point");
        let eph = PublicKey::from_sec1_bytes(&eph_pub).unwrap();
        let s2 = approved("ECDH P-256", || ecdh_p256(&member, &eph).unwrap());
        assert_eq!(*s1, *s2);

        let sk = SigningKey::generate();
        let sig = approved("ECDSA P-256 sign", || ecdsa_p256_sign(&sk, b"msg").unwrap());
        approved("ECDSA P-256 verify", || {
            ecdsa_p256_verify(sk.verifying_key(), b"msg", &sig).unwrap()
        });

        let mut rng = Rng;
        let mut d = [0u8; 32];
        let mut z = [0u8; 32];
        rng.fill_bytes(&mut d);
        rng.fill_bytes(&mut z);
        let mut seed = [0u8; 64];
        seed[..32].copy_from_slice(&d);
        seed[32..].copy_from_slice(&z);
        let dk = DecapsulationKey768::from_seed(seed.into());
        let ek = dk.encapsulation_key().to_bytes().to_vec();
        let dk = MlKemDecapKey::from_expanded(dk).unwrap();
        let (ct, ss1) = approved("ML-KEM-768 encapsulate", || {
            mlkem768_encapsulate(&ek).unwrap()
        });
        let ss2 = approved("ML-KEM-768 decapsulate", || {
            mlkem768_decapsulate(&dk, &ct).unwrap()
        });
        assert_eq!(*ss1, *ss2);
    }

    use ml_kem::{DecapsulationKey768, KeyExport};
}
