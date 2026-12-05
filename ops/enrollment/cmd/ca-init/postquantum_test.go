package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"filippo.io/age"
)

// age-keygen 1.4.0 makes a post-quantum identity by default (AGE-SECRET-KEY-PQ-1...,
// recipient age1pq1...). ca-init takes it as a recipient exactly as it takes a classic
// X25519 key (age1...), and decrypts the CA key with it.

func hybrid(t *testing.T) *age.HybridIdentity {
	t.Helper()
	id, err := age.GenerateHybridIdentity()
	if err != nil {
		t.Fatal(err)
	}
	return id
}

func classic(t *testing.T) *age.X25519Identity {
	t.Helper()
	id, err := age.GenerateX25519Identity()
	if err != nil {
		t.Fatal(err)
	}
	return id
}

func TestParseRecipientsTakesClassicAndPostQuantumKeys(t *testing.T) {
	for name, set := range map[string]string{
		"classic":      classic(t).Recipient().String() + "," + classic(t).Recipient().String(),
		"post-quantum": hybrid(t).Recipient().String() + ", " + hybrid(t).Recipient().String(),
	} {
		got, err := parseRecipients(set)
		if err != nil {
			t.Errorf("%s: %v", name, err)
		} else if len(got) != 2 {
			t.Errorf("%s: %d recipients, want 2", name, len(got))
		}
	}
}

func TestParseRecipientsRefusesDuplicatesMixesAndJunk(t *testing.T) {
	pq := hybrid(t).Recipient().String()
	for name, c := range map[string]struct{ set, want string }{
		"duplicate post-quantum": {pq + "," + pq, "duplicate age recipient"},
		"classic with post-quantum": {classic(t).Recipient().String() + "," + pq,
			"all classic (age1...) or all post-quantum (age1pq1...)"},
		"not a key": {"ssh-ed25519 AAAA", "not an age recipient"},
	} {
		_, err := parseRecipients(c.set)
		if err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s: err %v, want it to say %q", name, err, c.want)
		}
	}
}

// The whole dev ceremony with a post-quantum identity: the CA key is encrypted to two
// post-quantum recipients, then decrypted with the first to sign the root certificate.
func TestDevCeremonyWithAPostQuantumIdentity(t *testing.T) {
	work := t.TempDir()
	bin := buildCAInit(t)
	id := hybrid(t)
	idPath := filepath.Join(work, "keys.txt")
	if err := os.WriteFile(idPath, []byte(id.String()+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(filepath.Join(work, "public-keys"), 0o750); err != nil {
		t.Fatal(err)
	}
	keyPath := filepath.Join(work, "ca.key.age")
	out, err := command(t, bin, "--mode", "dev", "--id", "test-net-ca", "--out", keyPath,
		"--recipients", id.Recipient().String()+","+hybrid(t).Recipient().String(),
		"--gen-root-cert", filepath.Join(work, "root.pem"), "--age-identity", idPath,
		"--public-key-dir", filepath.Join(work, "public-keys")).CombinedOutput()
	if err != nil {
		t.Fatalf("ca-init: %v\n%s", err, out)
	}
	if _, err := os.Stat(filepath.Join(work, "root.pem")); err != nil {
		t.Fatalf("no root certificate: %v\n%s", err, out)
	}
	n, err := countRecipientsInFile(keyPath)
	if err != nil || n != 2 {
		t.Errorf("CA key has %d recipient stanzas (%v), want 2", n, err)
	}
}
