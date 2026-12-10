// Package intent holds the re-enrolment intent of PHOENIX (ADR 1319 decision
// 7, docs/design/phoenix-reenrolment-intents.md): the signed note the hub's
// portal issues for a machine the import released, which the machine's
// custodian redeems at the owner site's portal. It is pure: no database, no
// HTTP. It builds, signs, verifies and checks the document; the registry keeps
// the redeemed nonces and the API decides who may redeem.
package intent

import (
	"crypto"
	"crypto/ecdsa"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/carriage"
)

// Schema is the intent document's schema name (design §2).
const Schema = "goat.reenrolment.intent/v1"

// Prefix is prepended to the canonical intent before signing, so a signature
// over an intent is never a signature over any other document.
const Prefix = "goat-reenrolment-intent-v1\n"

// Lifetime is how long an intent is good for: the lifetime of a person's
// recovery code (ADR 1319 decision 7).
const Lifetime = 24 * time.Hour

// Modes an intent is issued in, as signed into the extract.
const (
	ModeEviction = "eviction"
	ModeHygiene  = "hygiene"
)

// Intent is the goat.reenrolment.intent/v1 document (design §2).
type Intent struct {
	Schema           string   `json:"schema"`
	Goatnet          string   `json:"goatnet"`
	Element          string   `json:"element"`
	Class            string   `json:"class"`
	Groups           []string `json:"groups"`
	OwnerSite        string   `json:"owner_site"`
	Generation       int64    `json:"generation"`
	ValidationRecord string   `json:"validation_record"`
	Mode             string   `json:"mode"`
	Custodian        string   `json:"custodian"`
	EndpointEvidence string   `json:"endpoint_evidence,omitempty"`
	Nonce            string   `json:"nonce"`
	NotAfter         string   `json:"not_after"`
	Signer           string   `json:"signer"`
	Signature        string   `json:"signature,omitempty"`
}

// NewNonce returns 32 random bytes, base64url without padding.
func NewNonce() (string, error) {
	b := make([]byte, 32)
	if _, err := rand.Read(b); err != nil {
		return "", fmt.Errorf("intent nonce: %w", err)
	}
	return base64.RawURLEncoding.EncodeToString(b), nil
}

func isSHA256Hex(s string) bool {
	if len(s) != 64 {
		return false
	}
	_, err := hex.DecodeString(s)
	return err == nil && strings.ToLower(s) == s
}

// Validate checks that an intent is well formed, before signing and after
// verifying. It does not judge it against a portal's state (Check does).
func (in *Intent) Validate() error {
	switch {
	case in.Schema != Schema:
		return fmt.Errorf("intent: schema is %q, want %q", in.Schema, Schema)
	case in.Goatnet == "", in.Element == "", in.Class == "", in.OwnerSite == "", in.Custodian == "":
		return errors.New("intent: goatnet, element, class, owner_site and custodian are all required")
	case len(in.Groups) == 0:
		return errors.New("intent: names no group")
	case in.Generation < 1:
		return errors.New("intent: generation must be the slot generation the hold set (1 or more)")
	case !isSHA256Hex(in.ValidationRecord):
		return errors.New("intent: validation_record must be a lowercase hex SHA-256")
	case in.Mode != ModeEviction && in.Mode != ModeHygiene:
		return fmt.Errorf("intent: mode is %q, want %q or %q", in.Mode, ModeEviction, ModeHygiene)
	case in.Mode == ModeEviction && !isSHA256Hex(in.EndpointEvidence):
		return errors.New("intent: an eviction intent binds the machine's decision 6 evidence (endpoint_evidence, a lowercase hex SHA-256)")
	case in.Mode == ModeHygiene && in.EndpointEvidence != "":
		return errors.New("intent: a hygiene intent carries no endpoint_evidence")
	}
	if b, err := base64.RawURLEncoding.DecodeString(in.Nonce); err != nil || len(b) != 32 {
		return errors.New("intent: nonce must be 32 bytes, base64url without padding")
	}
	if _, err := time.Parse(carriage.TimeLayout, in.NotAfter); err != nil {
		return fmt.Errorf("intent: not_after is not RFC 3339 UTC whole seconds: %w", err)
	}
	seen := map[string]bool{}
	for _, g := range in.Groups {
		if g == "" || seen[g] {
			return fmt.Errorf("intent: group %q is empty or repeated", g)
		}
		seen[g] = true
	}
	return nil
}

// Signer is the hub portal's intent signing identity: an ECDSA P-256 key and
// its certificate. It is its own key, never the carriage signer's (design §3).
type Signer struct {
	Key  *ecdsa.PrivateKey
	Cert *x509.Certificate
}

