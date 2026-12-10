//go:build !nopiv

package ca

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"path/filepath"
	"testing"
)

func TestAgeSignerCloseZeroesTheScalar(t *testing.T) {
	k, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	d := k.D //nolint:staticcheck // SA1019: Close zeroes D itself (age_ca.go), so the test reads D to see it
	s := &AgeSigner{id: "test", priv: k}
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	if d.Sign() != 0 {
		t.Fatal("Close left the private scalar in memory")
	}
	if s.PublicKey() != nil {
		t.Fatal("PublicKey after Close")
	}
	if err := s.Close(); err != nil {
		t.Fatalf("second Close: %v", err)
	}
}

func TestYubikeySignerSignDigest(t *testing.T) {
	k, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	s := &YubikeySigner{id: "test", priv: k, pub: &k.PublicKey}
	if s.ID() != "test" || s.PublicKey() != &k.PublicKey {
		t.Fatal("ID or PublicKey wrong")
	}
	msg := []byte("bundle")
	sig, err := s.Sign(msg)
	if err != nil {
		t.Fatalf("Sign: %v", err)
	}
	digest := sha256.Sum256(msg)
	if !ecdsa.VerifyASN1(&k.PublicKey, digest[:], sig) {
		t.Fatal("signature does not verify")
	}
	if _, err := s.SignDigest(digest[:31]); err == nil {
		t.Fatal("a 31-byte digest was signed")
	}
	if err := s.Close(); err != nil {
		t.Fatalf("Close with no device handle: %v", err)
	}
	if _, err := s.SignDigest(digest[:]); err == nil {
		t.Fatal("signed after Close")
	}
}

func TestDefaultAuditLogPath(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	if got, want := DefaultAuditLogPath(), filepath.Join(home, ".goat", "ca-audit.jsonl"); got != want {
		t.Errorf("with HOME: %q, want %q", got, want)
	}
	t.Setenv("HOME", "")
	if got := DefaultAuditLogPath(); got != "./ca-audit.jsonl" {
		t.Errorf("without HOME: %q, want ./ca-audit.jsonl", got)
	}
}
