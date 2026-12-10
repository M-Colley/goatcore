package intent

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"math/big"
	"strings"
	"testing"
	"time"
)

var now = time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)

type pki struct {
	roots  *x509.CertPool
	signer *Signer
	other  *Signer
}

func cert(t *testing.T, cn string, serial int64, parent *x509.Certificate, parentKey *ecdsa.PrivateKey, ca bool) (*x509.Certificate, *ecdsa.PrivateKey) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(serial),
		Subject:      pkix.Name{CommonName: cn},
		NotBefore:    now.Add(-time.Hour),
		NotAfter:     now.Add(365 * 24 * time.Hour),
		ExtKeyUsage:  []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth},
		KeyUsage:     x509.KeyUsageDigitalSignature,
	}
	if ca {
		tmpl.IsCA, tmpl.BasicConstraintsValid = true, true
		tmpl.KeyUsage |= x509.KeyUsageCertSign
		tmpl.ExtKeyUsage = nil
	}
	if parent == nil {
		parent, parentKey = tmpl, key
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, parent, &key.PublicKey, parentKey)
	if err != nil {
		t.Fatal(err)
	}
	c, err := x509.ParseCertificate(der)
	if err != nil {
		t.Fatal(err)
	}
	return c, key
}

func newPKI(t *testing.T) pki {
	root, rootKey := cert(t, "zagros offline root", 1, nil, nil, true)
	pool := x509.NewCertPool()
	pool.AddCert(root)
	sc, sk := cert(t, "zagros-hub intent signer", 2, root, rootKey, false)
	oc, ok := cert(t, "zagros-hub carriage signer", 3, root, rootKey, false)
	return pki{roots: pool, signer: &Signer{Key: sk, Cert: sc}, other: &Signer{Key: ok, Cert: oc}}
}

func sample(t *testing.T) Intent {
	t.Helper()
	nonce, err := NewNonce()
	if err != nil {
		t.Fatal(err)
	}
	return Intent{
		Goatnet:          "zagros",
		Element:          "slot-0a1b2c",
		Class:            "SENSOR-FEED",
		Groups:           []string{"sensors", "zagros-b"},
		OwnerSite:        "zagros-b",
		Generation:       4,
		ValidationRecord: strings.Repeat("a", 64),
		Mode:             ModeEviction,
		Custodian:        "7b1e3c0e-0000-4000-8000-000000000001",
		EndpointEvidence: strings.Repeat("b", 64),
		Nonce:            nonce,
	}
}

func TestASignedIntentVerifiesAndPassesItsChecks(t *testing.T) {
	p := newPKI(t)
	raw, err := p.signer.Sign(sample(t), now)
	if err != nil {
		t.Fatal(err)
	}
	in, err := Verify(raw, p.signer.Cert, Fingerprint(p.signer.Cert), p.roots, now)
	if err != nil {
		t.Fatal(err)
	}
	if in.NotAfter != "2026-12-11T12:00:00Z" || in.Signer != "zagros-hub intent signer" {
		t.Fatalf("expiry %s signer %s", in.NotAfter, in.Signer)
	}
	if err := in.Check(in.Custodian, "zagros", "zagros-b", now.Add(23*time.Hour)); err != nil {
		t.Fatal(err)
	}
	if Digest(raw) == Digest(append([]byte(nil), raw[:len(raw)-1]...)) {
		t.Fatal("digest does not depend on the bytes")
	}
}

