package envelope

import (
	"errors"
	"testing"
)

// TestSuiteStamped confirms every artifact carries the classical suite id, so a
// consumer can dispatch on it and (once a second suite exists) old and new coexist.
func TestSuiteStamped(t *testing.T) {
	dek := mustDEK(t)
	env, err := Seal(dek, "rs", 1, []byte("hello"), nil)
	if err != nil {
		t.Fatal(err)
	}
	if env.Suite != SuiteV1ECDHP256 {
		t.Fatalf("envelope suite = %q, want %q", env.Suite, SuiteV1ECDHP256)
	}

	rk := echKey(t)
	w, err := WrapDEK(dek, rk.PublicKey())
	if err != nil {
		t.Fatal(err)
	}
	if w.Suite != SuiteV1ECDHP256 {
		t.Fatalf("wrap suite = %q, want %q", w.Suite, SuiteV1ECDHP256)
	}

	b, err := NewBundle("rs", 1, dek, map[string]RecipientKey{"m": {Pub: rk.PublicKey()}})
	if err != nil {
		t.Fatal(err)
	}
	if b.Suite != SuiteV1ECDHP256 {
		t.Fatalf("bundle suite = %q, want %q", b.Suite, SuiteV1ECDHP256)
	}
}

// TestOpenRejectsUnsupportedSuite proves the envelope fails closed on a suite this
// build does not implement — an unknown or empty/absent one — and that it is
// reported as a capability error, not a decryption failure.
func TestOpenRejectsUnsupportedSuite(t *testing.T) {
	dek := mustDEK(t)
	env, err := Seal(dek, "rs", 1, []byte("hello"), nil)
	if err != nil {
		t.Fatal(err)
	}
	for _, s := range []Suite{"", "v9-made-up"} {
		e := env
		e.Suite = s
		if _, err := Open(dek, e, nil); !errors.Is(err, ErrUnsupportedSuite) {
			t.Fatalf("Open with suite %q: want ErrUnsupportedSuite, got %v", s, err)
		}
	}
}

// TestUnwrapRejectsUnsupportedSuite is the same fail-closed guard on the wrap.
func TestUnwrapRejectsUnsupportedSuite(t *testing.T) {
	dek := mustDEK(t)
	rk := echKey(t)
	w, err := WrapDEK(dek, rk.PublicKey())
	if err != nil {
		t.Fatal(err)
	}
	w.Suite = "v9-made-up"
	if _, err := UnwrapDEK(w, rk); !errors.Is(err, ErrUnsupportedSuite) {
		t.Fatalf("Unwrap with unknown suite: want ErrUnsupportedSuite, got %v", err)
	}
}

// TestSuiteRelabelFailsAuthentication: the suite is bound into the AEAD's
// additional data, so relabeling a v1 artifact as v2 (both supported) fails
// authentication rather than being read under the other suite.
func TestSuiteRelabelFailsAuthentication(t *testing.T) {
	requireX25519(t)
	dek := mustDEK(t)
	env, err := Seal(dek, "rs", 1, []byte("hello"), nil)
	if err != nil {
		t.Fatal(err)
	}
	env.Suite = SuiteV2X25519MLKEM768
	if _, err := Open(dek, env, nil); !errors.Is(err, ErrDecrypt) {
		t.Fatalf("Open of a v1 envelope relabeled v2: want ErrDecrypt, got %v", err)
	}

	rk := echKey(t)
	w, err := WrapDEK(dek, rk.PublicKey())
	if err != nil {
		t.Fatal(err)
	}
	w.Suite = SuiteV2X25519MLKEM768
	if _, err := UnwrapDEK(w, rk); !errors.Is(err, ErrUnwrap) {
		t.Fatalf("UnwrapDEK of a v1 wrap relabeled v2: want ErrUnwrap, got %v", err)
	}
	hk, err := GenerateHybridKey()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := UnwrapDEKHybrid(w, hk); !errors.Is(err, ErrUnwrap) {
		t.Fatalf("UnwrapDEKHybrid of a v1 wrap relabeled v2: want ErrUnwrap, got %v", err)
	}
}
