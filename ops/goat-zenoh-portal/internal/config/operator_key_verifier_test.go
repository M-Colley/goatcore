package config

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"testing"
)

func verifierOf(secret string) string {
	sum := sha256.Sum256([]byte(secret))
	return "sha256=" + hex.EncodeToString(sum[:])
}

// A directory file may hold a key's sha256 verifier instead of the key: the
// portal accepts the token whose digest matches, and nothing else. A site can
// then be given the verifier of a key approved elsewhere without the key
// itself (docs/design/island-mode-multi-writer.md §3.2).
func TestOperatorKeyStore_acceptsAVerifierLine(t *testing.T) {
	dir := t.TempDir()
	writeKeyFile(t, dir, "ada.key", "ada:"+verifierOf("op_0123456789abcdef0123456789abcdef")+"\n")
	s := mustStore(t, nil, dir)
	if got := s.Match([]byte("op_0123456789abcdef0123456789abcdef")); got != "ada" {
		t.Fatalf("the key whose digest is on file: actor %q, want ada", got)
	}
	for _, bad := range []string{"op_0123456789abcdef0123456789abcdee", "", verifierOf("op_0123456789abcdef0123456789abcdef")} {
		if got := s.Match([]byte(bad)); got != "" {
			t.Fatalf("token %q matched %q; only the key itself may match", bad, got)
		}
	}
}

// Plaintext and verifier lines live side by side, in one file or several, and
// each authenticates only its own key.
func TestOperatorKeyStore_mixesPlaintextAndVerifierLines(t *testing.T) {
	dir := t.TempDir()
	writeKeyFile(t, dir, "mixed.key", "ada:op_plain_ada\nbob:"+verifierOf("op_bob_secret")+"\n")
	writeKeyFile(t, dir, "cy.key", "cy:"+verifierOf("op_cy_secret")+"\n")
	s := mustStore(t, nil, dir)
	for token, want := range map[string]string{"op_plain_ada": "ada", "op_bob_secret": "bob", "op_cy_secret": "cy", "op_nobody": ""} {
		if got := s.Match([]byte(token)); got != want {
			t.Errorf("token %q: actor %q, want %q", token, got, want)
		}
	}
	if got := s.Len(); got != 3 {
		t.Errorf("Len = %d, want 3", got)
	}
}

// A verifier that is not 64 lowercase hex digits is refused as a malformed
// line, naming the file and line but never the line's text.
func TestOperatorKeyStore_refusesAMalformedVerifier(t *testing.T) {
	for _, digest := range []string{
		"sha256=",
		"sha256=abc",
		"sha256=" + strings.Repeat("g", 64),
		"sha256=" + strings.Repeat("A", 64),
		"sha256=" + strings.Repeat("a", 63),
		"sha256=" + strings.Repeat("a", 65),
	} {
		dir := t.TempDir()
		writeKeyFile(t, dir, "bad.key", "ada:"+digest+"\n")
		_, err := NewOperatorKeyStore(nil, dir)
		if err == nil {
			t.Fatalf("verifier %q: store opened, want a refusal", digest)
		}
		if !strings.Contains(err.Error(), "bad.key") || !strings.Contains(err.Error(), "line 1") {
			t.Fatalf("verifier %q: error %q does not name the file and line", digest, err)
		}
		if body := strings.TrimPrefix(digest, "sha256="); body != "" && strings.Contains(err.Error(), body) {
			t.Fatalf("verifier %q: error quotes the line: %q", digest, err)
		}
	}
}

// A revoked key stays revoked when the directory holds its verifier: the
// revocation ledger is keyed on the key's sha256, which is what a verifier
// line carries, so the verifier is refused under any handle as the key itself
// would be (review of the verifier lines).
func TestOperatorKeyStore_verifierOfARevokedKeyIsRefused(t *testing.T) {
	dir := t.TempDir()
	const k = "op_00112233445566778899aabbccddeeff"
	writeKeyFile(t, dir, TombstoneFileName("alice"), "alice\n")
	writeKeyFile(t, dir, "alice.key", "alice:"+verifierOf(k)+"\n")
	writeKeyFile(t, dir, "mallory.key", "mallory:"+verifierOf(k)+"\n")
	s := mustStore(t, map[string]string{"alice": k}, dir)
	if got := s.Match([]byte(k)); got != "" {
		t.Fatalf("revoked key presented: actor %q, want none", got)
	}
	for _, h := range s.Handles() {
		if h == "alice" || h == "mallory" {
			t.Fatalf("Handles() = %v still lists a revoked key's verifier", s.Handles())
		}
	}
}

// Environment keys stay plaintext: a value in the verifier form is refused,
// so a verifier is only ever a directory line (review of the verifier lines).
func TestOperatorKeyStore_refusesAVerifierInTheEnvironment(t *testing.T) {
	if _, err := NewOperatorKeyStore(map[string]string{"bob": "sha256=abc"}, t.TempDir()); err == nil {
		t.Fatal("an env key in the verifier form was accepted")
	}
	if _, err := parseOperatorAPIKeys("bob:" + verifierOf("op_x")); err == nil {
		t.Fatal("PORTAL_OPERATOR_API_KEYS with a verifier was accepted")
	}
}

// A line under a reserved service handle is skipped before its key is looked
// at, so a malformed verifier there does not stop every other key loading, as
// a plaintext line there does not (review of the verifier lines).
func TestOperatorKeyStore_skipsAReservedHandleBeforeCheckingItsVerifier(t *testing.T) {
	dir := t.TempDir()
	writeKeyFile(t, dir, "svc.key", ServiceHandleIDConsole+":sha256=not-hex\nada:op_ada\n")
	s := mustStore(t, nil, dir)
	if got := s.Match([]byte("op_ada")); got != "ada" {
		t.Fatalf("ada's key: actor %q, want ada", got)
	}
}
