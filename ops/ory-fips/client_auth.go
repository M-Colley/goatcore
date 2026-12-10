// Copied into the root of the Kratos and Hydra source trees by
// ops/ory-fips/Dockerfile and compiled into their main package, with
// client_auth_hook.go, which connects it to github.com/ory/graceful.
//
// Client certificates on the TLS listeners (row 7 of
// docs/design/validated-encryption-every-hop.md: the front door presents its
// SPIFFE certificate to a backend that acts on identity). Neither program has
// a setting for it, so two environment variables give it:
//
//	GOAT_TLS_CLIENT_CA_FILE     PEM bundle of the CAs a client certificate must chain to
//	GOAT_TLS_CLIENT_SPIFFE_IDS  comma-separated SPIFFE IDs a client may present,
//	                            for example spiffe://example.org/traefik
//
// Neither set: nothing changes. Both set: every TLS listener of the program
// requires and verifies a client certificate (tls.RequireAndVerifyClientCert)
// against the bundle, and accepts it only when it carries exactly one URI SAN
// and that URI is one of the listed IDs. One set without the other, a listed
// ID that is not a SPIFFE ID, or a bundle that cannot be read or holds no
// certificate: the program refuses to start.
//
// The bundle is read again when its modification time or size changes, at
// the next handshake, so a rotated bundle takes effect without a restart. A
// new bundle that cannot be read leaves the last good one in use and is
// reported once on standard error. crypto/tls verifies a resumed session's
// client chain against the bundle in use too, so a resumed session ends with
// the CA that issued its certificate.
//
// The check applies to listeners that serve TLS. These serve plain HTTP and
// take no client certificate with both settings set, as upstream builds them
// (Kratos v1.3.1, Hydra v2.3.0):
//
//   - Kratos's public or admin server with no TLS certificate configured
//     (serve.public.tls, serve.admin.tls): it has no certificate to serve TLS
//     with, so it calls Serve, not ServeTLS (cmd/daemon/serve.go).
//   - Kratos's courier metrics server (kratos courier watch
//     --expose-metrics-port): always plain, for Prometheus scrapes, a
//     monitoring hop of row 10 (cmd/courier/watch.go).
//   - A Hydra interface listening on a Unix socket (serve.public.host or
//     serve.admin.host set to unix:<path>): always plain, a local socket
//     guarded by its file mode and owner, with no network hop
//     (cmd/server/handler.go).
//   - A Hydra interface with TLS disabled (serve.tls.enabled false, or no
//     certificate for it): plain (cmd/server/handler.go).
//
// HTTP/2 is offered as before: net/http adds h2 and http/1.1 to the server's
// own TLS configuration when ServeTLS starts, before the first handshake
// clones it.

package main

import (
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strings"
	"sync"
	"time"
)

const (
	goatClientCAFileEnv = "GOAT_TLS_CLIENT_CA_FILE"
	goatClientIDsEnv    = "GOAT_TLS_CLIENT_SPIFFE_IDS"
)

type goatClientAuth struct {
	caFile string
	ids    map[string]bool

	mu       sync.Mutex
	pool     *x509.CertPool
	modTime  time.Time
	size     int64
	reported string // the last reload error written to standard error
}

// goatListener is one server's share: Kratos's public and admin servers, and
// each of Hydra's, keep their own TLS configuration (their own certificate
// among it); the IDs and the bundle are the process's.
type goatListener struct {
	a *goatClientAuth

	mu      sync.Mutex
	base    *tls.Config
	cfgPool *x509.CertPool // the pool cfg was built with
	cfg     *tls.Config
}

// goatClientAuthFromEnv returns nil and no error when neither setting is
// given, and an error when the settings cannot be used.
func goatClientAuthFromEnv(caFile, idList string) (*goatClientAuth, error) {
	if caFile == "" && idList == "" {
		return nil, nil
	}
	if caFile == "" || idList == "" {
		return nil, fmt.Errorf("%s and %s are set together or not at all", goatClientCAFileEnv, goatClientIDsEnv)
	}
	ids := map[string]bool{}
	for _, s := range strings.Split(idList, ",") {
		s = strings.TrimSpace(s)
		if err := goatCheckSPIFFEID(s); err != nil {
			return nil, fmt.Errorf("%s: %q: %v", goatClientIDsEnv, s, err)
		}
		ids[s] = true
	}
	a := &goatClientAuth{caFile: caFile, ids: ids}
	pool, mod, size, err := goatReadCABundle(caFile)
	if err != nil {
		return nil, fmt.Errorf("%s: %v", goatClientCAFileEnv, err)
	}
	a.pool, a.modTime, a.size = pool, mod, size
	return a, nil
}

