// SPDX-License-Identifier: Apache-2.0

package main

import (
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base32"
	"encoding/hex"
	"strings"
)

// The recognition rules of ops/decoy/decoy.py, for the one key a listener holds: the responder key.
// A mark is 40 bits of HMAC-SHA-256(key, "tag\0" || body), written as 8 base32 characters or
// 10 hex characters, after the body and an optional separator. decoy.py's tests and these tests
// share vectors, so the two implementations cannot drift apart.

const markSeparators = "-_.!@#"

func mac(key []byte, parts ...[]byte) []byte {
	m := hmac.New(sha256.New, key)
	for _, p := range parts {
		m.Write(p)
	}
	return m.Sum(nil)
}

func markValue(key []byte, body, enc string) string {
	d := mac(key, []byte("tag\x00"), []byte(body))[:5]
	if enc == "hex" {
		return hex.EncodeToString(d)
	}
	return strings.ToLower(base32.StdEncoding.EncodeToString(d))
}

// isMarked reports whether token is <body><separator?><mark> under key.
func isMarked(key []byte, token string) bool {
	for _, form := range []struct {
		n   int
		enc string
	}{{8, "b32"}, {10, "hex"}} {
		if len(token) <= form.n+1 {
			continue
		}
		body, val := token[:len(token)-form.n], token[len(token)-form.n:]
		cands := []string{body}
		if strings.ContainsRune(markSeparators, rune(body[len(body)-1])) {
			cands = append(cands, body[:len(body)-1])
		}
		for _, b := range cands {
			if b != "" && hmac.Equal([]byte(markValue(key, b, form.enc)), []byte(val)) {
				return true
			}
		}
	}
	return false
}

// plantedKey is the SSH key a bait file hands to user: its seed is
// HMAC-SHA-256(responder key, "ssh-key\0" || user). decoy.py writes the private half into the
// planted id file and the public half into the authorized_keys beside it.
func plantedKey(key []byte, user string) ed25519.PublicKey {
	return ed25519.NewKeyFromSeed(mac(key, []byte("ssh-key\x00"), []byte(user))).Public().(ed25519.PublicKey)
}

// hostKeySeed is the listener's SSH host key: stable across restarts and rotations for one bind
// address, so an intruder's known_hosts never warns that the host changed.
func hostKeySeed(key []byte, label string) []byte {
	return mac(key, []byte("ssh-hostkey\x00"), []byte(label))
}
