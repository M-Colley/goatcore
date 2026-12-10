// Command tlsgroup dials a mutual-TLS backend with a SPIFFE client certificate
// and prints the key-exchange group the handshake ended on. backend-mtls-probe.sh
// builds it with GOFIPS140 and runs it with GODEBUG=fips140=only, so it is a
// client in FIPS mode.
//
// Usage: tlsgroup -bundle B -id SERVER_ID -cert C -key K -groups G1,G2|default HOST:PORT
//
// -groups default leaves tls.Config.CurvePreferences unset: Go's own list, the
// list Traefik's SPIFFE serversTransport offers. Output is one line: the group
// name, or "error <reason>".
package main

import (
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

var netDialer = net.Dialer{Timeout: 10 * time.Second}

var names = map[string]tls.CurveID{
	"SecP256r1MLKEM768":  tls.SecP256r1MLKEM768,
	"X25519MLKEM768":     tls.X25519MLKEM768,
	"SecP384r1MLKEM1024": tls.SecP384r1MLKEM1024,
	"CurveP256":          tls.CurveP256,
	"CurveP384":          tls.CurveP384,
	"X25519":             tls.X25519,
}

func main() {
	bundleFile := flag.String("bundle", "", "PEM file of the trust domain's X.509 bundle")
	wantID := flag.String("id", "", "SPIFFE ID the server certificate must carry")
	certFile := flag.String("cert", "", "client SVID certificate (PEM)")
	keyFile := flag.String("key", "", "client SVID key (PEM)")
	groups := flag.String("groups", "", "comma-separated groups to offer, or default")
	flag.Parse()
	if *bundleFile == "" || *wantID == "" || *certFile == "" || *keyFile == "" || *groups == "" || flag.NArg() != 1 {
		fmt.Fprintln(os.Stderr, "usage: tlsgroup -bundle B -id ID -cert C -key K -groups G HOST:PORT")
		os.Exit(2)
	}
	pem, err := os.ReadFile(*bundleFile)
	if err != nil {
		fmt.Println("error", err)
		os.Exit(1)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		fmt.Println("error bundle holds no certificate")
		os.Exit(1)
	}
	cert, err := tls.LoadX509KeyPair(*certFile, *keyFile)
	if err != nil {
		fmt.Println("error", err)
		os.Exit(1)
	}
	cfg := &tls.Config{
		Certificates: []tls.Certificate{cert},
		MinVersion:   tls.VersionTLS13,
		// The server's SVID carries a SPIFFE ID, not a DNS name: the chain and
		// the ID are checked below instead of the host name.
		InsecureSkipVerify: true, //nolint:gosec // replaced by VerifyPeerCertificate
		VerifyPeerCertificate: func(raw [][]byte, _ [][]*x509.Certificate) error {
			if len(raw) == 0 {
				return errors.New("no server certificate")
			}
			leaf, err := x509.ParseCertificate(raw[0])
			if err != nil {
				return err
			}
			inter := x509.NewCertPool()
			for _, der := range raw[1:] {
				if c, err := x509.ParseCertificate(der); err == nil {
					inter.AddCert(c)
				}
			}
			if _, err := leaf.Verify(x509.VerifyOptions{Roots: pool, Intermediates: inter}); err != nil {
				return err
			}
			for _, u := range leaf.URIs {
				if u.String() == *wantID {
					return nil
				}
			}
			return fmt.Errorf("server SPIFFE ID is not %s", *wantID)
		},
	}
	if *groups != "default" {
		for _, g := range strings.Split(*groups, ",") {
			id, ok := names[g]
			if !ok {
				fmt.Fprintln(os.Stderr, "unknown group", g)
				os.Exit(2)
			}
			cfg.CurvePreferences = append(cfg.CurvePreferences, id)
		}
	}
	conn, err := tls.DialWithDialer(&netDialer, "tcp", flag.Arg(0), cfg)
	if err != nil {
		fmt.Println("error", err)
		return
	}
	defer conn.Close()
	fmt.Println(conn.ConnectionState().CurveID.String())
}
