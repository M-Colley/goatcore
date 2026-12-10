// SPDX-License-Identifier: Apache-2.0

package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"io"
	"math/big"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const td = "spiffe://zagros.zagros.example/"

type testCA struct {
	cert *x509.Certificate
	key  *ecdsa.PrivateKey
	pem  []byte
}

func newCA(t *testing.T) testCA {
	t.Helper()
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "test SPIRE CA"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), IsCA: true,
		BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := x509.ParseCertificate(der)
	return testCA{cert, key, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})}
}

// issue writes an SVID for spiffeID (with dnsName as its DNS name, as a SPIRE entry's
// -dns writes it) and the bundle into dir, and returns the paths.
func (ca testCA) issue(t *testing.T, dir, spiffeID, dnsName string) svid {
	t.Helper()
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	u, _ := url.Parse(spiffeID)
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(time.Now().UnixNano()), Subject: pkix.Name{CommonName: dnsName},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), URIs: []*url.URL{u},
		DNSNames: []string{dnsName}, KeyUsage: x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth, x509.ExtKeyUsageClientAuth}}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, ca.cert, &key.PublicKey, ca.key)
	if err != nil {
		t.Fatal(err)
	}
	kder, _ := x509.MarshalECPrivateKey(key)
	s := svid{filepath.Join(dir, "svid.pem"), filepath.Join(dir, "svid-key.pem"), filepath.Join(dir, "bundle.pem")}
	for p, b := range map[string][]byte{
		s.cert:   pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}),
		s.key:    pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: kder}),
		s.bundle: ca.pem,
	} {
		if err := os.WriteFile(p, b, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return s
}

func (s svid) clientTLS(t *testing.T, groups []tls.CurveID) *tls.Config {
	t.Helper()
	cert, pool, err := s.load()
	if err != nil {
		t.Fatal(err)
	}
	return &tls.Config{Certificates: []tls.Certificate{cert}, RootCAs: pool, ServerName: "door-admit-wiki",
		MinVersion: tls.VersionTLS13, CurvePreferences: groups}
}

// mtlsDoor starts the check on a mutual-TLS listener as main does.
func mtlsDoor(t *testing.T, ca testCA, upstream string, extra ...string) (string, *syncBuffer) {
	t.Helper()
	id := ca.issue(t, t.TempDir(), td+"door-admit-wiki", "door-admit-wiki")
	args := append([]string{"--listen", "127.0.0.1:0", "--upstream", upstream, "--rules", writeRules(t, testRules),
		"--tls-cert", id.cert, "--tls-key", id.key, "--tls-bundle", id.bundle,
		"--allow-client-id", td + "oauth2-proxy-ext-wiki", "--timeout", "5"}, extra...)
	c, err := parseFlags(args)
	if err != nil {
		t.Fatal(err)
	}
	d, srv, _, err := build(c)
	if err != nil {
		t.Fatal(err)
	}
	log := &syncBuffer{}
	d.log = log
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	go func() { _ = srv.ServeTLS(ln, "", "") }()
	t.Cleanup(func() { _ = srv.Close() })
	return ln.Addr().String(), log
}

func get(t *testing.T, addr string, conf *tls.Config) (*http.Response, string, error) {
	t.Helper()
	tr := &http.Transport{TLSClientConfig: conf}
	defer tr.CloseIdleConnections()
	req, _ := http.NewRequest("GET", "https://"+addr+"/page", nil)
	req.Header.Set("Authorization", admitted)
	resp, err := tr.RoundTrip(req)
	if err != nil {
		return nil, "", err
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	return resp, string(b), nil
}

func TestMutualTLSListener(t *testing.T) {
	ca := newCA(t)
	up, upSrv := newRecorder(t)
	addr, log := mtlsDoor(t, ca, upSrv.URL)

	oauth2proxy := ca.issue(t, t.TempDir(), td+"oauth2-proxy-ext-wiki", "oauth2-proxy-ext-wiki")
	resp, body, err := get(t, addr, oauth2proxy.clientTLS(t, clientGroups))
	if err != nil {
		t.Fatal(err)
	}
	if body != "upstream says hi" || len(up.take()) != 1 {
		t.Errorf("admitted over mutual TLS: %d %q", resp.StatusCode, body)
	}
	if resp.TLS.CurveID != tls.SecP256r1MLKEM768 || resp.TLS.Version != tls.VersionTLS13 {
		t.Errorf("negotiated %v, TLS %x; want SecP256r1MLKEM768, TLS 1.3", resp.TLS.CurveID, resp.TLS.Version)
	}
	if !strings.Contains(log.String(), `"tls":true`) {
		t.Errorf("the decision line records TLS: %s", log.String())
	}

	// Go's default list offers X25519MLKEM768 first; the listener asks again and
	// the handshake ends on SecP256r1MLKEM768.
	if resp, _, err := get(t, addr, oauth2proxy.clientTLS(t, nil)); err != nil || resp.TLS.CurveID != tls.SecP256r1MLKEM768 {
		t.Errorf("Go's default groups: %v %v", err, resp)
	}
	// P-256 alone and P-384 alone: accepted.
	for _, g := range []tls.CurveID{tls.CurveP256, tls.CurveP384} {
		if resp, _, err := get(t, addr, oauth2proxy.clientTLS(t, []tls.CurveID{g})); err != nil || resp.TLS.CurveID != g {
			t.Errorf("%v alone: %v", g, err)
		}
	}
	if got := up.take(); len(got) != 3 {
		t.Errorf("the three accepted handshakes forwarded %d requests", len(got))
	}

	refusals := map[string]*tls.Config{
		"X25519MLKEM768 alone":  oauth2proxy.clientTLS(t, []tls.CurveID{tls.X25519MLKEM768}),
		"X25519 alone":          oauth2proxy.clientTLS(t, []tls.CurveID{tls.X25519}),
		"another SPIFFE ID":     ca.issue(t, t.TempDir(), td+"oauth2-proxy-ext-other", "x").clientTLS(t, nil),
		"no client certificate": func() *tls.Config { c := oauth2proxy.clientTLS(t, nil); c.Certificates = nil; return c }(),
		"another CA":            newCA(t).issue(t, t.TempDir(), td+"oauth2-proxy-ext-wiki", "x").clientTLS(t, nil),
	}
	for name, conf := range refusals {
		if name == "another CA" {
			conf.RootCAs = oauth2proxy.clientTLS(t, nil).RootCAs
		}
		if _, _, err := get(t, addr, conf); err == nil {
			t.Errorf("%s: the handshake succeeded", name)
		}
	}
	if got := up.take(); len(got) != 0 {
		t.Errorf("refused handshakes forwarded %d requests", len(got))
	}
}

// TestSVIDRotation: spiffe-helper rewrites the SVID in place; the next handshake uses it.
func TestSVIDRotation(t *testing.T) {
	ca := newCA(t)
	dir := t.TempDir()
	id := ca.issue(t, dir, td+"door-admit-wiki", "door-admit-wiki")
	conf, err := serverTLS(id, []string{td + "oauth2-proxy-ext-wiki"})
	if err != nil {
		t.Fatal(err)
	}
	first, _ := conf.GetConfigForClient(nil)
	ca.issue(t, dir, td+"door-admit-wiki", "door-admit-wiki")
	second, _ := conf.GetConfigForClient(nil)
	if string(first.Certificates[0].Certificate[0]) == string(second.Certificates[0].Certificate[0]) {
		t.Error("the rotated SVID was not read")
	}
}

func TestHTTPSUpstream(t *testing.T) {
	ca := newCA(t)
	upID := ca.issue(t, t.TempDir(), td+"wiki", "wiki-backend")
	up := &recorder{}
	var peer string
	upSrv := &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		peer = r.TLS.PeerCertificates[0].URIs[0].String()
		up.ServeHTTP(w, r)
	})}
	upConf, _ := serverTLS(upID, []string{td + "door-admit-wiki"})
	upSrv.TLSConfig = upConf
	ln, _ := net.Listen("tcp", "127.0.0.1:0")
	go func() { _ = upSrv.ServeTLS(ln, "", "") }()
	t.Cleanup(func() { _ = upSrv.Close() })
	oauth2proxy := ca.issue(t, t.TempDir(), td+"oauth2-proxy-ext-wiki", "oauth2-proxy-ext-wiki")

	addr, _ := mtlsDoor(t, ca, "https://"+ln.Addr().String(),
		"--upstream-server-name", "wiki-backend", "--upstream-spiffe-id", td+"wiki")
	if _, body, err := get(t, addr, oauth2proxy.clientTLS(t, clientGroups)); err != nil || body != "upstream says hi" {
		t.Fatalf("through an https upstream: %v %q", err, body)
	}
	if peer != td+"door-admit-wiki" {
		t.Errorf("the upstream saw client %q", peer)
	}

	wrong, _ := mtlsDoor(t, ca, "https://"+ln.Addr().String(),
		"--upstream-server-name", "wiki-backend", "--upstream-spiffe-id", td+"not-the-wiki")
	if resp, _, err := get(t, wrong, oauth2proxy.clientTLS(t, clientGroups)); err != nil || resp.StatusCode != http.StatusBadGateway {
		t.Errorf("an upstream with another SPIFFE ID: %v %v", err, resp)
	}
}

func TestFlags(t *testing.T) {
	if _, err := parseFlags([]string{"--upstream", "http://192.0.2.1:80"}); err == nil ||
		!strings.Contains(err.Error(), "--rules") || !strings.Contains(err.Error(), "--tls-cert") {
		t.Errorf("missing flags: %v", err)
	}
	ca := newCA(t)
	id := ca.issue(t, t.TempDir(), td+"door-admit-wiki", "door-admit-wiki")
	base := []string{"--rules", writeRules(t, testRules), "--tls-cert", id.cert, "--tls-key", id.key, "--tls-bundle", id.bundle}
	for _, c := range []struct{ name, upstream, want string }{
		{"a path on the upstream", "http://192.0.2.1:80/x", "--upstream must be"},
		{"another scheme", "ftp://192.0.2.1", "--upstream must be"},
		{"https without the upstream's names", "https://192.0.2.1:443", "--upstream-server-name"},
		{"no allowed client", "http://192.0.2.1:80", "--allow-client-id"},
	} {
		cfg, err := parseFlags(append([]string{"--upstream", c.upstream}, base...))
		if err == nil {
			_, _, _, err = build(cfg)
		}
		if err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s: %v", c.name, err)
		}
	}
}
