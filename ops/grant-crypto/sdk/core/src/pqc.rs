//! Suite `v2-x25519-mlkem768`: the hybrid post-quantum DEK wrap (design §8).
//!
//! The KEM is **X-Wing** (MLKEM768-X25519), as fixed for HPKE in
//! `draft-ietf-hpke-pq` (KEM 0x647a; WIRE-FORMAT.md pins the revision): an
//! ML-KEM-768 encapsulation and an X25519 exchange whose shared secrets are
//! combined by SHA3-256 over `ss_M ‖ ss_X ‖ ct_X ‖ pk_X ‖ label`. The result stays
//! secret if either KEM holds. Keys are a 32-byte seed expanded with SHAKE256;
//! the public key is `pk_M (1184) ‖ pk_X (32)`, the ciphertext `ct_M (1088) ‖
//! ct_X (32)`. Known-answer tests: `tests/pqc_roundtrip.rs` against the draft's
//! vectors (`../../envelope/testdata/xwing-kat.json`), shared with the Go reference.
//!
//! The wrap: the X-Wing shared secret → HKDF-SHA256 (`grant-crypto/dek-wrap/v2`)
//! → AES-256-GCM over the DEK, with the suite, the X-Wing ciphertext and the
//! recipient public key bound as AAD exactly as v1 binds its points. On the wire
//! it is an ordinary [`WrappedDek`] whose `epk` carries the X-Wing ciphertext.
//!
//! Implemented over the `ml-kem` + `x25519-dalek` crates, not the `x-wing` crate,
//! because ML-KEM-768, SHA3-256 and randomness go through the backend.
//!
//! Where it runs (`crate::backend`): ML-KEM-768 encapsulation and decapsulation, the
//! SHA3-256 combiner, HKDF-SHA256, AES-256-GCM and every random byte go through the
//! backend, so under the `fips` feature they run in the AWS-LC FIPS module. Seed
//! expansion (SHAKE256 and ML-KEM key generation from `d ‖ z`) stays on RustCrypto
//! in both builds, since the module offers neither, and so does X25519, which is not
//! a FIPS-approved algorithm.

use ml_kem::{DecapsulationKey768, EncapsulationKey768, Key, KeyExport, Seed};
use shake::{ExtendableOutput, Shake256, Update, XofReader};
use x25519_dalek::{PublicKey as XPublic, StaticSecret};
use zeroize::{Zeroize, Zeroizing};

use crate::backend::{self, MlKemDecapKey};
use crate::{b64, b64e, wrap_aad, Error, WrappedDek, KEY_LEN, NONCE_LEN};

/// Suite id for the X-Wing hybrid post-quantum wrap.
pub const SUITE_V2: &str = crate::SUITE_V2;
const WRAP_INFO_V2: &[u8] = b"grant-crypto/dek-wrap/v2";
const X25519_LEN: usize = 32;
/// A hybrid private key: one 32-byte seed.
pub const HYBRID_SEED_LEN: usize = 32;
/// ML-KEM-768 encapsulation key (1184) ‖ X25519 point (32).
pub const HYBRID_PUBLIC_KEY_LEN: usize = 1184 + X25519_LEN;
/// ML-KEM-768 ciphertext (1088) ‖ X25519 ephemeral (32).
pub const HYBRID_CIPHERTEXT_LEN: usize = 1088 + X25519_LEN;
const MLKEM_EK_LEN: usize = 1184;
const MLKEM_CT_LEN: usize = 1088;

// X-Wing label: the six bytes `\./` `/^\`, appended last by the combiner.
const XWING_LABEL: &[u8; 6] = &[0x5c, 0x2e, 0x2f, 0x2f, 0x5e, 0x5c];

/// A recipient's hybrid (X-Wing) public key, as published to writers.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HybridPublic {
    raw: Vec<u8>,
}

/// A recipient's hybrid (X-Wing) private key. Only the seed is the secret's
/// encoding; the ML-KEM and X25519 keys are expanded from it.
pub struct HybridSecret {
    seed: [u8; HYBRID_SEED_LEN],
    x25519: StaticSecret,
    mlkem_dk: MlKemDecapKey,
    public: HybridPublic,
}

impl Drop for HybridSecret {
    fn drop(&mut self) {
        self.seed.zeroize();
    }
}

