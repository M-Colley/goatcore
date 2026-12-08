package x509ca

import (
	"crypto"
	"crypto/sha256"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/asn1"
	"errors"
	"fmt"
)

// subjectKeyID returns the SubjectKeyIdentifier for pub: the leftmost 160 bits of the SHA-256 hash
// of the subjectPublicKey BIT STRING (RFC 7093 section 2, method 1). crypto/x509 sets the same value
// on a CA certificate whose template carries none (Go 1.25 and later). Every certificate x509ca
// issues, root, intermediate and leaf, carries it.
func subjectKeyID(pub crypto.PublicKey) ([]byte, error) {
	der, err := x509.MarshalPKIXPublicKey(pub)
	if err != nil {
		return nil, fmt.Errorf("marshal public key: %w", err)
	}
	var spki struct {
		Algorithm pkix.AlgorithmIdentifier
		PublicKey asn1.BitString
	}
	rest, err := asn1.Unmarshal(der, &spki)
	if err != nil {
		return nil, fmt.Errorf("parse SubjectPublicKeyInfo: %w", err)
	}
	if len(rest) != 0 {
		return nil, errors.New("parse SubjectPublicKeyInfo: trailing data")
	}
	sum := sha256.Sum256(spki.PublicKey.Bytes)
	return sum[:20], nil
}
