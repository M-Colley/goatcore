package x509ca

import (
	"crypto/ecdsa"
	"crypto/fips140"
	"crypto/sha1" //nolint:gosec // The test checks that the module refuses SHA-1.
	"crypto/x509"
	"encoding/pem"
	"os"
	"runtime/debug"
	"testing"
)

// fipsModuleBuild is the Go Cryptographic Module snapshot enrollment is built against (GOFIPS140):
// CMVP certificate 5247, row 8 of docs/design/validated-encryption-every-hop.md.
const fipsModuleBuild = "v1.0.0-c2097c7c"

// TestFIPS140Issuance proves X.509 issuance runs inside the Go Cryptographic Module. It runs when
// ENROLLMENT_EXPECT_FIPS140 is set, as job unit of .github/workflows/enrollment.yml sets it, with
// GOFIPS140=v1.0.0-c2097c7c and GODEBUG=fips140=only: the module is enabled and enforced in the
// test process, SHA-1 is refused, and a root, an intermediate, and ECDSA P-256 and Ed25519 leaves
// from each are issued, every one signed with ECDSA P-256 and SHA-256, and each signature verifies.
func TestFIPS140Issuance(t *testing.T) {
	if os.Getenv("ENROLLMENT_EXPECT_FIPS140") == "" {
		t.Skip("set ENROLLMENT_EXPECT_FIPS140=1 with GOFIPS140 and GODEBUG=fips140=only to run the module check")
	}
	var built string
	if bi, ok := debug.ReadBuildInfo(); ok {
		for _, s := range bi.Settings {
			if s.Key == "GOFIPS140" {
				built = s.Value
			}
		}
	}
	if built != fipsModuleBuild {
		t.Fatalf("GOFIPS140 build setting = %q, want %q", built, fipsModuleBuild)
	}
	if !fips140.Enabled() || !fips140.Enforced() {
		t.Fatalf("module enabled=%t enforced=%t, want both (GODEBUG=fips140=only)", fips140.Enabled(), fips140.Enforced())
	}
	func() {
		defer func() {
			if recover() == nil {
				t.Error("SHA-1 was not refused: the module is not enforcing fips140=only")
			}
		}()
		_ = sha1.Sum([]byte("x")) //nolint:gosec // Expected to panic under fips140=only.
	}()

	signer := newFakeSigner(t, "fips-ca")
	_, rootCert, err := GenerateRootCert(signer, RootCertOptions{})
	if err != nil {
		t.Fatalf("GenerateRootCert: %v", err)
	}
	intCertPEM, intKeyPEM, err := GenerateIntermediate(signer, rootCert, IntermediateCertOptions{})
	if err != nil {
		t.Fatalf("GenerateIntermediate: %v", err)
	}
	intCert := fipsParseCert(t, intCertPEM)
	intKey := fipsParseECKey(t, intKeyPEM)
	roots := x509.NewCertPool()
	roots.AddCert(rootCert)
	if err := intCert.CheckSignatureFrom(rootCert); err != nil {
		t.Fatalf("intermediate not signed by the root: %v", err)
	}
	for _, c := range []*x509.Certificate{rootCert, intCert} {
		if c.SignatureAlgorithm != x509.ECDSAWithSHA256 {
			t.Fatalf("%s: signature algorithm %v, want ECDSAWithSHA256", c.Subject.CommonName, c.SignatureAlgorithm)
		}
	}
	for _, kt := range []LeafKeyType{LeafKeyECDSAP256, LeafKeyEd25519} {
		tpl := &LeafTemplate{CommonName: "fips.test", OrgUnit: "fips-site", SANs: []string{"fips.test"}, KeyType: kt}
		direct, err := IssueCert(tpl, signer, rootCert)
		if err != nil {
			t.Fatalf("IssueCert (key type %d): %v", kt, err)
		}
		via, err := IssueCertViaIntermediate(tpl, intKey, intCert)
		if err != nil {
			t.Fatalf("IssueCertViaIntermediate (key type %d): %v", kt, err)
		}
		for _, issued := range []*Issued{direct, via} {
			leaf := fipsParseCert(t, issued.CertPEM)
			if leaf.SignatureAlgorithm != x509.ECDSAWithSHA256 {
				t.Fatalf("leaf (key type %d): signature algorithm %v, want ECDSAWithSHA256", kt, leaf.SignatureAlgorithm)
			}
		}
		// The root is single-tier (MaxPathLen 0), so the leaf from the root is path-validated and
		// the leaf from the intermediate is checked signature by signature, as
		// TestIntermediate_ChainValidates does.
		if _, err := fipsParseCert(t, direct.CertPEM).Verify(x509.VerifyOptions{Roots: roots, DNSName: "fips.test"}); err != nil {
			t.Fatalf("leaf from the root (key type %d) does not verify: %v", kt, err)
		}
		if err := fipsParseCert(t, via.CertPEM).CheckSignatureFrom(intCert); err != nil {
			t.Fatalf("leaf from the intermediate (key type %d): %v", kt, err)
		}
	}
}

func fipsParseCert(t *testing.T, certPEM []byte) *x509.Certificate {
	t.Helper()
	block, _ := pem.Decode(certPEM)
	if block == nil {
		t.Fatal("certificate PEM did not decode")
	}
	c, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		t.Fatalf("parse certificate: %v", err)
	}
	return c
}

func fipsParseECKey(t *testing.T, keyPEM []byte) *ecdsa.PrivateKey {
	t.Helper()
	block, _ := pem.Decode(keyPEM)
	if block == nil {
		t.Fatal("key PEM did not decode")
	}
	k, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	if err != nil {
		t.Fatalf("parse PKCS8 key: %v", err)
	}
	ec, ok := k.(*ecdsa.PrivateKey)
	if !ok {
		t.Fatalf("intermediate key is %T, want *ecdsa.PrivateKey", k)
	}
	return ec
}
