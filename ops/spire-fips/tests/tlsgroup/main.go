// tlsgroup is the FIPS-mode TLS client of ops/spire-fips/tests/probe.sh. It
// connects to each address with TLS 1.3, verifies the server's X.509-SVID
// against a trust bundle and its SPIFFE ID, and prints the key-exchange group
// the handshake ended on.
//
// A SPIRE server certificate names the server by a SPIFFE ID (a URI SAN), not
// a host name, so the client checks the chain against the bundle and the URI
// itself, as go-spiffe's tlsconfig does, instead of crypto/tls's host check.
// SPIRE's server requests a client certificate but does not require one at the
// TLS layer (agents attest before they hold an SVID), so the handshake
// completes without one; the group is read as soon as it does, before any RPC.
//
// Build it with GOFIPS140=v1.0.0-c2097c7c and run it with
// GODEBUG=fips140=only; it stops unless the module is in FIPS mode.
//
// Usage: tlsgroup -bundle <bundle.pem> -id <spiffe-id> -groups <g1,g2,...> <name=host:port>...
//
// The group list is passed to crypto/tls as CurvePreferences. Go orders the
// groups by its own preference (X25519MLKEM768, SecP256r1MLKEM768,
// SecP384r1MLKEM1024, then the classical curves) and sends a key share for
// the first one, so -groups chooses which groups are offered and, through
// that, which one leads.
//
// Output, one line per address: "<name> <group>", or "<name> error <reason>".
// The exit code is 0 when every handshake completed.
package main

import (
	"crypto/fips140"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"flag"
	"fmt"
	"net"
	"os"
	"strings"
	"time"
)

var groupNames = map[string]tls.CurveID{
	"X25519MLKEM768":     tls.X25519MLKEM768,
	"SecP256r1MLKEM768":  tls.SecP256r1MLKEM768,
	"SecP384r1MLKEM1024": tls.SecP384r1MLKEM1024,
	"CurveP256":          tls.CurveP256,
	"CurveP384":          tls.CurveP384,
	"CurveP521":          tls.CurveP521,
	"X25519":             tls.X25519,
}

func die(v ...any) {
	fmt.Fprintln(os.Stderr, append([]any{"tlsgroup:"}, v...)...)
	os.Exit(2)
}

func main() {
	bundleFile := flag.String("bundle", "", "PEM file of the trust domain's X.509 bundle")
	wantID := flag.String("id", "", "SPIFFE ID the server certificate must carry")
	groups := flag.String("groups", "", "comma-separated key-exchange groups to offer")
	flag.Parse()
	if *bundleFile == "" || *wantID == "" || *groups == "" || flag.NArg() == 0 {
		die("usage: tlsgroup -bundle <bundle.pem> -id <spiffe-id> -groups <g1,g2,...> <name=host:port>...")
	}
	if !fips140.Enabled() {
		die("the Go Cryptographic Module is not in FIPS mode; build with GOFIPS140 and run with GODEBUG=fips140=only")
	}

	pem, err := os.ReadFile(*bundleFile)
	if err != nil {
		die(err)
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(pem) {
		die("no certificate in", *bundleFile)
	}

	var prefs []tls.CurveID
	for _, g := range strings.Split(*groups, ",") {
		id, ok := groupNames[g]
		if !ok {
			die("unknown group", g)
		}
		prefs = append(prefs, id)
	}

	verify := func(cs tls.ConnectionState) error {
		if len(cs.PeerCertificates) == 0 {
			return errors.New("server sent no certificate")
		}
		leaf := cs.PeerCertificates[0]
		inter := x509.NewCertPool()
		for _, c := range cs.PeerCertificates[1:] {
			inter.AddCert(c)
		}
		if _, err := leaf.Verify(x509.VerifyOptions{
			Roots:         roots,
			Intermediates: inter,
			KeyUsages:     []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		}); err != nil {
			return err
		}
		if len(leaf.URIs) != 1 || leaf.URIs[0].String() != *wantID {
			return fmt.Errorf("server certificate names %v, want %s", leaf.URIs, *wantID)
		}
		return nil
	}

	failed := false
	for _, arg := range flag.Args() {
		name, addr, ok := strings.Cut(arg, "=")
		if !ok {
			die("expected name=host:port, got", arg)
		}
		cfg := &tls.Config{
			RootCAs:          roots,
			MinVersion:       tls.VersionTLS13,
			CurvePreferences: prefs,
			NextProtos:       []string{"h2"},
			// The chain and the SPIFFE ID are checked in VerifyConnection.
			InsecureSkipVerify: true,
			VerifyConnection:   verify,
		}
		d := &net.Dialer{Timeout: 15 * time.Second}
		conn, err := tls.DialWithDialer(d, "tcp", addr, cfg)
		if err != nil {
			fmt.Printf("%s error %v\n", name, err)
			failed = true
			continue
		}
		fmt.Printf("%s %s\n", name, conn.ConnectionState().CurveID)
		conn.Close()
	}
	if failed {
		os.Exit(1)
	}
}