func TestVerifyRefusesAnythingButThePinnedSignerAndAnIntactDocument(t *testing.T) {
	p := newPKI(t)
	raw, err := p.signer.Sign(sample(t), now)
	if err != nil {
		t.Fatal(err)
	}
	otherRaw, err := p.other.Sign(sample(t), now)
	if err != nil {
		t.Fatal(err)
	}
	var doc map[string]any
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	doc["groups"] = []string{"sensors", "zagros-b", "admins"}
	widened, _ := json.Marshal(doc)
	doc["groups"] = []string{"sensors", "zagros-b"}
	doc["extra"] = "x"
	extra, _ := json.Marshal(doc)
	foreignRoots := x509.NewCertPool()
	foreignRoot, _ := cert(t, "another root", 9, nil, nil, true)
	foreignRoots.AddCert(foreignRoot)

	cases := map[string]struct {
		raw    []byte
		cert   *x509.Certificate
		pinned string
		roots  *x509.CertPool
		want   string
	}{
		"another CA leaf, same root": {otherRaw, p.other.Cert, Fingerprint(p.signer.Cert), p.roots, "not the pinned intent signer"},
		"no pin configured":          {raw, p.signer.Cert, "", p.roots, "not the pinned intent signer"},
		"signer outside the root":    {raw, p.signer.Cert, Fingerprint(p.signer.Cert), foreignRoots, "does not chain"},
		"groups widened after sign":  {widened, p.signer.Cert, Fingerprint(p.signer.Cert), p.roots, "does not verify"},
		"a field the schema lacks":   {extra, p.signer.Cert, Fingerprint(p.signer.Cert), p.roots, "unknown field"},
		"signed by the wrong key":    {otherRaw, p.signer.Cert, Fingerprint(p.signer.Cert), p.roots, "does not verify"},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			_, err := Verify(c.raw, c.cert, c.pinned, c.roots, now)
			if err == nil || !strings.Contains(err.Error(), c.want) {
				t.Fatalf("got %v, want %q", err, c.want)
			}
		})
	}
}

func TestCheckRefusesAnotherPersonSiteGoatnetOrAnExpiredIntent(t *testing.T) {
	p := newPKI(t)
	raw, err := p.signer.Sign(sample(t), now)
	if err != nil {
		t.Fatal(err)
	}
	in, err := Verify(raw, p.signer.Cert, Fingerprint(p.signer.Cert), p.roots, now)
	if err != nil {
		t.Fatal(err)
	}
	cases := map[string]struct {
		custodian, goatnet, site string
		at                       time.Time
		want                     string
	}{
		"a reader who is not the custodian": {"someone-else", "zagros", "zagros-b", now, "only its custodian"},
		"no signed-in person":               {"", "zagros", "zagros-b", now, "only its custodian"},
		"another goatnet":                   {in.Custodian, "other", "zagros-b", now, "goatnet"},
		"another site of the goatnet":       {in.Custodian, "zagros", "zagros-hub", now, "site"},
		"at the expiry":                     {in.Custodian, "zagros", "zagros-b", now.Add(Lifetime), "expired"},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			err := in.Check(c.custodian, c.goatnet, c.site, c.at)
			if err == nil || !strings.Contains(err.Error(), c.want) {
				t.Fatalf("got %v, want %q", err, c.want)
			}
		})
	}
}

func TestSignRefusesAMalformedIntent(t *testing.T) {
	p := newPKI(t)
	mut := map[string]func(*Intent){
		"eviction without decision 6 evidence": func(i *Intent) { i.EndpointEvidence = "" },
		"hygiene carrying evidence":            func(i *Intent) { i.Mode = ModeHygiene },
		"no custodian":                         func(i *Intent) { i.Custodian = "" },
		"no group":                             func(i *Intent) { i.Groups = nil },
		"repeated group":                       func(i *Intent) { i.Groups = []string{"a", "a"} },
		"generation zero":                      func(i *Intent) { i.Generation = 0 },
		"record not a SHA-256":                 func(i *Intent) { i.ValidationRecord = "abc" },
		"short nonce":                          func(i *Intent) { i.Nonce = "AAAA" },
		"unknown mode":                         func(i *Intent) { i.Mode = "routine" },
	}
	for name, m := range mut {
		t.Run(name, func(t *testing.T) {
			in := sample(t)
			m(&in)
			if _, err := p.signer.Sign(in, now); err == nil {
				t.Fatal("signed a malformed intent")
			}
		})
	}
	h := sample(t)
	h.Mode, h.EndpointEvidence = ModeHygiene, ""
	if _, err := p.signer.Sign(h, now); err != nil {
		t.Fatalf("hygiene intent without evidence: %v", err)
	}
}