// goatCheckSPIFFEID accepts spiffe://<trust domain>/<path> with nothing else.
func goatCheckSPIFFEID(s string) error {
	u, err := url.Parse(s)
	switch {
	case s == "":
		return errors.New("empty entry")
	case err != nil:
		return err
	case u.Scheme != "spiffe" || u.Host == "" || u.Port() != "" || u.User != nil:
		return errors.New("not spiffe://<trust domain>/<path>")
	case u.Path == "" || u.Path == "/" || strings.HasSuffix(u.Path, "/"):
		return errors.New("no workload path")
	case u.RawQuery != "" || u.Fragment != "" || strings.Contains(s, "#") || strings.Contains(s, "?"):
		return errors.New("query or fragment")
	case u.String() != s:
		return errors.New("not in canonical form")
	}
	return nil
}

// goatReadCABundle reads a PEM file of CERTIFICATE blocks. Any other block, a
// certificate that does not parse, or no certificate at all is an error.
func goatReadCABundle(path string) (*x509.CertPool, time.Time, int64, error) {
	fi, err := os.Stat(path)
	if err != nil {
		return nil, time.Time{}, 0, err
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, time.Time{}, 0, err
	}
	pool := x509.NewCertPool()
	n := 0
	for rest := data; ; {
		var b *pem.Block
		b, rest = pem.Decode(rest)
		if b == nil {
			if strings.TrimSpace(string(rest)) != "" {
				return nil, time.Time{}, 0, errors.New("text that is not a PEM block")
			}
			break
		}
		if b.Type != "CERTIFICATE" {
			return nil, time.Time{}, 0, fmt.Errorf("a %s block; only CERTIFICATE blocks belong in the bundle", b.Type)
		}
		c, err := x509.ParseCertificate(b.Bytes)
		if err != nil {
			return nil, time.Time{}, 0, fmt.Errorf("certificate %d: %v", n+1, err)
		}
		pool.AddCert(c)
		n++
	}
	if n == 0 {
		return nil, time.Time{}, 0, errors.New("no certificate")
	}
	return pool, fi.ModTime(), fi.Size(), nil
}

// currentPool reads the bundle again when the file changed, and returns the
// pool in use.
func (a *goatClientAuth) currentPool() *x509.CertPool {
	a.mu.Lock()
	defer a.mu.Unlock()
	fi, err := os.Stat(a.caFile)
	if err == nil && fi.ModTime().Equal(a.modTime) && fi.Size() == a.size {
		return a.pool
	}
	pool, mod, size, err := goatReadCABundle(a.caFile)
	if err != nil {
		if msg := err.Error(); msg != a.reported {
			fmt.Fprintf(os.Stderr, "goat TLS client auth: %s could not be read again, the previous bundle stays in use: %v\n", a.caFile, err)
			a.reported = msg
		}
		return a.pool
	}
	a.pool, a.modTime, a.size, a.reported = pool, mod, size, ""
	fmt.Fprintf(os.Stderr, "goat TLS client auth: %s read again\n", a.caFile)
	return a.pool
}

// configFor returns the listener's configuration with the pool in use, built
// once per pool.
func (l *goatListener) configFor(*tls.ClientHelloInfo) (*tls.Config, error) {
	pool := l.a.currentPool()
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.cfg == nil || l.cfgPool != pool {
		c := l.base.Clone()
		c.GetConfigForClient = nil
		c.ClientCAs = pool
		// With HTTP/2 on, net/http has added h2 and http/1.1 to the server's
		// configuration, which this is cloned from. With HTTP/2 off it adds
		// http/1.1 only to its own copy, so it is added here.
		if !slices.Contains(c.NextProtos, "http/1.1") {
			c.NextProtos = append(c.NextProtos, "http/1.1")
		}
		l.cfg, l.cfgPool = c, pool
	}
	return l.cfg, nil
}

// verify accepts a connection whose client certificate carries exactly one
// URI SAN that is a listed SPIFFE ID. The chain is verified by crypto/tls
// against ClientCAs, the bundle in use, on every handshake and again on a
// resumed session.
func (a *goatClientAuth) verify(cs tls.ConnectionState) error {
	if len(cs.PeerCertificates) == 0 {
		return errors.New("goat TLS client auth: no client certificate")
	}
	leaf := cs.PeerCertificates[0]
	if len(leaf.URIs) != 1 {
		return fmt.Errorf("goat TLS client auth: client certificate has %d URI SANs, not exactly one", len(leaf.URIs))
	}
	if id := leaf.URIs[0].String(); !a.ids[id] {
		return fmt.Errorf("goat TLS client auth: client SPIFFE ID %q is not allowed", id)
	}
	return nil
}

// apply makes srv's TLS listener require a client certificate. It runs after
// graceful.WithDefaults has set the server's TLS defaults, once for each server.
func (a *goatClientAuth) apply(srv *http.Server) {
	if srv.TLSConfig == nil {
		srv.TLSConfig = &tls.Config{}
	}
	c := srv.TLSConfig
	c.ClientAuth = tls.RequireAndVerifyClientCert
	a.mu.Lock()
	c.ClientCAs = a.pool // currentPool may be replacing it for a server already serving
	a.mu.Unlock()
	c.VerifyConnection = a.verify
	l := &goatListener{a: a, base: c}
	c.GetConfigForClient = l.configFor
}