impl HybridSecret {
    /// Generate a fresh hybrid key from the system CSPRNG (the module's DRBG under
    /// `fips`).
    pub fn generate() -> Self {
        let mut seed = [0u8; HYBRID_SEED_LEN];
        backend::fill_random(&mut seed);
        let k = Self::from_seed(&seed).expect("32-byte seed");
        seed.zeroize();
        k
    }

    /// Expand a 32-byte X-Wing seed: SHAKE256(seed) gives the ML-KEM-768 seed
    /// `d ‖ z` (64 bytes) and then the X25519 private key (32 bytes).
    pub fn from_seed(seed: &[u8]) -> Result<Self, Error> {
        if seed.len() != HYBRID_SEED_LEN {
            return Err(Error::Malformed);
        }
        let mut xof = Shake256::default();
        xof.update(seed);
        let mut expanded = [0u8; 96];
        xof.finalize_xof().read(&mut expanded);
        let mut dz = Seed::try_from(&expanded[0..64]).map_err(|_| Error::Malformed)?;
        let dk = DecapsulationKey768::from_seed(dz);
        dz.as_mut_slice().zeroize();
        let mut sk_x = [0u8; X25519_LEN];
        sk_x.copy_from_slice(&expanded[64..96]);
        expanded.zeroize();
        let x25519 = StaticSecret::from(sk_x);
        sk_x.zeroize();
        let mut raw = Vec::with_capacity(HYBRID_PUBLIC_KEY_LEN);
        raw.extend_from_slice(dk.encapsulation_key().to_bytes().as_slice());
        raw.extend_from_slice(XPublic::from(&x25519).as_bytes());
        let mut s = [0u8; HYBRID_SEED_LEN];
        s.copy_from_slice(seed);
        Ok(HybridSecret {
            seed: s,
            x25519,
            mlkem_dk: MlKemDecapKey::from_expanded(dk).map_err(|_| Error::Malformed)?,
            public: HybridPublic { raw },
        })
    }

    /// The 32-byte seed. Handle it as secret key material.
    pub fn seed(&self) -> &[u8; HYBRID_SEED_LEN] {
        &self.seed
    }

    /// The recipient's public key.
    pub fn public(&self) -> HybridPublic {
        self.public.clone()
    }
}

impl HybridPublic {
    /// The public key encoding: ML-KEM encapsulation key ‖ X25519 point.
    pub fn to_bytes(&self) -> Vec<u8> {
        self.raw.clone()
    }

    /// Parse a published hybrid public key (1216 bytes).
    pub fn from_bytes(b: &[u8]) -> Result<Self, Error> {
        if b.len() != HYBRID_PUBLIC_KEY_LEN {
            return Err(Error::Malformed);
        }
        // Reject an encapsulation key ML-KEM would not accept: FIPS 203's
        // modulus check, as the module applies it at encapsulation.
        let ek = Key::<EncapsulationKey768>::try_from(&b[..MLKEM_EK_LEN])
            .map_err(|_| Error::Malformed)?;
        EncapsulationKey768::new(&ek).map_err(|_| Error::Malformed)?;
        Ok(HybridPublic { raw: b.to_vec() })
    }

    fn x25519(&self) -> [u8; X25519_LEN] {
        let mut x = [0u8; X25519_LEN];
        x.copy_from_slice(&self.raw[MLKEM_EK_LEN..]);
        x
    }
}

fn combine(ss_m: &[u8], ss_x: &[u8], ct_x: &[u8], pk_x: &[u8]) -> [u8; 32] {
    backend::sha3_256(&[ss_m, ss_x, ct_x, pk_x, XWING_LABEL])
}

/// X-Wing encapsulation to `pk`: returns (shared secret, ciphertext).
fn encapsulate(pk: &HybridPublic) -> Result<([u8; 32], Vec<u8>), Error> {
    let pk_x = pk.x25519();
    // The ephemeral key is 32 bytes from the backend; x25519-dalek clamps them in the
    // multiplication, and `eph` wipes itself on drop.
    let mut eph_bytes = Zeroizing::new([0u8; X25519_LEN]);
    backend::fill_random(&mut eph_bytes[..]);
    let eph = StaticSecret::from(*eph_bytes);
    let ct_x = XPublic::from(&eph).to_bytes();
    let ss_x = eph.diffie_hellman(&XPublic::from(pk_x));
    let (ct_m, ss_m) =
        backend::mlkem768_encapsulate(&pk.raw[..MLKEM_EK_LEN]).map_err(|_| Error::Unwrap)?;
    let ss = combine(&ss_m[..], ss_x.as_bytes(), &ct_x, &pk_x);
    let mut ct = Vec::with_capacity(HYBRID_CIPHERTEXT_LEN);
    ct.extend_from_slice(&ct_m);
    ct.extend_from_slice(&ct_x);
    Ok((ss, ct))
}

