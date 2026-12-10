// SPDX-License-Identifier: Apache-2.0

// hoptap relays one TCP hop unchanged and reports the TLS handshake it carried,
// read from the plaintext handshake records: the groups the client offered and
// sent key shares for, whether the server asked for another key share
// (HelloRetryRequest), and the version, cipher suite and group the server chose.
// It holds no key and terminates nothing, so both ends authenticate each other
// as they would without it. One JSON line per connection on stdout.
//
//	hoptap -listen :8443 -to door-admit-real:8443
//	hoptap -echo :9000    (a plain HTTP service that answers "probe-upstream",
//	                       and a websocket upgrade with 101)
package main

import (
	"bytes"
	"crypto/sha1"
	"crypto/tls"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"strings"
	"sync"
)

// The random a HelloRetryRequest carries in place of a ServerHello's (RFC 8446 4.1.3).
var hrrRandom = []byte{
	0xCF, 0x21, 0xAD, 0x74, 0xE5, 0x9A, 0x61, 0x11, 0xBE, 0x1D, 0x8C, 0x02, 0x1E, 0x65, 0xB8, 0x91,
	0xC2, 0xA2, 0x11, 0x16, 0x7A, 0xBB, 0x8C, 0x5E, 0x07, 0x9E, 0x09, 0xE2, 0xC8, 0xA8, 0x33, 0x9C,
}

type report struct {
	Conn      int      `json:"conn"`
	TLS       bool     `json:"tls"`
	Offered   []string `json:"offered,omitempty"`
	KeyShares []string `json:"key_shares,omitempty"`
	HRR       bool     `json:"hrr"`
	Version   string   `json:"version,omitempty"`
	Cipher    string   `json:"cipher,omitempty"`
	Group     string   `json:"group,omitempty"`
	Error     string   `json:"error,omitempty"`
}

// handshakes collects the handshake messages of a TLS byte stream's plaintext
// records, in order. It stops at the first record that is neither handshake nor
// change_cipher_spec: from there the stream is encrypted.
type handshakes struct {
	buf  []byte // stream bytes not yet consumed as whole records
	hs   []byte // handshake-layer bytes not yet consumed as whole messages
	msgs [][]byte
	done bool
	tls  *bool
}

func (h *handshakes) feed(p []byte) {
	if h.done {
		return
	}
	h.buf = append(h.buf, p...)
	if h.tls == nil && len(h.buf) > 0 {
		v := h.buf[0] == 0x16
		h.tls = &v
		if !v {
			h.done = true
			return
		}
	}
	for len(h.buf) >= 5 {
		typ, n := h.buf[0], int(binary.BigEndian.Uint16(h.buf[3:5]))
		if len(h.buf) < 5+n {
			return
		}
		body := h.buf[5 : 5+n]
		h.buf = h.buf[5+n:]
		switch typ {
		case 0x16:
			h.hs = append(h.hs, body...)
		case 0x14:
		default:
			h.done = true
			return
		}
		for len(h.hs) >= 4 {
			m := int(h.hs[1])<<16 | int(h.hs[2])<<8 | int(h.hs[3])
			if len(h.hs) < 4+m {
				break
			}
			h.msgs = append(h.msgs, append([]byte(nil), h.hs[:4+m]...))
			h.hs = h.hs[4+m:]
		}
	}
}

type reader struct{ b []byte }

func (r *reader) n(k int) []byte {
	if len(r.b) < k {
		r.b = nil
		return nil
	}
	v := r.b[:k]
	r.b = r.b[k:]
	return v
}
func (r *reader) u8() int {
	v := r.n(1)
	if v == nil {
		return 0
	}
	return int(v[0])
}
func (r *reader) u16() int {
	v := r.n(2)
	if v == nil {
		return 0
	}
	return int(binary.BigEndian.Uint16(v))
}

// extensions returns a hello's extensions by type, from r positioned at their length.
func extensions(r *reader) map[int][]byte {
	out := map[int][]byte{}
	e := &reader{r.n(r.u16())}
	for len(e.b) >= 4 {
		t := e.u16()
		out[t] = e.n(e.u16())
	}
	return out
}

func group(id int) string { return tls.CurveID(id).String() }

// clientHello reads the offered groups and key-share groups.
func clientHello(m []byte, rep *report) {
	r := &reader{m[4:]}
	r.n(2 + 32)
	r.n(r.u8())  // session id
	r.n(r.u16()) // cipher suites
	r.n(r.u8())  // compression methods
	ext := extensions(r)
	if g, ok := ext[0x000a]; ok {
		gr := &reader{g}
		l := &reader{gr.n(gr.u16())}
		for len(l.b) >= 2 {
			rep.Offered = append(rep.Offered, group(l.u16()))
		}
	}
	if k, ok := ext[0x0033]; ok {
		kr := &reader{k}
		l := &reader{kr.n(kr.u16())}
		for len(l.b) >= 4 {
			rep.KeyShares = append(rep.KeyShares, group(l.u16()))
			l.n(l.u16())
		}
	}
}

