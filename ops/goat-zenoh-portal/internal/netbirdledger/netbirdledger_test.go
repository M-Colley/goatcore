// SPDX-License-Identifier: Apache-2.0

package netbirdledger

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/binary"
	"encoding/pem"
	"fmt"
	"io"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// testCA signs the server certificate and the client certificates.
type testCA struct {
	cert *x509.Certificate
	key  *ecdsa.PrivateKey
	pem  []byte
}

func newTestCA(t *testing.T) *testCA {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{
		SerialNumber:          big.NewInt(1),
		Subject:               pkix.Name{CommonName: "test bundle"},
		NotBefore:             time.Now().Add(-time.Hour),
		NotAfter:              time.Now().Add(time.Hour),
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign,
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	cert, err := x509.ParseCertificate(der)
	if err != nil {
		t.Fatal(err)
	}
	return &testCA{cert: cert, key: key, pem: pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})}
}

// issue returns a leaf certificate and key in PEM, and the certificate's DER.
func (ca *testCA) issue(t *testing.T, serial int64, cn string, server bool) (certPEM, keyPEM, der []byte) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(serial),
		Subject:      pkix.Name{CommonName: cn},
		NotBefore:    time.Now().Add(-time.Hour),
		NotAfter:     time.Now().Add(time.Hour),
		KeyUsage:     x509.KeyUsageDigitalSignature,
		ExtKeyUsage:  []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth},
	}
	if server {
		tmpl.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}
		tmpl.IPAddresses = []net.IP{net.ParseIP("127.0.0.1")}
	}
	der, err = x509.CreateCertificate(rand.Reader, tmpl, ca.cert, &key.PublicKey, ca.key)
	if err != nil {
		t.Fatal(err)
	}
	keyDER, err := x509.MarshalECPrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	return pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}),
		pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: keyDER}), der
}

// tlsListener answers Postgres's SSLRequest, completes a TLS handshake that
// requires a client certificate signed by the CA, sends the certificate the
// client presented on seen, then refuses the startup message.
func tlsListener(t *testing.T, ca *testCA) (port int, seen <-chan []byte) {
	t.Helper()
	certPEM, keyPEM, _ := ca.issue(t, 100, "postgres-a", true)
	pair, err := tls.X509KeyPair(certPEM, keyPEM)
	if err != nil {
		t.Fatal(err)
	}
	pool := x509.NewCertPool()
	pool.AddCert(ca.cert)
	cfg := &tls.Config{
		Certificates: []tls.Certificate{pair},
		ClientAuth:   tls.RequireAndVerifyClientCert,
		ClientCAs:    pool,
	}
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { ln.Close() })
	ch := make(chan []byte, 8)
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go func(c net.Conn) {
				defer c.Close()
				var req [8]byte
				if _, err := io.ReadFull(c, req[:]); err != nil {
					return
				}
				if binary.BigEndian.Uint32(req[4:]) != 80877103 {
					return
				}
				if _, err := c.Write([]byte{'S'}); err != nil {
					return
				}
				tc := tls.Server(c, cfg)
				if err := tc.Handshake(); err != nil {
					return
				}
				if peers := tc.ConnectionState().PeerCertificates; len(peers) > 0 {
					ch <- peers[0].Raw
				}
				// Read the startup message and refuse it as a bad password, so
				// the client stops at this host and its error follows the send.
				var n [4]byte
				if _, err := io.ReadFull(tc, n[:]); err != nil {
					return
				}
				if _, err := io.CopyN(io.Discard, tc, int64(binary.BigEndian.Uint32(n[:]))-4); err != nil {
					return
				}
				fields := "SFATAL\x00VFATAL\x00C28P01\x00Mtest listener\x00\x00"
				msg := []byte{'E', 0, 0, 0, 0}
				binary.BigEndian.PutUint32(msg[1:], uint32(4+len(fields)))
				_, _ = tc.Write(append(msg, fields...))
			}(c)
		}
	}()
	return ln.Addr().(*net.TCPAddr).Port, ch
}

func writeFile(t *testing.T, path string, b []byte) {
	t.Helper()
	if err := os.WriteFile(path, b, 0o600); err != nil {
		t.Fatal(err)
	}
}

// presented opens a new pool connection and returns every client certificate
// the server saw while it tried. The listener sends a certificate before it
// answers the startup message, so all of them are on seen when Ping returns.
func presented(t *testing.T, pool *pgxpool.Pool, seen <-chan []byte) [][]byte {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	// The listener refuses the startup message, so the connection itself fails.
	_ = pool.Ping(ctx)
	var got [][]byte
	for {
		select {
		case der := <-seen:
			got = append(got, der)
		default:
			if len(got) == 0 {
				t.Fatal("the server saw no client certificate")
			}
			return got
		}
	}
}

// allEqual reports whether every certificate in got is want.
func allEqual(got [][]byte, want []byte) bool {
	for _, g := range got {
		if string(g) != string(want) {
			return false
		}
	}
	return true
}

