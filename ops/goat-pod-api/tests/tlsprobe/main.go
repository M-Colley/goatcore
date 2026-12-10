// tlsprobe is the Go half of ops/goat-pod-api/tests/probe.sh: a TLS client in FIPS mode that
// reports the key-exchange group a handshake ends on, and a stand-in portal that records each
// handshake goat-pod-api's agent makes to it.
//
// Build it with GOFIPS140=v1.0.0-c2097c7c and run it with GODEBUG=fips140=only; the group
// command stops unless the module is in FIPS mode.
//
//	tlsprobe group  -ca <ca.pem> -groups <g1,g2,...> <host:port>
//	    One line: the group the handshake ended on, or "error <reason>". Exit 0 when the
//	    handshake completed, 1 when it did not. Go orders the offered groups itself and sends a
//	    key share for the first, so -groups chooses which groups are offered and which leads.
//	tlsprobe portal -cert <pem> -key <pem> -addr-file <file> [-groups <g1,...>] [-client-ca <pem>]
//	    Listens on 127.0.0.1, writes its address to -addr-file, and prints one line per
//	    connection: "offered <g1,g2,...>" (the client's groups, in the order it sent them),
//	    "handshake <version> <cipher> <group>", then "request <method> <path>" for each HTTP
//	    request (answered 404), or "error <reason>" for a failed handshake. With -client-ca the
//	    hop is mutual: a client certificate that CA verifies is required, and the handshake
//	    line ends with "client <its URI SAN, or its CN>". ops/onboard-runner/tests/probe.sh
//	    uses it as the stand-in for goat-id-console.
//	tlsprobe freeport
//	    Prints a free TCP port on 127.0.0.1.
package main

import (
	"context"
	"crypto/fips140"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"strings"
	"time"
)

var groupNames = map[string]tls.CurveID{
	"X25519MLKEM768":     tls.X25519MLKEM768,
	"SecP256r1MLKEM768":  tls.SecP256r1MLKEM768,
	"SecP384r1MLKEM1024": tls.SecP384r1MLKEM1024,
	"P-256":              tls.CurveP256,
	"P-384":              tls.CurveP384,
	"P-521":              tls.CurveP521,
	"X25519":             tls.X25519,
}

func main() {
	if len(os.Args) < 2 {
		usage()
	}
	var err error
	switch os.Args[1] {
	case "group":
		err = group(os.Args[2:])
	case "portal":
		err = portal(os.Args[2:])
	case "freeport":
		err = freeport()
	default:
		usage()
	}
	if errors.Is(err, errFailed) {
		os.Exit(1)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "tlsprobe:", err)
		os.Exit(2)
	}
}

var errFailed = errors.New("handshake failed")

func usage() {
	fmt.Fprintln(os.Stderr, "usage: tlsprobe group -ca <ca.pem> -groups <g1,...> <host:port>\n"+
		"       tlsprobe portal -cert <pem> -key <pem> -addr-file <file> [-groups <g1,...>]\n"+
		"       tlsprobe freeport")
	os.Exit(2)
}

func parseGroups(list string) ([]tls.CurveID, error) {
	if list == "" {
		return nil, nil
	}
	var ids []tls.CurveID
	for _, g := range strings.Split(list, ",") {
		id, ok := groupNames[g]
		if !ok {
			return nil, fmt.Errorf("unknown group %q", g)
		}
		ids = append(ids, id)
	}
	return ids, nil
}

