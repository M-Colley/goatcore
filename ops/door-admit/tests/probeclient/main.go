// SPDX-License-Identifier: Apache-2.0

// probeclient is the TLS side of tests/fips-probe.sh. Run it built with GOFIPS140
// and under GODEBUG=fips140=only, so the client is in FIPS mode too.
//
//	probeclient certs DIR      write a test CA, door-admit's SVID and two client SVIDs
//	probeclient dial ADDR DIR  run every handshake check against door-admit at ADDR
//
// Each check prints "PASS <name>" or "FAIL <name>: <why>"; the exit status is the
// number of failures.
package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/pem"
	"fmt"
	"io"
	"math/big"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"time"
)

const (
	td         = "spiffe://zagros.example/"
	serverName = "door-admit-probe"
)

func main() {
	if len(os.Args) < 3 {
		fmt.Fprintln(os.Stderr, "usage: probeclient certs DIR | probeclient dial ADDR DIR")
		os.Exit(2)
	}
	switch os.Args[1] {
	case "certs":
		if err := certs(os.Args[2]); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(2)
		}
	case "dial":
		if len(os.Args) != 4 {
			os.Exit(2)
		}
		os.Exit(dial(os.Args[2], os.Args[3]))
	default:
		os.Exit(2)
	}
}

func certs(dir string) error {
	caKey, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	caTmpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "probe SPIRE CA"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(2 * time.Hour), IsCA: true,
		BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	caDER, err := x509.CreateCertificate(rand.Reader, caTmpl, caTmpl, &caKey.PublicKey, caKey)
	if err != nil {
		return err
	}
	ca, _ := x509.ParseCertificate(caDER)
	// World-readable on purpose: throwaway material the container user reads.
	if err := os.WriteFile(filepath.Join(dir, "bundle.pem"), pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: caDER}), 0o644); err != nil {
		return err
	}
	for name, id := range map[string]string{"door-admit": "door-admit-probe", "client": "oauth2-proxy-ext-probe", "other": "oauth2-proxy-ext-other"} {
		key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
		u, _ := url.Parse(td + id)
		tmpl := &x509.Certificate{SerialNumber: big.NewInt(time.Now().UnixNano()), Subject: pkix.Name{CommonName: id},
			NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(2 * time.Hour), URIs: []*url.URL{u},
			DNSNames: []string{id}, KeyUsage: x509.KeyUsageDigitalSignature,
			ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth, x509.ExtKeyUsageClientAuth}}
		der, err := x509.CreateCertificate(rand.Reader, tmpl, ca, &key.PublicKey, caKey)
		if err != nil {
			return err
		}
		kder, _ := x509.MarshalECPrivateKey(key)
		if err := os.WriteFile(filepath.Join(dir, name+".pem"), pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0o644); err != nil {
			return err
		}
		if err := os.WriteFile(filepath.Join(dir, name+"-key.pem"), pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: kder}), 0o644); err != nil {
			return err
		}
	}
	return nil
}

func dial(addr, dir string) int {
	bundle, _ := os.ReadFile(filepath.Join(dir, "bundle.pem"))
	pool := x509.NewCertPool()
	pool.AppendCertsFromPEM(bundle)
	keypair := func(name string) []tls.Certificate {
		c, err := tls.LoadX509KeyPair(filepath.Join(dir, name+".pem"), filepath.Join(dir, name+"-key.pem"))
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(2)
		}
		return []tls.Certificate{c}
	}
	conf := func(certs []tls.Certificate, groups []tls.CurveID) *tls.Config {
		return &tls.Config{Certificates: certs, RootCAs: pool, ServerName: serverName, MinVersion: tls.VersionTLS12,
			CurvePreferences: groups}
	}
	client, other := keypair("client"), keypair("other")

	failures := 0
	report := func(name string, err error) {
		if err != nil {
			failures++
			fmt.Printf("FAIL %s: %v\n", name, err)
			return
		}
		fmt.Printf("PASS %s\n", name)
	}
	accepted := func(name string, c *tls.Config, wantGroup tls.CurveID) {
		cs, code, err := get(addr, c)
		switch {
		case err != nil:
			report(name, err)
		case cs.Version != tls.VersionTLS13:
			report(name, fmt.Errorf("TLS version %x", cs.Version))
		case cs.CurveID != wantGroup:
			report(name, fmt.Errorf("negotiated %v, want %v", cs.CurveID, wantGroup))
		case code != http.StatusForbidden:
			report(name, fmt.Errorf("status %d, want 403 from the check", code))
		default:
			report(name, nil)
		}
	}
	refused := func(name string, c *tls.Config) {
		if _, code, err := get(addr, c); err == nil {
			report(name, fmt.Errorf("handshake accepted (status %d)", code))
			return
		}
		report(name, nil)
	}

	accepted("SecP256r1MLKEM768 offered first, without X25519MLKEM768", conf(client, []tls.CurveID{tls.SecP256r1MLKEM768, tls.CurveP256}), tls.SecP256r1MLKEM768)
	accepted("Go's default list (X25519MLKEM768 first) ends on SecP256r1MLKEM768 after a retry", conf(client, nil), tls.SecP256r1MLKEM768)
	accepted("P-256 alone", conf(client, []tls.CurveID{tls.CurveP256}), tls.CurveP256)
	accepted("P-384 alone", conf(client, []tls.CurveID{tls.CurveP384}), tls.CurveP384)
	refused("X25519MLKEM768 alone", conf(client, []tls.CurveID{tls.X25519MLKEM768}))
	refused("X25519 alone", conf(client, []tls.CurveID{tls.X25519}))
	refused("TLS 1.2", func() *tls.Config { c := conf(client, nil); c.MaxVersion = tls.VersionTLS12; return c }())
	refused("no client certificate", conf(nil, nil))
	refused("a SPIFFE ID not allowed", conf(other, nil))
	return failures
}

// get sends a request with a token the probe's rule refuses, so a 403 proves the
// check ran behind the handshake without needing an upstream.
func get(addr string, c *tls.Config) (tls.ConnectionState, int, error) {
	tr := &http.Transport{TLSClientConfig: c}
	defer tr.CloseIdleConnections()
	req, _ := http.NewRequest("GET", "https://"+addr+"/probe", nil)
	enc := base64.RawURLEncoding.EncodeToString
	req.Header.Set("Authorization", "Bearer "+enc([]byte(`{"alg":"RS256"}`))+"."+enc([]byte(`{"email":"probe@example.org"}`))+"."+enc([]byte("sig")))
	resp, err := (&http.Client{Transport: tr, Timeout: 10 * time.Second}).Do(req)
	if err != nil {
		return tls.ConnectionState{}, 0, err
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	return *resp.TLS, resp.StatusCode, nil
}
