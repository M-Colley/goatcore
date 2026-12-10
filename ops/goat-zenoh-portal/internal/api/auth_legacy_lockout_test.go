package api

import (
	"crypto/rand"
	"encoding/hex"
	"testing"
)

// GHSA-fgm6 review finding 1. The legacy-row prefixes are public, so an
// anonymous caller can present any number of wrong tokens for one. Those
// failures must not lock the vendor's own correct key out: it still
// authenticates, and the row is backfilled.
func TestResolvePrincipal_AnonymousFailuresDoNotLockOutLegacyKey(t *testing.T) {
	s, reg := newAuthTestServer(t)
	key := legacyVendor(t, reg, "lockout-victim")

	for i := range 20 {
		junk := make([]byte, 32)
		if _, err := rand.Read(junk); err != nil {
			t.Fatal(err)
		}
		p, err := s.resolvePrincipal(t.Context(), "vp_lockout-victim_"+hex.EncodeToString(junk))
		if err != nil || p != nil {
			t.Fatalf("junk token %d: principal=%+v err=%v", i, p, err)
		}
	}

	p, err := s.resolvePrincipal(t.Context(), key)
	if err != nil {
		t.Fatalf("correct key: %v", err)
	}
	if p == nil || p.Vendor != "lockout-victim" {
		t.Fatalf("correct key after anonymous failures resolved to %+v; want vendor lockout-victim", p)
	}
	// The digest is learnt at this site (vendor_api_key_digests, schema
	// version 5), so the key never pays for bcrypt here again.
	var learnt int
	if err := reg.DB().GetContext(t.Context(), &learnt,
		`SELECT count(*) FROM vendor_api_key_digests WHERE api_key_sha256 = $1`, apiKeyDigest(key)); err != nil {
		t.Fatal(err)
	}
	if learnt != 1 {
		t.Fatalf("digest not learnt after the correct key: %d rows", learnt)
	}
}
