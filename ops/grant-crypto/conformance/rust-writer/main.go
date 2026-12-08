// The independent Go reference verifies and opens upgraded Rust writer output.
package main

import (
	"bytes"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"io"
	"os"

	"github.com/usareur-af/goatcore/ops/grant-crypto/envelope"
)

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	if len(os.Args) != 1 {
		panic("expected the synthetic fixture on stdin")
	}
	data, err := io.ReadAll(os.Stdin)
	must(err)
	var fixture struct {
		Bundle      envelope.KeyBundle `json:"bundle"`
		Envelope    envelope.Envelope  `json:"envelope"`
		V2Bundle    envelope.KeyBundle `json:"v2_bundle"`
		V2Envelope  envelope.Envelope  `json:"v2_envelope"`
		MemberPKCS8 string             `json:"member_pkcs8_pem"`
		SignerSPKI  []byte             `json:"signer_spki_der_b64"`
	}
	must(json.Unmarshal(data, &fixture))
	expectedSigner, err := ecdh.P256().NewPrivateKey(bytes.Repeat([]byte{2}, 32))
	must(err)
	public, err := x509.ParsePKIXPublicKey(fixture.SignerSPKI)
	must(err)
	signer, ok := public.(*ecdsa.PublicKey)
	if !ok {
		panic("Go did not recover an ECDSA SPKI public key")
	}
	signerECDH, err := signer.ECDH()
	must(err)
	if !signerECDH.Equal(expectedSigner.PublicKey()) {
		panic("Go did not recover the expected SPKI public key")
	}
	block, _ := pem.Decode([]byte(fixture.MemberPKCS8))
	if block == nil {
		panic("Rust omitted the synthetic PKCS8 key")
	}
	private, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	must(err)
	if key, ok := private.(*ecdsa.PrivateKey); !ok || !bytes.Equal(key.D.FillBytes(make([]byte, 32)), bytes.Repeat([]byte{1}, 32)) {
		panic("Go did not recover the expected PKCS8 private key")
	}
	must(envelope.VerifyBundle(fixture.Bundle, signer))
	member, err := ecdh.P256().NewPrivateKey(bytes.Repeat([]byte{1}, 32))
	must(err)
	wrapped, ok := fixture.Bundle.Members["fixture-member"]
	if !ok {
		panic("Rust writer omitted the member")
	}
	dek, err := envelope.UnwrapDEK(wrapped, member)
	must(err)
	if !bytes.Equal(dek[:], bytes.Repeat([]byte{3}, 32)) {
		panic("Go recovered a different DEK")
	}
	hybrid, err := envelope.NewHybridPrivateKey(bytes.Repeat([]byte{5}, 32))
	must(err)
	hybridWrap, ok := fixture.Bundle.Members["fixture-hybrid-member"]
	if !ok || hybridWrap.Suite != envelope.SuiteV2X25519MLKEM768 {
		panic("Rust writer omitted the v2 member")
	}
	hybridDEK, err := envelope.UnwrapDEKHybrid(hybridWrap, hybrid)
	must(err)
	if hybridDEK != dek {
		panic("Go recovered a different DEK from the v2 wrap")
	}
	plaintext, err := envelope.Open(dek, fixture.Envelope, []byte("data/fixture/topic"))
	must(err)
	if string(plaintext) != "RustCrypto wire fixture" {
		panic("Go recovered different plaintext")
	}
	if _, err = envelope.Open(dek, fixture.Envelope, []byte("data/fixture/other")); err == nil {
		panic("Go accepted the wrong topic")
	}
	outsider, err := ecdh.P256().NewPrivateKey(bytes.Repeat([]byte{4}, 32))
	must(err)
	if _, err = envelope.UnwrapDEK(wrapped, outsider); err == nil {
		panic("Go accepted an outsider")
	}
	tampered := fixture.Bundle
	tampered.Sig = append([]byte(nil), tampered.Sig...)
	tampered.Sig[0] ^= 1
	if err = envelope.VerifyBundle(tampered, signer); err == nil {
		panic("Go accepted a changed signature")
	}
	tagged := fixture.Envelope
	tagged.Generation++
	if _, err = envelope.Open(dek, tagged, []byte("data/fixture/topic")); err == nil {
		panic("Go accepted a changed generation")
	}
	// The suite v2 writer: an all-v2 bundle labeled v2, and an envelope labeled v2.
	must(envelope.VerifyBundle(fixture.V2Bundle, signer))
	if fixture.V2Bundle.Suite != envelope.SuiteV2X25519MLKEM768 {
		panic("the Rust v2 writer did not label its bundle v2")
	}
	for id, w := range fixture.V2Bundle.Members {
		if w.Suite != envelope.SuiteV2X25519MLKEM768 {
			panic("the Rust v2 writer wrote a non-v2 slot for " + id)
		}
	}
	v2Member, err := envelope.NewHybridPrivateKey(bytes.Repeat([]byte{6}, 32))
	must(err)
	v2DEK, err := envelope.UnwrapDEKHybrid(fixture.V2Bundle.Members["fixture-v2-member"], v2Member)
	must(err)
	if fixture.V2Envelope.Suite != envelope.SuiteV2X25519MLKEM768 {
		panic("the Rust v2 writer's producer did not label its envelope v2")
	}
	v2Plain, err := envelope.Open(v2DEK, fixture.V2Envelope, []byte("data/fixture/topic"))
	must(err)
	if string(v2Plain) != "RustCrypto v2 writer fixture" {
		panic("Go recovered different plaintext from the v2 envelope")
	}
	relabeled := fixture.V2Envelope
	relabeled.Suite = envelope.SuiteV1ECDHP256
	if _, err = envelope.Open(v2DEK, relabeled, []byte("data/fixture/topic")); err == nil {
		panic("Go accepted a v2 envelope relabeled v1")
	}
	fmt.Println("PASS: independent Go reads Rust PKCS8/SPKI, verifies the signature, unwraps the DEK from the v1 and the v2 (X-Wing) slot, opens the payload, and rejects changed context/outsider/signature; opens the Rust suite v2 writer's all-v2 bundle and v2-labeled envelope and rejects a relabeled one")
}
