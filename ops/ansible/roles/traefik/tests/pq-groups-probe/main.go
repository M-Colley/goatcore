// Command pq-groups-probe is the TLS client of ../pq-groups-probe.sh, the
// ADR 1305 key-exchange probe for Traefik's server side.
//
//	pq-groups-probe gen <dir>
//	    writes a throwaway ECDSA P-256 CA, a server certificate and a client
//	    certificate into <dir>.
//	pq-groups-probe dial -addr host:port -sni name -ca ca.pem -groups list [-cert c -key k]
//	    completes one TLS handshake and prints one line:
//	    "group=<negotiated group> version=<TLS version> fips140=<bool>".
//	    -groups is a comma-separated list of crypto/tls CurveID names, or
//	    "default" for Go's own list (the offer a current browser makes:
//	    X25519MLKEM768 first). Exit 1 when the handshake is refused.
//
// Go sends its first key share for the first group in its fixed internal
// order (post-quantum hybrids first). To offer SecP256r1MLKEM768 first, a Go
// client lists it and leaves X25519MLKEM768 out.
//
// Standard library only, so it runs with `go run` and no module.
package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/fips140"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"flag"
	"fmt"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"strings"
	"time"
)

var curveByName = map[string]tls.CurveID{
	"SecP256r1MLKEM768":  tls.SecP256r1MLKEM768,
	"SecP384r1MLKEM1024": tls.SecP384r1MLKEM1024,
	"X25519MLKEM768":     tls.X25519MLKEM768,
	"X25519":             tls.X25519,
	"CurveP256":          tls.CurveP256,
	"CurveP384":          tls.CurveP384,
	"CurveP521":          tls.CurveP521,
}

func main() {
	if len(os.Args) < 2 {
		fail("usage: pq-groups-probe gen <dir> | dial ...")
	}
	switch os.Args[1] {
	case "gen":
		if len(os.Args) != 3 {
			fail("usage: pq-groups-probe gen <dir>")
		}
		gen(os.Args[2])
	case "dial":
		dial(os.Args[2:])
	default:
		fail("unknown subcommand " + os.Args[1])
	}
}

func fail(msg string) {
	fmt.Fprintln(os.Stderr, msg)
	os.Exit(2)
}

func must(err error) {
	if err != nil {
		fail(err.Error())
	}
}

func gen(dir string) {
	caKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	must(err)
	caTmpl := &x509.Certificate{
		SerialNumber:          big.NewInt(1),
		Subject:               pkix.Name{CommonName: "pq-groups-probe CA"},
		NotBefore:             time.Now().Add(-time.Hour),
		NotAfter:              time.Now().Add(24 * time.Hour),
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign,
	}
	caDER, err := x509.CreateCertificate(rand.Reader, caTmpl, caTmpl, &caKey.PublicKey, caKey)
	must(err)
	caCert, err := x509.ParseCertificate(caDER)
	must(err)
	writePEM(filepath.Join(dir, "ca.pem"), "CERTIFICATE", caDER)

	leaf := func(name string, serial int64, usage x509.ExtKeyUsage, dns []string) {
		key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
		must(err)
		tmpl := &x509.Certificate{
			SerialNumber: big.NewInt(serial),
			Subject:      pkix.Name{CommonName: name},
			DNSNames:     dns,
			NotBefore:    time.Now().Add(-time.Hour),
			NotAfter:     time.Now().Add(24 * time.Hour),
			KeyUsage:     x509.KeyUsageDigitalSignature,
			ExtKeyUsage:  []x509.ExtKeyUsage{usage},
		}
		der, err := x509.CreateCertificate(rand.Reader, tmpl, caCert, &key.PublicKey, caKey)
		must(err)
		keyDER, err := x509.MarshalPKCS8PrivateKey(key)
		must(err)
		writePEM(filepath.Join(dir, name+".pem"), "CERTIFICATE", der)
		writePEM(filepath.Join(dir, name+".key"), "PRIVATE KEY", keyDER)
	}
	leaf("server", 2, x509.ExtKeyUsageServerAuth, []string{"front.example.org", "mtls.example.org"})
	leaf("client", 3, x509.ExtKeyUsageClientAuth, nil)
}

func writePEM(path, typ string, der []byte) {
	must(os.WriteFile(path, pem.EncodeToMemory(&pem.Block{Type: typ, Bytes: der}), 0o644))
}

func dial(args []string) {
	fs := flag.NewFlagSet("dial", flag.ExitOnError)
	addr := fs.String("addr", "", "host:port")
	sni := fs.String("sni", "", "server name")
	caFile := fs.String("ca", "", "CA certificate (PEM)")
	groups := fs.String("groups", "", `comma-separated CurveID names, or "default"`)
	certFile := fs.String("cert", "", "client certificate (PEM), optional")
	keyFile := fs.String("key", "", "client key (PEM), optional")
	must(fs.Parse(args))
	if *addr == "" || *sni == "" || *caFile == "" || *groups == "" {
		fail("dial needs -addr, -sni, -ca and -groups")
	}

	caPEM, err := os.ReadFile(*caFile)
	must(err)
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(caPEM) {
		fail("no certificate in " + *caFile)
	}
	cfg := &tls.Config{ServerName: *sni, RootCAs: pool, MinVersion: tls.VersionTLS12}
	if *groups != "default" {
		for _, n := range strings.Split(*groups, ",") {
			id, ok := curveByName[n]
			if !ok {
				fail("unknown group " + n)
			}
			cfg.CurvePreferences = append(cfg.CurvePreferences, id)
		}
	}
	if *certFile != "" {
		pair, err := tls.LoadX509KeyPair(*certFile, *keyFile)
		must(err)
		cfg.Certificates = []tls.Certificate{pair}
	}

	conn, err := tls.DialWithDialer(&net.Dialer{Timeout: 5 * time.Second}, "tcp", *addr, cfg)
	if err != nil {
		fmt.Printf("refused: %v fips140=%t\n", err, fips140.Enabled())
		os.Exit(1)
	}
	// A TLS 1.3 server that refuses the client certificate does so after the
	// client's handshake returns; a read surfaces that alert.
	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	if _, err := conn.Read(make([]byte, 1)); err != nil && !isTimeout(err) {
		fmt.Printf("refused: %v fips140=%t\n", err, fips140.Enabled())
		os.Exit(1)
	}
	st := conn.ConnectionState()
	_ = conn.Close()
	fmt.Printf("group=%s version=%s fips140=%t\n", st.CurveID, tls.VersionName(st.Version), fips140.Enabled())
}

func isTimeout(err error) bool {
	ne, ok := err.(net.Error)
	return ok && ne.Timeout()
}
