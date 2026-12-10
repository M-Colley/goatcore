// tlsgroup is the FIPS-mode TLS client of ops/traefik-fips/tests/probe.sh. It
// connects to each address with TLS 1.3, verifies the server certificate
// against a CA file and prints the key-exchange group the handshake ended on.
// With -cert and -key it presents that client certificate.
//
// Build it with GOFIPS140=v1.0.0-c2097c7c and run it with
// GODEBUG=fips140=only; it stops unless the module is in FIPS mode.
//
// Usage: tlsgroup -ca <ca.pem> [-cert <cert.pem> -key <key.pem>] -groups <g1,g2,...> <name=host:port>...
//
// name=host:port may be name=host:port/sni to send a server name other than
// the host, so one listener can serve several option sets by name.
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

func main() {
	caFile := flag.String("ca", "", "PEM file of the CA that signed the server certificates")
	groups := flag.String("groups", "", "comma-separated key-exchange groups to offer")
	certFile := flag.String("cert", "", "PEM client certificate to present (optional)")
	keyFile := flag.String("key", "", "PEM key of the client certificate")
	flag.Parse()
	if *caFile == "" || *groups == "" || flag.NArg() == 0 {
		fmt.Fprintln(os.Stderr, "usage: tlsgroup -ca <ca.pem> [-cert <cert.pem> -key <key.pem>] -groups <g1,g2,...> <name=host:port[/sni]>...")
		os.Exit(2)
	}
	if !fips140.Enabled() {
		fmt.Fprintln(os.Stderr, "tlsgroup: the Go Cryptographic Module is not in FIPS mode; build with GOFIPS140 and run with GODEBUG=fips140=only")
		os.Exit(2)
	}

	pem, err := os.ReadFile(*caFile)
	if err != nil {
		fmt.Fprintln(os.Stderr, "tlsgroup:", err)
		os.Exit(2)
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(pem) {
		fmt.Fprintln(os.Stderr, "tlsgroup: no certificate in", *caFile)
		os.Exit(2)
	}

	var certs []tls.Certificate
	if *certFile != "" {
		c, err := tls.LoadX509KeyPair(*certFile, *keyFile)
		if err != nil {
			fmt.Fprintln(os.Stderr, "tlsgroup:", err)
			os.Exit(2)
		}
		certs = []tls.Certificate{c}
	}

	var prefs []tls.CurveID
	for _, g := range strings.Split(*groups, ",") {
		id, ok := groupNames[g]
		if !ok {
			fmt.Fprintln(os.Stderr, "tlsgroup: unknown group", g)
			os.Exit(2)
		}
		prefs = append(prefs, id)
	}

	failed := false
	for _, arg := range flag.Args() {
		name, addr, ok := strings.Cut(arg, "=")
		if !ok {
			fmt.Fprintln(os.Stderr, "tlsgroup: expected name=host:port, got", arg)
			os.Exit(2)
		}
		addr, sni, _ := strings.Cut(addr, "/")
		host, _, err := net.SplitHostPort(addr)
		if err != nil {
			fmt.Fprintln(os.Stderr, "tlsgroup:", err)
			os.Exit(2)
		}
		if sni == "" {
			sni = host
		}
		cfg := &tls.Config{
			RootCAs:          roots,
			ServerName:       sni,
			Certificates:     certs,
			MinVersion:       tls.VersionTLS13,
			CurvePreferences: prefs,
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
