// tlsrelay is the TCP relay of ops/spire-fips/tests/probe.sh. It sits between
// a SPIRE agent and the server, copies bytes both ways untouched, and reads
// the key-exchange group the TLS 1.3 handshake ends on from the server's
// ServerHello. The handshake stays end to end between agent and server; the
// relay holds no key and terminates nothing, so the group it reports is the
// one the two programs agreed on.
//
// Usage: tlsrelay <name>=<listen host:port>=<server host:port>...
//
// Output: "listening <name>" once per relay, then one line per connection:
// "<name> <group>", where group is the key_share group of the final
// ServerHello (after a HelloRetryRequest, if the server sent one), or
// "<name> tls1.2" when the server answered with TLS 1.2, or
// "<name> error <reason>".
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
			go func() {
				io.Copy(s, c)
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
