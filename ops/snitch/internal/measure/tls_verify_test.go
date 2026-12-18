package measure

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

// testCA issues server certificates for the tests below.
type testCA struct {
	cert *x509.Certificate
	key  *ecdsa.PrivateKey
	pool *x509.CertPool
}

func newTestCA(t *testing.T) *testCA {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{
		SerialNumber:          big.NewInt(1),
		Subject:               pkix.Name{CommonName: "snitch test CA"},
		NotBefore:             time.Now().Add(-48 * time.Hour),
		NotAfter:              time.Now().Add(48 * time.Hour),
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign,
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := x509.ParseCertificate(der)
	pool := x509.NewCertPool()
	pool.AddCert(cert)
	return &testCA{cert: cert, key: key, pool: pool}
}

// issue returns a server certificate for names, valid from notBefore to notAfter.
func (ca *testCA) issue(t *testing.T, notBefore, notAfter time.Time, names ...string) tls.Certificate {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(time.Now().UnixNano()),
		Subject:      pkix.Name{CommonName: names[0]},
		NotBefore:    notBefore,
		NotAfter:     notAfter,
		KeyUsage:     x509.KeyUsageDigitalSignature,
		ExtKeyUsage:  []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	for _, n := range names {
		if ip := net.ParseIP(n); ip != nil {
			tmpl.IPAddresses = append(tmpl.IPAddresses, ip)
		} else {
			tmpl.DNSNames = append(tmpl.DNSNames, n)
		}
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, ca.cert, &key.PublicKey, ca.key)
	if err != nil {
		t.Fatal(err)
	}
	leaf, _ := x509.ParseCertificate(der)
	return tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key, Leaf: leaf}
}

// serveTLS starts an HTTPS server presenting cert and returns its host and port.
func serveTLS(t *testing.T, cert tls.Certificate) (string, int) {
	t.Helper()
	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	}))
	srv.TLS = &tls.Config{Certificates: []tls.Certificate{cert}, MinVersion: tls.VersionTLS12}
	srv.StartTLS()
	t.Cleanup(srv.Close)
	host, port, _ := net.SplitHostPort(strings.TrimPrefix(srv.URL, "https://"))
	p, _ := strconv.Atoi(port)
	return host, p
}

func TestVerifyRelayChain(t *testing.T) {
	ca := newTestCA(t)
	other := newTestCA(t)
	now := time.Now()
	valid := ca.issue(t, now.Add(-time.Hour), now.Add(time.Hour), "relay.example.net").Leaf
	expired := ca.issue(t, now.Add(-24*time.Hour), now.Add(-time.Hour), "relay.example.net").Leaf
	forged := other.issue(t, now.Add(-time.Hour), now.Add(time.Hour), "relay.example.net").Leaf

	cases := []struct {
		name  string
		leaf  *x509.Certificate
		host  string
		valid bool
	}{
		{"issued for the name by a trusted issuer", valid, "relay.example.net", true},
		{"expired, but genuine: verifies so its expiry is reported", expired, "relay.example.net", true},
		{"another name", valid, "other.example.net", false},
		{"untrusted issuer", forged, "relay.example.net", false},
	}
	for _, c := range cases {
		err := verifyRelayChain([]*x509.Certificate{c.leaf}, c.host, ca.pool, now)
		if (err == nil) != c.valid {
			t.Errorf("%s: err = %v, want valid=%v", c.name, err, c.valid)
		}
	}
	if err := verifyRelayChain(nil, "relay.example.net", ca.pool, now); err == nil {
		t.Error("an empty chain verified")
	}
}

func TestProbeRelayCertRefusesAnUnverifiedCertificate(t *testing.T) {
	ca := newTestCA(t)
	other := newTestCA(t)
	now := time.Now()
	ctx := context.Background()

	host, port := serveTLS(t, ca.issue(t, now.Add(-time.Hour), now.Add(time.Hour), "127.0.0.1"))
	if certs, err := probeRelayCert(ctx, host, port, ca.pool, false); err != nil || len(certs) == 0 {
		t.Fatalf("trusted certificate refused: %v", err)
	}

	host, port = serveTLS(t, other.issue(t, now.Add(-time.Hour), now.Add(time.Hour), "127.0.0.1"))
	if _, err := probeRelayCert(ctx, host, port, ca.pool, false); err == nil {
		t.Fatal("certificate from an untrusted issuer accepted off bench")
	}
	if certs, err := probeRelayCert(ctx, host, port, ca.pool, true); err != nil || len(certs) == 0 {
		t.Fatalf("bench host did not read the unverified certificate: %v", err)
	}

	host, port = serveTLS(t, ca.issue(t, now.Add(-48*time.Hour), now.Add(-time.Hour), "127.0.0.1"))
	certs, err := probeRelayCert(ctx, host, port, ca.pool, false)
	if err != nil || len(certs) == 0 {
		t.Fatalf("genuine expired certificate refused: %v", err)
	}
	if d := DaysUntilExpiry(certs[0].NotAfter, now); d > 0 {
		t.Fatalf("expired certificate reported %d days until expiry", d)
	}
}

func TestHTTPTimingMeasureNeedsAVerifiedCertificate(t *testing.T) {
	ca := newTestCA(t)
	other := newTestCA(t)
	now := time.Now()
	ctx := context.Background()

	host, port := serveTLS(t, ca.issue(t, now.Add(-time.Hour), now.Add(time.Hour), "relay.example.net"))
	addr := net.JoinHostPort(host, strconv.Itoa(port))
	if _, tlsMs, fb := httpTimingMeasure(ctx, addr, "relay.example.net", ca.pool); tlsMs <= 0 || fb <= 0 {
		t.Fatalf("verified relay not timed: tls=%v firstbyte=%v", tlsMs, fb)
	}
	if _, tlsMs, fb := httpTimingMeasure(ctx, addr, "other.example.net", ca.pool); tlsMs != 0 || fb != 0 {
		t.Fatalf("certificate for another name timed: tls=%v firstbyte=%v", tlsMs, fb)
	}

	host, port = serveTLS(t, other.issue(t, now.Add(-time.Hour), now.Add(time.Hour), "relay.example.net"))
	addr = net.JoinHostPort(host, strconv.Itoa(port))
	if _, tlsMs, fb := httpTimingMeasure(ctx, addr, "relay.example.net", ca.pool); tlsMs != 0 || fb != 0 {
		t.Fatalf("certificate from an untrusted issuer timed: tls=%v firstbyte=%v", tlsMs, fb)
	}
}
