// SPDX-License-Identifier: Apache-2.0

package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/md5" //nolint:gosec // HASSH is defined over MD5; it fingerprints a client and protects nothing.
	"encoding/binary"
	"encoding/hex"
	"errors"
	"net"
	"strings"
	"sync"
	"time"

	"golang.org/x/crypto/ssh"
)

// Handoff is where an intruder could be passed on instead of refused: the labyrinth, an isolated
// world of its own (designed, not built). A listener built from this tree has no Handoff, so
// every attempt is refused and no session is ever granted.
//
// Admit sees each authentication attempt before the refusal. Returning true accepts it; the
// listener then gives the established connection to Serve and keeps no part of it.
type Handoff interface {
	Admit(a Attempt) bool
	Serve(conn *ssh.ServerConn, chans <-chan ssh.NewChannel, reqs <-chan *ssh.Request)
}

// handoff is nil in every build of this tree.
var handoff Handoff

// Attempt is one authentication attempt as the touch record reports it.
type Attempt struct {
	Method      string `json:"method"`
	User        string `json:"user"`
	Password    string `json:"password,omitempty"`
	KeyType     string `json:"key_type,omitempty"`
	Fingerprint string `json:"key_fingerprint,omitempty"`
	Planted     bool   `json:"planted_credential,omitempty"`
}

type sshDecoy struct {
	cfg    *config
	st     *state
	signer ssh.Signer
}

func newSSH(cfg *config, st *state) (*sshDecoy, error) {
	signer, err := ssh.NewSignerFromKey(ed25519.NewKeyFromSeed(hostKeySeed(cfg.key, cfg.hostKeyTag)))
	if err != nil {
		return nil, err
	}
	return &sshDecoy{cfg: cfg, st: st, signer: signer}, nil
}

// tap keeps the first bytes the client sends, so the client's version line and its key
// exchange offer (the HASSH fingerprint) are read from the wire, not from the library.
type tap struct {
	net.Conn
	mu  sync.Mutex
	buf bytes.Buffer
}

func (t *tap) Read(p []byte) (int, error) {
	n, err := t.Conn.Read(p)
	t.mu.Lock()
	if room := 65536 - t.buf.Len(); room > 0 && n > 0 {
		t.buf.Write(p[:min(n, room)])
	}
	t.mu.Unlock()
	return n, err
}

func (t *tap) bytes() []byte {
	t.mu.Lock()
	defer t.mu.Unlock()
	return bytes.Clone(t.buf.Bytes())
}

var errRefused = errors.New("permission denied")

