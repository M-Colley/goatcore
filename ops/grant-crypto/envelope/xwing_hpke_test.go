//go:build go1.26

package envelope

import (
	"bytes"
	"crypto/hpke"
	"testing"
)

// TestXWingMatchesStdlibHPKE: the Go standard library's MLKEM768-X25519 KEM
// (crypto/hpke, Go 1.26) derives the same public key from the same seed.
func TestXWingMatchesStdlibHPKE(t *testing.T) {
	requireX25519(t)
	for i := 0; i < 8; i++ {
		k, err := GenerateHybridKey()
		if err != nil {
			t.Fatal(err)
		}
		sk, err := hpke.MLKEM768X25519().NewPrivateKey(k.Bytes())
		if err != nil {
			t.Fatal(err)
		}
		if !bytes.Equal(sk.PublicKey().Bytes(), k.PublicKey().Bytes()) {
			t.Fatal("public key differs from crypto/hpke MLKEM768X25519")
		}
	}
}
