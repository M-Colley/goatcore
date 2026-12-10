// tlsclient is the probe's TLS client for the console's SPIFFE mTLS
// listener. tests/fips-probe.sh builds it with GOFIPS140 and runs it with
// GODEBUG=fips140=only, so it is a client in FIPS mode.
//
// It connects, sends GET /healthz (a mutual listener reports a missing or
// refused client certificate on the first read in TLS 1.3, not in the
// handshake), verifies the server certificate against -ca for the name
// -server-name and the server's SPIFFE ID against -server-id, and prints one
// line:
//
//	ok group=<group> cipher=<suite> status=<http status>
//	refused: <error>
//
// Usage: tlsclient -addr host:port -ca ca.pem -server-name name -server-id spiffe://... \
//
//	[-cert c.pem -key k.pem] [-groups SecP256r1MLKEM768,P-256 | default]
package main

import (
	"bufio"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"flag"
	"fmt"
	"net/http"
	"os"
	"strings"
	"time"
)

var groupNames = map[string]tls.CurveID{
	"SecP256r1MLKEM768":  tls.SecP256r1MLKEM768,
	"X25519MLKEM768":     tls.X25519MLKEM768,
	"SecP384r1MLKEM1024": tls.SecP384r1MLKEM1024,
	"P-256":              tls.CurveP256,
	"P-384":              tls.CurveP384,
	"X25519":             tls.X25519,
}

func main() {
	addr := flag.String("addr", "", "host:port")
	caFile := flag.String("ca", "", "trust bundle PEM")
	serverName := flag.String("server-name", "", "DNS name the server certificate carries")
	serverID := flag.String("server-id", "", "expected server SPIFFE ID")
	certFile := flag.String("cert", "", "client certificate PEM (none: no client certificate)")
	keyFile := flag.String("key", "", "client key PEM")
	groups := flag.String("groups", "default", "comma-separated groups to offer, or default (Go's own list)")
	flag.Parse()

	if err := run(*addr, *caFile, *serverName, *serverID, *certFile, *keyFile, *groups); err != nil {
		var u usageError
		if errors.As(err, &u) {
			fmt.Fprintln(os.Stderr, "tlsclient:", err)
			os.Exit(2)
		}
		fmt.Println("refused:", err)
		return
	}
}

type usageError struct{ error }

func run(addr, caFile, serverName, serverID, certFile, keyFile, groups string) error {
	caPEM, err := os.ReadFile(caFile)
	if err != nil {
		return usageError{err}
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(caPEM) {
		return usageError{fmt.Errorf("no certificate in %s", caFile)}
	}
	// The standard verification checks the chain against -ca and the name;
	// VerifyConnection adds the SPIFFE ID. The probe's throwaway server
	// certificate carries a DNS name beside its SPIFFE ID for this.
	cfg := &tls.Config{
		MinVersion: tls.VersionTLS13,
		RootCAs:    pool,
		ServerName: serverName,
		VerifyConnection: func(cs tls.ConnectionState) error {
			if len(cs.PeerCertificates) == 0 {
				return errors.New("server sent no certificate")
			}
			leaf := cs.PeerCertificates[0]
			for _, u := range leaf.URIs {
				if u.String() == serverID {
					return nil
				}
			}
			return fmt.Errorf("server SPIFFE ID %v, want %s", leaf.URIs, serverID)
		},
	}
	if certFile != "" {
		cert, err := tls.LoadX509KeyPair(certFile, keyFile)
		if err != nil {
			return usageError{err}
		}
		cfg.Certificates = []tls.Certificate{cert}
	}
	if groups != "default" {
		for _, g := range strings.Split(groups, ",") {
			id, ok := groupNames[g]
			if !ok {
				return usageError{fmt.Errorf("unknown group %q", g)}
			}
			cfg.CurvePreferences = append(cfg.CurvePreferences, id)
		}
	}

	d := &tls.Dialer{Config: cfg}
	conn, err := d.Dial("tcp", addr)
	if err != nil {
		return err
	}
	defer conn.Close() //nolint:errcheck // probe process exits next
	if err := conn.SetDeadline(time.Now().Add(10 * time.Second)); err != nil {
		return err
	}
	tc := conn.(*tls.Conn)
	if _, err := fmt.Fprintf(tc, "GET /healthz HTTP/1.1\r\nHost: probe\r\nConnection: close\r\n\r\n"); err != nil {
		return err
	}
	resp, err := http.ReadResponse(bufio.NewReader(tc), nil)
	if err != nil {
		return err
	}
	defer resp.Body.Close() //nolint:errcheck // probe process exits next
	cs := tc.ConnectionState()
	fmt.Printf("ok group=%s cipher=%s status=%d\n", groupName(cs.CurveID), tls.CipherSuiteName(cs.CipherSuite), resp.StatusCode)
	return nil
}

func groupName(id tls.CurveID) string {
	for n, v := range groupNames {
		if v == id {
			return n
		}
	}
	return id.String()
}
