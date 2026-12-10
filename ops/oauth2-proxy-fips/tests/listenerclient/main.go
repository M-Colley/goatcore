// listenerclient is the front door's end of probe.sh's listener check
// (section 8), standing in for Traefik's SPIFFE serversTransport. It connects
// to oauth2-proxy's mutual-TLS listener with TLS 1.3 (or TLS 1.2 with -tls12),
// presents a client certificate (none without -cert), checks that the
// listener's certificate chains to -bundle and carries -server-id as its only
// URI SAN, sends GET /ping and prints what the handshake and the answer were.
//
// Build it with GOFIPS140=v1.0.0-c2097c7c and run it with
// GODEBUG=fips140=only; it stops unless the module is in FIPS mode.
//
// Usage: listenerclient -bundle <pem> -server-id <spiffe id> -groups <g1,g2,...>
//
//	[-cert <pem> -key <pem>] [-tls12] <host:port>
//
// Output, one line: "ok version=<v> group=<g> serial=<n> status=<code>", or
// "error <reason>". Go orders the offered groups by its own preference, so
// -groups chooses which are offered; with X25519MLKEM768 and
// SecP256r1MLKEM768 both listed it offers them as Traefik's Go client does,
// X25519MLKEM768 first. The exit code is 0 when the request was answered 200.
package main

import (
	"bufio"
	"crypto/fips140"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"flag"
	"fmt"
	"net"
	"net/http"
	"os"
	"strings"
	"time"
)

var groupNames = map[string]tls.CurveID{
	"X25519MLKEM768":    tls.X25519MLKEM768,
	"SecP256r1MLKEM768": tls.SecP256r1MLKEM768,
	"CurveP256":         tls.CurveP256,
	"CurveP384":         tls.CurveP384,
	"X25519":            tls.X25519,
}

func usage(msg string) {
	fmt.Fprintln(os.Stderr, "listenerclient:", msg)
	os.Exit(2)
}

func main() {
	bundle := flag.String("bundle", "", "PEM trust bundle the listener's certificate must chain to")
	serverID := flag.String("server-id", "", "SPIFFE ID the listener's certificate must carry")
	groups := flag.String("groups", "", "comma-separated key-exchange groups to offer")
	certFile := flag.String("cert", "", "client certificate (PEM); none when empty")
	keyFile := flag.String("key", "", "client key (PEM)")
	tls12 := flag.Bool("tls12", false, "offer TLS 1.2 only")
	flag.Parse()
	if *bundle == "" || *serverID == "" || *groups == "" || flag.NArg() != 1 {
		usage("usage: listenerclient -bundle <pem> -server-id <id> -groups <g,...> [-cert <pem> -key <pem>] [-tls12] <host:port>")
	}
	if !fips140.Enabled() {
		usage("the Go Cryptographic Module is not in FIPS mode; build with GOFIPS140 and run with GODEBUG=fips140=only")
	}
	pem, err := os.ReadFile(*bundle)
	if err != nil {
		usage(err.Error())
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(pem) {
		usage("no certificate in " + *bundle)
	}
	var prefs []tls.CurveID
	for _, g := range strings.Split(*groups, ",") {
		id, ok := groupNames[g]
		if !ok {
			usage("unknown group " + g)
		}
		prefs = append(prefs, id)
	}
	cfg := &tls.Config{
		MinVersion:       tls.VersionTLS13,
		CurvePreferences: prefs,
		// The listener's SVID carries no DNS name: VerifyConnection checks the
		// chain against the bundle and the SPIFFE ID in place of the host name.
		InsecureSkipVerify: true, // #nosec G402
		VerifyConnection: func(cs tls.ConnectionState) error {
			leaf := cs.PeerCertificates[0]
			inter := x509.NewCertPool()
			for _, c := range cs.PeerCertificates[1:] {
				inter.AddCert(c)
			}
			if _, err := leaf.Verify(x509.VerifyOptions{Roots: roots, Intermediates: inter}); err != nil {
				return err
			}
			if len(leaf.URIs) != 1 || leaf.URIs[0].String() != *serverID {
				return fmt.Errorf("listener certificate names %v, want %s", leaf.URIs, *serverID)
			}
			return nil
		},
	}
	if *tls12 {
		cfg.MinVersion, cfg.MaxVersion = tls.VersionTLS12, tls.VersionTLS12
	}
	if *certFile != "" {
		pair, err := tls.LoadX509KeyPair(*certFile, *keyFile)
		if err != nil {
			usage(err.Error())
		}
		cfg.Certificates = []tls.Certificate{pair}
	}

	conn, err := tls.DialWithDialer(&net.Dialer{Timeout: 15 * time.Second}, "tcp", flag.Arg(0), cfg)
	if err != nil {
		fmt.Println("error", err)
		os.Exit(1)
	}
	defer conn.Close()
	// In TLS 1.3 the listener's verdict on the client certificate arrives
	// after the client's Finished, so it shows on the request.
	_ = conn.SetDeadline(time.Now().Add(15 * time.Second))
	req, _ := http.NewRequest(http.MethodGet, "https://"+flag.Arg(0)+"/ping", nil)
	req.Close = true
	if err := req.Write(conn); err != nil {
		fmt.Println("error", err)
		os.Exit(1)
	}
	resp, err := http.ReadResponse(bufio.NewReader(conn), req)
	if err != nil {
		var alert tls.AlertError
		if errors.As(err, &alert) {
			fmt.Printf("error alert %d: %v\n", uint8(alert), err)
		} else {
			fmt.Println("error", err)
		}
		os.Exit(1)
	}
	resp.Body.Close()
	cs := conn.ConnectionState()
	fmt.Printf("ok version=%s group=%s serial=%s status=%d\n",
		tls.VersionName(cs.Version), cs.CurveID, cs.PeerCertificates[0].SerialNumber, resp.StatusCode)
	if resp.StatusCode != http.StatusOK {
		os.Exit(1)
	}
}
