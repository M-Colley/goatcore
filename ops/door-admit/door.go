// SPDX-License-Identifier: Apache-2.0

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
)

// hop lists the headers that are not forwarded in either direction.
var hop = map[string]bool{
	"connection": true, "keep-alive": true, "proxy-authenticate": true, "proxy-authorization": true,
	"te": true, "trailers": true, "transfer-encoding": true, "upgrade": true, "host": true,
	"authorization": true, "content-length": true,
}

var methods = map[string]bool{
	http.MethodGet: true, http.MethodPost: true, http.MethodPut: true, http.MethodDelete: true,
	http.MethodHead: true, http.MethodPatch: true, http.MethodOptions: true,
}

const healthPath = "/door-admit/healthz"

// door is the admission check: one rule document, one upstream.
type door struct {
	rules     Rules
	upstream  *url.URL
	transport http.RoundTripper
	timeout   time.Duration
	maxBody   int64

	logMu sync.Mutex
	log   io.Writer
}

type decision struct {
	TS       float64 `json:"ts"`
	Service  string  `json:"service"`
	Admitted bool    `json:"admitted"`
	Who      string  `json:"who"`
	Reason   string  `json:"reason"`
	Method   string  `json:"method"`
	Path     string  `json:"path"`
	TLS      bool    `json:"tls"`
}

func (d *door) record(v any) {
	line, _ := json.Marshal(v)
	d.logMu.Lock()
	defer d.logMu.Unlock()
	_, _ = d.log.Write(append(line, '\n'))
}

func (d *door) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if !methods[r.Method] {
		d.plain(w, r, http.StatusNotImplemented, "method not supported\n")
		return
	}
	// Origin-form targets only, so the request always goes to the one configured
	// upstream. Leading slashes collapse to one ("//host/x" is the path "/host/x"),
	// as Python's http.server did for door_admit.py.
	uri := r.RequestURI
	if strings.HasPrefix(uri, "//") {
		uri = "/" + strings.TrimLeft(uri, "/")
	}
	if !strings.HasPrefix(uri, "/") || strings.ContainsAny(uri, "\r\n") {
		d.plain(w, r, http.StatusBadRequest, "bad request path\n")
		return
	}
	if uri == healthPath {
		d.plain(w, r, http.StatusOK, "ok\n")
		return
	}
	length, code, text := bodyLength(r, d.maxBody)
	if code != 0 {
		d.plain(w, r, code, text)
		return
	}
	claims := claimsFrom(r.Header.Get("Authorization"))
	who := claimString(claims, "email")
	if who == "" {
		who = r.Header.Get("X-Forwarded-Email")
	}
	ok, reason := decide(claims, d.rules.Admit)
	d.record(decision{
		TS: float64(time.Now().UnixMilli()) / 1000, Service: d.rules.Service, Admitted: ok, Who: who,
		Reason: reason, Method: r.Method, Path: strings.SplitN(uri, "?", 2)[0], TLS: r.TLS != nil,
	})
	if !ok {
		body := refusal(d.rules, who, reason)
		h := w.Header()
		h.Set("Content-Type", "text/html; charset=utf-8")
		h.Set("Cache-Control", "no-store")
		d.respondClosing(w, r, http.StatusForbidden, body)
		return
	}
	d.forward(w, r, uri, length)
}

// plain answers with a short text and closes the connection.
func (d *door) plain(w http.ResponseWriter, r *http.Request, code int, text string) {
	w.Header().Set("Content-Type", "text/plain")
	d.respondClosing(w, r, code, []byte(text))
}

// respondClosing answers and ends the connection, so whatever the caller sent after
// this request is never parsed as a further one. A declared body is read and dropped
// first, so a caller that sends its whole body before reading gets this answer rather
// than a reset: only a length bodyLength accepts, and for at most the timeout.
func (d *door) respondClosing(w http.ResponseWriter, r *http.Request, code int, body []byte) {
	if n, c, _ := bodyLength(r, d.maxBody); c == 0 && n > 0 {
		rc := http.NewResponseController(w)
		_ = rc.SetReadDeadline(time.Now().Add(d.timeout))
		_, _ = io.CopyN(io.Discard, r.Body, n)
	}
	h := w.Header()
	h.Set("Connection", "close")
	h.Set("Content-Length", strconv.Itoa(len(body)))
	w.WriteHeader(code)
	if r.Method != http.MethodHead {
		_, _ = w.Write(body)
	}
}

// forward sends an admitted request to the upstream without its Authorization header.
func (d *door) forward(w http.ResponseWriter, r *http.Request, uri string, length int64) {
	var body io.Reader = http.NoBody
	if length > 0 {
		buf := make([]byte, length)
		if _, err := io.ReadFull(r.Body, buf); err != nil {
			// The caller declared more than it sent: end the connection unanswered.
			panic(http.ErrAbortHandler)
		}
		body = bytes.NewReader(buf)
	}
	path, query, _ := strings.Cut(uri, "?")
	ctx, cancel := context.WithCancel(r.Context())
	defer cancel()
	out := (&http.Request{
		Method:        r.Method,
		URL:           &url.URL{Scheme: d.upstream.Scheme, Host: d.upstream.Host, Opaque: path, RawQuery: query},
		Proto:         "HTTP/1.1",
		ProtoMajor:    1,
		ProtoMinor:    1,
		Header:        make(http.Header, len(r.Header)),
		Host:          d.upstream.Host,
		Body:          io.NopCloser(body),
		ContentLength: length,
	}).WithContext(ctx)
	if length == 0 {
		out.Body = http.NoBody
	}
	for k, vs := range r.Header {
		if !hop[strings.ToLower(k)] {
			out.Header[k] = append([]string(nil), vs...)
		}
	}
	if _, set := out.Header["User-Agent"]; !set {
		out.Header["User-Agent"] = []string{""} // Go adds its own otherwise
	}
	resp, err := d.transport.RoundTrip(out)
	if err != nil {
		d.plain(w, r, http.StatusBadGateway, "the service did not answer: "+err.Error()+"\n")
		return
	}
	defer resp.Body.Close()
	h := w.Header()
	for k, vs := range resp.Header {
		if !hop[strings.ToLower(k)] {
			h[k] = append([]string(nil), vs...)
		}
	}
	if resp.ContentLength >= 0 {
		h.Set("Content-Length", strconv.FormatInt(resp.ContentLength, 10))
	}
	w.WriteHeader(resp.StatusCode)
	if r.Method != http.MethodHead {
		_, _ = io.Copy(w, resp.Body)
	}
}

// upstreamTransport dials the one upstream. tlsDial is nil for an http:// upstream.
func upstreamTransport(timeout time.Duration, tlsDial func(ctx context.Context, network, addr string) (net.Conn, error)) *http.Transport {
	dialer := &net.Dialer{Timeout: timeout}
	return &http.Transport{
		Proxy:                 nil,
		DialContext:           dialer.DialContext,
		DialTLSContext:        tlsDial,
		ResponseHeaderTimeout: timeout,
		DisableCompression:    true,
		ForceAttemptHTTP2:     false,
		MaxIdleConnsPerHost:   16,
		IdleConnTimeout:       90 * time.Second,
	}
}
