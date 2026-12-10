// tlsgroup is the FIPS-mode TLS client of ops/netbird/tests/fips-probe.sh. It
// connects to an address with TLS 1.3, verifies the server certificate against
// a CA file and a host name, and prints the key-exchange group and the cipher
// suite the handshake ended on.
//
// Build it with GOFIPS140=v1.0.0-c2097c7c and run it with
// GODEBUG=fips140=only; it stops unless the module is in FIPS mode.
//
// Usage: tlsgroup -ca <ca.pem> -name <host name> -groups <g1,g2,...> <host:port>
//
// The group list is passed to crypto/tls as CurvePreferences. Go orders the
// groups by its own preference and sends a key share for the first one, so
// -groups chooses which groups are offered and, through that, which leads.
//
// Output, one line: "<group> <cipher suite>", or "error <reason>" with exit 1.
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

func die(v ...any) {
	fmt.Fprintln(os.Stderr, append([]any{"tlsgroup:"}, v...)...)
	os.Exit(2)
}

func main() {
	caFile := flag.String("ca", "", "PEM file of the CA that signed the server certificate")
	name := flag.String("name", "", "host name the server certificate must carry")
	groups := flag.String("groups", "", "comma-separated key-exchange groups to offer")
	flag.Parse()
	if *caFile == "" || *name == "" || *groups == "" || flag.NArg() != 1 {
		die("usage: tlsgroup -ca <ca.pem> -name <host name> -groups <g1,g2,...> <host:port>")
	}
	if !fips140.Enabled() {
		die("the Go Cryptographic Module is not in FIPS mode; build with GOFIPS140 and run with GODEBUG=fips140=only")
	}
	pem, err := os.ReadFile(*caFile)
	if err != nil {
		die(err)
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(pem) {
		die("no certificate in", *caFile)
	}
	var prefs []tls.CurveID
	for _, g := range strings.Split(*groups, ",") {
		id, ok := groupNames[g]
		if !ok {
			die("unknown group", g)
		}
		prefs = append(prefs, id)
	}
	conn, err := tls.DialWithDialer(&net.Dialer{Timeout: 10 * time.Second}, "tcp", flag.Arg(0), &tls.Config{
		RootCAs:          roots,
		ServerName:       *name,
		MinVersion:       tls.VersionTLS13,
		CurvePreferences: prefs,
	})
	if err != nil {
		fmt.Println("error", strings.ReplaceAll(err.Error(), "\n", " "))
		os.Exit(1)
	}
	st := conn.ConnectionState()
	conn.Close()
	fmt.Println(st.CurveID.String(), tls.CipherSuiteName(st.CipherSuite))
}
