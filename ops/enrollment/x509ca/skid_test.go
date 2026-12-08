package x509ca

import (
	"bytes"
	"crypto"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"math/big"
	"testing"
	"time"
)

// TestSubjectKeyIDMatchesGoCADefault checks subjectKeyID against the SubjectKeyId crypto/x509 sets
// on a CA certificate whose template carries none (RFC 7093 section 2, method 1, Go 1.25 and
// later), for both key types x509ca issues.
func TestSubjectKeyIDMatchesGoCADefault(t *testing.T) {
	ecKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	_, edKey, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name string
		key  crypto.Signer
	}{{"ecdsa-p256", ecKey}, {"ed25519", edKey}} {
		t.Run(tc.name, func(t *testing.T) {
			tpl := &x509.Certificate{
				SerialNumber:          big.NewInt(1),
				Subject:               pkix.Name{CommonName: "skid"},
				NotBefore:             time.Now().Add(-time.Minute),
				NotAfter:              time.Now().Add(time.Hour),
				KeyUsage:              x509.KeyUsageCertSign,
				BasicConstraintsValid: true,
				IsCA:                  true,
			}
			der, err := x509.CreateCertificate(rand.Reader, tpl, tpl, tc.key.Public(), tc.key)
			if err != nil {
				t.Fatal(err)
			}
			cert, err := x509.ParseCertificate(der)
			if err != nil {
				t.Fatal(err)
			}
			got, err := subjectKeyID(tc.key.Public())
			if err != nil {
				t.Fatal(err)
			}
			if len(got) != 20 || !bytes.Equal(got, cert.SubjectKeyId) {
				t.Fatalf("subjectKeyID = %x, crypto/x509 CA default = %x", got, cert.SubjectKeyId)
			}
		})
	}
}