// A connection the pool opens after the SVID files are rewritten presents the
// new certificate.
func TestNewConnectionPresentsRotatedCertificate(t *testing.T) {
	ca := newTestCA(t)
	port, seen := tlsListener(t, ca)

	dir := t.TempDir()
	certPath := filepath.Join(dir, "goat-zenoh-portal-cert.pem")
	keyPath := filepath.Join(dir, "goat-zenoh-portal-key.pem")
	rootPath := filepath.Join(dir, "spire-bundle.pem")
	writeFile(t, rootPath, ca.pem)
	certA, keyA, derA := ca.issue(t, 2, "goat-zenoh-portal", false)
	writeFile(t, certPath, certA)
	writeFile(t, keyPath, keyA)

	dsn := fmt.Sprintf("postgres://portal@127.0.0.1:%d/netbird?sslmode=verify-full&sslcert=%s&sslkey=%s&sslrootcert=%s&connect_timeout=5",
		port, certPath, keyPath, rootPath)
	cfg, err := poolConfig(dsn)
	if err != nil {
		t.Fatal(err)
	}
	cfg.MinConns = 0
	pool, err := pgxpool.NewWithConfig(context.Background(), cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()

	if got := presented(t, pool, seen); !allEqual(got, derA) {
		t.Fatal("first connection did not present the first certificate")
	}

	certB, keyB, derB := ca.issue(t, 3, "goat-zenoh-portal", false)
	writeFile(t, certPath, certB)
	writeFile(t, keyPath, keyB)

	if got := presented(t, pool, seen); !allEqual(got, derB) {
		t.Fatal("a connection opened after rotation presented the old certificate")
	}
}

// A new connection trusts the bundle on disk at that moment.
func TestNewConnectionReadsRotatedBundle(t *testing.T) {
	oldCA := newTestCA(t)
	newCA := newTestCA(t)
	port, seen := tlsListener(t, newCA)

	dir := t.TempDir()
	certPath := filepath.Join(dir, "cert.pem")
	keyPath := filepath.Join(dir, "key.pem")
	rootPath := filepath.Join(dir, "bundle.pem")
	cert, key, der := newCA.issue(t, 2, "goat-zenoh-portal", false)
	writeFile(t, certPath, cert)
	writeFile(t, keyPath, key)
	writeFile(t, rootPath, oldCA.pem)

	dsn := fmt.Sprintf("postgres://portal@127.0.0.1:%d/netbird?sslmode=verify-full&sslcert=%s&sslkey=%s&sslrootcert=%s&connect_timeout=5",
		port, certPath, keyPath, rootPath)
	cfg, err := poolConfig(dsn)
	if err != nil {
		t.Fatal(err)
	}
	pool, err := pgxpool.NewWithConfig(context.Background(), cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := pool.Ping(ctx); err == nil {
		t.Fatal("connected while the bundle on disk does not hold the server's CA")
	}
	select {
	case <-seen:
		t.Fatal("handshake completed against a bundle that does not hold the server's CA")
	default:
	}

	writeFile(t, rootPath, append(oldCA.pem, newCA.pem...))
	if got := presented(t, pool, seen); !allEqual(got, der) {
		t.Fatal("connection after the bundle rotation did not complete")
	}
}

// Without TLS in the DSN the per-connection parse sets no TLS.
func TestPlainDSNKeepsTLSOff(t *testing.T) {
	cfg, err := poolConfig("postgres://portal@127.0.0.1:5432/netbird?sslmode=disable")
	if err != nil {
		t.Fatal(err)
	}
	cc := cfg.ConnConfig.Copy()
	if err := cfg.BeforeConnect(context.Background(), cc); err != nil {
		t.Fatal(err)
	}
	if cc.TLSConfig != nil || len(cc.Fallbacks) != 0 {
		t.Fatalf("sslmode=disable produced TLS settings: %+v %+v", cc.TLSConfig, cc.Fallbacks)
	}
}

// A pool option in the DSN configures the pool and is not sent to PostgreSQL,
// which refuses a connection carrying a parameter it does not know.
func TestPoolOptionsStayOffTheConnection(t *testing.T) {
	cfg, err := poolConfig("postgres://portal@127.0.0.1:5432/netbird?sslmode=disable&pool_max_conn_lifetime=5m&application_name=portal")
	if err != nil {
		t.Fatal(err)
	}
	cc := cfg.ConnConfig.Copy()
	if err := cfg.BeforeConnect(context.Background(), cc); err != nil {
		t.Fatal(err)
	}
	if _, ok := cc.RuntimeParams["pool_max_conn_lifetime"]; ok {
		t.Fatalf("pool option sent as a runtime parameter: %v", cc.RuntimeParams)
	}
	if cc.RuntimeParams["application_name"] != "portal" {
		t.Fatalf("application_name lost: %v", cc.RuntimeParams)
	}
}

// A certificate file that has gone missing fails the new connection with an
// error naming the ledger.
func TestMissingCertificateFailsConnection(t *testing.T) {
	ca := newTestCA(t)
	dir := t.TempDir()
	certPath := filepath.Join(dir, "cert.pem")
	keyPath := filepath.Join(dir, "key.pem")
	rootPath := filepath.Join(dir, "bundle.pem")
	cert, key, _ := ca.issue(t, 2, "goat-zenoh-portal", false)
	writeFile(t, certPath, cert)
	writeFile(t, keyPath, key)
	writeFile(t, rootPath, ca.pem)
	cfg, err := poolConfig(fmt.Sprintf("postgres://portal@127.0.0.1:5432/netbird?sslmode=verify-full&sslcert=%s&sslkey=%s&sslrootcert=%s", certPath, keyPath, rootPath))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(certPath); err != nil {
		t.Fatal(err)
	}
	if err := cfg.BeforeConnect(context.Background(), cfg.ConnConfig.Copy()); err == nil {
		t.Fatal("BeforeConnect accepted a missing certificate file")
	}
}
