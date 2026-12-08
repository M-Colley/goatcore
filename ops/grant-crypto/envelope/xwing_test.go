package envelope

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"testing"
)

type xwingKAT struct {
	SK, PK, CT, SS string
}

func loadXWingKAT(t *testing.T) []xwingKAT {
	t.Helper()
	raw, err := os.ReadFile("testdata/xwing-kat.json")
	if err != nil {
		t.Fatal(err)
	}
	var f struct{ Vectors []xwingKAT }
	if err := json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	if len(f.Vectors) == 0 {
		t.Fatal("no X-Wing vectors")
	}
	return f.Vectors
}

func unhex(t *testing.T, s string) []byte {
	t.Helper()
	b, err := hex.DecodeString(s)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

// TestXWingKAT checks key expansion and decapsulation against the published
// X-Wing test vectors (draft-ietf-hpke-pq, KEM 0x647a).
func TestXWingKAT(t *testing.T) {
	for i, v := range loadXWingKAT(t) {
		k, err := NewHybridPrivateKey(unhex(t, v.SK))
		if err != nil {
			t.Fatalf("vector %d: %v", i, err)
		}
		if got := k.PublicKey().Bytes(); !bytes.Equal(got, unhex(t, v.PK)) {
			t.Fatalf("vector %d: public key differs from the vector", i)
		}
		ss, err := xwingDecapsulate(k, unhex(t, v.CT))
		if err != nil {
			t.Fatalf("vector %d: decapsulate: %v", i, err)
		}
		if !bytes.Equal(ss, unhex(t, v.SS)) {
			t.Fatalf("vector %d: shared secret differs from the vector", i)
		}
	}
}

func TestHybridPublicKeyRoundTrip(t *testing.T) {
	k, err := GenerateHybridKey()
	if err != nil {
		t.Fatal(err)
	}
	p, err := NewHybridPublicKey(k.PublicKey().Bytes())
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(p.Bytes(), k.PublicKey().Bytes()) || len(p.Bytes()) != HybridPublicKeyLen {
		t.Fatal("hybrid public key did not round-trip")
	}
	k2, err := NewHybridPrivateKey(k.Bytes())
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(k2.PublicKey().Bytes(), k.PublicKey().Bytes()) {
		t.Fatal("hybrid private key did not round-trip through its seed")
	}
	if _, err := NewHybridPublicKey(k.PublicKey().Bytes()[1:]); err == nil {
		t.Fatal("short hybrid public key accepted")
	}
}

func TestWrapUnwrapHybrid(t *testing.T) {
	dek := mustDEK(t)
	k, err := GenerateHybridKey()
	if err != nil {
		t.Fatal(err)
	}
	w, err := WrapDEKHybrid(dek, k.PublicKey())
	if err != nil {
		t.Fatal(err)
	}
	if w.Suite != SuiteV2X25519MLKEM768 || len(w.EphemeralPub) != HybridCiphertextLen {
		t.Fatalf("v2 wrap: suite %q, epk %d bytes", w.Suite, len(w.EphemeralPub))
	}
	got, err := UnwrapDEKHybrid(w, k)
	if err != nil || got != dek {
		t.Fatalf("UnwrapDEKHybrid: %v", err)
	}

	other, err := GenerateHybridKey()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := UnwrapDEKHybrid(w, other); !errors.Is(err, ErrUnwrap) {
		t.Fatalf("wrong hybrid key: want ErrUnwrap, got %v", err)
	}
	if _, err := UnwrapDEK(w, echKey(t)); !errors.Is(err, ErrUnwrap) {
		t.Fatalf("P-256 key on a v2 wrap: want ErrUnwrap, got %v", err)
	}
	for _, mut := range []func(*WrappedDEK){
		func(x *WrappedDEK) { x.EphemeralPub[0] ^= 1 },                     // ML-KEM ciphertext
		func(x *WrappedDEK) { x.EphemeralPub[HybridCiphertextLen-1] ^= 1 }, // X25519 ephemeral
		func(x *WrappedDEK) { x.Ciphertext[0] ^= 1 },
		func(x *WrappedDEK) { x.EphemeralPub = x.EphemeralPub[:100] },
	} {
		c := w
		c.EphemeralPub = append([]byte(nil), w.EphemeralPub...)
		c.Ciphertext = append([]byte(nil), w.Ciphertext...)
		mut(&c)
		if _, err := UnwrapDEKHybrid(c, k); !errors.Is(err, ErrUnwrap) {
			t.Fatalf("tampered v2 wrap: want ErrUnwrap, got %v", err)
		}
	}
}

// TestMixedBundleV1AndV2 is the transition shape: one signed bundle holding a v1
// wrap for a P-256 member and a v2 wrap for a hybrid member; each opens its own
// slot, the signature covers both, and envelopes of either suite open.
func TestMixedBundleV1AndV2(t *testing.T) {
	dek := mustDEK(t)
	ec := echKey(t)
	hk, err := GenerateHybridKey()
	if err != nil {
		t.Fatal(err)
	}
	b, err := NewBundle("rs", 3, dek, map[string]RecipientKey{"classic": {Pub: ec.PublicKey()}})
	if err != nil {
		t.Fatal(err)
	}
	w2, err := WrapDEKHybrid(dek, hk.PublicKey())
	if err != nil {
		t.Fatal(err)
	}
	b.Members["hybrid"] = w2
	signer, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	if err := SignBundle(&b, "key-service", signer); err != nil {
		t.Fatal(err)
	}
	wire, err := b.Marshal()
	if err != nil {
		t.Fatal(err)
	}
	pb, err := ParseBundle(wire)
	if err != nil {
		t.Fatal(err)
	}
	if err := VerifyBundle(pb, &signer.PublicKey); err != nil {
		t.Fatalf("verify mixed bundle: %v", err)
	}
	d1, err := UnwrapDEK(pb.Members["classic"], ec)
	if err != nil || d1 != dek {
		t.Fatalf("v1 member: %v", err)
	}
	d2, err := UnwrapDEKHybrid(pb.Members["hybrid"], hk)
	if err != nil || d2 != dek {
		t.Fatalf("v2 member: %v", err)
	}

	env, err := Seal(dek, "rs", 3, []byte("payload"), []byte("data/rs/x"))
	if err != nil {
		t.Fatal(err)
	}
	if pt, err := Open(d2, env, []byte("data/rs/x")); err != nil || string(pt) != "payload" {
		t.Fatalf("v1 envelope with the DEK from a v2 wrap: %v", err)
	}

	// A swapped v2 wrap breaks the signature.
	pb.Members["hybrid"].EphemeralPub[5] ^= 1
	if err := VerifyBundle(pb, &signer.PublicKey); !errors.Is(err, ErrBadSignature) {
		t.Fatalf("tampered v2 slot: want ErrBadSignature, got %v", err)
	}
}

// TestOpenAcceptsV2Envelope: an envelope labeled v2 (payload AEAD as v1, suite
// bound in the AAD) opens; a reader accepts both labels.
func TestOpenAcceptsV2Envelope(t *testing.T) {
	dek := mustDEK(t)
	env := sealSuite(t, dek, SuiteV2X25519MLKEM768, "rs", 1, []byte("pq"), nil)
	pt, err := Open(dek, env, nil)
	if err != nil || string(pt) != "pq" {
		t.Fatalf("Open v2 envelope: %v", err)
	}
	env.Suite = SuiteV1ECDHP256
	if _, err := Open(dek, env, nil); !errors.Is(err, ErrDecrypt) {
		t.Fatalf("v2 envelope relabeled v1: want ErrDecrypt, got %v", err)
	}
}

// sealSuite seals as a producer holding a generation of the given suite would
// (this package's Seal labels v1; the Rust datapath labels by the bundle's suite).
func sealSuite(t *testing.T, dek DEK, suite Suite, rs string, gen Generation, pt, additional []byte) Envelope {
	t.Helper()
	aead, err := gcm(dek)
	if err != nil {
		t.Fatal(err)
	}
	nonce := make([]byte, nonceLen)
	if _, err := rand.Read(nonce); err != nil {
		t.Fatal(err)
	}
	return Envelope{Suite: suite, ReleaseSet: rs, Generation: gen, Nonce: nonce,
		Ciphertext: aead.Seal(nil, nonce, pt, aad(suite, rs, gen, additional))}
}
