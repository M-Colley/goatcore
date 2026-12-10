// SPDX-License-Identifier: Apache-2.0

package main

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"sync"
	"testing"
	"time"
)

var testAdmit = Admit{
	AffIDs: []string{"org-alpha", "org-alpha-data", "nation-b-air"},
	Groups: []string{"SITE-PLATFORM-ADMIN", "OPS"},
	Emails: []string{"Person@Example.org"},
}

var testRules = Rules{Service: "test", RuleText: "test rule", Admit: testAdmit}

func jwt(claims any) string {
	enc := base64.RawURLEncoding.EncodeToString
	payload, _ := json.Marshal(claims)
	return "Bearer " + enc([]byte(`{"alg":"RS256"}`)) + "." + enc(payload) + "." + enc([]byte("sig"))
}

// seen is one request the recording upstream received.
type seen struct {
	Method string
	URI    string
	Host   string
	Header http.Header
	Body   []byte
}

// recorder is an upstream that records every request and answers "upstream says hi".
type recorder struct {
	mu   sync.Mutex
	reqs []seen
}

func (rc *recorder) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	body, _ := io.ReadAll(r.Body)
	rc.mu.Lock()
	rc.reqs = append(rc.reqs, seen{r.Method, r.RequestURI, r.Host, r.Header.Clone(), body})
	rc.mu.Unlock()
	w.Header().Set("X-Upstream", "yes")
	_, _ = w.Write([]byte("upstream says hi"))
}

// take returns the requests recorded since the last take.
func (rc *recorder) take() []seen {
	rc.mu.Lock()
	defer rc.mu.Unlock()
	out := rc.reqs
	rc.reqs = nil
	return out
}

func newRecorder(t *testing.T) (*recorder, *httptest.Server) {
	rc := &recorder{}
	srv := httptest.NewServer(rc)
	t.Cleanup(srv.Close)
	return rc, srv
}

// syncBuffer collects the door's log lines.
type syncBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (b *syncBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Write(p)
}

func (b *syncBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.String()
}

// plainDoor serves the check over plain HTTP in front of upstream; it returns the address.
func plainDoor(t *testing.T, upstream string, timeout time.Duration, log io.Writer) (*door, string) {
	t.Helper()
	up, err := url.Parse(upstream)
	if err != nil {
		t.Fatal(err)
	}
	d := &door{rules: testRules, upstream: up, transport: upstreamTransport(timeout, nil), timeout: timeout,
		maxBody: 16 * 1024 * 1024, log: log}
	return d, serve(t, d, timeout)
}

func serve(t *testing.T, h http.Handler, timeout time.Duration) string {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	srv := &http.Server{Handler: h, ReadHeaderTimeout: timeout, ErrorLog: nil}
	go func() { _ = srv.Serve(ln) }()
	t.Cleanup(func() { _ = srv.Close() })
	return ln.Addr().String()
}

// raw sends bytes on one connection and returns everything read until the server
// closes it; timedOut says the connection was still open after timeout.
func raw(t *testing.T, addr string, data []byte, timeout time.Duration) (out []byte, timedOut bool) {
	t.Helper()
	c, err := net.Dial("tcp", addr)
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	go func() { _, _ = c.Write(data) }()
	_ = c.SetReadDeadline(time.Now().Add(timeout))
	var buf bytes.Buffer
	_, err = io.Copy(&buf, c)
	var ne net.Error
	return buf.Bytes(), errors.As(err, &ne) && ne.Timeout()
}

func writeRules(t *testing.T, r Rules) string {
	t.Helper()
	b, _ := json.Marshal(r)
	p := t.TempDir() + "/rules.json"
	if err := os.WriteFile(p, b, 0o600); err != nil {
		t.Fatal(err)
	}
	return p
}
