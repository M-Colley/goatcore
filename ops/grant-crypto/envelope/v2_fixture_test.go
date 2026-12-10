package envelope

import (
	"bytes"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/x509"
	"encoding/json"
	"flag"
	"os"
	"testing"
)

// v2FixturePath is a v2 bundle and envelope written by this Go reference and
// opened by the Rust core (sdk/core/tests/pqc_roundtrip.rs): the Go→Rust half of
// the v2 interop check. The Rust→Go half is tests/rustcrypto_wire_interop.sh.
// Regenerate with: go test -run TestV2Fixture -write-v2-fixture
const v2FixturePath = "testdata/v2-fixture.json"

var writeV2 = flag.Bool("write-v2-fixture", false, "rewrite "+v2FixturePath)

type v2Fixture struct {
	Note        string    `json:"note"`
	HybridSeed  []byte    `json:"hybrid_seed"`
	ClassicPriv []byte    `json:"classic_p256_scalar"`
	SignerSPKI  []byte    `json:"signer_spki_der"`
	Keyexpr     string    `json:"keyexpr"`
	Plaintext   string    `json:"plaintext"`
	Bundle      KeyBundle `json:"bundle"`
	EnvelopeV1  Envelope  `json:"envelope_v1"`
	EnvelopeV2  Envelope  `json:"envelope_v2"`
}

func TestV2Fixture(t *testing.T) {
	requireX25519(t)
	if *writeV2 {
		writeV2Fixture(t)
	}
	raw, err := os.ReadFile(v2FixturePath)
	if err != nil {
		t.Fatal(err)
	}
	var f v2Fixture
	if err := json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	pub, err := x509.ParsePKIXPublicKey(f.SignerSPKI)
	if err != nil {
		t.Fatal(err)
	}
	if err := VerifyBundle(f.Bundle, pub.(*ecdsa.PublicKey)); err != nil {
		t.Fatal(err)
	}
	hk, err := NewHybridPrivateKey(f.HybridSeed)
	if err != nil {
		t.Fatal(err)
	}
	d2, err := UnwrapDEKHybrid(f.Bundle.Members["hybrid"], hk)
	if err != nil {
		t.Fatal(err)
	}
	ck, err := ecdh.P256().NewPrivateKey(f.ClassicPriv)
	if err != nil {
		t.Fatal(err)
	}
	d1, err := UnwrapDEK(f.Bundle.Members["classic"], ck)
	if err != nil || d1 != d2 {
		t.Fatalf("classic slot: %v", err)
	}
	for _, env := range []Envelope{f.EnvelopeV1, f.EnvelopeV2} {
		pt, err := Open(d2, env, []byte(f.Keyexpr))
		if err != nil || !bytes.Equal(pt, []byte(f.Plaintext)) {
			t.Fatalf("open %s envelope: %v", env.Suite, err)
		}
	}
}

func writeV2Fixture(t *testing.T) {
	t.Helper()
	dek := mustDEK(t)
	ck := echKey(t)
	hk, err := GenerateHybridKey()
	if err != nil {
		t.Fatal(err)
	}
	signer := ecdsaKey(t)
	b, err := NewBundle("fixture-rs", 9, dek, map[string]RecipientKey{"classic": {Pub: ck.PublicKey()}})
	if err != nil {
		t.Fatal(err)
	}
	if b.Members["hybrid"], err = WrapDEKHybrid(dek, hk.PublicKey()); err != nil {
		t.Fatal(err)
	}
	b.Suite = SuiteV2X25519MLKEM768
	if err := SignBundle(&b, "key-service", signer); err != nil {
		t.Fatal(err)
	}
	spki, err := x509.MarshalPKIXPublicKey(&signer.PublicKey)
	if err != nil {
		t.Fatal(err)
	}
	const keyexpr, pt = "data/fixture-rs/topic", "v2 fixture payload"
	env1, err := Seal(dek, "fixture-rs", 9, []byte(pt), []byte(keyexpr))
	if err != nil {
		t.Fatal(err)
	}
	f := v2Fixture{
		Note:        "suite v2 interop fixture written by the Go reference (envelope/v2_fixture_test.go); synthetic throwaway keys",
		HybridSeed:  hk.Bytes(),
		ClassicPriv: ck.Bytes(),
		SignerSPKI:  spki,
		Keyexpr:     keyexpr,
		Plaintext:   pt,
		Bundle:      b,
		EnvelopeV1:  env1,
		EnvelopeV2:  sealSuite(t, dek, SuiteV2X25519MLKEM768, "fixture-rs", 9, []byte(pt), []byte(keyexpr)),
	}
	out, err := json.MarshalIndent(f, "", "  ")
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(v2FixturePath, append(out, '\n'), 0o644); err != nil {
		t.Fatal(err)
	}
}