/// X-Wing decapsulation of `ct` (1120 bytes) with `sk`: returns the shared secret.
/// The raw KEM, exposed for the known-answer tests.
pub fn xwing_decapsulate(sk: &HybridSecret, ct: &[u8]) -> Result<[u8; 32], Error> {
    if ct.len() != HYBRID_CIPHERTEXT_LEN {
        return Err(Error::Unwrap);
    }
    let (ct_m, ct_x) = ct.split_at(MLKEM_CT_LEN);
    let ss_m = backend::mlkem768_decapsulate(&sk.mlkem_dk, ct_m).map_err(|_| Error::Unwrap)?;
    let mut eph = [0u8; X25519_LEN];
    eph.copy_from_slice(ct_x);
    // x25519-dalek's SharedSecret zeroizes itself on drop.
    let ss_x = sk.x25519.diffie_hellman(&XPublic::from(eph));
    let ss = combine(&ss_m[..], ss_x.as_bytes(), ct_x, &sk.public.x25519());
    Ok(ss)
}

fn kek(ss: &[u8; 32]) -> Result<backend::Secret32, Error> {
    backend::hkdf_sha256(ss, WRAP_INFO_V2).map_err(|_| Error::Unwrap)
}

/// Wrap `dek` to a hybrid recipient under suite v2.
pub fn wrap_dek_v2(dek: &[u8; KEY_LEN], recipient: &HybridPublic) -> Result<WrappedDek, Error> {
    let (mut ss, ct) = encapsulate(recipient)?;
    let k = kek(&ss)?;
    ss.zeroize();
    let aad = wrap_aad(SUITE_V2, &ct, &recipient.raw);
    let (nonce, wct) = backend::aes256gcm_seal(&k, &aad, &dek[..]).map_err(|_| Error::Unwrap)?;
    Ok(WrappedDek {
        suite: SUITE_V2.to_string(),
        epk_b64: b64e(&ct),
        nonce_b64: b64e(&nonce),
        wct_b64: b64e(&wct),
    })
}

/// Recover the DEK from a v2 wrap with the recipient's hybrid key. A v1 wrap
/// returns [`Error::Unwrap`]: it opens only with the P-256 key ([`crate::unwrap_dek`]).
pub fn unwrap_dek_v2(w: &WrappedDek, recipient: &HybridSecret) -> Result<[u8; KEY_LEN], Error> {
    if !crate::supported(&w.suite) {
        return Err(Error::UnsupportedSuite);
    }
    if w.suite != SUITE_V2 {
        return Err(Error::Unwrap);
    }
    let ct = b64(&w.epk_b64)?;
    let nonce = b64(&w.nonce_b64)?;
    let wct = b64(&w.wct_b64)?;
    if nonce.len() != NONCE_LEN {
        return Err(Error::Unwrap);
    }
    let mut ss = xwing_decapsulate(recipient, &ct)?;
    let k = kek(&ss)?;
    ss.zeroize();
    let aad = wrap_aad(&w.suite, &ct, &recipient.public.raw);
    let mut pt = backend::aes256gcm_open(&k, &nonce, &aad, &wct).map_err(|_| Error::Unwrap)?;
    if pt.len() != KEY_LEN {
        pt.zeroize();
        return Err(Error::Unwrap);
    }
    let mut dek = [0u8; KEY_LEN];
    dek.copy_from_slice(&pt);
    pt.zeroize();
    Ok(dek)
}

#[cfg(test)]
mod zeroize_tests {
    use super::*;
    use zeroize::ZeroizeOnDrop;

    fn wipes_on_drop<T: ZeroizeOnDrop>() {}

    /// Every type that holds hybrid secret key material wipes itself on drop:
    /// the ML-KEM decapsulation key (ml-kem's `zeroize` feature), and x25519-dalek's
    /// static and shared secrets (its `zeroize` feature). `HybridSecret` wipes its
    /// seed in its own `Drop`. This fails to compile if a dependency loses its
    /// zeroize support.
    #[test]
    fn secret_key_types_zeroize() {
        wipes_on_drop::<DecapsulationKey768>();
        wipes_on_drop::<StaticSecret>();
        wipes_on_drop::<x25519_dalek::SharedSecret>();
    }
}
