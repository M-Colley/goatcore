// SPDX-License-Identifier: Apache-2.0

// door-admit is the admission check behind an external service's sign-in door
// (ADR 1254):
//
//	browser -> Traefik -> oauth2-proxy (sign-in) -> door-admit (who may enter) -> the service
//
// oauth2-proxy has already signed the person in and passes their ID token as
// `Authorization: Bearer <id token>`. door-admit admits the person when the token's
// `aff.id` is in the rule's organization ids (expanded at deploy time from the org
// registry by expand_rule.py), one of its `groups` is in the rule's groups, or its
// `email` is on the rule's list. Admitted requests go to the service without the
// Authorization header; refused ones get a 403 page that says which rule applies and
// who to ask. Every decision is logged as one JSON line; tokens never are.
//
// Encryption (ADR 1302; docs/design/validated-encryption-every-hop.md): the listener
// is mutual TLS on the Go Cryptographic Module and admits only the door's
// oauth2-proxy by its SPIFFE ID, which is what lets door-admit read the token's
// claims without verifying its signature again (decision 5). An https upstream is
// verified against the SPIRE bundle and the upstream's SPIFFE ID, with door-admit's
// SVID as the client certificate. --plain-listen serves the same check over plain
// HTTP, for a door whose oauth2-proxy does not reach it over TLS yet; it is off unless
// set. With --listen empty there is no mutual-TLS listener, and door-admit needs no
// SVID: it serves plain HTTP only, to an http upstream.
//
// --health-listen (127.0.0.1:8081 by default) answers only the health path, on the
// container's own loopback, so a deploy can check the process without a client
// certificate: `door-admit health` fetches it and exits 0 when it answers "ok".
//
// Every response that is not a forwarded one closes the connection, so a request
// body is never parsed as a further request. A request with Transfer-Encoding is
// refused (411), and Content-Length must be a whole number up to --max-body-bytes.
package main

import (
	"crypto/tls"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"sort"
	"strings"
	"time"
)

type listFlag []string

func (l *listFlag) String() string { return strings.Join(*l, ",") }
func (l *listFlag) Set(v string) error {
	for _, s := range strings.Split(v, ",") {
		if s = strings.TrimSpace(s); s != "" {
			*l = append(*l, s)
		}
	}
	return nil
}

type config struct {
	listen, plainListen, healthListen string
	upstream, rules                   string
	upstreamServerName, upstreamID    string
	id                                svid
	allowClients                      listFlag
	timeout                           time.Duration
	maxBody                           int64
}

func parseFlags(args []string) (config, error) {
	var c config
	fs := flag.NewFlagSet("door-admit", flag.ContinueOnError)
	fs.StringVar(&c.listen, "listen", "0.0.0.0:8443", "mutual-TLS listen address; empty: no mutual-TLS listener")
	fs.StringVar(&c.plainListen, "plain-listen", "", "plain-HTTP listen address, only while the door's oauth2-proxy moves to TLS; empty: off")
	fs.StringVar(&c.healthListen, "health-listen", defaultHealthListen, "loopback address that answers only the health path; empty: off")
	fs.StringVar(&c.upstream, "upstream", "", "https://host:port (or http://host:port) of the service")
	fs.StringVar(&c.upstreamServerName, "upstream-server-name", "", "DNS name in the upstream's SVID (https upstream)")
	fs.StringVar(&c.upstreamID, "upstream-spiffe-id", "", "SPIFFE ID the upstream must present (https upstream)")
	fs.StringVar(&c.rules, "rules", "", "expanded rule document: {service, rule_text, contact, admit:{aff_ids,groups,emails}}")
	fs.StringVar(&c.id.cert, "tls-cert", "", "this workload's X.509-SVID (PEM), written by spiffe-helper")
	fs.StringVar(&c.id.key, "tls-key", "", "its private key (PEM)")
	fs.StringVar(&c.id.bundle, "tls-bundle", "", "the SPIRE trust bundle (PEM)")
	fs.Var(&c.allowClients, "allow-client-id", "SPIFFE ID allowed to call; repeat or comma-separate")
	timeout := fs.Float64("timeout", 30, "seconds for the upstream and for reading a request")
	fs.Int64Var(&c.maxBody, "max-body-bytes", 16*1024*1024, "largest request body forwarded")
	if err := fs.Parse(args); err != nil {
		return c, err
	}
	c.timeout = time.Duration(*timeout * float64(time.Second))
	if c.listen == "" && c.plainListen == "" {
		return c, errors.New("no listener: set --listen, --plain-listen or both")
	}
	httpsUp := strings.HasPrefix(c.upstream, "https://")
	if c.listen == "" {
		// Without the mutual-TLS listener these flags would be accepted and ignored.
		if len(c.allowClients) > 0 {
			return c, errors.New("--allow-client-id needs the mutual-TLS listener: --listen is empty")
		}
		if !httpsUp && (c.id.cert != "" || c.id.key != "" || c.id.bundle != "") {
			return c, errors.New("--tls-cert, --tls-key and --tls-bundle need the mutual-TLS listener or an https upstream: --listen is empty and the upstream is not https")
		}
	}
	required := map[string]string{"--upstream": c.upstream, "--rules": c.rules}
	// The SVID is needed by the mutual-TLS listener and by an https upstream.
	if c.listen != "" || httpsUp {
		required["--tls-cert"], required["--tls-key"], required["--tls-bundle"] = c.id.cert, c.id.key, c.id.bundle
	}
	var missing []string
	for name, v := range required {
		if v == "" {
			missing = append(missing, name)
		}
	}
	if len(missing) > 0 {
		sort.Strings(missing)
		return c, fmt.Errorf("missing %s", strings.Join(missing, ", "))
	}
	return c, nil
}

