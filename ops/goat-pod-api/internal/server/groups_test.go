package server

import (
	"crypto/tls"
	"crypto/x509"
	"net"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-pod-api/internal/testpki"
)

// TestListenerGroups: the listener accepts the groups it accepted before plus SecP256r1MLKEM768
// (ADR 1305 decision 5, step 1), and no other hybrid group.
func TestListenerGroups(t *testing.T) {
	dir := t.TempDir()
	ca := testpki.NewCA(t, "pod-ca")
	leaf := ca.Leaf(t, "pod")
	tc, err := TLSConfig(
		testpki.Write(t, dir, "pod.crt", leaf.CertPEM),
		testpki.Write(t, dir, "pod.key", leaf.KeyPEM),
		testpki.Write(t, dir, "ca.crt", ca.PEM))
	if err != nil {
		t.Fatal(err)
	}
	raw, err := new(net.ListenConfig).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	ln := tls.NewListener(raw, tc)
	defer func() { _ = ln.Close() }()
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go func() {
				_ = c.(*tls.Conn).HandshakeContext(t.Context())
				_ = c.Close()
			}()
		}
	}()
	roots := x509.NewCertPool()
	roots.AddCert(ca.Cert)
	dial := func(offer ...tls.CurveID) (tls.CurveID, error) {
		d := &tls.Dialer{Config: &tls.Config{
			RootCAs: roots, ServerName: "localhost", MinVersion: tls.VersionTLS13, CurvePreferences: offer,
		}}
		c, err := d.DialContext(t.Context(), "tcp", ln.Addr().String())
		if err != nil {
			return 0, err
		}
		defer func() { _ = c.Close() }()
		return c.(*tls.Conn).ConnectionState().CurveID, nil
	}

	for _, g := range []tls.CurveID{tls.X25519MLKEM768, tls.SecP256r1MLKEM768, tls.CurveP256, tls.CurveP384, tls.CurveP521} {
		got, err := dial(g)
		if err != nil || got != g {
			t.Errorf("offering %v alone: got %v, %v; want %v", g, got, err, g)
		}
	}
	if got, err := dial(tls.SecP256r1MLKEM768, tls.CurveP256); err != nil || got != tls.SecP256r1MLKEM768 {
		t.Errorf("offering SecP256r1MLKEM768 first: got %v, %v", got, err)
	}
	if got, err := dial(tls.SecP384r1MLKEM1024); err == nil {
		t.Errorf("offering SecP384r1MLKEM1024 alone: accepted on %v, want refused", got)
	}
}
