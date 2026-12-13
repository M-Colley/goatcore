// SPDX-License-Identifier: Apache-2.0

package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"net"
	"strings"
	"sync"
	"testing"
	"time"
)

// clientHello is a version line and a binary packet of payload with pad bytes of padding,
// whose padding-length byte says padByte.
func clientHello(payload []byte, pad int, padByte byte) []byte {
	b := []byte("SSH-2.0-x\r\n")
	b = binary.BigEndian.AppendUint32(b, uint32(len(payload)+pad+1))
	b = append(b, padByte)
	b = append(b, payload...)
	return append(b, make([]byte, pad)...)
}

// kexInitPayload is an SSH_MSG_KEXINIT offering one name per list (RFC 4253 section 7.1).
func kexInitPayload() []byte {
	p := append([]byte{20}, make([]byte, 16)...)
	for _, l := range []string{"curve25519-sha256", "ssh-ed25519", "aes128-ctr", "aes128-ctr",
		"hmac-sha2-256", "hmac-sha2-256", "none", "none", "", ""} {
		p = binary.BigEndian.AppendUint32(p, uint32(len(l)))
		p = append(p, l...)
	}
	return append(p, 0, 0, 0, 0, 0)
}

func TestTheKeyExchangeIsReadFromAWellFormedHello(t *testing.T) {
	version, kex := parseClientHello(clientHello(kexInitPayload(), 4, 4))
	if version != "SSH-2.0-x" || kex == nil {
		t.Fatalf("got %q, %v", version, kex)
	}
	if got := kex.hasshAlgorithms(); got != "curve25519-sha256;aes128-ctr;hmac-sha2-256;none" {
		t.Errorf("hassh algorithms %q", got)
	}
}

// The padding length must leave the payload at least one byte; one that does not is not read.
func TestAPaddingLengthThatLeavesNoPayloadIsNotRead(t *testing.T) {
	for _, c := range []struct {
		name string
		b    []byte
	}{
		{"padding past the packet", []byte("SSH-2.0-x\r\n\x00\x00\x00\x02\xff\x14")},
		{"padding equal to the packet length", []byte("SSH-2.0-x\r\n\x00\x00\x00\x02\x02\x14")},
		{"padding one short of the packet length", []byte("SSH-2.0-x\r\n\x00\x00\x00\x02\x01\x14")},
		{"padding past a full key exchange", clientHello(kexInitPayload(), 4, 0xff)},
	} {
		t.Run(c.name, func(t *testing.T) {
			version, kex := parseClientHello(c.b)
			if version != "SSH-2.0-x" || kex != nil {
				t.Errorf("got %q, %v", version, kex)
			}
		})
	}
}

// A hello the library refuses is still a touch, with the version line it carried.
func TestAMalformedHelloIsATouchAndTheListenerServesTheNext(t *testing.T) {
	recs := capture(t)
	addr, st := start(t, "ssh")
	for range 2 {
		c, err := net.Dial("tcp", addr)
		if err != nil {
			t.Fatal(err)
		}
		c.Write([]byte("SSH-2.0-x\r\n\x00\x00\x00\x02\xff\x14"))
		time.Sleep(200 * time.Millisecond)
		c.Close()
	}
	got := wait(t, recs, 2) // a touch is counted before its record is written
	st.mu.Lock()
	touches := st.touches
	st.mu.Unlock()
	if len(got) != 2 || touches != 2 {
		t.Fatalf("want 2 touches, got %d: %v", touches, got)
	}
	for _, r := range got {
		if r["client_version"] != "SSH-2.0-x" || r["hassh"] != nil {
			t.Errorf("record %v", r)
		}
	}
}

func TestAFaultInOneConnectionEndsOnlyThatConnection(t *testing.T) {
	var mu sync.Mutex
	buf := &bytes.Buffer{}
	emitMu.Lock()
	old := emitOut
	emitOut = lockedWriter{&mu, buf}
	emitMu.Unlock()
	t.Cleanup(func() { emitMu.Lock(); emitOut = old; emitMu.Unlock() })

	srv := &server{cfg: &config{kind: "ssh", rate: 10, burst: 10, idle: time.Second}, st: newState("ssh", 10),
		slots: make(chan struct{}, 1), serve: func(net.Conn, string) { panic("fault") }}
	a, b := net.Pipe()
	defer b.Close()
	srv.handle(a)

	mu.Lock()
	defer mu.Unlock()
	var rec map[string]any
	if err := json.Unmarshal([]byte(strings.TrimSpace(buf.String())), &rec); err != nil {
		t.Fatalf("no record: %q", buf.String())
	}
	if rec["event"] != "decoy_connection_error" || rec["error"] != "fault" || rec["decoy_kind"] != "ssh" {
		t.Errorf("record %v", rec)
	}
	if len(srv.slots) != 0 {
		t.Error("the connection's slot was not given back")
	}
}

// FuzzParseClientHello: no input the client sends makes the reader fail, and a key exchange is
// only read after a version line.
func FuzzParseClientHello(f *testing.F) {
	f.Add(clientHello(kexInitPayload(), 4, 4))
	f.Add(clientHello(kexInitPayload(), 4, 0xff))
	f.Add([]byte("SSH-2.0-x\r\n\x00\x00\x00\x02\xff\x14"))
	f.Add([]byte("SSH-2.0-x\r\n\x00\x00\x00\x02\x01\x14"))
	f.Add([]byte("GET / HTTP/1.0\r\n\r\n"))
	f.Fuzz(func(t *testing.T, b []byte) {
		version, kex := parseClientHello(b)
		if kex != nil && version == "" {
			t.Errorf("a key exchange without a version line: %q", b)
		}
		if len(version) > 255 {
			t.Errorf("version longer than 255: %d", len(version))
		}
	})
}
