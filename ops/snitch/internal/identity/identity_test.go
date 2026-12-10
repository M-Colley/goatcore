package identity

import (
	"bytes"
	"encoding/hex"
	"testing"
)

var testMasterKey = []byte("0123456789abcdef0123456789abcdef")

// sealedBefore is "probe-peer-a" as Encrypt sealed it before the nonce moved into the module
// (cipher.NewGCM with a nonce drawn by the caller), under testMasterKey.
const sealedBefore = "901daa787755f02a5b5b7d725bdadf006c3bb41172c99032c78505c2a37397079dd8931e5a225bd0"

func TestEncryptDecryptRoundTrip(t *testing.T) {
	m, err := NewManager(testMasterKey)
	if err != nil {
		t.Fatal(err)
	}
	a, err := m.Encrypt("probe-peer-a")
	if err != nil {
		t.Fatal(err)
	}
	b, err := m.Encrypt("probe-peer-a")
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Equal(a, b) {
		t.Fatal("two seals of the same value are equal: the nonce is not fresh")
	}
	if want := 12 + len("probe-peer-a") + 16; len(a) != want {
		t.Fatalf("sealed length %d, want %d (nonce||ciphertext||tag)", len(a), want)
	}
	got, err := m.Decrypt(a)
	if err != nil || got != "probe-peer-a" {
		t.Fatalf("Decrypt = %q, %v", got, err)
	}
}

func TestDecryptOpensValuesSealedBefore(t *testing.T) {
	m, err := NewManager(testMasterKey)
	if err != nil {
		t.Fatal(err)
	}
	ct, err := hex.DecodeString(sealedBefore)
	if err != nil {
		t.Fatal(err)
	}
	got, err := m.Decrypt(ct)
	if err != nil || got != "probe-peer-a" {
		t.Fatalf("Decrypt = %q, %v", got, err)
	}
}

func TestDecryptRefusesShortAndTampered(t *testing.T) {
	m, err := NewManager(testMasterKey)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := m.Decrypt(make([]byte, 27)); err == nil {
		t.Fatal("Decrypt accepted 27 bytes")
	}
	ct, _ := hex.DecodeString(sealedBefore)
	ct[len(ct)-1] ^= 1
	if _, err := m.Decrypt(ct); err == nil {
		t.Fatal("Decrypt accepted a tampered tag")
	}
}
