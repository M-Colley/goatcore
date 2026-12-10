// relaygroup is the TLS client of ops/netbird-relay-fips/tests/probe.sh. It
// connects to the relay over TCP (TLS 1.3, as a peer's WebSocket dial does) or
// over QUIC (ALPN nb-quic, as a peer's QUIC dial does), verifies the server
// certificate against a CA file and a host name, and prints the key-exchange
// group and cipher suite the handshake ended on, and whether the server asked
// for another key share (HelloRetryRequest).
//
// The Dockerfile's probe-client target builds it inside the NetBird source tree
// the relay is built from, so the QUIC stack (quic-go) and the ALPN
// (shared/relay/tls) are the relay's own versions, and with
// GOFIPS140=v1.0.0-c2097c7c. It stops unless the module is in FIPS mode, or
// -nonfips is given (the client of an ordinary peer, which may offer X25519).
//
// Usage: relaygroup -ca <ca.pem> -name <host name> [-groups <g1,g2,...>] [-quic] [-nonfips] <host:port>
//
// -groups is passed to crypto/tls as CurvePreferences; without it the client
// offers Go's default groups. Go orders the groups by its own preference and
// sends a key share for the first one, so -groups chooses which groups are
// offered and, through that, which leads.
//
// Output, one line: "<group> <cipher suite> hrr=<true|false>"; "refused
// <reason>" with exit 1 when the relay ends the handshake with an alert (over
// QUIC, a CRYPTO_ERROR); "error <reason>" with exit 1 for any other failure,
// such as no connection.
package main

import (
	"context"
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

	"github.com/quic-go/quic-go"

	nbtls "github.com/netbirdio/netbird/shared/relay/tls"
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
	fmt.Fprintln(os.Stderr, append([]any{"relaygroup:"}, v...)...)
	os.Exit(2)
}

func main() {
	caFile := flag.String("ca", "", "PEM file of the CA that signed the server certificate")
	name := flag.String("name", "", "host name the server certificate must carry")
	groups := flag.String("groups", "", "comma-separated key-exchange groups to offer; empty offers Go's defaults")
	useQUIC := flag.Bool("quic", false, "dial the relay's QUIC listener instead of its TCP listener")
	nonFIPS := flag.Bool("nonfips", false, "run without the module in FIPS mode")
	flag.Parse()
	if *caFile == "" || *name == "" || flag.NArg() != 1 {
		die("usage: relaygroup -ca <ca.pem> -name <host name> [-groups <g1,g2,...>] [-quic] [-nonfips] <host:port>")
	}
	if !*nonFIPS && !fips140.Enabled() {
		die("the Go Cryptographic Module is not in FIPS mode; build with GOFIPS140 and run with GODEBUG=fips140=on or only")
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
	if *groups != "" {
		for _, g := range strings.Split(*groups, ",") {
			id, ok := groupNames[g]
			if !ok {
				die("unknown group", g)
			}
			prefs = append(prefs, id)
		}
	}
	cfg := &tls.Config{
		RootCAs:          roots,
		ServerName:       *name,
		MinVersion:       tls.VersionTLS13,
		CurvePreferences: prefs,
	}

	var st tls.ConnectionState
	if *useQUIC {
		cfg.NextProtos = []string{nbtls.NBalpn}
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		conn, err := quic.DialAddr(ctx, flag.Arg(0), cfg, &quic.Config{})
		if err != nil {
			var te *quic.TransportError
			fail(errors.As(err, &te) && te.Remote && te.ErrorCode.IsCryptoError(), err)
		}
		st = conn.ConnectionState().TLS
		_ = conn.CloseWithError(0, "")
	} else {
		raw, err := (&net.Dialer{Timeout: 10 * time.Second}).Dial("tcp", flag.Arg(0))
		if err != nil {
			fail(false, err)
		}
		conn := tls.Client(raw, cfg)
		_ = conn.SetDeadline(time.Now().Add(10 * time.Second))
		if err := conn.Handshake(); err != nil {
			// crypto/tls returns an alert the relay sent as a *net.OpError
			// with Op "remote error".
			var op *net.OpError
			fail(errors.As(err, &op) && op.Op == "remote error", err)
		}
		st = conn.ConnectionState()
		_ = conn.Close()
	}
	fmt.Printf("%s %s hrr=%t\n", st.CurveID, tls.CipherSuiteName(st.CipherSuite), st.HelloRetryRequest)
}

// fail prints why the handshake did not complete: "refused" when the relay
// sent an alert, "error" otherwise.
func fail(byRelay bool, err error) {
	word := "error"
	if byRelay {
		word = "refused"
	}
	fmt.Println(word, strings.ReplaceAll(err.Error(), "\n", " "))
	os.Exit(1)
}