// ParseSigner reads the intent signer from PEM bytes. The key must be ECDSA
// P-256 and match the certificate, which must carry a common name.
func ParseSigner(keyPEM, certPEM []byte) (*Signer, error) {
	s, err := carriage.ParseSigner(keyPEM, certPEM)
	if err != nil {
		return nil, fmt.Errorf("intent signer: %w", err)
	}
	return &Signer{Key: s.Key, Cert: s.Cert}, nil
}

// Fingerprint is the SHA-256 of a certificate's DER bytes, lowercase hex: the
// value each portal pins for the intent signer (design §3).
func Fingerprint(c *x509.Certificate) string {
	sum := sha256.Sum256(c.Raw)
	return hex.EncodeToString(sum[:])
}

// Sign validates in, sets its signer and expiry from now, and returns the
// signed canonical document. The nonce must already be set (NewNonce).
func (s *Signer) Sign(in Intent, now time.Time) ([]byte, error) {
	in.Schema = Schema
	in.Signer = s.Cert.Subject.CommonName
	in.NotAfter = carriage.FormatTime(now.Add(Lifetime))
	in.Signature = ""
	if err := in.Validate(); err != nil {
		return nil, err
	}
	body, err := carriage.Canonical(in)
	if err != nil {
		return nil, err
	}
	digest := sha256.Sum256(append([]byte(Prefix), body...))
	sig, err := s.Key.Sign(rand.Reader, digest[:], crypto.SHA256)
	if err != nil {
		return nil, fmt.Errorf("intent: sign: %w", err)
	}
	in.Signature = base64.StdEncoding.EncodeToString(sig)
	return carriage.Canonical(in)
}

// Digest is the SHA-256 of a signed intent's bytes, lowercase hex: what the
// validation record keeps in place of the intent itself (design §4).
func Digest(signed []byte) string {
	sum := sha256.Sum256(signed)
	return hex.EncodeToString(sum[:])
}

// Verify checks a signed intent against the signer certificate from the
// portal's configuration: the certificate's fingerprint is the pinned one, it
// chains to roots at now, and the signature verifies over the canonical
// document. It returns the decoded, validated intent. It does not judge
// expiry, site, custodian, nonce or generation (Check and the registry do).
func Verify(raw []byte, signer *x509.Certificate, pinned string, roots *x509.CertPool, now time.Time) (*Intent, error) {
	if pinned == "" || Fingerprint(signer) != strings.ToLower(pinned) {
		return nil, errors.New("intent: the signer certificate is not the pinned intent signer")
	}
	if err := carriage.VerifyChain(signer, roots, now); err != nil {
		return nil, fmt.Errorf("intent: %w", err)
	}
	var in Intent
	dec := json.NewDecoder(strings.NewReader(string(raw)))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&in); err != nil {
		return nil, fmt.Errorf("intent: %w", err)
	}
	sig := in.Signature
	if sig == "" {
		return nil, errors.New("intent: carries no signature")
	}
	in.Signature = ""
	body, err := carriage.Canonical(in)
	if err != nil {
		return nil, err
	}
	der, err := base64.StdEncoding.DecodeString(sig)
	if err != nil {
		return nil, errors.New("intent: the signature is not base64")
	}
	pub, ok := signer.PublicKey.(*ecdsa.PublicKey)
	if !ok {
		return nil, errors.New("intent: the signer key is not ECDSA")
	}
	digest := sha256.Sum256(append([]byte(Prefix), body...))
	if !ecdsa.VerifyASN1(pub, digest[:], der) {
		return nil, errors.New("intent: the signature does not verify")
	}
	if in.Signer != signer.Subject.CommonName {
		return nil, fmt.Errorf("intent: names signer %q, the certificate is %q", in.Signer, signer.Subject.CommonName)
	}
	if err := in.Validate(); err != nil {
		return nil, err
	}
	in.Signature = sig
	return &in, nil
}

// Check judges a verified intent against the redeeming portal, in the order of
// design §5 checks 2 to 4: the signed-in person is the custodian, the goatnet
// and the owner site are this portal's, and the intent has not expired. The
// nonce and the slot generation are checked by the registry in the mint's
// transaction.
func (in *Intent) Check(custodian, goatnet, site string, now time.Time) error {
	if custodian == "" || in.Custodian != custodian {
		return errors.New("intent: only its custodian may redeem it")
	}
	if in.Goatnet != goatnet {
		return fmt.Errorf("intent: is for goatnet %q, this is %q", in.Goatnet, goatnet)
	}
	if in.OwnerSite != site {
		return fmt.Errorf("intent: is redeemed at site %q, this is %q", in.OwnerSite, site)
	}
	notAfter, err := time.Parse(carriage.TimeLayout, in.NotAfter)
	if err != nil {
		return fmt.Errorf("intent: not_after: %w", err)
	}
	if !now.Before(notAfter) {
		return fmt.Errorf("intent: expired at %s", in.NotAfter)
	}
	return nil
}
