package envelope

import (
	"bytes"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/fips140"
	"crypto/rand"
	"os"
	"runtime/debug"
	"strings"
	"testing"
)

// fipsModuleBuild is the Go Cryptographic Module snapshot the reference is
// built against (GOFIPS140): CMVP certificate 5247, the module rows 1 and 8
// of docs/design/validated-encryption-every-hop.md also use.
const fipsModuleBuild = "v1.0.0-c2097c7c"

// requireX25519 skips a suite v2 test where X25519 is refused: the Go
// Cryptographic Module in fips140=only mode. X25519 is not a FIPS-approved
// key agreement, so suite v2 runs only where X25519 is allowed (fips140=on or
// off), and the design doc lists v2 as not validated.
func requireX25519(t *testing.T) {
	t.Helper()
	if _, err := ecdh.X25519().GenerateKey(rand.Reader); err != nil && fips140.Enabled() {
		t.Skipf("suite v2 needs X25519, refused by the FIPS module in fips140=only mode: %v", err)
	}
}

// TestFIPS140Module is the row 3 probe for the Go reference. It runs when
// GRANT_CRYPTO_EXPECT_FIPS140 is set, as the go-fips140 job in
// .github/workflows/grant-crypto.yml sets it, together with
// GOFIPS140=v1.0.0-c2097c7c and GODEBUG=fips140=only. It proves the module is
// in FIPS mode in the running process and enforced, that suite v1 (ECDH P-256,
// HKDF-SHA256, AES-256-GCM, ECDSA P-256) runs inside it, and that suite v2's
// X25519 is refused there.
func TestFIPS140Module(t *testing.T) {
	if os.Getenv("GRANT_CRYPTO_EXPECT_FIPS140") == "" {
		t.Skip("set GRANT_CRYPTO_EXPECT_FIPS140=1 with GOFIPS140 and GODEBUG=fips140=only to run the module probe")
	}
	bi, ok := debug.ReadBuildInfo()
	if !ok {
		t.Fatal("no build info")
	}
	var built string
	for _, s := range bi.Settings {
		if s.Key == "GOFIPS140" {
			built = s.Value
		}
	}
	if built != fipsModuleBuild {
		t.Fatalf("GOFIPS140 build setting = %q, want %q", built, fipsModuleBuild)
	}
	if !fips140.Enabled() {
		t.Fatal("crypto/fips140.Enabled() = false")
	}
	if !fips140Enforced() {
		t.Fatal("module not enforced: run with GODEBUG=fips140=only")
	}
	t.Logf("module %s (GOFIPS140=%s) enabled and enforced", fips140Version(), built)

	// Suite v1 end to end inside the module: wrap to a P-256 recipient, unwrap,
	// seal and open, and a signed bundle verified.
	recip, err := ecdh.P256().GenerateKey(rand.Reader)
	if err != nil {
		t.Fatalf("P-256 key: %v", err)
	}
	dek, err := NewDEK()
	if err != nil {
		t.Fatalf("NewDEK: %v", err)
	}
	w, err := WrapDEK(dek, recip.PublicKey())
	if err != nil {
		t.Fatalf("WrapDEK: %v", err)
	}
	got, err := UnwrapDEK(w, recip)
	if err != nil || got != dek {
		t.Fatalf("UnwrapDEK: %v", err)
	}
	env, err := Seal(dek, "rs", 1, []byte("in the module"), []byte("aad"))
	if err != nil {
		t.Fatalf("Seal: %v", err)
	}
	pt, err := Open(dek, env, []byte("aad"))
	if err != nil || !bytes.Equal(pt, []byte("in the module")) {
		t.Fatalf("Open: %v", err)
	}
	signer, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("ECDSA key: %v", err)
	}
	b, err := NewBundle("rs", 1, dek, map[string]RecipientKey{"m": {Pub: recip.PublicKey()}})
	if err != nil {
		t.Fatalf("NewBundle: %v", err)
	}
	if err := SignBundle(&b, "signer", signer); err != nil {
		t.Fatalf("SignBundle: %v", err)
	}
	if err := VerifyBundle(b, &signer.PublicKey); err != nil {
		t.Fatalf("VerifyBundle: %v", err)
	}

	// Suite v2 is outside: the module refuses its X25519 half.
	if _, err := GenerateHybridKey(); err == nil || !strings.Contains(err.Error(), "X25519") {
		t.Fatalf("GenerateHybridKey in fips140=only: want an X25519 refusal, got %v", err)
	}
}
