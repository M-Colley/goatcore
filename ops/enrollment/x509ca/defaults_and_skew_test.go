package x509ca

import (
	"crypto"
	"crypto/ecdsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/pem"
	"testing"
	"time"
)

func parsePEMCert(t *testing.T, b []byte) *x509.Certificate {
	t.Helper()
	block, _ := pem.Decode(b)
	if block == nil {
		t.Fatal("PEM did not decode")
	}
	c, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	return c
}

// checkSkew holds NotBefore at one minute before issue (encoded to the second).
func checkSkew(t *testing.T, what string, c *x509.Certificate, issued time.Time) {
	t.Helper()
	back := issued.Sub(c.NotBefore)
	if back < 50*time.Second || back > 62*time.Second {
		t.Errorf("%s NotBefore is %v before issue, want one minute", what, back)
	}
}

func newRoot(t *testing.T) (*fakeSigner, *x509.Certificate) {
	t.Helper()
	signer := newFakeSigner(t, "test-ca")
	start := time.Now()
	_, root, err := GenerateRootCert(signer, RootCertOptions{})
	if err != nil {
		t.Fatalf("GenerateRootCert: %v", err)
	}
	checkSkew(t, "root", root, start)
	return signer, root
}

func TestGenerateIntermediate_Defaults(t *testing.T) {
	signer, root := newRoot(t)
	start := time.Now()
	certPEM, _, err := GenerateIntermediate(signer, root, IntermediateCertOptions{})
	if err != nil {
		t.Fatal(err)
	}
	c := parsePEMCert(t, certPEM)
	if c.Subject.Organization[0] != DefaultOrganization || c.Subject.CommonName != DefaultIntermediateCommonName ||
		c.Subject.OrganizationalUnit[0] != "intermediate-ca" {
		t.Errorf("subject = %v, want the defaults", c.Subject)
	}
	if got, want := c.NotAfter.Sub(c.NotBefore), 5*365*24*time.Hour+time.Minute; got != want {
		t.Errorf("validity = %v, want %v", got, want)
	}
	checkSkew(t, "intermediate", c, start)
}

func TestGenerateIntermediate_KeepsGivenOptions(t *testing.T) {
	signer, root := newRoot(t)
	certPEM, _, err := GenerateIntermediate(signer, root, IntermediateCertOptions{
		Organization: "org-x", CommonName: "cn-x", OrgUnit: "ou-x", Validity: 48 * time.Hour,
	})
	if err != nil {
		t.Fatal(err)
	}
	c := parsePEMCert(t, certPEM)
	if c.Subject.Organization[0] != "org-x" || c.Subject.CommonName != "cn-x" || c.Subject.OrganizationalUnit[0] != "ou-x" {
		t.Errorf("subject = %v, want the given options", c.Subject)
	}
	if got := c.NotAfter.Sub(c.NotBefore); got != 48*time.Hour+time.Minute {
		t.Errorf("validity = %v, want 48h1m", got)
	}
}

func TestIssueCertViaIntermediate_Ed25519LeafAndSkew(t *testing.T) {
	signer, root := newRoot(t)
	certPEM, keyPEM, err := GenerateIntermediate(signer, root, IntermediateCertOptions{})
	if err != nil {
		t.Fatal(err)
	}
	intCert := parsePEMCert(t, certPEM)
	kb, _ := pem.Decode(keyPEM)
	k, err := x509.ParsePKCS8PrivateKey(kb.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	for _, kt := range []LeafKeyType{LeafKeyEd25519, LeafKeyECDSAP256} {
		start := time.Now()
		issued, err := IssueCertViaIntermediate(&LeafTemplate{CommonName: "leaf", OrgUnit: "lab", SANs: []string{"leaf.example.org"}, KeyType: kt},
			k.(*ecdsa.PrivateKey), intCert)
		if err != nil {
			t.Fatalf("key type %d: %v", kt, err)
		}
		leaf := parsePEMCert(t, issued.CertPEM)
		want := x509.ECDSA
		if kt == LeafKeyEd25519 {
			want = x509.Ed25519
		}
		if leaf.PublicKeyAlgorithm != want {
			t.Errorf("key type %d: leaf algorithm %v, want %v", kt, leaf.PublicKeyAlgorithm, want)
		}
		checkSkew(t, "leaf via intermediate", leaf, start)
	}
}

func TestIssueCert_Ed25519LeafCustomOrganizationAndSkew(t *testing.T) {
	signer, root := newRoot(t)
	start := time.Now()
	issued, err := IssueCert(&LeafTemplate{CommonName: "leaf", Organization: "org-x", OrgUnit: "lab",
		SANs: []string{"leaf.example.org"}, KeyType: LeafKeyEd25519}, signer, root)
	if err != nil {
		t.Fatal(err)
	}
	leaf := parsePEMCert(t, issued.CertPEM)
	if leaf.PublicKeyAlgorithm != x509.Ed25519 {
		t.Errorf("leaf algorithm %v, want Ed25519", leaf.PublicKeyAlgorithm)
	}
	if leaf.Subject.Organization[0] != "org-x" {
		t.Errorf("organization %v, want the template's org-x", leaf.Subject.Organization)
	}
	checkSkew(t, "leaf", leaf, start)
}

func TestSignerAdapterRefusesAnythingButSHA256(t *testing.T) {
	a := adapt(newFakeSigner(t, "test-ca"))
	digest := sha256.Sum256([]byte("x"))
	if _, err := a.Sign(nil, digest[:], nil); err == nil {
		t.Error("nil opts accepted")
	}
	if _, err := a.Sign(nil, digest[:], crypto.SHA384); err == nil {
		t.Error("SHA-384 accepted")
	}
	if _, err := a.Sign(nil, digest[:], crypto.SHA256); err != nil {
		t.Errorf("SHA-256 refused: %v", err)
	}
	if _, err := adapt(nil).Sign(nil, digest[:], crypto.SHA256); err == nil {
		t.Error("nil inner signer accepted")
	}
}