const defaultHealthListen = "127.0.0.1:8081"

// healthOnly answers the health path and nothing else.
func healthOnly(d *door) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet && r.URL.Path == healthPath {
			d.plain(w, r, http.StatusOK, "ok\n")
			return
		}
		d.plain(w, r, http.StatusNotFound, "not found\n")
	})
}

// health is `door-admit health [address]`: exit 0 when the health listener answers "ok".
func health(args []string) int {
	addr := defaultHealthListen
	if len(args) > 0 {
		addr = args[0]
	}
	client := &http.Client{Timeout: 3 * time.Second}
	resp, err := client.Get("http://" + addr + healthPath)
	if err != nil {
		fmt.Fprintln(os.Stderr, "door-admit health:", err)
		return 1
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 64))
	fmt.Print(string(body))
	if resp.StatusCode != http.StatusOK || strings.TrimSpace(string(body)) != "ok" {
		return 1
	}
	return 0
}

// build makes the check and its servers from the configuration.
func build(c config) (*door, *http.Server, *http.Server, error) {
	raw, err := os.ReadFile(c.rules)
	if err != nil {
		return nil, nil, nil, err
	}
	var rules Rules
	if err := json.Unmarshal(raw, &rules); err != nil {
		return nil, nil, nil, fmt.Errorf("%s: %w", c.rules, err)
	}
	up, err := url.Parse(c.upstream)
	if err != nil || up.Hostname() == "" || (up.Scheme != "https" && up.Scheme != "http") || (up.Path != "" && up.Path != "/") {
		return nil, nil, nil, errors.New("--upstream must be https://host:port or http://host:port")
	}
	if up.Port() == "" {
		up.Host = net.JoinHostPort(up.Hostname(), map[string]string{"https": "443", "http": "80"}[up.Scheme])
	}
	dialer := &net.Dialer{Timeout: c.timeout}
	var tr *http.Transport
	if up.Scheme == "https" {
		dial, err := upstreamDialTLS(c.id, c.upstreamServerName, c.upstreamID, dialer)
		if err != nil {
			return nil, nil, nil, err
		}
		tr = upstreamTransport(c.timeout, dial)
	} else {
		tr = upstreamTransport(c.timeout, nil)
	}
	d := &door{rules: rules, upstream: up, transport: tr, timeout: c.timeout, maxBody: c.maxBody, log: os.Stdout}
	var srv *http.Server
	if c.listen != "" {
		tlsConf, err := serverTLS(c.id, c.allowClients)
		if err != nil {
			return nil, nil, nil, err
		}
		srv = &http.Server{Addr: c.listen, Handler: d, TLSConfig: tlsConf, ReadHeaderTimeout: c.timeout,
			IdleTimeout: 120 * time.Second, TLSNextProto: map[string]func(*http.Server, *tls.Conn, http.Handler){}}
	}
	var plain *http.Server
	if c.plainListen != "" {
		plain = &http.Server{Addr: c.plainListen, Handler: d, ReadHeaderTimeout: c.timeout, IdleTimeout: 120 * time.Second}
	}
	return d, srv, plain, nil
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "health" {
		os.Exit(health(os.Args[2:]))
	}
	c, err := parseFlags(os.Args[1:])
	if err != nil {
		fmt.Fprintln(os.Stderr, "door-admit:", err)
		os.Exit(2)
	}
	d, srv, plain, err := build(c)
	if err != nil {
		fmt.Fprintln(os.Stderr, "door-admit:", err)
		os.Exit(1)
	}
	d.record(fipsState())
	d.record(map[string]any{"event": "start", "service": d.rules.Service, "rule": d.rules.RuleText,
		"admitted_orgs": len(d.rules.Admit.AffIDs), "admitted_groups": d.rules.Admit.Groups,
		"allowlisted_emails": len(d.rules.Admit.Emails), "listen": c.listen, "plain_listen": c.plainListen,
		"health_listen":   c.healthListen,
		"allowed_clients": c.allowClients, "upstream_tls": d.upstream.Scheme == "https"})
	errs := make(chan error, 3)
	if srv != nil {
		go func() { errs <- srv.ListenAndServeTLS("", "") }()
	}
	if plain != nil {
		go func() { errs <- plain.ListenAndServe() }()
	}
	if c.healthListen != "" {
		hs := &http.Server{Addr: c.healthListen, Handler: healthOnly(d), ReadHeaderTimeout: 5 * time.Second}
		go func() { errs <- hs.ListenAndServe() }()
	}
	fmt.Fprintln(os.Stderr, "door-admit:", <-errs)
	os.Exit(1)
}
