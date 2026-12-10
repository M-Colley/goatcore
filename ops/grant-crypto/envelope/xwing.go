package envelope

import (
	"crypto/ecdh"
	"crypto/mlkem"
	"crypto/rand"
	"crypto/sha3"
	"errors"
	"fmt"
)

// X-Wing (MLKEM768-X25519): the hybrid KEM behind suite v2-x25519-mlkem768. It
// runs an ML-KEM-768 encapsulation and an X25519 exchange and combines both shared
// secrets with SHA3-256, so the result stays secret if either one holds. This is
// the construction of draft-connolly-cfrg-xwing-kem, as fixed for HPKE in
// draft-ietf-hpke-pq (KEM 0x647a): the combiner hashes the label last, keys are a
// 32-byte seed, and the test vectors in testdata/xwing-kat.json are that draft's.
// WIRE-FORMAT.md pins the revision.
const (
	// HybridSeedLen is the size of a hybrid (X-Wing) private key: one seed.
	HybridSeedLen = 32
	// HybridPublicKeyLen is ML-KEM-768 encapsulation key (1184) ‖ X25519 point (32).
	HybridPublicKeyLen = mlkem.EncapsulationKeySize768 + 32
	// HybridCiphertextLen is ML-KEM-768 ciphertext (1088) ‖ X25519 ephemeral (32).
	HybridCiphertextLen = mlkem.CiphertextSize768 + 32
)

// xwingLabel is the six bytes `\./` `/^\` the X-Wing combiner appends.
var xwingLabel = []byte{0x5c, 0x2e, 0x2f, 0x2f, 0x5e, 0x5c}

// HybridPrivateKey is a recipient's X-Wing private key. Only the seed is stored;
// the ML-KEM and X25519 keys are expanded from it.
type HybridPrivateKey struct {
	seed [HybridSeedLen]byte
	dk   *mlkem.DecapsulationKey768
	x    *ecdh.PrivateKey
	pub  *HybridPublicKey
}

// HybridPublicKey is a recipient's X-Wing public key, as published to writers.
type HybridPublicKey struct {
	ek  *mlkem.EncapsulationKey768
	x   *ecdh.PublicKey
	raw []byte
}

// GenerateHybridKey returns a fresh X-Wing private key from the system CSPRNG.
func GenerateHybridKey() (*HybridPrivateKey, error) {
	seed := make([]byte, HybridSeedLen)
	if _, err := rand.Read(seed); err != nil {
		return nil, fmt.Errorf("envelope: hybrid seed: %w", err)
	}
	return NewHybridPrivateKey(seed)
}

// NewHybridPrivateKey expands a 32-byte X-Wing seed: SHAKE256(seed) yields the
// 64-byte ML-KEM-768 seed (d ‖ z) and then the 32-byte X25519 private key.
func NewHybridPrivateKey(seed []byte) (*HybridPrivateKey, error) {
	if len(seed) != HybridSeedLen {
		return nil, errors.New("envelope: hybrid private key must be a 32-byte seed")
	}
	expanded := sha3.SumSHAKE256(seed, mlkem.SeedSize+32)
	dk, err := mlkem.NewDecapsulationKey768(expanded[:mlkem.SeedSize])
	if err != nil {
		return nil, fmt.Errorf("envelope: hybrid ML-KEM key: %w", err)
	}
	x, err := ecdh.X25519().NewPrivateKey(expanded[mlkem.SeedSize:])
	if err != nil {
		return nil, fmt.Errorf("envelope: hybrid X25519 key: %w", err)
	}
	k := &HybridPrivateKey{dk: dk, x: x}
	copy(k.seed[:], seed)
	raw := make([]byte, 0, HybridPublicKeyLen)
	raw = append(raw, dk.EncapsulationKey().Bytes()...)
	raw = append(raw, x.PublicKey().Bytes()...)
	k.pub = &HybridPublicKey{ek: dk.EncapsulationKey(), x: x.PublicKey(), raw: raw}
	return k, nil
}

// Bytes returns the 32-byte seed. Handle it as secret key material.
func (k *HybridPrivateKey) Bytes() []byte { return append([]byte(nil), k.seed[:]...) }

// PublicKey returns the recipient's public key.
func (k *HybridPrivateKey) PublicKey() *HybridPublicKey { return k.pub }

// NewHybridPublicKey parses a published X-Wing public key (1216 bytes).
func NewHybridPublicKey(b []byte) (*HybridPublicKey, error) {
	if len(b) != HybridPublicKeyLen {
		return nil, fmt.Errorf("envelope: hybrid public key is %d bytes, want %d", len(b), HybridPublicKeyLen)
	}
	ek, err := mlkem.NewEncapsulationKey768(b[:mlkem.EncapsulationKeySize768])
	if err != nil {
		return nil, fmt.Errorf("envelope: hybrid ML-KEM public key: %w", err)
	}
	x, err := ecdh.X25519().NewPublicKey(b[mlkem.EncapsulationKeySize768:])
	if err != nil {
		return nil, fmt.Errorf("envelope: hybrid X25519 public key: %w", err)
	}
	return &HybridPublicKey{ek: ek, x: x, raw: append([]byte(nil), b...)}, nil
}

// Bytes returns the public key encoding: ML-KEM encapsulation key ‖ X25519 point.
func (p *HybridPublicKey) Bytes() []byte { return append([]byte(nil), p.raw...) }

func xwingCombine(ssM, ssX, ctX, pkX []byte) []byte {
	in := make([]byte, 0, len(ssM)+len(ssX)+len(ctX)+len(pkX)+len(xwingLabel))
	in = append(in, ssM...)
	in = append(in, ssX...)
	in = append(in, ctX...)
	in = append(in, pkX...)
	in = append(in, xwingLabel...)
	ss := sha3.Sum256(in)
	return ss[:]
}

// xwingEncapsulate returns the X-Wing shared secret and ciphertext for pub.
func xwingEncapsulate(pub *HybridPublicKey) (ss, ct []byte, err error) {
	eph, err := ecdh.X25519().GenerateKey(rand.Reader)
	if err != nil {
		return nil, nil, fmt.Errorf("envelope: hybrid ephemeral: %w", err)
	}
	ssX, err := eph.ECDH(pub.x)
	if err != nil {
		return nil, nil, fmt.Errorf("envelope: hybrid x25519: %w", err)
	}
	ssM, ctM := pub.ek.Encapsulate()
	ctX := eph.PublicKey().Bytes()
	ct = make([]byte, 0, HybridCiphertextLen)
	ct = append(ct, ctM...)
	ct = append(ct, ctX...)
	return xwingCombine(ssM, ssX, ctX, pub.x.Bytes()), ct, nil
}

// xwingDecapsulate recovers the X-Wing shared secret from ct.
func xwingDecapsulate(k *HybridPrivateKey, ct []byte) ([]byte, error) {
	if len(ct) != HybridCiphertextLen {
		return nil, ErrUnwrap
	}
	ctM, ctX := ct[:mlkem.CiphertextSize768], ct[mlkem.CiphertextSize768:]
	ssM, err := k.dk.Decapsulate(ctM)
	if err != nil {
		return nil, ErrUnwrap
	}
	ephX, err := ecdh.X25519().NewPublicKey(ctX)
	if err != nil {
		return nil, ErrUnwrap
	}
	ssX, err := k.x.ECDH(ephX)
	if err != nil {
		return nil, ErrUnwrap
	}
	return xwingCombine(ssM, ssX, ctX, k.x.PublicKey().Bytes()), nil
}
