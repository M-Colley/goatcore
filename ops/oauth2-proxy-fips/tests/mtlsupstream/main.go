// mtlsupstream is the upstream end of probe.sh's mutual-TLS check (section 7),
// standing in for door-admit. It serves TLS 1.3 on one or more listeners, each
// with its own server certificate, requires a client certificate that chains
// to -client-ca, offers SecP256r1MLKEM768, P-256 and P-384, and answers each
// request with what that request's handshake carried: the TLS version, the
// group, the groups the client offered, the client's SPIFFE ID and its
// certificate's serial number. A WebSocket upgrade is answered with 101 and
// the same facts in X-Probe-* headers, then closed.
//
// Keep-alives and HTTP/2 are off, so every request is its own handshake and a
// rotated client certificate shows on the next request.
//
// Standard library only. Run it with GODEBUG=fips140=only.
package main

import (
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"net/http"
	"os"
	"strings"
	"sync"
)

type listeners []string

func (l *listeners) String() string     { return strings.Join(*l, " ") }
func (l *listeners) Set(v string) error { *l = append(*l, v); return nil }

type handshake struct {
	Version string   `json:"version"`
	Group   string   `json:"group"`
	Offered []string `json:"offered"`
	Client  string   `json:"client"`
	Serial  string   `json:"serial"`
}

func main() {
	var ls listeners
	clientCA := flag.String("client-ca", "", "PEM bundle client certificates must chain to")
	flag.Var(&ls, "listen", "addr,cert,key (repeatable)")
	flag.Parse()
	if *clientCA == "" || len(ls) == 0 {
		log.Fatal("usage: mtlsupstream -client-ca <pem> -listen <addr,cert,key> [-listen ...]")
	}
	pem, err := os.ReadFile(*clientCA)
	if err != nil {
		log.Fatal(err)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		log.Fatalf("no certificate in %s", *clientCA)
	}

	// The groups each connection's ClientHello offered, by remote address.
	var mu sync.Mutex
	offered := map[string][]string{}

	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := handshake{Version: tls.VersionName(r.TLS.Version), Group: r.TLS.CurveID.String()}
		mu.Lock()
		h.Offered = offered[r.RemoteAddr]
		delete(offered, r.RemoteAddr)
		mu.Unlock()
		if leaf := r.TLS.PeerCertificates[0]; len(leaf.URIs) == 1 {
			h.Client, h.Serial = leaf.URIs[0].String(), leaf.SerialNumber.String()
		}
		if strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
			conn, buf, err := w.(http.Hijacker).Hijack()
			if err != nil {
				http.Error(w, err.Error(), http.StatusInternalServerError)
				return
			}
			fmt.Fprintf(buf, "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"+
				"X-Probe-Group: %s\r\nX-Probe-Client: %s\r\n\r\n", h.Group, h.Client)
			buf.Flush()
			conn.Close()
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(h)
	})

	errs := make(chan error)
	for _, l := range ls {
		parts := strings.Split(l, ",")
		if len(parts) != 3 {
			log.Fatalf("-listen %q: want addr,cert,key", l)
		}
		pair, err := tls.LoadX509KeyPair(parts[1], parts[2])
		if err != nil {
			log.Fatal(err)
		}
		srv := &http.Server{
			Addr:    parts[0],
			Handler: handler,
			// A non-nil, empty map turns HTTP/2 off.
			TLSNextProto: map[string]func(*http.Server, *tls.Conn, http.Handler){},
			TLSConfig: &tls.Config{
				Certificates:     []tls.Certificate{pair},
				ClientAuth:       tls.RequireAndVerifyClientCert,
				ClientCAs:        pool,
				MinVersion:       tls.VersionTLS13,
				CurvePreferences: []tls.CurveID{tls.SecP256r1MLKEM768, tls.CurveP256, tls.CurveP384},
				GetConfigForClient: func(hello *tls.ClientHelloInfo) (*tls.Config, error) {
					names := make([]string, 0, len(hello.SupportedCurves))
					for _, c := range hello.SupportedCurves {
						names = append(names, c.String())
					}
					mu.Lock()
					offered[hello.Conn.RemoteAddr().String()] = names
					mu.Unlock()
					return nil, nil
				},
			},
		}
		srv.SetKeepAlivesEnabled(false)
		go func() { errs <- srv.ListenAndServeTLS("", "") }()
	}
	log.Fatal(<-errs)
}
