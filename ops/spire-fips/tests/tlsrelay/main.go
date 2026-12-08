// tlsrelay is the TCP relay of ops/spire-fips/tests/probe.sh. It sits between
// a SPIRE agent and the server, copies bytes both ways untouched, and reads
// the key-exchange group the TLS 1.3 handshake ends on from the server's
// ServerHello, and the cipher suites and groups the agent offers from its
// ClientHello. The handshake stays end to end between agent and server; the
// relay holds no key and terminates nothing, so the group it reports is the
// one the two programs agreed on.
//
// Usage: tlsrelay <name>=<listen host:port>=<server host:port>...
//
// Output: "listening <name>" once per relay, then one line per connection:
// "<name> <group>", where group is the key_share group of the final
// ServerHello (after a HelloRetryRequest, if the server sent one), or
// "<name> tls1.2" when the server answered with TLS 1.2, or
// "<name> error <reason>". For each connection it also prints the agent's
// first ClientHello: "hello <name> suites=<s1,s2,...> groups=<g1,g2,...>",
// suites and groups in the order offered, or "hello <name> error <reason>".
package main

import (
	"bufio"
	"bytes"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"strings"
	"sync"
)

var groupNames = map[uint16]string{
	0x0017: "CurveP256",
	0x0018: "CurveP384",
	0x0019: "CurveP521",
	0x001d: "X25519",
	0x11eb: "SecP256r1MLKEM768",
	0x11ec: "X25519MLKEM768",
	0x11ed: "SecP384r1MLKEM1024",
	0x6399: "X25519Kyber768Draft00",
}

var suiteNames = map[uint16]string{
	0x1301: "TLS_AES_128_GCM_SHA256",
	0x1302: "TLS_AES_256_GCM_SHA384",
	0x1303: "TLS_CHACHA20_POLY1305_SHA256",
	0xc009: "TLS_ECDHE_ECDSA_WITH_AES_128_CBC_SHA",
	0xc00a: "TLS_ECDHE_ECDSA_WITH_AES_256_CBC_SHA",
	0xc013: "TLS_ECDHE_RSA_WITH_AES_128_CBC_SHA",
	0xc014: "TLS_ECDHE_RSA_WITH_AES_256_CBC_SHA",
	0xc02b: "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256",
	0xc02c: "TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384",
	0xc02f: "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
	0xc030: "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384",
	0xcca8: "TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256",
	0xcca9: "TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256",
	0x002f: "TLS_RSA_WITH_AES_128_CBC_SHA",
	0x0035: "TLS_RSA_WITH_AES_256_CBC_SHA",
	0x009c: "TLS_RSA_WITH_AES_128_GCM_SHA256",
	0x009d: "TLS_RSA_WITH_AES_256_GCM_SHA384",
}

// RFC 8446 section 4.1.3: a HelloRetryRequest is a ServerHello with this random.
var hrrRandom = []byte{
	0xcf, 0x21, 0xad, 0x74, 0xe5, 0x9a, 0x61, 0x11, 0xbe, 0x1d, 0x8c, 0x02, 0x1e, 0x65, 0xb8, 0x91,
	0xc2, 0xa2, 0x11, 0x16, 0x7a, 0xbb, 0x8c, 0x5e, 0x07, 0x9e, 0x09, 0xe2, 0xc8, 0xa8, 0x33, 0x9c,
}

var out sync.Mutex

func say(format string, a ...any) {
	out.Lock()
	defer out.Unlock()
	fmt.Printf(format+"\n", a...)
}

func groupName(id uint16) string {
	if n, ok := groupNames[id]; ok {
		return n
	}
	return fmt.Sprintf("0x%04x", id)
}

func suiteName(id uint16) string {
	if n, ok := suiteNames[id]; ok {
		return n
	}
	return fmt.Sprintf("0x%04x", id)
}