// serverHello reads one ServerHello or HelloRetryRequest; it reports whether it
// was the final ServerHello.
func serverHello(m []byte, rep *report) bool {
	r := &reader{m[4:]}
	legacy := r.u16()
	random := r.n(32)
	r.n(r.u8()) // session id echo
	suite := r.u16()
	r.u8()
	ext := extensions(r)
	version := legacy
	if v, ok := ext[0x002b]; ok && len(v) == 2 {
		version = int(binary.BigEndian.Uint16(v))
	}
	rep.Version = tls.VersionName(uint16(version))
	rep.Cipher = tls.CipherSuiteName(uint16(suite))
	if k, ok := ext[0x0033]; ok && len(k) >= 2 {
		rep.Group = group(int(binary.BigEndian.Uint16(k[:2])))
	}
	if bytes.Equal(random, hrrRandom) {
		rep.HRR = true
		return false
	}
	return true
}

var (
	outMu sync.Mutex
	enc   = json.NewEncoder(os.Stdout)
)

func relay(n int, c net.Conn, to string) {
	defer c.Close()
	rep := report{Conn: n}
	u, err := net.Dial("tcp", to)
	if err != nil {
		rep.Error = err.Error()
		emit(rep)
		return
	}
	defer u.Close()
	var cli, srv handshakes
	var mu sync.Mutex
	reported := false
	finish := func() {
		if reported {
			return
		}
		reported = true
		if cli.tls != nil {
			rep.TLS = *cli.tls
		}
		for _, m := range cli.msgs {
			if m[0] == 1 && rep.Offered == nil {
				clientHello(m, &rep)
			}
		}
		emit(rep)
	}
	pipe := func(dst, src net.Conn, h *handshakes, server bool) {
		buf := make([]byte, 32*1024)
		for {
			k, err := src.Read(buf)
			if k > 0 {
				mu.Lock()
				if !reported {
					h.feed(buf[:k])
					if server {
						for _, m := range h.msgs {
							if m[0] == 2 && serverHello(m, &rep) {
								finish()
								break
							}
						}
						h.msgs = h.msgs[:0]
					} else if h.done && cli.tls != nil && !*cli.tls {
						finish()
					}
				}
				mu.Unlock()
				if _, werr := dst.Write(buf[:k]); werr != nil {
					break
				}
			}
			if err != nil {
				break
			}
		}
		if tc, ok := dst.(*net.TCPConn); ok {
			_ = tc.CloseWrite()
		}
	}
	done := make(chan struct{}, 2)
	go func() { pipe(u, c, &cli, false); done <- struct{}{} }()
	go func() { pipe(c, u, &srv, true); done <- struct{}{} }()
	<-done
	<-done
	mu.Lock()
	if !reported {
		rep.Error = "the connection ended before a ServerHello"
		finish()
	}
	mu.Unlock()
}

func emit(r report) {
	outMu.Lock()
	defer outMu.Unlock()
	_ = enc.Encode(r)
}

// upgrade answers a websocket handshake (RFC 6455 4.2.2) with 101 and closes:
// enough to show the upgrade crossed every hop in front of the service.
func upgrade(w http.ResponseWriter, r *http.Request) {
	key := r.Header.Get("Sec-WebSocket-Key")
	if key == "" {
		http.Error(w, "no Sec-WebSocket-Key", http.StatusBadRequest)
		return
	}
	h := sha1.Sum([]byte(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"))
	conn, buf, err := http.NewResponseController(w).Hijack()
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	defer conn.Close()
	fmt.Fprintf(buf, "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n",
		base64.StdEncoding.EncodeToString(h[:]))
	_ = buf.Flush()
}

func main() {
	listen := flag.String("listen", "", "address to accept on")
	to := flag.String("to", "", "address to relay to")
	echo := flag.String("echo", "", "serve plain HTTP on this address instead")
	flag.Parse()
	if *echo != "" {
		log.Fatal(http.ListenAndServe(*echo, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
				upgrade(w, r)
				return
			}
			w.Header().Set("Content-Type", "text/plain")
			fmt.Fprintf(w, "probe-upstream %s\n", r.URL.Path)
		})))
	}
	if *listen == "" || *to == "" {
		fmt.Fprintln(os.Stderr, "usage: hoptap -listen ADDR -to ADDR | hoptap -echo ADDR")
		os.Exit(2)
	}
	ln, err := net.Listen("tcp", *listen)
	if err != nil {
		log.Fatal(err)
	}
	for n := 1; ; n++ {
		c, err := ln.Accept()
		if err != nil {
			log.Fatal(err)
		}
		go relay(n, c, *to)
	}
}