func (d *sshDecoy) serve(c net.Conn, src string) {
	started := time.Now()
	t := &tap{Conn: c}
	var mu sync.Mutex
	var attempts []Attempt
	try := func(a Attempt) (*ssh.Permissions, error) {
		mu.Lock()
		if len(attempts) < 32 {
			attempts = append(attempts, a)
		}
		mu.Unlock()
		if handoff != nil && handoff.Admit(a) {
			return &ssh.Permissions{}, nil
		}
		time.Sleep(d.cfg.delay)
		return nil, errRefused
	}
	conf := &ssh.ServerConfig{
		ServerVersion: d.cfg.banner,
		MaxAuthTries:  6,
		PasswordCallback: func(m ssh.ConnMetadata, pw []byte) (*ssh.Permissions, error) {
			return try(Attempt{Method: "password", User: m.User(), Password: string(pw), Planted: isMarked(d.cfg.key, string(pw))})
		},
		PublicKeyCallback: func(m ssh.ConnMetadata, k ssh.PublicKey) (*ssh.Permissions, error) {
			planted := false
			if ek, ok := k.(ssh.CryptoPublicKey); ok {
				if pk, ok := ek.CryptoPublicKey().(ed25519.PublicKey); ok {
					planted = pk.Equal(plantedKey(d.cfg.key, m.User()))
				}
			}
			return try(Attempt{Method: "publickey", User: m.User(), KeyType: k.Type(), Fingerprint: ssh.FingerprintSHA256(k), Planted: planted})
		},
		KeyboardInteractiveCallback: func(m ssh.ConnMetadata, ch ssh.KeyboardInteractiveChallenge) (*ssh.Permissions, error) {
			ans, err := ch(m.User(), "", []string{"Password: "}, []bool{false})
			if err != nil || len(ans) != 1 {
				return nil, errRefused
			}
			return try(Attempt{Method: "keyboard-interactive", User: m.User(), Password: ans[0], Planted: isMarked(d.cfg.key, ans[0])})
		},
	}
	conf.AddHostKey(d.signer)
	conn, chans, reqs, err := ssh.NewServerConn(t, conf)
	if err == nil {
		if handoff != nil {
			handoff.Serve(conn, chans, reqs)
		} else {
			conn.Close()
		}
	}
	version, kex := parseClientHello(t.bytes())
	if version == "" {
		return // a port probe that sent no SSH version is not a touch
	}
	captured := false
	for _, a := range attempts {
		captured = captured || a.Planted
	}
	d.st.touch(src, captured, time.Now())
	extra := map[string]any{"client_version": version, "attempts": attempts}
	if kex != nil {
		extra["hassh"] = kex.hassh()
		extra["hassh_algorithms"] = kex.hasshAlgorithms()
	}
	if len(attempts) > 0 {
		extra["user"] = attempts[0].User
	}
	if captured {
		extra["capture"] = true
	}
	emit(touchRecord("ssh", src, started, extra))
	d.st.writeMetrics(d.cfg.metrics)
}

type kexInit struct{ kex, encCS, macCS, compCS string }

func (k *kexInit) hasshAlgorithms() string {
	return strings.Join([]string{k.kex, k.encCS, k.macCS, k.compCS}, ";")
}

// hassh is the HASSH client fingerprint: MD5 over the client's offered key exchange, cipher,
// MAC and compression lists (client to server).
func (k *kexInit) hassh() string {
	sum := md5.Sum([]byte(k.hasshAlgorithms())) //nolint:gosec // see the import
	return hex.EncodeToString(sum[:])
}

// parseClientHello reads the client's version line and its first binary packet, which is the
// unencrypted SSH_MSG_KEXINIT (RFC 4253 sections 4.2, 6 and 7.1).
func parseClientHello(b []byte) (string, *kexInit) {
	i := bytes.Index(b, []byte("SSH-"))
	if i < 0 {
		return "", nil
	}
	end := bytes.Index(b[i:], []byte("\n"))
	if end < 0 {
		return string(bytes.TrimSpace(b[i:min(len(b), i+255)])), nil
	}
	version := string(bytes.TrimRight(b[i:i+end], "\r"))
	if len(version) > 255 {
		version = version[:255]
	}
	p := b[i+end+1:]
	if len(p) < 6 {
		return version, nil
	}
	plen := binary.BigEndian.Uint32(p[:4])
	if plen < 2 || int(plen)+4 > len(p) {
		return version, nil
	}
	// The padding length is the client's own byte: it must leave the payload at least one
	// byte (RFC 4253 section 6) before it bounds a slice.
	pad := int(p[4])
	if pad+1 >= int(plen) {
		return version, nil
	}
	payload := p[5 : 4+int(plen)-pad]
	if len(payload) < 17 || payload[0] != 20 {
		return version, nil
	}
	r := payload[17:]
	var lists [8]string
	for n := range lists {
		if len(r) < 4 {
			return version, nil
		}
		l := binary.BigEndian.Uint32(r[:4])
		if int(l)+4 > len(r) {
			return version, nil
		}
		lists[n] = string(r[4 : 4+l])
		r = r[4+l:]
	}
	return version, &kexInit{kex: lists[0], encCS: lists[2], macCS: lists[4], compCS: lists[6]}
}