// clientHello reads the first TLS record from r, which must hold the whole
// ClientHello (a Go client's fits in one record), and returns the cipher
// suites and the supported_groups it offers, in the order offered.
func clientHello(r *bufio.Reader) (suites, groups []string, err error) {
	var hdr [5]byte
	if _, err := io.ReadFull(r, hdr[:]); err != nil {
		return nil, nil, err
	}
	body := make([]byte, binary.BigEndian.Uint16(hdr[3:5]))
	if _, err := io.ReadFull(r, body); err != nil {
		return nil, nil, err
	}
	if hdr[0] != 22 || len(body) < 4 || body[0] != 1 {
		return nil, nil, errors.New("first record is not a ClientHello")
	}
	short := errors.New("short ClientHello")
	n := int(body[1])<<16 | int(body[2])<<8 | int(body[3])
	if len(body) < 4+n {
		return nil, nil, errors.New("ClientHello spans records")
	}
	m := body[4 : 4+n]
	if len(m) < 2+32+1 {
		return nil, nil, short
	}
	m = m[34:]
	sid := int(m[0])
	if len(m) < 1+sid+2 {
		return nil, nil, short
	}
	m = m[1+sid:]
	cs := int(binary.BigEndian.Uint16(m[:2]))
	if len(m) < 2+cs+1 {
		return nil, nil, short
	}
	for i := 2; i+1 < 2+cs; i += 2 {
		suites = append(suites, suiteName(binary.BigEndian.Uint16(m[i:i+2])))
	}
	m = m[2+cs:]
	comp := int(m[0])
	if len(m) < 1+comp+2 {
		return nil, nil, short
	}
	m = m[1+comp:]
	ext := m[2:]
	if el := int(binary.BigEndian.Uint16(m[:2])); el < len(ext) {
		ext = ext[:el]
	}
	for len(ext) >= 4 {
		typ := binary.BigEndian.Uint16(ext[0:2])
		l := int(binary.BigEndian.Uint16(ext[2:4]))
		if len(ext) < 4+l {
			return nil, nil, short
		}
		if typ == 10 && l >= 2 { // supported_groups
			g := ext[6 : 4+l]
			for i := 0; i+1 < len(g); i += 2 {
				groups = append(groups, groupName(binary.BigEndian.Uint16(g[i:i+2])))
			}
		}
		ext = ext[4+l:]
	}
	return suites, groups, nil
}

// serverHello reads TLS records from r until it has a ServerHello that is not
// a HelloRetryRequest, and returns its group. Handshake messages are assumed
// to start at a record boundary, which holds for a ServerHello.
func serverHello(r *bufio.Reader) (string, error) {
	for {
		var hdr [5]byte
		if _, err := io.ReadFull(r, hdr[:]); err != nil {
			return "", err
		}
		body := make([]byte, binary.BigEndian.Uint16(hdr[3:5]))
		if _, err := io.ReadFull(r, body); err != nil {
			return "", err
		}
		if hdr[0] != 22 || len(body) < 4 || body[0] != 2 {
			continue // not a handshake record holding a ServerHello
		}
		m := body[4:]
		if len(m) < 2+32+1 {
			return "", errors.New("short ServerHello")
		}
		random := m[2:34]
		m = m[34:]
		sid := int(m[0])
		if len(m) < 1+sid+2+1+2 {
			return "", errors.New("short ServerHello")
		}
		m = m[1+sid+3:]
		ext := m[2:]
		if int(binary.BigEndian.Uint16(m[:2])) < len(ext) {
			ext = ext[:binary.BigEndian.Uint16(m[:2])]
		}
		group, found := uint16(0), false
		for len(ext) >= 4 {
			typ := binary.BigEndian.Uint16(ext[0:2])
			n := int(binary.BigEndian.Uint16(ext[2:4]))
			if len(ext) < 4+n {
				break
			}
			if typ == 51 && n >= 2 { // key_share: the selected group comes first
				group, found = binary.BigEndian.Uint16(ext[4:6]), true
			}
			ext = ext[4+n:]
		}
		if !found {
			return "tls1.2", nil
		}
		if bytes.Equal(random, hrrRandom) {
			continue // HelloRetryRequest; the real ServerHello follows
		}
		return groupName(group), nil
	}
}

func relay(name, listen, target string) {
	ln, err := net.Listen("tcp", listen)
	if err != nil {
		fmt.Fprintln(os.Stderr, "tlsrelay:", err)
		os.Exit(2)
	}
	say("listening %s", name)
	for {
		c, err := ln.Accept()
		if err != nil {
			continue
		}
		go func(c net.Conn) {
			defer c.Close()
			s, err := net.Dial("tcp", target)
			if err != nil {
				say("%s error %v", name, err)
				return
			}
			defer s.Close()
			pr, pw := io.Pipe()
			go func() {
				g, err := serverHello(bufio.NewReader(pr))
				if err != nil {
					say("%s error %v", name, err)
				} else {
					say("%s %s", name, g)
				}
				io.Copy(io.Discard, pr)
			}()
			cr, cw := io.Pipe()
			go func() {
				suites, groups, err := clientHello(bufio.NewReader(cr))
				if err != nil {
					say("hello %s error %v", name, err)
				} else {
					say("hello %s suites=%s groups=%s", name, strings.Join(suites, ","), strings.Join(groups, ","))
				}
				io.Copy(io.Discard, cr)
			}()
			go func() {
				io.Copy(io.MultiWriter(s, cw), c)
				cw.Close()
				if t, ok := s.(*net.TCPConn); ok {
					t.CloseWrite()
				}
			}()
			io.Copy(io.MultiWriter(c, pw), s)
			pw.Close()
		}(c)
	}
}

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: tlsrelay <name>=<listen host:port>=<server host:port>...")
		os.Exit(2)
	}
	for _, arg := range os.Args[1:] {
		p := strings.SplitN(arg, "=", 3)
		if len(p) != 3 {
			fmt.Fprintln(os.Stderr, "tlsrelay: expected name=listen=target, got", arg)
			os.Exit(2)
		}
		go relay(p[0], p[1], p[2])
	}
	select {}
}