func group(args []string) error {
	fs := flag.NewFlagSet("group", flag.ContinueOnError)
	caFile := fs.String("ca", "", "CA that signed the server certificate")
	groups := fs.String("groups", "", "key-exchange groups to offer")
	if err := fs.Parse(args); err != nil {
		return err
	}
	if *caFile == "" || *groups == "" || fs.NArg() != 1 {
		usage()
	}
	if !fips140.Enabled() {
		return errors.New("the Go Cryptographic Module is not in FIPS mode; build with GOFIPS140 and run with GODEBUG=fips140=only")
	}
	prefs, err := parseGroups(*groups)
	if err != nil {
		return err
	}
	raw, err := os.ReadFile(*caFile)
	if err != nil {
		return err
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(raw) {
		return fmt.Errorf("no certificate in %s", *caFile)
	}
	addr := fs.Arg(0)
	host, _, err := net.SplitHostPort(addr)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	d := &tls.Dialer{Config: &tls.Config{
		RootCAs: roots, ServerName: host, MinVersion: tls.VersionTLS13, CurvePreferences: prefs,
	}}
	conn, err := d.DialContext(ctx, "tcp", addr)
	if err != nil {
		fmt.Println("error", err)
		return errFailed
	}
	fmt.Println(groupName(conn.(*tls.Conn).ConnectionState().CurveID))
	return conn.Close()
}

func groupName(id tls.CurveID) string {
	for name, v := range groupNames {
		if v == id {
			return name
		}
	}
	return id.String()
}

func portal(args []string) error {
	fs := flag.NewFlagSet("portal", flag.ContinueOnError)
	certFile := fs.String("cert", "", "server certificate")
	keyFile := fs.String("key", "", "server key")
	addrFile := fs.String("addr-file", "", "file the listen address is written to")
	groups := fs.String("groups", "", "key-exchange groups to accept (default: Go's)")
	clientCA := fs.String("client-ca", "", "require a client certificate this CA verifies (mutual hop)")
	if err := fs.Parse(args); err != nil {
		return err
	}
	if *certFile == "" || *keyFile == "" || *addrFile == "" {
		usage()
	}
	pair, err := tls.LoadX509KeyPair(*certFile, *keyFile)
	if err != nil {
		return err
	}
	prefs, err := parseGroups(*groups)
	if err != nil {
		return err
	}
	var clientPool *x509.CertPool
	clientAuth := tls.NoClientCert
	if *clientCA != "" {
		pem, err := os.ReadFile(*clientCA)
		if err != nil {
			return err
		}
		clientPool = x509.NewCertPool()
		if !clientPool.AppendCertsFromPEM(pem) {
			return fmt.Errorf("no certificate in %s", *clientCA)
		}
		clientAuth = tls.RequireAndVerifyClientCert
	}
	ln, err := new(net.ListenConfig).Listen(context.Background(), "tcp", "127.0.0.1:0")
	if err != nil {
		return err
	}
	if err := os.WriteFile(*addrFile, []byte(ln.Addr().String()), 0o600); err != nil {
		return err
	}
	srv := &http.Server{
		ReadHeaderTimeout: 10 * time.Second,
		TLSConfig: &tls.Config{
			Certificates: []tls.Certificate{pair}, MinVersion: tls.VersionTLS12, CurvePreferences: prefs,
			ClientAuth: clientAuth, ClientCAs: clientPool,
			GetConfigForClient: func(hello *tls.ClientHelloInfo) (*tls.Config, error) {
				names := make([]string, 0, len(hello.SupportedCurves))
				for _, id := range hello.SupportedCurves {
					names = append(names, groupName(id))
				}
				fmt.Printf("offered %s\n", strings.Join(names, ","))
				return nil, nil
			},
			VerifyConnection: func(cs tls.ConnectionState) error {
				line := fmt.Sprintf("handshake %s %s %s", tls.VersionName(cs.Version), tls.CipherSuiteName(cs.CipherSuite), groupName(cs.CurveID))
				if len(cs.PeerCertificates) > 0 {
					leaf := cs.PeerCertificates[0]
					id := leaf.Subject.CommonName
					if len(leaf.URIs) > 0 {
						id = leaf.URIs[0].String()
					}
					line += " client " + id
				}
				fmt.Println(line)
				return nil
			},
		},
		Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			fmt.Printf("request %s %s\n", r.Method, r.URL.Path)
			http.NotFound(w, r)
		}),
		// A failed handshake is logged as "http: TLS handshake error from <addr>: <reason>".
		ErrorLog: log.New(os.Stdout, "error ", 0),
	}
	return srv.ServeTLS(ln, "", "")
}

func freeport() error {
	ln, err := new(net.ListenConfig).Listen(context.Background(), "tcp", "127.0.0.1:0")
	if err != nil {
		return err
	}
	fmt.Println(ln.Addr().(*net.TCPAddr).Port)
	return ln.Close()
}
